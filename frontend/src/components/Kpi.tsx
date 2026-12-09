import type { ReactNode } from "react";
import type { Tone } from "../lib/format";
import { t } from "../lib/i18n";

export interface KpiItem {
  label: string;
  value: ReactNode;
  detail?: ReactNode;
  tone?: Tone;
  meter?: number;
  meterMax?: number;
}

const METER_HEIGHTS = [4, 7, 10, 14, 11, 8, 5];

function MicroMeter({ value, max, tone }: { value: number; max: number; tone: Tone }) {
  const ratio = max > 0 ? Math.max(0, Math.min(1, value / max)) : 0;
  const filled = Math.round(ratio * METER_HEIGHTS.length);
  return (
    <svg className={`micro-meter meter-${tone}`} width="46" height="18" viewBox="0 0 46 18" aria-hidden>
      {METER_HEIGHTS.map((height, index) => (
        <rect
          key={index}
          x={index * 6.5}
          y={17 - height}
          width="3.4"
          height={height}
          rx="1"
          className={index < filled ? "meter-on" : "meter-off"}
        />
      ))}
    </svg>
  );
}

export function KpiStrip({ items }: { items: KpiItem[] }) {
  return (
    <section className="kpi-strip" aria-label={t("Key indicators")}>
      {items.map((item) => (
        <div className={`kpi-card kpi-${item.tone ?? "neutral"}`} key={item.label}>
          <div className="kpi-label">{item.label}</div>
          <div className="kpi-main">
            <span className="kpi-value mono">{item.value}</span>
            {typeof item.meter === "number" ? (
              <MicroMeter
                value={item.meter}
                max={item.meterMax ?? Math.max(item.meter, 1)}
                tone={item.tone ?? "neutral"}
              />
            ) : null}
          </div>
          {item.detail ? <div className="kpi-detail">{item.detail}</div> : null}
        </div>
      ))}
    </section>
  );
}
