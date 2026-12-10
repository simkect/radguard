import { useCallback, useEffect, useMemo, useState, type FormEvent } from "react";
import type {
  ActionResponse,
  AuditResponse,
  Bootstrap,
  CalcState,
  PartEResponse,
  Role,
  ScopeView,
} from "../types";
import { ApiError, api, scopeActionPath } from "../lib/api";
import {
  canMutate,
  calcTone,
  comparisonIsBreach,
  comparisonLabel,
  displayStateLabel,
  departmentLabel,
  displayStateTone,
  formatDateTime,
  formatDose,
  formatDoseValue,
  formatPeriod,
  shortId,
  sourceKindLabel,
} from "../lib/format";
import { useDialog } from "../lib/useDialog";
import { EligibilityList } from "./EligibilityList";
import { t } from "../lib/i18n";
import { calcLabel } from "../lib/format";
import { LineageGraph } from "./LineageGraph";
import { Modal } from "./Modal";
import { StatusChip } from "./StatusChip";
import { BlockSkeleton } from "./Skeleton";
import { InlineBanner } from "./InlineBanner";
import {
  AlertIcon,
  ArrowRightIcon,
  BellIcon,
  CloseIcon,
  LockIcon,
  RefreshIcon,
} from "./Icons";

type ActionKind =
  | "dispute"
  | "exclude"
  | "designate"
  | "ordering"
  | "reconstruct"
  | "trigger"
  | "consequential";

const ACTION_LABELS: Record<ActionKind, string> = {
  dispute: "Dispute reading",
  exclude: "Exclude / reinstate",
  designate: "Designate lineage",
  ordering: "Provider ordering",
  reconstruct: "Reconstruct",
  trigger: "Trigger T1–T11",
  consequential: "Consequential use",
};

const ACTION_ENDPOINTS: Record<ActionKind, string> = {
  dispute: "dispute",
  exclude: "exclude",
  designate: "designate",
  ordering: "ordering",
  reconstruct: "reconstruct",
  trigger: "trigger",
  consequential: "consequential-use",
};

export interface ScopeDrawerProps {
  open: boolean;
  scopeKey: string | null;
  scope: ScopeView | null;
  role: Role;
  boot: Bootstrap | null;
  partE: PartEResponse | null;
  audit: AuditResponse | null;
  scopes: ScopeView[];
  onOpenScope: (key: string) => void;
  onClose: () => void;
  onRefresh: () => Promise<void>;
  notify: (tone: "teal" | "amber" | "red" | "neutral", title: string, detail?: string) => void;
}

function ValueOrUnavailable({
  value,
  reason = t("not returned by the API"),
  mono = true,
}: {
  value: string | number | null | undefined;
  reason?: string;
  mono?: boolean;
}) {
  if (value === null || value === undefined || value === "") {
    return <span className="unavailable-text">{t("unavailable")} — {reason}</span>;
  }
  return <span className={mono ? "mono" : undefined}>{value}</span>;
}

const BOUND_INPUT_LABELS: Record<string, string> = {
  config_version: "config version",
  designation_version: "designation version",
  ordering_version: "ordering version",
  reading_id: "reading ID",
  reading_version: "reading version",
};

function boundInputLabel(key: string): string {
  return t(BOUND_INPUT_LABELS[key] ?? key);
}

function boundInputEntries(calc: CalcState): [string, string][] {
  return Object.entries(calc.bound_inputs ?? {}).map(([key, value]) => [
    key,
    value === null || value === undefined ? "unavailable" : String(value),
  ]);
}

function notificationFacts(audit: AuditResponse | null, scopeKey: string) {
  if (!audit) return null;
  const episodes = audit.facts.filter(
    (fact) =>
      fact.type === "notification.episode_opened" && fact.payload.subject === scopeKey,
  );
  if (episodes.length === 0) return null;
  const parents = new Set(episodes.map((fact) => String(fact.payload.parent_id ?? "")));
  const related = audit.facts.filter(
    (fact) =>
      fact.type.startsWith("notification") &&
      (parents.has(String(fact.payload.parent_id ?? "")) ||
        (fact.payload.subject !== undefined && fact.payload.subject === scopeKey)),
  );
  const statuses = related
    .filter((fact) => fact.type === "notification.aggregate_status_changed")
    .map((fact) => String(fact.payload.status ?? ""));
  const lastStatus = statuses.length > 0 ? statuses[statuses.length - 1] : "unknown";
  return {
    parentId: Array.from(parents)[0] ?? "unknown",
    status: lastStatus,
    facts: related,
  };
}

