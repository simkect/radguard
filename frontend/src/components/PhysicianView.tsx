import { useEffect, useMemo, useState } from "react";
import type { Bootstrap, ForecastResponse, Role, ScopeView } from "../types";
import { ApiError, api } from "../lib/api";
import {
  comparisonLabel,
  displayStateLabel,
  displayStateTone,
  formatDose,
  formatDoseValue,
  formatPercent,
  formatPeriod,
  sumComputedDoses,
} from "../lib/format";
import { StatusChip } from "./StatusChip";
import { t } from "../lib/i18n";
import { EmptyState } from "./EmptyState";
import { InlineBanner } from "./InlineBanner";
import { BlockSkeleton } from "./Skeleton";
import { AlertIcon, ArrowRightIcon, PhysicianIcon } from "./Icons";
import { calcLabel } from "../lib/format";
import { DoseHistoryChart, type DoseChartType } from "./DoseHistoryChart";
import { doseAlertLevel } from "../lib/doseAlerts";

const DEFAULT_PERSON = "Dr. A. Kovač";

interface ForecastState {
  status: "idle" | "loading" | "ready" | "error";
  data: ForecastResponse | null;
  error: string | null;
}

function polar(cx: number, cy: number, radius: number, angle: number) {
  const radians = (angle * Math.PI) / 180;
  return {
    x: cx + radius * Math.sin(radians),
    y: cy - radius * Math.cos(radians),
  };
}

function arcPath(cx: number, cy: number, radius: number, startAngle: number, endAngle: number): string {
  const start = polar(cx, cy, radius, startAngle);
  const end = polar(cx, cy, radius, endAngle);
  const largeArc = endAngle - startAngle > 180 ? 1 : 0;
  return `M ${start.x.toFixed(2)} ${start.y.toFixed(2)} A ${radius} ${radius} 0 ${largeArc} 1 ${end.x.toFixed(2)} ${end.y.toFixed(2)}`;
}

const START = -135;
const SWEEP = 270;

function scopeCountText(count: number): string {
  return `${count} ${count === 1 ? t("scope") : t("scopes")}`;
}

