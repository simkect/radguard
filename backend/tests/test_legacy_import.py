from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from radguard.api import create_app
from radguard.auth import Auth
from radguard.forecast import forecast
from radguard.legacy_import import build_reading_data, import_report, parse_html


@pytest.fixture()
def api_client(service):
    return TestClient(create_app(service=service, auth=Auth(dev_mode=True)))


def report_html(
    *,
    report_number: str,
    start: str,
    end: str,
    dose: str = "0.10",
    person: str = "Aris Alković",
    department: str = "RADIOTERAPIJA",
    internal: bool = False,
) -> str:
    internal_row = (
        f'<tr><td></td><td>{person} – Unutrašnji</td><td>2/07</td><td>0.09</td><td>0.09</td></tr>'
        if internal
        else ""
    )
    return f"""<html><body>
    <table>
      <tr><td>Broj izvještaja</td><td>{report_number}</td></tr>
      <tr><td>Datum izdavanja izvještaja</td><td>02.03.2018.</td></tr>
      <tr><td>Naziv ustanove</td><td>KLINIČKI CENTAR CRNE GORE</td></tr>
      <tr><td>Vrijeme izlaganja dozimetara</td><td>Od {start} do {end}.</td></tr>
    </table>
    <table>
      <tr><td>{department}</td></tr>
      <tr><td>Br.</td><td>Ime i Prezime</td><td>Br. Protokola CETI</td>
          <td>Lični ekvivalent doze Hp(10) (mSv)</td>
          <td>Kumulativna doza u toku godine (mSv)</td></tr>
      <tr><td>1</td><td>{person} – Spoljašnji</td><td>1/07</td><td>{dose}</td><td>{dose}</td></tr>
      {internal_row}
      <tr><td></td><td>Procjena: 0.11</td><td>0.11</td></tr>
      <tr><td>2</td><td>Bez doze</td><td>3/07</td><td>Porodiljsko</td><td>/</td></tr>
    </table>
    </body></html>"""


def write_report(tmp_path: Path, name: str, **kwargs) -> Path:
    path = tmp_path / name
    path.write_text(report_html(**kwargs), encoding="utf-8")
    return path


def test_parse_report_uses_every_field() -> None:
    parsed = parse_html(
        report_html(report_number="R-1", start="09.01.2018.", end="09.02.2018.", internal=True),
        "R-1.html",
        "abc123",
    )
    assert parsed.period_start == "2018-01-09"
    assert parsed.period_end == "2018-02-09"
    assert parsed.departments == ["RADIOTERAPIJA"]
    assert parsed.meta["institution"] == "KLINIČKI CENTAR CRNE GORE"
    external = next(row for row in parsed.rows if row.position == "external")
    assert external.base_name == "Aris Alković"
    assert external.protocol == "1/07"
    assert external.dose_mSv == 0.10
    assert external.internal_protocol == "2/07"
    assert external.internal_dose_mSv == 0.09
    assert external.estimate_mSv == 0.11
    skipped = next(row for row in parsed.rows if row.base_name == "Bez doze")
    assert skipped.dose_mSv is None

    data = build_reading_data(parsed, external)
    assert data is not None
    assert data["provider_event_id"].startswith("ceti-")
    assert data["evidence"]["report_number"] == "R-1"
    assert data["evidence"]["internal_dose_mSv"] == 0.09
    assert data["evidence"]["estimate_mSv"] == 0.11
    assert data["evidence"]["cumulative_dose_mSv"] == 0.10


def test_import_report_three_periods_enables_fallback_forecast(service, tmp_path: Path, monkeypatch) -> None:
    import radguard.forecast as forecast_module

    monkeypatch.setattr(forecast_module, "_load_ml_model", lambda: None)
    files = [
        ("2018-01.html", "R-1", "09.01.2018.", "09.02.2018.", "0.10"),
        ("2018-03.html", "R-2", "09.03.2018.", "09.04.2018.", "0.12"),
        ("2018-05.html", "R-3", "09.05.2018.", "09.06.2018.", "0.14"),
    ]
    for name, number, start, end, dose in files:
        path = write_report(
            tmp_path, name, report_number=number, start=start, end=end, dose=dose
        )
        summary = import_report(service, path, actor="test.import")
        assert summary["imported"] == 1, summary

    service.world.config.forecasts_enabled = True
    views = service.scope_views()
    scopes = [
        v for v in views
        if v["person_ref"] == "Aris Alković" and v["active_reading"]["period"]["start"] == "2018-05-09"
    ]
    assert scopes, [v["key"] for v in views]
    result = forecast(service, scopes[0]["key"])
    assert result["available"] is True
    assert result["fallback"] is True
    assert result["limited_history"] is False
    assert result["history_count"] == 3
    assert result["model_version"] == "det-fallback-v1"
    assert result["projection"]["value"] == pytest.approx(0.126, abs=1e-9)


