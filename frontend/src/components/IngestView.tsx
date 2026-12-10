import { useEffect, useMemo, useRef, useState } from "react";
import type { Bootstrap, IngestResponse, LegacyIngestResponse, Role, ScopeView } from "../types";
import { ApiError, api } from "../lib/api";
import { INGEST_LIMITS, inspectZip, type ZipInspection } from "../lib/zip";
import { canIngest, departmentLabel, formatDateTime, formatDose, shortId, truncateMiddle } from "../lib/format";
import { InlineBanner } from "./InlineBanner";
import { StatusChip } from "./StatusChip";
import { AlertIcon, CheckIcon, IngestIcon, LockIcon, UploadIcon, XIcon } from "./Icons";
import { EmptyState } from "./EmptyState";
import { t, useLanguage } from "../lib/i18n";

export interface IngestViewProps {
  role: Role;
  boot: Bootstrap | null;
  onOpenScope: (key: string) => void;
  onRefresh: () => Promise<void>;
  notify: (tone: "teal" | "amber" | "red" | "neutral", title: string, detail?: string) => void;
}

type GateState = "pass" | "fail" | "server" | "unknown";

const DEFAULT_MANUAL_PROVIDER = { en: "Manual", me: "Ručno" } as const;
const DEFAULT_EPD_PERSON = { en: "EPD user", me: "EPD korisnik" } as const;

