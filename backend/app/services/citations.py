"""Check the citations in an answer against the code the model was actually shown.

The prompt asks for `[path:Lstart-Lend]`. A model can still cite a range it never saw, a file
that does not exist, or a line that is not there, and a wrong citation is worse than none: it
sends the reader to the wrong place with confidence. So after an answer is complete every
citation is checked, and only the ones that point at shown code survive.

Decisions
* "Shown" means the ranges in `BuiltPrompt.included`: what the model really read, after any
  cutting to fit the budget. Search results that did not make it into the prompt do not count.
* A range is valid when every line of it was shown. It may span several chunks of the same
  file as long as together they cover it without a gap: overlapping chunks and chunks that
  touch (one ends on line 40, the next starts on 41) are joined. A range that crosses a gap
  is dropped. The reader opens the file at those lines, which does not depend on chunk
  boundaries, so a joined range links exactly as a single-chunk one does.
* Tolerated forms: `L10`, `L10-42`, `L10-L42`, `L10–L42` (en dash), no `L` at all (`12-18`,
  accepted only after something path-like, so `items[0:5]` is not a citation), extra spaces,
  a leading `./`, backticks around the path, and several citations in one bracket
  (`[a.py:L1-L5, b.py:L2]`).
* Something that looks like a citation but cannot be read or checked (`[a.py:L10-]`, a reversed
  range, line 0) is dropped like a wrong one. Brackets that are not citations (`[1]`, `[text]`,
  markdown links) are left alone.
* The text is rewritten for storage: each valid citation in the canonical form
  `[path:L10-L42]` (a single line becomes `L10-L10`), each dropped one removed.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from app.schemas.chat import CitationOut
from app.services.prompts import IncludedChunk, header_path

# Anything shaped like [ ... :L<digit> ... ] is an attempt at a citation, valid or not. Some
# models leave out the L ([a/b.py:12-18]); that form only counts when what comes before the
# colon looks like a path (a letter, and a "/" or "."), so slices like items[0:5] and times
# like [10:30] are never mistaken for citations.
_ATTEMPT = re.compile(
    r"\[(?=[^\[\]\n]*:\s*L\s*\d"
    r"|(?=[^:\[\]\n]*[A-Za-z])(?=[^:\[\]\n]*[./][^:\[\]\n]*:\s*\d))([^\[\]\n]*)\]"
)
_ONE = re.compile(
    r"""^\s*(?P<path>[^:\[\]\n]+?)\s*:\s*(?:L\s*)?(?P<start>\d{1,9})
        (?:\s*[-–—]\s*L?\s*(?P<end>\d{1,9}))?\s*$""",
    re.VERBOSE,
)
_SPLIT = re.compile(r"\s*[,;]\s*")
_REMOVED = "\x00"


@dataclass(frozen=True)
class CitationResult:
    text: str  # The answer with valid citations normalised and dropped ones removed
    citations: list[CitationOut]  # Valid, distinct, in order of first appearance
    found: int  # Citations in the answer, counting repeats
    dropped: int  # Of those, how many were removed


def _clean_path(raw: str) -> str:
    path = raw.strip().strip("`").strip()
    while path.startswith("./"):
        path = path[2:]
    return path


def _shown(included: Sequence[IncludedChunk]) -> dict[str, tuple[str, list[tuple[int, int]]]]:
    """Per path as the model saw it: the real path and its shown lines, joined into spans."""
    by_name: dict[str, tuple[str, list[tuple[int, int]]]] = {}
    for chunk in included:
        name = header_path(chunk.path)  # Headers show a sanitised path; the model copies that
        by_name.setdefault(name, (chunk.path, []))[1].append((chunk.start_line, chunk.end_line))
    for name, (real, ranges) in by_name.items():
        spans: list[tuple[int, int]] = []
        for start, end in sorted(ranges):
            if spans and start <= spans[-1][1] + 1:
                spans[-1] = (spans[-1][0], max(spans[-1][1], end))
            else:
                spans.append((start, end))
        by_name[name] = (real, spans)
    return by_name


def _parse(part: str) -> tuple[str, int, int] | None:
    match = _ONE.match(part)
    if match is None:
        return None
    path = _clean_path(match["path"])
    start = int(match["start"])
    end = int(match["end"]) if match["end"] is not None else start
    if not path or start < 1 or end < start:
        return None
    return path, start, end


def process_citations(answer: str, included: Sequence[IncludedChunk]) -> CitationResult:
    shown = _shown(included)
    valid: dict[tuple[str, int, int], CitationOut] = {}
    counts = {"found": 0, "dropped": 0}

    def check(part: str) -> CitationOut | None:
        counts["found"] += 1
        parsed = _parse(part)
        if parsed is not None:
            name, start, end = parsed
            real, spans = shown.get(name, ("", []))
            if any(s <= start and end <= e for s, e in spans):
                found = CitationOut(path=real, start_line=start, end_line=end)
                valid.setdefault((real, start, end), found)
                return found
        counts["dropped"] += 1
        return None

    def rewrite(match: re.Match[str]) -> str:
        kept = [c for c in map(check, _SPLIT.split(match[1].strip())) if c is not None]
        if not kept:
            return _REMOVED
        return " ".join(f"[{c.path}:L{c.start_line}-L{c.end_line}]" for c in kept)

    text = _ATTEMPT.sub(rewrite, answer)
    text = re.sub(r"(?m)^[ \t]*\x00[ \t]*", "", text)  # A dropped citation that began a line
    text = re.sub(r"[ \t]*\x00", "", text)  # ...or one after a word: no gap, no stray space
    return CitationResult(text, list(valid.values()), counts["found"], counts["dropped"])
