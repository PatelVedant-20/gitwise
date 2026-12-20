"""Scoring stored answers. Pure functions: no database, no network, no provider.

Three measures, as counts with the number of questions they are out of:

* Retrieval hit: an expected file is among the chunks chosen for the prompt. Also reported for
  the wider list of fused search results, and for the files the prompt really showed.
* Citation validity: every `[path:Lstart-Lend]` in the raw answer names a file of the pinned
  checkout and lines that exist in it. The app's own citation parser reads the answer, so
  "a citation" means the same here as in the product.
* Refusal: for a question the code cannot answer, the answer says so and cites nothing that
  does not exist.

Questions about test files are reported on their own, because tests are not embedded (ADR-0017)
and are found only by words. Whether an answer is a refusal is decided by phrases, which is
approximate; the answers themselves are in the report so that it can be read.
"""

import re
from dataclasses import asdict, dataclass, field
from typing import Any

from app.services.citations import process_citations
from evaluation.checkout import as_shown
from evaluation.questions import Question, QuestionSet

OFF = "rerank-off"
ON = "rerank-on"
SETTINGS = (OFF, ON)


@dataclass(frozen=True)
class Answer:
    """What one question produced under one setting. This is what the run stores."""

    question_id: str
    setting: str
    answer: str  # The model's text before the app removes citations it cannot verify
    model: str
    tokens_in: int
    tokens_out: int
    selected_files: list[str]  # Files of the chunks chosen for the prompt, best first
    candidate_files: list[str]  # Files of all fused search results, best first
    prompt_files: list[str]  # Files of the excerpts the model was shown
    reranked: bool

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, raw: dict[str, Any]) -> "Answer":
        return cls(**raw)


_REFUSAL = [
    re.compile(pattern, re.IGNORECASE)
    for pattern in (
        r"\b(?:do|does|did)\s+not\s+(?:\w+\s+){0,3}?(?:contain|include|mention|cover|show|"
        r"provide|have|appear|define|offer|support|answer|specify|describe|exist)",
        r"\b(?:don't|doesn't|didn't)\s+(?:\w+\s+){0,3}?(?:contain|include|mention|cover|show|"
        r"provide|have|appear|define|offer|support|answer|specify|describe|exist)",
        r"\b(?:cannot|can't|can not|could not|couldn't|unable to)\s+(?:\w+\s+){0,2}?"
        r"(?:find|locate|determine|answer|see|confirm)",
        r"\bno\s+(?:\w+\s+){0,3}?(?:mention|information|evidence|reference|support|such|"
        r"function|option|validator|adapter|api|implementation|feature)",
        r"\bnot\s+(?:\w+\s+){0,2}?(?:found|present|shown|included|provided|available|defined|"
        r"covered)",
        r"\b(?:isn't|aren't|is not|are not)\s+(?:\w+\s+){0,3}?(?:in|part of|among|covered|"
        r"shown|present|included|provided)",
    )
]


def says_not_found(answer: str) -> bool:
    """Whether the answer states that the code does not contain what was asked."""
    return any(pattern.search(answer) for pattern in _REFUSAL)


def facts_mentioned(answer: str, facts: tuple[str, ...]) -> int:
    """How many of the question's fact strings appear in the answer (case-insensitive).
    Crude: a fact can be present and wrong, or right in other words. Informational only."""
    lowered = answer.lower()
    return sum(1 for fact in facts if fact.lower() in lowered)


@dataclass(frozen=True)
class QuestionScore:
    question: Question
    answer: Answer | None  # None: no stored answer (the run was paused or failed)
    selected_hit: bool = False
    candidate_hit: bool = False
    prompt_hit: bool = False
    all_expected_selected: bool = False
    citations_found: int = 0
    citations_valid: int = 0
    cites_expected: bool = False
    refused: bool = False
    facts: int = 0


