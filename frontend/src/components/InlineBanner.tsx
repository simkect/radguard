import type { ReactNode } from "react";
import { t } from "../lib/i18n";
import { AlertIcon, CloseIcon, RefreshIcon } from "./Icons";

export interface InlineBannerProps {
  tone?: "amber" | "red" | "teal" | "neutral";
  title: string;
  children?: ReactNode;
  onRetry?: () => void;
  retryLabel?: string;
  onDismiss?: () => void;
  role?: "alert" | "status";
}

/** Persistent inline banner. Alerts never auto-dismiss. */
export function InlineBanner({
  tone = "amber",
  title,
  children,
  onRetry,
  retryLabel = "Retry",
  onDismiss,
  role = "alert",
}: InlineBannerProps) {
  return (
    <div className={`banner banner-${tone}`} role={role}>
      <span className="banner-icon" aria-hidden>
        <AlertIcon size={17} />
      </span>
      <div className="banner-copy">
        <strong>{title}</strong>
        {children ? <div className="banner-detail">{children}</div> : null}
      </div>
      <div className="banner-actions">
        {onRetry ? (
          <button type="button" className="btn btn-sm btn-ghost" onClick={onRetry}>
            <RefreshIcon size={14} /> {retryLabel}
          </button>
        ) : null}
        {onDismiss ? (
          <button type="button" className="icon-btn" onClick={onDismiss} aria-label={t("Dismiss banner")}>
            <CloseIcon size={14} />
          </button>
        ) : null}
      </div>
    </div>
  );
}
