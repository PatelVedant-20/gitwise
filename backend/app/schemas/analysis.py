"""Shapes of the `findings` stored in the `analyses` table. Later commits add more kinds."""

from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field


class WeeklyCommits(BaseModel):
    week_start: date = Field(description="Monday of the week, UTC.")
    commits: int


class Contributor(BaseModel):
    login: str
    commits: int


class FolderActivity(BaseModel):
    folder: str = Field(description='Top-level folder, or "(root)" for files at the top.')
    commits: int = Field(description="Sampled commits that touched this folder.")
    contributors: list[Contributor] = Field(description="Most active first.")


class CommitInsights(BaseModel):
    """Findings for `AnalysisKind.COMMIT_INSIGHTS`."""

    window_weeks: int
    weekly: list[WeeklyCommits] = Field(description="Oldest first, always `window_weeks` long.")
    total_commits: int = Field(description="Commits inside the weekly window.")
    last_activity: datetime | None
    folders: list[FolderActivity] = Field(description="Busiest first.")
    # Input for the hotspot score (commit 39): how many sampled commits touched each file in
    # the churn window. Capped to the busiest files so the row stays small.
    file_churn: dict[str, int]
    churn_window_days: int
    sampled_commits: int = Field(
        description="Commits whose changed files were read; folder and churn cover only these."
    )
    partial: bool = Field(
        description="True if rate limits or caps cut the history short: numbers are lower bounds."
    )


class ComplexityThresholds(BaseModel):
    function_ccn: int = Field(description="A function is flagged when its complexity is over this.")
    file_lines: int = Field(description="A file is flagged when it has more lines than this.")


class FlaggedFile(BaseModel):
    path: str
    loc: int
    max_ccn: int | None = Field(
        description="Highest complexity of any function; null if unmeasured."
    )
    reasons: list[Literal["complex_function", "large_file"]]


class ComplexityReport(BaseModel):
    """Findings for `AnalysisKind.COMPLEXITY`."""

    thresholds: ComplexityThresholds
    files_total: int
    files_measured: int = Field(description="Files in a language complexity is measured for.")
    max_ccn: int | None
    average_max_ccn: float | None = Field(description="Mean of each measured file's highest CCN.")
    flagged_total: int
    flagged: list[FlaggedFile] = Field(description="Worst first, capped; see `flagged_total`.")
