"""Hazard control ladder (Part 4.1, P-39).

The table is data.  Detectability elevation is applied to the **control path**;
it can only make a cell stricter, never weaker (SR-42).  Residual-risk
acceptance is available only where the final elevated cell allows it (DR-10).
"""
from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


class Severity(str, Enum):
    S1 = "S1"
    S2 = "S2"
    S3 = "S3"
    S4 = "S4"


class PrivacySeverity(str, Enum):
    P1 = "P1"
    P2 = "P2"
    P3 = "P3"


class Likelihood(str, Enum):
    L1 = "L1"
    L2 = "L2"
    L3 = "L3"
    L4 = "L4"
    L5 = "L5"


class Detectability(str, Enum):
    D1 = "D1"
    D2 = "D2"
    D3 = "D3"
    D4 = "D4"
    D5 = "D5"


# Baseline D3 cells: (step, residual_path_available)
_SAFETY = {
    ("S1", "L1"): (3, False), ("S1", "L2"): (3, False), ("S1", "L3"): (3, False),
    ("S1", "L4"): (3, True), ("S1", "L5"): (3, True),
    ("S2", "L1"): (3, False), ("S2", "L2"): (3, False), ("S2", "L3"): (3, False),
    ("S2", "L4"): (2, False), ("S2", "L5"): (2, False),
    ("S3", "L1"): (2, False), ("S3", "L2"): (2, False), ("S3", "L3"): (2, False),
    ("S3", "L4"): (1, False), ("S3", "L5"): (1, False),
    ("S4", "L1"): (1, False), ("S4", "L2"): (1, False), ("S4", "L3"): (1, False),
    ("S4", "L4"): (1, False), ("S4", "L5"): (1, False),
}
_PRIVACY = {
    ("P1", "L1"): (3, False), ("P1", "L2"): (3, False), ("P1", "L3"): (3, False),
    ("P1", "L4"): (3, True), ("P1", "L5"): (3, True),
    ("P2", "L1"): (3, False), ("P2", "L2"): (3, False), ("P2", "L3"): (3, False),
    ("P2", "L4"): (2, False), ("P2", "L5"): (2, False),
    ("P3", "L1"): (2, False), ("P3", "L2"): (2, False), ("P3", "L3"): (2, False),
    ("P3", "L4"): (1, False), ("P3", "L5"): (1, False),
}

ELEVATION = {"D1": 0, "D2": 0, "D3": 0, "D4": 1, "D5": 2}


@dataclass(frozen=True)
class ControlDecision:
    step: int
    baseline_step: int
    residual_path_available: bool
    elevation: int
    rationale: str

    def json(self) -> dict[str, object]:
        return {
            "step": self.step,
            "baseline_step": self.baseline_step,
            "residual_path_available": self.residual_path_available,
            "elevation": self.elevation,
            "rationale": self.rationale,
        }


def control_level(
    severity: str,
    likelihood: str,
    detectability: str = "D3",
    *,
    privacy: bool = False,
    adequacy_justification: str | None = None,
) -> ControlDecision:
    table = _PRIVACY if privacy else _SAFETY
    key = (severity, likelihood)
    if key not in table:
        raise ValueError(f"no matrix cell for {key}")
    baseline, residual_ok = table[key]
    elevation = ELEVATION.get(detectability, 0)
    step = min(5, baseline + elevation)
    rationale = (
        f"baseline {baseline} at D3; detectability {detectability} elevates {elevation}; "
        f"final step {step}"
    )
    if step == 5 and adequacy_justification:
        rationale += f"; adequacy: {adequacy_justification}"
    if step == 5 and not adequacy_justification:
        rationale += "; adequacy justification required (P-39)"
    # residual path is only available for S1/P1 L4-L5 cells, and a stricter
    # elevated cell may not invent a residual path that the baseline denied.
    residual = residual_ok and step >= 3
    return ControlDecision(
        step=step,
        baseline_step=baseline,
        residual_path_available=residual,
        elevation=elevation,
        rationale=rationale,
    )


def matrix() -> dict[str, dict[str, object]]:
    return {
        "safety": {f"{s}/{l}": {"step": v[0], "residual": v[1]} for (s, l), v in _SAFETY.items()},
        "privacy": {f"{s}/{l}": {"step": v[0], "residual": v[1]} for (s, l), v in _PRIVACY.items()},
        "elevation": ELEVATION,
    }