interface GateItem {
  key: string;
  label: string;
  state: GateState;
  detail: string;
}

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes)) return "—";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / 1024 / 1024).toFixed(2)} MiB`;
}

async function sha256Hex(buffer: ArrayBuffer): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", buffer);
  return Array.from(new Uint8Array(digest), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

function GateRow({ item }: { item: GateItem }) {
  return (
    <li className={`gate-row gate-${item.state}`}>
      <span className="gate-icon" aria-hidden>
        {item.state === "pass" ? (
          <CheckIcon size={14} />
        ) : item.state === "fail" ? (
          <XIcon size={14} />
        ) : item.state === "server" ? (
          <LockIcon size={14} />
        ) : (
          <AlertIcon size={14} />
        )}
      </span>
      <span className="gate-copy">
        <span className="gate-label">
          {t(item.label)}
          <span className="gate-state">{t(item.state === "server" ? "server-side" : item.state)}</span>
        </span>
        <span className="gate-detail mono">{t(item.detail)}</span>
      </span>
    </li>
  );
}

export function IngestView({ role, boot, onOpenScope, onRefresh, notify }: IngestViewProps) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [file, setFile] = useState<File | null>(null);
  const [dragging, setDragging] = useState(false);
  const [zip, setZip] = useState<ZipInspection | null>(null);
  const [sha, setSha] = useState<string | null>(null);
  const [preparing, setPreparing] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [progress, setProgress] = useState<number | null>(null);
  const [result, setResult] = useState<IngestResponse | null>(null);
  const [parsedScope, setParsedScope] = useState<ScopeView | null>(null);
  const [error, setError] = useState<{ code: string; message: string; status: number } | null>(null);
  const [legacyResult, setLegacyResult] = useState<LegacyIngestResponse | null>(null);
  const [legacyMagic, setLegacyMagic] = useState<boolean | null>(null);

  const allowed = canIngest(role);
  const isLegacy = file?.name.toLowerCase().endsWith(".doc") ?? false;
  const { lang } = useLanguage();
  const previousLang = useRef(lang);

  const [manual, setManual] = useState({
    badge: "",
    person: "",
    quantity: "Hp(10)",
    placement: "chest",
    periodStart: "2026-01-01",
    periodEnd: "2026-03-31",
    value: "",
    unit: "mSv",
    provider: DEFAULT_MANUAL_PROVIDER[lang],
    eventId: "",
    serial: "",
    conversion: "conv-1",
  });
  const [manualResult, setManualResult] = useState<string | null>(null);
  const [manualError, setManualError] = useState<string | null>(null);
  const [manualBusy, setManualBusy] = useState(false);

  const [epdDevice, setEpdDevice] = useState("EPD-9001");
  const [epdBadge, setEpdBadge] = useState("B-EPD");
  const [epdPerson, setEpdPerson] = useState<string>(DEFAULT_EPD_PERSON[lang]);
  const [epdResult, setEpdResult] = useState<string | null>(null);
  const [epdBusy, setEpdBusy] = useState(false);

  useEffect(() => {
    if (previousLang.current === lang) return;
    const old = previousLang.current;
    previousLang.current = lang;
    setManual((current) =>
      current.provider === DEFAULT_MANUAL_PROVIDER[old]
        ? { ...current, provider: DEFAULT_MANUAL_PROVIDER[lang] }
        : current,
    );
    setEpdPerson((current) =>
      current === DEFAULT_EPD_PERSON[old] ? DEFAULT_EPD_PERSON[lang] : current,
    );
  }, [lang]);

  const setManualField = (key: string, value: string) =>
    setManual((current) => ({ ...current, [key]: value }));

  const submitManual = async () => {
    if (!manual.badge || !manual.person || !manual.value) {
      setManualError("Badge, person and dose value are required.");
      return;
    }
    setManualBusy(true);
    setManualError(null);
    setManualResult(null);
    try {
      const response = await api.post<{ reading_id: string; scope: string }>("/api/v1/readings", {
        badge_id: manual.badge,
        person_ref: manual.person,
        quantity: manual.quantity,
        placement: manual.placement,
        period_start: manual.periodStart,
        period_end: manual.periodEnd,
        value: manual.value,
        unit: manual.unit,
        provider: manual.provider,
        provider_event_id: manual.eventId || null,
        dosimeter_serial: manual.serial || null,
        conversion_version: manual.conversion || null,
      });
      setManualResult(`reading ${shortId(response.reading_id)} → ${response.scope}`);
      notify("teal", t("Reading recorded"), `${t("manual entry")} → ${shortId(response.reading_id)}`);
      await onRefresh();
    } catch (caught) {
      setManualError(caught instanceof ApiError ? caught.message : String(caught));
    } finally {
      setManualBusy(false);
    }
  };

  const submitEpd = async () => {
    setEpdBusy(true);
    setEpdResult(null);
    try {
      const sequence = Math.floor(Date.now() / 1000);
      const value = (0.1 + Math.random() * 0.2).toFixed(2);
      const response = await api.post<{ accepted: number }>("/api/v1/ingest/epd", {
        readings: [
          {
            badge_id: epdBadge,
            person_ref: epdPerson,
            quantity: "Hp(10)",
            placement: "chest",
            period_start: "2026-01-01",
            period_end: "2026-03-31",
            value,
            unit: "mSv",
            device_id: epdDevice,
            sequence,
          },
        ],
      });
      setEpdResult(`${epdDevice} → ${value} mSv · ${t("accepted")} ${response.accepted} ${t("readings")}`);
      notify("teal", t("Dosimeter read"), `${epdDevice} → ${value} mSv ${t("accepted")}`);
      await onRefresh();
    } catch (caught) {
      setEpdResult(caught instanceof ApiError ? caught.message : String(caught));
    } finally {
      setEpdBusy(false);
    }
  };


  const gateItems = useMemo<GateItem[]>(() => {
    if (!file || !zip) return [];
    const sizeOk = file.size <= INGEST_LIMITS.maxBytes;
    const items: GateItem[] = [
      {
        key: "magic",
        label: "Magic bytes · OOXML ZIP container",
        state: zip.zip64 || zip.error === "ZIP end-of-central-directory record not found" ? "fail" : "pass",
        detail: zip.error ?? "PK\\x03\\x04 present; central directory readable",
      },
      {
        key: "size",
        label: "Size ceiling · 5 MiB",
        state: sizeOk ? "pass" : "fail",
        detail: `${formatBytes(file.size)} / ${formatBytes(INGEST_LIMITS.maxBytes)}`,
      },
      {
        key: "ratio",
        label: "Compression ratio · ≤ 100 per entry",
        state: zip.error ? "unknown" : zip.worstRatio > INGEST_LIMITS.maxRatio ? "fail" : "pass",
        detail: zip.error ?? t("worst entry ratio {ratio} · total {size}", { ratio: zip.worstRatio.toFixed(2), size: formatBytes(zip.totalUncompressed) }),
      },
      {
        key: "entries",
        label: "Entry count · ≤ 500",
        state: zip.error ? "unknown" : zip.entryCount > INGEST_LIMITS.maxEntries ? "fail" : "pass",
        detail: zip.error ?? `${zip.entryCount} ${t("central-directory entries")}`,
      },
      {
        key: "macro",
        label: "Macro-free · no vbaProject / ActiveX / embeddings",
        state: zip.error ? "unknown" : zip.forbidden.length > 0 ? "fail" : "pass",
        detail:
          zip.error ??
          (zip.forbidden.length > 0 ? t("forbidden: {parts}", { parts: zip.forbidden.join(", ") }) : t("no forbidden parts found")),
      },
      {
        key: "defused",
        label: "Defused XML parsing",
        state: "server",
        detail: t("enforced server-side with defusedxml before any project logic"),
      },
    ];
    if (zip.missingParts.length > 0) {
      items.push({
        key: "parts",
        label: "Required parts · word/document.xml + word/styles.xml",
        state: "fail",
        detail: t("missing {parts}", { parts: zip.missingParts.join(", ") }),
      });
    } else {
      items.push({
        key: "parts",
        label: "Required parts · word/document.xml + word/styles.xml",
        state: "pass",
        detail: t("both required OOXML parts present"),
      });
    }
    return items;
  }, [file, zip]);

  const predictedReject = gateItems.some((item) => item.state === "fail");

  const acceptFile = async (incoming: File | null) => {
    setError(null);
    setResult(null);
    setLegacyResult(null);
    setParsedScope(null);
    setProgress(null);
    setZip(null);
    setSha(null);
    setLegacyMagic(null);
    if (!incoming) {
      setFile(null);
      return;
    }
    setFile(incoming);
    setPreparing(true);
    try {
      const buffer = await incoming.arrayBuffer();
      setSha(await sha256Hex(buffer));
      if (incoming.name.toLowerCase().endsWith(".doc")) {
        const head = new Uint8Array(buffer.slice(0, 8));
        const magic = [0xd0, 0xcf, 0x11, 0xe0, 0xa1, 0xb1, 0x1a, 0xe1];
        setLegacyMagic(magic.every((byte, index) => head[index] === byte));
      } else {
        setZip(inspectZip(buffer));
      }
    } catch (caught) {
      setError({ code: "client_read_failed", message: String(caught), status: 0 });
    } finally {
      setPreparing(false);
    }
  };

  const upload = async () => {
    if (!file) return;
    setUploading(true);
    setProgress(0);
    setError(null);
    try {
      if (file.name.toLowerCase().endsWith(".doc")) {
        const legacy = await api.upload<LegacyIngestResponse>("/api/v1/ingest/legacy-doc", file, (update) => {
          setProgress(update.fraction === null ? null : Math.round(update.fraction * 100));
        });
        setLegacyResult(legacy);
        setProgress(100);
        notify(
          "teal",
          t("Legacy .doc imported"),
          `${legacy.imported} ${t("readings")} · ${legacy.period[0]} – ${legacy.period[1]}`,
        );
        await onRefresh();
        return;
      }
      const response = await api.upload<IngestResponse>("/api/v1/ingest", file, (update) => {
        setProgress(update.fraction === null ? null : Math.round(update.fraction * 100));
      });
      setResult(response);
      setProgress(100);
      notify(
        "teal",
        t("Ingestion committed"),
        `${response.result.facts.length} ${t("facts")} · ${t("scope")} ${truncateMiddle(response.scope, 48)}`,
      );
      await onRefresh();
      try {
        const scope = await api.get<ScopeView>(`/api/v1/scopes/${encodeURIComponent(response.scope)}`);
        setParsedScope(scope);
      } catch {
        setParsedScope(null);
      }
    } catch (caught) {
      if (caught instanceof ApiError) {
        setError({ code: caught.code, message: caught.message, status: caught.status });
      } else {
        setError({ code: "upload_failed", message: String(caught), status: 0 });
      }
    } finally {
      setUploading(false);
    }
  };

  const activeReading = parsedScope?.active_reading ?? null;

  if (!allowed) {
    return (
      <div className="view-stack">
        <header className="view-head">
          <div>
            <div className="eyebrow">{t("Hardened intake")}</div>
            <h1>{t("Ingestion")}</h1>
          </div>
        </header>
        <EmptyState
          title={t("Ingestion is not available for this role")}
          icon={<IngestIcon size={20} />}
        >
          {t(
            "This account can read scopes and the matrix, but cannot submit dosimetry data.",
          )}
        </EmptyState>
      </div>
    );
  }

  return (
    <div className="view-stack">
      <header className="view-head">
        <div>
          <div className="eyebrow">{t("Hardened intake")}</div>
          <h1>{t("Ingestion")}</h1>
          <p className="view-sub">
            {t(
              ".docx provider reports pass a container gate before any XML parse. Every rejection and anomaly is flagged as an audit fact, never silently discarded.",
            )}
          </p>
        </div>
        <div className="view-head-aside">
          <span className="mono ingest-limit">
            {t("ceiling {size} · ratio ≤ {ratio} · entries ≤ {entries}", {
              size: formatBytes(INGEST_LIMITS.maxBytes),
              ratio: INGEST_LIMITS.maxRatio,
              entries: INGEST_LIMITS.maxEntries,
            })}
          </span>
        </div>
      </header>

      {!allowed ? (
        <InlineBanner tone="amber" title={t("Ingestion requires RSO or admin ({role} is read-only here)", { role })}>
          {t(
            "The API authorizes action:ingest for RSO/admin only. The file zone is disabled rather than submitting a request that would be denied.",
          )}
        </InlineBanner>
      ) : null}

      {error ? (
        <InlineBanner
          tone={error.status === 0 ? "red" : "amber"}
          title={`${error.code}${error.status ? ` · HTTP ${error.status}` : ""}`}
          onDismiss={() => setError(null)}
        >
          {error.message}
          {error.status === 413 ? (
            <div className="mono error-extra">
              {t(
                "413 is the server's raw size ceiling; it rejects before the parser and before any ingestion fact is written.",
              )}
            </div>
          ) : error.status === 422 ? (
            <div className="mono error-extra">
              {t(
                "422 is a gate rejection. The server records an ingestion.rejected fact with the reason; see the Anomalies panel and Audit Trail.",
              )}
            </div>
          ) : null}
        </InlineBanner>
      ) : null}

      <div className="entry-grid">
        <section className="panel" aria-label={t("Manual entry")}>
          <header className="panel-head">
            <div>
              <div className="eyebrow">{t("Manual entry")}</div>
              <h2>{t("Record a dosimeter reading")}</h2>
            </div>
          </header>
          <div className="panel-body entry-form">
            <div className="entry-fields">
              <label className="field">
                <span className="label">{t("Badge ID")}</span>
                <input className="login-input" value={manual.badge} placeholder="B-1042"
                  onChange={(e) => setManualField("badge", e.target.value)} />
              </label>
              <label className="field">
                <span className="label">{t("Person")}</span>
                <input className="login-input" value={manual.person} placeholder="Dr. A. Kovač"
                  onChange={(e) => setManualField("person", e.target.value)} />
              </label>
              <label className="field">
                <span className="label">{t("Quantity")}</span>
                <select className="login-input" value={manual.quantity}
                  onChange={(e) => setManualField("quantity", e.target.value)}>
                  <option>Hp(10)</option><option>Hp(0.07)</option><option>Hp(3)</option>
                </select>
              </label>
              <label className="field">
                <span className="label">{t("Placement")}</span>
                <select className="login-input" value={manual.placement}
                  onChange={(e) => setManualField("placement", e.target.value)}>
                  <option value="chest">{t("chest")}</option>
                  <option value="abdomen">{t("abdomen")}</option>
                  <option value="wrist">{t("wrist")}</option>
                  <option value="finger">{t("finger")}</option>
                  <option value="eye">{t("eye")}</option>
                  <option value="collar">{t("collar")}</option>
                </select>
              </label>
              <label className="field">
                <span className="label">{t("Period start")}</span>
                <input className="login-input" type="date" value={manual.periodStart}
                  onChange={(e) => setManualField("periodStart", e.target.value)} />
              </label>
              <label className="field">
                <span className="label">{t("Period end")}</span>
                <input className="login-input" type="date" value={manual.periodEnd}
                  onChange={(e) => setManualField("periodEnd", e.target.value)} />
              </label>
              <label className="field">
                <span className="label">{t("Dose (mSv)")}</span>
                <input className="login-input" inputMode="decimal" value={manual.value} placeholder="0.42"
                  onChange={(e) => setManualField("value", e.target.value)} />
              </label>
              <label className="field">
                <span className="label">{t("Provider")}</span>
                <input className="login-input" value={manual.provider}
                  onChange={(e) => setManualField("provider", e.target.value)} />
              </label>
              <label className="field">
                <span className="label">{t("Event ID")}</span>
                <input className="login-input" value={manual.eventId} placeholder="ev-…"
                  onChange={(e) => setManualField("eventId", e.target.value)} />
              </label>
              <label className="field">
                <span className="label">{t("Dosimeter serial")}</span>
                <input className="login-input" value={manual.serial} placeholder="DOS-…"
                  onChange={(e) => setManualField("serial", e.target.value)} />
              </label>
              <label className="field">
                <span className="label">{t("Conversion")}</span>
                <input className="login-input" value={manual.conversion}
                  onChange={(e) => setManualField("conversion", e.target.value)} />
              </label>
            </div>
            <div className="entry-actions">
              <button type="button" className="btn btn-primary" onClick={submitManual} disabled={manualBusy}>
                {manualBusy ? t("Recording…") : t("Record reading")}
              </button>
            </div>
            {manualResult ? <p className="terminal-line">{manualResult}</p> : null}
            {manualError ? (
              <InlineBanner tone="red" title={t("Entry failed")} onDismiss={() => setManualError(null)}>
                {manualError}
              </InlineBanner>
            ) : null}
          </div>
        </section>

        <section className="panel" aria-label={t("EPD telemetry")}>
          <header className="panel-head">
            <div>
              <div className="eyebrow">{t("Automatic · EPD telemetry")}</div>
              <h2>{t("Read a dosimeter now")}</h2>
            </div>
          </header>
          <div className="panel-body entry-form">
            <p className="inline-note">
              {t(
                "Simulates a docking station read: the backend deduplicates by device id + sequence, so re-reads are never double-counted.",
              )}
            </p>
            <div className="entry-fields">
              <label className="field">
                <span className="label">{t("Device ID")}</span>
                <input className="login-input mono" value={epdDevice}
                  onChange={(e) => setEpdDevice(e.target.value)} />
              </label>
              <label className="field">
                <span className="label">{t("Badge ID")}</span>
                <input className="login-input mono" value={epdBadge}
                  onChange={(e) => setEpdBadge(e.target.value)} />
              </label>
              <label className="field">
                <span className="label">{t("Wearer")}</span>
                <input className="login-input" value={epdPerson}
                  onChange={(e) => setEpdPerson(e.target.value)} />
              </label>
            </div>
            <div className="entry-actions">
              <button type="button" className="btn btn-primary" onClick={submitEpd} disabled={epdBusy}>
                <UploadIcon size={15} /> {epdBusy ? t("Reading…") : t("Read dosimeter")}
              </button>
            </div>
            <div className="telemetry-facts">
              <div className="telemetry-fact">
                <span className="label">{t("Source")}</span>
                <strong>{t("Docking station")}</strong>
              </div>
              <div className="telemetry-fact">
                <span className="label">{t("Deduplication")}</span>
                <strong>{t("Device ID + sequence")}</strong>
              </div>
              <div className="telemetry-fact">
                <span className="label">{t("Output")}</span>
                <strong>{t("Audit fact")}</strong>
              </div>
            </div>
            <div className="telemetry-status">
              <span className="label">{t("Last read")}</span>
              {epdResult ? (
                <p className="terminal-line">{epdResult}</p>
              ) : (
                <p className="telemetry-empty">{t("No reading in this session yet.")}</p>
              )}
            </div>
          </div>
        </section>
      </div>

      <div className="ingest-grid">
        <section className="panel upload-panel" aria-label={t("Upload document")}>
          <header className="panel-head">
            <div>
              <div className="eyebrow">{t("Step 1")}</div>
              <h2>{t("Select or drop a .docx or .doc report")}</h2>
            </div>
            <UploadIcon size={18} />
          </header>
          <div className="panel-body">
            <label
              className={`dropzone${dragging ? " is-dragging" : ""}${!allowed ? " is-disabled" : ""}`}
              onDragOver={(event) => {
                if (!allowed) return;
                event.preventDefault();
                setDragging(true);
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={(event) => {
                if (!allowed) return;
                event.preventDefault();
                setDragging(false);
                void acceptFile(event.dataTransfer.files?.[0] ?? null);
              }}
            >
              <input
                ref={inputRef}
                type="file"
                accept=".docx,.doc,application/msword,application/vnd.openxmlformats-officedocument.wordprocessingml.document"
                className="sr-only"
                aria-label={t("Choose a .docx or .doc dosimetry report")}
                disabled={!allowed}
                onChange={(event) => void acceptFile(event.target.files?.[0] ?? null)}
              />
              <span className="drop-icon" aria-hidden>
                <IngestIcon size={26} />
              </span>
              <span className="drop-title">
                {file ? file.name : t("Drop a provider .docx or .doc here, or choose a file")}
              </span>
              <span className="drop-sub">
                {file
                  ? `${formatBytes(file.size)} · ${t("client SHA-256")} ${sha ? sha.slice(0, 20) + "…" : t("computing…")}${isLegacy ? ` · ${t("Legacy .doc · converted server-side")}` : ""}`
                  : t("Pre-parse gate: magic bytes, size, ratio, entries, macro-free, defused XML")}
              </span>
              <span className="drop-action btn btn-sm btn-ghost" aria-hidden>
                {file ? t("Choose another file") : t("Choose file")}
              </span>
            </label>

            {file ? (
              <div className="file-actions">
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={!allowed || uploading || preparing || (isLegacy && legacyMagic === false)}
                  onClick={() => void upload()}
                >
                  <UploadIcon size={15} />
                  {uploading ? t("Uploading…") : isLegacy ? t("Import .doc report") : predictedReject ? t("Upload anyway (expected reject)") : t("Upload and ingest")}
                </button>
                <button
                  type="button"
                  className="btn btn-ghost"
                  disabled={uploading}
                  onClick={() => {
                    setFile(null);
                    setZip(null);
                    setSha(null);
                    setResult(null);
                    setLegacyResult(null);
                    setLegacyMagic(null);
                    setParsedScope(null);
                    if (inputRef.current) inputRef.current.value = "";
                  }}
                >
                  {t("Clear file")}
                </button>
              </div>
            ) : null}

            {uploading || progress !== null ? (
              <div className="progress-block" role="status" aria-live="polite">
                <div className="progress-label">
                  <span>{uploading ? t("Uploading to server…") : t("Upload complete")}</span>
                  <span className="mono">{progress === null ? t("indeterminate") : `${progress}%`}</span>
                </div>
                <div className="progress-track">
                  <div
                    className={`progress-fill${progress === null ? " indeterminate" : ""}`}
                    style={{ width: progress === null ? "35%" : `${progress}%` }}
                  />
                </div>
              </div>
            ) : null}

            <div className="ingest-note">
              <AlertIcon size={15} />
              <span>
                {t(
                  "Anomalies are flagged, never silently discarded. Missing fields, unknown fields, a conversion-version gap or a recipient mismatch all stay visible in facts.",
                )}
              </span>
            </div>
          </div>
        </section>

        <section className="panel gates-panel" aria-label={t("Ingestion gate checklist")}>
          <header className="panel-head">
            <div>
              <div className="eyebrow">{isLegacy ? t("Legacy .doc") : t("Step 2 · client pre-check")}</div>
              <h2>{isLegacy ? t("Server-side conversion") : t("Gate checklist")}</h2>
            </div>
            {file ? (
              <StatusChip
                label={
                  isLegacy
                    ? legacyMagic === false
                      ? t("invalid container")
                      : t("legacy import")
                    : preparing
                      ? t("inspecting")
                      : predictedReject
                        ? t("pre-check rejects")
                        : t("pre-check passes")
                }
                tone={
                  isLegacy
                    ? legacyMagic === false
                      ? "red"
                      : "teal"
                    : preparing
                      ? "muted"
                      : predictedReject
                        ? "amber"
                        : "teal"
                }
              />
            ) : null}
          </header>
          <div className="panel-body">
            {isLegacy ? (
              <>
                <ul className="gate-list">
                  <GateRow
                    item={{
                      key: "magic",
                      label: t("OLE2 magic"),
                      state: legacyMagic === false ? "fail" : "pass",
                      detail:
                        legacyMagic === false
                          ? t("not an OLE2 .doc container")
                          : "D0 CF 11 E0 A1 B1 1A E1",
                    }}
                  />
                  <GateRow
                    item={{
                      key: "size",
                      label: t("Size ceiling · 25 MiB"),
                      state: file && file.size <= 25 * 1024 * 1024 ? "pass" : "fail",
                      detail: `${formatBytes(file?.size ?? 0)} / ${formatBytes(25 * 1024 * 1024)}`,
                    }}
                  />
                  <GateRow
                    item={{
                      key: "convert",
                      label: t("Server-side conversion"),
                      state: "server",
                      detail: t("textutil / LibreOffice subprocess, 60 s timeout"),
                    }}
                  />
                  <GateRow
                    item={{
                      key: "rows",
                      label: t("Department table rows"),
                      state: "server",
                      detail: t(
                        "each numeric Hp(10) row becomes a reading; skipped rows are reported",
                      ),
                    }}
                  />
                </ul>
                <p className="inline-note">
                  {t(
                    "The .doc is validated (OLE2 magic, size), converted in a sandboxed subprocess, and each department row is imported as a reading. ZIP checks do not apply.",
                  )}
                </p>
              </>
            ) : preparing ? (
              <p className="unavailable-text">{t("Computing SHA-256 and inspecting the ZIP central directory…")}</p>
            ) : !file || !zip ? (
              <EmptyState title={t("No file inspected")} icon={<IngestIcon size={20} />}>
                {t("Select a .docx. Client-side checks mirror the server gate but are advisory; the server remains authoritative.")}
              </EmptyState>
            ) : (
              <>
                <ul className="gate-list">
                  {gateItems.map((item) => (
                    <GateRow key={item.key} item={item} />
                  ))}
                </ul>
                <div className="provenance-mini">
                  <span className="label">{t("client SHA-256")}</span>
                  <code className="mono hash-wrap">{sha ?? "unavailable"}</code>
                  <span className="label">{t("magic bytes")}</span>
                  <code className="mono">{zip.error ? t("unreadable container") : "PK 03 04"}</code>
                </div>
                {predictedReject ? (
                  <p className="inline-note amber-note">
                    {t(
                      "One or more client checks fail. The server gate is authoritative and will reject with 422 (and write an ingestion.rejected fact) if the same condition holds.",
                    )}
                  </p>
                ) : null}
              </>
            )}
            <div className="gate-legend">
              <span><i className="gate-dot gate-dot-pass" aria-hidden /> {t("pass")}</span>
              <span><i className="gate-dot gate-dot-fail" aria-hidden /> {t("fail")}</span>
              <span><i className="gate-dot gate-dot-server" aria-hidden /> {t("server-side")}</span>
            </div>
          </div>
        </section>
      </div>

      {legacyResult ? (
        <section className="panel ingest-result" aria-label={t("Legacy import result")}>
          <header className="panel-head">
            <div>
              <div className="eyebrow">{t("Committed")}</div>
              <h2>
                {t("Legacy .doc import")}{" "}
                <span className="count-badge mono">{legacyResult.imported}</span>
              </h2>
            </div>
            <StatusChip label={t("imported")} tone="teal" />
          </header>
          <div className="panel-body">
            <div className="result-grid">
              <div className="result-card">
                <div className="label">{t("Period")}</div>
                <div className="mono">
                  {legacyResult.period[0]} – {legacyResult.period[1]}
                </div>
                <div className="result-meta mono hash-wrap">{legacyResult.file}</div>
              </div>
              <div className="result-card">
                <div className="label">{t("Readings imported")}</div>
                <div className="legacy-big mono">{legacyResult.imported}</div>
                <div className="result-meta mono">
                  {t("External readings: {n}", {
                    n: legacyResult.imported - (legacyResult.internal_imported ?? 0),
                  })}{" "}
                  · {t("Internal readings: {n}", { n: legacyResult.internal_imported ?? 0 })}
                </div>
                <div className="result-meta mono">
                  {legacyResult.skipped} {t("skipped")} · {legacyResult.duplicates}{" "}
                  {t("duplicates")} · {legacyResult.errors.length} {t("errors")}
                </div>
              </div>
              <div className="result-card">
                <div className="label">{t("Departments")}</div>
                <div className="legacy-departments">
                  {legacyResult.departments.length
                    ? legacyResult.departments.map(departmentLabel).join(" · ")
                    : t("unavailable")}
                </div>
              </div>
            </div>

            {legacyResult.errors.length > 0 ? (
              <div className="anomaly-block">
                <div className="anomaly-block-head">
                  <strong>{t("Errors")}</strong>
                  <span className="mono">{legacyResult.errors.length}</span>
                </div>
                <ul className="anomaly-list-inline">
                  {legacyResult.errors.map((entry) => (
                    <li key={entry}>
                      <AlertIcon size={13} /> {entry}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}

            {legacyResult.scopes.length > 0 ? (
              <div className="file-actions">
                <button
                  type="button"
                  className="btn btn-primary"
                  onClick={() => onOpenScope(legacyResult.scopes[0])}
                >
                  {t("Open first scope")}
                </button>
              </div>
            ) : null}
          </div>
        </section>
      ) : result ? (
        <section className="panel ingest-result" aria-label={t("Ingestion result")}>
          <header className="panel-head">
            <div>
              <div className="eyebrow">{t("Committed")}</div>
              <h2>
                {t("Ingestion result")}{" "}
                <span className="count-badge mono">{result.result.facts.length}</span>
              </h2>
            </div>
            <StatusChip label={t("gate passed · committed")} tone="teal" />
          </header>
          <div className="panel-body">
            <div className="result-grid">
              <div className="result-card">
                <div className="label">{t("Provenance SHA-256")}</div>
                <code className="mono hash-wrap">{result.provenance.sha256}</code>
                <div className="result-meta mono">
                  {result.provenance.parser} · {formatBytes(result.provenance.size)} →{" "}
                  {formatBytes(result.provenance.uncompressed)} · {result.provenance.entries} {t("entries")}
                </div>
              </div>
              <div className="result-card">
                <div className="label">{t("Facts written")}</div>
                <ul className="fact-list mono">
                  {result.result.facts.map((fact) => (
                    <li key={fact}>{fact}</li>
                  ))}
                </ul>
                <div className="result-meta mono">
                  {t("seqs")} {result.result.seqs.join(", ")} · fence {result.result.fence}
                </div>
              </div>
              <div className="result-card">
                <div className="label">{t("Resulting scope")}</div>
                <button type="button" className="text-link mono" onClick={() => onOpenScope(result.scope)}>
                  {truncateMiddle(result.scope, 56)}
                </button>
                <div className="result-meta mono">
                  {t("Reading")} {shortId(result.result.reading_id ?? null)} ·{" "}
                  {parsedScope ? formatDateTime(parsedScope.active_reading?.received_at ?? null) : t("detail reload pending")}
                </div>
              </div>
            </div>

            <div className="anomaly-block">
              <div className="anomaly-block-head">
                <strong>{t("Anomalies")}</strong>
                <span className="mono">{result.anomalies.length} {t("flagged")}</span>
              </div>
              {result.anomalies.length === 0 ? (
                <p className="unavailable-text">
                  {t(
                    "No anomalies reported by the parser. This is not a claim that the document is clinically correct.",
                  )}
                </p>
              ) : (
                <ul className="anomaly-list-inline">
                  {result.anomalies.map((anomaly) => (
                    <li key={anomaly}>
                      <AlertIcon size={13} /> {anomaly}
                    </li>
                  ))}
                </ul>
              )}
              <p className="inline-note">
                {t(
                  "Anomalies are recorded as facts and remain visible; they were not dropped to make the import look clean.",
                )}
              </p>
            </div>

            <div className="parsed-fields">
              <div className="anomaly-block-head">
                <strong>{t("Parsed fields")}</strong>
                <span className="mono">{t("from the resulting scope")}</span>
              </div>
              {activeReading ? (
                <dl className="info-grid">
                  <div className="info-item">
                    <dt>{t("badge")}</dt>
                    <dd className="mono">{activeReading.badge_id}</dd>
                  </div>
                  <div className="info-item">
                    <dt>{t("person")}</dt>
                    <dd>{activeReading.person_ref}</dd>
                  </div>
                  <div className="info-item">
                    <dt>{t("dose")}</dt>
                    <dd className="mono">{formatDose(activeReading.dose.value, activeReading.dose.unit)}</dd>
                  </div>
                  <div className="info-item">
                    <dt>{t("Placement")}</dt>
                    <dd>{t(activeReading.placement)}</dd>
                  </div>
                  <div className="info-item">
                    <dt>{t("Period")}</dt>
                    <dd className="mono">
                      {activeReading.period.start} – {activeReading.period.end}
                    </dd>
                  </div>
                  <div className="info-item">
                    <dt>{t("Provider")}</dt>
                    <dd>{activeReading.provider ?? t("unavailable")}</dd>
                  </div>
                  <div className="info-item">
                    <dt>{t("Conversion version")}</dt>
                    <dd className="mono">{activeReading.evidence.conversion_version ?? t("unavailable")}</dd>
                  </div>
                  <div className="info-item">
                    <dt>{t("source document hash")}</dt>
                    <dd className="mono hash-wrap">
                      {activeReading.evidence.source_document_hash ?? t("unavailable")}
                    </dd>
                  </div>
                </dl>
              ) : (
                <p className="unavailable-text">
                  {t(
                    "Parsed field values are not returned by /ingest; open the resulting scope to read them.",
                  )}
                </p>
              )}
            </div>
          </div>
        </section>
      ) : null}

      {boot && file && !result && !legacyResult && !uploading ? (
        <p className="inline-note ingest-foot-note mono">
          target quantity {boot.config.quantity} · provider {boot.config.provider} · config{" "}
          {boot.config.config_version}
        </p>
      ) : null}
    </div>
  );
}
