"""Hardened document ingestion (M-02).

Gate order matters: no XML is parsed until the container has passed size,
compression-ratio, entry-count and macro checks.  Parsing runs in a resource
limited subprocess when ``RADGUARD_SANDBOX=1``; the in-process path is used for
tests but still enforces every container check and uses ``defusedxml`` for the
XML parts we read ourselves.

Anomalies are returned to the caller and recorded as facts; they are never
silently discarded (H-06/H-11/SR-03).
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import subprocess
import sys
import zipfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from defusedxml import ElementTree as DefusedET

MAX_BYTES = 5 * 1024 * 1024
MAX_UNCOMPRESSED = 50 * 1024 * 1024
MAX_RATIO = 100
MAX_ENTRIES = 500
FORBIDDEN_PARTS = ("vbaProject.bin", "vbaData.xml", "embeddings/", "activeX/")
REQUIRED_FIELDS = (
    "badge_id",
    "person_ref",
    "quantity",
    "placement",
    "period_start",
    "period_end",
    "value",
    "unit",
    "provider",
    "provider_event_id",
    "dosimeter_serial",
    "conversion_version",
)
FIELD_ALIASES = {
    "provider event id": "provider_event_id",
    "event id": "provider_event_id",
    "badge": "badge_id",
    "badge id": "badge_id",
    "person": "person_ref",
    "person ref": "person_ref",
    "period start": "period_start",
    "period end": "period_end",
    "dose": "value",
    "dose value": "value",
    "dosimeter serial": "dosimeter_serial",
    "conversion version": "conversion_version",
    "source document hash": "source_document_hash",
}


class IngestError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class GateReport:
    ok: bool
    reasons: list[str] = field(default_factory=list)
    sha256: str = ""
    size: int = 0
    uncompressed: int = 0
    max_ratio: float = 0.0
    entries: int = 0


@dataclass
class IngestResult:
    fields: dict[str, Any]
    provenance: dict[str, Any]
    anomalies: list[str]
    gate: GateReport


def inspect_container(blob: bytes) -> GateReport:
    report = GateReport(ok=False, size=len(blob), sha256=hashlib.sha256(blob).hexdigest())
    if len(blob) > MAX_BYTES:
        report.reasons.append(f"file exceeds {MAX_BYTES} bytes")
        return report
    if not blob.startswith(b"PK\x03\x04"):
        report.reasons.append("magic bytes are not a ZIP/OOXML container")
        return report
    try:
        zf = zipfile.ZipFile(io.BytesIO(blob))
    except zipfile.BadZipFile as exc:
        report.reasons.append(f"invalid zip container: {exc}")
        return report
    infos = zf.infolist()
    report.entries = len(infos)
    if len(infos) > MAX_ENTRIES:
        report.reasons.append("too many container entries")
    total = 0
    worst = 0.0
    for info in infos:
        name = info.filename
        if any(part.lower() in name.lower() for part in FORBIDDEN_PARTS):
            report.reasons.append(f"forbidden part: {name}")
        total += info.file_size
        if info.file_size > MAX_UNCOMPRESSED:
            report.reasons.append(f"entry too large: {name}")
        ratio = info.file_size / max(info.compress_size, 1)
        worst = max(worst, ratio)
        if ratio > MAX_RATIO:
            report.reasons.append(f"compression ratio too high: {name}")
    report.uncompressed = total
    report.max_ratio = worst
    if total > MAX_UNCOMPRESSED:
        report.reasons.append("total uncompressed size exceeds ceiling")
    for part in ("word/document.xml", "word/styles.xml"):
        if part not in zf.namelist():
            report.reasons.append(f"missing required part: {part}")
            continue
        try:
            with zf.open(part) as fh:
                data = fh.read(MAX_UNCOMPRESSED + 1)
            if len(data) > MAX_UNCOMPRESSED:
                report.reasons.append(f"decompressed part exceeds ceiling: {part}")
                continue
            DefusedET.fromstring(data)
        except Exception as exc:  # noqa: BLE001 - defusedxml raises several types
            report.reasons.append(f"unsafe or invalid XML in {part}: {exc}")
    report.ok = not report.reasons
    return report


def _normalise(key: str) -> str:
    k = re.sub(r"[^a-z0-9 ]+", "", key.strip().lower())
    return FIELD_ALIASES.get(k, k.replace(" ", "_"))


def _extract_fields(blob: bytes) -> tuple[dict[str, Any], list[str]]:
    from docx import Document  # imported lazily: only after the gate passes

    doc = Document(io.BytesIO(blob))
    raw: dict[str, str] = {}
    for para in doc.paragraphs:
        text = para.text.strip()
        if not text or ":" not in text:
            continue
        k, v = text.split(":", 1)
        raw[_normalise(k)] = v.strip()
    for table in doc.tables:
        for row in table.rows:
            cells = [c.text.strip() for c in row.cells]
            if len(cells) >= 2 and cells[0]:
                raw[_normalise(cells[0])] = cells[1]
    anomalies: list[str] = []
    for k in raw:
        if k not in REQUIRED_FIELDS and k not in ("source_document_hash", "jurisdiction", "notes"):
            anomalies.append(f"unknown field ignored for validation: {k}")
    missing = [k for k in REQUIRED_FIELDS if not raw.get(k)]
    return raw, anomalies + [f"missing field: {k}" for k in missing]


def parse_docx(blob: bytes) -> IngestResult:
    gate = inspect_container(blob)
    if not gate.ok:
        raise IngestError("ingestion_rejected", "; ".join(gate.reasons))
    fields, anomalies = _extract_fields(blob)
    fields.setdefault("source_document_hash", gate.sha256)
    fields.setdefault("unit", "mSv")
    fields.setdefault("source_kind", "docx")
    evidence = {
        "dosimeter_serial": fields.get("dosimeter_serial"),
        "conversion_version": fields.get("conversion_version"),
        "source_document_hash": fields.get("source_document_hash"),
    }
    fields["evidence"] = evidence
    provenance = {
        "sha256": gate.sha256,
        "uploader": fields.get("uploader", "unknown"),
        "parser": "python-docx/defusedxml",
        "size": gate.size,
        "uncompressed": gate.uncompressed,
        "entries": gate.entries,
        "gate": "passed",
    }
    return IngestResult(fields=fields, provenance=provenance, anomalies=anomalies, gate=gate)


_WORKER = Path(__file__).with_name("docx_worker.py")


def parse_docx_sandboxed(blob: bytes, timeout: float = 8.0) -> IngestResult:
    """Run the parse in a separate interpreter with memory/CPU limits (POSIX)."""
    if os.environ.get("RADGUARD_SANDBOX", "0") != "1":
        return parse_docx(blob)
    gate = inspect_container(blob)
    if not gate.ok:
        raise IngestError("ingestion_rejected", "; ".join(gate.reasons))
    env = dict(os.environ)
    package_root = str(Path(__file__).resolve().parents[1])
    env["PYTHONPATH"] = package_root + os.pathsep + env.get("PYTHONPATH", "")
    proc = subprocess.run(
        [sys.executable, "-m", "radguard.docx_worker"],
        input=blob,
        capture_output=True,
        timeout=timeout,
        check=False,
        cwd=package_root,
        env=env,
    )
    if proc.returncode != 0:
        raise IngestError("ingestion_failed", proc.stderr.decode()[:400] or "sandbox parse failed")
    data = json.loads(proc.stdout.decode())
    return IngestResult(
        fields=data["fields"],
        provenance=data["provenance"],
        anomalies=data["anomalies"],
        gate=gate,
    )
