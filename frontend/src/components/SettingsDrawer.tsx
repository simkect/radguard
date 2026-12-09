import type { Bootstrap, Role, SessionInfo } from "../types";
import { roleDescription, roleLabel } from "../lib/format";
import type { Theme } from "../lib/theme";
import { useDialog } from "../lib/useDialog";
import { CloseIcon, LogoutIcon, MoonIcon, SunIcon } from "./Icons";
import { t } from "../lib/i18n";

export interface AccountInfo {
  username: string;
  role: Role;
  display_name: string;
  person_ref: string | null;
}

export interface SettingsDrawerProps {
  open: boolean;
  onClose: () => void;
  boot: Bootstrap | null;
  session: SessionInfo | null;
  account: AccountInfo | null;
  role: Role;
  theme: Theme;
  onToggleTheme: () => void;
  onLogout: () => void;
  apiBase: string;
}

export function SettingsDrawer({
  open,
  onClose,
  boot,
  session,
  account,
  role,
  theme,
  onToggleTheme,
  onLogout,
  apiBase,
}: SettingsDrawerProps) {
  const ref = useDialog(open, onClose);
  if (!open) return null;
  const config = boot?.config;
  const disclaimers = boot?.disclaimers;

  return (
    <div className="drawer-backdrop" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
      <aside
        className="drawer settings-drawer"
        role="dialog"
        aria-modal="true"
        aria-labelledby="settings-title"
        ref={ref}
        tabIndex={-1}
      >
        <header className="drawer-head">
          <div className="drawer-head-main">
            <div className="eyebrow">{t("Session & configuration")}</div>
            <h2 id="settings-title">{t("Settings / About")}</h2>
            <div className="drawer-scope-key mono">{apiBase}</div>
          </div>
          <div className="drawer-head-actions">
            <button type="button" className="icon-btn" onClick={onLogout} aria-label={t("Sign out")} title={t("Sign out")}>
              <LogoutIcon size={18} />
            </button>
            <button type="button" className="icon-btn" onClick={onClose} aria-label={t("Close settings")}>
              <CloseIcon size={18} />
            </button>
          </div>
        </header>

        <div className="drawer-body">
          <section className="drawer-section">
            <div className="section-head">
              <h3>{t("Account")}</h3>
              <span className="section-meta mono">{t("DPoP bound")}</span>
            </div>
            <dl className="mini-dl">
              <div>
                <dt>{t("name")}</dt>
                <dd>{account?.display_name ?? roleLabel(role)}</dd>
              </div>
              <div>
                <dt>{t("username")}</dt>
                <dd className="mono">{account?.username ?? session?.claims.sub ?? "—"}</dd>
              </div>
              <div>
                <dt>{t("role")}</dt>
                <dd className="mono">{roleLabel(role)}</dd>
              </div>
              {account?.person_ref ? (
                <div>
                  <dt>{t("person")}</dt>
                  <dd className="mono">{account.person_ref}</dd>
                </div>
              ) : null}
              <div>
                <dt>{t("step-up")}</dt>
                <dd className="mono">{session ? t(session.claims.step_up ? "yes" : "no") : t("unavailable")}</dd>
              </div>
              <div>
                <dt>{t("session expiry")}</dt>
                <dd className="mono">
                  {session ? new Date(session.expires_at * 1000).toISOString() : t("unavailable")}
                </dd>
              </div>
            </dl>
            <p className="inline-note">{roleDescription(role)}</p>
          </section>

          <section className="drawer-section">
            <div className="section-head">
              <h3>{t("Appearance")}</h3>
            </div>
            <button type="button" className="settings-role" onClick={onToggleTheme}>
              {theme === "dark" ? <SunIcon size={17} /> : <MoonIcon size={17} />}
              <span>
                <span className="settings-role-name">{theme === "dark" ? t("Light mode") : t("Dark mode")}</span>
                <span className="settings-role-desc">
                  {theme === "dark" ? t("Switch to light mode") : t("Switch to dark mode")}
                </span>
              </span>
            </button>
          </section>

          <section className="drawer-section">
            <div className="section-head">
              <h3>{t("Configuration")}</h3>
              <span className="section-meta mono">{boot?.policy_version ?? "—"}</span>
            </div>
            <dl className="mini-dl">
              <div>
                <dt>{t("tenant")}</dt>
                <dd className="mono">{config?.tenant ?? t("unavailable")}</dd>
              </div>
              <div>
                <dt>{t("jurisdiction")}</dt>
                <dd className="mono">{config?.jurisdiction ?? t("unavailable")}</dd>
              </div>
              <div>
                <dt>{t("config version")}</dt>
                <dd className="mono">{config?.config_version ?? t("unavailable")}</dd>
              </div>
              <div>
                <dt>{t("quantity")}</dt>
                <dd className="mono">{config?.quantity ?? t("unavailable")}</dd>
              </div>
              <div>
                <dt>{t("limit")}</dt>
                <dd>
                  {config
                    ? `${config.limit.value} ${config.limit.unit} · ${t(config.limit.name)} · ${t("version")} ${config.limit.version}`
                    : t("unavailable")}
                </dd>
              </div>
              <div>
                <dt>{t("provider")}</dt>
                <dd className="mono">{config?.provider ?? t("unavailable")}</dd>
              </div>
              <div>
                <dt>{t("semantics")}</dt>
                <dd className="mono">{config?.semantics ?? t("unavailable")}</dd>
              </div>
              <div>
                <dt>{t("forecasts enabled")}</dt>
                <dd className="mono">{config ? t(config.forecasts_enabled ? "yes" : "no") : t("unavailable")}</dd>
              </div>
              <div>
                <dt>{t("validation study")}</dt>
                <dd className="mono">{config ? t(config.validation_study ? "yes" : "no") : t("unavailable")}</dd>
              </div>
              <div>
                <dt>{t("p22 uses")}</dt>
                <dd className="mono">{config ? config.p22_uses.map((use) => t(use)).join(", ") : t("unavailable")}</dd>
              </div>
              <div>
                <dt>{t("revocation epoch")}</dt>
                <dd className="mono">{boot?.revocation_epoch ?? t("unavailable")}</dd>
              </div>
              <div>
                <dt>{t("API base")}</dt>
                <dd className="mono">{apiBase}</dd>
              </div>
            </dl>
          </section>

          <section className="drawer-section">
            <div className="section-head">
              <h3>{t("Disclaimers")}</h3>
            </div>
            <div className="disclaimer-list">
              <div>
                <span className="label">{t("Determination")}</span>
                <p>{disclaimers ? t(disclaimers.determination) : t("unavailable")}</p>
              </div>
              <div>
                <span className="label">{t("Forecast")}</span>
                <p>{disclaimers ? t(disclaimers.forecast) : t("unavailable")}</p>
              </div>
              <div>
                <span className="label">{t("Scope")}</span>
                <p>{disclaimers ? t(disclaimers.scope) : t("unavailable")}</p>
              </div>
            </div>
          </section>

          <section className="drawer-section reference-note">
            <strong>{t("Reference implementation — not a certified device")}</strong>
            <p>
              {t(
                "RadGuard AI v28.0 is a safety-kernel reference implementation. It is not a certified medical device, does not diagnose, and does not replace a qualified RSO's determination. Occupational dosimetry only.",
              )}
            </p>
          </section>
        </div>
      </aside>
    </div>
  );
}
