"""Release manifest data contract (WP-1)."""

from __future__ import annotations

from pydantic import BaseModel


class ReleaseFile(BaseModel):
    filename: str
    title: str
    source_url: str
    sha256: str
    bytes: int


class SchemaFile(BaseModel):
    filename: str
    sha256: str


class ReleaseManifest(BaseModel):
    release_point: str
    release_date: str | None = None
    retrieved_at: str
    source_page: str
    mode: str  # "development" or "production"
    files: list[ReleaseFile]
    schema_files: list[SchemaFile] = []
