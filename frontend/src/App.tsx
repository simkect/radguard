import { useCallback, useEffect, useRef, useState } from "react";
import type {
  AuditResponse,
  Bootstrap,
  PartEResponse,
  Role,
  ScopesResponse,
  SessionInfo,
  ScopeView,
  ViewKey,
} from "./types";
import { API_BASE, ApiError, api, type StreamHandle } from "./lib/api";
import { canReadAudit, canView, errorText } from "./lib/format";
import { applyTheme, getStoredTheme, type Theme } from "./lib/theme";
import { t, useLanguage } from "./lib/i18n";
import { TopBar, type StreamState } from "./components/TopBar";
import { Rail, VIEWS } from "./components/Rail";
import { CommandDeck } from "./components/CommandDeck";
import { CompareView } from "./components/CompareView";
import { PhysicianView } from "./components/PhysicianView";
import { PartEMatrix } from "./components/PartEMatrix";
import { AuditView, type AuditStatus } from "./components/AuditView";
import { IngestView } from "./components/IngestView";
import { ScopeDrawer } from "./components/ScopeDrawer";
import { SettingsDrawer } from "./components/SettingsDrawer";
import { ToastViewport, type ToastMessage } from "./components/Toast";
import { InlineBanner } from "./components/InlineBanner";
import { ErrorBoundary } from "./components/ErrorBoundary";
import { LoginView } from "./components/LoginView";
import { BlockSkeleton, SkeletonRows } from "./components/Skeleton";
import { AlertIcon, RefreshIcon } from "./components/Icons";

type BannerState = {
  tone: "amber" | "red" | "teal" | "neutral";
  title: string;
  detail: string;
} | null;

interface AccountInfo {
  username: string;
  role: Role;
  display_name: string;
  person_ref: string | null;
}

function auditStatusFromError(error: unknown): { status: AuditStatus; message: string } {
  if (error instanceof ApiError) {
    if (error.status === 403) {
      return { status: "forbidden", message: `${error.code}: ${error.message}` };
    }
    return { status: "unavailable", message: `${error.code}: ${error.message}` };
  }
  return { status: "unavailable", message: errorText(error) };
}