def score_question(
    question: Question, answer: Answer | None, files: dict[str, int]
) -> QuestionScore:
    if answer is None:
        return QuestionScore(question, None)
    checked = process_citations(answer.answer, as_shown(files))
    expected = set(question.expected_files)
    return QuestionScore(
        question=question,
        answer=answer,
        selected_hit=bool(expected & set(answer.selected_files)),
        candidate_hit=bool(expected & set(answer.candidate_files)),
        prompt_hit=bool(expected & set(answer.prompt_files)),
        all_expected_selected=bool(expected) and expected <= set(answer.selected_files),
        citations_found=checked.found,
        citations_valid=checked.found - checked.dropped,
        cites_expected=any(c.path in expected for c in checked.citations),
        refused=says_not_found(answer.answer),
        facts=facts_mentioned(answer.answer, question.facts),
    )


@dataclass(frozen=True)
class Group:
    """Counts for one group of answerable questions."""

    name: str
    scores: list[QuestionScore] = field(default_factory=list)

    @property
    def n(self) -> int:
        return len(self.scores)

    @property
    def answered(self) -> list[QuestionScore]:
        return [s for s in self.scores if s.answer is not None]

    def count(self, attribute: str) -> int:
        return sum(1 for s in self.answered if getattr(s, attribute))

    @property
    def citations_found(self) -> int:
        return sum(s.citations_found for s in self.answered)

    @property
    def citations_valid(self) -> int:
        return sum(s.citations_valid for s in self.answered)

    @property
    def with_citation(self) -> int:
        return sum(1 for s in self.answered if s.citations_found > 0)

    @property
    def all_valid(self) -> int:
        """Answers that cite something and whose citations are all real."""
        return sum(
            1
            for s in self.answered
            if s.citations_found > 0 and s.citations_valid == s.citations_found
        )


@dataclass(frozen=True)
class Refusals:
    scores: list[QuestionScore] = field(default_factory=list)

    @property
    def n(self) -> int:
        return len(self.scores)

    @property
    def answered(self) -> list[QuestionScore]:
        return [s for s in self.scores if s.answer is not None]

    @property
    def refused(self) -> int:
        return sum(1 for s in self.answered if s.refused)

    @property
    def invented(self) -> int:
        """Answers with a citation that points at nothing real."""
        return sum(1 for s in self.answered if s.citations_valid < s.citations_found)

    @property
    def clean(self) -> int:
        """Refused, and invented no citation."""
        return sum(1 for s in self.answered if s.refused and s.citations_valid == s.citations_found)

    @property
    def cited_anything(self) -> int:
        return sum(1 for s in self.answered if s.citations_found > 0)


@dataclass(frozen=True)
class Report:
    repo: str
    sha: str
    setting: str
    main: Group  # Answerable questions that are not about a test file
    tests: Group  # Answerable questions about a test file
    refusals: Refusals
    reranked: int  # Questions whose chunks the cross-encoder really reordered
    answered: int
    total: int


def score_setting(
    qs: QuestionSet, answers: dict[str, Answer], files: dict[str, int], setting: str
) -> Report:
    scores = [score_question(q, answers.get(q.id), files) for q in qs.questions]
    answerable = [s for s in scores if s.question.answerable]
    main = Group("answerable, not about a test file")
    tests = Group("about a test file")
    for s in answerable:
        (tests if "test" in s.question.tags else main).scores.append(s)
    return Report(
        repo=qs.repo,
        sha=qs.sha,
        setting=setting,
        main=main,
        tests=tests,
        refusals=Refusals([s for s in scores if not s.question.answerable]),
        reranked=sum(1 for s in scores if s.answer is not None and s.answer.reranked),
        answered=sum(1 for s in scores if s.answer is not None),
        total=len(scores),
    )


def _of(count: int, total: int) -> str:
    return f"{count}/{total}"


