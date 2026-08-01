"""Anthropic structured-output and Message Batches client (WP-6).

Structured output is obtained via forced tool use (a single tool with a strict
input_schema and tool_choice pinned to it) since this is the most reliable
cross-model way to get schema-conformant JSON from Claude. Responses are
parsed directly into Pydantic models by callers; any refusal or malformed
response fails closed (raises) rather than being silently coerced.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import anthropic
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from uscode_qa.settings import DATA_DIR

RETRYABLE = (anthropic.APIConnectionError, anthropic.RateLimitError, anthropic.InternalServerError)

API_CACHE_DIR = DATA_DIR / "api_cache"


def _cache_key(kwargs: dict) -> str:
    canonical = json.dumps(kwargs, sort_keys=True, default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _cache_path(cache_dir: Path, key: str) -> Path:
    # Two-level fan-out so one directory never holds tens of thousands of files.
    return cache_dir / key[:2] / f"{key}.json"


def _read_cache(cache_dir: Path, key: str) -> StructuredResult | None:
    path = _cache_path(cache_dir, key)
    if not path.exists():
        return None
    payload = json.loads(path.read_text())
    return StructuredResult(**payload["structured_result"])


def _write_cache(cache_dir: Path, key: str, request_kwargs: dict, resp: Any, result: "StructuredResult") -> None:
    path = _cache_path(cache_dir, key)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "cached_at": datetime.now(timezone.utc).isoformat(),
        "request": request_kwargs,
        "raw_response": _safe_model_dump(resp),
        "structured_result": asdict(result),
    }
    tmp_path = path.with_suffix(f".tmp-{os.getpid()}")
    tmp_path.write_text(json.dumps(payload, indent=2, default=str))
    tmp_path.replace(path)


def _safe_model_dump(resp: Any) -> Any:
    try:
        return resp.model_dump(mode="json")
    except Exception:
        return str(resp)


class GenerationRefusedError(Exception):
    pass


class StructuredOutputError(Exception):
    pass


@dataclass
class StructuredResult:
    data: dict
    request_id: str
    input_tokens: int
    output_tokens: int
    raw_stop_reason: str


def resolve_model(client: anthropic.Anthropic, model_id: str) -> str:
    """Fail closed if a configured model ID cannot be confirmed against the API."""
    if not model_id:
        raise ValueError("No model ID configured; refusing to fall back to a moving alias")
    try:
        client.models.retrieve(model_id)
    except anthropic.NotFoundError as exc:
        raise ValueError(f"Configured model id {model_id!r} was not found via the Models API") from exc
    return model_id


def _retrying(fn):
    return retry(
        stop=stop_after_attempt(6),
        wait=wait_exponential(multiplier=1, min=2, max=60),
        retry=retry_if_exception_type(RETRYABLE),
    )(fn)


def call_structured(
    client: anthropic.Anthropic,
    *,
    model: str,
    system: str,
    user_content: str,
    tool_name: str,
    tool_description: str,
    input_schema: dict,
    max_tokens: int = 4096,
    temperature: float | None = None,
    use_cache: bool = True,
    cache_dir: Path = API_CACHE_DIR,
    cache_system_prompt: bool = True,
    prompt_cache_ttl: str = "5m",
) -> StructuredResult:
    """Every request/response pair is content-addressed and cached to disk
    (data/api_cache/ by default) so an interrupted or re-run pipeline never
    re-pays for an identical call, and the complete raw model output —
    including low-scored and rejected generations — is preserved for later
    analysis (e.g. inter-annotator agreement studies), not just what survives
    downstream filtering.

    Separately, `cache_system_prompt` opts into Anthropic *server-side* prompt
    caching (distinct from the disk cache above) by marking the system block
    as an ephemeral cache breakpoint. Because a breakpoint caches everything
    in the request that precedes and includes it, this also covers the tools
    block (the schema, including the rubric text embedded in field
    descriptions for judge calls). Both the generator and judge send the same
    system prompt and tool schema on every call within their respective
    stage, so this turns hundreds of repeated large system+schema payloads
    into cache hits at 0.1x the base input price after the first call.
    """
    kwargs: dict[str, Any] = dict(
        model=model,
        max_tokens=max_tokens,
        system=system,
        tools=[{"name": tool_name, "description": tool_description, "input_schema": input_schema}],
        tool_choice={"type": "tool", "name": tool_name},
        messages=[{"role": "user", "content": user_content}],
    )
    if temperature is not None:
        kwargs["temperature"] = temperature

    key = _cache_key(kwargs)
    if use_cache:
        cached = _read_cache(cache_dir, key)
        if cached is not None:
            return cached

    api_kwargs = dict(kwargs)
    if cache_system_prompt:
        api_kwargs["system"] = [
            {"type": "text", "text": system, "cache_control": {"type": "ephemeral", "ttl": prompt_cache_ttl}}
        ]

    @_retrying
    def _call():
        return client.messages.create(**api_kwargs)

    resp = _call()

    if resp.stop_reason == "refusal":
        raise GenerationRefusedError(f"Model refused request (request_id={resp._request_id})")

    tool_use_blocks = [b for b in resp.content if b.type == "tool_use" and b.name == tool_name]
    if not tool_use_blocks:
        raise StructuredOutputError(
            f"No tool_use block for {tool_name!r} in response (stop_reason={resp.stop_reason})"
        )

    result = StructuredResult(
        data=tool_use_blocks[0].input,
        request_id=resp._request_id or "",
        input_tokens=resp.usage.input_tokens,
        output_tokens=resp.usage.output_tokens,
        raw_stop_reason=resp.stop_reason,
    )

    if use_cache:
        _write_cache(cache_dir, key, kwargs, resp, result)

    return result


# --- Message Batches -------------------------------------------------------


@dataclass
class BatchRequestSpec:
    custom_id: str
    model: str
    system: str
    user_content: str
    tool_name: str
    tool_description: str
    input_schema: dict
    max_tokens: int = 4096
    temperature: float | None = None
    cache_system_prompt: bool = True
    # Batches can take longer than a 5-minute window to process, so default to
    # the longer TTL here (still stacks with the batch discount per Anthropic's
    # pricing docs) to maximize the chance later requests in the same batch
    # still hit the cache. This only affects the static `system` block — each
    # request's `user_content` (which carries per-call prior-attempt feedback)
    # is untouched and always sent fresh.
    prompt_cache_ttl: str = "1h"


def submit_batch(client: anthropic.Anthropic, requests: list[BatchRequestSpec]) -> str:
    if len(set(r.custom_id for r in requests)) != len(requests):
        raise ValueError("Duplicate custom_id values in batch request set")

    def _params(r: BatchRequestSpec) -> dict:
        system: Any = r.system
        if r.cache_system_prompt:
            system = [
                {"type": "text", "text": r.system, "cache_control": {"type": "ephemeral", "ttl": r.prompt_cache_ttl}}
            ]
        p = {
            "model": r.model,
            "max_tokens": r.max_tokens,
            "system": system,
            "tools": [{"name": r.tool_name, "description": r.tool_description, "input_schema": r.input_schema}],
            "tool_choice": {"type": "tool", "name": r.tool_name},
            "messages": [{"role": "user", "content": r.user_content}],
        }
        if r.temperature is not None:
            p["temperature"] = r.temperature
        return p

    params = [
        {
            "custom_id": r.custom_id,
            "params": _params(r),
        }
        for r in requests
    ]
    batch = client.messages.batches.create(requests=params)
    return batch.id


def poll_batch(client: anthropic.Anthropic, batch_id: str, poll_seconds: float = 10.0, timeout_seconds: float = 7200.0) -> Any:
    start = time.time()
    while True:
        batch = client.messages.batches.retrieve(batch_id)
        if batch.processing_status == "ended":
            return batch
        if time.time() - start > timeout_seconds:
            raise TimeoutError(f"Batch {batch_id} did not complete within {timeout_seconds}s")
        time.sleep(poll_seconds)


def iter_batch_results(client: anthropic.Anthropic, batch_id: str) -> Iterable[Any]:
    return client.messages.batches.results(batch_id)


def extract_structured_from_message(message: Any, tool_name: str) -> StructuredResult:
    if message.stop_reason == "refusal":
        raise GenerationRefusedError("Model refused request in batch")
    tool_use_blocks = [b for b in message.content if b.type == "tool_use" and b.name == tool_name]
    if not tool_use_blocks:
        raise StructuredOutputError(f"No tool_use block for {tool_name!r} in batch result")
    return StructuredResult(
        data=tool_use_blocks[0].input,
        request_id=message.id or "",
        input_tokens=message.usage.input_tokens,
        output_tokens=message.usage.output_tokens,
        raw_stop_reason=message.stop_reason,
    )
