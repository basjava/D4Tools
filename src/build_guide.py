"""Extract and normalize build introductions / guide notes across planner formats."""
import html
from html.parser import HTMLParser
import re


_SECTION_LABELS = {
    "overview": ("构筑简介", "Overview"),
    "intro": ("构筑简介", "Intro"),
    "strengths": ("优势与劣势", "Strengths & Weaknesses"),
    "variantoverview": ("变体说明", "Variant Notes"),
    "variant_notes": ("变体说明", "Variant Notes"),
    "equipment": ("装备说明", "Equipment"),
    "gear": ("装备说明", "Equipment"),
    "skills": ("技能与专精", "Skills"),
    "paragon": ("巅峰说明", "Paragon"),
    "mercenary": ("雇佣兵", "Mercenary"),
    "warplans": ("战争计划", "War Plans"),
    "filters": ("过滤器", "Loot Filters"),
    "faq": ("常见问题", "FAQ"),
    "changelog": ("更新日志", "Changelog"),
    "video": ("视频攻略", "Video Guide"),
    "notes": ("作者说明", "Build Notes"),
}

_BLOCK_TAGS = frozenset({
    "p", "div", "section", "article", "blockquote", "pre",
    "h1", "h2", "h3", "h4", "h5", "h6", "tr", "ul", "ol",
})


class _HtmlTextParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts = []
        self._skip_depth = 0
        self._link_href = None
        self._link_start = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in ("script", "style"):
            self._skip_depth += 1
            return
        if self._skip_depth:
            return
        if tag == "br":
            self.parts.append("\n")
        elif tag == "hr":
            self.parts.append("\n\n")
        elif tag == "li":
            self._ensure_newline()
            self.parts.append("• ")
        elif tag in _BLOCK_TAGS:
            self._ensure_newline(blank=tag in ("h1", "h2", "h3", "h4", "h5", "h6"))
        elif tag == "a":
            href = dict(attrs).get("href") or ""
            if href.startswith(("http://", "https://")):
                self._link_href = href.strip()
                self._link_start = len(self.parts)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in ("script", "style"):
            self._skip_depth = max(0, self._skip_depth - 1)
            return
        if self._skip_depth:
            return
        if tag == "a" and self._link_href:
            anchor_text = "".join(self.parts[self._link_start:]).strip()
            href = self._link_href
            self._link_href = None
            if href and href not in anchor_text:
                self.parts.append(f" ({href})" if anchor_text else href)
        elif tag == "li" or tag in _BLOCK_TAGS:
            self._ensure_newline()

    def handle_data(self, data):
        if self._skip_depth or not data:
            return
        self.parts.append(data)

    def _ensure_newline(self, blank=False):
        if not self.parts:
            return
        tail = "".join(self.parts[-2:])
        if blank:
            if not tail.endswith("\n\n"):
                self.parts.append("\n" if tail.endswith("\n") else "\n\n")
        elif not tail.endswith("\n"):
            self.parts.append("\n")


def normalize_guide_text(text):
    """Collapse noisy whitespace while preserving readable paragraphs and bullets."""
    if not text:
        return ""
    cleaned = html.unescape(str(text)).replace("\r\n", "\n").replace("\r", "\n").replace("\xa0", " ")
    lines = []
    for raw_line in cleaned.split("\n"):
        line = re.sub(r"[ \t]{2,}", " ", raw_line).strip()
        lines.append(line)
    text_out = "\n".join(lines)
    text_out = re.sub(r"\n{3,}", "\n\n", text_out)
    return text_out.strip()


def html_to_text(raw):
    """Convert rich HTML or plain text into clean multi-line paragraphs/bullets."""
    if not raw:
        return ""
    text = str(raw)
    if "<" not in text or ">" not in text:
        return normalize_guide_text(text)
    parser = _HtmlTextParser()
    parser.feed(text)
    parser.close()
    return normalize_guide_text("".join(parser.parts))


def lexical_to_text(node):
    """Extract readable plain text from a Maxroll Lexical rich-text JSON object."""
    if not node:
        return ""
    if isinstance(node, str):
        return html_to_text(node)
    if not isinstance(node, dict):
        return ""
    root = node.get("root") if "root" in node else node

    def walk(item):
        if not isinstance(item, dict):
            return ""
        ntype = str(item.get("type") or "")
        if ntype == "text":
            return str(item.get("text") or "")
        if ntype == "embed":
            return str(item.get("text") or "")
        if ntype == "linebreak":
            return "\n"
        children = item.get("children") or ()
        inner = "".join(walk(child) for child in children)
        if ntype == "link":
            url = str(item.get("url") or "").strip()
            text = inner.strip()
            if url.startswith(("http://", "https://")) and url not in text:
                return f"{text} ({url})" if text else url
            return inner
        if ntype == "listitem":
            stripped = inner.strip()
            return f"• {stripped}\n" if stripped else ""
        if ntype in ("paragraph", "heading", "quote", "code"):
            stripped = inner.strip()
            return f"{stripped}\n" if stripped else "\n"
        if ntype in ("list", "root"):
            return f"{inner}\n"
        return inner

    return normalize_guide_text(walk(root))


def localize_section_title(raw_title, english=False):
    """Translate canonical section keys while keeping author-written titles intact."""
    key = re.sub(r"[^a-z0-9_]+", "", str(raw_title or "").strip().lower())
    if key in _SECTION_LABELS:
        zh, en = _SECTION_LABELS[key]
        return en if english else zh
    return str(raw_title or "").strip()


