import { t } from "../lib/i18n";
import { useId } from "react";
import type { Lineage } from "../types";
import { shortId } from "../lib/format";

interface PositionedNode {
  id: string;
  x: number;
  y: number;
  level: number;
}

const NODE_W = 146;
const NODE_H = 42;
const COL_GAP = 178;
const ROW_GAP = 58;
const PAD_X = 16;
const PAD_Y = 18;

function layoutLineage(lineage: Lineage): {
  nodes: PositionedNode[];
  width: number;
  height: number;
} {
  const nodeIds = new Set<string>(lineage.readings);
  for (const [from, to] of [...lineage.edges, ...lineage.historical_edges]) {
    nodeIds.add(from);
    nodeIds.add(to);
  }
  const ids = Array.from(nodeIds);
  const level = new Map<string, number>(ids.map((id) => [id, 0]));
  for (let pass = 0; pass < ids.length; pass += 1) {
    let changed = false;
    for (const [from, to] of [...lineage.edges, ...lineage.historical_edges]) {
      const next = (level.get(to) ?? 0) + 1;
      if ((level.get(from) ?? 0) < next && next <= ids.length) {
        level.set(from, next);
        changed = true;
      }
    }
    if (!changed) break;
  }

  const maxLevel = Math.max(0, ...Array.from(level.values()));
  const byLevel = new Map<number, string[]>();
  for (const id of ids) {
    const value = level.get(id) ?? 0;
    const bucket = byLevel.get(value) ?? [];
    bucket.push(id);
    byLevel.set(value, bucket);
  }
  for (const bucket of byLevel.values()) {
    bucket.sort((a, b) => a.localeCompare(b));
  }
  const tallest = Math.max(1, ...Array.from(byLevel.values(), (bucket) => bucket.length));
  const width = Math.max(360, (maxLevel + 1) * COL_GAP + NODE_W + PAD_X * 2 - (COL_GAP - NODE_W));
  const height = Math.max(118, tallest * ROW_GAP + PAD_Y * 2);

  const nodes: PositionedNode[] = [];
  for (const [nodeLevel, bucket] of byLevel.entries()) {
    const x = PAD_X + (maxLevel - nodeLevel) * COL_GAP;
    const offset = (height - bucket.length * ROW_GAP) / 2;
    bucket.forEach((id, index) => {
      nodes.push({
        id,
        x,
        y: offset + index * ROW_GAP + (ROW_GAP - NODE_H) / 2,
        level: nodeLevel,
      });
    });
  }
  return { nodes, width, height };
}

export interface LineageGraphProps {
  lineage: Lineage;
  activeReadingId: string | null;
  activeValue: string | null;
  activeUnit: string;
}

