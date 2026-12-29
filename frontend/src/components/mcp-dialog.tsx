"use client";

import { useEffect, useRef, useState } from "react";
import useSWR from "swr";
import { API_BASE, McpKeyInfo, api, fetcher } from "@/lib/api";
import { useScrollLock } from "@/lib/scroll-lock";
import { inputClass, kickerClass } from "@/lib/ui";
import { cn } from "@/lib/utils";
import { Blueprint, Button, CloseIcon } from "./industry";

/** A read-only value with a Copy button. */
function CopyField({ id, label, value }: { id: string; label: string; value: string }) {
  const [copied, setCopied] = useState(false);
  const inputRef = useRef<HTMLInputElement>(null);

  async function copy() {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      // Clipboard blocked: leave the text selected for a manual copy.
      inputRef.current?.select();
    }
  }

  return (
    <div>
      <label htmlFor={id} className="mb-[5px] block text-[12px] text-label">
        {label}
      </label>
      <div className="flex gap-2">
        <input
          id={id}
          ref={inputRef}
          readOnly
          value={value}
          onFocus={(e) => e.target.select()}
          className={cn(inputClass, "min-w-0 flex-1")}
        />
        <Button onClick={copy} className="w-[72px] flex-none">
          <span aria-live="polite">{copied ? "Copied" : "Copy"}</span>
        </Button>
      </div>
    </div>
  );
}

/* The nav's MCP modal: the server URL, the user's key, and how to add both to
   Claude. A native <dialog>, which brings the focus trap, Escape and an inert
   page behind it. Mount it to open it: a fresh mount each time also means a
   generated key is gone once the modal closes, since the server only keeps
   its hash. Errors show inline because a toast would sit under the dialog. */
export function McpDialog({ onClose }: { onClose: () => void }) {
  const ref = useRef<HTMLDialogElement>(null);
  const { data: info, error: loadError, mutate } = useSWR<McpKeyInfo | null>("/api/mcp-key", fetcher);
  const [key, setKey] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useScrollLock(true);

  useEffect(() => {
    const dialog = ref.current;
    dialog?.showModal();
    // Strict Mode mounts twice; showModal() throws on an open dialog.
    return () => dialog?.close();
  }, []);

  async function generate() {
    setBusy(true);
    setError(null);
    try {
      const { key, ...rest } = await api<McpKeyInfo & { key: string }>("/api/mcp-key", "POST");
      setKey(key);
      mutate(rest, { revalidate: false });
    } catch (err) {
      setError(err instanceof Error ? err.message : "Couldn't generate a key");
    } finally {
      setBusy(false);
    }
  }

  return (
    <dialog
      ref={ref}
      aria-labelledby="mcp-title"
      onCancel={(e) => {
        // Escape: let React unmount it, so the parent's state stays in step.
        e.preventDefault();
        onClose();
      }}
      // The panel fills the dialog's box, so a press on the dialog itself is
      // on the backdrop. mousedown, so a text selection dragged out of the
      // panel doesn't close it.
      onMouseDown={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
      className="m-auto w-[min(480px,calc(100vw_-_32px))] max-w-none overflow-visible border-none bg-transparent p-0 text-ink backdrop:bg-scrim"
    >
      <Blueprint className="shadow-lg">
        <div className="max-h-[calc(100dvh_-_48px)] overflow-y-auto overscroll-contain">
          <div className="flex items-start gap-2.5 border-b border-divider px-5 pt-[18px] pb-3.5">
            <div className="flex-1">
              <div className={kickerClass}>MCP server</div>
              <h4 id="mcp-title" className="mt-1 mb-0">
                Connect to Claude
              </h4>
            </div>
            <Button size="icon" onClick={onClose} aria-label="Close">
              <CloseIcon />
            </Button>
          </div>

          <div className="flex flex-col gap-4 px-5 py-4 text-[14px]">
            <p className="m-0">Claude can read, add and update your tasks, and send you daily briefs about them.</p>

            {/* Behind the proxy API_BASE is empty and /mcp is on this origin. */}
            <CopyField id="mcp-url" label="Server URL" value={`${API_BASE || window.location.origin}/mcp`} />

            <div>
              {key ? (
                <CopyField id="mcp-key" label="API key" value={key} />
              ) : (
                <>
                  <div className="mb-[5px] text-[12px] text-label">API key</div>
                  <div className="flex items-center gap-2">
                    <div className={cn(inputClass, "flex min-w-0 flex-1 items-center text-muted hover:border-divider phone:text-[14px]")}>
                      {loadError
                        ? "Couldn't load your key"
                        : info === undefined
                          ? "Loading…"
                          : info
                            ? `…${info.hint}, created ${new Date(info.created_at).toLocaleDateString(undefined, { month: "short", day: "numeric" })}`
                            : "No key yet"}
                    </div>
                    <Button
                      variant={info === null ? "primary" : "secondary"}
                      onClick={generate}
                      disabled={busy || info === undefined}
                      className="min-h-[36px] flex-none"
                    >
                      {info ? "Regenerate" : "Generate key"}
                    </Button>
                  </div>
                </>
              )}
              <p className="mt-1.5 mb-0 text-[12px] text-muted" role={error ? "alert" : undefined}>
                {error ? (
                  <span className="text-danger">{error}</span>
                ) : key ? (
                  "Copy it now. It won't be shown again."
                ) : info ? (
                  "Regenerating stops the current key, so you'll need to update it in Claude."
                ) : (
                  "Anyone with your key can see and change your tasks, so keep it private."
                )}
              </p>
            </div>

            <ol className="m-0 flex list-decimal flex-col gap-1 border-t border-divider pt-4 pl-[18px]">
              <li>In Claude, open the connectors page and choose Add custom connector.</li>
              <li>Paste the server URL.</li>
              <li>Choose API key as the sign-in method and paste your key.</li>
              <li>Ask Claude: “Every weekday at 8am, brief me on my Arturo tasks.”</li>
            </ol>
          </div>
        </div>
      </Blueprint>
    </dialog>
  );
}
