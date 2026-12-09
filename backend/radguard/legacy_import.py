"""Batch import of legacy CETI / KBC .doc dosimetry reports.

The source reports are binary Word documents with a metadata table and seven
five-column department tables (row number, name, CETI protocol, Hp(10) dose,
cumulative annual dose).  ``textutil`` (macOS) or LibreOffice converts the
container to HTML; the HTML tables are then parsed structurally so merged cells,
``Spoljašnji``/``Unutrašnji`` pairs, ``Procjena`` estimates and ``/`` gaps are
handled without guessing.

The importer is idempotent: each logical report row maps to a stable
``provider_event_id`` derived from the report number, department, person,
protocol and period.  Re-running a file emits ``dedup.duplicate_suppressed``
instead of double-counting.

Usage::

    cd backend
    ../.venv/bin/python -m radguard.legacy_import --path "/path/to/reports" --glob "*.doc"
    ../.venv/bin/python -m radguard.legacy_import --path "one report.doc" --dry-run

The backend must be restarted after an import so its in-memory projection picks
up the new facts.
"""
from __future__ import annotations

import argparse
import hashlib
import html as html_module
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import date, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Iterable

from .model import CalcStatus, utcnow

PROVIDER = "CETI Podgorica"
QUANTITY = "Hp(10)"
PLACEMENT = "chest"
ACTOR_DEFAULT = "import.ceti"

META_LABELS = {
    "Vrsta ispitivanja": "test_type",
    "Metoda ispitivanja": "method",
    "Broj izvještaja": "report_number",
    "Datum izdavanja izvještaja": "issued",
    "Naziv ustanove": "institution",
    "Broj ugovora": "contract",
    "Odgovorno lice": "responsible",
    "Vrijeme izlaganja dozimetara": "exposure_text",
    "Adresa": "address",
    "Telefon/Fax.": "phone",
    "Telefon/Fax": "phone",
    "Instrument": "instrument",
    "Mjerna nesigurnost": "uncertainty",
}

MONTHS = {
    "januar": 1,
    "februar": 2,
    "mart": 3,
    "april": 4,
    "maj": 5,
    "jun": 6,
    "jul": 7,
    "avgust": 8,
    "septembar": 9,
    "oktobar": 10,
    "novembar": 11,
    "decembar": 12,
}

DATE_RE = re.compile(r"(\d{1,2})\.\s*(\d{1,2})\.\s*(\d{4})\.?")
PROTOCOL_RE = re.compile(r"^\d+\s*/\s*(?:[A-Za-z]{1,3}\s*/\s*)?\d+$")
INTERNAL_RE = re.compile(
    r"[–\-]\s*(Spoljašnji|Spoljašnja|Unutrašnji|Unutrašnja|Unutrasnji|Unutrasnja)\s*$",
    re.IGNORECASE,
)


@dataclass
class ParsedRow:
    department: str
    base_name: str
    position: str
    protocol: str
    dose_mSv: float | None
    cumulative_mSv: float | None
    internal_protocol: str = ""
    internal_dose_mSv: float | None = None
    internal_cumulative_mSv: float | None = None
    estimate_mSv: float | None = None
    status: str | None = None
    row_index: int = 0
    raw: list[str] = field(default_factory=list)


@dataclass
class ParsedReport:
    source_file: str
    sha256: str
    meta: dict[str, str]
    period_start: str
    period_end: str
    rows: list[ParsedRow]
    departments: list[str]


def _clean(value: str) -> str:
    return " ".join((value or "").replace("\xa0", " ").split())


def _is_name(value: str) -> bool:
    if not value:
        return False
    low = value.casefold()
    if "ime i prezime" in low or low.startswith("procjena"):
        return False
    return bool(re.search(r"[A-Za-zŠĐČĆŽšđčćž]", value))


def _normalize_number(value: str) -> float | None:
    raw = _clean(value).replace(",", ".")
    if raw in {"", "/", "-", "–", "—"}:
        return None
    # Reports occasionally drop the decimal point: "014" means 0.14 mSv.
    if re.fullmatch(r"0\d{2}", raw):
        raw = f"0.{raw[-2:]}"
    try:
        number = float(raw)
    except ValueError:
        return None
    if number < 0 or number > 1000:
        return None
    return number


