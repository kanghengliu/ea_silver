"""Discover, download, and pin the House U.S. Code XML release (WP-1)."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import httpx
from lxml import html as lxml_html
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from uscode_qa.release_manifest import ReleaseFile, ReleaseManifest
from uscode_qa.settings import DATA_DIR
from uscode_qa.xml_validation import (
    XmlValidationError,
    reject_html_error_page,
    safe_extract_zip,
    validate_xml_file,
)

_XML_ZIP_RE = re.compile(r"releasepoints/us/pl/(\d+)/(\d+)/xml_usc([0-9A-Za-z]+)@(\d+-\d+)\.zip$")
RAW_DIR = DATA_DIR / "raw"
MANIFEST_DIR = DATA_DIR / "manifests"


class AcquisitionError(Exception):
    pass


@dataclass
class DiscoveredTitle:
    title: str
    url: str
    release_point: str


def _retrying_client() -> httpx.Client:
    return httpx.Client(follow_redirects=True, timeout=180.0)


@retry(
    stop=stop_after_attempt(4),
    wait=wait_exponential(multiplier=1, min=1, max=20),
    retry=retry_if_exception_type((httpx.TransportError, httpx.HTTPStatusError)),
)
def _get(client: httpx.Client, url: str) -> httpx.Response:
    resp = client.get(url)
    resp.raise_for_status()
    return resp


def discover_release(page_url: str, client: httpx.Client | None = None) -> tuple[str, list[DiscoveredTitle]]:
    """Discover the current release point and per-title XML download links."""
    owns_client = client is None
    client = client or _retrying_client()
    try:
        resp = _get(client, page_url)
    finally:
        if owns_client:
            client.close()

    doc = lxml_html.fromstring(resp.content)
    titles: list[DiscoveredTitle] = []
    release_points: set[str] = set()
    for a in doc.xpath("//a[@href]"):
        href = a.get("href")
        match = _XML_ZIP_RE.search(href)
        if not match:
            continue
        _congress, _law, title, release_point = match.groups()
        release_points.add(release_point)
        full_url = href if href.startswith("http") else str(httpx.URL(page_url).join(href))
        titles.append(DiscoveredTitle(title=title, url=full_url, release_point=release_point))

    if not titles:
        raise AcquisitionError("No XML release links discovered on House download page")
    if len(release_points) > 1:
        raise AcquisitionError(f"Ambiguous release points discovered: {release_points}")

    release_point = next(iter(release_points))
    return release_point, titles


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def acquire_release(
    page_url: str,
    dev_mode_titles: list[str] | None = None,
    force: bool = False,
) -> ReleaseManifest:
    """Download and pin the U.S. Code XML release, dev-mode limited by title if given."""
    release_point, discovered = discover_release(page_url)
    if dev_mode_titles:
        wanted = set(dev_mode_titles)
        discovered = [d for d in discovered if d.title in wanted]
        missing = wanted - {d.title for d in discovered}
        if missing:
            raise AcquisitionError(f"Requested dev-mode titles not found in release: {missing}")

    release_dir = RAW_DIR / release_point
    manifest_path = MANIFEST_DIR / f"release_manifest_{release_point}.json"

    if manifest_path.exists() and not force:
        existing = ReleaseManifest.model_validate_json(manifest_path.read_text())
        existing_titles = {f.title for f in existing.files}
        if dev_mode_titles is None or existing_titles.issuperset(dev_mode_titles):
            return existing

    release_dir.mkdir(parents=True, exist_ok=True)
    MANIFEST_DIR.mkdir(parents=True, exist_ok=True)

    files: list[ReleaseFile] = []
    with _retrying_client() as client:
        for item in discovered:
            zip_path = release_dir / f"xml_usc{item.title}.zip"
            if not zip_path.exists() or force:
                resp = _get(client, item.url)
                zip_path.write_bytes(resp.content)

            reject_html_error_page(zip_path)
            sha = _sha256(zip_path)

            existing_hash_path = release_dir / f"xml_usc{item.title}.sha256"
            if existing_hash_path.exists():
                pinned = existing_hash_path.read_text().strip()
                if pinned != sha:
                    raise AcquisitionError(
                        f"Hash mismatch for title {item.title} against previously pinned release "
                        f"{release_point}: pinned={pinned} downloaded={sha}. Refusing to silently "
                        "overwrite a pinned release."
                    )
            else:
                existing_hash_path.write_text(sha)

            extract_dir = release_dir / f"usc{item.title}"
            extracted = safe_extract_zip(zip_path, extract_dir)
            xml_files = [p for p in extracted if p.suffix == ".xml"]
            if not xml_files:
                raise AcquisitionError(f"No .xml file found in archive for title {item.title}")
            for xml_file in xml_files:
                report = validate_xml_file(xml_file)
                if not report.ok:
                    raise XmlValidationError(f"Title {item.title} XML failed validation: {report.errors}")

            files.append(
                ReleaseFile(
                    filename=zip_path.name,
                    title=item.title,
                    source_url=item.url,
                    sha256=sha,
                    bytes=zip_path.stat().st_size,
                )
            )

    manifest = ReleaseManifest(
        release_point=release_point,
        retrieved_at=datetime.now(timezone.utc).isoformat(),
        source_page=page_url,
        mode="development" if dev_mode_titles else "production",
        files=files,
    )
    manifest_path.write_text(json.dumps(manifest.model_dump(), indent=2))
    return manifest
