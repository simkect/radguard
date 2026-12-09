import type { ReactNode } from "react";
import type { Tone } from "../lib/format";

export interface StatusChipProps {
  label: ReactNode;
  tone?: Tone;
  title?: string;
  mono?: boolean;
  dot?: boolean;
  className?: string;
}

export function StatusChip({
  label,
  tone = "neutral",
  title,
  mono = false,
  dot = true,
  className = "",
}: StatusChipProps) {
  return (
    <span
      className={`chip chip-${tone}${mono ? " chip-mono" : ""}${className ? ` ${className}` : ""}`}
      title={title}
    >
      <span className="chip-label">{label}</span>
      {dot ? <span className="chip-dot" aria-hidden /> : null}
    </span>
  );
}
