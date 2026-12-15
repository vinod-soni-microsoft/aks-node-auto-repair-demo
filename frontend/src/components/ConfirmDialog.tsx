import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import type { PreflightCheck } from "../types";
import { Notice } from "./ui";

interface Props {
  title: string;
  description?: ReactNode;
  checks?: PreflightCheck[] | null;
  checksLoading?: boolean;
  /** Exact phrase the user must type; omit for a plain confirmation. */
  phrase?: string;
  /** Extra gating (e.g. preflight ok). */
  canSubmit?: boolean;
  submitLabel: string;
  busy?: boolean;
  error?: string | null;
  danger?: boolean;
  onSubmit: () => void;
  onCancel: () => void;
  children?: ReactNode;
}

export function ConfirmDialog({
  title,
  description,
  checks,
  checksLoading,
  phrase,
  canSubmit = true,
  submitLabel,
  busy,
  error,
  danger,
  onSubmit,
  onCancel,
  children,
}: Props) {
  const [typed, setTyped] = useState("");
  const ref = useRef<HTMLDivElement>(null);
  const titleId = useId();
  const descId = useId();
  const phraseOk = phrase === undefined || typed === phrase;
  const enabled = phraseOk && canSubmit && !busy;

  useEffect(() => {
    const previous = document.activeElement as HTMLElement | null;
    const first = ref.current?.querySelector<HTMLElement>("input, button");
    first?.focus();
    return () => previous?.focus?.();
  }, []);

  const onKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === "Escape") {
      e.stopPropagation();
      onCancel();
      return;
    }
    if (e.key !== "Tab" || !ref.current) return;
    const focusable = Array.from(
      ref.current.querySelectorAll<HTMLElement>("button:not([disabled]), input:not([disabled]), a[href]"),
    );
    if (focusable.length === 0) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (e.shiftKey && document.activeElement === first) {
      e.preventDefault();
      last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault();
      first.focus();
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4" onKeyDown={onKeyDown}>
      <div
        ref={ref}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={descId}
        data-testid="confirm-dialog"
        className="card max-h-[90vh] w-full max-w-xl overflow-y-auto p-5"
      >
        <h2 id={titleId} className="text-lg font-semibold">
          {title}
        </h2>
        <div id={descId} className="mt-1 text-sm text-muted">
          {description}
        </div>

        {(checks || checksLoading) && (
          <div className="mt-4" data-testid="safety-checks">
            <h3 className="mb-2 text-sm font-semibold">Safety checks (preflight)</h3>
            {checksLoading && <p className="text-sm text-muted" role="status">Running preflight checks…</p>}
            <ul className="space-y-1">
              {checks?.map((c) => (
                <li
                  key={c.id}
                  data-testid={`safety-check-${c.id}`}
                  data-ok={c.ok}
                  className="flex items-start gap-2 text-sm"
                >
                  <span
                    aria-hidden="true"
                    className={`mt-0.5 inline-flex h-5 w-5 flex-none items-center justify-center rounded-full text-xs font-bold text-white ${
                      c.ok ? "bg-green-700" : "bg-red-700"
                    }`}
                  >
                    {c.ok ? "✓" : "✕"}
                  </span>
                  <span>
                    <span className="sr-only">{c.ok ? "Passed: " : "Failed: "}</span>
                    <span className="font-medium">{c.label}</span>
                    {c.detail && <span className="block text-xs text-muted">{c.detail}</span>}
                  </span>
                </li>
              ))}
            </ul>
          </div>
        )}

        {children}

        {phrase !== undefined && (
          <div className="mt-4">
            <label htmlFor="confirm-input" className="block text-sm font-medium">
              Type the exact phrase to confirm:
            </label>
            <code className="mt-1 block select-all break-all rounded bg-slate-100 px-2 py-1 text-sm dark:bg-slate-800">
              {phrase}
            </code>
            <input
              id="confirm-input"
              data-testid="confirm-input"
              className="input mt-2 w-full font-mono"
              value={typed}
              onChange={(e) => setTyped(e.target.value)}
              autoComplete="off"
              spellCheck={false}
              aria-invalid={typed.length > 0 && !phraseOk}
            />
          </div>
        )}

        {error && (
          <div className="mt-3">
            <Notice tone="error" role="alert">
              {error}
            </Notice>
          </div>
        )}

        <div className="mt-5 flex justify-end gap-2">
          <button type="button" className="btn-secondary" data-testid="confirm-cancel" onClick={onCancel}>
            Cancel
          </button>
          <button
            type="button"
            className={danger ? "btn-danger" : "btn-primary"}
            data-testid="confirm-submit"
            disabled={!enabled}
            onClick={onSubmit}
          >
            {busy ? "Working…" : submitLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
