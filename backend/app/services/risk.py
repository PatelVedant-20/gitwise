"""Builds the risk report: outdated dependencies, untested folders and secret-looking strings.

Secrets and manifests are read from the files while they are on disk (`ScanCollector`, fed
during parsing). Untested folders come from the stored file list. Registry lookups happen
after the temp folder is gone, so a slow registry never holds a repository on disk.
"""

import logging
from dataclasses import dataclass, field
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.analysis.manifests import (
    Dependency,
    is_manifest,
    is_outdated,
    majors_behind,
    parse_manifest,
)
from app.analysis.registry import Package, RegistryClient, normalize
from app.analysis.secrets import scan_text
from app.analysis.untested import find_untested_folders
from app.models import Analysis, AnalysisKind, FileNode
from app.schemas.analysis import DependencyStatus, RiskReport, SecretFinding, UntestedFolder
from app.services.analysis_store import save_analysis

logger = logging.getLogger("app.risk")

MAX_MANIFESTS = 30
MAX_MANIFEST_CHARS = 256_000
MAX_SECRETS = 200
MAX_DEPENDENCIES = 300
MAX_LOOKUPS = 200
REGISTRY_BUDGET_SECONDS = 30.0

_STATUS_ORDER = {"outdated": 0, "unknown": 1, "ok": 2, "unpinned": 3}


@dataclass
class ScanCollector:
    """Small facts gathered per file while parsing: manifests to read and secrets found."""

    manifests: dict[str, str] = field(default_factory=dict)
    secrets: list[SecretFinding] = field(default_factory=list)
    secrets_total: int = 0

    def add_file(self, path: str, text: str) -> None:
        if (
            is_manifest(path)
            and len(self.manifests) < MAX_MANIFESTS
            and len(text) <= MAX_MANIFEST_CHARS
        ):
            self.manifests[path] = text
        found = scan_text(path, text)
        self.secrets_total += len(found)
        room = MAX_SECRETS - len(self.secrets)
        if room > 0:
            self.secrets.extend(found[:room])


def _status(dependency: Dependency, latest: str | None) -> DependencyStatus:
    behind = majors_behind(dependency.declared, latest)
    status: Literal["ok", "outdated", "unpinned", "unknown"]
    if dependency.declared is None:
        status = "unpinned"
    elif behind is None:
        status = "unknown"
    else:
        status = "outdated" if is_outdated(behind) else "ok"
    return DependencyStatus(
        name=dependency.name,
        ecosystem=dependency.ecosystem,
        manifest=dependency.manifest,
        spec=dependency.spec,
        declared=dependency.declared,
        latest=latest,
        status=status,
        majors_behind=behind,
    )


async def assess(
    registry: RegistryClient, dependencies: list[Dependency]
) -> list[DependencyStatus]:
    """Every dependency with its status, outdated ones first. Never raises."""
    # Only pinned requirements can be behind, so only those are looked up.
    wanted: list[Package] = []
    for dependency in dependencies:
        canonical = normalize(dependency.ecosystem, dependency.name)
        package = (dependency.ecosystem, canonical or "")
        if dependency.declared is not None and canonical and package not in wanted:
            wanted.append(package)
    latest = await registry.lookup_many(
        wanted[:MAX_LOOKUPS], budget_seconds=REGISTRY_BUDGET_SECONDS
    )

    statuses = []
    for dependency in dependencies:
        canonical = normalize(dependency.ecosystem, dependency.name)
        found = latest.get((dependency.ecosystem, canonical or ""))
        statuses.append(_status(dependency, found))
    statuses.sort(key=lambda s: (_STATUS_ORDER[s.status], -(s.majors_behind or 0), s.name.lower()))
    return statuses


async def assess_dependencies(
    registry: RegistryClient, manifests: dict[str, str]
) -> list[DependencyStatus]:
    """Parse the manifests and assess what they declare."""
    dependencies = [d for path, text in manifests.items() for d in parse_manifest(path, text)]
    return await assess(registry, dependencies)


async def build_risk_report(
    session: AsyncSession, repo_id: int, scan: ScanCollector, registry: RegistryClient
) -> RiskReport:
    untested = await _untested(session, repo_id)
    dependencies = await assess_dependencies(registry, scan.manifests)
    return RiskReport(
        dependencies=dependencies[:MAX_DEPENDENCIES],
        dependencies_total=len(dependencies),
        outdated_total=sum(1 for d in dependencies if d.status == "outdated"),
        untested_folders=untested,
        untested_total=len(untested),
        secrets=scan.secrets,
        secrets_total=scan.secrets_total,
    )


async def _untested(session: AsyncSession, repo_id: int) -> list[UntestedFolder]:
    rows = (
        await session.execute(
            select(FileNode.path, FileNode.language, FileNode.loc).where(
                FileNode.repo_id == repo_id
            )
        )
    ).all()
    return find_untested_folders((path, language, loc) for path, language, loc in rows)


async def refresh_risk_report(
    session: AsyncSession, repo_id: int, registry: RegistryClient
) -> RiskReport | None:
    """Re-check the stored dependencies against the registries and recompute untested folders.

    Secrets and the manifests were read from files that are gone, so those are kept as they
    were. Returns None if the repository has no risk report yet.
    """
    stored_findings = await session.scalar(
        select(Analysis.findings).where(
            Analysis.repo_id == repo_id, Analysis.kind == AnalysisKind.RISK
        )
    )
    if stored_findings is None:
        return None
    stored = RiskReport.model_validate(stored_findings)
    dependencies = await assess(
        registry,
        [
            Dependency(d.name, d.ecosystem, d.manifest, d.spec, d.declared)
            for d in stored.dependencies
        ],
    )
    untested = await _untested(session, repo_id)
    report = stored.model_copy(
        update={
            "dependencies": dependencies,
            "dependencies_total": max(stored.dependencies_total, len(dependencies)),
            "outdated_total": sum(1 for d in dependencies if d.status == "outdated"),
            "untested_folders": untested,
            "untested_total": len(untested),
        }
    )
    await save_analysis(session, repo_id, AnalysisKind.RISK, report)
    await session.commit()
    return report


async def run_risk_report(
    session: AsyncSession, repo_id: int, scan: ScanCollector, registry: RegistryClient
) -> RiskReport:
    report = await build_risk_report(session, repo_id, scan, registry)
    await save_analysis(session, repo_id, AnalysisKind.RISK, report)
    await session.commit()
    logger.info(
        "risk report saved",
        extra={
            "repo_id": repo_id,
            "outdated": report.outdated_total,
            "untested": report.untested_total,
            "secrets": report.secrets_total,  # A count only: values are never kept
        },
    )
    return report
