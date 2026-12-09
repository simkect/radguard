import { useEffect, useMemo, useState } from "react";
import type { AnchorRecord, AuditResponse, AuditVerify, InclusionProof, Role } from "../types";
import { api } from "../lib/api";
import {
  factLabel,
  formatDateTime,
  hashPrefix,
  shortId,
  truncateMiddle,
} from "../lib/format";
import { canReadAudit } from "../lib/format";
import { useDialog } from "../lib/useDialog";
import { BlockSkeleton } from "./Skeleton";
import { EmptyState } from "./EmptyState";
import { InlineBanner } from "./InlineBanner";
import { StatusChip } from "./StatusChip";
import { t } from "../lib/i18n";
import {
  AlertIcon,
  CheckIcon,
  CloseIcon,
  FingerprintIcon,
  LinkIcon,
  RefreshIcon,
  SearchIcon,
  ShieldIcon,
} from "./Icons";

export type AuditStatus = "ok" | "forbidden" | "unavailable" | "loading";

export interface AuditViewProps {
  role: Role;
  audit: AuditResponse | null;
  status: AuditStatus;
  error: string | null;
  focusSeq: number | null;
  onRefresh: () => Promise<void>;
  onOpenScope: (key: string) => void;
  notify: (tone: "teal" | "amber" | "red" | "neutral", title: string, detail?: string) => void;
}

function seqFromError(message: string): number | null {
  const match = /seq (\d+)/.exec(message);
  return match ? Number(match[1]) : null;
}

