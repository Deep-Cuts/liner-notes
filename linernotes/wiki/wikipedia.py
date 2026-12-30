"""English Wikipedia articles, reduced to their prose.

An article is fetched once as rendered HTML (the REST "page html" endpoint,
so templates are already expanded) and kept: its lead, then each section's
heading and paragraphs. Infoboxes, tables, images, citation markers,
navigation boxes and maintenance notices are dropped, and every attribute
but a link's target is removed, so what is stored is safe to show as HTML.

Later, ``revisions`` asks for the current revision of up to 50 articles in
one request, and only articles that changed are fetched again.

Wikipedia's text is licensed CC BY-SA 4.0: the page that shows it credits
the article and the revision it came from.
"""

from __future__ import annotations

import html
import re
import urllib.parse
from html.parser import HTMLParser

from .client import WikiError

REST = "https://en.wikipedia.org/w/rest.php/v1/page/{}/html"
API = "https://en.wikipedia.org/w/api.php"
WIKI = "https://en.wikipedia.org/wiki/"

SKIP_SECTIONS = {
    "references", "notes", "citations", "sources", "bibliography", "external links",
    "see also", "further reading", "footnotes", "works cited", "notes and references",
    "explanatory notes", "general references", "cited works", "reference", "note",
}
SKIP_TAGS = {"head", "title", "script", "style", "link", "meta", "table", "figure", "figcaption", "img",
             "audio", "video", "math", "svg", "noscript", "caption", "gallery", "map",
             "object", "iframe", "input", "button", "form", "sup"}
SKIP_CLASSES = ("navbox", "hatnote", "shortdescription", "metadata", "ambox", "reflist",
                "refbegin", "noprint", "sidebar", "infobox", "thumb", "gallery",
                "mw-references-wrap", "references", "sistersitebox", "portal", "side-box",
                "mw-editsection", "rellink", "mw-empty-elt", "toc", "printfooter",
                "mw-cite-backlink", "error", "mbox", "quotebox", "vertical-navbox",
                "mw-ref", "reference", "noexcerpt", "dablink", "tmulti", "multiimage")
KEEP = {"p": "p", "ul": "ul", "ol": "ol", "li": "li", "i": "i", "em": "i", "b": "b",
        "strong": "b", "blockquote": "blockquote", "br": "br", "dl": "dl", "dt": "dt",
        "dd": "dd", "cite": "i", "q": "q", "a": "a", "sub": "sub", "small": "small",
        "abbr": "abbr", "code": "code", "var": "i", "s": "s"}
VOID = {"br"}
BLOCK = {"p", "ul", "ol", "li", "blockquote", "dl", "dt", "dd"}


def page_url(title: str) -> str:
    return WIKI + urllib.parse.quote(title.replace(" ", "_"), safe="!$&'()*+,;=:@/")


def revision_url(title: str, revid: int | None) -> str:
    if not revid:
        return page_url(title)
    return (f"https://en.wikipedia.org/w/index.php?title="
            f"{urllib.parse.quote(title.replace(' ', '_'))}&oldid={int(revid)}")


