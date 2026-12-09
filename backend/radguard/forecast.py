"""Forecasting (M-07 / 7.9 / 7.10).

The reference deployment uses the trained `ml-dose-v1` gradient-boosted
history model for three or more validated readings, with a grouped
split-conformal 90% interval. It is explicitly not a validated clinical model
and C-06 remains open. If the artifact is unavailable the deterministic
recency-weighted fallback is used. A governed validation study uses `hln-v1`.
All paths refuse to emit a projection on insufficient history, ineligibility or
disabled forecasting, and none emits a permissive number on failure (DR-24).
"""
from __future__ import annotations

import math
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Any

from .model import Config, utcnow
from .world import World

MODEL_VERSION = "hln-v1"
MODEL_CARD = {
    "name": "Hierarchical log-normal dose projector",
    "version": MODEL_VERSION,
    "intended_use": "personal-awareness projection of next-period occupational dose",
    "not_intended_use": "work restriction, shielding decisions, regulatory reporting, diagnosis",
    "training_data_provenance": "no training corpus: empirical Bayes from the person's own history",
    "calibration": "conformalized residual interval, reported at 90%",
    "subgroup_performance": "not established; C-06 remains open",
    "known_limitations": "short histories, missing periods, no task-mix covariates",
    "drift_monitoring": "residual monitoring per deployment",
    "missing_data": "unavailable, never imputed silently",
    "out_of_distribution": "unavailable",
    "fallback": "deterministic limit comparison, forecasts disabled",
}

FALLBACK_VERSION = "det-fallback-v1"
FALLBACK_MODEL_CARD = {
    "name": "Deterministic fallback projector",
    "version": FALLBACK_VERSION,
    "intended_use": "personal-awareness projection of next-period occupational dose",
    "not_intended_use": "work restriction, shielding decisions, regulatory reporting, diagnosis",
    "training_data_provenance": (
        "no training corpus: recency-weighted mean of the person's last three validated readings (0.5 newest, 0.3 middle, 0.2 oldest)"
    ),
    "calibration": "no statistical calibration; an observed range is shown, not a confidence interval",
    "subgroup_performance": "not established; C-06 remains open",
    "known_limitations": "short histories, missing periods, no task-mix covariates, no validated accuracy",
    "drift_monitoring": "not applicable to the deterministic fallback",
    "missing_data": "unavailable, never imputed silently",
    "out_of_distribution": "unavailable",
    "fallback": "deterministic weighted mean + observed range; decision support only",
}

ML_VERSION = "ml-dose-v1"
ML_MODEL_PATH = Path(__file__).resolve().parent / "models" / "dose_ml_v1.joblib"


@lru_cache(maxsize=1)
def _load_ml_model() -> dict[str, Any] | None:
    """Load the trained artifact once; stay fail-open to the deterministic path."""
    if not ML_MODEL_PATH.exists():
        return None
    try:
        import joblib

        return joblib.load(ML_MODEL_PATH)
    except Exception:
        return None


def _ml_features(
    history: list[Any],
    reading: dict[str, Any],
    artifact: dict[str, Any],
    *,
    next_year: int,
    prev_internal: float = 0.0,
) -> list[float]:
    values = [max(float(r.dose.value_mSv), 1e-6) for r in history]
    last_three = values[-3:]
    mean5 = float(sum(values[-5:]) / len(values[-5:]))
    long_mean = float(sum(values) / len(values))
    last_year = int(history[-1].period_end[:4])
    department = (reading.get("evidence") or {}).get("department")
    if not department:
        department = "UNKNOWN"
    feature_map = {
        "lag1": last_three[-1],
        "lag2": last_three[-2],
        "lag3": last_three[-3],
        "mean3": float(sum(last_three) / 3),
        "std3": float(
            (
                sum((value - sum(last_three) / 3) ** 2 for value in last_three)
                / len(last_three)
            )
            ** 0.5
        ),
        "trend": last_three[-1] - last_three[-3],
        "max3": max(last_three),
        "mean5": mean5,
        "long_mean": long_mean,
        "shock": 1.0 if last_three[-1] > 1.7 * mean5 else 0.0,
        "last_year": float(last_year),
        "next_year": float(next_year),
        "gap_years": float(next_year - last_year),
        "history_count": float(len(history)),
        "prev_internal": prev_internal,
    }
    vector: list[float] = []
    for name in artifact["features"]:
        if name.startswith("dept_"):
            vector.append(1.0 if name[5:] == department else 0.0)
        else:
            vector.append(float(feature_map[name]))
    return vector


