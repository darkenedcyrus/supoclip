import { PrismaClient } from "@prisma/client";
import { NextResponse } from "next/server";
import { getServerSession } from "@/server/session";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";

type ArchiveRow = {
  content_id: string;
  title: string;
  youtube_id: string;
  published_at: Date;
  duration_seconds: number | null;
};

// Only a separately provisioned, SELECT-only Content OS role may be used here.
// No Drive IDs, unpublished records or original archive credentials leave this route.
let archive: PrismaClient | undefined;

export async function GET(request: Request) {
  const session = await getServerSession();
  if (!session?.user?.id) {
    return NextResponse.json({ error: "Unauthorized" }, { status: 401 });
  }
  const admin = Boolean((session.user as { is_admin?: boolean }).is_admin);
  if (!admin || !process.env.DAX_ARCHIVE_DATABASE_URL) {
    return NextResponse.json({ enabled: false, videos: [] }, { headers: { "Cache-Control": "no-store" } });
  }
  const q = (new URL(request.url).searchParams.get("q") || "").trim().slice(0, 120);
  try {
    archive ??= new PrismaClient({ datasourceUrl: process.env.DAX_ARCHIVE_DATABASE_URL });
    const videos = await archive.$queryRaw<ArchiveRow[]>`
      SELECT c.content_id, c.canonical_title AS title,
             c.source_platform_id AS youtube_id, c.original_publish_at AS published_at,
             c.duration_seconds::double precision AS duration_seconds
      FROM public.content c
      JOIN public.archive_folders f ON f.content_id = c.content_id AND f.folder_type = 'package'
      WHERE c.content_type = 'longform'
        AND c.source_platform = 'youtube'
        AND c.parent_content_id IS NULL
        AND c.source_platform_id ~ '^[A-Za-z0-9_-]{11}$'
        AND c.archive_location LIKE 'gdrive:%'
        AND c.original_publish_at >= now() - interval '90 days'
        AND c.original_publish_at <= now()
        AND c.obsolete IS NOT TRUE
        AND c.metadata->>'privacy_status' = 'public'
        AND (position(lower(${q}) in lower(c.canonical_title)) > 0
             OR c.content_id = ${q} OR c.source_platform_id = ${q})
      ORDER BY c.original_publish_at DESC, c.content_id
      LIMIT 50
    `;
    return NextResponse.json({ enabled: true, videos }, { headers: { "Cache-Control": "no-store" } });
  } catch {
    // Credentials and private archive details must not be exposed in HTTP errors.
    return NextResponse.json({ error: "Archive unavailable" }, { status: 503 });
  }
}