export function ScopeDrawer({
  open,
  scopeKey,
  scope,
  role,
  boot,
  partE,
  audit,
  scopes,
  onOpenScope,
  onClose,
  onRefresh,
  notify,
}: ScopeDrawerProps) {
  const ref = useDialog(open, onClose);
  const [detail, setDetail] = useState<ScopeView | null>(scope);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [selectedLineage, setSelectedLineage] = useState<string | null>(null);
  const [dialog, setDialog] = useState<ActionKind | null>(null);
  const [dialogLineage, setDialogLineage] = useState<string | undefined>(undefined);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<{ code: string; message: string; status: number } | null>(
    null,
  );
  const [actionNotice, setActionNotice] = useState<string | null>(null);
  const [terminal, setTerminal] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!scopeKey) return;
    setLoading(true);
    try {
      const fresh = await api.get<ScopeView>(`/api/v1/scopes/${encodeURIComponent(scopeKey)}`);
      setDetail(fresh);
      setLoadError(null);
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : String(error));
    } finally {
      setLoading(false);
    }
  }, [scopeKey]);

  useEffect(() => {
    if (!open) return;
    setDetail(scope);
    setLoadError(null);
    setActionError(null);
    setActionNotice(null);
    setTerminal(null);
    setDialog(null);
    setSelectedLineage(scope?.designated_lineage ?? scope?.lineages[0]?.id ?? null);
    void load();
    // scope is only a seed for the first render; refresh always goes to the API.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, scopeKey]);

  useEffect(() => {
    if (detail && !selectedLineage) {
      setSelectedLineage(detail.designated_lineage ?? detail.lineages[0]?.id ?? null);
    }
  }, [detail, selectedLineage]);

  const activeReading = detail?.active_reading ?? null;
  const lineage = useMemo(() => {
    if (!detail) return null;
    return (
      detail.lineages.find((entry) => entry.id === selectedLineage) ??
      detail.lineage ??
      detail.lineages[0] ??
      null
    );
  }, [detail, selectedLineage]);

  const personScopes = useMemo(() => {
    if (!detail?.person_ref) return [];
    return scopes
      .filter((entry) => entry.person_ref === detail.person_ref)
      .sort((a, b) =>
        (a.active_reading?.period.start ?? "").localeCompare(
          b.active_reading?.period.start ?? "",
        ),
      );
  }, [scopes, detail?.person_ref]);
  const externalScopes = personScopes.filter(
    (entry) => entry.active_reading?.placement !== "internal",
  );
  const internalScopes = personScopes.filter(
    (entry) => entry.active_reading?.placement === "internal",
  );

  const renderPersonReading = (entry: ScopeView) => (
    <button
      type="button"
      key={entry.key}
      className={`person-reading-item${entry.key === detail?.key ? " is-current" : ""}`}
      onClick={() => onOpenScope(entry.key)}
    >
      <span className="person-reading-badge mono">
        {entry.badge_id ?? t("no badge")}
      </span>
      <span className="person-reading-meta mono">
        {formatPeriod(entry.active_reading?.period ?? null)} ·{" "}
        {formatDose(
          entry.active_reading?.dose.value,
          entry.active_reading?.dose.unit,
        )}{" "}
        · {t(entry.active_reading?.placement ?? "unavailable")} ·{" "}
        {displayStateLabel(entry.display_state)}
      </span>
    </button>
  );

  const canAct = canMutate(role);
  const notifications = detail ? notificationFacts(audit, detail.key) : null;

  const submit = async (kind: ActionKind, body: Record<string, unknown>) => {
    if (!detail) return;
    setBusy(true);
    setActionError(null);
    setActionNotice(null);
    try {
      const response = await api.post<ActionResponse>(
        scopeActionPath(detail.key, ACTION_ENDPOINTS[kind]),
        body,
      );
      setTerminal(
        `facts=[${response.facts.join(", ")}] seqs=[${response.seqs.join(", ")}] fence=${response.fence}`,
      );
      notify("teal", `${t(ACTION_LABELS[kind])} ${t("committed")}`, `${response.facts.join(", ")} · fence ${response.fence}`);
      setDialog(null);
      await load();
      await onRefresh();
    } catch (error) {
      if (error instanceof ApiError) {
        if (error.status === 409 && error.code === "scope_fence_conflict") {
          setActionNotice(t("scope changed — refreshed"));
          notify("amber", t("scope changed — refreshed"), t("The scope fence moved. The drawer reloaded with the new fence."));
          await load();
          await onRefresh();
        } else {
          setActionError({ code: error.code, message: error.message, status: error.status });
          if (error.status === 409) {
            await load();
            await onRefresh();
          }
        }
      } else {
        setActionError({ code: "client_error", message: String(error), status: 0 });
      }
    } finally {
      setBusy(false);
    }
  };

  if (!open || !scopeKey) return null;

  const stateTone = detail ? displayStateTone(detail.display_state, detail.competing) : "muted";
  const comparison = detail?.comparison;
  const breach = comparisonIsBreach(comparison);

  return (
    <div className="drawer-backdrop" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
      <aside
        className="drawer scope-drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="scope-drawer-title"
        ref={ref}
        tabIndex={-1}
        data-testid="scope-drawer"
      >
        <header className="drawer-head">
          <div className="drawer-head-main">
            <div className="drawer-eyebrow">
              <span className="eyebrow">{t("Scope detail")}</span>
              {detail ? (
                <StatusChip
                  label={detail.competing ? "Competing" : displayStateLabel(detail.display_state)}
                  tone={stateTone}
                />
              ) : null}
            </div>
            <h2 id="scope-drawer-title">
              {detail?.person_ref ?? t("Scope")}{" "}
              <span className="drawer-badge mono">{detail?.badge_id ?? ""}</span>
            </h2>
            <div className="drawer-scope-key mono" title={detail?.key ?? scopeKey}>
              {detail?.key ?? scopeKey}
            </div>
          </div>
          <div className="drawer-head-actions">
            <button
              type="button"
              className="icon-btn"
              onClick={() => void load()}
              aria-label={t("Refresh scope")}
              title={t("Refresh scope")}
            >
              <RefreshIcon size={16} />
            </button>
            <button type="button" className="icon-btn" onClick={onClose} aria-label={t("Close scope detail")}>
              <CloseIcon size={18} />
            </button>
          </div>
        </header>

        <div className="drawer-body">
          {loadError ? (
            <InlineBanner
              tone="red"
              title={t("Scope refresh failed")}
              onRetry={() => void load()}
            >
              {loadError}. {t("The last loaded values are still shown below; actions may be rejected by a stale fence.")}
            </InlineBanner>
          ) : null}

          {detail?.hidden ? (
            <InlineBanner tone="amber" title={t("Restricted by role — values masked in this client")}>
              <span className="mono">{t(detail.hidden)}</span>. {t("The scope remains listed to make the restriction explicit; masking is a display decision, not an API omission.")}
            </InlineBanner>
          ) : null}

          {loading && !detail ? (
            <BlockSkeleton lines={8} />
          ) : !detail ? (
            <InlineBanner tone="amber" title={t("Scope unavailable")} onRetry={() => void load()}>
              {t("The API has not returned this scope yet.")}
            </InlineBanner>
          ) : (
            <>
              {personScopes.length > 0 ? (
                <section className="drawer-section" aria-labelledby="person-readings">
                  <div className="section-head">
                    <h3 id="person-readings">{t("Person readings")}</h3>
                    <span className="section-meta mono">{personScopes.length}</span>
                  </div>
                  <div className="person-reading-group">
                    <span className="person-reading-group-label">
                      {t("Internal readings")} · <span className="mono">{internalScopes.length}</span>
                    </span>
                    {internalScopes.length > 0 ? (
                      <div className="person-reading-list">
                        {internalScopes.map(renderPersonReading)}
                      </div>
                    ) : (
                      <p className="inline-note">
                        {t("No internal readings for this person.")}
                      </p>
                    )}
                  </div>
                  <div className="person-reading-group">
                    <span className="person-reading-group-label">
                      {t("External readings")} · <span className="mono">{externalScopes.length}</span>
                    </span>
                    {externalScopes.length > 0 ? (
                      <div className="person-reading-list">
                        {externalScopes.map(renderPersonReading)}
                      </div>
                    ) : (
                      <p className="inline-note">{t("No external readings for this person.")}</p>
                    )}
                  </div>
                </section>
              ) : null}

              <section className="drawer-section" aria-labelledby="dose-heading">
                <div className="section-head">
                  <h3 id="dose-heading">{t("Dose record")}</h3>
                  <span className="section-meta mono">
                    {t("fence")} {detail.fence} · {t("reading")} <ValueOrUnavailable value={shortId(detail.active_reading_id)} reason={t("no active reading")} />
                  </span>
                </div>

                <div className={`dose-card${breach ? " dose-breach" : ""}`}>
                  <div className="dose-hero">
                    {detail.hidden ? (
                      <div className="dose-restricted">
                        <LockIcon size={18} />
                        <span>{t("restricted")}</span>
                      </div>
                    ) : activeReading ? (
                      <>
                        <span className="dose-hero-value mono">
                          {formatDoseValue(activeReading.dose.value, 2)}
                        </span>
                        <span className="dose-hero-unit mono">{activeReading.dose.unit}</span>
                        <span className="dose-hero-quantity mono">{activeReading.dose.quantity}</span>
                      </>
                    ) : (
                      <span className="unavailable-text">{t("no active reading")}</span>
                    )}
                    <span className="dose-hero-placement">
                      {activeReading ? `${t(activeReading.placement)} ${t("placement")}` : ""}
                    </span>
                  </div>

                  <div className="comparison-card">
                    <div className="comparison-head">
                      <span className="comparison-label">{t("Limit comparison · verbatim")}</span>
                      {breach ? (
                        <StatusChip label={t("threshold breach")} tone="red" />
                      ) : comparison?.available ? (
                        <StatusChip label={comparison.sign ? t(comparison.sign) : t("available")} tone="teal" dot={false} />
                      ) : null}
                    </div>
                    <p className="comparison-text">
                      {detail.hidden
                        ? `${t("restricted")} — ${detail.hidden}`
                        : comparisonLabel(comparison)}
                    </p>
                    <div className="comparison-meta mono">
                      {t("classification")} {comparison?.classification ? t(comparison.classification) : t("unavailable")}
                      {comparison?.unit ? ` · ${t("unit")} ${comparison.unit}` : ""}
                      {comparison?.precision_places !== undefined
                        ? ` · ${t("precision")} ${comparison.precision_places}`
                        : ""}
                    </div>
                    <p className="comparison-note">
                      {t("Rendered exactly as returned. This is not a safe allowance and not a determination.")}
                    </p>
                  </div>

                  <div className="record-meta">
                    <section className="record-meta-group" aria-labelledby="dose-measurement">
                      <h4 className="record-meta-title" id="dose-measurement">
                        {t("Measurement")}
                      </h4>
                      <dl className="record-meta-list">
                        <div>
                          <dt>{t("Placement")}</dt>
                          <dd>
                            <ValueOrUnavailable
                              value={activeReading?.placement ? t(activeReading.placement) : null}
                              reason={t("no active reading")}
                              mono={false}
                            />
                          </dd>
                        </div>
                        <div>
                          <dt>{t("Period")}</dt>
                          <dd className="mono">
                            {activeReading ? formatPeriod(activeReading.period) : t("no active reading")}
                          </dd>
                        </div>
                        <div>
                          <dt>{t("Timestamp")}</dt>
                          <dd className="mono">
                            {activeReading ? formatDateTime(activeReading.received_at) : t("unavailable")}
                          </dd>
                        </div>
                      </dl>
                    </section>

                    <section className="record-meta-group" aria-labelledby="dose-source">
                      <h4 className="record-meta-title" id="dose-source">
                        {t("Source data")}
                      </h4>
                      <dl className="record-meta-list">
                        <div>
                          <dt>{t("Provider")}</dt>
                          <dd>
                            <ValueOrUnavailable
                              value={activeReading?.provider}
                              reason={t("provider not recorded")}
                              mono={false}
                            />
                          </dd>
                        </div>
                        <div>
                          <dt>{t("Conversion version")}</dt>
                          <dd>
                            <ValueOrUnavailable
                              value={activeReading?.evidence?.conversion_version}
                              reason={t("conversion version not recorded")}
                            />
                          </dd>
                        </div>
                        <div>
                          <dt>{t("Dosimeter serial")}</dt>
                          <dd>
                            <ValueOrUnavailable
                              value={activeReading?.evidence?.dosimeter_serial}
                              reason={t("serial not recorded")}
                            />
                          </dd>
                        </div>
                        <div>
                          <dt>{t("Source kind")}</dt>
                          <dd>
                            <ValueOrUnavailable
                              value={activeReading?.source_kind ? sourceKindLabel(activeReading.source_kind) : null}
                              reason={t("not recorded")}
                            />
                          </dd>
                        </div>
                        <div>
                          <dt>{t("Reading version")}</dt>
                          <dd>
                            <ValueOrUnavailable value={activeReading?.version} reason={t("not recorded")} />
                          </dd>
                        </div>
                      </dl>
                    </section>

                    {activeReading?.source_kind === "legacy_doc" ? (
                      <section className="record-meta-group record-meta-wide" aria-labelledby="dose-report">
                        <h4 className="record-meta-title" id="dose-report">
                          {t("Report data")}
                        </h4>
                        <dl className="record-meta-list">
                          <div>
                            <dt>{t("Department")}</dt>
                            <dd>{departmentLabel(String(activeReading?.evidence?.department ?? ""))}</dd>
                          </div>
                          <div>
                            <dt>{t("Protocol")}</dt>
                            <dd className="mono">{String(activeReading?.evidence?.protocol ?? "—")}</dd>
                          </div>
                          <div>
                            <dt>{t("Report no.")}</dt>
                            <dd className="mono">{String(activeReading?.evidence?.report_number ?? "—")}</dd>
                          </div>
                          <div>
                            <dt>{t("Report date")}</dt>
                            <dd className="mono">{String(activeReading?.evidence?.report_date ?? "—")}</dd>
                          </div>
                          <div>
                            <dt>{t("Cumulative dose")}</dt>
                            <dd className="mono">
                              {activeReading?.evidence?.cumulative_dose_mSv != null
                                ? `${activeReading.evidence.cumulative_dose_mSv} mSv`
                                : "—"}
                            </dd>
                          </div>
                          <div>
                            <dt>{t("Estimate")}</dt>
                            <dd className="mono">
                              {activeReading?.evidence?.estimate_mSv != null
                                ? `${activeReading.evidence.estimate_mSv} mSv`
                                : "—"}
                            </dd>
                          </div>
                          <div>
                            <dt>{t("Position")}</dt>
                            <dd>{t(String(activeReading?.evidence?.position ?? "external"))}</dd>
                          </div>
                          {activeReading?.evidence?.internal_protocol &&
                          activeReading?.evidence?.position !== "internal" ? (
                            <div>
                              <dt>{t("Internal protocol")}</dt>
                              <dd className="mono">{String(activeReading.evidence.internal_protocol)}</dd>
                            </div>
                          ) : null}
                        </dl>
                      </section>
                    ) : null}
                  </div>

                  <div className="reading-flags">
                    <StatusChip
                      label={activeReading ? t(activeReading.validity) : t("validity unavailable")}
                      tone={
                        activeReading?.validity === "validated_provider" ||
                        activeReading?.validity === "validated_rso_exception"
                          ? "teal"
                          : "amber"
                      }
                      dot={false}
                    />
                    <StatusChip
                      label={activeReading ? t(activeReading.disposition) : t("disposition unavailable")}
                      tone={activeReading?.disposition === "active" ? "teal" : "amber"}
                      dot={false}
                    />
                    <StatusChip
                      label={activeReading?.disputed ? t("disputed") : t("not disputed")}
                      tone={activeReading?.disputed ? "amber" : "neutral"}
                      dot={false}
                    />
                    <StatusChip
                      label={
                        activeReading?.superseded_historical ? t("historical supersession") : t("no historical supersession")
                      }
                      tone={activeReading?.superseded_historical ? "amber" : "neutral"}
                      dot={false}
                    />
                    <StatusChip
                      label={
                        activeReading?.reconstruction_committed ? t("reconstruction committed") : t("reconstruction not committed")
                      }
                      tone={activeReading?.reconstruction_committed ? "teal" : "amber"}
                      dot={false}
                    />
                  </div>
                  {activeReading?.incomplete_reasons?.length ? (
                    <p className="inline-note">
                      {t("Incomplete reasons")}:{" "}
                      <span className="mono">{activeReading.incomplete_reasons.join(", ")}</span>
                    </p>
                  ) : null}
                </div>
              </section>

              <section className="drawer-section" aria-labelledby="elig-heading">
                <div className="section-head">
                  <h3 id="elig-heading">{t("Eligibility checklist")}</h3>
                  <span className="section-meta">{t("12 independent conditions")}</span>
                </div>
                <EligibilityList eligibility={detail.eligibility} />
              </section>

              <section className="drawer-section" aria-labelledby="calc-heading">
                <div className="section-head">
                  <h3 id="calc-heading">{t("Calculation")}</h3>
                  <StatusChip label={calcLabel(detail.calc.status)} tone={calcTone(detail.calc.status)} />
                </div>
                <div className="calc-card">
                  <div className="calc-summary">
                    <div className="calc-stat">
                      <span className="calc-stat-label">{t("Value")}</span>
                      {detail.hidden ? (
                        <span className="unavailable-text">{t("restricted")}</span>
                      ) : detail.calc.value !== null &&
                        detail.calc.value !== undefined &&
                        detail.calc.value !== "" ? (
                        <span className="mono calc-stat-value">{detail.calc.value}</span>
                      ) : (
                        <span className="unavailable-text">{t("not computed")}</span>
                      )}
                    </div>
                    <div className="calc-stat">
                      <span className="calc-stat-label">{t("Reading")}</span>
                      {detail.calc.reading_id ? (
                        <span className="mono">{shortId(detail.calc.reading_id)}</span>
                      ) : (
                        <span className="unavailable-text">{t("not bound")}</span>
                      )}
                    </div>
                    <div className="calc-stat">
                      <span className="calc-stat-label">{t("Computed at")}</span>
                      <span className="mono">
                        {detail.calc.computed_at ? formatDateTime(detail.calc.computed_at) : t("not computed")}
                      </span>
                    </div>
                  </div>

                  <dl className="mini-dl calc-details">
                    <div>
                      <dt>{t("Attempt")}</dt>
                      <dd className="mono">
                        {detail.calc.attempt_id ? shortId(detail.calc.attempt_id) : t("no pending attempt")}
                      </dd>
                    </div>
                    <div>
                      <dt>{t("Reason")}</dt>
                      <dd>{detail.calc.reason ? t(detail.calc.reason) : t("no reason reported")}</dd>
                    </div>
                    <div>
                      <dt>{t("Config version")}</dt>
                      <dd className="mono">{detail.calc.config_version ?? t("not bound")}</dd>
                    </div>
                  </dl>
                  <div className="bound-inputs">
                    <div className="bound-title">{t("Bound inputs")}</div>
                    {boundInputEntries(detail.calc).length === 0 ? (
                      <p className="unavailable-text">{t("unavailable — no bound inputs returned")}</p>
                    ) : (
                      <table className="mini-table">
                        <tbody>
                          {boundInputEntries(detail.calc).map(([key, value]) => (
                            <tr key={key}>
                              <th scope="row">{boundInputLabel(key)}</th>
                              <td className="mono">{value}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    )}
                  </div>
                </div>
              </section>

              <section className="drawer-section" aria-labelledby="lineage-heading">
                <div className="section-head">
                  <h3 id="lineage-heading">{t("Lineage")}</h3>
                  <span className="section-meta mono">
                    {detail.lineages.length} {t("lineages")}
                    {detail.designated_lineage ? ` · ${t("designated")} ${shortId(detail.designated_lineage)}` : ` · ${t("none designated")}`}
                  </span>
                </div>

                {detail.lineages.length > 1 ? (
                  <div className="lineage-selector" role="group" aria-label={t("Lineages in this scope")}>
                    {detail.lineages.map((entry) => (
                      <button
                        key={entry.id}
                        type="button"
                        className={`lineage-tab${entry.id === selectedLineage ? " is-active" : ""}`}
                        aria-pressed={entry.id === selectedLineage}
                        onClick={() => setSelectedLineage(entry.id)}
                      >
                        <span className="mono">{entry.id}</span>
                        {entry.id === detail.designated_lineage ? (
                          <span className="lineage-flag">{t("designated")}</span>
                        ) : null}
                        {entry.quarantine ? <span className="lineage-flag lineage-flag-red">{t("quarantined")}</span> : null}
                        <span className="lineage-count mono">{entry.readings.length} {t("readings")}</span>
                      </button>
                    ))}
                  </div>
                ) : null}

                {lineage ? (
                  <LineageGraph
                    lineage={lineage}
                    activeReadingId={detail.active_reading_id}
                    activeValue={
                      detail.hidden ? "restricted" : activeReading ? formatDoseValue(activeReading.dose.value, 2) : null
                    }
                    activeUnit={activeReading?.dose.unit ?? ""}
                  />
                ) : (
                  <p className="unavailable-text">{t("unavailable — no lineage returned for this scope")}</p>
                )}

                {detail.competing ? (
                  <p className="inline-note amber-note">
                    {t("Competing lineages are visible and unresolved. Selection stays blocked until an RSO designates a lineage.")}
                  </p>
                ) : null}
              </section>

              <section className="drawer-section" aria-labelledby="notif-heading">
                <div className="section-head">
                  <h3 id="notif-heading">{t("Notifications")}</h3>
                  <BellIcon size={15} />
                </div>
                {detail.notification ? (
                  <div className="notification-card">
                    <div className="notification-top">
                      <span className="mono">{detail.notification.parent_id}</span>
                      <StatusChip
                        label={t(detail.notification.aggregate)}
                        tone={
                          detail.notification.aggregate === "Successful"
                            ? "teal"
                            : detail.notification.aggregate === "Escalated" ||
                                detail.notification.aggregate === "Exhausted"
                              ? "amber"
                              : "muted"
                        }
                      />
                    </div>
                    <div className="notification-meta">
                      {t("episode")} {detail.notification.episode} · {t("attempts")} {detail.notification.attempts.length} ·{" "}
                      {detail.notification.attempts
                        .map(
                          (attempt) =>
                            `${attempt.channel} ${attempt.target} (${attempt.transport ? t(attempt.transport) : t("pending")}${
                              attempt.recipient_match === false ? `, ${t("recipient mismatch")}` : ""
                            })`,
                        )
                        .join(" · ") || t("no attempts")}
                    </div>
                  </div>
                ) : notifications ? (
                  <div className="notification-card">
                    <div className="notification-top">
                      <span className="mono">{notifications.parentId}</span>
                      <StatusChip label={t(notifications.status)} tone="amber" />
                    </div>
                    <p className="inline-note">
                      {t("Reconstructed from {n} signed notification facts. The server's live notification projection is absent for this scope, so the audit facts are the only honest source. See Audit Trail.", { n: notifications.facts.length })}
                    </p>
                  </div>
                ) : (
                  <p className="unavailable-text">
                    {t("No notification episode is associated with this scope.")}
                    {audit ? ` ${t("Checked against the loaded audit facts.")}` : ` ${t("Audit facts were not loaded for this role.")}`}
                  </p>
                )}
              </section>

              {canAct ? (
              <section className="drawer-section" aria-labelledby="actions-heading">
                <div className="section-head">
                  <h3 id="actions-heading">{t("Actions")}</h3>
                  <span className="section-meta mono">expected_fence = {detail.fence}</span>
                </div>

                <p className="inline-note">
                  {t(
                    "Every write carries the fence read above. A stale fence returns 409 scope_fence_conflict; the drawer then reloads.",
                  )}
                </p>

                <div className="action-grid">
                  {(Object.keys(ACTION_LABELS) as ActionKind[]).map((kind) => {
                    const label =
                      kind === "exclude"
                        ? activeReading?.disposition === "excluded"
                          ? t("Reinstate reading")
                          : t("Exclude reading")
                        : t(ACTION_LABELS[kind]);
                    return (
                      <button
                        key={kind}
                        type="button"
                        className={`btn action-btn${kind === "consequential" ? " action-primary" : ""}`}
                        onClick={() => {
                          setActionError(null);
                          setActionNotice(null);
                          setDialogLineage(
                            kind === "designate" || kind === "ordering" || kind === "reconstruct"
                              ? selectedLineage ?? undefined
                              : undefined,
                          );
                          setDialog(kind);
                        }}
                      >
                        {label}
                        <ArrowRightIcon size={14} />
                      </button>
                    );
                  })}
                </div>

                {actionNotice ? (
                  <div className="action-notice" role="status">
                    <RefreshIcon size={14} /> {actionNotice}
                  </div>
                ) : null}

                {actionError ? (
                  <InlineBanner
                    tone={actionError.status === 409 ? "amber" : "red"}
                    title={`${actionError.code} · HTTP ${actionError.status}`}
                    onDismiss={() => setActionError(null)}
                  >
                    {actionError.message}
                  </InlineBanner>
                ) : null}

                {terminal ? (
                  <div className="terminal-line" role="status">
                    <span className="terminal-prompt" aria-hidden>
                      $
                    </span>
                    <span className="mono">{terminal}</span>
                  </div>
                ) : null}
              </section>
              ) : null}
            </>
          )}
        </div>

        {dialog && detail && canAct ? (
          <ActionDialog
            kind={dialog}
            detail={detail}
            role={role}
            partE={partE}
            boot={boot}
            audit={audit}
            initialLineage={dialogLineage ?? selectedLineage ?? undefined}
            busy={busy}
            error={actionError}
            notice={actionNotice}
            onClose={() => {
              if (!busy) {
                setDialog(null);
                setActionError(null);
                setActionNotice(null);
              }
            }}
            onSubmit={(body) => void submit(dialog, body)}
          />
        ) : null}
      </aside>
    </div>
  );
}

interface ActionDialogProps {
  kind: ActionKind;
  detail: ScopeView;
  role: Role;
  partE: PartEResponse | null;
  boot: Bootstrap | null;
  audit: AuditResponse | null;
  initialLineage?: string;
  busy: boolean;
  error: { code: string; message: string; status: number } | null;
  notice: string | null;
  onClose: () => void;
  onSubmit: (body: Record<string, unknown>) => void;
}

function suggestedSnapshotSeq(detail: ScopeView, audit: AuditResponse | null, boot: Bootstrap | null): number {
  if (audit) {
    const seqs = audit.facts.filter((fact) => fact.scope === detail.key).map((fact) => fact.seq);
    if (seqs.length > 0) return Math.max(...seqs);
  }
  if (boot) return boot.stats.facts;
  return 0;
}

function ActionDialog({
  kind,
  detail,
  partE,
  boot,
  audit,
  initialLineage,
  busy,
  error,
  notice,
  onClose,
  onSubmit,
}: ActionDialogProps) {
  const active = detail.active_reading;
  const readingOptions = useMemo(() => {
    const ids = new Set<string>();
    if (detail.active_reading_id) ids.add(detail.active_reading_id);
    for (const candidate of detail.candidates) ids.add(candidate);
    for (const lineage of detail.lineages) for (const reading of lineage.readings) ids.add(reading);
    return Array.from(ids);
  }, [detail]);
  const lineageOptions = detail.lineages.map((lineage) => lineage.id);
  const candidates = detail.candidates.length > 0 ? detail.candidates : detail.active_reading_id ? [detail.active_reading_id] : [];

  const [readingId, setReadingId] = useState(
    detail.active_reading_id ?? readingOptions[0] ?? "",
  );
  const [reason, setReason] = useState("");
  const [resolution, setResolution] = useState("rso_exception");
  const [resolve, setResolve] = useState(false);
  const [lineageId, setLineageId] = useState(
    initialLineage ?? detail.designated_lineage ?? lineageOptions[0] ?? "",
  );
  const [basis, setBasis] = useState("");
  const [chosen, setChosen] = useState(candidates[0] ?? "");
  const [event, setEvent] = useState("T1");
  const [use, setUse] = useState(boot?.config.p22_uses[0] ?? "work_planning");
  const [snapshotSeq, setSnapshotSeq] = useState<number>(() => suggestedSnapshotSeq(detail, audit, boot));
  const [secondApprover, setSecondApprover] = useState(false);
  const [breakGlass, setBreakGlass] = useState(false);
  const [confirmed, setConfirmed] = useState(false);

  const currentlyExcluded = active?.disposition === "excluded";
  const requiresConfirm = kind === "consequential" || kind === "exclude";

  const title =
    kind === "exclude"
      ? currentlyExcluded
        ? t("Reinstate reading")
        : t("Exclude reading")
      : t(ACTION_LABELS[kind]);

  const cell = partE?.cells.find(
    (entry) => entry.source === detail.calc.status && entry.event === event,
  );

  const submit = (submitEvent: FormEvent) => {
    submitEvent.preventDefault();
    if (requiresConfirm && !confirmed) return;
    const fence = detail.fence;
    switch (kind) {
      case "dispute":
        onSubmit({ reading_id: readingId, reason, resolve, resolution, expected_fence: fence });
        break;
      case "exclude":
        onSubmit({
          reading_id: readingId,
          reason,
          excluded: !currentlyExcluded,
          expected_fence: fence,
        });
        break;
      case "designate":
        onSubmit({ lineage_id: lineageId, basis, expected_fence: fence });
        break;
      case "ordering":
        onSubmit({ lineage_id: lineageId, chosen, expected_fence: fence });
        break;
      case "reconstruct":
        onSubmit({ lineage_id: lineageId, expected_fence: fence });
        break;
      case "trigger":
        onSubmit({ event, expected_fence: fence });
        break;
      case "consequential":
        onSubmit({
          use,
          snapshot_seq: snapshotSeq,
          second_approver: secondApprover,
          break_glass: breakGlass,
          expected_fence: fence,
        });
        break;
    }
  };

  return (
    <Modal
      open
      title={title}
      eyebrow={`${detail.badge_id ?? t("scope")} · ${t("fence")} ${detail.fence}`}
      onClose={onClose}
      footer={
        <>
          <button type="button" className="btn btn-ghost" onClick={onClose} disabled={busy}>
            {t("Cancel")}
          </button>
          <button
            type="submit"
            form="action-form"
            className={`btn ${kind === "consequential" || kind === "exclude" ? "btn-danger" : "btn-primary"}`}
            disabled={busy || (requiresConfirm && !confirmed)}
          >
            {busy ? t("Committing…") : t("Commit")}
          </button>
        </>
      }
    >
      <form id="action-form" className="action-form" onSubmit={submit}>
        {error ? (
          <InlineBanner tone={error.status === 409 ? "amber" : "red"} title={`${error.code} · HTTP ${error.status}`}>
            {error.message}
            {kind === "consequential" ? (
              <div className="mono error-extra">
                snapshot seq {snapshotSeq} · eligibility {detail.eligibility?.eligible ? "eligible" : "not eligible"}
                {detail.eligibility?.failed_condition ? ` · failed ${detail.eligibility.failed_condition}` : ""}
              </div>
            ) : null}
          </InlineBanner>
        ) : null}
        {notice ? (
          <div className="action-notice" role="status">
            {notice}
          </div>
        ) : null}

        {(kind === "dispute" || kind === "exclude") && (
          <>
            <label className="field">
              <span>{t("Target reading")}</span>
              <select value={readingId} onChange={(change) => setReadingId(change.target.value)}>
                {readingOptions.map((id) => (
                  <option key={id} value={id}>
                    {id}
                    {id === detail.active_reading_id ? t("(active)") : ""}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>{t("Reason (written to the audit chain)")}</span>
              <textarea
                rows={3}
                value={reason}
                required
                minLength={1}
                onChange={(change) => setReason(change.target.value)}
                placeholder={
                  kind === "exclude"
                    ? t("Why is this reading excluded or reinstated?")
                    : t("What is disputed and why?")
                }
              />
            </label>
            {kind === "dispute" ? (
              <div className="field-row">
                <label className="field field-check">
                  <input
                    type="checkbox"
                    checked={resolve}
                    onChange={(change) => setResolve(change.target.checked)}
                  />
                  <span>{t("Resolve immediately")}</span>
                </label>
                <label className="field">
                  <span>{t("Resolution")}</span>
                  <select value={resolution} onChange={(change) => setResolution(change.target.value)}>
                    <option value="rso_exception">{t("RSO exception")}</option>
                    <option value="provider_correction">{t("Provider correction")}</option>
                    <option value="no_change">{t("No change")}</option>
                  </select>
                </label>
              </div>
            ) : null}
          </>
        )}

        {kind === "designate" && (
          <>
            <label className="field">
              <span>{t("Lineage")}</span>
              <select value={lineageId} onChange={(change) => setLineageId(change.target.value)}>
                {lineageOptions.map((id) => (
                  <option key={id} value={id}>
                    {id}
                    {id === detail.designated_lineage ? t("(designated)") : ""}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>{t("Basis")}</span>
              <textarea
                rows={2}
                value={basis}
                onChange={(change) => setBasis(change.target.value)}
                placeholder={t("Basis for designating this lineage")}
              />
            </label>
            <p className="inline-note">
              {t("Competing lineages are never auto-resolved. Designation is an explicit RSO decision and invalidates derived eligibility.")}
            </p>
          </>
        )}

        {kind === "ordering" && (
          <>
            <label className="field">
              <span>Lineage</span>
              <select value={lineageId} onChange={(change) => setLineageId(change.target.value)}>
                {lineageOptions.map((id) => (
                  <option key={id} value={id}>
                    {id}
                  </option>
                ))}
              </select>
            </label>
            <label className="field">
              <span>{t("Provider ordering (graph candidate)")}</span>
              <select value={chosen} onChange={(change) => setChosen(change.target.value)}>
                {candidates.length === 0 ? <option value="">{t("no graph candidates")}</option> : null}
                {candidates.map((id) => (
                  <option key={id} value={id}>
                    {id}
                    {id === detail.active_reading_id ? " (active)" : ""}
                  </option>
                ))}
              </select>
            </label>
            <p className="inline-note">
              {t("Ordering must name a current graph candidate. The server rejects a non-candidate with 422 validation_failed.")}
            </p>
          </>
        )}

        {kind === "reconstruct" && (
          <>
            <label className="field">
              <span>Lineage</span>
              <select value={lineageId} onChange={(change) => setLineageId(change.target.value)}>
                {lineageOptions.map((id) => (
                  <option key={id} value={id}>
                    {id}
                  </option>
                ))}
              </select>
            </label>
            <p className="inline-note">
              {t("Reconstruction re-derives the lineage graph from signed facts and commits a new reconstruction version. It does not rewrite history.")}
            </p>
          </>
        )}

        {kind === "trigger" && (
          <>
            <fieldset className="field">
              <legend>{t("Trigger event")}</legend>
              <div className="trigger-grid">
                {Array.from({ length: 11 }, (_, index) => `T${index + 1}`).map((value) => (
                  <label key={value} className={`trigger-option${event === value ? " is-active" : ""}`}>
                    <input
                      type="radio"
                      name="trigger"
                      value={value}
                      checked={event === value}
                      onChange={() => setEvent(value)}
                    />
                    <span className="mono">{value}</span>
                  </label>
                ))}
              </div>
            </fieldset>
            <div className="trigger-preview">
              <div>
                <span className="label">{t("Part E cell")}</span>
                <span className="mono">
                  {cell ? cell.id : `${detail.calc.status}-${event}`}
                </span>
              </div>
              <div>
                <span className="label">{t("Source status")}</span>
                <span className="mono">{detail.calc.status}</span>
              </div>
              <div>
                <span className="label">{t("Variants")}</span>
                <span className="mono">{cell ? cell.variants.length : "unavailable"}</span>
              </div>
            </div>
            <p className="inline-note">
              {t("Trigger execution uses the server's Part E table. Impossible combinations are recorded as combination_impossible rather than being silently accepted.")}
            </p>
          </>
        )}

        {kind === "consequential" && (
          <>
            <div className={`consequence-preview${detail.eligibility?.eligible ? "" : " is-blocked"}`}>
              <div className="consequence-row">
                <span className="label">{t("Eligibility")}</span>
                <StatusChip
                  label={detail.eligibility?.eligible ? t("eligible") : t("blocked")}
                  tone={detail.eligibility?.eligible ? "teal" : "amber"}
                />
              </div>
              <div className="consequence-row">
                <span className="label">{t("Blocked reason")}</span>
                <span className="mono">
                  {detail.eligibility?.failed_condition ?? t("none reported")}
                </span>
              </div>
              <div className="consequence-row">
                <span className="label">{t("Snapshot seq")}</span>
                <span className="mono">
                  {detail.eligibility?.snapshot.snapshot_seq ?? t("none — display snapshot has no seq")}
                </span>
              </div>
              {!detail.eligibility?.eligible ? (
                <p className="inline-note amber-note">
                  {t("This use is expected to be blocked. The API still writes a signed blocked fact and returns 409; that fact is the evidence, not an error to hide.")}
                </p>
              ) : null}
            </div>
            <div className="field-row">
              <label className="field">
                <span>{t("Use")}</span>
                <select value={use} onChange={(change) => setUse(change.target.value)}>
                  {(boot?.config.p22_uses ?? ["work_planning"]).map((value) => (
                    <option key={value} value={value}>
                      {t(value)}
                    </option>
                  ))}
                </select>
              </label>
              <label className="field">
                <span>{t("Snapshot seq")}</span>
                <input
                  type="number"
                  min={0}
                  value={snapshotSeq}
                  onChange={(change) => setSnapshotSeq(Number(change.target.value))}
                />
              </label>
            </div>
            <p className="field-hint">
              {t("Snapshot seq is derived from the latest loaded audit fact for this scope")}
              {audit ? "" : t(" (audit unavailable; using last known chain sequence)")}
              {t(". The server requires snapshot_seq ≥ the scope's latest fact.")}
            </p>
            <div className="field-row">
              <label className="field field-check">
                <input
                  type="checkbox"
                  checked={secondApprover}
                  onChange={(change) => setSecondApprover(change.target.checked)}
                />
                <span>{t("Second approver present")}</span>
              </label>
              <label className="field field-check">
                <input
                  type="checkbox"
                  checked={breakGlass}
                  onChange={(change) => setBreakGlass(change.target.checked)}
                />
                <span>{t("Break-glass invocation")}</span>
              </label>
            </div>
          </>
        )}

        {requiresConfirm ? (
          <label className="field field-check confirm-check">
            <input
              type="checkbox"
              checked={confirmed}
              onChange={(change) => setConfirmed(change.target.checked)}
            />
            <span>
              {t("I confirm this consequential write. It creates signed facts, bumps the scope fence, and may trigger notifications.")}
            </span>
          </label>
        ) : null}

        <div className="audit-warning">
          <AlertIcon size={15} />
          <span>
            {t("Every action is audited. The submitted body includes {fence}.", { fence: `expected_fence: ${detail.fence}` })}
          </span>
        </div>
      </form>
    </Modal>
  );
}
