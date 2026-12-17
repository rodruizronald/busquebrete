"""Visible posting header: the role heading and the short lines beneath it.

Text extraction keeps a posting's description but drops the block a reader sees
first, under the role title: its location, work mode, and similar details. Live
captures of Greenhouse, Lever, Konrad, Confiz, and other boards lost exactly
those lines, and the eligibility model, which reads only the captured text,
then could not see where a role is. This module recovers that block without a
site allowlist: it anchors on the resolved role title as a whole visible line
and takes the short lines that follow it.

Parsing uses the standard library so no transitive dependency becomes a direct
import. Links, buttons, forms, navigation, and footers are skipped, so "Apply"
controls and breadcrumbs never become posting text, and text that cannot be seen
(scripts, styles, ``hidden`` or ``aria-hidden`` elements) is ignored. CSS can
still hide an element; the line caps bound what such markup can contribute.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from html.parser import HTMLParser

from job_pipeline.content.text import normalize
from job_pipeline.settings import MAX_HEADER_LINE_CHARS, MAX_HEADER_LINES

_INVISIBLE = frozenset(
    {"head", "script", "style", "svg", "noscript", "template", "iframe", "frame"}
)
_CONTROLS = frozenset(
    {"nav", "footer", "form", "a", "button", "select", "option", "textarea", "label"}
)
_HEADINGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_BLOCKS = _HEADINGS | frozenset(
    {
        "address",
        "article",
        "aside",
        "blockquote",
        "body",
        "br",
        "dd",
        "details",
        "dialog",
        "div",
        "dl",
        "dt",
        "fieldset",
        "figcaption",
        "figure",
        "header",
        "hr",
        "li",
        "main",
        "ol",
        "p",
        "pre",
        "section",
        "summary",
        "table",
        "tbody",
        "td",
        "tfoot",
        "th",
        "thead",
        "tr",
        "ul",
    }
)
_VOID = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)
_BULLET = re.compile(r"^(?:[-•*·]\s*)+")
# Conventional utility classes that hide an element (Bootstrap, Tailwind, and
# screen-reader-only text). Envista stamps its slug into a ``hidden`` div.
_HIDING_CLASSES = frozenset(
    {"hidden", "d-none", "invisible", "sr-only", "visually-hidden"}
)
# Live regions and status roles announce transient state ("Please wait..."),
# not posting details.
_TRANSIENT_ROLES = frozenset({"alert", "progressbar", "status"})


def _line(text: str) -> str:
    """Normalize one visible block to a single line of words."""
    return " ".join(normalize(text).split())


def _invisible(attributes: dict[str, str | None]) -> bool:
    classes = set((attributes.get("class") or "").casefold().split())
    return (
        "hidden" in attributes
        or (attributes.get("aria-hidden") or "").strip().casefold() == "true"
        or "aria-live" in attributes
        or (attributes.get("role") or "").strip().casefold() in _TRANSIENT_ROLES
        or not classes.isdisjoint(_HIDING_CLASSES)
    )


@dataclass(frozen=True, slots=True)
class PageLine:
    """One block of visible text; ``heading`` marks an ``h1``-``h6`` block."""

    text: str
    heading: bool


@dataclass(frozen=True, slots=True)
class PageSignals:
    """What a reader sees of a document's title area, parsed once."""

    h1: str | None
    og_title: str | None
    lines: tuple[PageLine, ...]


class _SignalParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._stack: list[str] = []
        self._invisible_at: int | None = None
        self._control_at: int | None = None
        self._h1_at: int | None = None
        self._h1_parts: list[str] = []
        self._parts: list[str] = []
        self._heading = False
        self.h1: str | None = None
        self.og_title: str | None = None
        self.lines: list[PageLine] = []

    def _flush(self) -> None:
        text = _line(" ".join(self._parts))
        if text:
            self.lines.append(PageLine(text, self._heading))
        self._parts = []
        self._heading = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag = tag.casefold()
        attributes = {name.casefold(): value for name, value in attrs}
        if tag == "meta":
            key = (attributes.get("property") or attributes.get("name") or "").strip()
            if key.casefold() == "og:title" and self.og_title is None:
                self.og_title = _line(attributes.get("content") or "") or None
            return
        if tag in _BLOCKS:
            self._flush()
        if tag in _VOID:
            return
        self._stack.append(tag)
        depth = len(self._stack) - 1
        if self._invisible_at is None and (tag in _INVISIBLE or _invisible(attributes)):
            self._invisible_at = depth
        if self._control_at is None and tag in _CONTROLS:
            self._control_at = depth
        if tag in _HEADINGS:
            self._heading = True
        if tag == "h1" and self.h1 is None and self._h1_at is None:
            self._h1_at = depth
            self._h1_parts = []

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)
        if tag.casefold() not in _VOID:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.casefold()
        if tag not in self._stack:
            return
        depth = len(self._stack) - 1 - self._stack[::-1].index(tag)
        if any(open_tag in _BLOCKS for open_tag in self._stack[depth:]):
            self._flush()
        del self._stack[depth:]
        if self._invisible_at is not None and self._invisible_at >= depth:
            self._invisible_at = None
        if self._control_at is not None and self._control_at >= depth:
            self._control_at = None
        if self._h1_at is not None and self._h1_at >= depth:
            self.h1 = _line(" ".join(self._h1_parts)) or None
            self._h1_at = None

    def handle_data(self, data: str) -> None:
        if self._invisible_at is not None:
            return
        in_h1 = self._h1_at is not None
        if in_h1:
            self._h1_parts.append(data)
        if self._control_at is None or in_h1:
            self._parts.append(data)

    def close(self) -> None:
        super().close()
        self._flush()
        if self._h1_at is not None:
            self.h1 = _line(" ".join(self._h1_parts)) or None
            self._h1_at = None


