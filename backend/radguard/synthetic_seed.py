"""Generate a two-decade synthetic occupational-dosimetry dataset.

The dataset is intentionally unrelated to the CETI/KBC sample names.  It is
used to exercise long histories: annual external readings from 2006 through
2025, with internal dosimeter readings for a subset of workers.

Run it against a fresh ``radguard`` database with::

    python -m radguard.synthetic_seed

The script refuses to append to a non-empty world unless ``--force`` is given.
"""

from __future__ import annotations

import argparse
import hashlib
import os
import random
from datetime import date
from typing import Any

from .model import CalcStatus, utcnow

YEARS = range(2006, 2026)
PROVIDER = "Sintetički CETI arhiv"
SOURCE_FILE = "synthetic_20y.csv"

DEPARTMENT_BASE = {
    "RADIOTERAPIJA": 0.9,
    "KARDIOLOGIJA": 1.4,
    "ANGIO SALA": 2.2,
    "NUKLEARNA MEDICINA": 1.1,
    "ORTOPEDIJA": 0.6,
    "OPERACIONI BLOK": 0.8,
    "GRUDNA HIRURGIJA": 0.7,
    "GASTROENTEROLOGIJA": 0.5,
}

# Full names deliberately do not match the current CETI/KBC sample.
PEOPLE: list[tuple[str, str]] = [
    ("Vuk Đukanović", "RADIOTERAPIJA"),
    ("Marija Perović", "RADIOTERAPIJA"),
    ("Luka Vuković", "RADIOTERAPIJA"),
    ("Jovana Raičević", "KARDIOLOGIJA"),
    ("Stefan Kovačević", "KARDIOLOGIJA"),
    ("Milica Božović", "KARDIOLOGIJA"),
    ("Nikola Jovanović", "ANGIO SALA"),
    ("Ivana Krivokapić", "ANGIO SALA"),
    ("Petar Radojević", "ANGIO SALA"),
    ("Sara Bošković", "NUKLEARNA MEDICINA"),
    ("Filip Đurišić", "NUKLEARNA MEDICINA"),
    ("Anja Ćetković", "NUKLEARNA MEDICINA"),
    ("Marko Vujović", "ORTOPEDIJA"),
    ("Nina Pavićević", "ORTOPEDIJA"),
    ("Aleksa Knežević", "OPERACIONI BLOK"),
    ("Teodora Bulatović", "OPERACIONI BLOK"),
    ("Danilo Drašković", "GRUDNA HIRURGIJA"),
    ("Ksenija Peković", "GRUDNA HIRURGIJA"),
    ("Lazar Šoć", "GASTROENTEROLOGIJA"),
    ("Maša Hadžić", "GASTROENTEROLOGIJA"),
    ("Vojin Lalić", "KARDIOLOGIJA"),
    ("Iva Šaranović", "ANGIO SALA"),
    ("Uroš Kontić", "NUKLEARNA MEDICINA"),
    ("Lejla Muratović", "RADIOTERAPIJA"),
]

INTERNAL_WORKERS = {
    "Jovana Raičević",
    "Stefan Kovačević",
    "Nikola Jovanović",
    "Ivana Krivokapić",
    "Iva Šaranović",
    "Uroš Kontić",
}


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _reading(
    *,
    person: str,
    department: str,
    index: int,
    year: int,
    position: str,
    value: float,
    protocol: str,
    internal_value: float | None,
) -> dict[str, Any]:
    badge = f"CETI-SYN-{index:03d}" if position == "external" else f"CETI-INT-SYN-{index:03d}"
    internal_protocol = f"SYN-INT-{index:03d}" if person in INTERNAL_WORKERS else None
    event_key = f"synthetic|{person}|{year}|{position}|{protocol}"
    cumulative = round(value, 2)
    evidence = {
        "dosimeter_serial": f"SYN-DOS-{index:03d}" if position == "external" else f"SYN-INT-{index:03d}",
        "conversion_version": "syn-1.0",
        "source_document_hash": _hash(f"synthetic|{person}|{year}|{position}"),
        "report_number": f"SYN-{year}-{index:03d}",
        "report_date": f"{year}-12-31",
        "institution": "SINTETIČKI DEMO CENTAR",
        "contract": "SYNTH-20Y",
        "method": "Sintetički generisani podaci",
        "instrument": "SYNTH-TLD-4500",
        "uncertainty": "5 % (k=2)",
        "department": department,
        "protocol": protocol,
        "position": position,
        "cumulative_dose_mSv": cumulative,
        "internal_protocol": internal_protocol,
        "internal_dose_mSv": internal_value,
        "internal_cumulative_mSv": internal_value,
        "external_protocol": f"SYN-{index:03d}" if position == "internal" else protocol,
        "external_dose_mSv": None if position == "internal" else cumulative,
        "external_cumulative_mSv": None if position == "internal" else cumulative,
        "estimate_mSv": round(value + (internal_value or 0), 2),
        "status": None,
        "source_file": SOURCE_FILE,
        "row_index": year - 2006,
        "exposure_period_text": f"01.01.{year}. – 31.12.{year}.",
        "imported_at": utcnow().isoformat(),
    }
    return {
        "badge_id": badge,
        "person_ref": person,
        "quantity": "Hp(10)",
        "placement": "internal" if position == "internal" else "chest",
        "period_start": f"{year}-01-01",
        "period_end": f"{year}-12-31",
        "value": f"{value:.2f}",
        "unit": "mSv",
        "provider": PROVIDER,
        "provider_event_id": "syn-" + _hash(event_key)[:24],
        "source_kind": "legacy_doc",
        "evidence": evidence,
    }