function DepletionArc({
  fraction,
  interval,
  intervalLabel,
  limitedHistory,
  careerAvailable,
  careerFraction,
  careerTotal,
  careerLimit,
  careerCount,
  modelApplicable,
  reason,
  total,
  unit,
  count,
}: {
  fraction: number;
  interval: [number, number] | null;
  intervalLabel: string | null;
  limitedHistory: boolean;
  careerAvailable: boolean;
  careerFraction: number | null;
  careerTotal: number;
  careerLimit: number;
  careerCount: number;
  modelApplicable: boolean;
  reason: string | null;
  total: number;
  unit: string;
  count: number;
}) {
  const cx = 170;
  const cy = 170;
  const inner = 112;
  const outer = 142;
  const clamped = Math.max(0, Math.min(1.5, fraction));
  const endAngle = START + Math.min(1, clamped) * SWEEP;
  const arcColor = clamped >= 1 ? "var(--red)" : "var(--teal)";
  const intervalStart = interval ? START + Math.max(0, Math.min(1, interval[0])) * SWEEP : null;
  const intervalEnd = interval ? START + Math.max(0, Math.min(1, interval[1])) * SWEEP : null;
  const scopeCount = `${count} ${count === 1 ? t("scope") : t("scopes")}`;
  const hasInterval = Boolean(interval && !limitedHistory);
  const careerClamped = Math.max(0, Math.min(1, careerFraction ?? 0));
  const careerEnd = START + careerClamped * SWEEP;

  return (
    <div className="arc-wrap">
      <div className="arc-body">
        <div className="arc-figure">
        <svg
        viewBox="0 0 340 340"
        className="depletion-arc"
        role="img"
        aria-label={t("Lifetime depletion arc. Annual configured-limit fraction {fraction}. Career limit {career}. Forecast model {model}.", { fraction: formatPercent(fraction), career: t(careerAvailable ? "available" : "unavailable"), model: t(modelApplicable ? "available" : "not applicable") })}
      >
        <path d={arcPath(cx, cy, inner, START, START + SWEEP)} className="arc-track arc-track-inner" />
        {clamped > 0 ? (
          <path
            d={arcPath(cx, cy, inner, START, Math.max(START + 0.01, endAngle))}
            className="arc-value"
            stroke={arcColor}
          />
        ) : null}

        {interval && intervalStart !== null && intervalEnd !== null ? (
          <path
            d={arcPath(cx, cy, inner, intervalStart, Math.max(intervalStart + 0.01, intervalEnd))}
            className="arc-band"
          />
        ) : null}

        <path
          d={arcPath(cx, cy, outer, START, START + SWEEP)}
          className={`arc-track arc-track-outer${careerAvailable ? "" : " arc-track-empty"}`}
        />
        {careerAvailable && careerClamped > 0 ? (
          <path
            d={arcPath(cx, cy, outer, START, Math.max(START + 0.01, careerEnd))}
            className="arc-career-value"
          />
        ) : null}

        {[0, 0.25, 0.5, 0.75, 1].map((tick) => {
          const angle = START + tick * SWEEP;
          const a = polar(cx, cy, inner - 14, angle);
          const b = polar(cx, cy, inner - 20, angle);
          const label = polar(cx, cy, inner - 30, angle);
          return (
            <g key={tick}>
              <line x1={a.x} y1={a.y} x2={b.x} y2={b.y} className="arc-tick" />
              <text x={label.x} y={label.y + 3} className="arc-tick-label">
                {Math.round(tick * 100)}%
              </text>
            </g>
          );
        })}

        </svg>
        <div className="arc-center" aria-hidden="true">
          <span className="arc-center-label">
            <span>{t("Observed")}</span>
            <span>{t("cumulative dose")}</span>
          </span>
          <span className="arc-center-value">{formatDoseValue(total, 2)}</span>
          <span className="arc-center-unit">{unit}</span>
          <span className="arc-center-percent">{formatPercent(fraction)} {t("of annual limit")}</span>
        </div>
      </div>

      <ul className="arc-legend">
        <li className="arc-legend-item">
          <span className="legend-swatch legend-annual" aria-hidden />
          <span className="arc-legend-text">
            <span className="arc-legend-label">{t("Annual ring")}</span>
            <span className="arc-legend-detail">
              {t("observed")} · {formatDose(total, unit)} · {scopeCount}
            </span>
          </span>
        </li>
        <li className="arc-legend-item">
          <span className="legend-swatch legend-career" aria-hidden />
          <span className="arc-legend-text">
            <span className="arc-legend-label">{t("Career ring")}</span>
            <span className="arc-legend-detail">
              {careerAvailable
                ? `${formatDoseValue(careerTotal, 2)} / ${formatDoseValue(careerLimit, 0)} ${unit} · ${formatPercent(careerFraction ?? 0)} · ${careerCount} ${t("years")}`
                : t("no career limit configured")}
            </span>
          </span>
        </li>
        <li className={`arc-legend-item${hasInterval ? "" : " is-empty"}`}>
          <span className="legend-swatch legend-band" aria-hidden />
          <span className="arc-legend-text">
            <span className="arc-legend-label">
              {hasInterval ? t(intervalLabel ?? "90% CI") : t("Forecast interval")}
            </span>
            <span className="arc-legend-detail">
              {hasInterval ? t("forecast interval") : t("no interval — single observation")}
            </span>
          </span>
        </li>
        </ul>
      </div>

      {!modelApplicable ? (
        <div className="arc-model-note" role="status">
          <strong>{t("model not applicable")}</strong>
          <span>{t(reason ?? "forecast unavailable")}</span>
        </div>
      ) : null}
    </div>
  );
}

export interface PhysicianViewProps {
  scopes: ScopeView[];
  boot: Bootstrap | null;
  role: Role;
  onOpenScope: (key: string) => void;
}

