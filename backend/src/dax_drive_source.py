"""Dax-only archive source transport, using an authenticated, bounded n8n gateway.

The YouTube ID stays the task identity; the Drive file ID and MD5 identify
the exact source revision and its immutable word-timing sidecar.
"""
from __future__ import annotations

import asyncio
import fcntl
import hashlib
import json
import logging
import math
import os
import re
import shutil
import uuid
from dataclasses import dataclass
from pathlib import Path

import httpx

from .config import get_config

logger = logging.getLogger(__name__)
CACHE_NAME = "dax-drive-cache"
CHUNK_BYTES = 32 * 1024 * 1024
MAX_WORD_BYTES = 8 * 1024 * 1024
DRIVE_ID = re.compile(r"^[A-Za-z0-9_-]{1,150}$")
YT_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
MD5 = re.compile(r"^[a-f0-9]{32}$")


class ArchiveSourceError(RuntimeError):
    """An archive-specific failure; never silently fetch different footage."""


def enabled() -> bool:
    return os.getenv("DAX_DRIVE_SOURCE_ENABLED", "false").lower() in ("true", "1", "yes")


def fallback_enabled() -> bool:
    return os.getenv("DAX_DRIVE_YOUTUBE_FALLBACK", "false").lower() in ("true", "1", "yes")


def is_archive_cache_path(path) -> bool:
    if path is None:
        return False
    try:
        return Path(path).resolve().is_relative_to((Path(get_config().temp_dir) / CACHE_NAME).resolve())
    except (OSError, ValueError):
        return False


def _root() -> Path:
    root = Path(get_config().temp_dir) / CACHE_NAME
    root.mkdir(parents=True, exist_ok=True)
    return root


def _client() -> httpx.AsyncClient:
    base = os.getenv("DAX_DRIVE_GATEWAY_URL", "http://n8n:5678/webhook").rstrip("/")
    key = os.getenv("DAX_EXPORT_KEY", "").strip()
    if not key or not base.startswith(("http://", "https://")):
        raise ArchiveSourceError("Dax Drive gateway URL or existing export key is not configured")
    return httpx.AsyncClient(
        base_url=base + "/", headers={"X-Dax-Export-Key": key},
        timeout=httpx.Timeout(120.0, connect=10.0), follow_redirects=False,
    )


