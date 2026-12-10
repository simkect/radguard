import type { ScopeView } from "../types";

export type DoseAlertLevel = "ok" | "near" | "reached" | "over" | "unavailable";

export interface DoctorDoseRow {
  key: string;
  person: string;
  badge: string;
  department: string;
  year: string;
  value: number | null;
  percent: number | null;
  level: DoseAlertLevel;
  eligible: boolean;
  careerValue: number | null;
  careerPercent: number | null;
}

export const NEAR_LIMIT_FRACTION = 0.8;

export function doseAlertLevel(value: number, limit: number): DoseAlertLevel {
  if (!Number.isFinite(value) || !Number.isFinite(limit) || limit <= 0) return "unavailable";
  if (value > limit + 1e-9) return "over";
  if (value >= limit - 1e-9) return "reached";
  if (value >= limit * NEAR_LIMIT_FRACTION) return "near";
  return "ok";
}

export function latestDoctorDoses(scopes: ScopeView[], limit: number): DoctorDoseRow[] {
  const latest = new Map<string, { scope: ScopeView; year: string }>();
  for (const scope of scopes) {
    const reading = scope.active_reading;
    if (!reading || scope.hidden || reading.placement === "internal") continue;
    const year = reading.period.end.slice(0, 4);
    const previous = latest.get(scope.person_ref ?? reading.person_ref);
    if (previous && previous.year >= year) continue;
    latest.set(scope.person_ref ?? reading.person_ref, { scope, year });
  }

  const rows: DoctorDoseRow[] = [];
  for (const [person, entry] of latest.entries()) {
    const { scope, year } = entry;
    const reading = scope.active_reading;
    if (!reading) continue;
    const evidence = reading.evidence ?? {};
    const department =
      typeof evidence.department === "string" && evidence.department
        ? evidence.department
        : "—";
    const eligible = scope.eligibility ? scope.eligibility.eligible : true;
    const value =
      eligible && scope.calc.status === "Computed" && scope.calc.value !== null
        ? Number(scope.calc.value)
        : null;
    const numeric = value !== null && Number.isFinite(value) && value > 0;
    const careerValue = scope.career?.cumulative_mSv ?? null;
    const careerPercent =
      scope.career?.fraction !== null && scope.career?.fraction !== undefined
        ? scope.career.fraction * 100
        : null;
    rows.push({
      key: scope.key,
      person,
      badge: scope.badge_id ?? reading.badge_id ?? "—",
      department,
      year,
      value: numeric ? value : null,
      percent: numeric ? ((value as number) / limit) * 100 : null,
      level: numeric ? doseAlertLevel(value as number, limit) : "unavailable",
      eligible,
      careerValue,
      careerPercent,
    });
  }

  return rows.sort((a, b) => {
    if (a.level === "unavailable" && b.level !== "unavailable") return 1;
    if (b.level === "unavailable" && a.level !== "unavailable") return -1;
    return (b.percent ?? -1) - (a.percent ?? -1);
  });
}

export function alertRows(rows: DoctorDoseRow[]): DoctorDoseRow[] {
  return rows.filter((row) => row.level !== "ok" && row.level !== "unavailable");
}
