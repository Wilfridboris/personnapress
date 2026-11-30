"""Render LinkedIn Document content into a multi-slide PDF (Story 28.9).

Pure Python and deterministic: ``pydyf`` (BSD-3-Clause) writes the PDF and
``fontTools`` (MIT) reads metrics and subsets the bundled Geist Regular font
(SIL Open Font License 1.1, ``app/assets/fonts``). No system libraries, no
headless browser, no Pillow. The same content renders the same bytes on every
machine (fixed font, fixed layout, no timestamps in the file).

Layout is a restrained take on the app's Paper Style: a paper background, a
white card with a 1.5pt ink border and a hard 4pt offset ink shadow, square
corners, ink headings and body text, a graphite page label, and a short
highlighter bar under each heading. Page 1 is the cover (the document title); each slide follows on
its own page.

Text never overflows: every line is measured with the font's advance widths
and wrapped to the card width. A slide that does not fit shrinks its heading
and body type within fixed floors; if it still does not fit at the floors, its
body continues on the next page. The total is capped at
``platform_limits.document_page_limit()`` pages and the file at
``LINKEDIN_DOCUMENT_MAX_BYTES``; past either the render fails with a plain
``DocumentRenderError``.

Glyphs: text is NFKC-normalized, control characters are dropped, and common
typographic marks without a glyph are mapped to plain ones. Any character the
font still cannot draw (for example Chinese, Japanese, Korean, Arabic, or
emoji; Geist covers Latin and Cyrillic) is drawn as a question mark and
counted in ``RenderedDocument.replaced_characters`` so the review surface can
say so plainly. The fixed text the renderer adds is only page numbers.
"""
from __future__ import annotations

import hashlib
import io
import json
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import pydyf
from fontTools import subset as ft_subset
from fontTools.ttLib import TTFont

from app.services.platform_limits import (
    LINKEDIN_DOCUMENT_MAX_BYTES,
    document_page_limit,
)

FONT_PATH = Path(__file__).resolve().parent.parent / "assets" / "fonts" / "Geist-Regular.ttf"

# Page geometry in PDF points: 4:5 portrait (1080 x 1350 px at 2x), the
# carousel shape LinkedIn shows full width in the feed.
PAGE_WIDTH = 540.0
PAGE_HEIGHT = 675.0
MARGIN = 36.0
SHADOW_OFFSET = 4.0
CARD_BORDER = 1.5
CARD_PADDING = 32.0

# Paper Style palette (frontend/app/globals.css), as 0..1 RGB.
PAPER = (0xF9 / 255, 0xF9 / 255, 0xF6 / 255)
INK = (0x11 / 255, 0x11 / 255, 0x11 / 255)
GRAPHITE = (0x55 / 255, 0x55 / 255, 0x55 / 255)
HIGHLIGHTER = (0xFF / 255, 0xF1 / 255, 0xB8 / 255)
WHITE = (1.0, 1.0, 1.0)

# Type scale: (start size, floor) in points. Headings shrink before the body.
COVER_TITLE_SIZES = (40.0, 24.0)
SLIDE_TITLE_SIZES = (30.0, 20.0)
BODY_SIZES = (19.0, 14.0)
LABEL_SIZE = 10.0
LINE_HEIGHT = 1.3
HEADING_GAP = 14.0
HIGHLIGHT_BAR = (56.0, 6.0)

REPLACEMENT_CHAR = "?"
# Marks with a plain stand-in when the font has no glyph for them.
_FALLBACKS = {
    "\u2010": "-", "\u2011": "-", "\u2012": "-", "\u2212": "-",
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'",
    "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"',
    "\u2026": "...", "\u00a0": " ", "\u2007": " ", "\u202f": " ",
    "\u2022": "-", "\u00b7": "-",
}


class DocumentRenderError(Exception):
    """A render that cannot produce a publishable PDF; ``str()`` is plain language."""