class _TableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.tables: list[list[list[str]]] = []
        self._rows: list[list[str]] = []
        self._row: list[str] | None = None
        self._cell: list[str] | None = None
        self._in_table = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "table":
            self._in_table = True
            self._rows = []
        elif tag == "tr" and self._in_table:
            self._row = []
        elif tag in ("td", "th") and self._in_table:
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th") and self._cell is not None:
            if self._row is not None:
                self._row.append(_clean("".join(self._cell)))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            if any(self._row):
                self._rows.append(self._row)
            self._row = None
        elif tag == "table" and self._in_table:
            if self._rows:
                self.tables.append(self._rows)
            self._in_table = False

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)


def convert_to_html(path: Path) -> str:
    """Convert .doc/.docx to HTML using textutil (macOS) or LibreOffice."""
    suffix = path.suffix.lower()
    if suffix in {".html", ".htm"}:
        return path.read_text(encoding="utf-8", errors="replace")

    with tempfile.TemporaryDirectory(prefix="radguard-legacy-") as tmp:
        tmp_path = Path(tmp)
        if shutil.which("textutil"):
            output = tmp_path / "report.html"
            subprocess.run(
                ["textutil", "-convert", "html", "-output", str(output), str(path)],
                check=True,
                capture_output=True,
                timeout=60,
            )
        elif shutil.which("libreoffice") or shutil.which("soffice"):
            binary = shutil.which("libreoffice") or shutil.which("soffice")
            subprocess.run(
                [binary, "--headless", "--convert-to", "html", "--outdir", str(tmp_path), str(path)],
                check=True,
                capture_output=True,
                timeout=90,
            )
            candidates = list(tmp_path.glob("*.html"))
            if not candidates:
                raise RuntimeError("LibreOffice produced no HTML output")
            output = candidates[0]
        else:
            raise RuntimeError(
                "No .doc converter found. Install LibreOffice or run on macOS (textutil)."
            )
        return output.read_text(encoding="utf-8", errors="replace")


def _parse_data_rows(rows: list[list[str]], department: str) -> list[ParsedRow]:
    parsed: list[ParsedRow] = []
    current: ParsedRow | None = None
    for index, cells in enumerate(rows):
        if not any(cells):
            continue
        # merged estimate rows: a cell contains "Procjena: 0.09"
        estimate_cell = next((cell for cell in cells if _clean(cell).casefold().startswith("procjena")), None)
        if estimate_cell is not None:
            if current is not None:
                value = _normalize_number(estimate_cell.split(":", 1)[-1])
                if value is not None:
                    current.estimate_mSv = value
            continue
        if any("ime i prezime" in _clean(cell).casefold() for cell in cells):
            continue

        name_index = next((i for i, cell in enumerate(cells) if _is_name(cell)), None)
        if name_index is None:
            continue
        name = _clean(cells[name_index])
        rest = cells[name_index + 1 :]

        position = "external"
        match = INTERNAL_RE.search(name)
        if match:
            position = "internal" if match.group(1).casefold().startswith("unutr") else "external"
            name = name[: match.start()].strip()

        protocol = ""
        values: list[str] = []
        for cell in rest:
            if not protocol and PROTOCOL_RE.match(_clean(cell)):
                protocol = _clean(cell)
            else:
                values.append(_clean(cell))

        dose = _normalize_number(values[0]) if values else None
        cumulative = _normalize_number(values[1]) if len(values) > 1 else None
        status = None
        if dose is None and values:
            status = values[0] or None

        if (
            position == "internal"
            and current is not None
            and current.base_name.casefold() == name.casefold()
        ):
            current.internal_protocol = protocol or current.internal_protocol
            current.internal_dose_mSv = dose if dose is not None else current.internal_dose_mSv
            current.internal_cumulative_mSv = (
                cumulative if cumulative is not None else current.internal_cumulative_mSv
            )
            if current.dose_mSv is None and dose is not None:
                current.dose_mSv = dose
                current.cumulative_mSv = cumulative
                current.protocol = protocol
                current.status = status
            continue

        if (
            position == "external"
            and current is not None
            and current.base_name.casefold() == name.casefold()
            and current.dose_mSv is None
        ):
            current.protocol = protocol
            current.dose_mSv = dose
            current.cumulative_mSv = cumulative
            current.status = status
            continue

        current = ParsedRow(
            department=department,
            base_name=name,
            position=position,
            protocol=protocol,
            dose_mSv=dose,
            cumulative_mSv=cumulative,
            status=status,
            row_index=index,
            raw=list(cells),
        )
        parsed.append(current)
    return parsed


