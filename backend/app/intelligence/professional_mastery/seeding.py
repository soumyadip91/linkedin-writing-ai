"""Import the original seed corpus (D-12): taxonomy, writing modes with rubrics, knowledge items and golden queries.

Idempotent. Domains, skills, rubrics and modes are matched by slug; existing ones are left as they are, because
an administrator may have edited them since. Knowledge items that already exist (by slug) are skipped. New items
arrive as version 1 *in review*, with no author: nothing is retrievable until an approver reviews the corpus and
publishes it. Golden queries are added when the same query and mode are not already present.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.mastery import (
    KNOWLEDGE_KINDS,
    KnowledgeItem,
    KnowledgeItemVersion,
    MasteryGoldenQuery,
    ProfessionalDomain,
    ProfessionalSkill,
    Rubric,
    RubricCriterion,
    WritingMode,
    WritingModeSkill,
)

SEED_DIR = Path(__file__).parent / "seed"


@dataclass
class SeedReport:
    domains: int = 0
    skills: int = 0
    modes: int = 0
    rubrics: int = 0
    items: int = 0
    items_skipped: int = 0
    golden_queries: int = 0
    warnings: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return self.__dict__.copy()


def _load(path: Path) -> dict[str, Any]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{path.name} must contain a mapping")
    return data


async def _skill_index(session: AsyncSession) -> dict[str, ProfessionalSkill]:
    rows = await session.execute(
        select(ProfessionalDomain.slug, ProfessionalSkill).join(
            ProfessionalSkill, ProfessionalSkill.domain_id == ProfessionalDomain.id
        )
    )
    return {f"{domain_slug}/{skill.slug}": skill for domain_slug, skill in rows.all()}


async def import_taxonomy(session: AsyncSession, data: dict[str, Any], report: SeedReport) -> None:
    for d_order, d in enumerate(data["domains"]):
        domain = await session.scalar(select(ProfessionalDomain).where(ProfessionalDomain.slug == d["slug"]))
        if domain is None:
            domain = ProfessionalDomain(
                slug=d["slug"], name=d["name"], description=d.get("description", ""), sort_order=d_order
            )
            session.add(domain)
            await session.flush()
            report.domains += 1
        existing = set(
            await session.scalars(select(ProfessionalSkill.slug).where(ProfessionalSkill.domain_id == domain.id))
        )
        for s_order, s in enumerate(d.get("skills", [])):
            if s["slug"] in existing:
                continue
            session.add(
                ProfessionalSkill(
                    domain_id=domain.id,
                    slug=s["slug"],
                    name=s["name"],
                    description=s.get("description", ""),
                    sort_order=s_order,
                )
            )
            report.skills += 1
    await session.flush()


async def import_modes(session: AsyncSession, data: dict[str, Any], report: SeedReport) -> None:
    skills = await _skill_index(session)
    for order, m in enumerate(data["modes"]):
        if await session.scalar(select(WritingMode.id).where(WritingMode.slug == m["slug"])):
            continue
        rubric_slug = m["slug"]
        rubric = await session.scalar(select(Rubric).where(Rubric.slug == rubric_slug))
        if rubric is None:
            spec = m["rubric"]
            rubric = Rubric(slug=rubric_slug, name=spec["name"], description=spec.get("description", ""))
            session.add(rubric)
            await session.flush()
            for c_order, c in enumerate(spec["criteria"]):
                session.add(
                    RubricCriterion(
                        rubric_id=rubric.id,
                        key=c["key"],
                        name=c["name"],
                        description=c["description"],
                        guidance=c.get("guidance", ""),
                        blocking=bool(c.get("blocking", False)),
                        sort_order=c_order,
                    )
                )
            report.rubrics += 1
        mode = WritingMode(
            slug=m["slug"],
            name=m["name"],
            purpose=m["purpose"],
            audience_guidance=m["audience_guidance"],
            objectives=list(m.get("objectives", [])),
            techniques=list(m.get("techniques", [])),
            structures=list(m.get("structures", [])),
            editorial_requirements=list(m.get("editorial_requirements", [])),
            output_format=dict(m.get("output_format", {})),
            rubric_id=rubric.id,
            sort_order=order,
        )
        session.add(mode)
        await session.flush()
        seen: set[str] = set()
        for required, refs in ((True, m["skills"].get("required", [])), (False, m["skills"].get("optional", []))):
            for ref in refs:
                skill = skills.get(ref)
                if skill is None:
                    report.warnings.append(f"Mode {m['slug']} names an unknown skill {ref}.")
                    continue
                if ref in seen:
                    continue
                seen.add(ref)
                session.add(WritingModeSkill(mode_id=mode.id, skill_id=skill.id, required=required))
        report.modes += 1
    await session.flush()


async def import_knowledge(session: AsyncSession, data: dict[str, Any], report: SeedReport) -> None:
    skills = await _skill_index(session)
    modes = set(await session.scalars(select(WritingMode.slug)))
    domain = data["domain"]
    now = datetime.now(UTC)
    for entry in data["items"]:
        slug = entry["slug"]
        if await session.scalar(select(KnowledgeItem.id).where(KnowledgeItem.slug == slug)):
            report.items_skipped += 1
            continue
        skill = skills.get(f"{domain}/{entry['skill']}")
        if skill is None:
            report.warnings.append(f"{slug}: unknown skill {domain}/{entry['skill']}; skipped.")
            continue
        if entry["kind"] not in KNOWLEDGE_KINDS or entry["kind"] == "research_finding":
            # Research findings need a registered source with a rights record; the seed is original writing only.
            report.warnings.append(f"{slug}: kind {entry['kind']} cannot be seeded as original writing; skipped.")
            continue
        texts = [entry.get(k, "") for k in ("title", "principle", "explanation", "application", "limitations")]
        if not all(isinstance(t, str) for t in [*texts, *entry.get("examples", [])]):
            report.warnings.append(f"{slug}: every text field and example must be plain text; skipped.")
            continue
        entry_modes = list(entry.get("modes", []))
        unknown = sorted(set(entry_modes) - modes)
        if unknown:
            report.warnings.append(f"{slug}: unknown modes {', '.join(unknown)}; skipped.")
            continue
        item = KnowledgeItem(
            skill_id=skill.id, slug=slug, kind=entry["kind"], priority=int(entry.get("priority", 3)), status="in_review"
        )
        session.add(item)
        await session.flush()
        session.add(
            KnowledgeItemVersion(
                knowledge_item_id=item.id,
                version=1,
                title=entry["title"],
                principle=entry["principle"],
                explanation=entry["explanation"],
                application=entry["application"],
                examples=list(entry.get("examples", [])),
                limitations=entry.get("limitations", ""),
                source_type="original",
                applicable_modes=entry_modes,
                applicable_content_types=list(entry.get("content_types", [])),
                validation_status="in_review",
                change_note="Seed corpus import (original writing, D-12).",
                submitted_at=now,
            )
        )
        report.items += 1
    await session.flush()


async def import_golden(session: AsyncSession, data: dict[str, Any], report: SeedReport) -> None:
    for q in data["queries"]:
        exists = await session.scalar(
            select(MasteryGoldenQuery.id).where(
                MasteryGoldenQuery.query == q["query"],
                MasteryGoldenQuery.mode_slug.is_(None)
                if q.get("mode") is None
                else MasteryGoldenQuery.mode_slug == q["mode"],
            )
        )
        if exists:
            continue
        session.add(
            MasteryGoldenQuery(
                query=q["query"], mode_slug=q.get("mode"), expected_item_slugs=list(q["expect"]), k=int(q.get("k", 8))
            )
        )
        report.golden_queries += 1
    await session.flush()


async def import_seed(session: AsyncSession, seed_dir: Path = SEED_DIR) -> SeedReport:
    """Run inside a system-context transaction. Returns what was added."""
    report = SeedReport()
    await import_taxonomy(session, _load(seed_dir / "taxonomy.yaml"), report)
    await import_modes(session, _load(seed_dir / "modes.yaml"), report)
    for path in sorted((seed_dir / "knowledge").glob("*.yaml")):
        await import_knowledge(session, _load(path), report)
    await import_golden(session, _load(seed_dir / "golden.yaml"), report)
    return report
