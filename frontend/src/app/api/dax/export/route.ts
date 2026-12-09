import { createHash } from "node:crypto";
import { NextResponse } from "next/server";
import { fetchBackend } from "@/server/backend-api";
import { getServerSession } from "@/server/session";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
const MAX_BYTES = 250 * 1024 * 1024;
const ID = /^[A-Za-z0-9_-]{1,100}$/;
const active = new Set<string>();

function youtubeId(value: unknown): string | null {
  if (typeof value !== "string") return null;
  try {
    const url = new URL(value);
    if (!["https:", "http:"].includes(url.protocol)) return null;
    const id = url.hostname === "youtu.be" ? url.pathname.split("/")[1]
      : ["youtube.com", "www.youtube.com", "m.youtube.com"].includes(url.hostname)
        ? url.searchParams.get("v") : null;
    return id && /^[A-Za-z0-9_-]{11}$/.test(id) ? id : null;
  } catch { return null; }
}

async function owner() {
  const session = await getServerSession();
  return session?.user?.id && Boolean((session.user as { is_admin?: boolean }).is_admin)
    ? session.user.id : null;
}
function configured() {
  return Boolean(process.env.DAX_EXPORT_WEBHOOK_URL && process.env.DAX_EXPORT_KEY);
}
function json(data: unknown, status = 200) {
  return NextResponse.json(data, { status, headers: { "Cache-Control": "no-store" } });
}

export async function GET() {
  return json({ enabled: Boolean(await owner()) && configured() });
}

export async function POST(request: Request) {
  const userId = await owner();
  if (!userId) return json({ error: "Forbidden" }, 403);
  if (!configured()) return json({ error: "Drive export is not configured" }, 503);
  if (request.headers.get("sec-fetch-site") === "cross-site") return json({ error: "Forbidden" }, 403);
  let body: { task_id?: string; clip_id?: string };
  try { body = await request.json(); } catch { return json({ error: "Invalid request" }, 400); }
  if (!body || typeof body.task_id !== "string" || typeof body.clip_id !== "string" ||
      !ID.test(body.task_id) || !ID.test(body.clip_id)) return json({ error: "Invalid identifiers" }, 400);
  const { task_id, clip_id } = body;
  // Serialize all exports in this single frontend process, including Shorts-folder creation.
  if (active.size) return json({ error: "Another Drive export is running. Retry after it finishes." }, 409);
  active.add(clip_id);
  try {
    const taskResponse = await fetchBackend("/tasks/" + task_id, { userId, cache: "no-store" });
    if (!taskResponse.ok) return json({ error: "Task unavailable" }, 404);
    const task = await taskResponse.json();
    if (task.user_id !== userId || task.status !== "completed") return json({ error: "Only your completed tasks may be exported" }, 403);
    const youtube_id = youtubeId(task.source_url);
    if (!youtube_id) return json({ error: "Only original YouTube sources can be exported" }, 422);
    const list = await fetchBackend("/tasks/" + task_id + "/clips", { userId, cache: "no-store" });
    const clip = list.ok ? (await list.json()).clips?.find((c: {id:string}) => c.id === clip_id) : null;
    const title = typeof clip?.hook_title === "string" ? clip.hook_title.slice(0,150) : "";
    const media = await fetchBackend("/tasks/" + task_id + "/clips/" + clip_id + "/file", { userId, cache: "no-store" });
    if (!media.ok || !media.body) return json({ error: "Local clip file unavailable" }, 422);
    const length = Number(media.headers.get("content-length") || 0);
    if (length > MAX_BYTES) { await media.body.cancel(); return json({ error: "Clip exceeds 250 MiB" }, 413); }
    const reader = media.body.getReader();
    const chunks: Buffer[] = [];
    let size = 0;
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        size += value.byteLength;
        if (size > MAX_BYTES) { await reader.cancel(); return json({ error: "Clip exceeds 250 MiB" }, 413); }
        chunks.push(Buffer.from(value));
      }
    } finally { reader.releaseLock(); }
    const bytes = Buffer.concat(chunks);
    if (bytes.length < 12 || bytes.toString("ascii", 4, 8) !== "ftyp") return json({ error: "Not an MP4 file" }, 422);
    const revision = createHash("sha256").update(bytes).digest("hex");
    const form = new FormData();
    form.set("youtube_id", youtube_id);
    form.set("clip_id", clip_id);
    form.set("revision", revision);
    form.set("title", title);
    form.set("file", new Blob([new Uint8Array(bytes)], { type: "video/mp4" }), "short.mp4");
    const result = await fetch(process.env.DAX_EXPORT_WEBHOOK_URL!, {
      method: "POST", headers: { "X-Dax-Export-Key": process.env.DAX_EXPORT_KEY! },
      body: form, redirect: "error", signal: AbortSignal.timeout(300000), cache: "no-store",
    });
    if (!result.ok) return json({ error: "Drive export failed; check n8n execution history" }, 502);
    const receipt = await result.json();
    if (receipt.ok !== true || receipt.clip_id !== clip_id || receipt.revision !== revision ||
        typeof receipt.file_id !== "string" || !ID.test(receipt.file_id)) {
      return json({ error: "n8n did not confirm a matching upload" }, 502);
    }
    return json({ ok: true, drive_url: "https://drive.google.com/file/d/" + receipt.file_id + "/view",
      file_id: receipt.file_id, already_uploaded: receipt.already_uploaded === true });
  } catch { return json({ error: "Export failed or timed out. Check n8n before retrying." }, 502); }
  finally { active.delete(clip_id); }
}
