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


class Hotspot(BaseModel):
    path: str
    churn: int = Field(description="Sampled commits touching the file in the churn window.")
    max_ccn: int = Field(description="Highest cyclomatic complexity of any function in the file.")
    churn_norm: float = Field(description="churn divided by the highest churn in the repo, 0 to 1.")
    complexity_norm: float = Field(
        description="max_ccn divided by the highest in the repo, 0 to 1."
    )
    score: float = Field(description="churn_norm times complexity_norm, 0 to 1. Higher is worse.")


class HotspotReport(BaseModel):
    """Findings for `AnalysisKind.HOTSPOTS`."""

    churn_window_days: int
    churn_available: bool = Field(
        description="False if commit history was not analysed, so no file has churn."
    )
    sampled_commits: int = Field(description="Commits the churn numbers are based on.")
    partial: bool = Field(description="True if the churn numbers are a sample, not all commits.")
    hotspots: list[Hotspot] = Field(description="Highest score first.")


class DependencyStatus(BaseModel):
    name: str
    ecosystem: Literal["npm", "pypi"]
    manifest: str = Field(description="Path of the file that declares it.")
    spec: str = Field(description="The version requirement as written, for example ^17.0.2.")
    declared: str | None = Field(description="The version the requirement pins to, if it pins one.")
    latest: str | None = Field(description="Latest version in the registry, if it was reachable.")
    status: Literal["ok", "outdated", "unpinned", "unknown"] = Field(
        description=(
            "outdated: two or more major versions behind. unpinned: the requirement allows "
            "the latest version. unknown: the registry could not be reached or has no such package."
        )
    )
    majors_behind: int | None


class UntestedFolder(BaseModel):
    folder: str = Field(description='Folder path, or "(root)".')
    source_files: int
    loc: int


class SecretFinding(BaseModel):
    """Where a secret-looking string is. The value itself is never stored or logged."""

    path: str
    line: int = Field(description="1-based.")
    type: str = Field(description="For example aws_access_key or generic_secret.")


class RiskReport(BaseModel):
    """Findings for `AnalysisKind.RISK`: outdated dependencies, untested code and secrets."""

    dependencies: list[DependencyStatus] = Field(description="Outdated first; capped.")
    dependencies_total: int
    outdated_total: int
    untested_folders: list[UntestedFolder] = Field(description="Largest first; capped.")
    untested_total: int
    secrets: list[SecretFinding] = Field(description="Capped; see `secrets_total`.")
    secrets_total: int
