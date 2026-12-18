"""Tech debt hotspots: files that change often AND are hard to change safely.

score = (churn / highest churn) * (max complexity / highest complexity)

Each factor is scaled by the repo's own maximum, so a score is only comparable inside one
repo. A file that never changes, or has no complex function, scores zero however big the
other factor is. Pure and deterministic: the same input always gives the same list.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from app.schemas.analysis import Hotspot

TOP_N = 20
SCORE_DIGITS = 4


@dataclass(frozen=True)
class FileSignal:
    path: str
    churn: int
    complexity: int | None  # None: not measured, treated as 0


def score_hotspots(files: Iterable[FileSignal], limit: int = TOP_N) -> list[Hotspot]:
    """The `limit` worst files, highest score first. Files scoring zero are never listed."""
    signals = [FileSignal(f.path, max(f.churn, 0), max(f.complexity or 0, 0)) for f in files]
    top_churn = max((f.churn for f in signals), default=0)
    top_complexity = max((f.complexity or 0 for f in signals), default=0)
    if top_churn == 0 or top_complexity == 0:
        return []  # Nothing changes, or nothing is complex: no file stands out.

    # churn * complexity ranks files exactly like the score (the divisor is the same for
    # everyone), and integers compare without rounding surprises.
    ranked = sorted(
        (f for f in signals if f.churn > 0 and (f.complexity or 0) > 0),
        key=lambda f: (-f.churn * (f.complexity or 0), -f.churn, -(f.complexity or 0), f.path),
    )
    result = []
    for f in ranked[: max(limit, 0)]:
        complexity = f.complexity or 0
        result.append(
            Hotspot(
                path=f.path,
                churn=f.churn,
                max_ccn=complexity,
                churn_norm=round(f.churn / top_churn, SCORE_DIGITS),
                complexity_norm=round(complexity / top_complexity, SCORE_DIGITS),
                score=round(f.churn * complexity / (top_churn * top_complexity), SCORE_DIGITS),
            )
        )
    return result