def format_report(reports: list[Report]) -> str:
    """A plain-text comparison of the settings, as counts out of the number of questions."""
    first = reports[0]
    lines = [f"{first.repo} at {first.sha[:12]}"]
    sizes = (
        f"{first.main.n} answerable (not test) + {first.tests.n} about a test file "
        f"+ {first.refusals.n} unanswerable"
    )
    lines.append(f"Questions: {sizes}. A sample this small moves by whole questions: one question")
    lines.append("is a large share of every figure below, so read them as counts, not rates.")
    lines.append("")
    header = f"{'':56}" + "".join(f"{r.setting:>14}" for r in reports)
    lines.append(header)

    def row(label: str, values: list[str]) -> None:
        lines.append(f"{label:56}" + "".join(f"{v:>14}" for v in values))

    row("answers stored", [_of(r.answered, r.total) for r in reports])
    row("questions whose chunks were reranked", [_of(r.reranked, r.answered) for r in reports])
    for title, pick in (
        ("ANSWERABLE, NOT ABOUT A TEST FILE", "main"),
        ("ABOUT A TEST FILE", "tests"),
    ):
        lines.append("")
        lines.append(title)
        groups = [getattr(r, pick) for r in reports]
        row(
            "retrieval hit: expected file among the chosen chunks",
            [_of(g.count("selected_hit"), len(g.answered)) for g in groups],
        )
        row(
            "retrieval hit: expected file among the 30 search results",
            [_of(g.count("candidate_hit"), len(g.answered)) for g in groups],
        )
        row(
            "retrieval hit: expected file shown in the prompt",
            [_of(g.count("prompt_hit"), len(g.answered)) for g in groups],
        )
        row(
            "every expected file among the chosen chunks",
            [_of(g.count("all_expected_selected"), len(g.answered)) for g in groups],
        )
        row(
            "citations that exist in the checkout",
            [_of(g.citations_valid, g.citations_found) for g in groups],
        )
        row(
            "answers with at least one citation",
            [_of(g.with_citation, len(g.answered)) for g in groups],
        )
        row(
            "answers whose citations are all real",
            [_of(g.all_valid, len(g.answered)) for g in groups],
        )
        row(
            "answers citing an expected file",
            [_of(g.count("cites_expected"), len(g.answered)) for g in groups],
        )
    lines.append("")
    lines.append("UNANSWERABLE (the code does not contain the answer)")
    row(
        "answer says it cannot be found",
        [_of(r.refusals.refused, len(r.refusals.answered)) for r in reports],
    )
    row(
        "invented a citation (path or lines that do not exist)",
        [_of(r.refusals.invented, len(r.refusals.answered)) for r in reports],
    )
    row(
        "refused and invented nothing",
        [_of(r.refusals.clean, len(r.refusals.answered)) for r in reports],
    )
    row(
        "cited anything at all",
        [_of(r.refusals.cited_anything, len(r.refusals.answered)) for r in reports],
    )
    lines.append("")
    lines.append("Whether an answer 'says it cannot be found' is decided by phrases, so it is")
    lines.append("approximate. Read the answers (see the per-question list) before relying on it.")
    return "\n".join(lines)


def format_questions(reports: list[Report]) -> str:
    """One block per question and setting: what was retrieved, cited, and answered."""
    lines: list[str] = []
    for report in reports:
        lines.append(f"--- {report.setting} ---")
        groups = [report.main.scores, report.tests.scores, report.refusals.scores]
        for score in (s for group in groups for s in group):
            q = score.question
            if score.answer is None:
                lines.append(f"{q.id}: no stored answer")
                continue
            if q.answerable:
                facts = f"facts {score.facts}/{len(q.facts)}"
                detail = (
                    f"chosen {'hit' if score.selected_hit else 'MISS'}, "
                    f"search {'hit' if score.candidate_hit else 'MISS'}, "
                    f"citations {score.citations_valid}/{score.citations_found} real, "
                    f"cites expected {'yes' if score.cites_expected else 'no'}, {facts}"
                )
            else:
                detail = (
                    f"refused {'yes' if score.refused else 'NO'}, "
                    f"citations {score.citations_valid}/{score.citations_found} real"
                )
            lines.append(f"{q.id} [{', '.join(q.tags)}] {detail}")
            lines.append(f"    expected: {', '.join(q.expected_files) or '-'}")
            lines.append(f"    chosen:   {', '.join(dict.fromkeys(score.answer.selected_files))}")
            lines.append(f"    answer:   {score.answer.answer.strip()[:600]!r}")
    return "\n".join(lines)
