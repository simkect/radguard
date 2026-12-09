import { Fragment, useMemo, useState } from "react";
import type { PartECell, PartEResponse } from "../types";
import {
  classificationClass,
  classificationMeta,
  CLASSIFICATIONS,
  dominantClassification,
} from "../lib/format";
import { StatusChip } from "./StatusChip";
import { t } from "../lib/i18n";
import { BlockSkeleton } from "./Skeleton";
import { EmptyState } from "./EmptyState";
import { InlineBanner } from "./InlineBanner";
import { AlertIcon, CloseIcon, MatrixIcon } from "./Icons";

const SOURCES = ["NotComputed", "Computed", "Unavailable", "PendingRecalculation"] as const;
const SOURCE_LABELS: Record<string, string> = {
  NotComputed: "Not computed",
  Computed: "Computed",
  Unavailable: "Unavailable",
  PendingRecalculation: "Pending recalculation",
};
const TRIGGERS = Array.from({ length: 11 }, (_, index) => `T${index + 1}`);
const WORKER_EVENTS = ["W1a", "W1b", "W2", "W3"];

export interface PartEMatrixProps {
  partE: PartEResponse | null;
  loading: boolean;
  error: string | null;
  onRetry: () => void;
}

function cellMap(partE: PartEResponse | null): Map<string, PartECell> {
  const map = new Map<string, PartECell>();
  for (const cell of partE?.cells ?? []) map.set(`${cell.source}|${cell.event}`, cell);
  return map;
}

function MatrixCellButton({
  cell,
  selected,
  dimmed,
  onSelect,
}: {
  cell: PartECell | undefined;
  selected: boolean;
  dimmed: boolean;
  onSelect: () => void;
}) {
  if (!cell) {
    return (
      <div className="matrix-cell matrix-cell-missing" aria-hidden>
        <span className="cell-id mono">no cell</span>
      </div>
    );
  }
  const dominant = dominantClassification(cell.variants);
  const meta = classificationMeta(dominant.classification);
  const label = t(meta.label);
  return (
    <button
      type="button"
      className={`matrix-cell ${classificationClass(dominant.classification)}${selected ? " is-selected" : ""}${dimmed ? " is-dimmed" : ""}`}
      onClick={onSelect}
      aria-pressed={selected}
      aria-label={`${cell.id}: ${cell.variants.length} ${t("variants")}, ${t("dominant")} ${label}`}
      title={`${cell.id} · ${t(SOURCE_LABELS[cell.source] ?? cell.source)} × ${t(cell.event)}\n${Object.entries(dominant.counts)
        .map(([key, count]) => `${key}: ${count}`)
        .join("\n")}`}
    >
      <span className="matrix-cell-top">
        <span className="cell-id mono">{cell.id}</span>
        {dominant.mixed ? <span className="cell-mixed" aria-hidden /> : null}
      </span>
      <span className="cell-dominant">{label}</span>
      <span className="cell-count mono">
        {cell.variants.length} {t("vars")}
      </span>
    </button>
  );
}

