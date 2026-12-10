"""Small deterministic Dax glossary. Never modifies the archived transcript."""
import re
import os
from .gear_knowledge import correct as correct_gear

CANONICAL = {x.casefold(): x for x in (
    "FIFINE", "AMX3", "AM8", "Elgato", "Lightstream", "Xsolla", "OBS", "PS5", "XLR",
)}
def correct_words(words, title=""):
    if os.getenv("DAX_CAPTION_GLOSSARY","true").lower() not in ("true","1","on"):
        return words
    output = [dict(w) for w in words]
    tokens = [str(w.get("text","")) for w in output]
    for i, token in enumerate(tokens):
        match = re.fullmatch(r"(\W*)([\w-]+)(\W*)", token)
        if not match:
            continue
        pre, body, post = match.groups()
        corrected = CANONICAL.get(body.casefold(),body)
        before = " ".join(tokens[max(0,i-3):i]).lower()
        after = " ".join(tokens[i+1:i+4]).lower()
        # Only strong local cues. "heavy bass" alone is genuinely ambiguous.
        if body.lower() == "bass" and (
            re.search(r"\b(?:stand|weighted|metal|rubber|desk|stable|sturdy)\s*$",before)
            or re.match(r"\s*(?:of (?:the |this )?stand|plate|weight|of (?:the |this )?microphone stand)\b",after)
        ):
            corrected = "base"
        elif body.lower() == "base" and (
            re.search(r"\b(?:deep|low-end|boosted|more|less)\s*$",before)
            and re.search(r"\b(?:sound|audio|frequency|frequencies|treble|eq|response)\b",before+" "+after)
            or re.match(r"\s*(?:frequencies|frequency|response|boost)\b",after)
        ):
            corrected = "bass"
        output[i]["text"] = pre+corrected+post
    # Correct contiguous word spans only when the number of timed tokens stays identical.
    # This preserves every original word timestamp and never mutates the archive.
    i = 0
    while i < len(output):
        for n in range(min(6, len(output)-i), 0, -1):
            span = [str(w.get('text','')) for w in output[i:i+n]]
            if any(not t.strip() or len(t.strip().split()) != 1 for t in span):
                continue
            fixed = correct_gear(' '.join(t.strip() for t in span)).split()
            if len(fixed) == n and fixed != [t.strip() for t in span]:
                for j, token in enumerate(fixed):
                    original = span[j]
                    output[i+j]['text'] = original[:len(original)-len(original.lstrip())] + token + original[len(original.rstrip()):]
                i += n
                break
        else:
            i += 1
    return output

def correct_title(title):
    if os.getenv("DAX_CAPTION_GLOSSARY","true").lower() not in ("true","1","on"):
        return title
    title = re.sub(r"\b(?:heavy|weighted|metal|sturdy)\s+bass(?=\s*(?:&|and)\s*[^|]{0,40}\bstand\b)",
                   lambda m: re.sub(r"bass$", "Base" if m.group().endswith("Bass") else "base",m.group(),flags=re.I),title,flags=re.I)
    return correct_gear(re.sub(r"\b[\w-]+\b",lambda m: CANONICAL.get(m.group().casefold(),m.group()),title))
