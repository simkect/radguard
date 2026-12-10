import type { CalcStatus, Comparison, Role, ScopeView, ViewKey } from "../types";
import { getLang, t } from "./i18n";

export type Tone = "teal" | "amber" | "red" | "muted" | "neutral" | "violet";

export const ROLE_LABELS: Record<Role, string> = {
  physician: "Physician",
  rso: "RSO",
  auditor: "Auditor",
  admin: "Admin",
};

export const ROLE_DESCRIPTIONS: Record<Role, string> = {
  physician: "Read scopes and Part E; cannot mutate dose state.",
  rso: "Step-up session: mutate scope state and read audit.",
  auditor: "Read-only; audit access requires step-up.",
  admin: "Configuration and step-up mutation authority.",
};

export function canMutate(role: Role): boolean {
  return role === "rso" || role === "admin";
}

export function canIngest(role: Role): boolean {
  return role === "rso" || role === "admin";
}

export function canReadAudit(role: Role): boolean {
  return role === "rso" || role === "admin" || role === "auditor";
}

export function canView(view: ViewKey, role: Role): boolean {
  if (view === "audit") return canReadAudit(role);
  if (view === "ingest") return canIngest(role);
  return true;
}

export function roleLabel(role: Role): string {
  return t(ROLE_LABELS[role]);
}

export function roleDescription(role: Role): string {
  return t(ROLE_DESCRIPTIONS[role]);
}

export function titleCase(value: string): string {
  return value
    .replace(/[_-]+/g, " ")
    .replace(/\b\w/g, (character) => character.toUpperCase());
}

export function displayStateLabel(state: string | null): string {
  if (!state) return t("Unavailable");
  switch (state) {
    case "authoritative":
      return t("Authoritative");
    case "provisional":
      return t("Provisional");
    case "incomplete":
      return t("Incomplete");
    case "excluded":
      return t("Excluded");
    case "disputed":
      return t("Disputed");
    case "quarantine":
      return t("Quarantine");
    case "superseded_current":
      return t("Superseded (current)");
    case "validated_historical_superseded":
      return t("Validated · historical");
    case "validated_rso_exception":
      return t("Validated · RSO exception");
    case "scope_ambiguous":
      return t("Ambiguous scope");
    default:
      return t(titleCase(state));
  }
}

export function displayStateTone(state: string | null, competing = false): Tone {
  if (competing) return "red";
  switch (state) {
    case "authoritative":
    case "validated_rso_exception":
      return "teal";
    case "provisional":
    case "incomplete":
    case "disputed":
    case "superseded_current":
    case "validated_historical_superseded":
      return "amber";
    case "quarantine":
    case "excluded":
    case "scope_ambiguous":
      return "red";
    default:
      return "muted";
  }
}

export function stateGroup(state: string | null, competing: boolean): "authoritative" | "pending" | "quarantine" | "other" {
  if (competing || state === "quarantine" || state === "excluded" || state === "scope_ambiguous") {
    return "quarantine";
  }
  if (state === "authoritative") return "authoritative";
  if (state === "provisional" || state === "incomplete" || state === "disputed" || state === "superseded_current") {
    return "pending";
  }
  return "other";
}

export function calcLabel(status: CalcStatus): string {
  switch (status) {
    case "Computed":
      return t("Computed");
    case "PendingRecalculation":
      return t("PendingRecalculation");
    case "Unavailable":
      return t("Unavailable");
    case "NotComputed":
      return t("NotComputed");
    default:
      return status;
  }
}

export function calcTone(status: CalcStatus): Tone {
  switch (status) {
    case "Computed":
      return "teal";
    case "PendingRecalculation":
      return "amber";
    case "Unavailable":
      return "muted";
    case "NotComputed":
      return "neutral";
    default:
      return "muted";
  }
}