def _dedupe_sections(sections):
    out = []
    seen = set()
    for title, body in sections:
        clean_body = normalize_guide_text(body)
        if not clean_body:
            continue
        clean_title = str(title or "").strip() or "overview"
        sig = (clean_title.lower(), clean_body)
        if sig in seen:
            continue
        seen.add(sig)
        out.append((clean_title, clean_body))
    return tuple(out)


def extract_d2core_guide(build, variant):
    """Merge D2Core build-level buildGuide and variant-level guideSections into clean sections."""
    sections = []
    variant_map = {}
    for entry in (variant.get("guideSections") or ()) if isinstance(variant, dict) else ():
        if not isinstance(entry, dict):
            continue
        sid = str(entry.get("id") or "").strip()
        text = html_to_text(entry.get("content"))
        if sid and text:
            variant_map[sid] = text

    guide_obj = build.get("buildGuide") if isinstance(build, dict) else None
    used_variant_ids = set()
    if isinstance(guide_obj, dict) and isinstance(guide_obj.get("sections"), list):
        for sec in guide_obj["sections"]:
            if not isinstance(sec, dict):
                continue
            sid = str(sec.get("id") or "").strip()
            title = str(sec.get("title") or sid or "overview").strip()
            scope = str(sec.get("scope") or "").lower()
            if scope == "variant":
                body = variant_map.get(sid) or html_to_text(sec.get("content"))
                if sid:
                    used_variant_ids.add(sid)
            else:
                body = html_to_text(sec.get("content")) or variant_map.get(sid, "")
            if body:
                sections.append((title, body))

    for sid, body in variant_map.items():
        if sid not in used_variant_ids:
            sections.append((sid, body))

    if not sections and isinstance(build, dict):
        fallback = html_to_text(build.get("desc")) or html_to_text(build.get("description"))
        if fallback:
            sections.append(("overview", fallback))

    combined = "\n".join(body for _t, body in sections)
    for src in (variant, build):
        video = str(src.get("video") or "").strip() if isinstance(src, dict) else ""
        if video.startswith(("http://", "https://")) and video not in combined:
            sections.append(("video", video))
            combined += "\n" + video
            break

    return _dedupe_sections(sections)


def extract_maxroll_guide(data, profile):
    """Extract Maxroll globalNotes + per-profile widgetNotes into clean sections."""
    sections = []
    global_notes = data.get("globalNotes") if isinstance(data, dict) else None
    if isinstance(global_notes, dict):
        for key, value in global_notes.items():
            text = lexical_to_text(value)
            if text:
                sections.append((str(key), text))
    elif isinstance(global_notes, str):
        text = html_to_text(global_notes)
        if text:
            sections.append(("intro", text))

    widget_notes = profile.get("widgetNotes") if isinstance(profile, dict) else None
    if isinstance(widget_notes, dict):
        order = ("intro", "overview", "equipment", "skills", "paragon", "mercenary", "warPlans")
        keys = [k for k in order if k in widget_notes] + [k for k in widget_notes if k not in order]
        for key in keys:
            text = lexical_to_text(widget_notes.get(key))
            if text:
                sections.append((str(key), text))
    return _dedupe_sections(sections)


def extract_d4builds_guide(build_doc, variant=None):
    """Extract and clean D4Builds notes markup (**Title**, ~Item~, #[url][label]#)."""
    raw = ""
    if isinstance(variant, dict) and isinstance(variant.get("notes"), str) and variant["notes"].strip():
        raw = variant["notes"]
    elif isinstance(build_doc, dict):
        raw = str(build_doc.get("notes") or build_doc.get("description") or "")
    if not raw.strip():
        return ()

    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    # Convert D4Builds #[https://...][Label]# links.
    text = re.sub(
        r"#\[(https?://[^\]\s]+)\]\[([^\]]+)\]#",
        lambda m: f"{m[2].strip()} ({m[1].strip()})" if m[2].strip() and m[2].strip() != m[1].strip() else m[1].strip(),
        text,
    )
    # Convert ~Skill / Item~ inline highlights.
    text = re.sub(r"~([^~\n]+)~", r"「\1」", text)

    sections = []
    current_title = "intro"
    buf = []
    for line in text.split("\n"):
        stripped = line.strip()
        heading_match = re.fullmatch(r"\*\*([^*]{1,60})\*\*:?", stripped)
        if heading_match:
            if any(entry.strip() for entry in buf):
                sections.append((current_title, "\n".join(buf)))
            current_title = heading_match[1].strip()
            buf = []
        else:
            clean_line = re.sub(r"\*\*([^*]+)\*\*", r"\1", stripped)
            buf.append(clean_line)
    if any(entry.strip() for entry in buf):
        sections.append((current_title, "\n".join(buf)))
    return _dedupe_sections(sections)


def extract_generic_guide(document, variant=None):
    """Extract build intro/description from Mobalytics or InfinityBuilds payloads."""
    sections = []
    fields = (
        ("overview", ("description", "summary", "intro", "overview")),
        ("notes", ("notes", "authorNotes", "guide", "content")),
    )
    for src, prefix in ((document, ""), (variant, "variant_notes")):
        if not isinstance(src, dict):
            continue
        for default_title, keys in fields:
            for key in keys:
                val = src.get(key)
                if isinstance(val, str) and val.strip():
                    cleaned = html_to_text(val)
                    if cleaned:
                        sections.append((prefix or default_title, cleaned))
                elif isinstance(val, dict) and "root" in val:
                    cleaned = lexical_to_text(val)
                    if cleaned:
                        sections.append((prefix or default_title, cleaned))
    return _dedupe_sections(sections)
