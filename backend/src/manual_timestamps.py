"""Deterministic timestamp selection for manually requested highlights.

No model calls, network requests or media mutations. Word sidecar times are ms.
"""
from __future__ import annotations

import math
import re

HEADER = re.compile(r"^DAX (GUIDED|EXACT)(?:\s+([135]|10))?$", re.I)
STAMP = r"(?:\d+:)?\d{1,3}:\d{2}(?:\.\d{1,3})?"
ROW = re.compile(rf"^({STAMP})\s*[-–—]\s*({STAMP})(?:\s*\|\s*(.*))?$")
MAX_RANGES = 20
MAX_SECONDS = 60.0


def manual_mode(instructions: str | None) -> bool:
    return bool(instructions and re.match(r"^DAX\s+(GUIDED|EXACT)\b", instructions.strip(), re.I))


def timestamp_seconds(value: str) -> float:
    parts = value.split(":")
    if len(parts) not in (2, 3) or float(parts[-1]) >= 60 or (len(parts) == 3 and int(parts[-2]) >= 60):
        raise ValueError(f"Invalid timestamp: {value}")
    return sum(float(part) * 60 ** i for i, part in enumerate(reversed(parts)))


def parse_manual_ranges(instructions: str, limit: int = MAX_RANGES):
    lines = [line.strip() for line in instructions.splitlines() if line.strip()]
    header = HEADER.fullmatch(lines[0]) if lines else None
    if not header:
        raise ValueError("Use DAX GUIDED [1|3|5|10] or DAX EXACT on the first line.")
    mode = header[1].lower()
    if mode == "exact" and header[2]:
        raise ValueError("DAX EXACT does not accept a boundary adjustment.")
    tolerance = float(header[2] or 3)
    if not 1 <= len(lines) - 1 <= min(limit, MAX_RANGES):
        raise ValueError(f"Provide between 1 and {min(limit, MAX_RANGES)} timestamp ranges.")
    ranges = []
    for i, line in enumerate(lines[1:], 2):
        body, _, title = line.partition("|")
        parts = []
        for piece in body.split("+"):
            match = ROW.fullmatch(piece.strip())
            if not match:
                raise ValueError(f"Invalid range on line {i}; use MM:SS - MM:SS + MM:SS - MM:SS | optional title.")
            start, end = map(timestamp_seconds, match.group(1, 2))
            if not 0 < end - start <= MAX_SECONDS:
                raise ValueError(f"Line {i}: invalid range duration.")
            if parts and start < parts[-1][1]:
                raise ValueError(f"Line {i}: ranges must be chronological and non-overlapping.")
            parts.append((start, end))
        if len(parts) > MAX_RANGES or sum(b-a for a,b in parts) > MAX_SECONDS:
            raise ValueError(f"Line {i}: combined footage must be at most 60 seconds and 20 ranges.")
        ranges.append((parts, title.strip()))
    return mode, tolerance, ranges


def _words(data):
    out = []
    for word in (data or {}).get("words") or []:
        try:
            start, end = float(word["start"]) / 1000, float(word["end"]) / 1000
            if math.isfinite(start) and math.isfinite(end) and 0 <= start < end:
                out.append((start, end, str(word.get("text", "")).strip()))
        except (KeyError, TypeError, ValueError):
            continue
    return sorted(out)


def _align(start, end, words, tolerance, duration):
    # Candidate cuts include sentence edges first, then safe word edges.
    # Never choose a point inside another word (overlapping speaker timestamps).
    def safe(t):
        return not any(a + 1e-6 < t < b - 1e-6 for a, b, _ in words)

    def candidates(target, opening):
        result = []
        if safe(target):
            result.append((target, 1))
        for i, (a, b, token) in enumerate(words):
            t = a if opening else b
            if (opening and t > target) or (not opening and t < target):
                continue
            if abs(t - target) > tolerance or not safe(t):
                continue
            if opening:
                sentence = i == 0 or words[i-1][2].endswith((".", "!", "?")) or a - words[i-1][1] >= .8
            else:
                sentence = token.endswith((".", "!", "?")) or i == len(words)-1 or words[i+1][0] - b >= .8
            result.append((t, 0 if sentence else 1))
        return result

    starts, ends = candidates(start, True), candidates(end, False)
    pairs = [(a, b, sa + sb) for a, sa in starts
             for b, sb in ends
             if 0 <= a < b <= duration and b - a <= MAX_SECONDS and b - a >= min(1.0, end-start)]
    if not pairs:
        raise ValueError("No safe word boundaries within the selected adjustment window.")
    a, b, _ = min(pairs, key=lambda p: (p[2], abs(p[0]-start)+abs(p[1]-end), p[0], p[1]))
    return a, b


def _label(seconds):
    millis = round(seconds * 1000)
    minutes, rem = divmod(millis, 60000)
    sec, ms = divmod(rem, 1000)
    return f"{minutes:02}:{sec:02}" + (f".{ms:03}" if ms else "")


def build_manual_segments(instructions, transcript_data, duration, limit=MAX_RANGES):
    mode, tolerance, ranges = parse_manual_ranges(instructions, limit)
    words = _words(transcript_data)
    if mode == "guided" and not words:
        raise ValueError("Guided timestamps require word-level transcript timings.")
    if not duration or not math.isfinite(duration) or duration <= 0:
        raise ValueError("Source duration is required for manual timestamps.")
    segments = []
    for parts, title in ranges:
        selected = []
        for start, end in parts:
            if end > duration:
                raise ValueError(f"Range {_label(start)}–{_label(end)} exceeds the source duration.")
            a, b = _align(start, end, words, tolerance, duration) if mode == "guided" else (start, end)
            selected.append([a, b])
        if any(selected[i][0] < selected[i-1][1] for i in range(1, len(selected))) or sum(b-a for a,b in selected) > MAX_SECONDS:
            raise ValueError("Guided boundary expansion overlaps another range or exceeds 60 seconds; reduce tolerance or use DAX EXACT.")
        offsets = []
        elapsed = 0.0
        for a, b in selected:
            offsets.append(elapsed)
            elapsed += b-a
        segments.append({
            "start_time": _label(selected[0][0]), "end_time": _label(selected[-1][1]),
            "source_ranges": selected, "keep_ranges": selected,
            "planned": True, "output_offsets": offsets, "range_groups": list(range(len(selected))),
            "max_seconds": MAX_SECONDS, "required": True,
            "text": " ".join(t for a,b in selected for s,e,t in words if s < b and e > a),
            "reasoning": title or "Creator-selected timestamp",
            "hook_title": title or None,
            "workflow_meta": {"burn_hook_title": False},
            "relevance_score": 1.0,
        })
    return segments
