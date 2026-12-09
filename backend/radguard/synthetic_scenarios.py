"""Add boundary-case scenario workers to the two-decade synthetic dataset.

Scenarios cover below, near, at and above the configured annual limit, an
internal reading above the limit, and a short one-year history.  They use new
names and stable provider-event IDs, so the script can be run again safely.
"""

from __future__ import annotations

import argparse
import os

from .model import CalcStatus
from . import synthetic_seed as base

# name, department, external annual dose, internal annual dose (or None), years
SCENARIOS: list[tuple[str, str, float, float | None, int]] = [
    ("Scenario Nizak", "RADIOTERAPIJA", 0.30, None, 20),
    ("Scenario Umjeren", "KARDIOLOGIJA", 5.00, None, 20),
    ("Scenario Blizu limita", "ANGIO SALA", 18.20, None, 20),
    ("Scenario Na limitu", "ANGIO SALA", 20.00, None, 20),
    ("Scenario Prekoračenje", "ANGIO SALA", 22.50, None, 20),
    ("Scenario Visoko", "NUKLEARNA MEDICINA", 35.00, None, 20),
    ("Scenario Interna visoka", "KARDIOLOGIJA", 1.00, 25.00, 20),
    ("Scenario Kratka istorija", "RADIOTERAPIJA", 0.80, None, 1),
]


def build_scenario_readings() -> list[dict]:
    base.INTERNAL_WORKERS.add("Scenario Interna visoka")
    readings: list[dict] = []
    for index, (person, department, external, internal, years) in enumerate(SCENARIOS, start=101):
        start_year = 2026 - years
        for year in range(start_year, 2026):
            readings.append(
                base._reading(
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
                    base._reading(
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
    parser = argparse.ArgumentParser(description="Add boundary-case scenario workers")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)

    os.environ.setdefault("RADGUARD_SEED", "0")
    from .api import create_app

    service = create_app().state.service
    existing = {r.person_ref for r in service.world.readings.values()}
    readings = build_scenario_readings()
    if not args.force:
        readings = [r for r in readings if r["person_ref"] not in existing]

    imported = 0
    errors: list[str] = []
    for data in readings:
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
        except Exception as exc:  # noqa: BLE001
            errors.append(f"{data['person_ref']} {data['period_start']}: {exc}")

    stats = service.stats()
    print(
        f"Scenario import: {imported} new readings, {len(errors)} errors · "
        f"{stats['readings']} readings / {stats['scopes']} scopes.",
        flush=True,
    )
    for error in errors[:5]:
        print(f"  ! {error}", flush=True)
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
