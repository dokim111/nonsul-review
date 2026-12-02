"""File contracts, atomic creation and source extraction."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import tempfile
import zipfile
from decimal import Decimal
from pathlib import Path
from xml.etree import ElementTree as ET


def packed(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True)


def digest(value):
    data = value if isinstance(value, bytes) else packed(value).encode()
    return hashlib.sha256(data).hexdigest()


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def write(path, data):
    """Publish complete new files only. Multiple reviewers cannot silently overwrite one."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = (
        data
        if isinstance(data, str)
        else json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
    )
    with tempfile.NamedTemporaryFile(
        dir=path.parent, delete=False, mode="w", encoding="utf-8"
    ) as f:
        temp = Path(f.name)
        try:
            f.write(text.rstrip() + "\n")
            f.flush()
            os.fsync(f.fileno())
        except BaseException:
            temp.unlink(missing_ok=True)
            raise
    try:
        os.link(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def num(x):
    if type(x) not in (int, float) or not math.isfinite(x):
        raise ValueError(f"finite numeric value required: {x!r}")
    return Decimal(str(x))


class CitationError(ValueError):
    """The requested verbatim evidence is absent from the named source."""


def source_quote(quote, source):
    """Return the original slice; permit whitespace layout differences only."""
    if not isinstance(quote, str) or not quote.strip() or not isinstance(source, str):
        raise CitationError("missing source quote")
    pattern = r"\s+".join(re.escape(part) for part in quote.split())
    match = re.search(pattern, source)
    if match is None:
        raise CitationError("quote not present in source")
    return match.group()


def clean_id(x):
    if not isinstance(x, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,48}", x):
        raise ValueError(f"invalid rubric/level id: {x!r}")
    return x


def validate(r):
    if not isinstance(r, dict) or not isinstance(r.get("problem"), str) or not r["problem"].strip():
        raise ValueError("rubric requires problem text")
    if num(r.get("maximum")) <= 0 or not isinstance(r.get("items"), list) or not r["items"]:
        raise ValueError("positive maximum and nonempty items required")
    names = set()
    total = Decimal(0)
    for item in r["items"]:
        name = clean_id(item["id"])
        if (
            name in names
            or not isinstance(item.get("criterion"), str)
            or not item["criterion"].strip()
        ):
            raise ValueError(f"duplicate item or empty criterion: {name}")
        names.add(name)
        levels = item["levels"]
        if not isinstance(levels, dict) or not 2 <= len(levels) <= 20 or "review" in levels:
            raise ValueError("each criterion needs 2–20 levels; review is reserved")
        for key, level in levels.items():
            clean_id(key)
            if not isinstance(level.get("description"), str) or not level["description"].strip():
                raise ValueError(f"missing descriptor: {name}.{key}")
        points = [num(level["points"]) for level in levels.values()]
        if min(points) != 0 or max(points) <= 0:
            raise ValueError(f"levels must start at zero and allow positive credit: {name}")
        total += max(points)
    if total != num(r["maximum"]):
        raise ValueError(f"rubric item maxima sum to {total}, expected {r['maximum']}")
    return r


def blocks(answer):
    """Strip legacy metadata, including held-out labels, before any model sees text."""
    text = answer.replace("\r\n", "\n").lstrip("\ufeff")
    if text.startswith("---\n"):
        match = re.search(r"^---[ \t]*$", text[4:], flags=re.M)
        if not match:
            raise ValueError("unclosed Markdown metadata")
        text = text[4 + match.end() :]
    return {
        f"b{i:03d}": s.strip()
        for i, s in enumerate(re.split(r"\n\s*\n", text.strip()), 1)
        if s.strip()
    }


def source_text(path):
    path = Path(path)
    ext = path.suffix.lower()
    if ext in {".md", ".txt", ".json", ".yaml", ".yml"}:
        return path.read_text(encoding="utf-8-sig")
    if ext == ".pptx":
        with zipfile.ZipFile(path) as z:
            ns = {
                "p": "http://schemas.openxmlformats.org/presentationml/2006/main",
                "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
            }
            rels = ET.fromstring(z.read("ppt/_rels/presentation.xml.rels"))
            targets = {r.get("Id"): r.get("Target") for r in rels}
            slides = ET.fromstring(z.read("ppt/presentation.xml")).findall("p:sldIdLst/p:sldId", ns)
            pages = []
            for i, slide in enumerate(slides, 1):
                target = targets[slide.get("{" + ns["r"] + "}id")]
                part = target.lstrip("/") if target.startswith("/") else "ppt/" + target
                root = ET.fromstring(z.read(part))
                words = [
                    t.text or ""
                    for t in root.iter("{http://schemas.openxmlformats.org/drawingml/2006/main}t")
                ]
                if not any(x.strip() for x in words):
                    raise ValueError(f"slide {i} has no extracted text; transcribe it first")
                pages.append(f"[slide {i}]\n" + " ".join(words))
            return "\n\n".join(pages)
    if ext == ".pdf":
        try:
            import fitz
        except ImportError as e:
            raise ValueError("PDF requires pip install '.[documents]'") from e
        with fitz.open(path) as pdf:
            pages = [p.get_text(sort=True).strip() for p in pdf]
        if not all(pages):
            raise ValueError("image-only PDF page: run transcribe first")
        return "\n\n".join(f"[page {i}]\n{s}" for i, s in enumerate(pages, 1))
    raise ValueError(f"unsupported text source {ext}")
