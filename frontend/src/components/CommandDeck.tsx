import type { AuditResponse, Bootstrap, ScopeView } from "../types";
import { formatShortTime } from "../lib/format";
import { KpiStrip, type KpiItem } from "./Kpi";
import { t } from "../lib/i18n";
import { AnomaliesPanel } from "./AnomaliesPanel";
import { DoseAlertsPanel } from "./DoseAlertsPanel";
import { latestDoctorDoses } from "../lib/doseAlerts";
import { ScopeTable } from "./ScopeTable";
import { RefreshIcon } from "./Icons";
import type { AuditStatus } from "./AuditView";

export interface CommandDeckProps {
  boot: Bootstrap | null;
  scopes: ScopeView[];
  loading: boolean;
  audit: AuditResponse | null;
  auditStatus: AuditStatus;
  auditError: string | null;
  lastUpdated: number | null;
  selectedScopeKey: string | null;
  onOpenScope: (key: string) => void;
  onOpenFact: (seq: number) => void;
  onRefresh: () => Promise<void>;
}

export function CommandDeck({
  boot,
  scopes,
  loading,
  audit,
  auditStatus,
  auditError,
  lastUpdated,
  selectedScopeKey,
  onOpenScope,
  onOpenFact,
  onRefresh,
}: CommandDeckProps) {
  const stats = boot?.stats;
  const limit = Number(boot?.config.limit.value ?? 20) || 20;
  const doseRows = latestDoctorDoses(scopes, limit);
  const allItems: KpiItem[] = stats
    ? [
        {
          label: t("Readings"),
          value: stats.readings,
          detail: `${stats.scopes} ${t("scopes")} · ${stats.lineages} ${t("lineages")}`,
          tone: "teal",
          meter: stats.readings,
          meterMax: Math.max(stats.readings, 1),
        },
        {
          label: t("Computed"),
          value: stats.calculated,
          detail: t("calculation status Computed"),
          tone: "teal",
          meter: stats.calculated,
          meterMax: Math.max(stats.scopes, 1),
        },
        {
          label: t("Pending"),
          value: stats.pending,
          detail: t("recalculation attempt outstanding"),
          tone: "amber",
          meter: stats.pending,
          meterMax: Math.max(stats.scopes, 1),
        },
        {
          label: t("Quarantined"),
          value: stats.quarantined,
          detail: t("lineage quarantine active"),
          tone: "red",
          meter: stats.quarantined,
          meterMax: Math.max(stats.lineages, 1),
        },
        {
          label: t("Competing"),
          value: stats.competing,
          detail: t("designation required"),
          tone: "red",
          meter: stats.competing,
          meterMax: Math.max(stats.scopes, 1),
        },
        {
          label: t("Audit facts"),
          value: stats.facts,
          detail: stats.audit_ok ? t("chain verified") : t("chain failure — verify now"),
          tone: stats.audit_ok ? "neutral" : "red",
          meter: stats.facts,
          meterMax: Math.max(stats.facts, 1),
        },
      ]
    : [];

  const items =
    auditStatus === "forbidden"
      ? allItems.filter((item) => item.label !== t("Audit facts"))
      : allItems;

  return (
    <div className="view-stack">
      <header className="view-head">
        <div>
          <div className="eyebrow">{t("Operational picture")}</div>
          <h1>{t("Command Deck")}</h1>
          <p className="view-sub">
            {t(
              "All authorized scopes are listed, including ineligible, quarantined, excluded and disputed readings. State is derived by the server, never stored by the UI.",
            )}
          </p>
        </div>
        <div className="view-head-aside">
          <span className="mono last-updated">
            {lastUpdated
              ? t("updated {time}", {
                  time: formatShortTime(new Date(lastUpdated).toISOString()),
                })
              : t("not yet refreshed")}
          </span>
          <button type="button" className="btn btn-ghost" onClick={() => void onRefresh()}>
            <RefreshIcon size={15} /> {t("Refresh")}
          </button>
        </div>
      </header>

      {stats ? (
        <KpiStrip items={items} />
      ) : (
        <div className="kpi-strip" aria-hidden>
          {Array.from({ length: 6 }).map((_, index) => (
            <div className="kpi-card skeleton-card" key={index}>
              <span className="skeleton skeleton-label" />
              <span className="skeleton skeleton-value" />
            </div>
          ))}
        </div>
      )}

      {boot ? (
        <DoseAlertsPanel rows={doseRows} limit={limit} onOpenScope={onOpenScope} />
      ) : null}

      <div className="deck-grid">
        <ScopeTable
          scopes={scopes}
          loading={loading}
          selectedKey={selectedScopeKey}
          onOpen={onOpenScope}
        />
        <AnomaliesPanel
          scopes={scopes}
          audit={audit}
          auditState={auditStatus}
          auditError={auditError}
          onOpenScope={onOpenScope}
          onOpenFact={onOpenFact}
        />
      </div>
    </div>
  );
}