def page_signals(html: str) -> PageSignals:
    """Parse the first ``h1``, ``og:title``, and visible block lines of a page."""
    parser = _SignalParser()
    parser.feed(html)
    parser.close()
    return PageSignals(parser.h1, parser.og_title, tuple(parser.lines))


_TITLE_SEPARATOR = re.compile(r"\s*[|\-–—·:]\s")


def visible_title_prefix(candidate: str, signals: PageSignals) -> str:
    """Trim a decorated page title to the visible line it starts with.

    ``og:title`` and ``<title>`` often append the board ("Sr Backend Developer
    | Find Job Latam"). When the longest visible line that the candidate starts
    with is followed by a separator, that line is the role title; otherwise the
    candidate is returned unchanged.
    """
    best = ""
    for line in signals.lines:
        text = line.text
        if (
            len(text) > len(best)
            and len(text) >= 3
            and candidate.startswith(text)
            and _TITLE_SEPARATOR.match(candidate, len(text))
        ):
            best = text
    return best or candidate


def _key(text: str) -> str:
    """Compare lines by words, ignoring case and the list bullets text adds."""
    return " ".join(_BULLET.sub("", _line(text)).casefold().split())


_LIST_SEPARATOR = re.compile(r"\s+[|·•]\s+|\s*;\s+")


def _is_list(text: str) -> bool:
    """A long line of short separated parts, such as several locations.

    "Remote from A | Remote from B | ..." can exceed ``MAX_HEADER_LINE_CHARS``
    while being header detail rather than prose: every part is short, and
    prose rarely separates clauses with ``|``, ``·``, ``•``, or ``;``.
    """
    if len(text) > 4 * MAX_HEADER_LINE_CHARS:
        return False
    parts = [part.strip() for part in _LIST_SEPARATOR.split(text)]
    return len(parts) > 1 and all(
        0 < len(part) <= MAX_HEADER_LINE_CHARS // 2 for part in parts
    )


def _is_label(lines: tuple[PageLine, ...], index: int, *, in_run: bool) -> bool:
    """A heading that labels one short value in a run of label/value pairs.

    Detail blocks such as "Type / Full time / Location / City" are sometimes
    marked up with headings as labels. A heading continues the header only
    when one short non-heading value follows it and either another heading
    follows that value or the run has already started, so the run's last
    label is kept too. A section heading followed by prose or a list, outside
    a run, still ends the header.
    """
    if index + 1 >= len(lines):
        return False
    value = lines[index + 1]
    if value.heading or len(value.text) > MAX_HEADER_LINE_CHARS:
        return False
    return in_run or (index + 2 < len(lines) and lines[index + 2].heading)


def header_lines(signals: PageSignals, title: str) -> tuple[str, ...] | None:
    """Return the short lines after the title, or None when it is not visible.

    The header ends at the next heading that is not a label in a run of
    label/value pairs, at the first line longer than ``MAX_HEADER_LINE_CHARS``
    that is not a list of short parts (description prose), or after
    ``MAX_HEADER_LINES`` lines. Repeats of the title are skipped.
    """
    anchor = _key(title)
    if not anchor:
        return None
    start = next(
        (
            index
            for index, line in enumerate(signals.lines)
            if _key(line.text) == anchor
        ),
        None,
    )
    if start is None:
        return None
    collected: list[str] = []
    lines = signals.lines
    in_run = False
    for index in range(start + 1, len(lines)):
        line = lines[index]
        if _key(line.text) == anchor:
            continue
        if line.heading:
            if not _is_label(lines, index, in_run=in_run):
                break
            in_run = True
        if len(line.text) > MAX_HEADER_LINE_CHARS and not _is_list(line.text):
            break
        collected.append(line.text)
        if len(collected) >= MAX_HEADER_LINES:
            break
    return tuple(collected)


def augment_text(
    text: str,
    *,
    title: str | None,
    headers: Sequence[tuple[str, ...] | None],
    locations: Sequence[str],
) -> str:
    """Prepend the title and header lines the text does not already contain.

    ``headers`` holds one entry per searched document, None where the title was
    not visible there. Only when no document showed the title (a script-built
    page whose HTML has no visible posting) is the structured-data location
    added, as one ``Location:`` line. The original text stays an exact suffix,
    so nothing captured before is reordered or lost.
    """
    present = {_key(line) for line in text.split("\n")}
    prefix: list[str] = []

    def add(line: str) -> None:
        key = _key(line)
        if key and key not in present:
            present.add(key)
            prefix.append(_line(line))

    if title:
        add(title)
    for lines in headers:
        for line in lines or ():
            add(line)
    if all(lines is None for lines in headers) and locations:
        add("Location: " + "; ".join(locations))
    if not prefix:
        return text
    return normalize("\n".join([*prefix, text]))
