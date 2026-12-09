from __future__ import annotations

import hashlib
import io
import zipfile

import pytest
from docx import Document

from radguard import ingestion
from radguard.ingestion import IngestError


def make_docx(fields: dict[str, str] | None = None) -> bytes:
    doc = Document()
    doc.add_heading("Dosimetry Report", level=1)
    values = {
        "Badge ID": "B-1",
        "Person Ref": "Tester",
        "Quantity": "Hp(10)",
        "Placement": "chest",
        "Period Start": "2026-01-01",
        "Period End": "2026-03-31",
        "Dose Value": "0.42",
        "Unit": "mSv",
        "Provider": "TestDosimetry",
        "Provider Event ID": "docx-ev-1",
        "Dosimeter Serial": "DOS-1",
        "Conversion Version": "conv-1",
    }
    values.update(fields or {})
    for k, v in values.items():
        doc.add_paragraph(f"{k}: {v}")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_parse_docx_extracts_fields_and_provenance():
    blob = make_docx()
    result = ingestion.parse_docx(blob)
    assert result.fields["badge_id"] == "B-1"
    assert result.fields["value"] == "0.42"
    assert result.fields["evidence"]["conversion_version"] == "conv-1"
    assert result.provenance["sha256"] == hashlib.sha256(blob).hexdigest()
    assert result.gate.ok


def test_oversized_file_rejected():
    with pytest.raises(IngestError):
        ingestion.parse_docx(b"PK\x03\x04" + b"0" * (ingestion.MAX_BYTES + 10))


def test_macro_container_rejected():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", "<document/>")
        zf.writestr("word/styles.xml", "<styles/>")
        zf.writestr("word/vbaProject.bin", "macro")
    with pytest.raises(IngestError) as exc:
        ingestion.parse_docx(buf.getvalue())
    assert "forbidden part" in str(exc.value)


def test_high_compression_ratio_rejected():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("word/document.xml", b"<document>" + b"A" * (2 * 1024 * 1024) + b"</document>")
        zf.writestr("word/styles.xml", "<styles/>")
    with pytest.raises(IngestError) as exc:
        ingestion.parse_docx(buf.getvalue())
    assert "ratio" in str(exc.value).lower() or "uncompressed" in str(exc.value).lower()


def test_xxe_is_rejected_by_defusedxml():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0"?><!DOCTYPE d [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
            "<d>&xxe;</d>",
        )
        zf.writestr("word/styles.xml", "<styles/>")
    with pytest.raises(IngestError):
        ingestion.parse_docx(buf.getvalue())


def test_missing_fields_are_reported_not_silently_dropped():
    blob = make_docx({"Conversion Version": "", "Dosimeter Serial": ""})
    result = ingestion.parse_docx(blob)
    assert any("missing field" in a for a in result.anomalies)
    assert result.fields["conversion_version"] in ("", None)


def test_api_ingest_roundtrip_requires_dpop(service):
    from fastapi.testclient import TestClient

    from radguard.api import create_app
    from radguard.auth import Auth

    app = create_app(service=service, auth=Auth(dev_mode=True))
    with TestClient(app) as client:
        assert client.post("/api/v1/ingest", files={"file": ("r.docx", make_docx())}).status_code == 401