export default function App() {
  const [theme, setTheme] = useState<Theme>(() => getStoredTheme());
  const [session, setSession] = useState<SessionInfo | null>(null);
  const [account, setAccount] = useState<AccountInfo | null>(null);
  const [boot, setBoot] = useState<Bootstrap | null>(null);
  const [scopes, setScopes] = useState<ScopeView[]>([]);
  const [partE, setPartE] = useState<PartEResponse | null>(null);
  const [audit, setAudit] = useState<AuditResponse | null>(null);
  const [auditStatus, setAuditStatus] = useState<AuditStatus>("loading");
  const [auditError, setAuditError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const [fatalError, setFatalError] = useState<string | null>(null);
  const [banner, setBanner] = useState<BannerState>(null);
  const [view, setView] = useState<ViewKey>("deck");
  const [selectedScopeKey, setSelectedScopeKey] = useState<string | null>(null);
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [toasts, setToasts] = useState<ToastMessage[]>([]);
  const [streamState, setStreamState] = useState<StreamState>("connecting");
  const [lastUpdated, setLastUpdated] = useState<number | null>(null);
  const [focusFactSeq, setFocusFactSeq] = useState<number | null>(null);
  const [reloadKey, setReloadKey] = useState(0);

  const { lang } = useLanguage();
  const role: Role = (session?.claims.role as Role) ?? "rso";
  const safeView: ViewKey = canView(view, role) ? view : "deck";
  const roleRef = useRef(role);
  roleRef.current = role;
  const lastSeqRef = useRef(0);

  useEffect(() => {
    if (session && !canView(view, role)) {
      setView("deck");
      setFocusFactSeq(null);
    }
  }, [session, view, role]);

  useEffect(() => {
    applyTheme(theme);
  }, [theme]);

  const notify = useCallback(
    (tone: "teal" | "amber" | "red" | "neutral", title: string, detail?: string) => {
      const id = `toast-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;
      setToasts((current) => [...current.slice(-3), { id, tone, title, detail }]);
      window.setTimeout(() => {
        setToasts((current) => current.filter((toast) => toast.id !== id));
      }, 6500);
    },
    [],
  );

  const refresh = useCallback(async () => {
    try {
      const [bootResponse, scopesResponse] = await Promise.all([
        api.get<Bootstrap>("/api/v1/bootstrap"),
        api.get<ScopesResponse>("/api/v1/scopes"),
      ]);
      setBoot(bootResponse);
      setScopes(scopesResponse.scopes);
      setLastUpdated(Date.now());
      lastSeqRef.current = Math.max(lastSeqRef.current, bootResponse.stats.facts);
      setBanner(null);

      if (roleRef.current === "physician") {
        setAuditStatus("forbidden");
        setAuditError(t("not_authorized: physician cannot read the audit chain"));
        return;
      }
      try {
        const auditLimit = 500;
        const auditAfter = Math.max(0, bootResponse.stats.facts - auditLimit);
        const auditResponse = await api.get<AuditResponse>(
          `/api/v1/audit?after=${auditAfter}&limit=${auditLimit}`,
        );
        setAudit(auditResponse);
        setAuditStatus("ok");
        setAuditError(null);
        lastSeqRef.current = Math.max(lastSeqRef.current, auditResponse.next ?? 0);
      } catch (caught) {
        const parsed = auditStatusFromError(caught);
        setAuditStatus(parsed.status);
        setAuditError(parsed.message);
      }
    } catch (caught) {
      setBanner({
        tone: "red",
        title: t("Data refresh failed"),
        detail: `${errorText(caught)}. ${t("Showing the last successful response; retry before taking action.")}`,
      });
    }
  }, []);

  // Load the authorized read views once a session is established.
  useEffect(() => {
    if (!session) return;
    let cancelled = false;
    setLoading(true);
    setFatalError(null);
    setBanner(null);
    setBoot(null);
    setScopes([]);
    setPartE(null);
    setAudit(null);
    setAuditError(null);
    setAuditStatus("loading");
    setSelectedScopeKey(null);
    setFocusFactSeq(null);
    lastSeqRef.current = 0;

    const currentRole = session.claims.role as Role;

    void (async () => {
      try {
        const [bootResponse, scopesResponse, partEResponse] = await Promise.all([
          api.get<Bootstrap>("/api/v1/bootstrap"),
          api.get<ScopesResponse>("/api/v1/scopes"),
          api.get<PartEResponse>("/api/v1/part-e"),
        ]);
        if (cancelled) return;
        setBoot(bootResponse);
        setScopes(scopesResponse.scopes);
        setPartE(partEResponse);
        setLastUpdated(Date.now());
        lastSeqRef.current = bootResponse.stats.facts;

        if (currentRole === "physician") {
          setAuditStatus("forbidden");
          setAuditError(t("not_authorized: physician lacks read:audit"));
        } else {
          try {
            const auditLimit = 500;
            const auditAfter = Math.max(0, bootResponse.stats.facts - auditLimit);
            const auditResponse = await api.get<AuditResponse>(
              `/api/v1/audit?after=${auditAfter}&limit=${auditLimit}`,
            );
            if (cancelled) return;
            setAudit(auditResponse);
            setAuditStatus("ok");
            setAuditError(null);
            lastSeqRef.current = Math.max(lastSeqRef.current, auditResponse.next ?? 0);
          } catch (caught) {
            if (cancelled) return;
            const parsed = auditStatusFromError(caught);
            setAuditStatus(parsed.status);
            setAuditError(parsed.message);
          }
        }
        setLoading(false);
      } catch (caught) {
        if (cancelled) return;
        setFatalError(`${errorText(caught)} — the cockpit could not load data from ${API_BASE}.`);
        setLoading(false);
      }
    })();

    return () => {
      cancelled = true;
    };
  }, [session, reloadKey]);

  // SSE facts + a 15 s poll.
  useEffect(() => {
    if (!session || !boot) return;
    let disposed = false;
    let handle: StreamHandle | null = null;
    let retryTimer: number | null = null;
    let debounceTimer: number | null = null;
    let failures = 0;

    const scheduleRefresh = () => {
      if (debounceTimer !== null) return;
      debounceTimer = window.setTimeout(() => {
        debounceTimer = null;
        void refresh();
      }, 350);
    };

    const connect = () => {
      if (disposed) return;
      setStreamState(failures === 0 ? "connecting" : "polling");
      handle = api.stream(lastSeqRef.current, {
        onOpen: () => {
          if (disposed) return;
          failures = 0;
          setStreamState("live");
        },
        onFact: (fact) => {
          if (disposed) return;
          lastSeqRef.current = Math.max(lastSeqRef.current, fact.seq);
          scheduleRefresh();
        },
        onError: () => {
          if (disposed) return;
          handle = null;
          failures += 1;
          setStreamState(failures >= 2 ? "polling" : "offline");
          retryTimer = window.setTimeout(() => {
            retryTimer = null;
            connect();
          }, Math.min(30_000, 4_000 * failures));
        },
      });
    };

    connect();
    const pollTimer = window.setInterval(() => {
      void refresh();
    }, 15_000);

    return () => {
      disposed = true;
      handle?.close();
      if (retryTimer !== null) window.clearTimeout(retryTimer);
      if (debounceTimer !== null) window.clearTimeout(debounceTimer);
      window.clearInterval(pollTimer);
    };
  }, [session, boot, refresh]);

  useEffect(() => {
    if (!session) {
      document.title = `${t("Sign in")} · RadGuard AI`;
      return;
    }
    const definition = VIEWS.find((entry) => entry.key === view);
    document.title = `${definition ? t(definition.label) : "RadGuard"} · RadGuard AI`;
  }, [view, session, lang]);

  const handleAuthenticated = (result: Awaited<ReturnType<typeof api.login>>) => {
    setSession(result.info);
    setAccount(result.account);
    setFatalError(null);
    setStreamState("connecting");
  };

  const handleLogout = () => {
    api.session.clear();
    setSession(null);
    setAccount(null);
    setBoot(null);
    setScopes([]);
    setPartE(null);
    setAudit(null);
    setView("deck");
    setSelectedScopeKey(null);
    setSettingsOpen(false);
    setStreamState("connecting");
  };

  const openScope = (key: string) => {
    setView("deck");
    setSelectedScopeKey(key);
  };

  const openFact = (seq: number) => {
    if (!canReadAudit(roleRef.current)) return;
    setView("audit");
    setFocusFactSeq(seq);
  };

  const selectedScope = scopes.find((scope) => scope.key === selectedScopeKey) ?? null;
  const activeView = VIEWS.find((entry) => entry.key === safeView);

  const retryLoad = () => {
    setFatalError(null);
    setReloadKey((value) => value + 1);
  };

  if (!session) {
    return (
      <LoginView
        theme={theme}
        onToggleTheme={() => setTheme((value) => (value === "dark" ? "light" : "dark"))}
        onAuthenticated={handleAuthenticated}
      />
    );
  }

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main-view">
        {t("Skip to main content")}
      </a>
      <TopBar
        role={role}
        boot={boot}
        session={session}
        account={account}
        theme={theme}
        onToggleTheme={() => setTheme((value) => (value === "dark" ? "light" : "dark"))}
        onLogout={handleLogout}
        streamState={streamState}
        authenticated
        lastAnchoredSeq={audit?.anchor.last_anchored_seq ?? null}
        onOpenSettings={() => setSettingsOpen(true)}
      />
      <Rail
        view={safeView}
        onViewChange={setView}
        role={role}
        session={session}
        apiBase={API_BASE}
        scopeCount={scopes.length}
        cellCount={partE?.cells.length ?? boot?.part_e_cells ?? 0}
        factCount={audit?.facts.length ?? boot?.stats.facts ?? 0}
      />

      <main
        className="content"
        id="main-view"
        role="tabpanel"
        aria-labelledby={`nav-${safeView}`}
        tabIndex={-1}
        aria-busy={loading}
      >
        {fatalError ? (
          <div className="fatal-panel" role="alert">
            <span className="fatal-icon" aria-hidden>
              <AlertIcon size={26} />
            </span>
            <h1>{t("RadGuard data unavailable")}</h1>
            <p>{fatalError}</p>
            <div className="fatal-meta mono">
              {t("API base {base} · role {role} · DPoP proof-of-possession required", {
                base: API_BASE,
                role,
              })}
            </div>
            <button type="button" className="btn btn-primary" onClick={retryLoad}>
              <RefreshIcon size={15} /> {t("Retry")}
            </button>
          </div>
        ) : loading && !boot ? (
          <div className="view-stack" aria-label={t("Loading cockpit")}>
            <header className="view-head">
              <div>
                <div className="eyebrow">{t("Connecting")}</div>
                <h1>{t("Loading the authorized scope set")}</h1>
                <p className="view-sub">{t("Fetching configuration, scopes and the Part E matrix.")}</p>
              </div>
            </header>
            <div className="kpi-strip">
              {Array.from({ length: 6 }).map((_, index) => (
                <div className="kpi-card skeleton-card" key={index}>
                  <span className="skeleton skeleton-label" />
                  <span className="skeleton skeleton-value" />
                  <span className="skeleton skeleton-meta" />
                </div>
              ))}
            </div>
            <div className="panel">
              <div className="panel-head">
                <BlockSkeleton lines={1} />
              </div>
              <SkeletonRows rows={6} columns={7} />
            </div>
          </div>
        ) : (
          <>
            {banner ? (
              <InlineBanner
                tone={banner.tone}
                title={banner.title}
                onRetry={() => void refresh()}
                onDismiss={() => setBanner(null)}
              >
                {banner.detail}
              </InlineBanner>
            ) : null}

            <ErrorBoundary
              key={`${safeView}-${role}`}
              label={activeView?.label ?? "Panel"}
              onReset={() => setReloadKey((value) => value + 1)}
            >
              {safeView === "deck" ? (
                <CommandDeck
                  boot={boot}
                  scopes={scopes}
                  loading={loading}
                  audit={audit}
                  auditStatus={auditStatus}
                  auditError={auditError}
                  lastUpdated={lastUpdated}
                  selectedScopeKey={selectedScopeKey}
                  onOpenScope={openScope}
                  onOpenFact={openFact}
                  onRefresh={refresh}
                />
              ) : safeView === "compare" ? (
                <CompareView
                  scopes={scopes}
                  boot={boot}
                  onOpenScope={(key) => setSelectedScopeKey(key)}
                />
              ) : safeView === "physician" ? (
                <PhysicianView
                  scopes={scopes}
                  boot={boot}
                  role={role}
                  onOpenScope={(key) => setSelectedScopeKey(key)}
                />
              ) : safeView === "matrix" ? (
                <PartEMatrix
                  partE={partE}
                  loading={loading}
                  error={null}
                  onRetry={() => setReloadKey((value) => value + 1)}
                />
              ) : safeView === "audit" ? (
                <AuditView
                  role={role}
                  audit={audit}
                  status={auditStatus}
                  error={auditError}
                  focusSeq={focusFactSeq}
                  onRefresh={refresh}
                  onOpenScope={openScope}
                  notify={notify}
                />
              ) : (
                <IngestView
                  role={role}
                  boot={boot}
                  onOpenScope={openScope}
                  onRefresh={refresh}
                  notify={notify}
                />
              )}
            </ErrorBoundary>
          </>
        )}
      </main>

      <ScopeDrawer
        open={selectedScopeKey !== null}
        scopeKey={selectedScopeKey}
        scope={selectedScope}
        role={role}
        boot={boot}
        partE={partE}
        audit={audit}
        scopes={scopes}
        onOpenScope={(key) => setSelectedScopeKey(key)}
        onClose={() => setSelectedScopeKey(null)}
        onRefresh={refresh}
        notify={notify}
      />

      <SettingsDrawer
        open={settingsOpen}
        onClose={() => setSettingsOpen(false)}
        boot={boot}
        session={session}
        account={account}
        role={role}
        theme={theme}
        onToggleTheme={() => setTheme((value) => (value === "dark" ? "light" : "dark"))}
        onLogout={handleLogout}
        apiBase={API_BASE}
      />

      <ToastViewport
        toasts={toasts}
        onDismiss={(id) => setToasts((current) => current.filter((toast) => toast.id !== id))}
      />
    </div>
  );
}
