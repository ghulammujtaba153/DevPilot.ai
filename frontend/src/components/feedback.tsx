"use client";

import { createContext, type ReactNode, useCallback, useContext, useRef, useState } from "react";
import { Button, cx } from "./ui";

// ---------------------------------------------------------------- toasts
type Toast = { id: number; message: string; error: boolean };
const ToastCtx = createContext<(message: string, error?: boolean) => void>(() => {});

// ---------------------------------------------------------------- confirm dialog
type ConfirmOpts = { title?: string; message: string; confirmLabel?: string; danger?: boolean };
const ConfirmCtx = createContext<(opts: ConfirmOpts) => Promise<boolean>>(async () => false);

export function FeedbackProvider({ children }: { children: ReactNode }) {
  const [toasts, setToasts] = useState<Toast[]>([]);
  const nextId = useRef(1);
  const toast = useCallback((message: string, error = false) => {
    const id = nextId.current++;
    setToasts((t) => [...t.slice(-3), { id, message, error }]);
    setTimeout(() => setToasts((t) => t.filter((x) => x.id !== id)), error ? 7000 : 4000);
  }, []);

  const dialog = useRef<HTMLDialogElement>(null);
  const resolver = useRef<((ok: boolean) => void) | null>(null);
  const [opts, setOpts] = useState<ConfirmOpts | null>(null);
  const confirm = useCallback((o: ConfirmOpts) => {
    resolver.current?.(false);
    setOpts(o);
    requestAnimationFrame(() => dialog.current?.showModal());
    return new Promise<boolean>((resolve) => { resolver.current = resolve; });
  }, []);
  const close = (ok: boolean) => {
    dialog.current?.close();
    resolver.current?.(ok);
    resolver.current = null;
  };

  return (
    <ToastCtx.Provider value={toast}>
      <ConfirmCtx.Provider value={confirm}>
        {children}
        <dialog
          ref={dialog}
          onCancel={(e) => { e.preventDefault(); close(false); }}
          className="m-auto w-[min(28rem,calc(100vw-2rem))] rounded-xl border border-border bg-surface p-0 text-fg shadow-2xl"
        >
          {opts && (
            <div className="p-6">
              <h2 className="text-lg font-semibold">{opts.title ?? "Are you sure?"}</h2>
              <p className="mt-2 text-sm text-muted">{opts.message}</p>
              <div className="mt-6 flex justify-end gap-2">
                <Button onClick={() => close(false)} autoFocus>Cancel</Button>
                <Button variant={opts.danger === false ? "primary" : "danger"} onClick={() => close(true)}>
                  {opts.confirmLabel ?? "Confirm"}
                </Button>
              </div>
            </div>
          )}
        </dialog>
        <div className="pointer-events-none fixed bottom-4 right-4 z-50 flex w-[min(24rem,calc(100vw-2rem))] flex-col gap-2">
          {toasts.map((t) => (
            <div
              key={t.id}
              role={t.error ? "alert" : "status"}
              className={cx(
                "pointer-events-auto rounded-lg border px-4 py-3 text-sm shadow-lg",
                t.error
                  ? "border-red-300 bg-red-50 text-red-800 dark:border-red-900 dark:bg-red-950 dark:text-red-200"
                  : "border-border bg-surface text-fg",
              )}
            >
              {t.message}
            </div>
          ))}
        </div>
      </ConfirmCtx.Provider>
    </ToastCtx.Provider>
  );
}

export const useToast = () => useContext(ToastCtx);
export const useConfirm = () => useContext(ConfirmCtx);

/** Wrap an async action: report failures as an error toast instead of throwing. */
export function useGuard() {
  const toast = useToast();
  return useCallback(<A extends unknown[]>(fn: (...a: A) => Promise<unknown>) => async (...a: A) => {
    try { await fn(...a); } catch (e) { toast((e as Error).message, true); }
  }, [toast]);
}
