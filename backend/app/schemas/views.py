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


class AnalysisRunOut(BaseModel):
    repo_id: int
    run: RunState