def parse_html(html_text: str, source_file: str, sha256: str) -> ParsedReport:
    parser = _TableParser()
    parser.feed(html_text)

    meta: dict[str, str] = {}
    data_tables: list[list[list[str]]] = []
    for table in parser.tables:
        has_header = any(
            any("ime i prezime" in _clean(cell).casefold() for cell in row) for row in table
        )
        if has_header:
            data_tables.append(table)
            continue
        for row in table:
            if len(row) >= 2:
                label = _clean(row[0])
                value = _clean(row[1])
                if label in META_LABELS and value:
                    meta[META_LABELS[label]] = value

    rows: list[ParsedRow] = []
    departments: list[str] = []
    for table in data_tables:
        header_index = next(
            (i for i, row in enumerate(table) if any("ime i prezime" in _clean(c).casefold() for c in row)),
            0,
        )
        department = ""
        for prior in reversed(table[:header_index]):
            if prior and _clean(prior[0]):
                department = _clean(prior[0])
                break
        if not department:
            department = "NEPOZNATO"
        departments.append(department)
        rows.extend(_parse_data_rows(table[header_index + 1 :], department))

    period_start, period_end = derive_period(meta, source_file)
    return ParsedReport(
        source_file=source_file,
        sha256=sha256,
        meta=meta,
        period_start=period_start,
        period_end=period_end,
        rows=rows,
        departments=departments,
    )


def _dates_in(text: str) -> list[date]:
    dates: list[date] = []
    for day, month, year in DATE_RE.findall(text or ""):
        try:
            dates.append(date(int(year), int(month), int(day)))
        except ValueError:
            continue
    return dates


def _last_day(year: int, month: int) -> date:
    if month == 12:
        return date(year, 12, 31)
    return date(year, month + 1, 1) - (date(year, month + 1, 1) - date(year, month, 1))


def derive_period(meta: dict[str, str], source_file: str) -> tuple[str, str]:
    exposure = meta.get("exposure_text", "")
    dates = _dates_in(exposure)
    if len(dates) >= 2:
        start, end = dates[0], dates[-1]
        if start > end:
            start, end = end, start
        if (end - start).days <= 120:
            return start.isoformat(), end.isoformat()
        # Common legacy typo: the start year is one year behind the end year.
        if start.year < end.year and start.replace(year=end.year) <= end:
            corrected = start.replace(year=end.year)
            if (end - corrected).days <= 120:
                return corrected.isoformat(), end.isoformat()

    filename = Path(source_file).stem.casefold()
    found = [(MONTHS[name], int(year)) for name, year in re.findall(
        r"(januar|februar|mart|april|maj|jun|jul|avgust|septembar|oktobar|novembar|decembar)\s*(20\d{2})",
        filename,
    )]
    if found:
        start_month, start_year = found[0]
        end_month, end_year = found[-1]
        return (
            date(start_year, start_month, 1).isoformat(),
            _last_day(end_year, end_month).isoformat(),
        )

    issued = _dates_in(meta.get("issued", ""))
    if issued:
        point = issued[0]
        return date(point.year, point.month, 1).isoformat(), _last_day(point.year, point.month).isoformat()

    raise ValueError(f"could not derive an exposure period for {source_file}")


def _slug(value: str) -> str:
    text = re.sub(r"[^A-Za-z0-9ŠĐČĆŽšđčćž]+", "-", value).strip("-")
    return text[:48] or "unknown"


