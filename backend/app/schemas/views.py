"""Response shapes for browsing an indexed repository: tree, files, graph and analysis."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.analysis import CommitInsights, ComplexityReport, HotspotReport, RiskReport


class TreeNode(BaseModel):
    name: str
    path: str = Field(description='Repository-relative path. "" for the root.')
    kind: Literal["dir", "file"]
    language: str | None = None
    loc: int = Field(description="Lines of code. For a folder, the sum over everything in it.")
    complexity: int | None = Field(
        default=None, description="Highest function complexity. For a folder, the highest below."
    )
    churn: int | None = None
    children: list["TreeNode"] = Field(
        default_factory=list, description="Folders first, then files, by name."
    )


class TreeOut(BaseModel):
    repo_id: int
    file_count: int
    root: TreeNode


class FileOut(BaseModel):
    path: str
    language: str | None
    loc: int = Field(description="Number of lines in the file.")
    content: str = Field(
        description=(
            "The file text, rebuilt from the index. Lines are joined with newlines, without a "
            "final one, and a line of only whitespace comes back empty."
        )
    )
    truncated: bool = Field(description="True if `content` stops early because of the size limit.")
    complexity: int | None
    churn: int | None


class GraphNode(BaseModel):
    id: str = Field(description='Opaque and stable, for example "folder:app" or "file:app/a.py".')
    kind: Literal["folder", "file", "external"]
    label: str
    path: str | None = Field(description="Folder or file path; null for external packages.")
    files: int
    loc: int
    max_ccn: int | None
    language: str | None
    internal_edges: int = Field(description="Imports between files inside this folder.")


class GraphEdge(BaseModel):
    source: str
    target: str
    weight: int = Field(description="How many file-level imports this edge stands for.")
    mutual: bool = Field(description="True if the target also imports the source (a cycle).")


class GraphOut(BaseModel):
    depth: int
    expanded: list[str]
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    truncated: bool = Field(description="True if nodes or external packages were cut to a cap.")


class RunState(BaseModel):
    """The state of the latest analysis run for a repository."""

    state: Literal["running", "done", "partial", "failed"]
    started_at: datetime
    finished_at: datetime | None = None
    error_code: str | None = Field(
        default=None, description="Why a step failed, for example github_rate_limited."
    )


class AnalysisOut(BaseModel):
    repo_id: int
    run: RunState | None = Field(description="Null if no run was seen in the last day.")
    commit_insights: CommitInsights | None
    complexity: ComplexityReport | None
    hotspots: HotspotReport | None
    risk: RiskReport | None
    updated_at: dict[str, datetime] = Field(
        description="When each kind (commit_insights, complexity, hotspots, risk) was computed."
    )
    notes: dict[str, str] = Field(
        default_factory=dict,
        description=(
            "One-sentence model-written notes on findings, by key: `complexity:<path>`, "
            "`hotspot:<path>`, `dependency:<manifest>:<name>` and `untested:<folder>`. A "
            "finding without a note has none yet. Secrets never get one."
        ),
    )


class AnalysisRunOut(BaseModel):
    repo_id: int
    run: RunState


class StackItemOut(BaseModel):
    name: str
    version: str | None = Field(default=None, description="The version the manifest asks for.")
    source: str = Field(description="The manifest this was read from.")


class LanguageOut(BaseModel):
    name: str
    loc: int
    share: float = Field(description="Fraction of counted lines, 0 to 1.")


class StackOut(BaseModel):
    languages: list[LanguageOut]
    frameworks: list[StackItemOut]
    tools: list[StackItemOut]
    manifests: list[str]


class RunStepOut(BaseModel):
    label: str
    command: str
    source: str = Field(description="The manifest that states or implies this command.")


class SummaryOut(BaseModel):
    """The overview of a repository. The stack and the steps are read from manifests; only
    `overview` is written by a model."""

    repo_id: int
    status: Literal["ready", "missing"] = Field(
        description="`missing` when the overview could not be written yet; the stack and steps "
        "can still be present. An analysis re-run tries again."
    )
    overview: str | None = None
    stack: StackOut | None = None
    run_steps: list[RunStepOut] | None = None
    generated_at: datetime | None = None
