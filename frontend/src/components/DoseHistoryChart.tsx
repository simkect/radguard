import { t } from "../lib/i18n";
import { formatDoseValue } from "../lib/format";

export type DoseChartType = "bar" | "line" | "area";

export interface DoseHistoryPoint {
  year: string;
  external: number | null;
  internal: number | null;
  externalKey?: string;
  internalKey?: string;
}

export interface DoseHistoryChartProps {
  data: DoseHistoryPoint[];
  limit: number;
  unit: string;
  selectedYear: string;
  chartType: DoseChartType;
  onOpenScope: (key: string) => void;
}

interface ChartPoint {
  x: number;
  y: number;
  value: number;
  index: number;
}

export function DoseHistoryChart({
  data,
  limit,
  unit,
  selectedYear,
  chartType,
  onOpenScope,
}: DoseHistoryChartProps) {
  if (data.length === 0) {
    return <p className="unavailable-text">{t("No dose history is available for this person.")}</p>;
  }

  const width = 920;
  const height = 290;
  const left = 52;
  const right = 18;
  const top = 22;
  const bottom = 42;
  const plotW = width - left - right;
  const plotH = height - top - bottom;
  const values = data.flatMap((point) =>
    [point.external, point.internal].filter((value): value is number => value !== null),
  );
  const observedMax = Math.max(...values, 0.1);
  const rawMax = Math.max(1, observedMax * 1.25);
  const step = rawMax <= 2 ? 0.5 : rawMax <= 5 ? 1 : rawMax <= 20 ? 5 : 10;
  const maxValue = Math.ceil(rawMax / step) * step;
  const limitInScale = limit <= maxValue + 0.001;
  const groupW = plotW / data.length;
  const barW = Math.max(5, Math.min(14, groupW * 0.27));
  const baseline = top + plotH;
  const y = (value: number) => baseline - (value / maxValue) * plotH;
  const xCenter = (index: number) => left + index * groupW + groupW / 2;
  const ticks: number[] = [];
  for (let tick = 0; tick <= maxValue + 0.0001; tick += step) ticks.push(tick);
  if (limitInScale && !ticks.some((tick) => Math.abs(tick - limit) < 0.001)) ticks.push(limit);
  ticks.sort((a, b) => a - b);

  const hasInternal = data.some((point) => point.internal !== null);
  const openScope = (key: string | undefined) => {
    if (key) onOpenScope(key);
  };

  const buildSegments = (key: "external" | "internal"): ChartPoint[][] => {
    const segments: ChartPoint[][] = [];
    let current: ChartPoint[] = [];
    data.forEach((point, index) => {
      const value = point[key];
      if (value === null) {
        if (current.length > 0) segments.push(current);
        current = [];
        return;
      }
      current.push({ x: xCenter(index), y: y(value), value, index });
    });
    if (current.length > 0) segments.push(current);
    return segments;
  };

  const renderSeries = (key: "external" | "internal") => {
    if (key === "internal" && !hasInternal) return null;
    const segments = buildSegments(key);
    const lineClass = `dose-chart-line-${key}`;
    const areaClass = `dose-chart-area-${key}`;
    return segments.map((segment, segmentIndex) => {
      const line = segment.map((point, index) => `${index === 0 ? "M" : "L"} ${point.x} ${point.y}`).join(" ");
      const first = segment[0];
      const last = segment[segment.length - 1];
      const area =
        segment.length > 1
          ? `${line} L ${last.x} ${baseline} L ${first.x} ${baseline} Z`
          : `M ${first.x} ${baseline} L ${first.x} ${first.y} L ${first.x + 1} ${first.y} L ${first.x + 1} ${baseline} Z`;
      return (
        <g key={`${key}-${segmentIndex}`}>
          {chartType === "area" ? <path d={area} className={areaClass} /> : null}
          {chartType !== "bar" ? <path d={line} className={lineClass} /> : null}
          {segment.map((point) => {
            const scopeKey =
              key === "external" ? data[point.index].externalKey : data[point.index].internalKey;
            return (
              <circle
                key={`${key}-${point.index}`}
                cx={point.x}
                cy={point.y}
                r={point.index === data.findIndex((entry) => entry.year === selectedYear) ? 4 : 2.6}
                className={`dose-chart-point dose-chart-point-${key}${scopeKey ? " dose-chart-clickable" : ""}`}
                role={scopeKey ? "button" : undefined}
                tabIndex={scopeKey ? 0 : undefined}
                onClick={() => openScope(scopeKey)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" || event.key === " ") {
                    event.preventDefault();
                    openScope(scopeKey);
                  }
                }}
              >
                <title>
                  {data[point.index].year} · {t(key === "external" ? "External dose" : "Internal dose")}:{" "}
                  {formatDoseValue(point.value, 2)} {unit}
                </title>
              </circle>
            );
          })}
        </g>
      );
    });
  };

  return (
    <div className="dose-history">
      <div className="dose-history-legend">
        <span className="legend-item">
          <span className="dose-legend-swatch dose-legend-external" />
          {t("External dose")}
        </span>
        {hasInternal ? (
          <span className="legend-item">
            <span className="dose-legend-swatch dose-legend-internal" />
            {t("Internal dose")}
          </span>
        ) : null}
        <span className="legend-item">
          <span className="dose-legend-limit" />
          {t("Annual limit")} · {formatDoseValue(limit, 0)} {unit}
          {limitInScale ? "" : ` · ${t("off scale")}`}
        </span>
      </div>

      <div className="dose-history-scroll">
        <svg
          viewBox={`0 0 ${width} ${height}`}
          className="dose-history-svg"
          role="img"
          aria-label={t("Annual external and internal dose history for the selected person.")}
        >
          {ticks.map((tick) => (
            <g key={`tick-${tick}`}>
              <line
                x1={left}
                x2={width - right}
                y1={y(tick)}
                y2={y(tick)}
                className={Math.abs(tick - limit) < 0.001 ? "dose-chart-limit" : "dose-chart-grid"}
              />
              <text x={left - 8} y={y(tick) + 3} textAnchor="end" className="dose-chart-axis">
                {tick}
              </text>
            </g>
          ))}
          <text x={left - 8} y={top - 8} textAnchor="end" className="dose-chart-axis">
            {unit}
          </text>

          {data.map((point, index) => {
            if (point.year !== selectedYear) return null;
            return (
              <rect
                key={`selected-${point.year}`}
                x={left + index * groupW + 2}
                y={top}
                width={Math.max(0, groupW - 4)}
                height={plotH}
                className="dose-chart-selected"
              />
            );
          })}

          {chartType === "bar"
            ? data.map((point, index) => {
                const center = xCenter(index);
                const externalH = point.external === null ? 0 : (point.external / maxValue) * plotH;
                const internalH = point.internal === null ? 0 : (point.internal / maxValue) * plotH;
                const externalX = hasInternal ? center - barW - 2 : center - barW / 2;
                const internalX = center + 2;
                return (
                  <g key={`bar-${point.year}`}>
                    {point.external !== null ? (
                      <rect
                        x={externalX}
                        y={y(point.external)}
                        width={barW}
                        height={Math.max(1, externalH)}
                        rx="2"
                        className="dose-chart-bar-external dose-chart-clickable"
                        role="button"
                        tabIndex={0}
                        onClick={() => openScope(point.externalKey)}
                        onKeyDown={(event) => {
                          if (event.key === "Enter" || event.key === " ") {
                            event.preventDefault();
                            openScope(point.externalKey);
                          }
                        }}
                      >
                        <title>
                          {point.year} · {t("External dose")}: {formatDoseValue(point.external, 2)} {unit}
                        </title>
                      </rect>
                    ) : null}
                    {point.internal !== null ? (
                      <rect
                        x={internalX}
                        y={y(point.internal)}
                        width={barW}
                        height={Math.max(1, internalH)}
                        rx="2"
                        className="dose-chart-bar-internal dose-chart-clickable"
                        role="button"
                        tabIndex={0}
                        onClick={() => openScope(point.internalKey)}
                        onKeyDown={(event) => {
                          if (event.key === "Enter" || event.key === " ") {
                            event.preventDefault();
                            openScope(point.internalKey);
                          }
                        }}
                      >
                        <title>
                          {point.year} · {t("Internal dose")}: {formatDoseValue(point.internal, 2)} {unit}
                        </title>
                      </rect>
                    ) : null}
                  </g>
                );
              })
            : (
                <>
                  {renderSeries("external")}
                  {renderSeries("internal")}
                </>
              )}

          {data.map((point, index) => {
            const selected = point.year === selectedYear;
            if (index % 2 !== 0 && !selected) return null;
            return (
              <text
                key={`year-${point.year}`}
                x={xCenter(index)}
                y={height - 18}
                textAnchor="middle"
                className={`dose-chart-year${selected ? " is-selected" : ""}`}
              >
                {point.year}
              </text>
            );
          })}
        </svg>
      </div>
    </div>
  );
}