def build_reading_data(
    report: ParsedReport, row: ParsedRow, position: str = "external"
) -> dict[str, Any] | None:
    if position == "internal":
        dose = row.internal_dose_mSv
        cumulative = row.internal_cumulative_mSv
        protocol = row.internal_protocol
        if row.position == "internal":
            dose = dose if dose is not None else row.dose_mSv
            cumulative = cumulative if cumulative is not None else row.cumulative_mSv
            protocol = protocol or row.protocol
        if dose is None:
            return None
        badge = f"CETI-INT-{protocol}" if protocol else f"CETI-INT-{_slug(row.base_name)}"
    else:
        if row.dose_mSv is None:
            return None
        dose = row.dose_mSv
        cumulative = row.cumulative_mSv
        protocol = row.protocol
        badge = f"CETI-{protocol}" if protocol else f"CETI-{_slug(row.base_name)}"
    event_key = "|".join(
        [
            report.meta.get("report_number", ""),
            report.source_file,
            report.period_start,
            report.period_end,
            row.department,
            row.base_name,
            protocol or "",
            *(["internal"] if position == "internal" else []),
        ]
    )
    provider_event_id = "ceti-" + hashlib.sha256(event_key.encode("utf-8")).hexdigest()[:24]
    evidence = {
        "dosimeter_serial": protocol or f"CETI-{_slug(row.base_name)}",
        "conversion_version": f"ceti-{report.period_start[:4]}",
        "source_document_hash": report.sha256,
        "report_number": report.meta.get("report_number"),
        "report_date": report.meta.get("issued"),
        "institution": report.meta.get("institution"),
        "contract": report.meta.get("contract"),
        "method": report.meta.get("method"),
        "instrument": report.meta.get("instrument", "HARSHAW 4500 TLD Reader"),
        "uncertainty": report.meta.get("uncertainty", "42 % (k=2)"),
        "department": row.department,
        "protocol": protocol,
        "position": position,
        "cumulative_dose_mSv": cumulative,
        "internal_protocol": row.internal_protocol or None,
        "internal_dose_mSv": row.internal_dose_mSv,
        "internal_cumulative_mSv": row.internal_cumulative_mSv,
        "external_protocol": row.protocol or None,
        "external_dose_mSv": row.dose_mSv,
        "external_cumulative_mSv": row.cumulative_mSv,
        "estimate_mSv": row.estimate_mSv,
        "status": row.status,
        "source_file": report.source_file,
        "row_index": row.row_index,
        "exposure_period_text": report.meta.get("exposure_text"),
        "imported_at": utcnow().isoformat(),
    }
    return {
        "badge_id": badge,
        "person_ref": row.base_name,
        "quantity": QUANTITY,
        "placement": "internal" if position == "internal" else PLACEMENT,
        "period_start": report.period_start,
        "period_end": report.period_end,
        "value": f"{dose:.2f}",
        "unit": "mSv",
        "provider": PROVIDER,
        "provider_event_id": provider_event_id,
        "source_kind": "legacy_doc",
        "evidence": evidence,
    }


def read_report(path: Path) -> ParsedReport:
    return read_report_bytes(path.read_bytes(), path.name)


def read_report_bytes(payload: bytes, filename: str) -> ParsedReport:
    digest = hashlib.sha256(payload).hexdigest()
    suffix = Path(filename).suffix or ".doc"
    with tempfile.TemporaryDirectory(prefix="radguard-legacy-upload-") as tmp:
        path = Path(tmp) / f"report{suffix}"
        path.write_bytes(payload)
        html_text = convert_to_html(path)
    return parse_html(html_text, filename, digest)


def row_readings(row: ParsedRow) -> list[tuple[ParsedRow, str]]:
    """Return the reading positions carried by one parsed row.

    A row may carry an external dosimeter value, an internal dosimeter value,
    or both.  The internal value is a distinct reading, not a field to hide on
    the external one.
    """
    readings: list[tuple[ParsedRow, str]] = []
    if row.position == "internal":
        if row.dose_mSv is not None or row.internal_dose_mSv is not None:
            readings.append((row, "internal"))
        return readings
    if row.dose_mSv is not None:
        readings.append((row, "external"))
    if row.internal_dose_mSv is not None:
        readings.append((row, "internal"))
    return readings