export function PhysicianView({ scopes, boot, role, onOpenScope }: PhysicianViewProps) {
  const persons = useMemo(
    () =>
      Array.from(new Set(scopes.map((scope) => scope.person_ref).filter((value): value is string => Boolean(value)))).sort(),
    [scopes],
  );
  const [person, setPerson] = useState<string>(
    persons.includes(DEFAULT_PERSON) ? DEFAULT_PERSON : persons[0] ?? "",
  );
  const [selectedScopeKey, setSelectedScopeKey] = useState<string | null>(null);
  const [forecast, setForecast] = useState<ForecastState>({ status: "idle", data: null, error: null });
  const [chartType, setChartType] = useState<DoseChartType>("bar");

  useEffect(() => {
    if (person && persons.includes(person)) return;
    setPerson(persons.includes(DEFAULT_PERSON) ? DEFAULT_PERSON : persons[0] ?? "");
  }, [persons, person]);

  const personScopes = useMemo(
    () =>
      scopes
        .filter((scope) => scope.person_ref === person)
        .sort((a, b) =>
          (a.active_reading?.period.start ?? "").localeCompare(b.active_reading?.period.start ?? ""),
        ),
    [scopes, person],
  );

  useEffect(() => {
    if (personScopes.length === 0) {
      setSelectedScopeKey(null);
      return;
    }
    if (!personScopes.some((scope) => scope.key === selectedScopeKey)) {
      setSelectedScopeKey(personScopes[personScopes.length - 1].key);
    }
  }, [personScopes, selectedScopeKey]);

  const selectedScope = personScopes.find((scope) => scope.key === selectedScopeKey) ?? null;
  const visibleScopes = personScopes.filter((scope) => !scope.hidden);
  const hiddenCount = personScopes.length - visibleScopes.length;
  const referenceScope = selectedScope ?? visibleScopes[visibleScopes.length - 1] ?? null;
  const referenceYear = referenceScope?.active_reading?.period.end?.slice(0, 4) ?? "";
  const cumulativeScopes = referenceYear
    ? visibleScopes.filter((scope) =>
        (scope.active_reading?.period.end ?? "").startsWith(referenceYear),
      )
    : visibleScopes;
  const cumulative = sumComputedDoses(cumulativeScopes);
  const doseHistory = useMemo(() => {
    const years = new Map<
      string,
      {
        external: number | null;
        internal: number | null;
        externalKey?: string;
        internalKey?: string;
      }
    >();
    for (const scope of visibleScopes) {
      const year = scope.active_reading?.period.end?.slice(0, 4);
      if (!year || scope.calc.status !== "Computed" || scope.calc.value === null) continue;
      const value = Number(scope.calc.value);
      if (!Number.isFinite(value)) continue;
      const point = years.get(year) ?? { external: null, internal: null };
      if (scope.active_reading?.placement === "internal") {
        point.internal = value;
        point.internalKey = scope.key;
      } else {
        point.external = value;
        point.externalKey = scope.key;
      }
      years.set(year, point);
    }
    return [...years.entries()]
      .sort(([a], [b]) => a.localeCompare(b))
      .map(([year, values]) => ({ year, ...values }));
  }, [visibleScopes]);
  const limit = boot ? Number(boot.config.limit.value) : Number.NaN;
  const fraction = Number.isFinite(limit) && limit > 0 ? cumulative.total / limit : Number.NaN;
  const career = selectedScope?.career ?? null;
  const careerLimit = career?.limit_mSv
    ? Number(career.limit_mSv)
    : Number(boot?.config.career_limit?.value ?? Number.NaN);
  const careerFallback = doseHistory.reduce((sum, point) => sum + (point.external ?? 0), 0);
  const careerTotal = career?.cumulative_mSv ?? careerFallback;
  const careerCount = career?.years ?? doseHistory.filter((point) => point.external !== null).length;
  const careerFraction =
    career?.fraction ?? (Number.isFinite(careerLimit) && careerLimit > 0 ? careerTotal / careerLimit : null);
  const careerAvailable = Number.isFinite(careerLimit) && careerLimit > 0;

  useEffect(() => {
    if (!selectedScope) {
      setForecast({ status: "idle", data: null, error: null });
      return;
    }
    let cancelled = false;
    setForecast({ status: "loading", data: null, error: null });
    void (async () => {
      try {
        const data = await api.get<ForecastResponse>(
          `/api/v1/scopes/${encodeURIComponent(selectedScope.key)}/forecast`,
        );
        if (!cancelled) setForecast({ status: "ready", data, error: null });
      } catch (error) {
        if (cancelled) return;
        const message =
          error instanceof ApiError
            ? `${error.code} · HTTP ${error.status} — ${error.message}`
            : String(error);
        setForecast({ status: "error", data: null, error: message });
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [selectedScope]);

  if (!boot) {
    return (
      <div className="view-stack">
        <BlockSkeleton lines={9} />
      </div>
    );
  }

  if (persons.length === 0) {
    return (
      <div className="view-stack">
        <header className="view-head">
          <div>
            <div className="eyebrow">{t("Person view")}</div>
            <h1>{t("Physician Cockpit")}</h1>
          </div>
        </header>
        <EmptyState title={t("No person records are visible")} icon={<PhysicianIcon size={22} />}>
          {t(
            "The API returned no scopes with a person reference. No person or dose value has been fabricated.",
          )}
        </EmptyState>
      </div>
    );
  }

  const modelApplicable = Boolean(
    forecast.data?.available && !forecast.data.model_not_applicable && forecast.data.projection,
  );
  const interval: [number, number] | null =
    modelApplicable && forecast.data?.projection && Number.isFinite(limit) && limit > 0
      ? [
          forecast.data.projection.interval_90[0] / limit,
          forecast.data.projection.interval_90[1] / limit,
        ]
      : null;
  const selectedValue =
    selectedScope &&
    selectedScope.active_reading?.placement !== "internal" &&
    selectedScope.calc.status === "Computed" &&
    selectedScope.calc.value !== null
      ? Number(selectedScope.calc.value)
      : null;
  const scenarioA = selectedValue !== null ? cumulative.total - selectedValue : cumulative.total;
  const scenarioB = cumulative.total;
  const delta = scenarioB - scenarioA;
  const determination =
    forecast.data?.determination_disclaimer ?? boot.disclaimers.determination;

  return (
    <div className="view-stack">
      <header className="view-head">
        <div>
          <div className="eyebrow">{t("Person-level review")}</div>
          <h1>{t("Physician Cockpit")}</h1>
          <p className="view-sub">
            {t(
              "Observed cumulative dose, verbatim limit comparison, and a deterministic scenario comparison. Forecast projections are never substituted for a determination.",
            )}
          </p>
        </div>
        <div className="view-head-aside person-picker">
          <label className="field compact-field">
            <span>{t("Person")}</span>
            <select value={person} onChange={(event) => setPerson(event.target.value)}>
              {persons.map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </select>
          </label>
          <label className="field compact-field">
            <span>{t("Scope under review")}</span>
            <select
              value={selectedScope?.key ?? ""}
              onChange={(event) => setSelectedScopeKey(event.target.value)}
            >
              {personScopes.map((scope) => (
                <option key={scope.key} value={scope.key}>
                  {formatPeriod(scope.active_reading?.period ?? null)} ·{" "}
                  {formatDose(scope.active_reading?.dose.value, scope.active_reading?.dose.unit ?? boot.config.limit.unit)} ·{" "}
                  {t(scope.active_reading?.placement ?? "unavailable")} ·{" "}
                  {displayStateLabel(scope.display_state)}
                </option>
              ))}
            </select>
          </label>
        </div>
      </header>

      {hiddenCount > 0 ? (
        <InlineBanner tone="amber" title={t("{n} scope(s) restricted for this role", { n: hiddenCount })}>
          {t(
            "Restricted scopes are excluded from the cumulative arithmetic below. They remain visible in the Command Deck so the restriction is explicit, not a silent omission.",
          )}
        </InlineBanner>
      ) : null}

      {selectedScope && selectedScope.calc.value !== null && limit > 0 ? (() => {
        const dose = Number(selectedScope.calc.value);
        const level = doseAlertLevel(dose, limit);
        if (level === "ok" || level === "unavailable" || !Number.isFinite(dose)) return null;
        return (
          <div className={`dose-person-alert is-${level}`} role="status">
            <AlertIcon size={16} />
            <div>
              <strong>
                {level === "over"
                  ? t("Annual dose limit exceeded")
                  : level === "reached"
                    ? t("Annual dose limit reached")
                    : t("Doctor is nearing the annual dose limit")}
              </strong>
              <span>
                {formatPercent(dose / limit)} {t("of the annual limit")} · {formatDoseValue(dose, 2)} / {formatDoseValue(limit, 0)} mSv
              </span>
            </div>
          </div>
        );
      })() : null}

      <div className="physician-grid">
        <section className="panel cumulative-panel" aria-label={t("Cumulative dose")}>
          <header className="panel-head">
            <div>
              <div className="eyebrow">{t("Observed cumulative")}</div>
              <h2>{person}</h2>
            </div>
            <StatusChip
              label={t("Computed scopes: {n}", { n: cumulative.count })}
              tone="teal"
              dot={false}
            />
          </header>
          <div className="panel-body cumulative-body">
            <div className="cumulative-hero">
              <div className="cumulative-value mono">
                {formatDoseValue(cumulative.total, 2)}
                <span className="cumulative-unit">{boot.config.limit.unit}</span>
              </div>
              <div className="cumulative-sub">{t("Sum of computed scope values for {year}.", { year: referenceYear || t("current period") })}</div>
              <div className="cumulative-meter" aria-hidden>
                <span style={{ width: `${Math.min(100, Math.max(0, fraction * 100))}%` }} />
              </div>
              <div className="cumulative-percent">
                {formatPercent(fraction)} {t("of annual limit")}
              </div>
            </div>
            <div
              className={`career-cumulative${
                careerFraction !== null && careerFraction >= 1
                  ? " is-critical"
                  : careerFraction !== null && careerFraction >= 0.8
                    ? " is-near"
                    : ""
              }`}
            >
              <div>
                <span className="label">{t("Career cumulative dose")}</span>
                <strong>
                  {formatDoseValue(careerTotal, 2)}
                  <span className="career-cumulative-unit">{boot.config.limit.unit}</span>
                </strong>
              </div>
              <div className="career-cumulative-meta">
                <span>
                  {careerAvailable
                    ? `${formatPercent(careerFraction ?? 0)} ${t("of career limit")}`
                    : t("no career limit configured")}
                </span>
                <span>
                  {careerAvailable
                    ? `${formatDoseValue(careerLimit, 0)} ${boot.config.limit.unit} · ${careerCount} ${t("years")}`
                    : t("career limit is not present in the configuration")}
                </span>
              </div>
            </div>
            <dl className="cumulative-facts">
              <div>
                <dt>{t("configured limit")}</dt>
                <dd className="mono">
                  {boot.config.limit.value} {boot.config.limit.unit}
                </dd>
              </div>
              <div>
                <dt>{t("limit name")}</dt>
                <dd>{t(boot.config.limit.name)}</dd>
              </div>
              <div>
                <dt>{t("Career limit")}</dt>
                <dd className="mono">
                  {careerAvailable
                    ? `${formatDoseValue(careerLimit, 0)} ${boot.config.limit.unit}`
                    : t("not configured")}
                </dd>
              </div>
              <div>
                <dt>{t("limit version")}</dt>
                <dd className="mono">{boot.config.limit.version}</dd>
              </div>
              <div>
                <dt>{t("scopes not computed")}</dt>
                <dd className="mono">{cumulative.excluded}</dd>
              </div>
            </dl>
            <p className="inline-note">
              {t(
                "Arithmetic is labelled; it is not a determination and not a safe allowance. Each scope carries its own server-generated limit-comparison label. Internal dosimeter readings are excluded from the cumulative.",
              )}
            </p>
          </div>
        </section>

        <section className="panel arc-panel" aria-label={t("Lifetime depletion arc")}>
          <header className="panel-head">
            <div>
              <div className="eyebrow">{t("Lifetime depiction")}</div>
              <h2>{t("Lifetime Depletion Arc")}</h2>
            </div>
            <span className="mono arc-mode">{modelApplicable ? t("model interval available") : t("no model projection")}</span>
          </header>
          <div className="panel-body">
            <DepletionArc
              fraction={Number.isFinite(fraction) ? fraction : 0}
              interval={interval}
              intervalLabel={forecast.data?.uncertainty?.label ?? null}
              limitedHistory={Boolean(forecast.data?.limited_history)}
              careerAvailable={careerAvailable}
              careerFraction={careerFraction}
              careerTotal={careerTotal}
              careerLimit={careerLimit}
              careerCount={careerCount}
              modelApplicable={modelApplicable}
              reason={
                forecast.status === "error"
                  ? forecast.error
                  : forecast.data?.model_not_applicable
                    ? forecast.data.reason ?? "model not applicable"
                    : forecast.data?.reason ?? null
              }
              total={cumulative.total}
              unit={boot.config.limit.unit}
              count={cumulative.count}
            />
            <p className="inline-note">
              {t(
                "The inner ring uses the selected year's observed external cumulative dose against the annual limit. The outer career ring sums the latest external reading for every year and compares it with the configured career limit.",
              )}
            </p>
          </div>
        </section>
      </div>

      <section className="panel dose-history-panel" aria-label={t("Dose history by year")}>
        <header className="panel-head">
          <div>
            <div className="eyebrow">{t("Annual dose history")}</div>
            <h2>{t("Dose history by year")}</h2>
          </div>
          <div className="dose-history-controls">
            <div className="chart-toggle" role="group" aria-label={t("Chart type")}>
              {(["bar", "line", "area"] as const).map((type) => (
                <button
                  key={type}
                  type="button"
                  className={`chart-toggle-btn${chartType === type ? " is-active" : ""}`}
                  aria-pressed={chartType === type}
                  onClick={() => setChartType(type)}
                >
                  {t(type === "bar" ? "Bars" : type === "line" ? "Line" : "Area")}
                </button>
              ))}
            </div>
            <span className="mono dose-history-meta">
              {doseHistory.length} {t("years")} · {boot.config.limit.unit}
            </span>
          </div>
        </header>
        <div className="panel-body">
          <DoseHistoryChart
            data={doseHistory}
            limit={limit}
            unit={boot.config.limit.unit}
            selectedYear={referenceYear}
            chartType={chartType}
            onOpenScope={onOpenScope}
          />
        </div>
      </section>

      <div className="physician-grid physician-grid-lower">
        <section className="panel limit-panel" aria-label={t("Limit comparison")}>
          <header className="panel-head">
            <div>
              <div className="eyebrow">{t("Selected scope")}</div>
              <h2>{t("Limit comparison")}</h2>
            </div>
            {selectedScope ? (
              <StatusChip
                label={displayStateLabel(selectedScope.display_state)}
                tone={displayStateTone(selectedScope.display_state, selectedScope.competing)}
              />
            ) : null}
          </header>
          <div className="panel-body">
            {selectedScope ? (
              <>
                <div className="limit-hero">
                  <p className="comparison-text large">
                    {selectedScope.hidden
                      ? `${t("restricted")} — ${t(selectedScope.hidden)}`
                      : comparisonLabel(selectedScope.comparison)}
                  </p>
                  <div className="limit-tags">
                    <span className="tag">{t(selectedScope.comparison.classification)}</span>
                    <span className="tag mono">
                      {t("scope")} {selectedScope.badge_id ?? t("no badge")}
                    </span>
                  </div>
                </div>
                <dl className="limit-facts">
                  <div>
                    <dt>{t("configured limit")}</dt>
                    <dd className="mono">
                      {boot.config.limit.value} {boot.config.limit.unit}
                    </dd>
                  </div>
                  <div>
                    <dt>{t("scope calc status")}</dt>
                    <dd>{calcLabel(selectedScope.calc.status)}</dd>
                  </div>
                  <div>
                    <dt>{t("reading dose")}</dt>
                    <dd className="mono">
                      {selectedScope.hidden
                        ? t("restricted")
                        : formatDose(
                            selectedScope.active_reading?.dose.value,
                            selectedScope.active_reading?.dose.unit,
                          )}
                    </dd>
                  </div>
                </dl>
                <button
                  type="button"
                  className="btn btn-sm btn-ghost open-scope-btn"
                  onClick={() => onOpenScope(selectedScope.key)}
                >
                  {t("Open full scope")} <ArrowRightIcon size={14} />
                </button>
              </>
            ) : (
              <p className="unavailable-text">{t("unavailable — no scope selected")}</p>
            )}
          </div>
        </section>

        <section className="panel scenario-panel" aria-label={t("Scenario comparison")}>
          <header className="panel-head">
            <div>
              <div className="eyebrow">{t("Deterministic comparison")}</div>
              <h2>{t("Scenario A vs B")}</h2>
            </div>
          </header>
          <div className="panel-body">
            <div className="scenario-grid">
              <div className="scenario-card">
                <div className="scenario-card-head">
                  <span className="scenario-badge">A</span>
                  <span className="scenario-label">{t("Assumption A")}</span>
                </div>
                <p>{t("Observed cumulative excluding the selected scope.")}</p>
                <div className="scenario-value mono">
                  {formatDoseValue(scenarioA, 2)}
                  <span className="scenario-unit">{boot.config.limit.unit}</span>
                </div>
                <div className="scenario-note mono">
                  {scopeCountText(cumulative.count)}
                  {selectedValue !== null ? ` − ${t("selected")}` : ` (${t("selected not computed")})`}
                </div>
              </div>
              <div className="scenario-card scenario-b">
                <div className="scenario-card-head">
                  <span className="scenario-badge">B</span>
                  <span className="scenario-label">{t("Assumption B")}</span>
                </div>
                <p>{t("Observed cumulative including the selected scope.")}</p>
                <div className="scenario-value mono">
                  {formatDoseValue(scenarioB, 2)}
                  <span className="scenario-unit">{boot.config.limit.unit}</span>
                </div>
                <div className="scenario-note mono">
                  {t("Computed scopes: {n}", { n: cumulative.count })}
                </div>
              </div>
              <div className="scenario-delta">
                <span className="scenario-label">Δ B − A</span>
                <span className="mono scenario-delta-value">
                  {delta >= 0 ? "+" : ""}
                  {formatDoseValue(delta, 2)}
                  <span className="scenario-delta-unit">{boot.config.limit.unit}</span>
                </span>
                <span className="mono scenario-delta-note">
                  {selectedValue !== null
                    ? `${t("selected scope value")} ${formatDoseValue(selectedValue, 2)}`
                    : t("no computed value for selected scope; no imputation")}
                </span>
              </div>
            </div>
            <p className="inline-note">
              {t(
                'Both assumptions and every value are explicit. This is arithmetic on recorded values, not a forecast. No "additional safe years" metric exists in this product.',
              )}
            </p>
          </div>
        </section>
      </div>

      <section className="panel forecast-panel" aria-label={t("Forecast")}>
        <header className="panel-head forecast-head">
          <div>
            <div className="eyebrow">{t("Forecast · decision support only")}</div>
            <h2>{t("Model output and fallback")}</h2>
          </div>
          <span className="mono forecast-model">
            {forecast.data
              ? `${forecast.data.model_version} · ${t(forecast.data.status)}`
              : t("no model response")}
          </span>
        </header>
        <div className="panel-body">
          {forecast.status === "loading" ? (
            <BlockSkeleton lines={3} />
          ) : forecast.status === "error" || forecast.data?.model_not_applicable ? (
            <div className="forecast-unavailable">
              <div className="forecast-banner" role="alert">
                <strong>{t("model not applicable")}</strong>
                <span>
                  {forecast.status === "error"
                    ? t("Forecast request failed: {error}. No projection is inferred in its place.", { error: forecast.error ?? "unknown" })
                    : t(forecast.data?.reason ?? "the server reports the model is not applicable")}
                </span>
              </div>
              <div className="forecast-fallback">
                <div className="forecast-fallback-label">{t("Deterministic comparison")}</div>
                <p className="comparison-text">
                  {selectedScope ? comparisonLabel(selectedScope.comparison) : t("unavailable — no scope selected")}
                </p>
                <div className="mono forecast-fallback-meta">
                  {t("Forecasts enabled")}: {boot.config.forecasts_enabled ? t("true") : t("false")} ·{" "}
                  {t("validation study")}: {boot.config.validation_study ? t("true") : t("false")}
                </div>
              </div>
            </div>
          ) : forecast.status === "ready" && forecast.data ? (
            forecast.data.available && forecast.data.projection ? (
              <div className="forecast-available">
                {forecast.data.fallback ? (
                  <div className="forecast-flag" role="note">
                    <AlertIcon size={15} />
                    <div>
                      <strong>
                        {forecast.data.limited_history
                          ? t("Limited history ({n})", { n: forecast.data.history_count ?? 1 })
                          : t("Deterministic fallback")}
                      </strong>
                      <span>
                        {forecast.data.limited_history
                          ? t(
                              "Validated readings: {n}. The last observation is carried forward; this is not a trend and not a validated model.",
                              { n: forecast.data.history_count ?? 1 },
                            )
                          : t(
                              "Weighted mean of the last three validated readings with the observed range. Not a validated clinical model; C-06 remains open.",
                            )}
                      </span>
                    </div>
                  </div>
                ) : (
                  <div className="forecast-flag forecast-flag-model" role="note">
                    <AlertIcon size={15} />
                    <div>
                      <strong>{t("Machine-learning history model")}</strong>
                      <span>
                        {t(
                          "Trained on synthetic workers. Not a validated clinical model; C-06 remains open. Decision support only.",
                        )}
                      </span>
                    </div>
                  </div>
                )}

                <div className="forecast-layout">
                  <section className="forecast-hero" aria-label={t("Projected next period")}>
                    <span className="forecast-hero-label">{t("Projected next period")}</span>
                    <div className="forecast-hero-value">
                      {forecast.data.projection.value.toFixed(2)}
                      <span className="forecast-hero-unit">{forecast.data.projection.unit}</span>
                    </div>
                    <div className="forecast-hero-interval">
                      {forecast.data.limited_history ? (
                        <span>{t("single observation — no interval")}</span>
                      ) : (
                        <>
                          <span>{t(forecast.data.uncertainty?.label ?? "90% interval")}</span>
                          <span className="mono">
                            {forecast.data.projection.interval_90[0].toFixed(2)} –{" "}
                            {forecast.data.projection.interval_90[1].toFixed(2)}{" "}
                            {forecast.data.projection.unit}
                          </span>
                        </>
                      )}
                    </div>
                    <div className="forecast-hero-meta">
                      <span>{t("horizon")}</span>
                      <strong className="mono">
                        {forecast.data.horizon?.period_end ?? t("unavailable")}
                      </strong>
                    </div>
                  </section>

                  <dl className="forecast-facts">
                    <div>
                      <dt>{t("uncertainty")}</dt>
                      <dd>{t(forecast.data.uncertainty?.method ?? t("unavailable"))}</dd>
                    </div>
                    <div>
                      <dt>{t("readings used")}</dt>
                      <dd className="mono">
                        {forecast.data.data_completeness?.readings ?? t("unavailable")}
                      </dd>
                    </div>
                    <div>
                      <dt>{t("Model status")}</dt>
                      <dd>{t("not validated")}</dd>
                    </div>
                    {forecast.data.uncertainty?.wide ? (
                      <div className="forecast-facts-warn">
                        <dt>{t("wide interval")}</dt>
                        <dd>{t("yes")}</dd>
                      </div>
                    ) : null}
                  </dl>
                </div>

                <section className="forecast-block">
                  <h3>{t("Assumptions")}</h3>
                  <ul className="assumption-list">
                    {forecast.data.assumptions.map((assumption) => (
                      <li key={assumption}>{t(assumption)}</li>
                    ))}
                  </ul>
                </section>

                <section className="forecast-model-card">
                  <div className="forecast-model-head">
                    <h3>{t("Model card")}</h3>
                    <span className="mono">
                      {t(forecast.data.model_card.name)} · {forecast.data.model_card.version}
                    </span>
                  </div>
                  <dl className="forecast-model-grid">
                    <div>
                      <dt>{t("Intended use")}</dt>
                      <dd>{t(forecast.data.model_card.intended_use)}</dd>
                    </div>
                    <div>
                      <dt>{t("Not intended for")}</dt>
                      <dd>{t(forecast.data.model_card.not_intended_use)}</dd>
                    </div>
                    <div>
                      <dt>{t("Calibration")}</dt>
                      <dd>
                        {t(forecast.data.model_card.calibration)}
                        {forecast.data.model_metrics?.mae != null ? (
                          <>
                            {" · MAE "}
                            {forecast.data.model_metrics.mae.toFixed(2)} mSv
                            {forecast.data.model_metrics.coverage_90 != null ? (
                              <>
                                {" · "}
                                {t("coverage")}{" "}
                                {(forecast.data.model_metrics.coverage_90 * 100).toFixed(1)}%
                              </>
                            ) : null}
                          </>
                        ) : null}
                      </dd>
                    </div>
                  </dl>
                </section>
              </div>
            ) : (
              <div className="forecast-unavailable">
                <div className="forecast-banner" role="alert">
                  <strong>{t("forecast unavailable")}</strong>
                  <span>{t(forecast.data.reason ?? "no reason reported")}</span>
                </div>
                <div className="forecast-fallback">
                  <div className="forecast-fallback-label">{t("Deterministic comparison")}</div>
                  <p className="comparison-text">
                    {selectedScope ? comparisonLabel(selectedScope.comparison) : t("unavailable — no scope selected")}
                  </p>
                </div>
              </div>
            )
          ) : (
            <p className="unavailable-text">{t("unavailable — no forecast request was made")}</p>
          )}

          <div className="forecast-disclaimer" role="note">
            <strong>{t("Determination disclaimer")}</strong>
            <p>{t(determination)}</p>
            <p className="mono">{t(boot.disclaimers.forecast)}</p>
          </div>
        </div>
      </section>

      <section className="panel person-scopes-panel" aria-label={t("Person scope list")}>
        <header className="panel-head">
          <div>
            <div className="eyebrow">{t("Scope set")}</div>
            <h2>
              {person} <span className="count-badge mono">{personScopes.length}</span>
            </h2>
          </div>
        </header>
        <div className="table-scroll">
          <table className="data-table person-table">
            <caption className="sr-only">{t("Scopes for the selected person")}</caption>
            <thead>
              <tr>
                <th scope="col">{t("Period")}</th>
                <th scope="col">{t("Placement")}</th>
                <th scope="col" className="align-right">{t("Dose")}</th>
                <th scope="col">{t("State")}</th>
                <th scope="col">{t("Calc")}</th>
                <th scope="col">{t("Eligibility")}</th>
                <th scope="col" />
              </tr>
            </thead>
            <tbody>
              {personScopes.map((scope) => (
                <tr
                  key={scope.key}
                  className={scope.key === selectedScopeKey ? "is-selected" : ""}
                  onClick={() => setSelectedScopeKey(scope.key)}
                >
                  <td className="mono">{formatPeriod(scope.active_reading?.period ?? null)}</td>
                  <td>{scope.active_reading?.placement ? t(scope.active_reading.placement) : "—"}</td>
                  <td className="align-right mono">
                    {scope.hidden
                      ? t("restricted")
                      : formatDose(scope.active_reading?.dose.value, scope.active_reading?.dose.unit)}
                  </td>
                  <td>
                    <StatusChip
                      label={displayStateLabel(scope.display_state)}
                      tone={displayStateTone(scope.display_state, scope.competing)}
                    />
                  </td>
                  <td className="mono">{calcLabel(scope.calc.status)}</td>
                  <td>
                    {scope.eligibility?.eligible ? (
                      <span className="mono">{t("eligible")}</span>
                    ) : (
                      <span className="mono unavailable-text">
                        {scope.eligibility?.failed_condition ?? "unavailable"}
                      </span>
                    )}
                  </td>
                  <td>
                    <button
                      type="button"
                      className="btn btn-sm btn-ghost"
                      onClick={(event) => {
                        event.stopPropagation();
                        onOpenScope(scope.key);
                      }}
                    >
                      {t("Open")}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <footer className="panel-foot">
          {t("Role {role} · read-only in this view. Actions live in the scope drawer on the Command Deck.", {
            role,
          })}
        </footer>
      </section>
    </div>
  );
}
