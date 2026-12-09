import type { Bootstrap, Role, SessionInfo } from "../types";
import { canReadAudit, roleLabel, type Tone } from "../lib/format";
import type { Theme } from "../lib/theme";
import { t } from "../lib/i18n";
import { LanguageButton } from "./LanguageButton";
import { BrandMark, LogoutIcon, MoonIcon, ShieldIcon, SunIcon } from "./Icons";

export type StreamState = "connecting" | "live" | "polling" | "offline";

export interface AccountInfo {
  username: string;
  role: Role;
  display_name: string;
  person_ref: string | null;
}

function streamLabel(state: StreamState): { label: string; tone: Tone } {
  switch (state) {
    case "live":
      return { label: t("Live"), tone: "teal" };
    case "polling":
      return { label: t("Polling · 15s"), tone: "amber" };
    case "offline":
      return { label: t("Offline"), tone: "red" };
    default:
      return { label: t("Connecting"), tone: "muted" };
  }
}

function minutesRemaining(session: SessionInfo | null): string {
  if (!session) return t("no session");
  const seconds = session.expires_at - Date.now() / 1000;
  if (!Number.isFinite(seconds) || seconds <= 0) return t("expired");
  return `${Math.max(1, Math.round(seconds / 60))} min`;
}

export interface TopBarProps {
  role: Role;
  boot: Bootstrap | null;
  session: SessionInfo | null;
  account: AccountInfo | null;
  theme: Theme;
  onToggleTheme: () => void;
  onLogout: () => void;
  streamState: StreamState;
  authenticated: boolean;
  lastAnchoredSeq: number | null;
  onOpenSettings: () => void;
}

export function TopBar({
  role,
  boot,
  session,
  account,
  theme,
  onToggleTheme,
  onLogout,
  streamState,
  authenticated,
  lastAnchoredSeq,
  onOpenSettings,
}: TopBarProps) {
  const stream = streamLabel(streamState);
  const config = boot?.config;
  const auditOk = boot?.stats.audit_ok ?? null;
  const anchored = lastAnchoredSeq ?? null;
  const displayName = account?.display_name ?? roleLabel(role);

  return (
    <header className="topbar">
      <button
        type="button"
        className="brand"
        onClick={onOpenSettings}
        aria-label={t("RadGuard AI — open settings and about")}
      >
        <span className="brand-mark">
          <BrandMark size={34} />
        </span>
        <span className="brand-text">
          <span className="brand-name">
            RadGuard<span className="brand-ai">AI</span>
          </span>
          <span className="brand-sub">{t("Occupational dosimetry")}</span>
        </span>
      </button>

      <div className="topbar-context" aria-label={t("Configuration context")}>
        <span className="context-pill">
          <span className="context-label">{t("Jurisdiction")}</span>
          <span className="mono context-value">{config?.jurisdiction ?? "—"}</span>
        </span>
        <span className="context-pill">
          <span className="context-label">{t("Config")}</span>
          <span className="mono context-value">{config?.config_version ?? "—"}</span>
        </span>
        <span className="context-pill">
          <span className="context-label">{t("Policy")}</span>
          <span className="mono context-value">{boot?.policy_version ?? "—"}</span>
        </span>
      </div>

      <div className="topbar-right">
        {canReadAudit(role) ? (
        <span
          className={`chain-pill ${auditOk === true ? "is-ok" : auditOk === false ? "is-bad" : ""}`}
          title={
            auditOk === true
              ? t("Audit chain verification reported ok")
              : auditOk === false
                ? t("Audit chain verification reported a failure")
                : t("Audit chain status unavailable")
          }
        >
          <ShieldIcon size={14} />
          <span>
            {auditOk === true ? t("Chain verified") : auditOk === false ? t("Chain failure") : t("Chain —")}
          </span>
          {anchored !== null ? <span className="mono chain-seq">#{anchored}</span> : null}
        </span>
        ) : null}

        <span className={`conn conn-${stream.tone}`} title={t("Data channel: {label}", { label: stream.label })}>
          <span className="conn-dot" aria-hidden />
          <span>{authenticated ? stream.label : t("Signing in")}</span>
        </span>

        <button
          type="button"
          className="user-chip"
          onClick={onOpenSettings}
          title={
            session
              ? t("DPoP-bound session · {sub} · step-up {stepUp}", {
                  sub: session.claims.sub,
                  stepUp: t(session.claims.step_up ? "yes" : "no"),
                })
              : t("No active session")
          }
        >
          <span className={`role-dot role-${role}`} aria-hidden />
          <span className="user-name">{displayName}</span>
          <span className="user-sub mono">{minutesRemaining(session)}</span>
        </button>

        <LanguageButton />

        <button
          type="button"
          className="icon-btn"
          onClick={onToggleTheme}
          aria-label={theme === "dark" ? t("Switch to light mode") : t("Switch to dark mode")}
          title={theme === "dark" ? t("Light mode") : t("Dark mode")}
        >
          {theme === "dark" ? <SunIcon size={18} /> : <MoonIcon size={18} />}
        </button>

        <button
          type="button"
          className="icon-btn"
          onClick={onLogout}
          aria-label={t("Sign out")}
          title={t("Sign out")}
        >
          <LogoutIcon size={18} />
        </button>
      </div>
    </header>
  );
}
