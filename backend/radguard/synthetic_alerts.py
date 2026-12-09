"""Add synthetic doctors that exercise the 80% / 100% dose-alert thresholds."""

from __future__ import annotations

import argparse
import os

from . import synthetic_seed as base


def _data(index: int, name: str, department: str, value: str) -> dict:
    return base._reading(
        person=name,
        department=department,
        index=index,
        year=2025,
        position="external",
        value=float(value),
        protocol=f"SYN-{index:03d}",
        internal_value=None,
    )


def _complete(service, scope: str, value: str) -> None:
    calc = service.world.calcs.get(scope)
    if calc is not None and calc.status.value == "PendingRecalculation":
        service.complete_recalculation(
            scope, calc.attempt_id, "W1a", actor="rso.worker", value=value
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Add synthetic dose-alert scenarios")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)

    os.environ.setdefault("RADGUARD_SEED", "0")
    from .api import create_app

    service = create_app().state.service
    existing = {r.person_ref for r in service.world.readings.values()}
    scenarios = [
        (207, "Scenario Blizu 80", "KARDIOLOGIJA", "16.20"),
        (208, "Scenario Blizu 95", "ANGIO SALA", "19.00"),
        (209, "Scenario Dostignut limit", "NUKLEARNA MEDICINA", "20.00"),
        (210, "Scenario Prekoracen limit", "RADIOTERAPIJA", "22.00"),
    ]
    created: list[str] = []
    for index, name, department, value in scenarios:
        if not args.force and name in existing:
            continue
        result = service.receive_reading(_data(index, name, department, value), actor="rso")
        _complete(service, result["scope"], value)
        created.append(name)

    stats = service.stats()
    print(
        f"Alert scenarios created: {len(created)} · "
        f"{stats['readings']} readings / {stats['scopes']} scopes.",
        flush=True,
    )
    for name in created:
        print(f"  + {name}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
