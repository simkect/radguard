import { useMemo, useState } from "react";
import type { ScopeView } from "../types";
import {
  calcLabel,
  calcTone,
  displayStateLabel,
  displayStateTone,
  formatDoseValue,
  formatPeriod,
  shortId,
  stateGroup,
} from "../lib/format";
import { SearchIcon, XIcon } from "./Icons";
import { t } from "../lib/i18n";
import { StatusChip } from "./StatusChip";
import { SkeletonRows } from "./Skeleton";
import { EmptyState } from "./EmptyState";
import { checkLabel } from "./EligibilityList";

type FilterKey = "all" | "authoritative" | "pending" | "quarantine" | "other";

const FILTERS: { key: FilterKey; label: string }[] = [
  { key: "all", label: "All" },
  { key: "authoritative", label: "Authoritative" },
  { key: "pending", label: "Provisional / pending" },
  { key: "quarantine", label: "Quarantine / competing / excluded" },
  { key: "other", label: "Other" },
];

export interface ScopeTableProps {
  scopes: ScopeView[];
  loading: boolean;
  selectedKey: string | null;
  onOpen: (key: string) => void;
  onClearFilters?: () => void;
}

function initials(name: string | null | undefined): string {
  if (!name) return "?";
  const parts = name
    .split(/\s+/)
    .filter(Boolean)
    .filter((part) => !/^(dr|mr|mrs|ms|prof)\.?$/i.test(part));
  if (parts.length === 0) return "?";
  const first = parts[0][0] ?? "";
  const last = parts.length > 1 ? parts[parts.length - 1][0] ?? "" : "";
  return (first + last).toUpperCase() || "?";
}

function doseCell(scope: ScopeView) {
  if (scope.hidden) {
    return (
      <span className="cell-unavailable">
        {t("restricted")} — {t(scope.hidden)}
      </span>
    );
  }
  const reading = scope.active_reading;
  if (!reading) return <span className="cell-unavailable">{t("unavailable — no reading")}</span>;
  return (
    <span className="dose-cell">
      <span className="dose-main">
        <span className="dose-value mono">{formatDoseValue(reading.dose.value, 2)}</span>
        <span className="dose-unit mono">{reading.dose.unit}</span>
      </span>
      <span className="dose-quantity mono">{reading.dose.quantity}</span>
    </span>
  );
}