export function comparisonLabel(comparison: Comparison | null | undefined): string {
  if (comparison && typeof comparison.label === "string" && comparison.label.length > 0) {
    let label = comparison.label;
    if (getLang() === "me") {
      label = label
        .replace(
          /^Comparison with annual effective dose limit\b/,
          t("Comparison with annual effective dose limit"),
        )
        .replace(/^Comparison with /, `${t("Comparison with")} `)
        .replace(/, version /g, `, ${t("version")} `)
        .replace(/\((below|above|at)\)$/, (_, sign: string) => `(${t(sign)})`);
    }
    return label;
  }
  return t("unavailable — limit comparison not returned by the API");
}

export function comparisonIsBreach(comparison: Comparison | null | undefined): boolean {
  if (!comparison) return false;
  return comparison.available && (comparison.sign === "above" || comparison.sign === "at");
}

export function formatDoseValue(value: string | number | null | undefined, places = 2): string {
  if (value === null || value === undefined || value === "") return "—";
  const numeric = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(numeric)) return String(value);
  return numeric.toFixed(places);
}

export function formatDose(
  value: string | number | null | undefined,
  unit: string | null | undefined,
  places = 2,
): string {
  const formatted = formatDoseValue(value, places);
  if (formatted === "—") return formatted;
  return `${formatted} ${unit ?? ""}`.trim();
}

export function formatPercent(fraction: number, places = 1): string {
  if (!Number.isFinite(fraction)) return "—";
  return `${(fraction * 100).toFixed(places)}%`;
}