@dataclass(frozen=True)
class SlideText:
    title: str
    body: str = ""


@dataclass(frozen=True)
class RenderedDocument:
    pdf: bytes
    page_count: int
    replaced_characters: int
    sha256: str


@dataclass
class _Line:
    text: str
    size: float
    color: tuple[float, float, float]
    bold: bool


class _Font:
    """Metrics and glyph lookup for the bundled font (cached per process)."""

    def __init__(self, path: Path):
        self.path = path
        self.font = TTFont(str(path), lazy=False)
        self.cmap = self.font.getBestCmap()
        self.units_per_em = self.font["head"].unitsPerEm
        self.hmtx = self.font["hmtx"]
        self.glyph_order = self.font.getGlyphOrder()
        os2 = self.font["OS/2"]
        self.ascent = os2.sTypoAscender
        self.descent = os2.sTypoDescender
        self.cap_height = getattr(os2, "sCapHeight", self.ascent) or self.ascent
        self.bbox = [self.font["head"].xMin, self.font["head"].yMin,
                     self.font["head"].xMax, self.font["head"].yMax]

    def has(self, ch: str) -> bool:
        return ord(ch) in self.cmap

    def advance(self, ch: str) -> int:
        name = self.cmap.get(ord(ch))
        if name is None:
            name = self.cmap.get(ord(REPLACEMENT_CHAR))
        return self.hmtx[name][0] if name else 0

    def width(self, text: str, size: float) -> float:
        return sum(self.advance(ch) for ch in text) * size / self.units_per_em


@lru_cache(maxsize=1)
def _font() -> _Font:
    return _Font(FONT_PATH)


def clean_text(text: str, font: _Font | None = None) -> tuple[str, int]:
    """Normalize ``text`` for drawing; return it with the count of replaced glyphs.

    Newlines are kept (paragraph breaks); other control characters are dropped;
    tabs become spaces; marks without a glyph use a plain stand-in; anything
    still missing becomes a question mark and is counted.
    """
    font = font or _font()
    text = unicodedata.normalize("NFKC", text or "").replace("\r\n", "\n").replace("\r", "\n")
    out: list[str] = []
    replaced = 0
    for ch in text:
        if ch == "\n":
            out.append(ch)
            continue
        if ch == "\t":
            ch = " "
        category = unicodedata.category(ch)
        if category in ("Cc", "Cf", "Cs", "Co", "Cn") and ch != " ":
            # Control, format (zero-width joiners, variation selectors), and
            # unassigned code points draw nothing.
            continue
        if font.has(ch):
            out.append(ch)
            continue
        fallback = _FALLBACKS.get(ch)
        if fallback is not None and all(font.has(c) for c in fallback):
            out.append(fallback)
            continue
        out.append(REPLACEMENT_CHAR)
        replaced += 1
    return "".join(out), replaced


def wrap_text(text: str, size: float, max_width: float, font: _Font | None = None) -> list[str]:
    """Wrap ``text`` to lines no wider than ``max_width`` at ``size``.

    Paragraphs (newlines) are kept; blank lines between paragraphs collapse to
    one. A word wider than the line is broken by character, so no line can
    ever overflow.
    """
    font = font or _font()
    lines: list[str] = []
    paragraphs = text.split("\n")
    for p_index, paragraph in enumerate(paragraphs):
        words = paragraph.split()
        if not words:
            if lines and lines[-1] != "" and p_index < len(paragraphs) - 1:
                lines.append("")
            continue
        current = ""
        for word in words:
            candidate = f"{current} {word}" if current else word
            if font.width(candidate, size) <= max_width:
                current = candidate
                continue
            if current:
                lines.append(current)
                current = ""
            # The word alone may still be too wide: break it by character.
            piece = ""
            for ch in word:
                if font.width(piece + ch, size) <= max_width or not piece:
                    piece += ch
                else:
                    lines.append(piece)
                    piece = ch
            current = piece
        if current:
            lines.append(current)
    while lines and lines[-1] == "":
        lines.pop()
    return lines