export function LineageGraph({
  lineage,
  activeReadingId,
  activeValue,
  activeUnit,
}: LineageGraphProps) {
  const markerId = `arrow-${useId().replace(/[:]/g, "")}`;
  const { nodes, width, height } = layoutLineage(lineage);
  const positions = new Map(nodes.map((node) => [node.id, node]));
  const currentEdges = lineage.edges.filter(([from, to]) => positions.has(from) && positions.has(to));
  const historicalEdges = lineage.historical_edges.filter(
    ([from, to]) =>
      positions.has(from) &&
      positions.has(to) &&
      !currentEdges.some(([f, t]) => f === from && t === to),
  );

  return (
    <div className="lineage-graph">
      <div className="lineage-head">
        <div className="lineage-head-main">
          <span className="graph-label">{t("Current graph")}</span>
          <span className="mono lineage-id" title={lineage.id}>
            {shortId(lineage.id)}
          </span>
        </div>
        <span className={`lineage-state${lineage.quarantine ? " is-bad" : ""}`}>
          {lineage.quarantine ? t("Quarantined") : t("Active")}
        </span>
      </div>

      {nodes.length <= 1 && currentEdges.length === 0 && historicalEdges.length === 0 ? (
        <div className="lineage-single">
          <div className="lineage-single-main">
            <span className="label">{t("Active reading")}</span>
            <span className="lineage-single-id mono">
              {shortId(activeReadingId ?? nodes[0]?.id ?? "")}
            </span>
            <span className="lineage-single-dose mono">
              {activeValue ?? t("unavailable")} {activeUnit}
            </span>
          </div>
          <span className="lineage-single-note">
            {t("Single reading — no predecessor links.")}
          </span>
        </div>
      ) : (
        <>
          <div className="lineage-canvas">
            <svg
              viewBox={`0 0 ${width} ${height}`}
              width="100%"
              height={height}
              role="img"
              aria-label={t("Lineage {id}: {current} current edges and {historical} historical edges.", { id: lineage.id, current: currentEdges.length, historical: historicalEdges.length })}
            >
              <defs>
                <marker
                  id={markerId}
                  viewBox="0 0 10 10"
                  refX="9"
                  refY="5"
                  markerWidth="6"
                  markerHeight="6"
                  orient="auto-start-reverse"
                >
                  <path d="M 0 0 L 10 5 L 0 10 z" fill="var(--teal, #1F9E8F)" />
                </marker>
              </defs>

              {historicalEdges.map(([from, to]) => {
                const a = positions.get(from);
                const b = positions.get(to);
                if (!a || !b) return null;
                return (
                  <path
                    key={`h-${from}-${to}`}
                    d={`M ${a.x + NODE_W} ${a.y + NODE_H / 2} H ${b.x - 8}`}
                    className="edge edge-historical"
                  />
                );
              })}

              {currentEdges.map(([from, to]) => {
                const a = positions.get(from);
                const b = positions.get(to);
                if (!a || !b) return null;
                return (
                  <line
                    key={`c-${from}-${to}`}
                    x1={a.x + NODE_W}
                    y1={a.y + NODE_H / 2}
                    x2={b.x - 9}
                    y2={b.y + NODE_H / 2}
                    className="edge edge-current"
                    markerEnd={`url(#${markerId})`}
                  />
                );
              })}

              {nodes.map((node) => {
                const isActive = node.id === activeReadingId;
                const isQuarantined = lineage.quarantine;
                return (
                  <g key={node.id} className={`graph-node${isActive ? " is-active" : ""}`}>
                    <title>
                      {node.id}
                      {isActive ? " · active reading" : ""}
                      {isQuarantined ? ` · ${t("lineage quarantined")}` : ""}
                    </title>
                    <rect
                      x={node.x}
                      y={node.y}
                      width={NODE_W}
                      height={NODE_H}
                      rx="8"
                      className={`node-box${isActive ? " node-active" : ""}${isQuarantined ? " node-quarantined" : ""}`}
                    />
                    <text x={node.x + 10} y={node.y + 17} className="node-id">
                      {shortId(node.id)}
                    </text>
                    <text x={node.x + 10} y={node.y + 32} className="node-sub">
                      {isActive
                        ? `${t("active")} · ${activeValue ?? t("unavailable")} ${activeUnit}`
                        : node.level === 0
                          ? t("predecessor")
                          : t("superseded")}
                    </text>
                  </g>
                );
              })}
            </svg>
          </div>

          <div className="lineage-legend">
            <span className="legend-item">
              <svg width="26" height="8" aria-hidden>
                <line x1="1" y1="4" x2="25" y2="4" className="edge-current" markerEnd={`url(#${markerId})`} />
              </svg>
              {t("current edge")}
            </span>
            <span className="legend-item">
              <svg width="26" height="8" aria-hidden>
                <line x1="1" y1="4" x2="25" y2="4" className="edge-historical" />
              </svg>
              {t("historical edge")}
            </span>
            <span className="legend-item legend-note">
              <span className="mono">A → B</span> {t("means A supersedes B")}
            </span>
          </div>
        </>
      )}

      <dl className="lineage-facts">
        <div className="lineage-fact">
          <dt>{t("semantics")}</dt>
          <dd className="mono">{t(lineage.semantics)}</dd>
        </div>
        <div className="lineage-fact">
          <dt>{t("reconstruction")}</dt>
          <dd className="mono">{t("version")} {lineage.reconstruction_version}</dd>
        </div>
        <div className="lineage-fact">
          <dt>{t("ordering choice")}</dt>
          <dd>{lineage.ordering_choice ?? t("none recorded")}</dd>
        </div>
        {lineage.quarantine ? (
          <div className="lineage-fact lineage-fact-warn">
            <dt>{t("quarantine reason")}</dt>
            <dd>{t(lineage.quarantine_reason ?? "flagged")}</dd>
          </div>
        ) : null}
      </dl>
    </div>
  );
}