export function formatPeriod(period: { start: string; end: string } | null | undefined): string {
  if (!period) return "unavailable — no period";
  return `${period.start} – ${period.end}`;
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "unavailable";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return new Intl.DateTimeFormat(undefined, {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(date);
}

export function formatShortTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  return new Intl.DateTimeFormat(undefined, {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  }).format(date);
}

export function hashPrefix(hash: string | null | undefined, length = 10): string {
  if (!hash) return "—";
  return hash.slice(0, length);
}

export function shortId(id: string | null | undefined): string {
  if (!id) return "—";
  if (id.length <= 12) return id;
  return `${id.slice(0, 4)}…${id.slice(-5)}`;
}

export function truncateMiddle(value: string, max = 48): string {
  if (value.length <= max) return value;
  const half = Math.floor((max - 1) / 2);
  return `${value.slice(0, half)}…${value.slice(value.length - half)}`;
}

export function errorText(error: unknown): string {
  if (error instanceof Error) return error.message;
  return String(error);
}

export function sumComputedDoses(scopes: ScopeView[]): { total: number; count: number; excluded: number } {
  let total = 0;
  let count = 0;
  let excluded = 0;
  for (const scope of scopes) {
    if (scope.active_reading?.placement === "internal") continue;
    if (scope.calc.status === "Computed" && scope.calc.value !== null) {
      const value = Number(scope.calc.value);
      if (Number.isFinite(value)) {
        total += value;
        count += 1;
        continue;
      }
    }
    excluded += 1;
  }
  return { total, count, excluded };
}

export function round(value: number, places = 3): number {
  const factor = 10 ** places;
  return Math.round((value + Number.EPSILON) * factor) / factor;
}

export interface ClassificationMeta {
  key: string;
  label: string;
  tone: Tone;
}

export const CLASSIFICATIONS: ClassificationMeta[] = [
  { key: "CalcAccepted", label: "Calc accepted", tone: "teal" },
  { key: "CalcAcceptedNoChange", label: "Accepted · no change", tone: "muted" },
  { key: "CalcRejected", label: "Calc rejected", tone: "amber" },
  { key: "CalcFailedRecalculation", label: "Failed recalculation", tone: "violet" },
  { key: "ValidationFailed", label: "Validation failed", tone: "amber" },
  { key: "DesignationRejected", label: "Designation rejected", tone: "violet" },
  { key: "NotApplicable", label: "Not applicable", tone: "muted" },
  { key: "CombinationImpossible", label: "Combination impossible", tone: "neutral" },
];

export function classificationMeta(key: string): ClassificationMeta {
  const found = CLASSIFICATIONS.find((entry) => entry.key === key);
  if (found) return { ...found, label: t(found.label) };
  return { key, label: t(titleCase(key)), tone: "neutral" };
}

export function classificationClass(key: string): string {
  switch (key) {
    case "CalcAccepted":
      return "cls-accepted";
    case "CalcAcceptedNoChange":
      return "cls-nochange";
    case "CalcRejected":
      return "cls-rejected";
    case "CalcFailedRecalculation":
      return "cls-failed";
    case "ValidationFailed":
      return "cls-validation";
    case "DesignationRejected":
      return "cls-designation";
    case "NotApplicable":
      return "cls-na";
    case "CombinationImpossible":
      return "cls-impossible";
    default:
      return "cls-neutral";
  }
}

export interface DominantClassification {
  classification: string;
  counts: Record<string, number>;
  mixed: boolean;
}

const DOMINANCE_ORDER = [
  "CalcAccepted",
  "CalcAcceptedNoChange",
  "CalcFailedRecalculation",
  "CalcRejected",
  "ValidationFailed",
  "DesignationRejected",
  "CombinationImpossible",
  "NotApplicable",
];

export function dominantClassification(
  variants: { classification: string }[],
): DominantClassification {
  const counts: Record<string, number> = {};
  for (const variant of variants) {
    counts[variant.classification] = (counts[variant.classification] ?? 0) + 1;
  }
  const entries = Object.entries(counts);
  if (entries.length === 0) return { classification: "unknown", counts, mixed: false };
  const max = Math.max(...entries.map(([, count]) => count));
  const tied = entries.filter(([, count]) => count === max).map(([key]) => key);
  const order = (key: string) => {
    const index = DOMINANCE_ORDER.indexOf(key);
    return index === -1 ? DOMINANCE_ORDER.length : index;
  };
  tied.sort((a, b) => order(a) - order(b));
  return { classification: tied[0], counts, mixed: entries.length > 1 };
}

export function factLabel(type: string): string {
  return type.replace(/\./g, " · ");
}

const DEPARTMENT_LABELS: Record<string, { en: string; me: string }> = {
  RADIOTERAPIJA: { en: "Radiotherapy", me: "Radioterapija" },
  KARDIOLOGIJA: { en: "Cardiology", me: "Kardiologija" },
  "ANGIO SALA": { en: "Angio room", me: "Angio sala" },
  "NUKLEARNA MEDICINA": { en: "Nuclear medicine", me: "Nuklearna medicina" },
  ORTOPEDIJA: { en: "Orthopedics", me: "Ortopedija" },
  "OPERACIONI BLOK": { en: "Operating block", me: "Operacioni blok" },
  "GRUDNA HIRURGIJA": { en: "Thoracic surgery", me: "Grudna hirurgija" },
  GASTROENTEROLOGIJA: { en: "Gastroenterology", me: "Gastroenterologija" },
};

/** Display labels for department values stored in the source records. */
export function departmentLabel(value: string | null | undefined): string {
  if (!value) return "—";
  const entry = DEPARTMENT_LABELS[value];
  if (!entry) return value;
  return getLang() === "me" ? entry.me : entry.en;
}

const SOURCE_KIND_LABELS: Record<string, { en: string; me: string }> = {
  manual: { en: "Manual entry", me: "Ručni unos" },
  docx: { en: "Word document", me: "Word dokument" },
  epd: { en: "EPD telemetry", me: "EPD telemetrija" },
  legacy_doc: { en: "Legacy .doc", me: "Stari .doc" },
};

export function sourceKindLabel(value: string | null | undefined): string {
  if (!value) return "—";
  const entry = SOURCE_KIND_LABELS[value];
  if (!entry) return value;
  return getLang() === "me" ? entry.me : entry.en;
}