export function AuditView({
  role,
  audit,
  status,
  error,
  focusSeq,
  onRefresh,
  onOpenScope,
  notify,
}: AuditViewProps) {
  const [query, setQuery] = useState("");
  const [typeFilter, setTypeFilter] = useState("all");
  const [scopeFilter, setScopeFilter] = useState("all");
  const [selectedSeq, setSelectedSeq] = useState<number | null>(null);
  const [verify, setVerify] = useState<AuditVerify | null>(null);
  const [verifyError, setVerifyError] = useState<string | null>(null);
  const [verifying, setVerifying] = useState(false);
  const [anchoring, setAnchoring] = useState(false);
  const [lastAnchor, setLastAnchor] = useState<AnchorRecord | null>(null);
  const [proof, setProof] = useState<InclusionProof | null>(null);
  const [proofError, setProofError] = useState<string | null>(null);
  const [proofLoading, setProofLoading] = useState(false);
  const detailRef = useDialog(selectedSeq !== null, () => setSelectedSeq(null));

  useEffect(() => {
    if (focusSeq !== null) setSelectedSeq(focusSeq);
  }, [focusSeq]);

  useEffect(() => {
    setProof(null);
    setProofError(null);
  }, [selectedSeq]);

  const facts = audit?.facts ?? [];

  const types = useMemo(() => {
    const set = new Set(facts.map((fact) => fact.type));
    return Array.from(set).sort();
  }, [facts]);

  const scopes = useMemo(() => {
    const set = new Set(facts.map((fact) => fact.scope));
    return Array.from(set).sort();
  }, [facts]);

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return facts.filter((fact) => {
      if (typeFilter !== "all" && fact.type !== typeFilter) return false;
      if (scopeFilter !== "all" && fact.scope !== scopeFilter) return false;
      if (!needle) return true;
      return [fact.type, fact.scope, fact.actor, fact.hash, fact.prev_hash, JSON.stringify(fact.payload)]
        .join(" ")
        .toLowerCase()
        .includes(needle);
    });
  }, [facts, query, typeFilter, scopeFilter]);

  const breakSeqs = useMemo(() => {
    const breaks = new Set<number>();
    for (let index = 0; index < facts.length; index += 1) {
      const fact = facts[index];
      if (index === 0) {
        if (fact.prev_hash !== "0".repeat(64)) breaks.add(fact.seq);
        continue;
      }
      if (fact.prev_hash !== facts[index - 1].hash) breaks.add(fact.seq);
    }
    for (const message of verify?.errors ?? []) {
      const seq = seqFromError(message);
      if (seq !== null) breaks.add(seq);
    }
    return breaks;
  }, [facts, verify]);

  const selected = selectedSeq !== null ? facts.find((fact) => fact.seq === selectedSeq) ?? null : null;

  const runVerify = async () => {
    setVerifying(true);
    setVerifyError(null);
    try {
      const result = await api.get<AuditVerify>("/api/v1/audit/verify");
      setVerify(result);
      notify(
        result.ok ? "teal" : "red",
        result.ok ? t("Audit chain verified") : t("Audit chain verification failed"),
        result.ok ? `${result.facts} ${t("facts")} · ${result.anchors} ${t("anchors")}` : result.errors.join("; "),
      );
    } catch (caught) {
      setVerifyError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setVerifying(false);
    }
  };

  const anchorNow = async () => {
    setAnchoring(true);
    setVerifyError(null);
    try {
      const result = await api.post<{ anchor: AnchorRecord | null }>("/api/v1/audit/anchor");
      setLastAnchor(result.anchor);
      if (result.anchor) {
        notify(
          "teal",
          t("Merkle anchor committed"),
          `#${result.anchor.id} · ${t("seqs")} ${result.anchor.first_seq}–${result.anchor.last_seq} · ${result.anchor.count} ${t("leaves")}`,
        );
      } else {
        notify("neutral", t("Nothing to anchor"), t("All facts are already covered by the latest anchor."));
      }
      await onRefresh();
    } catch (caught) {
      setVerifyError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setAnchoring(false);
    }
  };

  const loadProof = async () => {
    if (!selected) return;
    setProofLoading(true);
    setProofError(null);
    try {
      const result = await api.get<InclusionProof>(`/api/v1/audit/${selected.seq}/proof`);
      setProof(result);
    } catch (caught) {
      setProof(null);
      setProofError(caught instanceof Error ? caught.message : String(caught));
    } finally {
      setProofLoading(false);
    }
  };

  const canRead = canReadAudit(role);

  return (
    <div className="view-stack">
      <header className="view-head">
        <div>
          <div className="eyebrow">{t("Append-only ledger")}</div>
          <h1>{t("Audit Trail")}</h1>
          <p className="view-sub">
            {t(
              "Hash-chained, Ed25519-signed facts with Merkle anchors and independent inclusion proofs. Chain breaks are marked, never smoothed over.",
            )}
          </p>
        </div>
        <div className="view-head-aside audit-actions">
          <button
            type="button"
            className="btn btn-ghost"
            onClick={() => void runVerify()}
            disabled={!audit || verifying}
          >
            <ShieldIcon size={15} /> {verifying ? t("Verifying…") : t("Verify chain")}
          </button>
          <button
            type="button"
            className="btn btn-primary"
            onClick={() => void anchorNow()}
            disabled={!audit || anchoring || !canRead}
            title={!canRead ? t("Requires audit read authority") : t("Anchor all facts since the last anchor")}
          >
            <AnchorIcon size={15} /> {anchoring ? t("Anchoring…") : t("Anchor now")}
          </button>
        </div>
      </header>

      {status === "forbidden" ? (
        <InlineBanner
          tone="amber"
          title={t("Audit read denied for this role")}
          onRetry={() => void onRefresh()}
        >
          {error ? `${error}. ` : ""}
          {t(
            "Policy allows RSO, auditor and admin to read audit, but this session cannot satisfy the step-up rule. Switch to an RSO or admin session.",
          )}
        </InlineBanner>
      ) : null}

      {status !== "forbidden" && error ? (
        <InlineBanner tone="red" title={t("Audit unavailable")} onRetry={() => void onRefresh()}>
          {error}
        </InlineBanner>
      ) : null}

      {verifyError ? (
        <InlineBanner tone="red" title={t("Audit operation failed")} onDismiss={() => setVerifyError(null)}>
          {verifyError}
        </InlineBanner>
      ) : null}

      {verify ? (
        <section className={`verify-card ${verify.ok ? "verify-card-ok" : "verify-card-bad"}`} aria-label={t("Chain verification result")}>
          <header>
            <div className="verify-title">
              <span className="verify-icon" aria-hidden>
                {verify.ok ? <CheckIcon size={16} /> : <AlertIcon size={16} />}
              </span>
              <strong>{verify.ok ? t("Chain verified") : t("Chain verification failed")}</strong>
            </div>
            <span className="mono verify-count">{t("{n} errors", { n: verify.errors.length })}</span>
          </header>
          <dl className="verify-grid">
            <div>
              <dt>{t("facts")}</dt>
              <dd className="mono">{verify.facts}</dd>
            </div>
            <div>
              <dt>{t("anchors")}</dt>
              <dd className="mono">{verify.anchors}</dd>
            </div>
            <div>
              <dt>{t("last anchored")}</dt>
              <dd className="mono">#{verify.last_anchored_seq}</dd>
            </div>
            <div>
              <dt>{t("head")}</dt>
              <dd className="mono">{hashPrefix(verify.head, 20)}</dd>
            </div>
          </dl>
          <div className="verify-key">
            <span className="label">{t("Ed25519 public key")}</span>
            <code className="mono">{verify.public_key}</code>
          </div>
          {lastAnchor ? (
            <div className="verify-key">
              <span className="label">{t("Latest anchor signature")}</span>
              <code className="mono">{lastAnchor.signature}</code>
            </div>
          ) : null}
          {verify.errors.length > 0 ? (
            <ul className="verify-errors mono" role="alert">
              {verify.errors.map((message) => (
                <li key={message}>{message}</li>
              ))}
            </ul>
          ) : null}
        </section>
      ) : null}

      <section className="panel audit-panel" aria-label={t("Audit facts")}>
        <header className="panel-head audit-head">
          <div>
            <div className="eyebrow">{t("Chain")}</div>
            <h2>
              {t("Signed facts")} <span className="count-badge mono">{facts.length}</span>
            </h2>
            <div className="audit-meta mono">
              {t("anchored through")} #{audit?.anchor.last_anchored_seq ?? "—"} · {audit?.anchor.anchors ?? "—"}{" "}
              {t("anchors")} · {t("head")} {hashPrefix(audit?.anchor.head, 16)}
            </div>
          </div>
          <div className="audit-tools">
            <label className="search-field">
              <SearchIcon size={15} />
              <span className="sr-only">{t("Search audit facts")}</span>
              <input
                type="search"
                value={query}
                placeholder={t("Type, scope, actor, hash…")}
                onChange={(event) => setQuery(event.target.value)}
              />
            </label>
            <label className="field audit-filter-field">
              <span className="sr-only">{t("Filter by fact type")}</span>
              <select value={typeFilter} onChange={(event) => setTypeFilter(event.target.value)}>
                <option value="all">{t("All types")}</option>
                {types.map((type) => (
                  <option key={type} value={type}>
                    {type}
                  </option>
                ))}
              </select>
            </label>
            <label className="field audit-filter-field">
              <span className="sr-only">{t("Filter by scope")}</span>
              <select value={scopeFilter} onChange={(event) => setScopeFilter(event.target.value)}>
                <option value="all">{t("All scopes")}</option>
                {scopes.map((scope) => (
                  <option key={scope} value={scope}>
                    {truncateMiddle(scope, 46)}
                  </option>
                ))}
              </select>
            </label>
            <button type="button" className="icon-btn" onClick={() => void onRefresh()} aria-label={t("Refresh audit facts")}>
              <RefreshIcon size={15} />
            </button>
          </div>
        </header>

        {breakSeqs.size > 0 ? (
          <div className="chain-break-banner" role="alert">
            <AlertIcon size={16} />
            <span>
              {t(
                "Chain break markers present at seq {seqs}. Verify the chain and compare the public key before trusting any fact.",
                {
                  seqs: Array.from(breakSeqs).slice(0, 8).join(", ") + (breakSeqs.size > 8 ? "…" : ""),
                },
              )}
            </span>
          </div>
        ) : null}

        {status === "loading" && !audit ? (
          <BlockSkeleton lines={10} />
        ) : !audit ? (
          <EmptyState title={t("No audit response")}>
            {status === "forbidden"
              ? t("This role cannot read the audit chain. Switch to an RSO or admin session.")
              : t("The audit endpoint did not return facts.")}
          </EmptyState>
        ) : filtered.length === 0 ? (
          <EmptyState title={t("No facts match these filters")}>
            {t("The full chain is intact; only the displayed subset is empty.")}
          </EmptyState>
        ) : (
          <div className="table-scroll audit-scroll">
            <table className="data-table audit-table">
              <caption className="sr-only">{t("Signed audit facts with chain hashes")}</caption>
              <thead>
                <tr>
                  <th scope="col">{t("Seq")}</th>
                  <th scope="col">{t("Type")}</th>
                  <th scope="col">{t("Scope")}</th>
                  <th scope="col">{t("Actor")}</th>
                  <th scope="col">{t("Time")}</th>
                  <th scope="col">Hash</th>
                  <th scope="col">{t("Prev")}</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((fact) => {
                  const broken = breakSeqs.has(fact.seq);
                  return (
                    <tr
                      key={fact.seq}
                      className={`audit-row${broken ? " row-broken" : ""}${selectedSeq === fact.seq ? " is-selected" : ""}`}
                      tabIndex={0}
                      role="button"
                      aria-label={t(broken ? "Audit fact {seq} {type}, chain break, open detail" : "Audit fact {seq} {type}, open detail", { seq: fact.seq, type: fact.type })}
                      onClick={() => setSelectedSeq(fact.seq)}
                      onKeyDown={(event) => {
                        if (event.key === "Enter" || event.key === " ") {
                          event.preventDefault();
                          setSelectedSeq(fact.seq);
                        }
                      }}
                    >
                      <td className="mono seq-cell">
                        {broken ? <span className="break-marker" title={t("chain break here")} /> : null}
                        {fact.seq}
                      </td>
                      <td>
                        <span className="fact-type mono">{factLabel(fact.type)}</span>
                      </td>
                      <td>
                        <span className="scope-link-cell" title={fact.scope}>
                          {truncateMiddle(fact.scope, 34)}
                        </span>
                      </td>
                      <td className="mono">{shortId(fact.actor)}</td>
                      <td className="mono time-cell">{formatDateTime(fact.at)}</td>
                      <td className="mono hash-cell">{hashPrefix(fact.hash, 12)}</td>
                      <td className="mono hash-cell prev-hash">{hashPrefix(fact.prev_hash, 12)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        <footer className="panel-foot audit-foot">
          <span>
            {t("{n} of {m} facts shown. Facts are never edited or deleted; an anchor makes truncation detectable.", {
              n: filtered.length,
              m: facts.length,
            })}
          </span>
          <span className="mono">{t("hash prefix · full hash in detail")}</span>
        </footer>
      </section>

      {selected ? (
        <div className="audit-detail-backdrop" onMouseDown={(event) => event.target === event.currentTarget && setSelectedSeq(null)}>
          <aside
            className="audit-detail"
            role="dialog"
            aria-modal="true"
            aria-labelledby="audit-detail-title"
            tabIndex={-1}
            ref={detailRef}
          >
            <header className="fact-head">
              <div className="fact-head-main">
                <div className="fact-eyebrow">
                  <span className="eyebrow">{t("Audit fact")}</span>
                  <StatusChip label={`seq ${selected.seq}`} tone="neutral" mono />
                  <StatusChip
                    label={selected.type.includes("rejected") ? t("rejected") : t("recorded")}
                    tone={selected.type.includes("rejected") ? "amber" : "teal"}
                  />
                </div>
                <h2 id="audit-detail-title" className="fact-type-title mono">
                  {selected.type}
                </h2>
                <p className="fact-sub">
                  {formatDateTime(selected.at)}
                  <span className="meta-sep">·</span>
                  {t("actor")} <span className="mono">{selected.actor}</span>
                </p>
              </div>
              <button
                type="button"
                className="icon-btn"
                onClick={() => setSelectedSeq(null)}
                aria-label={t("Close fact detail")}
              >
                <CloseIcon size={18} />
              </button>
            </header>

            <div className="fact-body">
              <dl className="fact-meta">
                <div className="fact-meta-row fact-meta-wide">
                  <dt>{t("Scope")}</dt>
                  <dd>
                    <button
                      type="button"
                      className="text-link mono"
                      onClick={() => onOpenScope(selected.scope)}
                    >
                      {selected.scope}
                    </button>
                  </dd>
                </div>
                <div className="fact-meta-row">
                  <dt>{t("Actor")}</dt>
                  <dd className="mono">{selected.actor}</dd>
                </div>
                <div className="fact-meta-row">
                  <dt>{t("Recorded")}</dt>
                  <dd>{formatDateTime(selected.at)}</dd>
                </div>
                <div className="fact-meta-row fact-meta-wide">
                  <dt>Hash</dt>
                  <dd className="mono fact-hash">{selected.hash}</dd>
                </div>
                <div className="fact-meta-row fact-meta-wide">
                  <dt>{t("Previous hash")}</dt>
                  <dd className="mono fact-hash fact-hash-muted">{selected.prev_hash}</dd>
                </div>
              </dl>

              <section className="fact-section">
                <div className="fact-section-head">
                  <div className="fact-section-title">
                    <h3>{t("Payload")}</h3>
                    <span className="fact-section-meta mono">
                      {Object.keys(selected.payload).length} {t("fields")}
                    </span>
                  </div>
                  <FingerprintIcon size={16} />
                </div>
                <pre className="payload-json">{JSON.stringify(selected.payload, null, 2)}</pre>
              </section>

              <section className="fact-section">
                <div className="fact-section-head">
                  <div className="fact-section-title">
                    <h3>{t("Inclusion proof")}</h3>
                    <span className="fact-section-meta">{t("Merkle path to the anchored root")}</span>
                  </div>
                  <button
                    type="button"
                    className="btn btn-sm btn-ghost"
                    onClick={() => void loadProof()}
                    disabled={proofLoading}
                  >
                    <LinkIcon size={14} /> {proofLoading ? t("Loading…") : t("Get proof")}
                  </button>
                </div>
                {proofError ? (
                  <InlineBanner tone="amber" title={t("Inclusion proof unavailable")} onDismiss={() => setProofError(null)}>
                    {proofError}. {t("Facts after the last anchor have no proof until anchored.")}
                  </InlineBanner>
                ) : proof ? (
                  <div className="proof-card">
                    <div className="proof-top">
                      <StatusChip
                        label={proof.valid ? t("Proof valid") : t("Proof invalid")}
                        tone={proof.valid ? "teal" : "red"}
                      />
                      <span className="mono proof-anchor">{t("anchor")} #{proof.anchor_id}</span>
                    </div>
                    <dl className="mini-dl">
                      <div>
                        <dt>{t("root")}</dt>
                        <dd className="mono fact-hash">{proof.root}</dd>
                      </div>
                      <div>
                        <dt>{t("leaf")}</dt>
                        <dd className="mono fact-hash">{proof.leaf ?? t("unavailable")}</dd>
                      </div>
                      <div>
                        <dt>{t("steps")}</dt>
                        <dd className="mono">{proof.proof.length}</dd>
                      </div>
                    </dl>
                    <ol className="proof-steps mono">
                      {proof.proof.map((step, index) => (
                        <li key={`${step.hash}-${index}`}>
                          <span className="proof-position">{step.position}</span>
                          {step.hash}
                        </li>
                      ))}
                    </ol>
                  </div>
                ) : (
                  <div className="proof-empty">
                    <LinkIcon size={18} />
                    <div>
                      <strong>{t("No proof requested yet")}</strong>
                      <p>
                        {t("Facts are verified against the Merkle root of their anchor. Generate a proof to inspect the path for this fact.")}
                      </p>
                    </div>
                  </div>
                )}
              </section>
            </div>
          </aside>
        </div>
      ) : null}
    </div>
  );
}

// AnchorIcon lives here to keep the audit view self-contained; it is a small
// inline SVG (no icon package, no emoji).
function AnchorIcon({ size = 16 }: { size?: number }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" aria-hidden>
      <circle cx="12" cy="5.5" r="2.5" />
      <path d="M12 8v12M6.5 20h11M5 13H3.5a8.5 8.5 0 0 0 17 0H19" />
    </svg>
  );
}
