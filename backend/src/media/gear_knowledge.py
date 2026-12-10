"""Local canonical gear vocabulary, sourced from the Notion Gear Library.
No network calls, no fuzzy replacement of model numbers, no mutation of source transcripts.
"""
import json
import re
from pathlib import Path
from functools import lru_cache

@lru_cache(maxsize=1)
def items():
    data=json.loads(Path(__file__).with_name("gear_names.json").read_text(encoding="utf-8"))
    return tuple(x for x in data["items"] if isinstance(x.get("name"),str) and x["name"].strip())

def relevant(text="", video="", limit=16):
    text=str(text)
    found=[]
    for item in items():
        name=item["name"]
        direct=bool(re.search(r"(?<!\w)"+re.escape(name)+r"(?!\w)",text,re.I))
        brand=item.get("brand","")
        brand_match=bool(len(brand)>=4 and re.search(r"(?<!\w)"+re.escape(brand)+r"(?!\w)",text,re.I))
        linked=bool(video and item.get("video")==video)
        if linked or direct or brand_match:
            found.append((3*linked+2*direct+brand_match,name))
    return list(dict.fromkeys(n for _,n in sorted(found,key=lambda x:(-x[0],x[1].casefold()))))[:limit]

# Only explicit, distinctive aliases. Never guess a different product model.
ALIASES=(
    (r"\bRazer\s+(?:Keo|Kio|Kyo)\b","Razer Kiyo"),
    (r"\b(?:Keo|Kio|Kyo)(?=\s+V2(?:\b|X\b))","Kiyo"),
    (r"\bElgato\s+Face\s+Cam\b","Elgato Facecam"),
    (r"\bSure\s+(?=SM7B\b|MV7\b)","Shure "),
    (r"\bFidu(?:ce|ci)?\s+(?=SL40\b)","FDUCE "),
)
@lru_cache(maxsize=1)
def canonical_pattern():
    # Multiword names and distinctive mixed letter/digit model tokens only.
    # Exclude conflicts rather than choose an arbitrary spelling.
    groups={}
    for item in items():
        name=item["name"].strip()
        if len(name)>120 or "\n" in name:
            continue
        brand=item.get("brand","").strip()
        # Single common words and generic descriptive names are not replacements.
        if not (" " in name and brand and name.casefold().startswith(brand.casefold()+" ") and brand.casefold() not in {"generic","unknown","nogear","generic/unbranded"}) and not (re.fullmatch(r"[A-Za-z0-9-]+",name) and re.search(r"[A-Za-z]",name) and re.search(r"\d",name)):
            continue
        groups.setdefault(name.casefold(),set()).add(name)
    mapping={k:next(iter(v)) for k,v in groups.items() if len(v)==1}
    pattern=re.compile(r"(?<!\w)(?:"+"|".join(re.escape(k) for k in sorted(mapping,key=len,reverse=True))+r")(?!\w)",re.I) if mapping else None
    return pattern,mapping

def correct(text):
    text=str(text)
    for pattern,replacement in ALIASES:
        text=re.sub(pattern,replacement,text,flags=re.I)
    pattern,mapping=canonical_pattern()
    return pattern.sub(lambda m:mapping.get(m.group().casefold(),m.group()),text) if pattern else text

def context(text="",video=""):
    names=relevant(correct(text),video)
    return "Canonical gear spellings (reference only; never introduce unspoken products): "+json.dumps(names,ensure_ascii=False) if names else ""
