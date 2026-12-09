"""Train the dose-history model used by the M-07 forecast path.

The model is trained on a larger synthetic corpus than the demo database.  It
predicts the next annual external dose from a person's recent and long-run
history, department, observation gap and internal-dose history.

Practices used here:
* people-level train/validation/test split, so no person appears in two splits
* model selection only on the validation group
* final fit on train+validation
* 5-fold grouped out-of-fold residuals for split-conformal 90% intervals
* comparison with last-observation and recency-weighted baselines
* temporal holdout report for 2021-2025
* versioned joblib artifact plus JSON model card/metrics

Usage:
    python -m radguard.ml_train
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import joblib
import numpy as np
from sklearn.base import clone
from sklearn.ensemble import (
    ExtraTreesRegressor,
    HistGradientBoostingRegressor,
    RandomForestRegressor,
)
from sklearn.model_selection import GroupKFold

MODEL_VERSION = "ml-dose-v1"
ARTIFACT_PATH = Path(__file__).resolve().parent / "models" / "dose_ml_v1.joblib"
METADATA_PATH = Path(__file__).resolve().parent / "models" / "dose_ml_v1.json"

YEARS = list(range(2006, 2026))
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
DEPARTMENTS = list(DEPARTMENT_BASE)
BASE_FEATURES = [
    "lag1",
    "lag2",
    "lag3",
    "mean3",
    "std3",
    "trend",
    "max3",
    "mean5",
    "long_mean",
    "shock",
    "last_year",
    "next_year",
    "gap_years",
    "history_count",
    "prev_internal",
]


def _lognormal(rng: random.Random, sigma: float) -> float:
    return math.exp(rng.gauss(0.0, sigma))


def generate_corpus(people_count: int, seed: int = 20261209) -> list[dict[str, Any]]:
    """Synthetic workers with persistent annual exposure and occasional spikes."""
    rng = random.Random(seed)
    people: list[dict[str, Any]] = []
    for index in range(people_count):
        department = DEPARTMENTS[index % len(DEPARTMENTS)]
        base = DEPARTMENT_BASE[department]
        person_factor = min(1.55, max(0.6, _lognormal(rng, 0.18)))
        has_internal = index % 4 == 0
        level = base * person_factor
        previous = level * _lognormal(rng, 0.10)
        rows: list[dict[str, Any]] = []
        for year in YEARS:
            seasonal = 1.0 + 0.05 * math.sin((year - 2006) * 0.85)
            autoregressive = 0.78 * previous + 0.22 * level
            shock = rng.uniform(1.5, 2.6) if rng.random() < 0.03 else 1.0
            latent = max(0.02, autoregressive * seasonal * _lognormal(rng, 0.10) * shock)
            previous = latent
            missing = rng.random() < 0.05
            internal = (
                round(latent * rng.uniform(0.05, 0.25), 2) if has_internal and not missing else None
            )
            rows.append(
                {
                    "person": f"Person {index + 1:04d}",
                    "department": department,
                    "year": year,
                    "dose": None if missing else round(latent, 2),
                    "internal": internal,
                }
            )
        people.append({"person": f"Person {index + 1:04d}", "department": department, "rows": rows})
    return people


def build_rows(people: list[dict[str, Any]]) -> tuple[np.ndarray, np.ndarray, list[dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    for person in people:
        observed = [row for row in person["rows"] if row["dose"] is not None]
        for target_index in range(3, len(observed)):
            target = observed[target_index]
            history = observed[max(0, target_index - 8) : target_index]
            last_three = history[-3:]
            values = [float(row["dose"]) for row in last_three]
            all_values = [float(row["dose"]) for row in history]
            last = last_three[-1]
            mean5 = float(np.mean(all_values[-5:]))
            gap = target["year"] - last["year"]
            prev_internal = 0.0
            for row in reversed(history):
                if row["internal"] is not None:
                    prev_internal = float(row["internal"])
                    break
            feature_row = {
                "lag1": values[-1],
                "lag2": values[-2],
                "lag3": values[-3],
                "mean3": float(np.mean(values)),
                "std3": float(np.std(values)),
                "trend": values[-1] - values[-3],
                "max3": max(values),
                "mean5": mean5,
                "long_mean": float(np.mean(all_values)),
                "shock": 1.0 if values[-1] > 1.7 * mean5 else 0.0,
                "last_year": last["year"],
                "next_year": target["year"],
                "gap_years": gap,
                "history_count": target_index,
                "prev_internal": prev_internal,
                "department": person["department"],
                "target": float(target["dose"]),
                "target_ratio": math.log(float(target["dose"]) / values[-1]),
                "person": person["person"],
                "year": target["year"],
                "lag1_base": values[-1],
                "weighted_base": 0.5 * values[-1] + 0.3 * values[-2] + 0.2 * values[-3],
            }
            rows.append(feature_row)

    matrix = []
    for row in rows:
        values = [row[name] for name in BASE_FEATURES]
        values.extend(1.0 if row["department"] == department else 0.0 for department in DEPARTMENTS)
        matrix.append(values)
    return np.asarray(matrix, dtype=float), np.asarray([row["target"] for row in rows], dtype=float), rows


def metrics(y: np.ndarray, prediction: np.ndarray) -> dict[str, float]:
    residual = prediction - y
    return {
        "mae": float(np.mean(np.abs(residual))),
        "rmse": float(np.sqrt(np.mean(residual**2))),
        "bias": float(np.mean(residual)),
    }


def candidate_models(seed: int) -> dict[str, Any]:
    return {
        "hist-gradient-squared": HistGradientBoostingRegressor(
            max_iter=350,
            learning_rate=0.045,
            max_leaf_nodes=15,
            l2_regularization=1.0,
            random_state=seed,
        ),
        "hist-gradient-absolute": HistGradientBoostingRegressor(
            loss="absolute_error",
            max_iter=400,
            learning_rate=0.045,
            max_leaf_nodes=15,
            l2_regularization=1.0,
            random_state=seed,
        ),
        "random-forest": RandomForestRegressor(
            n_estimators=350,
            min_samples_leaf=3,
            max_features=0.7,
            n_jobs=-1,
            random_state=seed,
        ),
        "extra-trees": ExtraTreesRegressor(
            n_estimators=350,
            min_samples_leaf=3,
            max_features=0.7,
            n_jobs=-1,
            random_state=seed,
        ),
    }


def predict_original(model: Any, matrix: np.ndarray, rows: list[dict[str, Any]]) -> np.ndarray:
    """Convert a predicted log-ratio back to mSv, anchored on each row's lag1."""
    ratio = np.clip(model.predict(matrix), -1.5, 1.5)
    anchor = np.asarray([row["lag1_base"] for row in rows], dtype=float)
    return anchor * np.exp(ratio)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Train the synthetic dose-history model")
    parser.add_argument("--people", type=int, default=600)
    parser.add_argument("--seed", type=int, default=20261209)
    parser.add_argument("--artifact", type=Path, default=ARTIFACT_PATH)
    parser.add_argument("--metadata", type=Path, default=METADATA_PATH)
    args = parser.parse_args(argv)

    people = generate_corpus(args.people, args.seed)
    X, y, rows = build_rows(people)
    groups = np.asarray([row["person"] for row in rows])
    unique_people = sorted({row["person"] for row in rows})
    rng = np.random.default_rng(args.seed)
    rng.shuffle(unique_people)
    train_end = int(len(unique_people) * 0.65)
    validation_end = int(len(unique_people) * 0.80)
    train_people = set(unique_people[:train_end])
    validation_people = set(unique_people[train_end:validation_end])
    test_people = set(unique_people[validation_end:])

    train = np.asarray([group in train_people for group in groups])
    validation = np.asarray([group in validation_people for group in groups])
    test = np.asarray([group in test_people for group in groups])

    selected_name = ""
    selected_model = None
    selected_validation_mae = float("inf")
    validation_scores: dict[str, float] = {}
    y_ratio = np.asarray([row["target_ratio"] for row in rows], dtype=float)
    validation_rows = [row for row, flag in zip(rows, validation) if flag]
    for name, model in candidate_models(args.seed).items():
        model.fit(X[train], y_ratio[train])
        validation_prediction = predict_original(model, X[validation], validation_rows)
        score = metrics(y[validation], validation_prediction)["mae"]
        validation_scores[name] = score
        if score < selected_validation_mae:
            selected_name = name
            selected_model = model
            selected_validation_mae = score

    assert selected_model is not None
    fit_mask = train | validation
    final_model = clone(selected_model)
    final_model.fit(X[fit_mask], y_ratio[fit_mask])

    # Grouped out-of-fold residuals give a stable split-conformal interval
    # in log-ratio space; intervals are then scaled by each row's lag1 anchor.
    out_of_fold = np.zeros(int(fit_mask.sum()), dtype=float)
    folds = GroupKFold(n_splits=5)
    for fold_train, fold_validation in folds.split(X[fit_mask], y_ratio[fit_mask], groups[fit_mask]):
        fold_model = clone(selected_model)
        fold_model.fit(X[fit_mask][fold_train], y_ratio[fit_mask][fold_train])
        out_of_fold[fold_validation] = fold_model.predict(X[fit_mask][fold_validation])
    residuals = y_ratio[fit_mask] - out_of_fold
    q05 = float(np.quantile(residuals, 0.05))
    q95 = float(np.quantile(residuals, 0.95))

    test_ratio = final_model.predict(X[test])
    test_rows = [row for row, flag in zip(rows, test) if flag]
    test_anchor = np.asarray([row["lag1_base"] for row in test_rows], dtype=float)
    test_prediction = test_anchor * np.exp(np.clip(test_ratio, -1.5, 1.5))
    lower = test_anchor * np.exp(np.clip(test_ratio + q05, -1.5, 1.5))
    upper = test_anchor * np.exp(np.clip(test_ratio + q95, -1.5, 1.5))
    coverage = float(np.mean((y[test] >= lower) & (y[test] <= upper)))
    width = float(np.mean(upper - lower))

    baseline_last = metrics(y[test], np.asarray([row["lag1_base"] for row, flag in zip(rows, test) if flag]))
    baseline_weighted = metrics(
        y[test], np.asarray([row["weighted_base"] for row, flag in zip(rows, test) if flag])
    )
    model_metrics = metrics(y[test], test_prediction)

    temporal = test & np.asarray([row["year"] >= 2021 for row in rows])
    temporal_rows = [row for row, flag in zip(rows, temporal) if flag]
    temporal_ratio = final_model.predict(X[temporal])
    temporal_anchor = np.asarray([row["lag1_base"] for row in temporal_rows], dtype=float)
    temporal_prediction = temporal_anchor * np.exp(np.clip(temporal_ratio, -1.5, 1.5))
    temporal_lower = temporal_anchor * np.exp(np.clip(temporal_ratio + q05, -1.5, 1.5))
    temporal_upper = temporal_anchor * np.exp(np.clip(temporal_ratio + q95, -1.5, 1.5))
    temporal_metrics = metrics(y[temporal], temporal_prediction)

    department_metrics: dict[str, dict[str, float]] = {}
    for department in DEPARTMENTS:
        mask = test & np.asarray([row["department"] == department for row in rows])
        if mask.sum() >= 5:
            department_rows = [row for row, flag in zip(rows, mask) if flag]
            department_anchor = np.asarray([row["lag1_base"] for row in department_rows], dtype=float)
            department_ratio = final_model.predict(X[mask])
            department_prediction = department_anchor * np.exp(np.clip(department_ratio, -1.5, 1.5))
            department_metrics[department] = metrics(y[mask], department_prediction)

    data_hash = hashlib.sha256(
        "|".join(f"{row['person']}:{row['year']}:{row['target']}" for row in rows).encode()
    ).hexdigest()
    trained_at = datetime.now(timezone.utc).isoformat()
    metadata = {
        "version": MODEL_VERSION,
        "trained_at": trained_at,
        "people": args.people,
        "rows": int(len(rows)),
        "training_rows": int(train.sum()),
        "validation_rows": int(validation.sum()),
        "test_rows": int(test.sum()),
        "selected_model": selected_name,
        "target_mode": "log_ratio_to_lag1",
        "validation_mae_by_candidate": validation_scores,
        "features": BASE_FEATURES + [f"dept_{department}" for department in DEPARTMENTS],
        "departments": DEPARTMENTS,
        "data_hash": data_hash,
        "residual_q05": q05,
        "residual_q95": q95,
        "metrics": {
            "model": model_metrics,
            "baseline_last": baseline_last,
            "baseline_weighted": baseline_weighted,
            "temporal_2021_2025": {
                **temporal_metrics,
                "coverage_90": float(
                    np.mean((y[temporal] >= temporal_lower) & (y[temporal] <= temporal_upper))
                ),
            },
            "coverage_90": coverage,
            "mean_interval_width": width,
            "by_department": department_metrics,
        },
    }
    artifact = {
        "version": MODEL_VERSION,
        "model": final_model,
        "features": metadata["features"],
        "departments": DEPARTMENTS,
        "residual_q05": q05,
        "residual_q95": q95,
        "target_mode": "log_ratio_to_lag1",
        "metrics": metadata["metrics"],
        "selected_model": selected_name,
        "trained_at": trained_at,
        "data_hash": data_hash,
    }
    args.artifact.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(artifact, args.artifact)
    args.metadata.write_text(json.dumps(metadata, indent=2), encoding="utf-8")
    print(
        f"Trained {MODEL_VERSION} ({selected_name}) on {int(fit_mask.sum())} rows; "
        f"validation MAE {selected_validation_mae:.4f}; test MAE {model_metrics['mae']:.4f}; "
        f"baseline last {baseline_last['mae']:.4f}; baseline weighted {baseline_weighted['mae']:.4f}; "
        f"90% coverage {coverage:.3f}.",
        flush=True,
    )
    print(f"Candidates: {json.dumps(validation_scores)}", flush=True)
    print(f"Artifact: {args.artifact}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
