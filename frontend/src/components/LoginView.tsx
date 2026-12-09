import { useState, type FormEvent } from "react";
import { ApiError, api } from "../lib/api";
import type { Role } from "../types";
import { BrandMark, MoonIcon, ShieldIcon, SunIcon } from "./Icons";
import { LanguageButton } from "./LanguageButton";
import { t } from "../lib/i18n";
import type { Theme } from "../lib/theme";

export interface LoginViewProps {
  theme: Theme;
  onToggleTheme: () => void;
  onAuthenticated: (result: Awaited<ReturnType<typeof api.login>>) => void;
}

const DEMO_ACCOUNTS: { username: string; password: string; role: Role; label: string }[] = [
  { username: "rso", password: "radguard-rso", role: "rso", label: "RSO" },
  { username: "admin", password: "radguard-admin", role: "admin", label: "Admin" },
  { username: "physician", password: "radguard-physician", role: "physician", label: "Physician" },
  { username: "auditor", password: "radguard-auditor", role: "auditor", label: "Auditor" },
];

export function LoginView({ theme, onToggleTheme, onAuthenticated }: LoginViewProps) {
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!username || !password) {
      setError(t("Enter a username and password."));
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const result = await api.login(username.trim(), password);
      onAuthenticated(result);
    } catch (caught) {
      if (caught instanceof ApiError) {
        setError(
          caught.code === "invalid_credentials" || caught.code === "rate_limited"
            ? caught.message
            : `${caught.code}: ${caught.message}`,
        );
      } else {
        setError(caught instanceof Error ? caught.message : String(caught));
      }
    } finally {
      setBusy(false);
    }
  };

  const fill = (account: (typeof DEMO_ACCOUNTS)[number]) => {
    setUsername(account.username);
    setPassword(account.password);
    setError(null);
  };

  return (
    <div className="login">
      <div className="login-topbar">
        <div className="brand brand-static">
          <span className="brand-mark">
            <BrandMark size={36} />
          </span>
          <span className="brand-text">
            <span className="brand-name">
              RadGuard<span className="brand-ai">AI</span>
            </span>
          </span>
        </div>
        <div className="login-topbar-actions">
          <LanguageButton />
          <button
            type="button"
            className="icon-btn theme-toggle"
            onClick={onToggleTheme}
            aria-label={theme === "dark" ? t("Switch to light mode") : t("Switch to dark mode")}
            title={theme === "dark" ? t("Light mode") : t("Dark mode")}
          >
            {theme === "dark" ? <SunIcon size={18} /> : <MoonIcon size={18} />}
          </button>
        </div>
      </div>

      <main className="login-main">
        <div className="login-hero">
          <h1 className="login-title">{t("Occupational dose, tracked safely.")}</h1>
          <p className="login-subtitle">
            {t(
              "RadGuard AI tracks dosimeter readings, forecasts accumulation under explicit assumptions, and keeps an anchored, tamper-evident audit trail — with a safety kernel that fails closed instead of guessing.",
            )}
          </p>
          <ul className="login-points">
            <li>
              <ShieldIcon size={16} /> {t("DPoP-bound sessions and deny-by-default authorization")}
            </li>
            <li>
              <ShieldIcon size={16} /> {t("Signed, Merkle-anchored audit chain")}
            </li>
            <li>
              <ShieldIcon size={16} /> {t("No hidden readings; every state is visible with its reason")}
            </li>
          </ul>
        </div>

        <div className="login-card">
          <h2 className="login-card-title">{t("Sign in")}</h2>
          <p className="login-card-sub">{t("Use an account to open the cockpit.")}</p>

          <form className="login-form" onSubmit={submit}>
            <label className="field">
              <span className="label">{t("Username")}</span>
              <input
                className="login-input"
                type="text"
                autoComplete="username"
                value={username}
                onChange={(event) => setUsername(event.target.value)}
                placeholder="rso"
              />
            </label>
            <label className="field">
              <span className="label">{t("Password")}</span>
              <input
                className="login-input"
                type="password"
                autoComplete="current-password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                placeholder="••••••••"
              />
            </label>

            {error ? (
              <p className="login-error" role="alert">
                {error}
              </p>
            ) : null}

            <button type="submit" className="btn btn-primary login-submit" disabled={busy}>
              {busy ? t("Signing in…") : t("Sign in")}
            </button>
          </form>

          <div className="login-demo">
            <div className="login-demo-label">{t("Demo accounts — click to fill")}</div>
            <div className="login-demo-grid">
              {DEMO_ACCOUNTS.map((account) => (
                <button
                  key={account.username}
                  type="button"
                  className="login-demo-chip"
                  onClick={() => fill(account)}
                >
                  {t(account.label)}
                  <span className="login-demo-user mono">{account.username}</span>
                </button>
              ))}
            </div>
          </div>
        </div>
      </main>

      <footer className="login-foot">
        {t(
          "Reference implementation — not a certified device. Decision support only; not a determination.",
        )}
      </footer>
    </div>
  );
}
