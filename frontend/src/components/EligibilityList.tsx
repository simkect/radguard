import type { Eligibility } from "../types";
import { CheckIcon, XIcon } from "./Icons";
import { StatusChip } from "./StatusChip";
import { t } from "../lib/i18n";

const CHECK_LABELS: Record<string, string> = {
  selectable_active: "Selectable active reading",
  validity: "Validity accepted",
  disposition_active: "Disposition active",
  not_disputed: "Not disputed",
  not_currently_superseded: "Not currently superseded",
  not_quarantined: "Lineage not quarantined",
  reconstruction_committed: "Reconstruction committed",
  no_competing_lineages: "No competing lineages",
  commensurate: "Commensurate quantity / unit",
  older_reading_restriction: "Older-reading restriction",
  consequential_policy: "Consequential-use policy",
  read_barrier: "Read barrier (snapshot ≥ required seq)",
};

const CHECK_HINTS: Record<string, string> = {
  selectable_active: "An active reading exists and is the selected graph node.",
  validity: "Provisional, validated-provider or RSO-exception validity.",
  disposition_active: "Exclusion is a disposition, independent of validity.",
  not_disputed: "A dispute is an independent flag; it never silently disappears.",
  not_currently_superseded: "Current-graph supersession only; historical flags are separate.",
  not_quarantined: "Lineage-level quarantine blocks selection.",
  reconstruction_committed: "The lineage reconstruction must be committed.",
  no_competing_lineages: "Competing lineages require RSO designation.",
  commensurate: "Quantity and unit must agree with the configured quantity.",
  older_reading_restriction: "Prevents silently selecting an older eligible reading.",
  consequential_policy: "Configured uses permitted for consequential decisions.",
  read_barrier: "A snapshot at or after the latest scope fact is required.",
};

export function checkLabel(key: string): string {
  return t(CHECK_LABELS[key] ?? key.replace(/_/g, " "));
}

export function EligibilityList({ eligibility }: { eligibility: Eligibility | null }) {
  if (!eligibility) {
    return <p className="unavailable-text">{t("unavailable — eligibility snapshot not returned by the API")}</p>;
  }
  const checks = Object.entries(eligibility.checks);
  const snapshot = eligibility.snapshot;
  const failed = checks.filter(([, passed]) => !passed).map(([key]) => key);

  return (
    <div className="eligibility">
      <div className="eligibility-head">
        <StatusChip
          label={eligibility.eligible ? t("Eligible") : t("Ineligible · {n} failed", { n: failed.length })}
          tone={eligibility.eligible ? "teal" : "amber"}
        />
        <span className="eligibility-meta mono">
          {Object.keys(eligibility.checks).length} {t("checks")} · {t("result")} {t(snapshot.result)}
        </span>
      </div>

      <ul className="check-list">
        {checks.map(([key, passed]) => {
          const isFailed = !passed;
          return (
            <li className={`check-item ${isFailed ? "check-failed" : "check-passed"}`} key={key}>
              <span className="check-icon" aria-hidden>
                {passed ? <CheckIcon size={14} /> : <XIcon size={14} />}
              </span>
              <div className="check-copy">
                <div className="check-title">
                  <span className="check-label">{checkLabel(key)}</span>
                  <span className={`check-state ${passed ? "is-pass" : "is-fail"}`}>
                    {passed ? t("pass") : t("fail")}
                  </span>
                </div>
                {isFailed ? (
                  <div className="check-fail-reason">
                    {t("failed condition")}: <span className="mono">{eligibility.failed_condition ?? key}</span>
                    {key === "read_barrier" ? (
                      <span className="mono check-seq">
                        {" "}
                        · {t("snapshot")} {snapshot.snapshot_seq ?? t("none")} / {t("required")} {snapshot.required_seq ?? t("none")}
                      </span>
                    ) : null}
                  </div>
                ) : (
                  <div className="check-hint">{t(CHECK_HINTS[key] ?? "")}</div>
                )}
              </div>
            </li>
          );
        })}
      </ul>

      <dl className="mini-dl">
        <div>
          <dt>{t("purpose")}</dt>
          <dd className="mono">{t(snapshot.purpose)}</dd>
        </div>
        <div>
          <dt>{t("snapshot seq")}</dt>
          <dd className="mono">{snapshot.snapshot_seq ?? t("unavailable — display snapshot has no seq")}</dd>
        </div>
        <div>
          <dt>{t("required seq")}</dt>
          <dd className="mono">{snapshot.required_seq ?? t("not evaluated for display")}</dd>
        </div>
        <div>
          <dt>{t("evaluated")}</dt>
          <dd className="mono">{snapshot.evaluated_at}</dd>
        </div>
      </dl>
    </div>
  );
}