def _line_height(size: float) -> float:
    return size * LINE_HEIGHT


def _block_height(lines: list[str], size: float) -> float:
    return len(lines) * _line_height(size)


def _sizes(start: float, floor: float) -> list[float]:
    sizes: list[float] = []
    size = start
    while size >= floor - 1e-6:
        sizes.append(round(size, 1))
        size -= 1.0
    return sizes


@dataclass
class _Page:
    label: str
    title_lines: list[str]
    title_size: float
    body_lines: list[str]
    body_size: float
    cover: bool = False


def _inner_box() -> tuple[float, float, float, float]:
    """Return (x, y_top, width, height) of the text area inside the card."""
    card_x = MARGIN
    card_w = PAGE_WIDTH - 2 * MARGIN - SHADOW_OFFSET
    card_top = PAGE_HEIGHT - MARGIN - 18.0  # room for the page label above the card
    card_h = card_top - MARGIN - SHADOW_OFFSET
    return (
        card_x + CARD_PADDING,
        card_top - CARD_PADDING,
        card_w - 2 * CARD_PADDING,
        card_h - 2 * CARD_PADDING,
    )


def _layout_cover(title: str, font: _Font) -> _Page:
    _, _, width, height = _inner_box()
    for size in _sizes(*COVER_TITLE_SIZES):
        lines = wrap_text(title, size, width, font)
        if _block_height(lines, size) + HEADING_GAP + HIGHLIGHT_BAR[1] <= height:
            return _Page("", lines, size, [], BODY_SIZES[0], cover=True)
    raise DocumentRenderError(
        "The document title is too long to fit on the cover. Choose Create new slides for a shorter version."
    )