export function ScopeTable({ scopes, loading, selectedKey, onOpen, onClearFilters }: ScopeTableProps) {
  const [filter, setFilter] = useState<FilterKey>("all");
  const [query, setQuery] = useState("");

  const visibleScopes = useMemo(() => {
    const byPerson = new Map<string, ScopeView>();
    const withoutPerson: ScopeView[] = [];
    for (const scope of scopes) {
      if (!scope.person_ref) {
        withoutPerson.push(scope);
        continue;
      }
      const current = byPerson.get(scope.person_ref);
      if (!current) {
        byPerson.set(scope.person_ref, scope);
        continue;
      }
      const currentEnd = current.active_reading?.period.end ?? "";
      const candidateEnd = scope.active_reading?.period.end ?? "";
      if (candidateEnd > currentEnd) {
        byPerson.set(scope.person_ref, scope);
        continue;
      }
      if (candidateEnd === currentEnd) {
        const currentInternal = current.active_reading?.placement === "internal";
        const candidateInternal = scope.active_reading?.placement === "internal";
        if (currentInternal && !candidateInternal) {
          byPerson.set(scope.person_ref, scope);
        }
      }
    }
    return [...byPerson.values(), ...withoutPerson];
  }, [scopes]);

  const counts = useMemo(() => {
    const result: Record<FilterKey, number> = {
      all: visibleScopes.length,
      authoritative: 0,
      pending: 0,
      quarantine: 0,
      other: 0,
    };
    for (const scope of visibleScopes) {
      result[stateGroup(scope.display_state, scope.competing)] += 1;
    }
    return result;
  }, [visibleScopes]);

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return visibleScopes
      .filter((scope) => (filter === "all" ? true : stateGroup(scope.display_state, scope.competing) === filter))
      .filter((scope) => {
        if (!needle) return true;
        return [
          scope.person_ref,
          scope.badge_id,
          scope.key,
          scope.display_state,
          scope.calc.status,
          scope.eligibility?.failed_condition,
        ]
          .filter(Boolean)
          .some((value) => String(value).toLowerCase().includes(needle));
      })
      .sort((a, b) => {
        const person = (a.person_ref ?? "").localeCompare(b.person_ref ?? "");
        if (person !== 0) return person;
        const period = (a.active_reading?.period.start ?? "").localeCompare(
          b.active_reading?.period.start ?? "",
        );
        if (period !== 0) return period;
        return a.key.localeCompare(b.key);
      });
  }, [visibleScopes, filter, query]);

  return (
    <section className="panel scope-panel" aria-label={t("Scope readings")}>
      <header className="panel-head scope-head">
        <div>
          <div className="eyebrow">{t("Dose scopes")}</div>
          <h2>
            {t("Latest reading per person")} <span className="count-badge mono">{visibleScopes.length}</span>
          </h2>
          <p className="scope-sub">
            {t(
              "Person, badge, period, dose, derived state, calculation status, eligibility and fence.",
            )}
          </p>
        </div>
        <div className="scope-tools">
          <div className="field scope-search-field">
            <span className="label">{t("Search scopes")}</span>
            <label className="search-field">
              <SearchIcon size={15} />
              <span className="sr-only">{t("Search scopes")}</span>
              <input
                type="search"
                value={query}
                placeholder={t("Person, badge, state…")}
                onChange={(event) => setQuery(event.target.value)}
              />
              {query ? (
                <button
                  type="button"
                  className="search-clear"
                  onClick={() => setQuery("")}
                  aria-label={t("Clear search")}
                >
                  <XIcon size={13} />
                </button>
              ) : null}
            </label>
          </div>
        </div>
      </header>

      <div className="filter-row" role="group" aria-label={t("Filter scopes by state")}>
        {FILTERS.map((entry) => (
          <button
            key={entry.key}
            type="button"
            className={`filter-chip filter-${entry.key}${filter === entry.key ? " is-active" : ""}`}
            aria-pressed={filter === entry.key}
            onClick={() => setFilter(entry.key)}
          >
            {t(entry.label)}
            <span className="filter-count mono">{counts[entry.key]}</span>
          </button>
        ))}
        <span className="filter-summary mono">
          {t("{n} of {m} shown", { n: filtered.length, m: visibleScopes.length })}
        </span>
      </div>

      {loading ? (
        <SkeletonRows rows={7} columns={7} />
      ) : visibleScopes.length === 0 ? (
        <EmptyState title={t("No scopes are visible in this session")}>
          {t(
            "The API returned zero scopes. Nothing has been inferred or placeholder-filled. Refresh, or check the API base and role in Settings.",
          )}
        </EmptyState>
      ) : filtered.length === 0 ? (
        <EmptyState
          title={t("No scopes match these filters")}
          action={
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              onClick={() => {
                setFilter("all");
                setQuery("");
                onClearFilters?.();
              }}
            >
              {t("Clear filters")}
            </button>
          }
        >
          {t("The full set is still available; filters only change what is displayed.")}
        </EmptyState>
      ) : (
        <div className="table-scroll">
          <table className="data-table scope-table">
            <caption className="sr-only">
              {t(
                "Authorized scope readings with person, badge, period, dose, derived state, calculation status, eligibility and fence.",
              )}
            </caption>
            <thead>
              <tr>
                <th scope="col">{t("Person / Badge")}</th>
                <th scope="col">{t("Period")}</th>
                <th scope="col" className="align-right">{t("Dose")}</th>
                <th scope="col">{t("State")}</th>
                <th scope="col">{t("Calc")}</th>
                <th scope="col">{t("Eligibility")}</th>
                <th scope="col" className="align-right">{t("Fence")}</th>
              </tr>
            </thead>
            <tbody>
              {filtered.map((scope) => {
                const state = scope.display_state;
                const tone = displayStateTone(state, scope.competing);
                const eligibility = scope.eligibility;
                const selected = scope.key === selectedKey;
                return (
                  <tr
                    key={scope.key}
                    className={`scope-row${selected ? " is-selected" : ""}`}
                    tabIndex={0}
                    role="button"
                    aria-label={t("Open scope {person}, badge {badge}, state {state}", {
                      person: scope.person_ref ?? t("unknown person"),
                      badge: scope.badge_id ?? t("unknown badge"),
                      state: displayStateLabel(state),
                    })}
                    onClick={() => onOpen(scope.key)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter" || event.key === " ") {
                        event.preventDefault();
                        onOpen(scope.key);
                      }
                    }}
                  >
                    <td>
                      <div className="person-cell">
                        <span className="person-avatar" aria-hidden>
                          {initials(scope.person_ref)}
                        </span>
                        <span className="person-text">
                          <span className="person-name">
                            {scope.person_ref ?? t("unavailable — no person")}
                          </span>
                          <span className="person-meta">
                            <span className="badge-pill mono">
                              {scope.badge_id ?? t("no badge")}
                            </span>
                            {scope.hidden ? (
                              <span className="lock-note"> · {t("restricted")}</span>
                            ) : null}
                          </span>
                        </span>
                      </div>
                    </td>
                    <td>
                      <div className="period-cell">
                        <span className="period-main mono">
                          {scope.active_reading
                            ? formatPeriod(scope.active_reading.period)
                            : t("unavailable — no period")}
                        </span>
                        <span className="placement-tag">
                          {scope.active_reading?.placement ? t(scope.active_reading.placement) : "—"}
                        </span>
                      </div>
                    </td>
                    <td className="align-right">{doseCell(scope)}</td>
                    <td>
                      <div className="state-cell">
                        <StatusChip
                          label={scope.competing ? t("Competing") : displayStateLabel(state)}
                          tone={tone}
                          title={
                            scope.selection_reason
                              ? t(scope.selection_reason)
                              : scope.lineage?.quarantine_reason
                                ? t(scope.lineage.quarantine_reason)
                                : state === "authoritative"
                                  ? t("Authoritative: eligible validated reading")
                                  : undefined
                          }
                        />
                        {scope.competing ? (
                          <span className="under-chip">
                            {t("2 lineages · designation required")}
                          </span>
                        ) : scope.calc.status === "PendingRecalculation" ? (
                          <span className="under-chip mono">
                            {t("attempt")} {shortId(scope.calc.attempt_id)}
                          </span>
                        ) : null}
                      </div>
                    </td>
                    <td>
                      <div className="calc-cell">
                        <StatusChip label={calcLabel(scope.calc.status)} tone={calcTone(scope.calc.status)} />
                        {scope.calc.reason ? (
                          <span className="under-chip" title={scope.calc.reason}>
                            {t(scope.calc.reason)}
                          </span>
                        ) : scope.calc.value ? (
                          <span className="under-chip mono">
                            {t("value")} {formatDoseValue(scope.calc.value, 2)}
                          </span>
                        ) : null}
                      </div>
                    </td>
                    <td>
                      {eligibility ? (
                        <div className="eligibility-cell">
                          <StatusChip
                            label={eligibility.eligible ? t("Eligible") : t("Ineligible")}
                            tone={eligibility.eligible ? "teal" : "amber"}
                          />
                          {!eligibility.eligible ? (
                            <span
                              className="failed-condition"
                              title={eligibility.failed_condition ?? ""}
                            >
                              {eligibility.failed_condition
                                ? checkLabel(eligibility.failed_condition)
                                : t("condition unavailable")}
                            </span>
                          ) : null}
                        </div>
                      ) : (
                        <span className="cell-unavailable">{t("unavailable — no snapshot")}</span>
                      )}
                    </td>
                    <td className="align-right">
                      <span className="fence-pill mono" title={t("Fence value for actions")}>
                        {scope.fence}
                      </span>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      <footer className="panel-foot scope-foot">
        <span>
          {t(
            "All authorized scopes are listed, including ineligible, quarantined, excluded and disputed readings. State is derived by the server, never stored by the UI.",
          )}
        </span>
        <span className="mono foot-compare" title={t("Comparison labels are rendered verbatim")}>
          {t("comparison labels verbatim · not a safe allowance")}
        </span>
      </footer>
    </section>
  );
}
