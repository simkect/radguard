import { AlertIcon, CheckIcon, ClockIcon, CloseIcon } from "./Icons";
import { t } from "../lib/i18n";
import type { Tone } from "../lib/format";

export interface ToastMessage {
  id: string;
  tone: Tone;
  title: string;
  detail?: string;
}

export function ToastViewport({
  toasts,
  onDismiss,
}: {
  toasts: ToastMessage[];
  onDismiss: (id: string) => void;
}) {
  return (
    <div className="toast-viewport" role="status" aria-live="polite" aria-atomic="false">
      {toasts.map((toast) => {
        const Icon = toast.tone === "red" ? AlertIcon : toast.tone === "amber" ? ClockIcon : CheckIcon;
        return (
          <div className={`toast toast-${toast.tone}`} key={toast.id}>
            <span className="toast-icon" aria-hidden>
              <Icon size={16} />
            </span>
            <div className="toast-copy">
              <strong>{toast.title}</strong>
              {toast.detail ? <span>{toast.detail}</span> : null}
            </div>
            <button
              type="button"
              className="icon-btn toast-close"
              onClick={() => onDismiss(toast.id)}
              aria-label={t("Dismiss notification")}
            >
              <CloseIcon size={14} />
            </button>
          </div>
        );
      })}
    </div>
  );
}