class _Reducer(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.sections: list[dict] = [{"title": "", "level": 1, "parts": []}]
        self.skip_depth = 0  # >0 while inside a dropped element
        self.stack: list[tuple[str, bool, str | None]] = []  # (tag, skipping, emitted)
        self.heading: list[str] | None = None
        self.heading_level = 0
        self.skip_section = False
        self.skip_level = 0
        self.blocks = 0  # paragraphs, lists and quotes open around the text

    # -- helpers --
    @property
    def out(self) -> list[str]:
        return self.sections[-1]["parts"]

    def _drops(self, tag: str, attrs: dict) -> bool:
        if tag in SKIP_TAGS:
            return True
        cls = attrs.get("class") or ""
        if cls and any(c in cls.split() for c in SKIP_CLASSES):
            return True
        typeof = attrs.get("typeof") or ""
        if "mw:Extension/templatestyles" in typeof or "mw:Extension/references" in typeof:
            return True
        if attrs.get("role") in ("navigation", "note", "presentation") and tag != "a":
            return True
        style = (attrs.get("style") or "").replace(" ", "").lower()
        if "display:none" in style:
            return True
        return False

    # -- parser hooks --
    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        if tag in VOID or tag in ("img", "meta", "link", "input", "br", "wbr", "hr"):
            if tag == "br" and not self.skip_depth and self.heading is None and not self.skip_section:
                self.out.append("<br>")
            return
        if self.skip_depth:
            self.stack.append((tag, True, None))
            self.skip_depth += 1
            return
        if tag in ("h2", "h3", "h4", "h5", "h6"):
            self.heading = []
            self.heading_level = int(tag[1])
            self.stack.append((tag, False, None))
            return
        if self._drops(tag, a):
            self.stack.append((tag, True, None))
            self.skip_depth = 1
            return
        if self.heading is not None or self.skip_section:
            self.stack.append((tag, False, None))
            return
        out_tag = KEEP.get(tag)
        if out_tag == "a":
            href = a.get("href", "")
            rel = a.get("rel", "")
            if "mw:WikiLink" in rel and href.startswith("./"):
                title = urllib.parse.unquote(href[2:].split("#", 1)[0]).replace("_", " ")
                if ":" in title.split(" ", 1)[0] and title.split(":", 1)[0] in (
                        "File", "Image", "Category", "Special", "Help", "Wikipedia", "Template",
                        "Portal", "Talk", "User"):
                    self.stack.append((tag, False, None))
                    return
                self.out.append(f'<a href="{html.escape(page_url(title))}" '
                                f'data-wiki="{html.escape(title)}">')
                self.stack.append((tag, False, "a"))
                return
            if href.startswith(("http://", "https://")) and "mw:ExtLink" in rel:
                self.out.append(f'<a href="{html.escape(href)}">')
                self.stack.append((tag, False, "a"))
                return
            self.stack.append((tag, False, None))
            return
        if out_tag:
            self.out.append(f"<{out_tag}>")
            self.blocks += out_tag in BLOCK
            self.stack.append((tag, False, out_tag))
            return
        self.stack.append((tag, False, None))

    def handle_endtag(self, tag):
        if not self.stack:
            return
        # Close up to the matching tag (Parsoid output is well formed, but be safe).
        idx = None
        for i in range(len(self.stack) - 1, -1, -1):
            if self.stack[i][0] == tag:
                idx = i
                break
        if idx is None:
            return
        while len(self.stack) > idx:
            t, skipping, emitted = self.stack.pop()
            if skipping:
                self.skip_depth = max(0, self.skip_depth - 1)
                continue
            if t in ("h2", "h3", "h4", "h5", "h6") and self.heading is not None:
                title = re.sub(r"\s+", " ", "".join(self.heading)).strip()
                level = self.heading_level
                self.heading = None
                if self.skip_section and level > self.skip_level:
                    continue
                self.skip_section = title.lower() in SKIP_SECTIONS
                self.skip_level = level if self.skip_section else 0
                if not self.skip_section:
                    self.sections.append({"title": title, "level": level, "parts": []})
                continue
            if emitted:
                self.out.append(f"</{emitted}>")
                self.blocks -= emitted in BLOCK

    def handle_data(self, data):
        if self.skip_depth:
            return
        if self.heading is not None:
            self.heading.append(data)
            return
        if self.skip_section or not self.blocks:  # loose text is a box's title, not prose
            return
        self.out.append(html.escape(data, quote=False))


def _tidy(parts: list[str]) -> str:
    s = "".join(parts)
    s = re.sub(r"[ \t\r\n]+", " ", s)
    # Empty elements left behind by dropped content.
    for _ in range(3):
        s = re.sub(r"<(p|i|b|li|ul|ol|blockquote|dd|dt|dl|q|sub|small|abbr|code|s)>\s*</\1>", "", s)
        s = re.sub(r'<a href="[^"]*"(?: data-wiki="[^"]*")?>\s*</a>', "", s)
    s = re.sub(r"\s+([,.;:!?)])", r"\1", s)
    s = re.sub(r"\(\s*\)", "", s)
    s = re.sub(r"\s*<br>\s*(?=</p>)", "", s)
    s = re.sub(r">\s+<(/?)(p|ul|ol|li|blockquote|dl|dt|dd)>", r"><\1\2>", s)
    s = re.sub(r"<(p|li|dd|dt|blockquote)>\s+", r"<\1>", s)
    s = re.sub(r"\s+</(p|li|dd|dt|blockquote)>", r"</\1>", s)
    # Text that sat directly in a section, outside any paragraph.
    s = s.strip()
    if s and not s.startswith("<"):
        s = "<p>" + s
        if not s.endswith(">"):
            s += "</p>"
    return s.strip()


def mend(body: str) -> str:
    """A section kept by a version before 2027, without the text it kept from outside any paragraph
    or list: a review box's title ("<p>Reception <p>Reception for Mega Man X2 was")."""
    out, depth, begun = [], 0, 0
    for token in re.findall(r"<[^>]+>|[^<]+", body):
        m = re.match(r"<(/?)(\w+)", token)
        block = m is not None and m[2] in BLOCK
        if block and not m[1]:
            if depth == 1 and out[begun] == "<p>":  # nothing opens inside a paragraph: this one was made up
                del out[begun:]
                depth = 0
            if not depth:
                begun = len(out)
            depth += 1
        if depth:
            out.append(token)
        if block and m[1] and depth:
            depth -= 1
    return "".join(out)


def word_count(html_text: str) -> int:
    return len(re.sub(r"<[^>]+>", " ", html_text).split())


def reduce(page_html: str) -> dict:
    """Parsoid HTML -> {lead, sections: [{title, level, html}], words}."""
    r = _Reducer()
    r.feed(page_html)
    r.close()
    lead = _tidy(r.sections[0]["parts"])
    sections = []
    for sec in r.sections[1:]:
        body = _tidy(sec["parts"])
        sections.append({"title": sec["title"], "level": sec["level"], "html": body})
    # Drop headings that ended up with nothing under them and no subsections.
    kept = []
    for i, sec in enumerate(sections):
        has_children = any(s["level"] > sec["level"] for s in sections[i + 1:i + 2])
        if sec["html"] or has_children:
            kept.append(sec)
    words = word_count(lead) + sum(word_count(s["html"]) for s in kept)
    return {"lead": lead, "sections": kept, "words": words}


class _Infobox(HTMLParser):
    """The rows of a page's first infobox as (label, text): a th.infobox-label beside its
    td.infobox-data. References, styles and hidden rows go; list items and line breaks become
    "; " so a list of chips reads as one line."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.depth = 0  # tables deep inside the infobox; 0 before it, -1 after
        self.cell: str | None = None  # "label" or "data" while inside one
        self.skip = 0
        self.label: list[str] = []
        self.data: list[str] = []
        self.rows: list[tuple[str, str]] = []

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        cls = a.get("class", "").split()
        if self.depth < 0:
            return
        if self.depth == 0:
            if tag == "table" and "infobox" in cls:
                self.depth = 1
            return
        if tag == "table":
            self.depth += 1
        if self.skip or tag in ("style", "script", "sup") or "reference" in cls or "infobox-hiddenrow" in cls \
                or "display:none" in a.get("style", "").replace(" ", ""):
            if tag not in VOID:
                self.skip += 1
            return
        if tag == "th" and "infobox-label" in cls:
            self.cell, self.label = "label", []
        elif tag == "td" and "infobox-data" in cls:
            self.cell, self.data = "data", []
        elif tag in ("br", "li") and self.cell == "data":
            self.data.append("; ")

    def handle_endtag(self, tag):
        if self.depth <= 0:
            return
        if self.skip:
            if tag not in VOID:
                self.skip -= 1
            return
        if tag == "table":
            self.depth -= 1
            if self.depth == 0:
                self.depth = -1
            return
        if tag == "td" and self.cell == "data":
            label = " ".join("".join(self.label).split())
            text = re.sub(r"\s*;\s*(;\s*)*", "; ", " ".join("".join(self.data).split())).strip("; ")
            if label and text:
                self.rows.append((label, text))
            self.cell = None

    def handle_data(self, data):
        if self.depth > 0 and not self.skip:
            if self.cell == "label":
                self.label.append(data)
            elif self.cell == "data":
                self.data.append(data)


def infobox(page_html: str) -> list[tuple[str, str]]:
    """The first infobox of a Parsoid page as [(label, text)], in order."""
    p = _Infobox()
    p.feed(page_html)
    p.close()
    return p.rows


def fetch(client, title: str, with_infobox: bool = False) -> dict:
    """Fetch and reduce one article. Returns the reduced article plus title
    and revid, and its infobox's rows when asked."""
    url = REST.format(urllib.parse.quote(title.replace(" ", "_"), safe=""))
    body, headers = client.get(url, accept="text/html; charset=utf-8")
    page = body.decode("utf-8", "replace")
    revid = headers.get("content-revision-id")
    if not revid:
        m = re.search(r'about="[^"]*/revision/(\d+)"', page[:4000])
        revid = m.group(1) if m else None
    if not revid:
        raise WikiError(f"no article in the answer for {title}")
    m = re.search(r'<link rel="dc:isVersionOf" href="//en\.wikipedia\.org/wiki/([^"]+)"', page[:6000])
    final = urllib.parse.unquote(m.group(1)).replace("_", " ") if m else title
    doc = reduce(page)
    if with_infobox:
        doc["infobox"] = infobox(page)
    doc["title"] = final
    doc["revid"] = int(revid) if revid and str(revid).isdigit() else None
    return doc


def revisions(client, titles: list[str]) -> dict[str, int | None]:
    """Current revision id for each title (None when the page is gone)."""
    out: dict[str, int | None] = {}
    titles = list(dict.fromkeys(t for t in titles if t))
    for i in range(0, len(titles), 50):
        batch = titles[i:i + 50]
        doc = client.json(API, {
            "action": "query", "format": "json", "formatversion": "2", "prop": "info",
            "titles": "|".join(batch), "redirects": "1", "maxlag": "5"})
        q = doc.get("query", {})
        back: dict[str, list[str]] = {t: [t] for t in batch}  # a page -> the titles that lead to it
        for n in q.get("normalized", []):
            back.setdefault(n["to"], []).extend(back.get(n["from"], [n["from"]]))
        for rd in q.get("redirects", []):
            back.setdefault(rd["to"], []).extend(back.get(rd["from"], [rd["from"]]))
        for p in q.get("pages", []):
            for src in back.get(p.get("title"), [p.get("title")]):
                out[src] = None if p.get("missing") or p.get("invalid") else p.get("lastrevid")
        for t in batch:
            out.setdefault(t, None)
    return out
