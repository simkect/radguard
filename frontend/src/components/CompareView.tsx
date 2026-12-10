import { useMemo, useState } from "react";
import type { Bootstrap, ScopeView } from "../types";
import { t } from "../lib/i18n";
import { latestDoctorDoses, type DoctorDoseRow } from "../lib/doseAlerts";
import { departmentLabel, formatDoseValue, formatPercent } from "../lib/format";
import { DoseAlertsPanel } from "./DoseAlertsPanel";
import { EmptyState } from "./EmptyState";
import { SearchIcon } from "./Icons";

export interface CompareViewProps {
  scopes: ScopeView[];
  boot: Bootstrap | null;
  onOpenScope: (key: string) => void;
}

type Filter = "all" | "near" | "critical" | "ok";
type Sort = "percent" | "name" | "department";

function statusLabel(level: DoctorDoseRow["level"]): string {
  if (level === "over") return t("Limit exceeded");
  if (level === "reached") return t("Limit reached");
  if (level === "near") return t("Nearing limit");
  if (level === "unavailable") return t("No valid reading");
  return t("Within limit");
}

export function CompareView({ scopes, boot, onOpenScope }: CompareViewProps) {
  const limit = Number(boot?.config.limit.value ?? 20) || 20;
  const careerLimit = Number(boot?.config.career_limit?.value ?? Number.NaN);
  const rows = useMemo(() => latestDoctorDoses(scopes, limit), [scopes, limit]);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState<Filter>("all");
  const [sort, setSort] = useState<Sort>("percent");

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    const next = rows.filter((row) => {
      if (needle) {
        const haystack =
          `${row.person} ${row.department} ${departmentLabel(row.department)} ${row.badge}`.toLowerCase();
        if (!haystack.includes(needle)) return false;
      }
      if (filter === "near") return row.level === "near";
      if (filter === "critical") return row.level === "reached" || row.level === "over";
      if (filter === "ok") return row.level === "ok";
      return true;
    });
    if (sort === "name") return [...next].sort((a, b) => a.person.localeCompare(b.person));
    if (sort === "department") {
      return [...next].sort(
        (a, b) =>
          departmentLabel(a.department).localeCompare(departmentLabel(b.department)) ||
          a.person.localeCompare(b.person),
      );
    }
    return next;
  }, [rows, query, filter, sort]);

  const critical = rows.filter((row) => row.level === "reached" || row.level === "over");
  const near = rows.filter((row) => row.level === "near");
  const highest = rows[0];

  return (
    <div className="view-stack compare-view">
      <header className="view-head">
        <div>
          <div className="eyebrow">{t("Population comparison")}</div>
          <h1>{t("Compare doctors")}</h1>
          <p className="view-sub">
            {t(
              "Every doctor in the database, compared against the annual limit. Warning starts at 80%; the annual limit is {limit} mSv.",
              { limit: formatDoseValue(limit, 0) },
            )}
          </p>
        </div>
        <div className="compare-limit-badge">
          <span>{t("Annual limit")}</span>
          <strong className="mono">{formatDoseValue(limit, 0)} mSv</strong>
        </div>
      </header>

      <div className="compare-summary">
        <div className="compare-kpi">
          <span>{t("Doctors")}</span>
          <strong>{rows.length}</strong>
          <small>{t("latest annual reading")}</small>
        </div>
        <div className="compare-kpi is-near">
          <span>{t("Nearing limit")}</span>
          <strong>{near.length}</strong>
          <small>{t("80% or more")}</small>
        </div>
        <div className="compare-kpi is-critical">
          <span>{t("Limit reached")}</span>
          <strong>{critical.length}</strong>
          <small>{t("at or above 100%")}</small>
        </div>
        <div className="compare-kpi">
          <span>{t("Highest dose")}</span>
          <strong className="mono">
            {highest?.value != null ? formatDoseValue(highest.value, 2) : "—"}
          </strong>
          <small>{highest ? highest.person : t("unavailable")}</small>
        </div>
      </div>

      <DoseAlertsPanel rows={rows} limit={limit} onOpenScope={onOpenScope} compact />

      <section className="panel compare-panel" aria-label={t("All doctors")}>
        <header className="panel-head compare-head">
          <div>
            <div className="eyebrow">{t("All doctors")}</div>
            <h2>{t("Dose comparison")}</h2>
          </div>
          <span className="mono compare-count">
            {filtered.length} / {rows.length}
          </span>
        </header>

        <div className="compare-toolbar">
          <label className="compare-search">
            <SearchIcon size={14} />
            <input
              type="search"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
              placeholder={t("Search doctor, department or badge")}
              aria-label={t("Search doctor, department or badge")}
            />
          </label>
          <div className="compare-filters" role="group" aria-label={t("Filter by status")}>
            {(["all", "near", "critical", "ok"] as const).map((value) => (
              <button
                key={value}
                type="button"
                className={`compare-filter${filter === value ? " is-active" : ""}`}
                aria-pressed={filter === value}
                onClick={() => setFilter(value)}
              >
                {value === "all"
                  ? t("All")
                  : value === "near"
                    ? t("Nearing")
                    : value === "critical"
                      ? t("At or over limit")
                      : t("Within limit")}
              </button>
            ))}
          </div>
          <label className="compare-sort">
            <span>{t("Sort")}</span>
            <select value={sort} onChange={(event) => setSort(event.target.value as Sort)}>
              <option value="percent">{t("Highest percentage")}</option>
              <option value="name">{t("Name")}</option>
              <option value="department">{t("Department")}</option>
            </select>
          </label>
        </div>

        {filtered.length === 0 ? (
          <EmptyState title={t("No doctors match this filter")}>
            <p>{t("Clear the search or choose another status filter.")}</p>
          </EmptyState>
        ) : (
          <div className="compare-table-wrap">
            <table className="compare-table">
              <thead>
                <tr>
                  <th>{t("Doctor")}</th>
                  <th>{t("Department")}</th>
                  <th>{t("Year")}</th>
                  <th className="is-numeric">{t("Annual dose")}</th>
                  <th className="is-numeric">
                    {t("Career")}
                    {Number.isFinite(careerLimit) ? ` · ${formatDoseValue(careerLimit, 0)} mSv` : ""}
                  </th>
                  <th>{t("Share of limit")}</th>
                  <th>{t("Status")}</th>
                  <th>{t("Badge")}</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((row) => (
                  <tr
                    key={row.key}
                    tabIndex={0}
                    onClick={() => onOpenScope(row.key)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter" || event.key === " ") {
                        event.preventDefault();
                        onOpenScope(row.key);
                      }
                    }}
                  >
                    <td>
                      <span className="compare-person">
                        <span className="compare-avatar" aria-hidden>
                          {row.person
                            .split(/\s+/)
                            .slice(0, 2)
                            .map((part) => part[0])
                            .join("")}
                        </span>
                        <span>{row.person}</span>
                      </span>
                    </td>
                    <td className="compare-dept">{departmentLabel(row.department)}</td>
                    <td className="mono">{row.year}</td>
                    <td className="mono is-numeric">
                      {row.value !== null ? formatDoseValue(row.value, 2) : "—"}{" "}
                      {row.value !== null ? <span className="compare-unit">mSv</span> : null}
                    </td>
                    <td className="mono is-numeric">
                      {row.careerValue !== null ? formatDoseValue(row.careerValue, 2) : "—"}
                      {row.careerPercent !== null ? (
                        <span
                          className={`compare-career-percent${
                            row.careerPercent !== null && row.careerPercent >= 100
                              ? " is-critical"
                              : row.careerPercent !== null && row.careerPercent >= 80
                                ? " is-near"
                                : ""
                          }`}
                        >
                          {formatPercent(row.careerPercent / 100)}
                        </span>
                      ) : null}
                    </td>
                    <td>
                      <div className="compare-share">
                        <div className="compare-track" aria-hidden>
                          <span
                            className={`compare-fill is-${row.level}`}
                            style={{ width: `${Math.min(100, row.percent ?? 0)}%` }}
                          />
                          <span className="compare-warning-mark" />
                        </div>
                        <span className={`compare-percent is-${row.level}`}>
                          {row.percent !== null ? formatPercent(row.percent / 100) : "—"}
                        </span>
                      </div>
                    </td>
                    <td>
                      <span className={`dose-status is-${row.level}`}>{statusLabel(row.level)}</span>
                    </td>
                    <td className="mono compare-badge">{row.badge}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  );
}