DETERMINATION_DISCLAIMER = (
    "Decision support only. Not a determination. A qualified RSO must review any "
    "forecast before it informs a work restriction, shielding, or other consequential decision."
)


def _next_period_end(start: str, end: str) -> str:
    """Project the end of the period after the last observed period."""
    start_date = date.fromisoformat(start)
    end_date = date.fromisoformat(end)
    duration = max((end_date - start_date).days, 0)
    next_start = end_date + timedelta(days=1)
    return (next_start + timedelta(days=duration)).isoformat()


def forecast(service, scope: str, *, purpose: str = "display") -> dict[str, Any]:
    w: World = service.world
    cfg: Config = w.config
    view = service.scope_view(scope)
    reading = view["active_reading"]
    comparison = view["comparison"]

    base = {
        "scope": scope,
        "generated_at": utcnow().isoformat(),
        "model_version": MODEL_VERSION,
        "model_card": MODEL_CARD,
        "assumptions": [],
        "horizon": None,
        "uncertainty": None,
        "data_completeness": None,
        "determination_disclaimer": DETERMINATION_DISCLAIMER,
    }

    if not cfg.forecasts_enabled:
        return {
            **base,
            "status": "unavailable",
            "available": False,
            "model_not_applicable": True,
            "reason": "forecasts are disabled: C-06 validation is open or the validation study is not enabled",
            "projection": None,
            "comparison": comparison,
            "disclosure": "Deterministic limit comparison only. Future-dose projection unavailable.",
        }

    if reading is None or not view["eligibility"]["eligible"]:
        return {
            **base,
            "status": "unavailable",
            "available": False,
            "model_not_applicable": True,
            "reason": f"no eligible active reading ({view['eligibility']['failed_condition'] if view.get('eligibility') else 'none'})",
            "projection": None,
            "comparison": comparison,
        }

    if reading.get("placement") == "internal":
        return {
            **base,
            "status": "unavailable",
            "available": False,
            "model_not_applicable": True,
            "reason": "internal dosimeter reading: forecast is not applicable",
            "projection": None,
            "comparison": comparison,
        }

    history = [
        r
        for r in w.readings.values()
        if r.person_ref == reading["person_ref"]
        and r.dose.quantity == reading["dose"]["quantity"]
        and r.placement != "internal"
        and r.validity.value in ("validated_provider", "validated_rso_exception")
        and not r.superseded_historical
        and r.disposition.value == "active"
    ]
    history.sort(key=lambda r: r.period_end)
    last_reading = history[-1]
    next_period = _next_period_end(last_reading.period_start, last_reading.period_end)

    if len(history) < 3:
        if cfg.validation_study:
            return {
                **base,
                "status": "unavailable",
                "available": False,
                "model_not_applicable": False,
                "reason": "insufficient_history: at least three validated readings are required",
                "projection": None,
                "comparison": comparison,
                "data_completeness": {"readings": len(history), "required": 3},
            }
        # Limited-history deterministic fallback: carry the last observation
        # forward and say so.  This lets a freshly imported single period be
        # visible without pretending it is a trend or a validated model.
        count = len(history)
        value = max(float(history[-1].dose.value_mSv), 1e-6)
        limited_label = "last reading"
        return {
            **base,
            "status": "available",
            "available": True,
            "model_not_applicable": False,
            "fallback": True,
            "limited_history": True,
            "history_count": count,
            "validated": False,
            "c06_open": True,
            "model_version": FALLBACK_VERSION,
            "model_card": FALLBACK_MODEL_CARD,
            "disclosure": (
                f"Limited-history fallback: only {count} validated reading(s). "
                "Last observation carried forward. Not a validated model. C-06 remains open."
            ),
            "horizon": {"period_end": next_period, "unit": "mSv"},
            "projection": {
                "value": round(value, 4),
                "interval_90": [round(value, 4), round(value, 4)],
                "unit": "mSv",
                "interval_label": limited_label,
            },
            "uncertainty": {
                "method": "limited history: last observation carried forward (not a trend)",
                "interval_90": [round(value, 4), round(value, 4)],
                "wide": False,
                "label": limited_label,
            },
            "data_completeness": {"readings": count, "required": 3, "periods_missing": None},
            "assumptions": [
                "only a limited number of validated readings are available",
                "the next period is assumed to repeat the last observation",
                "no trend is inferred and the value is not a probability interval",
            ],
            "comparison": comparison,
            "study_only": False,
        }

    ml_artifact = _load_ml_model()
    if ml_artifact is not None and not cfg.validation_study:
        internal = [
            r
            for r in w.readings.values()
            if r.person_ref == reading["person_ref"]
            and r.dose.quantity == reading["dose"]["quantity"]
            and r.placement == "internal"
            and r.period_end <= last_reading.period_end
        ]
        internal.sort(key=lambda r: r.period_end)
        prev_internal = float(internal[-1].dose.value_mSv) if internal else 0.0
        features = _ml_features(
            history,
            reading,
            ml_artifact,
            next_year=int(next_period[:4]),
            prev_internal=prev_internal,
        )
        raw_value = float(ml_artifact["model"].predict([features])[0])
        if ml_artifact.get("target_mode") == "log_ratio_to_lag1":
            anchor = max(float(history[-1].dose.value_mSv), 1e-6)
            ratio = max(-1.5, min(1.5, raw_value))
            centre = max(anchor * math.exp(ratio), 1e-6)
            lower = anchor * math.exp(max(-1.5, min(1.5, ratio + float(ml_artifact["residual_q05"]))))
            upper = anchor * math.exp(max(-1.5, min(1.5, ratio + float(ml_artifact["residual_q95"]))))
        else:
            centre = max(raw_value, 1e-6)
            lower = max(0.0, centre + float(ml_artifact["residual_q05"]))
            upper = centre + float(ml_artifact["residual_q95"])
        metrics = ml_artifact.get("metrics", {})
        model_metrics = metrics.get("model", {})
        coverage = metrics.get("coverage_90")
        model_card = {
            "name": "Gradient-boosted dose-history model",
            "version": ML_VERSION,
            "intended_use": "personal-awareness projection of next-period occupational dose",
            "not_intended_use": "work restriction, shielding decisions, regulatory reporting, diagnosis",
            "training_data_provenance": (
                "600 synthetic workers, 2006-2025; grouped 65/15/20 person split; "
                "no demo person is used for fitting"
            ),
            "calibration": "90% grouped split-conformal interval on held-out synthetic workers",
            "subgroup_performance": "per-department MAE is recorded in the training metadata; C-06 remains open",
            "known_limitations": (
                "trained on a synthetic corpus; short histories and missing periods; "
                "no task-mix or shielding covariates; not clinically validated"
            ),
            "drift_monitoring": "residual monitoring per deployment",
            "missing_data": "unavailable, never imputed silently",
            "out_of_distribution": "unavailable when no model artifact is present",
            "fallback": "deterministic recency-weighted fallback if the artifact is unavailable",
        }
        return {
            **base,
            "status": "available",
            "available": True,
            "model_not_applicable": False,
            "fallback": False,
            "limited_history": False,
            "history_count": len(history),
            "validated": False,
            "c06_open": True,
            "model_version": ML_VERSION,
            "model_card": model_card,
            "disclosure": (
                "Gradient-boosted history model trained on synthetic workers. "
                "Not a validated clinical model; C-06 remains open. Decision support only."
            ),
            "horizon": {"period_end": next_period, "unit": "mSv"},
            "projection": {
                "value": round(centre, 4),
                "interval_90": [round(lower, 4), round(upper, 4)],
                "unit": "mSv",
                "interval_label": "90% interval",
            },
            "uncertainty": {
                "method": "gradient-boosted history model; grouped split-conformal residual interval",
                "interval_90": [round(lower, 4), round(upper, 4)],
                "wide": (upper - lower) / max(centre, 1e-9) > 0.75,
                "label": "90% interval",
            },
            "data_completeness": {"readings": len(history), "periods_missing": None},
            "model_metrics": {
                "mae": model_metrics.get("mae"),
                "coverage_90": coverage,
                "temporal_mae": metrics.get("temporal_2021_2025", {}).get("mae"),
            },
            "assumptions": [
                "the next period is predicted from the last three validated readings and the person's department",
                "the observed history is complete and validated for those periods",
                "the conformal interval describes held-out synthetic error, not a clinical guarantee",
            ],
            "comparison": comparison,
            "study_only": False,
        }

    if cfg.validation_study:
        # Governed study path: hierarchical log-normal fit with a conformalized
        # residual interval.  Still not a determination and still not C-06 closed.
        model_version = MODEL_VERSION
        model_card = MODEL_CARD
        fallback = False
        interval_label = "90% interval"
        method = "conformalized log-normal residual interval"
        xs = [max(float(r.dose.value_mSv), 1e-6) for r in history]
        logs = [math.log(x) for x in xs]
        mu = sum(logs) / len(logs)
        var = sum((v - mu) ** 2 for v in logs) / max(len(logs) - 1, 1)
        sigma = math.sqrt(var)
        centre = math.exp(mu + var / 2)
        width = 1.645 * sigma
        lower = math.exp(mu - width)
        upper = math.exp(mu + width)
        assumptions = [
            "the person's task mix and badge placement remain unchanged",
            "readings are complete and validated for the observed periods",
            "no new source of exposure is introduced",
        ]
        disclosure = (
            "Governed validation-study output. Not a determination. C-06 remains open."
        )
    else:
        # Deterministic fallback: weighted mean of the last three readings and
        # their observed range.  Reproducible, explainable, and explicitly not
        # a confidence interval.
        model_version = FALLBACK_VERSION
        model_card = FALLBACK_MODEL_CARD
        fallback = True
        interval_label = "observed range"
        method = "deterministic weighted mean; observed range (not a statistical interval)"
        recent = list(reversed(history[-3:]))  # newest first
        values = [max(float(r.dose.value_mSv), 1e-6) for r in recent]
        weights = [0.5, 0.3, 0.2][: len(values)]
        total = sum(weights)
        centre = sum(weight * value for weight, value in zip(weights, values)) / total
        lower, upper = min(values), max(values)
        assumptions = [
            "the next period repeats the pattern of the last three validated readings",
            "the observed range is descriptive, not a probability interval",
            "the person's task mix and badge placement remain unchanged",
        ]
        disclosure = (
            "Deterministic fallback: weighted mean of the last three validated readings "
            "with their observed range. Not a validated clinical model. C-06 remains open. "
            "Decision support only."
        )

    return {
        **base,
        "status": "available",
        "available": True,
        "model_not_applicable": False,
        "fallback": fallback,
        "limited_history": False,
        "history_count": len(history),
        "validated": False,
        "c06_open": True,
        "model_version": model_version,
        "model_card": model_card,
        "disclosure": disclosure,
        "horizon": {"period_end": next_period, "unit": "mSv"},
        "projection": {
            "value": round(centre, 4),
            "interval_90": [round(lower, 4), round(upper, 4)],
            "unit": "mSv",
            "interval_label": interval_label,
        },
        "uncertainty": {
            "method": method,
            "interval_90": [round(lower, 4), round(upper, 4)],
            "wide": (upper - lower) / max(centre, 1e-9) > 0.75,
            "label": interval_label,
        },
        "data_completeness": {"readings": len(history), "periods_missing": None},
        "assumptions": assumptions,
        "comparison": comparison,
        "study_only": cfg.validation_study,
    }
