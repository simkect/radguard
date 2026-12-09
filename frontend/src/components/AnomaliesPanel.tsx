import { useMemo } from "react";
import { getLang, t, useLanguage } from "../lib/i18n";
import type { AuditResponse, Fact, ScopeView } from "../types";
import { displayStateLabel, shortId, truncateMiddle } from "../lib/format";
import { AlertIcon, ArrowRightIcon, BellIcon, IngestIcon, LinkIcon } from "./Icons";

type AuditState = "ok" | "forbidden" | "unavailable" | "loading";

interface AnomalyItem {
  id: string;
  tone: "red" | "amber" | "muted";
  title: string;
  meta: string;
  scopeKey: string | null;
  seq: number | null;
  source: "scope" | "ingestion" | "notification";
}

export interface AnomaliesPanelProps {
  scopes: ScopeView[];
  audit: AuditResponse | null;
  auditState: AuditState;
  auditError: string | null;
  onOpenScope: (key: string) => void;
  onOpenFact: (seq: number) => void;
}

function payloadString(fact: Fact, key: string): string | null {
  const value = fact.payload[key];
  return typeof value === "string" ? value : null;
}

function scopeAnomalies(scopes: ScopeView[]): AnomalyItem[] {
  const items: AnomalyItem[] = [];
  for (const scope of scopes) {
    const base = scope.key;
    const person = scope.person_ref ?? "unknown person";
    if (scope.lineage?.quarantine) {
      items.push({
        id: `q-${base}`,
        tone: "red",
        title: "Lineage quarantined",
        meta: `${person} · ${scope.lineage.quarantine_reason ?? "reason not reported"}`,
        scopeKey: base,
        seq: null,
        source: "scope",
      });
    }
    if (scope.competing) {
      items.push({
        id: `c-${base}`,
        tone: "red",
        title: "Competing lineages",
        meta: `${person} · ${scope.lineages.length} lineages · designation required`,
        scopeKey: base,
        seq: null,
        source: "scope",
      });
    }
    if (scope.display_state === "excluded" || scope.display_state === "disputed") {
      items.push({
        id: `x-${base}`,
        tone: "amber",
        title: scope.display_state === "excluded" ? "Reading excluded" : "Reading disputed",
        meta: `${person} · ${displayStateLabel(scope.display_state)}`,
        scopeKey: base,
        seq: null,
        source: "scope",
      });
    }
    if (scope.calc.status === "PendingRecalculation") {
      items.push({
        id: `p-${base}`,
        tone: "amber",
        title: "Recalculation pending",
        meta: `${person} · attempt ${shortId(scope.calc.attempt_id)}`,
        scopeKey: base,
        seq: null,
        source: "scope",
      });
    }
  }
  return items;
}

function auditAnomalies(audit: AuditResponse): AnomalyItem[] {
  const items: AnomalyItem[] = [];
  const notifications = new Map<string, { subject: string | null; incident: Fact | null }>();

  for (const fact of audit.facts) {
    if (fact.type.startsWith("ingestion")) {
      const reason = payloadString(fact, "reason") ?? payloadString(fact, "code") ?? "no reason recorded";
      const filename = payloadString(fact, "filename");
      items.push({
        id: `ing-${fact.seq}`,
        tone: fact.type.includes("rejected") ? "red" : "amber",
        title: fact.type.includes("rejected") ? "Ingestion rejected" : "Ingestion quarantined",
        meta: `${filename ?? "unnamed file"} · ${reason}`,
        scopeKey: null,
        seq: fact.seq,
        source: "ingestion",
      });
    }

    if (fact.type === "notification.episode_opened" || fact.type === "notification.episode_reopened") {
      const parent = payloadString(fact, "parent_id");
      if (!parent) continue;
      const existing = notifications.get(parent) ?? { subject: null, incident: null };
      existing.subject = payloadString(fact, "subject") ?? existing.subject;
      existing.incident = existing.incident ?? fact;
      notifications.set(parent, existing);
    }

    const status = payloadString(fact, "status");
    const parent = payloadString(fact, "parent_id");
    const isIncident =
      (fact.type === "notification.aggregate_status_changed" && (status === "Escalated" || status === "Exhausted")) ||
      fact.type === "notification.episode_exhausted" ||
      fact.type === "notification.recipient_mismatch";
    if (isIncident && parent) {
      const existing = notifications.get(parent) ?? { subject: payloadString(fact, "subject"), incident: null };
      existing.incident = fact;
      notifications.set(parent, existing);
    }
  }

  for (const [parent, info] of notifications.entries()) {
    if (!info.incident) continue;
    const fact = info.incident;
    const detail =
      payloadString(fact, "status") ??
      (fact.type === "notification.recipient_mismatch" ? "recipient mismatch" : fact.type);
    items.push({
      id: `ntf-${parent}`,
      tone: "amber",
      title: "Notification escalation / retry",
      meta: `${parent} · ${t(detail)}${info.subject ? ` · ${truncateMiddle(info.subject, 34)}` : ""}`,
      scopeKey: info.subject,
      seq: fact.seq,
      source: "notification",
    });
  }

  return items.sort((a, b) => (b.seq ?? 0) - (a.seq ?? 0));
}

const META_PHRASES = [
  "multiple graph candidates",
  "missing conversion version",
  "designation required",
  "cardinality violation",
  "provider identifier collision",
  "intra-lineage ambiguity",
  "reconstruction in progress",
];

