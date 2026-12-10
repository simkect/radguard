import { t } from "../lib/i18n";
import type { DoctorDoseRow } from "../lib/doseAlerts";
import { departmentLabel, formatDoseValue, formatPercent } from "../lib/format";
import { AlertIcon, ArrowRightIcon } from "./Icons";

export interface DoseAlertsPanelProps {
  rows: DoctorDoseRow[];
  limit: number;
  onOpenScope: (key: string) => void;
  compact?: boolean;
}

function statusLabel(level: DoctorDoseRow["level"]): string {
  if (level === "over") return t("Limit exceeded");
  if (level === "reached") return t("Limit reached");
  if (level === "unavailable") return t("No valid reading");
  return t("Nearing limit");
}

export function DoseAlertsPanel({ rows, limit, onOpenScope, compact = false }: DoseAlertsPanelProps) {
  const alerts = rows.filter((row) => row.level === "near" || row.level === "reached" || row.level === "over");
  const critical = alerts.filter((row) => row.level === "reached" || row.level === "over");
  const near = alerts.filter((row) => row.level === "near");
  const visibleCritical = compact ? critical.slice(0, 3) : critical.slice(0, 5);
  const visibleNear = compact ? near.slice(0, 3) : near.slice(0, 5);

  return (
    <section className="panel dose-alerts-panel" aria-label={t("Dose alerts")}>
      <header className="dose-alerts-head">
        <div>
          <div className="eyebrow">{t("Threshold watch")}</div>
          <h2>
            {t("Dose alerts")} <span className="count-badge mono">{alerts.length}</span>
          </h2>
          <p className="dose-alerts-sub">
            {t("Warning threshold is {warning}% of the annual limit ({limit} mSv).", {
              warning: 80,
              limit: formatDoseValue(limit, 0),
            })}
          </p>
        </div>
        <span className={`dose-alerts-icon${critical.length > 0 ? " is-critical" : ""}`} aria-hidden>
          <AlertIcon size={18} />
        </span>
      </header>

      {alerts.length === 0 ? (
        <p className="dose-alerts-empty">{t("No doctor is near the annual limit.")}</p>
      ) : (
        <div className="dose-alert-groups">
          {critical.length > 0 ? (
            <div className="dose-alert-group">
              <div className="dose-alert-group-head">
                <span className="dose-alert-dot is-critical" />
                <strong>{t("Limit reached or exceeded")}</strong>
                <span className="mono">{critical.length}</span>
              </div>
              <div className="dose-alert-list">
                {visibleCritical.map((row) => (
                  <button
                    key={row.key}
                    type="button"
                    className="dose-alert-row"
                    onClick={() => onOpenScope(row.key)}
                  >
                    <span className="dose-alert-person">
                      <span>{row.person}</span>
                      <span className="dose-alert-meta">
                        {departmentLabel(row.department)} · {row.badge}
                      </span>
                    </span>
                    <span className="dose-alert-value">
                      <strong>{formatPercent((row.percent ?? 0) / 100)}</strong>
                      <span>{statusLabel(row.level)}</span>
                    </span>
                    <ArrowRightIcon size={13} />
                  </button>
                ))}
                {critical.length > visibleCritical.length ? (
                  <span className="dose-alert-more">
                    +{critical.length - visibleCritical.length} {t("more")}
                  </span>
                ) : null}
              </div>
            </div>
          ) : null}

          {near.length > 0 ? (
            <div className="dose-alert-group">
              <div className="dose-alert-group-head">
                <span className="dose-alert-dot is-near" />
                <strong>{t("Nearing the annual limit")}</strong>
                <span className="mono">{near.length}</span>
              </div>
              <div className="dose-alert-list">
                {visibleNear.map((row) => (
                  <button
                    key={row.key}
                    type="button"
                    className="dose-alert-row"
                    onClick={() => onOpenScope(row.key)}
                  >
                    <span className="dose-alert-person">
                      <span>{row.person}</span>
                      <span className="dose-alert-meta">
                        {departmentLabel(row.department)} · {row.badge}
                      </span>
                    </span>
                    <span className="dose-alert-value">
                      <strong>{formatPercent((row.percent ?? 0) / 100)}</strong>
                      <span>{statusLabel(row.level)}</span>
                    </span>
                    <ArrowRightIcon size={13} />
                  </button>
                ))}
                {near.length > visibleNear.length ? (
                  <span className="dose-alert-more">
                    +{near.length - visibleNear.length} {t("more")}
                  </span>
                ) : null}
              </div>
            </div>
          ) : null}
        </div>
      )}
    </section>
  );
}