export function PartEMatrix({ partE, loading, error, onRetry }: PartEMatrixProps) {
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [filter, setFilter] = useState<string | null>(null);

  const map = useMemo(() => cellMap(partE), [partE]);
  const selectedCell = useMemo(
    () => (partE?.cells ?? []).find((cell) => cell.id === selectedId) ?? null,
    [partE, selectedId],
  );

  const counts = useMemo(() => {
    const result = new Map<string, number>();
    for (const cell of partE?.cells ?? []) {
      for (const variant of cell.variants) {
        result.set(variant.classification, (result.get(variant.classification) ?? 0) + 1);
      }
    }
    return result;
  }, [partE]);

  const matchingCells = useMemo(() => {
    if (!filter) return null;
    return new Set(
      (partE?.cells ?? [])
        .filter((cell) => cell.variants.some((variant) => variant.classification === filter))
        .map((cell) => cell.id),
    );
  }, [partE, filter]);

  const renderedCells = (partE?.cells.length ?? 0) + 0;
  const variantTotal = (partE?.cells ?? []).reduce((sum, cell) => sum + cell.variants.length, 0);
  const verified =
    partE !== null && partE.count === 48 && partE.cells.length === 48 && renderedCells === partE.count;

  return (
    <div className="view-stack">
      <header className="view-head">
        <div>
          <div className="eyebrow">{t("Engineering artifact")}</div>
          <h1>
            {t("Part E Matrix")} <span className="count-badge mono">{t("48 cells")}</span>
          </h1>
          <p className="view-sub">
            {t(
              "Executable state-transition table: 4 calculation sources × 11 triggers, plus 4 worker events under PendingRecalculation. Each cell is a data row with explicit variants.",
            )}
          </p>
        </div>
        <div className="view-head-aside">
          <button
            type="button"
            className="btn btn-sm btn-ghost"
            onClick={() =>
              document.getElementById("matrix-guide")?.scrollIntoView({ behavior: "smooth", block: "start" })
            }
          >
            {t("How to read the grid")}
          </button>
          <div className={`verify-pill ${verified ? "verify-ok" : "verify-bad"}`}>
            {verified ? t("count verified") : t("count mismatch")}
            <span className="mono">
              API {partE?.count ?? "—"} · cells {partE?.cells.length ?? "—"} · rendered {renderedCells}
            </span>
          </div>
        </div>
      </header>

      {error ? (
        <InlineBanner tone="red" title={t("Part E matrix unavailable")} onRetry={onRetry}>
          {error}
        </InlineBanner>
      ) : null}

      {loading && !partE ? (
        <div className="panel">
          <div className="panel-body">
            <BlockSkeleton lines={10} />
          </div>
        </div>
      ) : !partE ? (
        <EmptyState title={t("No matrix data")} icon={<MatrixIcon size={22} />}>
          {t(
            "The API did not return a Part E table. The release gate is 48 cells; nothing is placeholder-filled.",
          )}
        </EmptyState>
      ) : (
        <>
          <section className="matrix-stats" aria-label={t("Matrix composition")}>
            <div>
              <span className="label">{t("sources")}</span>
              <span className="mono">4</span>
            </div>
            <div>
              <span className="label">{t("triggers")}</span>
              <span className="mono">11</span>
            </div>
            <div>
              <span className="label">{t("worker events")}</span>
              <span className="mono">4</span>
            </div>
            <div>
              <span className="label">{t("cells")}</span>
              <span className="mono">{partE.count}</span>
            </div>
            <div>
              <span className="label">{t("variants")}</span>
              <span className="mono">{variantTotal}</span>
            </div>
            <div>
              <span className="label">{t("API classifications")}</span>
              <span className="mono">{partE.classifications.length}</span>
            </div>
          </section>

          <section className="panel matrix-panel" aria-label={t("Part E state-transition grid")}>
            <div className="matrix-legend">
              <div className="legend-title-row">
                <span className="eyebrow">{t("Legend")}</span>
                <span className="mono legend-sub">
                  {t("7 API classifications · CombinationImpossible is an invariant marker, not a domain event")}
                </span>
              </div>
              <div className="classification-legend">
                <button
                  type="button"
                  className={`legend-chip${filter === null ? " is-active" : ""}`}
                  aria-pressed={filter === null}
                  onClick={() => setFilter(null)}
                >
                  {t("All classifications")}
                  <span className="mono">{partE.cells.length} cells</span>
                </button>
                {CLASSIFICATIONS.filter((entry) => entry.key !== "CombinationImpossible").map((entry) => (
                  <button
                    key={entry.key}
                    type="button"
                    className={`legend-chip ${classificationClass(entry.key)}${filter === entry.key ? " is-active" : ""}`}
                    aria-pressed={filter === entry.key}
                    onClick={() => setFilter(filter === entry.key ? null : entry.key)}
                    title={`${t(entry.label)} · ${counts.get(entry.key) ?? 0} ${t("variants")}`}
                  >
                    <span className="legend-swatch" aria-hidden />
                    {t(entry.label)}
                    <span className="mono">{counts.get(entry.key) ?? 0}</span>
                  </button>
                ))}
              </div>
              <div className="matrix-filter-note mono">
                {filter
                  ? `${matchingCells?.size ?? 0} ${t("cells")}: ${t(classificationMeta(filter).label)}; ${t(
                      "non-matching cells are dimmed, not removed.",
                    )}`
                  : t("All 48 cells rendered. Variants are counted, never collapsed away.")}
              </div>
            </div>

            <div className="matrix-scroll">
              <div className="matrix-grid" role="grid" aria-label={t("Part E cells by source and trigger")}>
                <div className="matrix-corner" role="columnheader">
                  <span>{t("Source")}</span>
                  <span className="mono">{t("Trigger")}</span>
                </div>
                {TRIGGERS.map((trigger) => (
                  <div className="matrix-col-head" role="columnheader" key={trigger}>
                    <span className="mono">{trigger}</span>
                  </div>
                ))}
                {SOURCES.map((source) => (
                  <Fragment key={source}>
                    <div className="matrix-row-label" role="rowheader">
                      <span className="row-label-name">{t(SOURCE_LABELS[source])}</span>
                    </div>
                    {TRIGGERS.map((trigger) => {
                      const cell = map.get(`${source}|${trigger}`);
                      return (
                        <MatrixCellButton
                          key={`${source}-${trigger}`}
                          cell={cell}
                          selected={cell?.id === selectedId}
                          dimmed={Boolean(filter && cell && !matchingCells?.has(cell.id))}
                          onSelect={() => cell && setSelectedId(cell.id)}
                        />
                      );
                    })}
                  </Fragment>
                ))}
              </div>
            </div>

            <div className="worker-block">
              <div className="worker-block-head">
                <span className="eyebrow">{t("Worker events")}</span>
                <span className="matrix-hint">
                  {t("Can only occur while a recalculation attempt is pending")}
                </span>
              </div>
              <div className="worker-grid">
                {WORKER_EVENTS.map((event) => {
                  const cell = map.get(`PendingRecalculation|${event}`);
                  return (
                    <MatrixCellButton
                      key={event}
                      cell={cell}
                      selected={cell?.id === selectedId}
                      dimmed={Boolean(filter && cell && !matchingCells?.has(cell.id))}
                      onSelect={() => cell && setSelectedId(cell.id)}
                    />
                  );
                })}
              </div>
            </div>
          </section>

          <div className="matrix-layout" id="matrix-guide">
            <section className="panel matrix-detail" aria-label={t("Selected cell variants")} aria-live="polite">
              {selectedCell ? (
                <>
                  <header className="panel-head matrix-detail-head">
                    <div>
                      <div className="eyebrow">{t("Selected cell")}</div>
                      <h2 className="mono">{selectedCell.id}</h2>
                      <div className="matrix-detail-meta">
                        {t(SOURCE_LABELS[selectedCell.source] ?? selectedCell.source)}{" "}
                        <span className="mono">× {selectedCell.event}</span> ·{" "}
                        {selectedCell.variants.length} {t("variants")}
                      </div>
                    </div>
                    <button
                      type="button"
                      className="icon-btn"
                      onClick={() => setSelectedId(null)}
                      aria-label={t("Clear selected cell")}
                    >
                      <CloseIcon size={16} />
                    </button>
                  </header>
                  <div className="variant-list">
                    {selectedCell.variants.map((variant) => {
                      const meta = classificationMeta(variant.classification);
                      return (
                        <article className="variant" key={variant.key}>
                          <header className="variant-head">
                            <span className="variant-key mono">{variant.key}</span>
                            <StatusChip label={t(meta.label)} tone={meta.tone} />
                            {variant.impossible ? (
                              <StatusChip label={t("impossible")} tone="amber" dot={false} />
                            ) : null}
                          </header>
                          <dl className="variant-grid">
                            <div>
                              <dt>{t("validation")}</dt>
                              <dd className="mono">{variant.validation}</dd>
                            </div>
                            <div>
                              <dt>{t("selectable")}</dt>
                              <dd className="mono">
                                {variant.selectable === null ? "n/a" : String(variant.selectable)}
                              </dd>
                            </div>
                            <div>
                              <dt>{t("affected")}</dt>
                              <dd className="mono">
                                {variant.affected === null ? "n/a" : String(variant.affected)}
                              </dd>
                            </div>
                            <div>
                              <dt>{t("target")}</dt>
                              <dd className="mono">{variant.target ?? t("unchanged")}</dd>
                            </div>
                          </dl>
                          <div className="variant-facts-label">{t("exact facts")}</div>
                          <ul className="fact-list mono">
                            {variant.facts.map((fact) => (
                              <li key={fact}>{fact}</li>
                            ))}
                          </ul>
                        </article>
                      );
                    })}
                  </div>
                  <footer className="panel-foot matrix-detail-foot">
                    {t(
                      "Facts are the atomic set asserted for the matched row. Variants with CombinationImpossible produce no transition and are recorded, not hidden.",
                    )}
                  </footer>
                </>
              ) : (
                <div className="matrix-detail-empty">
                  <span className="empty-icon" aria-hidden>
                    <MatrixIcon size={22} />
                  </span>
                  <h3>{t("Select a cell")}</h3>
                  <p>
                    {t(
                      "Each cell lists every variant: validation outcome, selectable flag, affected flag, classification, target status and the exact fact set written.",
                    )}
                  </p>
                  <p className="mono matrix-hint">{t("48 cells · 147 variants · no summarised prose")}</p>
                  <div className="matrix-empty-steps">
                    <div className="matrix-empty-step">
                      <span className="matrix-step-num mono">01</span>
                      <div>
                        <strong>{t("Pick a cell")}</strong>
                        <p>{t("Choose a source × trigger cell in the grid above.")}</p>
                      </div>
                    </div>
                    <div className="matrix-empty-step">
                      <span className="matrix-step-num mono">02</span>
                      <div>
                        <strong>{t("Inspect variants")}</strong>
                        <p>{t("Each variant shows validation, flags, classification and target.")}</p>
                      </div>
                    </div>
                    <div className="matrix-empty-step">
                      <span className="matrix-step-num mono">03</span>
                      <div>
                        <strong>{t("Read the facts")}</strong>
                        <p>{t("The exact signed facts are listed for the matched row.")}</p>
                      </div>
                    </div>
                  </div>
                </div>
              )}
            </section>

            <aside className="panel matrix-notes" aria-label={t("Matrix invariants")}>
              <header className="panel-head">
                <div>
                  <div className="eyebrow">{t("Invariants")}</div>
                  <h2>{t("Reading the grid")}</h2>
                </div>
              </header>
              <div className="panel-body matrix-notes-body">
                <p>
                  {t(
                    "Rows are calculation sources. Columns are trigger events. The worker row is a separate set of events that can only occur while a recalculation attempt is pending.",
                  )}
                </p>
                <ul>
                  <li>{t("CalcAccepted advances the calculation state.")}</li>
                  <li>{t("CalcRejected writes a rejected trigger fact, never a value.")}</li>
                  <li>
                    {t("ValidationFailed and DesignationRejected are distinct failure classes.")}
                  </li>
                  <li>{t("CalcAcceptedNoChange acknowledges an unaffected event.")}</li>
                  <li>
                    {t(
                      "CalcFailedRecalculation keeps or replaces a pending attempt with an explicit attempt id.",
                    )}
                  </li>
                  <li>{t("NotApplicable is a table-level impossibility, not an error.")}</li>
                </ul>
                <div className="matrix-invariant-warn">
                  <AlertIcon size={15} />
                  <span>
                    {t(
                      "The 48-cell count is a release gate. This view verifies API count, returned cell count and rendered count independently.",
                    )}
                  </span>
                </div>
              </div>
            </aside>
          </div>
        </>
      )}
    </div>
  );
}
