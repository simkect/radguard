"""Create visible anomaly cases for the synthetic demo.

Adds five short, clearly named scenario workers:

* disputed external reading
* excluded external reading
* competing lineages
* quarantined lineage
* pending recalculation
* a notification escalation on the excluded scope

The script is append-only and idempotent by person name.
"""

from __future__ import annotations

import argparse
import os

from . import synthetic_seed as base


def _data(index: int, name: str, department: str = "KARDIOLOGIJA", value: str = "0.90") -> dict:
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
    parser = argparse.ArgumentParser(description="Add synthetic anomaly scenarios")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)

    os.environ.setdefault("RADGUARD_SEED", "0")
    from .api import create_app

    service = create_app().state.service
    existing = {r.person_ref for r in service.world.readings.values()}

    created: list[str] = []

    # 1. Disputed reading
    name = "Scenario Osporeno"
    if args.force or name not in existing:
        result = service.receive_reading(_data(201, name, value="0.90"), actor="rso")
        scope = result["scope"]
        _complete(service, scope, "0.90")
        service.set_dispute(
            scope, result["reading_id"], actor="rso", reason="Sintetički scenario: osporeno očitanje"
        )
        created.append(name)

    # 2. Excluded reading + notification escalation
    name = "Scenario Isključeno"
    excluded_scope = None
    if args.force or name not in existing:
        result = service.receive_reading(_data(202, name, value="0.70"), actor="rso")
        excluded_scope = result["scope"]
        _complete(service, excluded_scope, "0.70")
        service.set_exclusion(
            excluded_scope,
            result["reading_id"],
            actor="rso",
            reason="Sintetički scenario: isključeno očitanje",
            excluded=True,
        )
        created.append(name)

    if excluded_scope:
        parent = "ntf-synth-anomaly"
        service.open_notification(
            parent_id=parent,
            subject=excluded_scope,
            channel="email",
            target="demo@example.org",
            canonical_target="demo@example.org",
            actor="rso",
        )
        attempt = next(iter(service.world.notifications[parent].attempts))
        service.record_delivery(
            parent,
            attempt,
            transport_accepted=True,
            recipient_matched=False,
            actor="rso",
        )

    # 3. Competing lineages
    name = "Scenario Konkurencija"
    if args.force or name not in existing:
        first = service.receive_reading(
            _data(203, name, value="1.10"), actor="rso", lineage_id="lin-synth-comp-a"
        )
        _complete(service, first["scope"], "1.10")
        service.receive_reading(
            _data(203, name, value="1.15"), actor="rso", lineage_id="lin-synth-comp-b"
        )
        created.append(name)

    # 4. Quarantined lineage: two authenticated corrections of the same reading
    name = "Scenario Karantin"
    if args.force or name not in existing:
        first = service.receive_reading(_data(204, name, value="1.20"), actor="rso")
        _complete(service, first["scope"], "1.20")
        second = _data(204, name, value="1.30")
        second["supersedes"] = first["reading_id"]
        service.receive_reading(second, actor="rso")
        third = _data(204, name, value="1.40")
        third["supersedes"] = first["reading_id"]
        service.receive_reading(third, actor="rso")
        created.append(name)

    # 5. Pending recalculation — deliberately not completed
    name = "Scenario Na čekanju"
    if args.force or name not in existing:
        service.receive_reading(_data(205, name, value="0.60"), actor="rso")
        created.append(name)

    # 6. True competing lineages: same badge/scope, distinct provider events
    name = "Scenario Konkurencija 2"
    if args.force or name not in existing:
        first = service.receive_reading(
            _data(206, name, value="0.80"), actor="rso", lineage_id="lin-synth-comp2-a"
        )
        _complete(service, first["scope"], "0.80")
        second = _data(206, name, value="0.90")
        second["provider_event_id"] = "syn-comp-206-b"
        second["evidence"]["protocol"] = "SYN-206-B"
        service.receive_reading(second, actor="rso", lineage_id="lin-synth-comp2-b")
        created.append(name)

    stats = service.stats()
    print(
        f"Anomaly scenarios created: {len(created)} · "
        f"{stats['readings']} readings / {stats['scopes']} scopes / "
        f"{stats['pending']} pending.",
        flush=True,
    )
    for name in created:
        print(f"  + {name}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
