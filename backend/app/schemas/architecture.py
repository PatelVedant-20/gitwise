"""The architecture overview: groups of files (folders) and how they depend on each other."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field


class ArchitectureGroup(BaseModel):
    id: str = Field(
        description='The same id the graph endpoint gives that folder, for example "folder:app".'
    )
    path: str = Field(description='The folder, or "(root)" for files at the top level.')
    label: str = Field(description="A short name for the group.")
    description: str = Field(description="One or two sentences about what the group is for.")
    files: int
    loc: int
    languages: list[str] = Field(description="The two languages with the most lines.")
    key_files: list[str] = Field(description="The files most other files import.")


class ArchitectureConnection(BaseModel):
    source: str = Field(description="Group id of the importing side.")
    target: str = Field(description="Group id of the imported side.")
    weight: int = Field(description="How many file-level imports this stands for.")
    mutual: bool = Field(description="True if the target also imports the source (a cycle).")


class Architecture(BaseModel):
    """What is stored. Groups and connections always come from the dependency graph; only
    `label` and `description` can come from a model, and `source` says which."""

    source: Literal["model", "deterministic"] = Field(
        description="`model` if a model wrote the labels and descriptions, `deterministic` if "
        "they were built from the folder names and counts."
    )
    depth: int = Field(description="Folder levels per group.")
    groups: list[ArchitectureGroup]
    connections: list[ArchitectureConnection]
    truncated: bool = Field(description="True if small groups or connections were left out.")


class ArchitectureOut(Architecture):
    repo_id: int
    generated_at: datetime | None = Field(
        default=None, description="Null when computed on the fly instead of stored."
    )
