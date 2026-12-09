# Dose-history forecasting model (`ml-dose-v1`)

## Purpose

`ml-dose-v1` projects the **next annual external dose** for a worker from the
person's recent and long-run dosimetry history, department and internal-dose
history. It is decision support only. It is **not** a validated clinical model,
it is not a determination, and **C-06 remains open**.

The application keeps two safety paths:

- **3+ validated readings** — `ml-dose-v1` prediction with a 90% split-conformal interval.
- **Model artifact unavailable** — deterministic recency-weighted fallback with the observed range.
- **1–2 readings** — last observation carried forward, labelled limited history.
- **Governed validation study enabled** — the existing `hln-v1` study path.

## Training data

The demo database is intentionally small, so the model is trained on a separate
synthetic corpus:

- **600 synthetic workers**
- **2006–2025**, annual Hp(10) external dose
- 8 departments with different exposure levels
- persistent person-level exposure, department effects, time pattern,
  occasional high-exposure years, ~5% missing annual readings, and internal
  readings for one quarter of workers
- **9,582 supervised rows**; **6,246 train / 1,441 validation / 1,895 test**
- no demo person is used to fit the model

The corpus generator and training code are in
`backend/radguard/ml_train.py`. The artifact and metadata are:

- `backend/radguard/models/dose_ml_v1.joblib`
- `backend/radguard/models/dose_ml_v1.json`

## Features

The model uses only information available before the projected year:

- last three annual external doses
- three-year mean, standard deviation, maximum and trend
- five-year mean and long-run mean
- a spike indicator (`lag1 > 1.7 × mean5`)
- last observed year, target year and observation gap
- number of observed readings
- most recent internal dose
- one-hot department

The target is the **log ratio** `log(next_dose / lag1)`, not the raw dose. The
prediction is converted back with `lag1 × exp(predicted_ratio)`. This keeps the
model scale-aware and prevents extreme stable histories (for example a constant
35 mSv scenario) from collapsing toward the training mean.

## Validation

- split by **person**, not by row, so no worker appears in both training and test
- model selection only on the validation group
- final fit on train + validation
- **5-fold grouped out-of-fold residuals** for the conformal interval
- comparison against last-observation and recency-weighted baselines
- temporal holdout report for 2021–2025
- per-department error report

Selected candidate: **hist-gradient-absolute** (HistGradientBoosting with
absolute-error loss on the log ratio).

### Held-out test results

| Measure | Value |
|---|---:|
| MAE | **0.133 mSv** |
| RMSE | 0.272 mSv |
| Bias | −0.029 mSv |
| Last-observation baseline MAE | 0.149 mSv |
| Recency-weighted baseline MAE | 0.165 mSv |
| 90% interval coverage | **89.3%** |
| Mean interval width | 0.470 mSv |
| Temporal 2021–2025 MAE | 0.137 mSv |
| Temporal 2021–2025 coverage | 88.9% |

The interval is **split-conformal on held-out synthetic workers**. It is not a
clinical guarantee and does not close C-06.

## Reproduce

```bash
cd backend
../.venv/bin/python -m radguard.ml_train
```

This rewrites the artifact and `dose_ml_v1.json`. The backend loads the artifact
lazily; if scikit-learn or the artifact is missing, it falls back to the
deterministic path rather than inventing a projection.

## Limitations

- training data is synthetic, not a clinical corpus
- only annual Hp(10), no task-mix, shielding changes or incident covariates
- short histories use the limited-history path
- per-department performance varies; the smallest departments have fewer rows
- no external prospective validation and no regulatory acceptance
- C-06 remains open
