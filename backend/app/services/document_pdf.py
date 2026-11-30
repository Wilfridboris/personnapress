"""Render LinkedIn Document content into a multi-slide PDF (Story 28.9).

Pure Python and deterministic: ``pydyf`` (BSD-3-Clause) writes the PDF and
``fontTools`` (MIT) reads metrics and subsets the bundled Geist Regular and
Geist SemiBold fonts (SIL Open Font License 1.1, ``app/assets/fonts``). No
system libraries, no headless browser, no Pillow. The same content and Client
name render the same bytes on every machine (fixed fonts, fixed layout, no
timestamps in the file).

Layout is a restrained take on the app's Paper Style: a paper background, a
white card with a 1.5pt ink border and a hard 4pt offset ink shadow, square
corners, SemiBold ink headings over Regular ink body text, and a short
highlighter bar under each heading. Under the card a graphite footer row
carries the Client name (when the caller knows it; not on the cover, which
already shows it) and the page counter.
Page 1 is the cover: the Client name as a small overline at the top of the
card and the document title set large and low with a wider highlighter bar.
Each slide follows on its own page, its heading and body block placed in the
card's free space with an upper bias (a short slide does not cling to the
top; a long one fills from the top). A slide continued across pages is top
aligned.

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
say so plainly. The fixed text the renderer adds is only page numbers; the
Client name is the caller's, and is left off rather than half drawn.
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

FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"
FONT_PATH = FONT_DIR / "Geist-Regular.ttf"
# Headings use Geist SemiBold (Latin and Latin Extended only, see OFL.txt). A
# heading with any character outside it is set in Regular with a faux bold
# stroke instead, so a Cyrillic heading still draws (and never mixes faces).
TITLE_FONT_PATH = FONT_DIR / "Geist-SemiBold.ttf"

# Page geometry in PDF points: 4:5 portrait (1080 x 1350 px at 2x), the
# carousel shape LinkedIn shows full width in the feed.
PAGE_WIDTH = 540.0
PAGE_HEIGHT = 675.0
MARGIN = 36.0
SHADOW_OFFSET = 4.0
CARD_BORDER = 1.5
CARD_PADDING = 32.0
# Footer row under the card: the Client name on the left (when known) and the
# page counter on the right. Its height is reserved on every page, with or
# without a name, so the name never changes wrapping or pagination.
FOOTER_SIZE = 10.0
FOOTER_GAP = 14.0
FOOTER_NAME_GAP = 16.0  # minimum space between the name and the counter

# Paper Style palette (frontend/app/globals.css), as 0..1 RGB.
PAPER = (0xF9 / 255, 0xF9 / 255, 0xF6 / 255)
INK = (0x11 / 255, 0x11 / 255, 0x11 / 255)
GRAPHITE = (0x55 / 255, 0x55 / 255, 0x55 / 255)
HIGHLIGHTER = (0xFF / 255, 0xF1 / 255, 0xB8 / 255)
WHITE = (1.0, 1.0, 1.0)

# Type scale: (start size, floor) in points. Headings shrink before the body.
COVER_TITLE_SIZES = (42.0, 24.0)
SLIDE_TITLE_SIZES = (30.0, 20.0)
BODY_SIZES = (19.0, 14.0)
LINE_HEIGHT = 1.3
TITLE_LINE_HEIGHT = 1.18  # headings set tighter than body text
HEADING_GAP = 14.0
HIGHLIGHT_BAR = (56.0, 6.0)
COVER_BAR = (96.0, 8.0)
FAUX_BOLD_STROKE = 0.04  # stroke width, as a share of the type size
# Cover overline (the Client name, small, graphite) at the top of the card.
# Its room is reserved on every cover so the title placement never depends on
# whether a name is known.
OVERLINE_SIZE = 12.0
OVERLINE_GAP = 24.0
# Where the cover title block sits in the free space below the overline:
# 0 is the top, 1 the bottom. Editorial covers sit low.
COVER_TITLE_BIAS = 0.66
# Where a slide's heading and body block sits in the card's free space: 0 is
# top aligned, 0.5 centred. Below a half keeps an upper bias, so a short slide
# reads as composed rather than floating; a long slide has little free space
# and so lands near the top on its own.
SLIDE_BLOCK_BIAS = 0.4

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
    # The Client name as drawn on the cover and footer, or None when left off.
    client_name: str | None = None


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


@lru_cache(maxsize=1)
def _title_font() -> _Font:
    return _Font(TITLE_FONT_PATH)


REGULAR = "regular"
SEMIBOLD = "semibold"


def title_face(text: str) -> str:
    """``SEMIBOLD`` when the heading face can draw every character of ``text``, else ``REGULAR``."""
    semibold = _title_font()
    return SEMIBOLD if all(semibold.has(ch) for ch in text) else REGULAR


def _face_font(face: str) -> _Font:
    return _title_font() if face == SEMIBOLD else _font()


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


def _title_line_height(size: float) -> float:
    return size * TITLE_LINE_HEIGHT


def _block_height(lines: list[str], size: float) -> float:
    return len(lines) * _line_height(size)


def _title_height(lines: list[str], size: float) -> float:
    return len(lines) * _title_line_height(size)


def _heading_height(title_lines: list[str], title_size: float) -> float:
    """A slide heading with the highlighter bar and the gaps around it."""
    return _title_height(title_lines, title_size) + HEADING_GAP + HIGHLIGHT_BAR[1] + HEADING_GAP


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
    # Part of a slide split across pages: drawn top aligned, so the repeated
    # heading sits in the same place on each of its pages.
    continued: bool = False
    # The heading face (``SEMIBOLD`` or ``REGULAR`` with a faux bold stroke).
    title_face: str = REGULAR


def _card_box() -> tuple[float, float, float, float]:
    """Return (x, y_bottom, width, height) of the card (its border box)."""
    card_x = MARGIN
    card_w = PAGE_WIDTH - 2 * MARGIN - SHADOW_OFFSET
    card_top = PAGE_HEIGHT - MARGIN
    # Room under the card for its shadow and the footer row.
    card_bottom = MARGIN + FOOTER_SIZE + FOOTER_GAP + SHADOW_OFFSET
    return card_x, card_bottom, card_w, card_top - card_bottom


def _inner_box() -> tuple[float, float, float, float]:
    """Return (x, y_top, width, height) of the text area inside the card."""
    card_x, card_bottom, card_w, card_h = _card_box()
    return (
        card_x + CARD_PADDING,
        card_bottom + card_h - CARD_PADDING,
        card_w - 2 * CARD_PADDING,
        card_h - 2 * CARD_PADDING,
    )


def _overline_room() -> float:
    return _line_height(OVERLINE_SIZE) + OVERLINE_GAP


def _cover_block_height(page: _Page) -> float:
    return _title_height(page.title_lines, page.title_size) + HEADING_GAP + COVER_BAR[1]


def _slide_block_height(page: _Page) -> float:
    return _heading_height(page.title_lines, page.title_size) + _block_height(page.body_lines, page.body_size)


def block_top(page: _Page) -> float:
    """The y (PDF points, from the page bottom) where the page's title block starts.

    The cover's title sits low in the space under the overline; a slide's
    heading and body block sits in the card's free space with an upper bias;
    a slide continued across pages is top aligned.
    """
    _, top, _, height = _inner_box()
    if page.cover:
        free = height - _overline_room() - _cover_block_height(page)
        return top - _overline_room() - max(0.0, free) * COVER_TITLE_BIAS
    if page.continued:
        return top
    free = height - _slide_block_height(page)
    return top - max(0.0, free) * SLIDE_BLOCK_BIAS


def _layout_cover(title: str, font: _Font) -> _Page:
    _, _, width, height = _inner_box()
    room = height - _overline_room()
    face = title_face(title)
    title_font = _face_font(face)
    for size in _sizes(*COVER_TITLE_SIZES):
        lines = wrap_text(title, size, width, title_font)
        if _title_height(lines, size) + HEADING_GAP + COVER_BAR[1] <= room:
            return _Page("", lines, size, [], BODY_SIZES[0], cover=True, title_face=face)
    raise DocumentRenderError(
        "The document title is too long to fit on the cover. Choose Create new slides for a shorter version."
    )


def _layout_slide(title: str, body: str, font: _Font) -> list[_Page]:
    """Fit one slide; return one page, or several when the body continues."""
    _, _, width, height = _inner_box()
    face = title_face(title)
    title_font = _face_font(face)
    for title_size in _sizes(*SLIDE_TITLE_SIZES):
        title_lines = wrap_text(title, title_size, width, title_font)
        heading = _heading_height(title_lines, title_size)
        if heading >= height:
            continue
        for body_size in _sizes(*BODY_SIZES):
            body_lines = wrap_text(body, body_size, width, font) if body.strip() else []
            if heading + _block_height(body_lines, body_size) <= height:
                return [_Page("", title_lines, title_size, body_lines, body_size, title_face=face)]
    # Still too tall at the floors: keep the floor sizes and split the body
    # across continuation pages (the heading repeats on each).
    title_size, body_size = SLIDE_TITLE_SIZES[1], BODY_SIZES[1]
    title_lines = wrap_text(title, title_size, width, title_font)
    heading = _heading_height(title_lines, title_size)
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
            pages.append(_Page("", title_lines, title_size, chunk, body_size, continued=True, title_face=face))
    if len(pages) == 1:
        pages[0].continued = False
    return pages or [_Page("", title_lines, title_size, [], body_size, title_face=face)]


def clean_client_name(name: str | None, font: _Font | None = None) -> str | None:
    """The Client name as it can be drawn, or None to leave it off the PDF.

    Whitespace is collapsed. A name with any character the font cannot draw is
    left off entirely rather than shown with question marks: a half-drawn name
    on the user's own document reads worse than none.
    """
    font = font or _font()
    cleaned, replaced = clean_text(name or "", font)
    cleaned = " ".join(cleaned.split())
    if not cleaned or replaced:
        return None
    return cleaned


def fit_line(text: str, size: float, max_width: float, font: _Font | None = None) -> str:
    """``text`` on one line no wider than ``max_width``, shortened with an ellipsis."""
    font = font or _font()
    if font.width(text, size) <= max_width:
        return text
    ellipsis = "…" if font.has("…") else "..."
    cut = text
    while cut and font.width(cut.rstrip() + ellipsis, size) > max_width:
        cut = cut[:-1]
    return (cut.rstrip() + ellipsis) if cut.strip() else ""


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
        pages.extend(_layout_slide(slide_title, slide_body, font))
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


@dataclass
class _Embedded:
    """A font face embedded in the PDF: its resource name and glyph lookup."""
    resource: str
    font: _Font
    gid_for: dict[str, int]

    def hex(self, text: str) -> bytes:
        return _glyph_hex(text, self.font, self.gid_for)


def _draw_text(stream: pydyf.Stream, face: _Embedded, text: str, x: float, y: float, size: float,
               color: tuple[float, float, float], faux_bold: bool = False) -> None:
    # Save and restore the graphics state so the faux-bold stroke colour and
    # line width never leak into later drawing on the page.
    stream.push_state()
    stream.begin_text()
    stream.set_color_rgb(*color)
    if faux_bold:
        # A heading the SemiBold face cannot draw: Regular, filled and stroked.
        stream.set_color_rgb(*color, stroke=True)
        # About the stem difference between Geist Regular and SemiBold.
        stream.set_line_width(size * FAUX_BOLD_STROKE)
        stream.set_text_rendering(2)
    else:
        stream.set_text_rendering(0)
    stream.set_font_size(face.resource, size)
    stream.set_text_matrix(1, 0, 0, 1, x, y)
    stream.show_text(face.hex(text))
    stream.end_text()
    stream.pop_state()


def _footer_texts(page: _Page, client_name: str | None, font: _Font) -> tuple[str | None, str]:
    """The (Client name as fitted, page counter) drawn in the footer row.

    The cover already shows the Client name as its overline, so its footer
    carries the page counter only.
    """
    if not client_name or page.cover:
        return None, page.label
    room = PAGE_WIDTH - 2 * MARGIN - font.width(page.label, FOOTER_SIZE) - FOOTER_NAME_GAP
    return (fit_line(client_name, FOOTER_SIZE, room, font) or None), page.label


def _cover_overline(client_name: str | None, font: _Font) -> str | None:
    if not client_name:
        return None
    _, _, width, _ = _inner_box()
    return fit_line(client_name, OVERLINE_SIZE, width, font) or None


def _page_stream(page: _Page, faces: dict[str, _Embedded], client_name: str | None) -> pydyf.Stream:
    regular = faces[REGULAR]
    font = regular.font
    s = pydyf.Stream(compress=True)
    # Paper background.
    s.set_color_rgb(*PAPER)
    s.rectangle(0, 0, PAGE_WIDTH, PAGE_HEIGHT)
    s.fill()
    # Card with a hard 4pt offset shadow, square corners.
    card_x, card_bottom, card_w, card_h = _card_box()
    s.set_color_rgb(*INK)
    s.rectangle(card_x + SHADOW_OFFSET, card_bottom - SHADOW_OFFSET, card_w, card_h)
    s.fill()
    s.set_color_rgb(*WHITE)
    s.set_color_rgb(*INK, stroke=True)
    s.set_line_width(CARD_BORDER)
    s.rectangle(card_x, card_bottom, card_w, card_h)
    s.fill_and_stroke()
    # Footer row under the card, graphite: the Client name (when known) on
    # the left, the page counter on the right.
    name, counter = _footer_texts(page, client_name, font)
    if name:
        _draw_text(s, regular, name, MARGIN, MARGIN, FOOTER_SIZE, GRAPHITE)
    counter_x = PAGE_WIDTH - MARGIN - font.width(counter, FOOTER_SIZE)
    _draw_text(s, regular, counter, counter_x, MARGIN, FOOTER_SIZE, GRAPHITE)

    x, top, _, _ = _inner_box()
    if page.cover:
        overline = _cover_overline(client_name, font)
        if overline:
            _draw_text(s, regular, overline, x, top - OVERLINE_SIZE, OVERLINE_SIZE, GRAPHITE)
    heading = faces[page.title_face]
    faux_bold = page.title_face != SEMIBOLD
    y = block_top(page)
    for line in page.title_lines:
        y -= page.title_size
        _draw_text(s, heading, line, x, y, page.title_size, INK, faux_bold)
        y -= _title_line_height(page.title_size) - page.title_size
    y -= HEADING_GAP
    bar_w, bar_h = COVER_BAR if page.cover else HIGHLIGHT_BAR
    s.set_color_rgb(*HIGHLIGHTER)
    s.rectangle(x, y - bar_h, bar_w, bar_h)
    s.fill()
    y -= bar_h + HEADING_GAP
    for line in page.body_lines:
        y -= page.body_size
        if line:
            _draw_text(s, regular, line, x, y, page.body_size, INK)
        y -= _line_height(page.body_size) - page.body_size
    return s


def _embed_font(pdf: pydyf.PDF, font: _Font, chars: set[str], base_name: str) -> tuple[pydyf.Dictionary, dict[str, int]]:
    """Subset and embed ``font`` as a Type0 / CIDFontType2 font; return it and its glyph map."""
    font_bytes, gid_for, widths = _subset_font(font, chars)
    font_file = pydyf.Stream([font_bytes], {"Length1": len(font_bytes)}, compress=True)
    pdf.add_object(font_file)
    scale = 1000 / font.units_per_em
    descriptor = pydyf.Dictionary({
        "Type": "/FontDescriptor",
        "FontName": base_name,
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
        "BaseFont": base_name,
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
        "BaseFont": base_name,
        "Encoding": "/Identity-H",
        "DescendantFonts": pydyf.Array([cid_font.reference]),
        "ToUnicode": to_unicode.reference,
    })
    pdf.add_object(type0)
    return type0, gid_for


def render_document_pdf(
    title: str, slides: list[SlideText], *, client_name: str | None = None
) -> RenderedDocument:
    """Render the cover and slides to PDF bytes.

    ``client_name`` (optional) is drawn as a small overline on the cover and
    in the footer of every page; it is left off when empty or when the font
    cannot draw it (see ``clean_client_name``). It never changes wrapping or
    pagination. ``RenderedDocument.client_name`` is the name as drawn.

    Raises ``DocumentRenderError`` (plain-language message) when the content
    cannot fit within the page cap or the file would exceed LinkedIn's size
    limit. Any other exception is a bug and is left to the caller to log.
    """
    font = _font()
    pages, replaced = layout_pages(title, slides)
    name = clean_client_name(client_name, font)

    # The question mark stands in for missing glyphs; the ellipsis (or dots)
    # may end a shortened Client name.
    regular_chars: set[str] = {REPLACEMENT_CHAR, "…" if font.has("…") else "."}
    title_chars: set[str] = set()
    for page in pages:
        lines = [page.label, *page.body_lines]
        if page.title_face == SEMIBOLD:
            title_chars.update("".join(page.title_lines))
        else:
            lines += page.title_lines
        for line in lines:
            regular_chars.update(line)
    if name:
        regular_chars.update(name)
    regular_chars.discard("\n")

    pdf = pydyf.PDF()
    regular_font, regular_gids = _embed_font(pdf, font, regular_chars, "/PPGSTA+Geist-Regular")
    fonts = pydyf.Dictionary({"F1": regular_font.reference})
    faces = {REGULAR: _Embedded("F1", font, regular_gids)}
    if title_chars:
        semibold = _title_font()
        semibold_font, semibold_gids = _embed_font(pdf, semibold, title_chars, "/PPGSTB+Geist-SemiBold")
        fonts["F2"] = semibold_font.reference
        faces[SEMIBOLD] = _Embedded("F2", semibold, semibold_gids)
    resources = pydyf.Dictionary({"Font": fonts})
    pdf.add_object(resources)

    for page in pages:
        stream = _page_stream(page, faces, name)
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
        client_name=name,
    )


def content_fingerprint(content: dict) -> str:
    """Stable hash of the document content a PDF was rendered from.

    Stored with the render so a reader (Story 28.10's publisher, the review
    state) can tell whether the PDF still matches the leg's content.

    It hashes content only, never layout or the Client name: a PDF rendered
    by an earlier version of the layout, or before a Client was renamed, is
    still current for its slides and still publishes. Only a change to the
    title or slides makes it stale.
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
