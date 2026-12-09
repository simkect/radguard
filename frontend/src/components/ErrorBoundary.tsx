import { Component, type ErrorInfo, type ReactNode } from "react";
import { AlertIcon, RefreshIcon } from "./Icons";
import { t } from "../lib/i18n";

interface Props {
  children: ReactNode;
  label: string;
  onReset?: () => void;
}

interface State {
  error: Error | null;
}

/** One crashing panel must never white-screen the cockpit shell. */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo): void {
    // Keep the failure observable in the console without rethrowing.
    console.error(`RadGuard panel "${this.props.label}" crashed`, error, info.componentStack);
  }

  reset = () => {
    this.setState({ error: null });
    this.props.onReset?.();
  };

  render() {
    if (this.state.error) {
      return (
        <div className="error-fallback" role="alert">
          <span className="error-fallback-icon" aria-hidden>
            <AlertIcon size={20} />
          </span>
          <div>
            <h3>{t("Panel unavailable")}</h3>
            <p>
              {t(
                "Panel {label} failed to render. The rest of the cockpit is still operating; no dose state was changed.",
                { label: this.props.label },
              )}
            </p>
            <pre>{this.state.error.message}</pre>
            <button type="button" className="btn btn-sm btn-ghost" onClick={this.reset}>
              <RefreshIcon size={14} /> {t("Re-render panel")}
            </button>
          </div>
        </div>
      );
    }
    return this.props.children;
  }
}