def test_single_import_is_visible_as_limited_history(service, tmp_path: Path) -> None:
    path = write_report(
        tmp_path,
        "one.html",
        report_number="R-ONE",
        start="09.01.2018.",
        end="09.02.2018.",
        dose="0.10",
    )
    summary = import_report(service, path, actor="test.import")
    assert summary["imported"] == 1, summary
    service.world.config.forecasts_enabled = True
    view = next(v for v in service.scope_views() if v["person_ref"] == "Aris Alković")
    result = forecast(service, view["key"])
    assert result["available"] is True
    assert result["limited_history"] is True
    assert result["history_count"] == 1
    assert result["projection"]["value"] == 0.1
    assert result["uncertainty"]["label"] == "last reading"


def test_legacy_doc_upload_route(monkeypatch, api_client, service) -> None:
    from radguard import legacy_import
    from test_api import Dpop

    parsed = parse_html(
        report_html(report_number="UP-1", start="09.01.2018.", end="09.02.2018."),
        "upload.doc",
        "hash-upload",
    )
    monkeypatch.setattr(
        legacy_import, "read_report_bytes", lambda payload, filename: parsed
    )
    dpop = Dpop(api_client)
    files = {
        "file": (
            "report.doc",
            b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"0" * 64,
            "application/msword",
        )
    }
    response = api_client.post(
        "/api/v1/ingest/legacy-doc",
        headers=dpop.headers("POST", "/api/v1/ingest/legacy-doc"),
        files=files,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["imported"] == 1
    assert body["period"] == ["2018-01-09", "2018-02-09"]
    assert body["scopes"]


def test_legacy_doc_upload_rejects_bad_container(api_client) -> None:
    from test_api import Dpop

    dpop = Dpop(api_client)
    response = api_client.post(
        "/api/v1/ingest/legacy-doc",
        headers=dpop.headers("POST", "/api/v1/ingest/legacy-doc"),
        files={"file": ("report.doc", b"not-an-ole2-file", "application/msword")},
    )
    assert response.status_code == 422


def test_legacy_doc_upload_requires_ingest_role(api_client) -> None:
    from test_api import Dpop

    physician = Dpop(api_client, role="physician")
    response = api_client.post(
        "/api/v1/ingest/legacy-doc",
        headers=physician.headers("POST", "/api/v1/ingest/legacy-doc"),
        files={
            "file": (
                "report.doc",
                b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"0" * 64,
                "application/msword",
            )
        },
    )
    assert response.status_code == 403


def test_import_report_creates_internal_and_external_readings(service, tmp_path: Path) -> None:
    path = write_report(
        tmp_path,
        "both.html",
        report_number="R-BOTH",
        start="09.01.2018.",
        end="09.02.2018.",
        dose="0.10",
        internal=True,
    )
    summary = import_report(service, path, actor="test.import")
    assert summary["imported"] == 2, summary
    assert summary["internal_imported"] == 1, summary

    views = [
        v for v in service.scope_views()
        if v["person_ref"] == "Aris Alković"
        and v["active_reading"]["period"]["start"] == "2018-01-09"
    ]
    assert len(views) == 2, views
    by_badge = {
        v["active_reading"]["badge_id"]: v for v in views
    }
    assert "CETI-INT-2/07" in by_badge
    assert "CETI-1/07" in by_badge
    assert by_badge["CETI-INT-2/07"]["active_reading"]["placement"] == "internal"

    internal = by_badge["CETI-INT-2/07"]
    service.world.config.forecasts_enabled = True
    result = forecast(service, internal["key"])
    assert result["available"] is False
    assert result["model_not_applicable"] is True
    assert "internal dosimeter" in result["reason"]
