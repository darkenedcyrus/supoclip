"use client";
import { useEffect, useState } from "react";

export function DaxDriveExport({ taskId, clipId }: { taskId: string; clipId: string }) {
  const [enabled, setEnabled] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [url, setUrl] = useState("");
  useEffect(() => {
    let cancelled = false;
    fetch("/api/dax/export", { cache: "no-store" }).then(r => r.json())
      .then(data => { if (!cancelled) setEnabled(data.enabled === true); }).catch(() => {});
    return () => { cancelled = true; };
  }, []);
  if (!enabled) return null;
  async function save() {
    if (busy) return;
    setBusy(true); setError(""); setUrl("");
    try {
      const response = await fetch("/api/dax/export", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ task_id: taskId, clip_id: clipId }),
      });
      const data = await response.json();
      if (!response.ok || data.ok !== true) throw new Error(data.error || "Export failed");
      setUrl(data.drive_url);
    } catch (e) { setError(e instanceof Error ? e.message : "Export failed"); }
    finally { setBusy(false); }
  }
  return <div className="space-y-1">
    <button type="button" disabled={busy} onClick={() => void save()} className="rounded-md border px-3 py-2 text-sm disabled:opacity-50">
      {busy ? "Saving to Drive…" : "Save to Google Drive"}
    </button>
    {url && <a href={url} target="_blank" rel="noopener noreferrer" className="block text-xs underline">Saved — open in Drive</a>}
    {error && <p role="alert" className="text-xs text-destructive">{error}</p>}
  </div>;
}
