"""Archive and XML safety/schema validation (WP-1)."""

from __future__ import annotations

import zipfile
from dataclasses import dataclass
from pathlib import Path

from lxml import etree

USLM_NS = "http://xml.house.gov/schemas/uslm/1.0"


class XmlValidationError(Exception):
    pass


@dataclass
class ValidationReport:
    filename: str
    well_formed: bool
    uses_uslm_namespace: bool
    root_tag: str | None
    errors: list[str]

    @property
    def ok(self) -> bool:
        return self.well_formed and self.uses_uslm_namespace and not self.errors


def is_zip_archive(path: Path) -> bool:
    return zipfile.is_zipfile(path)


def safe_extract_zip(zip_path: Path, dest_dir: Path) -> list[Path]:
    """Extract a zip archive, rejecting path traversal and symlink entries."""
    dest_dir.mkdir(parents=True, exist_ok=True)
    extracted: list[Path] = []
    with zipfile.ZipFile(zip_path) as zf:
        for info in zf.infolist():
            member_path = (dest_dir / info.filename).resolve()
            if not str(member_path).startswith(str(dest_dir.resolve()) + "/") and member_path != dest_dir.resolve():
                raise XmlValidationError(f"Unsafe zip entry (path traversal): {info.filename}")
            mode = (info.external_attr >> 16) & 0xFFFF
            is_symlink = (mode & 0o170000) == 0o120000
            if is_symlink:
                raise XmlValidationError(f"Unsafe zip entry (symlink): {info.filename}")
            zf.extract(info, dest_dir)
            extracted.append(dest_dir / info.filename)
    return extracted


def reject_html_error_page(path: Path) -> None:
    """Reject downloads that are actually HTML error pages, not XML/zip content."""
    with open(path, "rb") as f:
        head = f.read(512).lstrip().lower()
    if head.startswith(b"<!doctype html") or head.startswith(b"<html"):
        raise XmlValidationError(f"Downloaded artifact {path} is an HTML page, not the expected content")


def validate_xml_file(path: Path) -> ValidationReport:
    """Well-formedness + USLM namespace check using a hardened, non-network parser.

    External entity resolution and network access are disabled to prevent XXE.
    """
    errors: list[str] = []
    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        huge_tree=True,
    )
    root_tag = None
    well_formed = True
    uses_uslm = False
    try:
        tree = etree.parse(str(path), parser=parser)
        root = tree.getroot()
        root_tag = etree.QName(root).localname
        uses_uslm = etree.QName(root).namespace == USLM_NS
        if not uses_uslm:
            errors.append(f"Root namespace is not USLM 1.0: {etree.QName(root).namespace}")
    except etree.XMLSyntaxError as exc:
        well_formed = False
        errors.append(str(exc))
    return ValidationReport(
        filename=path.name,
        well_formed=well_formed,
        uses_uslm_namespace=uses_uslm,
        root_tag=root_tag,
        errors=errors,
    )
