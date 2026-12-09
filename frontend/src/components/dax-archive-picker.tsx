"use client";

import { useEffect, useState } from "react";

type ArchiveVideo = { content_id: string; title: string; youtube_id: string; published_at: string; duration_seconds: number | null };

export function DaxArchivePicker({ disabled, onSelect }: { disabled?: boolean; onSelect: (video: ArchiveVideo) => void }) {
  const [open, setOpen] = useState(false);
  const [enabled, setEnabled] = useState(false);
  const [query, setQuery] = useState("");
  const [videos, setVideos] = useState<ArchiveVideo[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    fetch("/api/dax/archive", { cache: "no-store", signal: controller.signal })
      .then(r => r.ok ? r.json() : null)
      .then(data => { if (!controller.signal.aborted) setEnabled(data?.enabled === true); })
      .catch(() => {});
    return () => controller.abort();
  }, []);

  useEffect(() => {
    if (!open || !enabled) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      setLoading(true);
      setError(false);
      fetch("/api/dax/archive?q=" + encodeURIComponent(query), { cache: "no-store", signal: controller.signal })
        .then(r => { if (!r.ok) throw new Error("Archive unavailable"); return r.json(); })
        .then(data => { if (!controller.signal.aborted) setVideos(Array.isArray(data.videos) ? data.videos : []); })
        .catch(() => { if (!controller.signal.aborted) { setError(true); setVideos([]); } })
        .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    }, 250);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [open, enabled, query]);

  if (!enabled) return null;
  return (
    <section className="mx-4 mb-3 rounded-xl border p-3">
      <button type="button" disabled={disabled} aria-expanded={open} onClick={() => setOpen(!open)} className="text-sm font-medium">
        {open ? "Close Content OS archive" : "Browse Content OS archive"}
      </button>
      {open && <div className="mt-3 space-y-2">
        <input type="search" aria-label="Search video archive" placeholder="Search title, Content ID or YouTube ID" value={query}
          onChange={e => setQuery(e.target.value)} disabled={disabled} maxLength={120} className="w-full rounded-lg border bg-background p-2 text-sm" />
        <p className="text-xs text-muted-foreground">Original archived public longform videos from the last 90 days.</p>
        {loading ? <p role="status" className="text-sm">Searching…</p> : error ? <p role="alert" className="text-sm">Archive unavailable.</p> : (
          <div className="max-h-64 overflow-y-auto">
            {videos.length === 0 && <p className="text-sm text-muted-foreground">No matching videos.</p>}
            {videos.map(video => <button key={video.content_id} type="button" disabled={disabled} onClick={() => { onSelect(video); setOpen(false); }}
              className="block w-full rounded-md p-2 text-left hover:bg-muted">
              <span className="block text-sm font-medium">{video.title}</span>
              <span className="block text-xs text-muted-foreground">{video.content_id} · {video.published_at.slice(0, 10)}</span>
            </button>)}
          </div>
        )}
      </div>}
    </section>
  );
}