def import_parsed_report(
    service,
    report: ParsedReport,
    *,
    actor: str = ACTOR_DEFAULT,
    dry_run: bool = False,
) -> dict[str, Any]:
    candidates: list[tuple[ParsedRow, str]] = [
        reading for row in report.rows for reading in row_readings(row)
    ]
    skipped_rows = sum(1 for row in report.rows if not row_readings(row))
    summary: dict[str, Any] = {
        "file": report.source_file,
        "period": [report.period_start, report.period_end],
        "departments": report.departments,
        "people": len({row.base_name for row in report.rows}),
        "rows": len(report.rows),
        "eligible": len(candidates),
        "imported": 0,
        "duplicates": 0,
        "skipped": skipped_rows,
        "internal_imported": 0,
        "internal_duplicates": 0,
        "errors": [],
        "scopes": [],
    }
    if dry_run:
        return summary

    for row, position in candidates:
        data = build_reading_data(report, row, position)
        if data is None:
            summary["skipped"] += 1
            continue
        try:
            result = service.receive_reading(data, actor=actor)
        except Exception as exc:  # noqa: BLE001 - one bad row must not abort a batch
            summary["errors"].append(f"{row.base_name}: {exc}")
            continue
        facts = result.get("facts", [])
        if "dedup.duplicate_suppressed" in facts or "dedup.collision_detected" in facts:
            summary["duplicates"] += 1
            if position == "internal":
                summary["internal_duplicates"] += 1
            continue
        summary["imported"] += 1
        if position == "internal":
            summary["internal_imported"] += 1
        scope = result.get("scope")
        reading_id = result.get("reading_id")
        if scope and len(summary["scopes"]) < 20:
            summary["scopes"].append(scope)
        if scope and reading_id:
            calc = service.world.calcs.get(scope)
            if calc is not None and calc.status is CalcStatus.PENDING:
                try:
                    service.complete_recalculation(
                        scope,
                        calc.attempt_id,
                        "W1a",
                        actor=f"{actor}.worker",
                        value=data["value"],
                    )
                except Exception as exc:  # noqa: BLE001
                    summary["errors"].append(f"{row.base_name} recalculation: {exc}")
    return summary


def import_report(
    service,
    path: Path,
    *,
    actor: str = ACTOR_DEFAULT,
    dry_run: bool = False,
) -> dict[str, Any]:
    report = read_report(path)
    return import_parsed_report(service, report, actor=actor, dry_run=dry_run)


def expand_paths(path: Path, pattern: str) -> list[Path]:
    if path.is_dir():
        return sorted(p for p in path.rglob(pattern) if p.is_file() and not p.name.startswith("~$"))
    if any(char in str(path) for char in "*?["):
        return sorted(p for p in path.parent.glob(path.name) if p.is_file())
    return [path] if path.is_file() else []


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Import legacy CETI/KBC dosimetry reports")
    parser.add_argument("--path", required=True, help="report file, directory or glob")
    parser.add_argument("--glob", default="*.doc", help="pattern used when --path is a directory")
    parser.add_argument("--limit", type=int, default=None, help="import at most N files")
    parser.add_argument("--dry-run", action="store_true", help="parse and report without writing")
    parser.add_argument("--actor", default=ACTOR_DEFAULT)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)

    paths = expand_paths(Path(args.path).expanduser(), args.glob)
    if args.limit is not None:
        paths = paths[: args.limit]
    if not paths:
        print("No matching files.", file=sys.stderr)
        return 1

    service = None
    if not args.dry_run:
        os.environ.setdefault("RADGUARD_SEED", "0")
        from .api import create_app

        app = create_app()
        service = app.state.service

    totals = {"files": 0, "imported": 0, "duplicates": 0, "skipped": 0, "errors": 0}
    for path in paths:
        try:
            summary = import_report(service, path, actor=args.actor, dry_run=args.dry_run)
        except Exception as exc:  # noqa: BLE001
            totals["errors"] += 1
            print(f"[error] {path.name}: {exc}", file=sys.stderr, flush=True)
            continue
        totals["files"] += 1
        totals["imported"] += summary["imported"]
        totals["duplicates"] += summary["duplicates"]
        totals["skipped"] += summary["skipped"]
        totals["errors"] += len(summary["errors"])
        if not args.quiet:
            print(
                f"{path.name}: {summary['imported']} imported, "
                f"{summary['duplicates']} duplicate, {summary['skipped']} without dose, "
                f"{len(summary['errors'])} errors · {summary['period'][0]}..{summary['period'][1]}",
                flush=True,
            )
            for error in summary["errors"][:5]:
                print(f"  ! {error}", file=sys.stderr, flush=True)

    print(
        f"Done: {totals['files']} files, {totals['imported']} readings imported, "
        f"{totals['duplicates']} duplicates, {totals['skipped']} skipped, {totals['errors']} errors.",
        flush=True,
    )
    return 0 if totals["errors"] == 0 else 2


if __name__ == "__main__":
    raise SystemExit(main())
