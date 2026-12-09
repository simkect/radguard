import type { ComponentType } from "react";
import type { Role, SessionInfo, ViewKey } from "../types";
import { canView, roleDescription, roleLabel, shortId } from "../lib/format";
import { t } from "../lib/i18n";
import {
  AuditIcon,
  DeckIcon,
  IngestIcon,
  MatrixIcon,
  PhysicianIcon,
  UsersIcon,
  type IconProps,
} from "./Icons";

export interface ViewDef {
  key: ViewKey;
  label: string;
  short: string;
  description: string;
  section: string;
  icon: ComponentType<IconProps>;
}

export const VIEWS: ViewDef[] = [
  {
    key: "deck",
    label: "Command Deck",
    short: "Deck",
    description: "Scopes, state, anomalies and scope actions",
    section: "Monitor",
    icon: DeckIcon,
  },
  {
    key: "compare",
    label: "Compare Doctors",
    short: "Compare",
    description: "Every doctor against the annual limit, with threshold alerts",
    section: "Monitor",
    icon: UsersIcon,
  },
  {
    key: "physician",
    label: "Physician Cockpit",
    short: "Physician",
    description: "Personal cumulative dose, limit comparison and forecast",
    section: "Monitor",
    icon: PhysicianIcon,
  },
  {
    key: "matrix",
    label: "Part E Matrix",
    short: "Part E",
    description: "48-cell executable state-transition table",
    section: "Safety engineering",
    icon: MatrixIcon,
  },
  {
    key: "audit",
    label: "Audit Trail",
    short: "Audit",
    description: "Signed fact chain, Merkle anchors and inclusion proofs",
    section: "Safety engineering",
    icon: AuditIcon,
  },
  {
    key: "ingest",
    label: "Ingestion",
    short: "Ingest",
    description: "Hardened .docx intake with visible anomalies",
    section: "Data",
    icon: IngestIcon,
  },
];

const SECTIONS = ["Monitor", "Safety engineering", "Data"];

export interface RailProps {
  view: ViewKey;
  onViewChange: (view: ViewKey) => void;
  role: Role;
  session: SessionInfo | null;
  apiBase: string;
  scopeCount: number;
  cellCount: number;
  factCount: number;
}

export function Rail({
  view,
  onViewChange,
  role,
  session,
  apiBase,
  scopeCount,
  cellCount,
  factCount,
}: RailProps) {
  const badges: Record<ViewKey, string | number | null> = {
    deck: scopeCount || null,
    compare: null,
    physician: null,
    matrix: cellCount || null,
    audit: factCount || null,
    ingest: null,
  };

  const allowedViews = VIEWS.filter((entry) => canView(entry.key, role));
  const allowedSections = SECTIONS.filter((section) =>
    allowedViews.some((entry) => entry.section === section),
  );

  const renderItem = (entry: ViewDef) => {
    const Icon = entry.icon;
    const selected = entry.key === view;
    return (
      <button
        key={entry.key}
        type="button"
        role="tab"
        id={`nav-${entry.key}`}
        aria-selected={selected}
        aria-controls="main-view"
        tabIndex={selected ? 0 : -1}
        className={`rail-item${selected ? " is-active" : ""}`}
        title={entry.description}
        onClick={() => onViewChange(entry.key)}
        onKeyDown={(event) => {
          const flat = allowedSections.flatMap((section) =>
            allowedViews.filter((candidate) => candidate.section === section),
          );
          const index = flat.findIndex((candidate) => candidate.key === entry.key);
          if (event.key === "ArrowDown" || event.key === "ArrowRight") {
            event.preventDefault();
            const next = flat[(index + 1) % flat.length];
            onViewChange(next.key);
            document.getElementById(`nav-${next.key}`)?.focus();
          } else if (event.key === "ArrowUp" || event.key === "ArrowLeft") {
            event.preventDefault();
            const previous = flat[(index - 1 + flat.length) % flat.length];
            onViewChange(previous.key);
            document.getElementById(`nav-${previous.key}`)?.focus();
          }
        }}
      >
        <span className="rail-icon" aria-hidden>
          <Icon size={17} />
        </span>
        <span className="rail-text">
          <span className="rail-title">{t(entry.label)}</span>
        </span>
        {badges[entry.key] !== null ? (
          <span className="rail-badge mono" aria-label={`${badges[entry.key]} ${t("items")}`}>
            {badges[entry.key]}
          </span>
        ) : null}
      </button>
    );
  };

  return (
    <nav className="rail" aria-label={t("Workspace")}>
      <div className="rail-body">
        {allowedSections.map((section) => (
          <div className="rail-group" key={section}>
            <div className="rail-section">{t(section)}</div>
            <div className="rail-tabs" role="tablist" aria-label={section} aria-orientation="vertical">
              {allowedViews.filter((entry) => entry.section === section).map(renderItem)}
            </div>
          </div>
        ))}
      </div>

      <div className="rail-foot">
        <div className="rail-foot-block">
          <div className="rail-role">
            <span className={`role-dot role-${role}`} aria-hidden />
            <span className="rail-role-name">{roleLabel(role)}</span>
          </div>
          <div className="rail-sub mono" title={session?.claims.sub ?? "no session"}>
            {session ? shortId(session.claims.sub) : "no session"}
          </div>
          <p className="rail-note">{roleDescription(role)}</p>
        </div>

        <div className="rail-foot-block">
          <div className="rail-label">{t("API base")}</div>
          <div className="rail-api mono" title={apiBase}>
            {apiBase}
          </div>
        </div>

        <div className="rail-foot-block rail-ref">
          <p className="rail-note">{t("Reference implementation — not a certified device.")}</p>
          <p className="rail-version mono">v28.0.0</p>
        </div>
      </div>
    </nav>
  );
}