def _layout_slide(title: str, body: str, font: _Font) -> list[tuple[list[str], float, list[str], float]]:
    """Fit one slide; return one or more (title_lines, title_size, body_lines, body_size) pages."""
    _, _, width, height = _inner_box()
    for title_size in _sizes(*SLIDE_TITLE_SIZES):
        title_lines = wrap_text(title, title_size, width, font)
        heading = _block_height(title_lines, title_size) + HEADING_GAP + HIGHLIGHT_BAR[1] + HEADING_GAP
        if heading >= height:
            continue
        for body_size in _sizes(*BODY_SIZES):
            body_lines = wrap_text(body, body_size, width, font) if body.strip() else []
            if heading + _block_height(body_lines, body_size) <= height:
                return [(title_lines, title_size, body_lines, body_size)]
    # Still too tall at the floors: keep the floor sizes and split the body
    # across continuation pages (the heading repeats on each).
    title_size, body_size = SLIDE_TITLE_SIZES[1], BODY_SIZES[1]
    title_lines = wrap_text(title, title_size, width, font)
    heading = _block_height(title_lines, title_size) + HEADING_GAP + HIGHLIGHT_BAR[1] + HEADING_GAP
    room = height - heading
    per_page = int(room // _line_height(body_size))
    if per_page < 1:
        raise DocumentRenderError(
            "A slide heading is too long to fit on a page. Choose Create new slides for a shorter version."
        )
    body_lines = wrap_text(body, body_size, width, font)
    pages = []
    for start in range(0, len(body_lines), per_page):
        chunk = body_lines[start:start + per_page]
        while chunk and chunk[0] == "":
            chunk = chunk[1:]
        if chunk:
            pages.append((title_lines, title_size, chunk, body_size))
    return pages or [(title_lines, title_size, [], body_size)]


def layout_pages(title: str, slides: list[SlideText]) -> tuple[list[_Page], int]:
    """Lay out the cover and slides; return pages and the replaced glyph count."""
    font = _font()
    clean_title, replaced = clean_text(title, font)
    clean_title = " ".join(clean_title.split())
    if not clean_title:
        raise DocumentRenderError("The document needs a title before it can be rendered.")
    if not slides:
        raise DocumentRenderError("The document needs at least one slide before it can be rendered.")
    pages = [_layout_cover(clean_title, font)]
    for slide in slides:
        slide_title, r1 = clean_text(slide.title, font)
        slide_body, r2 = clean_text(slide.body, font)
        replaced += r1 + r2
        slide_title = " ".join(slide_title.split())
        if not slide_title:
            raise DocumentRenderError("Every slide needs a heading before the PDF can be rendered.")
        for title_lines, title_size, body_lines, body_size in _layout_slide(slide_title, slide_body, font):
            pages.append(_Page("", title_lines, title_size, body_lines, body_size))
    limit = document_page_limit()
    if len(pages) > limit:
        raise DocumentRenderError(
            f"The slides need {len(pages)} pages, over the {limit} page limit. "
            "Choose Create new slides for a shorter version."
        )
    total = len(pages)
    for index, page in enumerate(pages, start=1):
        page.label = f"{index:02d} / {total:02d}"
    return pages, replaced


def _glyph_hex(text: str, font: _Font, gid_for: dict[str, int]) -> bytes:
    out = []
    for ch in text:
        gid = gid_for.get(ch)
        if gid is None:
            gid = gid_for.get(REPLACEMENT_CHAR, 0)
        out.append(f"{gid:04X}")
    return b"<" + "".join(out).encode("ascii") + b">"


def _subset_font(font: _Font, chars: set[str]) -> tuple[bytes, dict[str, int], dict[int, int]]:
    """Subset the font to ``chars``; return (font bytes, char -> gid, gid -> advance)."""
    options = ft_subset.Options()
    options.layout_features = []
    options.name_IDs = ["*"]  # keep the copyright and licence records
    options.notdef_outline = True
    options.recalc_timestamp = False
    options.drop_tables += ["DSIG", "GPOS", "GSUB", "GDEF", "meta"]
    sub = TTFont(str(font.path), lazy=False, recalcTimestamp=False)
    subsetter = ft_subset.Subsetter(options=options)
    subsetter.populate(unicodes=[ord(c) for c in chars])
    subsetter.subset(sub)
    cmap = sub.getBestCmap()
    order = sub.getGlyphOrder()
    index = {name: i for i, name in enumerate(order)}
    hmtx = sub["hmtx"]
    gid_for: dict[str, int] = {}
    widths: dict[int, int] = {}
    for ch in chars:
        name = cmap.get(ord(ch))
        if name is None:
            continue
        gid = index[name]
        gid_for[ch] = gid
        widths[gid] = hmtx[name][0]
    buf = io.BytesIO()
    sub.save(buf)
    return buf.getvalue(), gid_for, widths


def _to_unicode_cmap(gid_for: dict[str, int]) -> bytes:
    entries = sorted((gid, ch) for ch, gid in gid_for.items())
    lines = [
        "/CIDInit /ProcSet findresource begin",
        "12 dict begin",
        "begincmap",
        "/CIDSystemInfo << /Registry (Adobe) /Ordering (UCS) /Supplement 0 >> def",
        "/CMapName /Adobe-Identity-UCS def",
        "/CMapType 2 def",
        "1 begincodespacerange",
        "<0000> <FFFF>",
        "endcodespacerange",
    ]
    for start in range(0, len(entries), 100):
        chunk = entries[start:start + 100]
        lines.append(f"{len(chunk)} beginbfchar")
        for gid, ch in chunk:
            utf16 = ch.encode("utf-16-be").hex().upper()
            lines.append(f"<{gid:04X}> <{utf16}>")
        lines.append("endbfchar")
    lines += ["endcmap", "CMapName currentdict /CMap defineresource pop", "end", "end"]
    return "\n".join(lines).encode("ascii")


def _draw_text(stream: pydyf.Stream, hex_text: bytes, x: float, y: float, size: float,
               color: tuple[float, float, float], bold: bool) -> None:
    # Save and restore the graphics state so the faux-bold stroke colour and
    # line width never leak into later drawing on the page.
    stream.push_state()
    stream.begin_text()
    stream.set_color_rgb(*color)
    if bold:
        # Faux bold for the single bundled weight: fill and stroke the glyphs.
        stream.set_color_rgb(*color, stroke=True)
        stream.set_line_width(size * 0.028)
        stream.set_text_rendering(2)
    else:
        stream.set_text_rendering(0)
    stream.set_font_size("F1", size)
    stream.set_text_matrix(1, 0, 0, 1, x, y)
    stream.show_text(hex_text)
    stream.end_text()
    stream.pop_state()


def _page_stream(page: _Page, font: _Font, gid_for: dict[str, int]) -> pydyf.Stream:
    s = pydyf.Stream(compress=True)
    # Paper background.
    s.set_color_rgb(*PAPER)
    s.rectangle(0, 0, PAGE_WIDTH, PAGE_HEIGHT)
    s.fill()
    # Page label above the card, graphite.
    label_y = PAGE_HEIGHT - MARGIN - LABEL_SIZE
    _draw_text(s, _glyph_hex(page.label, font, gid_for), MARGIN, label_y, LABEL_SIZE, GRAPHITE, False)
    # Card with a hard 4pt offset shadow, square corners.
    card_x = MARGIN
    card_w = PAGE_WIDTH - 2 * MARGIN - SHADOW_OFFSET
    card_top = PAGE_HEIGHT - MARGIN - 18.0
    card_bottom = MARGIN + SHADOW_OFFSET
    card_h = card_top - card_bottom
    s.set_color_rgb(*INK)
    s.rectangle(card_x + SHADOW_OFFSET, card_bottom - SHADOW_OFFSET, card_w, card_h)
    s.fill()
    s.set_color_rgb(*WHITE)
    s.set_color_rgb(*INK, stroke=True)
    s.set_line_width(CARD_BORDER)
    s.rectangle(card_x, card_bottom, card_w, card_h)
    s.fill_and_stroke()

    x, top, width, height = _inner_box()
    if page.cover:
        block = _block_height(page.title_lines, page.title_size) + HEADING_GAP + HIGHLIGHT_BAR[1]
        # Cover: the title sits in the lower part of the card, editorial style.
        y = top - max(0.0, height - block) * 0.62
    else:
        y = top
    for line in page.title_lines:
        y -= page.title_size
        _draw_text(s, _glyph_hex(line, font, gid_for), x, y, page.title_size, INK, True)
        y -= _line_height(page.title_size) - page.title_size
    y -= HEADING_GAP
    s.set_color_rgb(*HIGHLIGHTER)
    s.rectangle(x, y - HIGHLIGHT_BAR[1], HIGHLIGHT_BAR[0], HIGHLIGHT_BAR[1])
    s.fill()
    y -= HIGHLIGHT_BAR[1] + HEADING_GAP
    for line in page.body_lines:
        y -= page.body_size
        if line:
            _draw_text(s, _glyph_hex(line, font, gid_for), x, y, page.body_size, INK, False)
        y -= _line_height(page.body_size) - page.body_size
    return s


def render_document_pdf(title: str, slides: list[SlideText]) -> RenderedDocument:
    """Render the cover and slides to PDF bytes.

    Raises ``DocumentRenderError`` (plain-language message) when the content
    cannot fit within the page cap or the file would exceed LinkedIn's size
    limit. Any other exception is a bug and is left to the caller to log.
    """
    font = _font()
    pages, replaced = layout_pages(title, slides)

    chars: set[str] = {REPLACEMENT_CHAR}
    for page in pages:
        for line in [page.label, *page.title_lines, *page.body_lines]:
            chars.update(line)
    chars.discard("\n")
    font_bytes, gid_for, widths = _subset_font(font, chars)

    pdf = pydyf.PDF()
    font_file = pydyf.Stream([font_bytes], {"Length1": len(font_bytes)}, compress=True)
    pdf.add_object(font_file)
    scale = 1000 / font.units_per_em
    descriptor = pydyf.Dictionary({
        "Type": "/FontDescriptor",
        "FontName": "/PPGSTA+Geist-Regular",
        "Flags": 32,
        "FontBBox": pydyf.Array([round(v * scale) for v in font.bbox]),
        "ItalicAngle": 0,
        "Ascent": round(font.ascent * scale),
        "Descent": round(font.descent * scale),
        "CapHeight": round(font.cap_height * scale),
        "StemV": 80,
        "FontFile2": font_file.reference,
    })
    pdf.add_object(descriptor)
    w_array = pydyf.Array()
    for gid in sorted(widths):
        w_array.extend([gid, pydyf.Array([round(widths[gid] * scale)])])
    cid_font = pydyf.Dictionary({
        "Type": "/Font",
        "Subtype": "/CIDFontType2",
        "BaseFont": "/PPGSTA+Geist-Regular",
        "CIDSystemInfo": pydyf.Dictionary({
            "Registry": pydyf.String("Adobe"),
            "Ordering": pydyf.String("Identity"),
            "Supplement": 0,
        }),
        "FontDescriptor": descriptor.reference,
        "W": w_array,
        "CIDToGIDMap": "/Identity",
    })
    pdf.add_object(cid_font)
    to_unicode = pydyf.Stream([_to_unicode_cmap(gid_for)], compress=True)
    pdf.add_object(to_unicode)
    type0 = pydyf.Dictionary({
        "Type": "/Font",
        "Subtype": "/Type0",
        "BaseFont": "/PPGSTA+Geist-Regular",
        "Encoding": "/Identity-H",
        "DescendantFonts": pydyf.Array([cid_font.reference]),
        "ToUnicode": to_unicode.reference,
    })
    pdf.add_object(type0)
    resources = pydyf.Dictionary({"Font": pydyf.Dictionary({"F1": type0.reference})})
    pdf.add_object(resources)

    for page in pages:
        stream = _page_stream(page, font, gid_for)
        pdf.add_object(stream)
        pdf_page = pydyf.Dictionary({
            "Type": "/Page",
            "Parent": pdf.pages.reference,
            "MediaBox": pydyf.Array([0, 0, PAGE_WIDTH, PAGE_HEIGHT]),
            "Resources": resources.reference,
            "Contents": stream.reference,
        })
        pdf.add_page(pdf_page)

    clean_title = clean_text(title, font)[0]
    pdf.info["Title"] = pydyf.String(" ".join(clean_title.split()))
    pdf.info["Producer"] = pydyf.String("PersonnaPress")

    out = io.BytesIO()
    pdf.write(out, version=b"1.7", compress=True)
    data = out.getvalue()
    if len(data) > LINKEDIN_DOCUMENT_MAX_BYTES:
        raise DocumentRenderError(
            "The rendered PDF is larger than LinkedIn accepts for a document. Choose Create new slides for a shorter version."
        )
    return RenderedDocument(
        pdf=data,
        page_count=len(pages),
        replaced_characters=replaced,
        sha256=hashlib.sha256(data).hexdigest(),
    )


def content_fingerprint(content: dict) -> str:
    """Stable hash of the document content a PDF was rendered from.

    Stored with the render so a reader (Story 28.10's publisher, the review
    state) can tell whether the PDF still matches the leg's content.
    """
    payload = json.dumps(
        {
            "title": content.get("title"),
            "slides": [
                {"title": s.get("title"), "body": s.get("body", "")}
                for s in (content.get("slides") or [])
                if isinstance(s, dict)
            ],
        },
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
