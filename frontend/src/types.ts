// Wire types for the RadGuard AI v28.0 API. These mirror the response shapes in
// radguard/api.py and service.py; optional fields stay optional because the
// cockpit must render "unavailable — <reason>" rather than invent a value.

export type Role = "physician" | "rso" | "auditor" | "admin";

export type ViewKey = "deck" | "compare" | "physician" | "matrix" | "audit" | "ingest";

export interface PublicJwk {
  kty: "EC";
  crv: "P-256";
  x: string;
  y: string;
}

export interface SessionClaims {
  sub: string;
  role: Role;
  cnf: string;
  iat: number;
  exp: number;
  amr: string[];
  step_up: boolean;
  tenant: string;
}

export interface SessionInfo {
  token: string;
  expires_at: number;
  claims: SessionClaims;
  disclaimer?: string;
}

export interface Dose {
  value: string;
  quantity: string;
  unit: string;
}

export interface Period {
  start: string;
  end: string;
}

export interface Reading {
  id: string;
  lineage_id: string;
  scope_key: string;
  badge_id: string;
  person_ref: string;
  dose: Dose;
  placement: string;
  period: Period;
  provider: string | null;
  provider_event_id: string | null;
  source_kind: string;
  received_at: string;
  validity: string;
  disposition: string;
  disputed: boolean;
  superseded_historical: boolean;
  reconstruction_committed: boolean;
  supersedes: string | null;
  replaces: Record<string, string> | null;
  evidence: Record<string, string | number | null | undefined>;
  incomplete_reasons: string[];
  version: number;
}

export type LineageEdge = [string, string];

export interface Lineage {
  id: string;
  scope_key: string;
  semantics: string;
  edges: LineageEdge[];
  historical_edges: LineageEdge[];
  quarantine: boolean;
  quarantine_reason: string | null;
  ordering_choice: string | null;
  reconstruction_version: number;
  readings: string[];
}

export interface BoundInputs {
  config_version?: string;
  designation_version?: number;
  ordering_version?: number;
  reading_id?: string;
  reading_version?: number;
  [key: string]: string | number | boolean | null | undefined;
}

export type CalcStatus = string;

export interface CalcState {
  status: CalcStatus;
  reading_id: string | null;
  attempt_id: string | null;
  reason: string | null;
  value: string | null;
  bound_inputs: BoundInputs;
  computed_at: string | null;
  config_version: string | null;
}

export interface EligibilitySnapshot {
  reading_id: string;
  lineage_id: string;
  scope_key: string;
  use: string;
  purpose: string;
  quantity: string;
  placement: string;
  period: Period;
  config_version: string;
  jurisdiction: string;
  validity: string;
  disposition: string;
  disputed: boolean;
  quarantine: boolean;
  competing_lineages: boolean;
  graph_version: number;
  graph_candidates: string[];
  selectable: string | null;
  calc_status: CalcStatus;
  calc_attempt_id: string | null;
  snapshot_seq: number | null;
  required_seq: number | null;
  decision_maker: string | null;
  rso_reviewed: boolean;
  second_approver: boolean;
  break_glass: boolean;
  evaluated_at: string;
  checks: Record<string, boolean>;
  result: string;
}

export interface Eligibility {
  eligible: boolean;
  failed_condition: string | null;
  checks: Record<string, boolean>;
  snapshot: EligibilitySnapshot;
}

export interface Comparison {
  available: boolean;
  value?: string | null;
  sign?: string | null;
  label: string;
  classification: string;
  unit?: string;
  precision_places?: number;
}

export interface NotificationAttempt {
  id: string;
  episode: number;
  channel: string;
  target: string;
  canonical_target?: string;
  transport: string | null;
  recipient_match: boolean | null;
  invalidated: boolean;
  invalidated_reason: string | null;
  closed: string | null;
  acknowledged?: boolean;
  ack_seq?: number | null;
}

export interface NotificationView {
  parent_id: string;
  subject: string;
  attempts: NotificationAttempt[];
  episode: number;
  opened_episodes: number[];
  exhausted_episodes: number[];
  aggregate: string;
  acknowledged_historically: boolean;
  reason: string | null;
}

export interface CareerSummary {
  cumulative_mSv: number;
  limit_mSv: string | null;
  fraction: number | null;
  years: number;
  unit: string;
}

export interface ScopeView {
  key: string;
  badge_id: string | null;
  person_ref: string | null;
  active_reading: Reading | null;
  active_reading_id: string | null;
  display_state: string | null;
  candidates: string[];
  selection_reason: string | null;
  lineage: Lineage | null;
  lineages: Lineage[];
  competing: boolean;
  designated_lineage: string | null;
  calc: CalcState;
  eligibility: Eligibility | null;
  comparison: Comparison;
  career?: CareerSummary | null;
  fence: number;
  notification: NotificationView | null;
  hidden: string | null;
}

