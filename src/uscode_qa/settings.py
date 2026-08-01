"""Configuration loading with Pydantic validation (WP-0)."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import yaml
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]
CONFIG_DIR = REPO_ROOT / "config"
PROMPTS_DIR = REPO_ROOT / "prompts"
DATA_DIR = REPO_ROOT / "data"


class LawSelector(BaseModel):
    title: str
    section: Optional[str] = None
    chapter: Optional[str] = None
    sections: list[str] = Field(default_factory=list)
    subtrees: list[list[str]] = Field(default_factory=list)


class LawConfig(BaseModel):
    full_name: str
    selectors: list[LawSelector]


class LawsConfig(BaseModel):
    laws: dict[str, LawConfig]


class AnthropicConfig(BaseModel):
    generator_model: str = ""
    judge_model: str = ""
    max_retries: int = 4
    request_timeout_seconds: int = 120
    generation_temperature: float = 0.2
    judge_temperature: float = 0.0
    use_structured_outputs: bool = True
    use_message_batches: bool = True
    batch_max_requests: int = 5000


class PipelineConfig(BaseModel):
    target_pool_size_per_law: int = 200
    selection_fraction: float = 0.50
    min_selection_score_floor: float = 7.0
    dev_mode_titles: list[str] = Field(default_factory=lambda: ["15", "20", "47"])
    house_download_page: str = "https://uscode.house.gov/download/download.shtml"
    anthropic: AnthropicConfig = Field(default_factory=AnthropicConfig)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(REPO_ROOT / ".env"), extra="ignore")

    anthropic_api_key: str = ""
    anthropic_generator_model: str = ""
    anthropic_judge_model: str = ""

    def load_laws(self) -> LawsConfig:
        raw = yaml.safe_load((CONFIG_DIR / "laws.yaml").read_text())
        return LawsConfig.model_validate(raw)

    def load_pipeline(self) -> PipelineConfig:
        path = CONFIG_DIR / "pipeline.yaml"
        raw = yaml.safe_load(path.read_text()) if path.exists() else {}
        cfg = PipelineConfig.model_validate(raw or {})
        if self.anthropic_generator_model:
            cfg.anthropic.generator_model = self.anthropic_generator_model
        if self.anthropic_judge_model:
            cfg.anthropic.judge_model = self.anthropic_judge_model
        return cfg

    def load_yaml_config(self, name: str) -> dict:
        path = CONFIG_DIR / name
        if not path.exists():
            return {}
        return yaml.safe_load(path.read_text()) or {}


def get_settings() -> Settings:
    return Settings()