def _md5_file(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as handle:
        while block := handle.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def valid_words(data, duration_ms: int = 0) -> bool:
    if not isinstance(data, dict) or not isinstance(data.get("text"), str) or not data["text"].strip():
        return False
    words = data.get("words")
    if not isinstance(words, list) or not 0 < len(words) <= 100000:
        return False
    last_start = -1.0
    for word in words:
        if not isinstance(word, dict) or not isinstance(word.get("text"), str):
            return False
        a, b = word.get("start"), word.get("end")
        if type(a) not in (int, float) or type(b) not in (int, float):
            return False
        if not math.isfinite(a) or not math.isfinite(b) or a < 0 or b < a or a < last_start:
            return False
        if duration_ms and b > duration_ms + 3000:
            return False
        last_start = a
    return True


def _atomic_json(path: Path, data: dict) -> None:
    temporary = path.with_name("." + path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        temporary.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


async def _json(client, endpoint, payload):
    try:
        response = await client.post(endpoint, json=payload)
        response.raise_for_status()
        if len(response.content) > MAX_WORD_BYTES + 65536:
            raise ArchiveSourceError("Drive gateway returned an oversized metadata response")
        result = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise ArchiveSourceError("Dax Drive gateway failed; check its workflow, credentials and archive record") from exc
    if not isinstance(result, dict):
        raise ArchiveSourceError("Invalid Drive gateway response")
    return result


@dataclass(frozen=True)
class ArchiveSource:
    youtube_id: str
    file_id: str
    md5: str
    size: int
    duration_ms: int
    path: Path
    remote_words: dict | None

    @property
    def revision(self) -> str:
        return self.file_id + "-" + self.md5

    def restore_words(self, prepared: Path) -> dict | None:
        """Only read a sidecar in this exact archive revision's directory."""
        from .media.transcription import load_cached_transcript_data
        if prepared.parent != self.path.parent:
            raise ArchiveSourceError("Unexpected prepared archive source path")
        if self.remote_words is not None:
            _atomic_json(prepared.with_suffix(".transcript_cache.json"), self.remote_words)
            logger.info("Restored permanent Drive word timings for %s", self.youtube_id)
            return self.remote_words
        data = load_cached_transcript_data(prepared)
        if valid_words(data, self.duration_ms):
            logger.info("Reusing exact-revision local word timings for %s", self.youtube_id)
            return data
        prepared.with_suffix(".transcript_cache.json").unlink(missing_ok=True)
        return None

    async def persist_words(self, data: dict) -> None:
        if not valid_words(data, self.duration_ms):
            raise ArchiveSourceError("Whisper returned missing or invalid word timings; not archiving")
        if self.remote_words is not None:
            return
        payload = {"youtube_id": self.youtube_id, "file_id": self.file_id, "md5": self.md5, "transcript": data}
        if len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) > MAX_WORD_BYTES:
            raise ArchiveSourceError("Word timing sidecar exceeds the safe archive limit")
        async with _client() as client:
            receipt = await _json(client, "dax-shorts-source-words-v1", payload)
        if receipt.get("status") not in ("saved", "exists") or not DRIVE_ID.fullmatch(str(receipt.get("file_id", ""))):
            raise ArchiveSourceError("No confirmed Drive word timing receipt; local timings retained for retry")
        logger.info("Permanent word timings %s for %s", receipt["status"], self.youtube_id)


async def fetch_archive_source(youtube_id: str, *, expected_revision: str | None = None,
                               progress=None, should_cancel=None) -> ArchiveSource:
    """Fetch the exact archive revision; use a checked local copy before media transfer.

    Download in bounded ranges, verify total size and MD5, publish atomically.
    Keep raw bytes separate from the render copy, which FFmpeg may normalize.
    No credential, public share link, or Drive write access is given to the browser.
    """
    if not isinstance(youtube_id, str) or not YT_ID.fullmatch(youtube_id):
        raise ArchiveSourceError("Invalid Dax source identity")
    async def cancel():
        if should_cancel and await should_cancel():
            raise RuntimeError("Task cancelled")

    async with _client() as client:
        await cancel()
        result = await _json(client, "dax-shorts-source-v1", {"youtube_id": youtube_id})
        meta = result.get("source")
        if result.get("status") != "ok" or not isinstance(meta, dict) or meta.get("youtube_id") != youtube_id:
            raise ArchiveSourceError("No confirmed eligible Drive archive source")
        file_id, md5 = meta.get("file_id"), meta.get("md5")
        size, duration_ms = meta.get("size"), meta.get("duration_ms", 0)
        if not isinstance(file_id, str) or not DRIVE_ID.fullmatch(file_id) or not isinstance(md5, str) or not MD5.fullmatch(md5):
            raise ArchiveSourceError("Invalid archive file identity or checksum")
        if type(size) is not int or not 0 < size <= int(os.getenv("DAX_DRIVE_MAX_FILE_BYTES", str(12 * 1024**3))):
            raise ArchiveSourceError("Archive file exceeds the configured safe download limit")
        if type(duration_ms) not in (int, float) or not math.isfinite(duration_ms) or duration_ms < 0:
            raise ArchiveSourceError("Invalid archived duration")
        duration_ms = int(duration_ms)
        revision = file_id + "-" + md5
        if expected_revision and revision != expected_revision:
            raise ArchiveSourceError("The Drive archive changed since this task began; create a new workup")
        remote_words = result.get("words")
        if remote_words is not None and not valid_words(remote_words, duration_ms):
            raise ArchiveSourceError("Archived word timings failed validation; no silent retranscription")

        root = _root()
        directory = root / youtube_id / revision
        directory.mkdir(parents=True, exist_ok=True)
        raw, render = directory / "archive.mp4", directory / "render.mp4"
        # flock also protects backend/editor vs. worker, which share the upload volume.
        with (directory / ".source.lock").open("a") as lock:
            while True:
                await cancel()
                try:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    await asyncio.sleep(.25)
            try:
                if raw.exists():
                    if raw.stat().st_size != size or await asyncio.to_thread(_md5_file, raw) != md5:
                        raise ArchiveSourceError("Local archive cache failed checksum; remove only this managed cache revision before retry")
                    logger.info("Dax Drive media cache hit: %s", youtube_id)
                else:
                    # Preserve a generous disk reserve for Whisper, FFmpeg and the OS.
                    reserve = int(os.getenv("DAX_DRIVE_DISK_RESERVE_BYTES", str(15 * 1024**3)))
                    if shutil.disk_usage(directory).free < size * 2 + reserve:
                        raise ArchiveSourceError("Insufficient free disk space for archive source and render")
                    partial = directory / (".archive." + uuid.uuid4().hex + ".part")
                    digest = hashlib.md5()
                    try:
                        with partial.open("wb") as out:
                            for start in range(0, size, CHUNK_BYTES):
                                await cancel()
                                end = min(size - 1, start + CHUNK_BYTES - 1)
                                received = 0
                                try:
                                    async with client.stream("POST", "dax-shorts-source-chunk-v1",
                                        json={"youtube_id": youtube_id, "file_id": file_id, "start": start, "end": end}) as response:
                                        response.raise_for_status()
                                        async for block in response.aiter_bytes(1024 * 1024):
                                            await cancel()
                                            received += len(block)
                                            if received > end - start + 1:
                                                raise ArchiveSourceError("Drive returned more bytes than requested")
                                            digest.update(block)
                                            out.write(block)
                                except httpx.HTTPError as exc:
                                    raise ArchiveSourceError("Drive chunk download failed; retry the archive job") from exc
                                if received != end - start + 1:
                                    raise ArchiveSourceError("Drive chunk was incomplete")
                                if progress:
                                    await progress(10 + int(4 * (end + 1) / size), "Downloading archived Drive video…", "processing")
                            out.flush()
                            os.fsync(out.fileno())
                        if partial.stat().st_size != size or digest.hexdigest() != md5:
                            raise ArchiveSourceError("Drive source checksum mismatch; no partial file accepted")
                        partial.replace(raw)
                    finally:
                        partial.unlink(missing_ok=True)
                    logger.info("Verified archived Drive source for %s (%d bytes)", youtube_id, size)
                if not render.exists():
                    # normalize_source_media publishes with os.replace, so the raw
                    # verified inode is retained if normalization is necessary.
                    os.link(raw, render)
                if not render.is_file() or render.stat().st_size <= 0:
                    raise ArchiveSourceError("Invalid cached render copy")
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)
        return ArchiveSource(youtube_id, file_id, md5, size, duration_ms, render, remote_words)
