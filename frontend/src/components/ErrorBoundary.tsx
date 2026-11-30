import { Component, type ErrorInfo, type ReactNode } from "react";

/** Any rendering error shows a message and a way out instead of a blank screen. */
export class ErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state: { error: Error | null } = { error: null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error("JobRadar crashed while rendering", error, info.componentStack);
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div className="mx-auto mt-[15vh] max-w-md p-6 text-center">
        <h1 className="text-lg font-semibold text-slate-900 dark:text-white">Something went wrong</h1>
        <p className="mt-2 text-sm text-slate-600 dark:text-slate-400">
          This page hit an unexpected error. Reloading usually fixes it.
        </p>
        <p className="mt-2 break-words text-xs text-slate-400">{this.state.error.message}</p>
        <div className="mt-4 flex justify-center gap-2">
          <button
            type="button"
            className="rounded-lg bg-brand-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-brand-700"
            onClick={() => location.reload()}
          >
            Reload
          </button>
          <a href="/" className="rounded-lg border border-slate-300 px-3 py-1.5 text-sm dark:border-slate-700">
            Go to Dashboard
          </a>
        </div>
      </div>
    );
  }
}