export interface Limit {
  value: string;
  name: string;
  version: string;
  unit: string;
}

export interface Config {
  tenant: string;
  jurisdiction: string;
  config_version: string;
  quantity: string;
  limit: Limit;
  career_limit?: Limit;
  provider: string;
  semantics: string;
  rso_exception_permitted: boolean;
  forecasts_enabled: boolean;
  validation_study: boolean;
  display_places: number;
  p22_uses: string[];
}

export interface Stats {
  readings: number;
  lineages: number;
  scopes: number;
  calculated: number;
  pending: number;
  unavailable: number;
  quarantined: number;
  competing: number;
  notifications: number;
  facts: number;
  audit_ok: boolean;
  forecasts_enabled: boolean;
}

export interface Disclaimers {
  determination: string;
  forecast: string;
  scope: string;
}

export interface Bootstrap {
  user: { subject: string; role: Role; step_up: boolean };
  config: Config;
  stats: Stats;
  part_e_cells: number;
  policy_version: string;
  revocation_epoch: number;
  disclaimers: Disclaimers;
}

export interface ScopesResponse {
  scopes: ScopeView[];
}

export type FactType = string;

export interface Fact {
  seq: number;
  type: FactType;
  scope: string;
  actor: string;
  at: string;
  hash: string;
  prev_hash: string;
  payload: Record<string, unknown>;
}

export interface AuditResponse {
  facts: Fact[];
  next: number;
  anchor: {
    last_anchored_seq: number;
    anchors: number;
    head: string | null;
  };
}

export interface AuditVerify {
  ok: boolean;
  errors: string[];
  facts: number;
  head: string;
  anchors: number;
  last_anchored_seq: number;
  public_key: string;
}

export interface InclusionProofStep {
  position: "left" | "right";
  hash: string;
}

export interface InclusionProof {
  anchor_id: number;
  root: string;
  leaf: string | null;
  proof: InclusionProofStep[];
  valid: boolean;
}

export interface AnchorRecord {
  id: number;
  first_seq: number;
  last_seq: number;
  count: number;
  root: string;
  signature: string;
  prev_anchor: string | null;
}

export interface PartEVariant {
  key: string;
  validation: "pass" | "fail" | "n/a" | string;
  selectable: boolean | null;
  affected: boolean | null;
  classification: string;
  target: CalcStatus | null;
  facts: string[];
  impossible: boolean;
}

export interface PartECell {
  id: string;
  source: string;
  event: string;
  variants: PartEVariant[];
}

export interface PartEResponse {
  count: number;
  cells: PartECell[];
  classifications: string[];
}

export interface ForecastProjection {
  value: number;
  interval_90: [number, number];
  unit: string;
  interval_label?: string;
}

export interface ForecastResponse {
  scope: string;
  generated_at: string;
  model_version: string;
  model_card: Record<string, string>;
  model_metrics?: {
    mae?: number | null;
    coverage_90?: number | null;
    temporal_mae?: number | null;
  };
  assumptions: string[];
  horizon: { period_end: string; unit: string } | null;
  uncertainty: {
    method: string;
    interval_90: [number, number];
    wide: boolean;
    label?: string;
  } | null;
  data_completeness: { readings: number; required?: number; periods_missing?: number | null } | null;
  determination_disclaimer: string;
  status: string;
  available: boolean;
  model_not_applicable: boolean;
  reason?: string;
  projection: ForecastProjection | null;
  comparison: Comparison | null;
  disclosure?: string;
  study_only?: boolean;
  fallback?: boolean;
  limited_history?: boolean;
  history_count?: number;
  validated?: boolean;
  c06_open?: boolean;
}

export interface ActionResponse {
  facts: string[];
  seqs: number[];
  fence: number;
  scope: string;
  [key: string]: unknown;
}

export interface IngestProvenance {
  sha256: string;
  uploader: string;
  parser: string;
  size: number;
  uncompressed: number;
  entries: number;
  gate: string;
}

export interface IngestResponse {
  result: ActionResponse & { reading_id?: string };
  provenance: IngestProvenance;
  anomalies: string[];
  scope: string;
}

export interface LegacyIngestResponse {
  file: string;
  period: [string, string];
  departments: string[];
  people: number;
  rows: number;
  eligible: number;
  imported: number;
  duplicates: number;
  skipped: number;
  internal_imported?: number;
  internal_duplicates?: number;
  errors: string[];
  scopes: string[];
}

export interface ApiErrorPayload {
  error?: string;
  message?: string;
  detail?: unknown;
}