const CONDITION_CODES: Record<string, string> = {
  selectable_active: "Selectable active reading",
  disposition_active: "Disposition active",
  no_competing_lineages: "No competing lineages",
  reconstruction_committed: "Reconstruction committed",
  not_disputed: "Not disputed",
  not_quarantined: "Lineage not quarantined",
};

const SEVERITY_GROUPS = [
  { key: "red", label: "Blocking" },
  { key: "amber", label: "Needs review" },
  { key: "muted", label: "Informational" },
] as const;

function translateMeta(meta: string): string {
  if (getLang() !== "me") return meta;
  let out = meta;
  for (const phrase of META_PHRASES) {
    out = out.split(phrase).join(t(phrase));
  }
  for (const [code, label] of Object.entries(CONDITION_CODES)) {
    out = out.split(code).join(t(label));
  }
  return out
    .replace(/\b(\d+) lineages\b/g, `$1 ${t("lineages")}`)
    .replace(/\battempt\b/g, t("attempt"))
    .replace(/reason not reported/g, "razlog nije prijavljen")
    .replace(/unknown person/g, "nepoznata osoba")
    .replace(/state visible, not hidden/g, "stanje vidljivo, nije skriveno")
    .replace(/no reason recorded/g, "razlog nije zabilježen")
    .replace(/unnamed file/g, "neimenovana datoteka");
}

export function AnomaliesPanel({
  scopes,
  audit,
  auditState,
  auditError,
  onOpenScope,
  onOpenFact,
}: AnomaliesPanelProps) {
  const { lang } = useLanguage();
  const items = useMemo(() => {
    const fromAudit = audit ? auditAnomalies(audit) : [];
    const all = [...fromAudit, ...scopeAnomalies(scopes)];
    const seen = new Set<string>();
    return all.filter((item) => {
      if (seen.has(item.id)) return false;
      seen.add(item.id);
      return true;
    });
  }, [scopes, audit, lang]);

  return (
    <aside className="panel anomalies-panel" aria-label={t("Anomalies")}>
      <header className="anomalies-head">
        <div className="anomalies-head-main">
          <div className="eyebrow">{t("Attention")}</div>
          <h2>
            {t("Anomalies")} <span className="count-badge mono">{items.length}</span>
          </h2>
          <p className="anomalies-sub">{t("Open items that need review or resolution.")}</p>
        </div>
        <span className="anomaly-icon" aria-hidden>
          <AlertIcon size={18} />
        </span>
      </header>

      {auditState !== "ok" ? (
        <div className="anomaly-audit-note">
          <LinkIcon size={14} />
          <span>
            {auditState === "forbidden"
              ? t(
                  "Audit-derived anomalies unavailable — {reason}. Scope-derived anomalies remain listed.",
                  { reason: auditError ?? t("read:audit denied for this role") },
                )
              : auditState === "loading"
                ? t("Loading audit-derived anomalies… Scope-derived anomalies remain listed.")
                : t(
                    "Audit-derived anomalies unavailable — no audit response. Scope-derived anomalies remain listed.",
                  )}
          </span>
        </div>
      ) : null}

      <div className="anomaly-groups">
        {items.length === 0 ? (
          <div className="anomaly-empty">
            <strong>{t("No open anomalies")}</strong>
            <p>
              {t(
                "Ingestion quarantine, competing lineages, excluded readings and notification escalations would appear here. An empty panel means none were returned — not that nothing was checked.",
              )}
            </p>
          </div>
        ) : (
          SEVERITY_GROUPS.map((group) => {
            const groupItems = items.filter((item) => item.tone === group.key);
            if (groupItems.length === 0) return null;
            return (
              <section className="anomaly-group" key={group.key}>
                <div className="anomaly-group-head">
                  <span className={`anomaly-group-title is-${group.key}`}>{t(group.label)}</span>
                  <span className="anomaly-group-count mono">{groupItems.length}</span>
                </div>
                <div className="anomaly-group-list">
                  {groupItems.map((item) => {
                    const SourceIcon =
                      item.source === "ingestion"
                        ? IngestIcon
                        : item.source === "notification"
                          ? BellIcon
                          : AlertIcon;
                    const meta = translateMeta(item.meta);
                    return (
                      <button
                        key={item.id}
                        type="button"
                        className={`anomaly-item anomaly-${item.tone}`}
                        onClick={() => {
                          if (item.scopeKey) onOpenScope(item.scopeKey);
                          else if (item.seq !== null) onOpenFact(item.seq);
                        }}
                        title={
                          item.scopeKey
                            ? t("Open scope detail")
                            : item.seq !== null
                              ? t("Open audit fact #{seq}", { seq: item.seq })
                              : t("No linked record")
                        }
                      >
                        <span className={`anomaly-icon-wrap is-${item.tone}`} aria-hidden>
                          <SourceIcon size={14} />
                        </span>
                        <span className="anomaly-copy">
                          <span className="anomaly-title">{t(item.title)}</span>
                          <span className="anomaly-meta" title={meta}>{meta}</span>
                        </span>
                        <span className="anomaly-arrow" aria-hidden>
                          <ArrowRightIcon size={14} />
                        </span>
                      </button>
                    );
                  })}
                </div>
              </section>
            );
          })
        )}
      </div>

      <footer className="panel-foot anomaly-foot">
        {t("Anomalies are flagged and audited, never silently discarded.")}
      </footer>
    </aside>
  );
}