def generate_readings() -> list[dict[str, Any]]:
    rng = random.Random(20261209)
    readings: list[dict[str, Any]] = []
    for index, (person, department) in enumerate(PEOPLE, start=1):
        base = DEPARTMENT_BASE[department]
        person_factor = rng.uniform(0.65, 1.35)
        for year in YEARS:
            trend = 1.0 + 0.006 * (year - 2006)
            external = round(
                max(0.05, base * person_factor * rng.uniform(0.75, 1.25) * trend), 2
            )
            internal = None
            if person in INTERNAL_WORKERS:
                internal = round(max(0.02, external * rng.uniform(0.08, 0.22)), 2)
            readings.append(
                _reading(
                    person=person,
                    department=department,
                    index=index,
                    year=year,
                    position="external",
                    value=external,
                    protocol=f"SYN-{index:03d}",
                    internal_value=internal,
                )
            )
            if internal is not None:
                readings.append(
                    _reading(
                        person=person,
                        department=department,
                        index=index,
                        year=year,
                        position="internal",
                        value=internal,
                        protocol=f"SYN-INT-{index:03d}",
                        internal_value=internal,
                    )
                )
    return readings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Seed two decades of synthetic dosimetry data")
    parser.add_argument("--force", action="store_true", help="append even if readings exist")
    args = parser.parse_args(argv)

    os.environ.setdefault("RADGUARD_SEED", "0")
    from .api import create_app

    app = create_app()
    service = app.state.service
    if service.world.readings and not args.force:
        print(
            f"Refusing to seed: {len(service.world.readings)} readings already exist. "
            "Use a fresh database or --force.",
            flush=True,
        )
        return 2

    readings = generate_readings()
    print(
        f"Generating {len(readings)} readings for {len(PEOPLE)} people, "
        f"{YEARS.start}–{YEARS.stop - 1}.",
        flush=True,
    )
    imported = 0
    errors: list[str] = []
    for position, data in enumerate(readings, start=1):
        try:
            result = service.receive_reading(data, actor="rso")
            facts = result.get("facts", [])
            if "dedup.duplicate_suppressed" in facts or "dedup.collision_detected" in facts:
                continue
            imported += 1
            scope = result.get("scope")
            if scope:
                calc = service.world.calcs.get(scope)
                if calc is not None and calc.status is CalcStatus.PENDING:
                    service.complete_recalculation(
                        scope,
                        calc.attempt_id,
                        "W1a",
                        actor="rso.worker",
                        value=data["value"],
                    )
        except Exception as exc:  # noqa: BLE001 - report and continue
            errors.append(f"{data['person_ref']} {data['period_start']}: {exc}")
        if position % 50 == 0:
            print(f"  {position}/{len(readings)} · imported {imported}", flush=True)

    stats = service.stats()
    print(
        f"Done: {imported} imported, {len(errors)} errors · "
        f"{stats['readings']} readings / {stats['scopes']} scopes / {stats['facts']} facts.",
        flush=True,
    )
    for error in errors[:10]:
        print(f"  ! {error}", flush=True)
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
