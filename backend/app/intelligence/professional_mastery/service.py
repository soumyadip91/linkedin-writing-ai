"""Knowledge governance: drafting, review, approval, retirement and the source rights gate.

Lifecycle of a knowledge version: draft -> in_review -> approved (or rejected). Approving a version supersedes the
previously approved one and makes it the item's current version. Content is frozen once a version leaves draft
(database trigger); edits after that create a new draft version. Nothing here affects retrieval until a publish
job captures the approved versions and passes the regression suite.

Approver is not author: when more than one account can approve, a version cannot be approved by the account that
wrote it. Seeded versions have no author and can be approved by any approver.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import Conflict, Forbidden, NotFound, ValidationFailed
from app.models import Permission, Role, role_permissions, user_roles
from app.models.mastery import (
    SOURCE_TYPE_FOR_RIGHTS,
    KnowledgeItem,
    KnowledgeItemVersion,
    KnowledgeSource,
    ProfessionalDomain,
    ProfessionalSkill,
    WritingMode,
)

CONTENT_FIELDS = (
    "title",
    "principle",
    "explanation",
    "application",
    "examples",
    "limitations",
    "knowledge_resource_id",
    "source_type",
    "applicable_modes",
    "applicable_content_types",
)
SLUG_RE = re.compile(r"^[a-z0-9]+(?:[-.][a-z0-9]+)*$")


def _now() -> datetime:
    return datetime.now(UTC)


@dataclass
class VersionInput:
    title: str
    principle: str
    explanation: str
    application: str
    examples: list[str]
    limitations: str
    source_type: str
    knowledge_resource_id: uuid.UUID | None
    applicable_modes: list[str]
    applicable_content_types: list[str]
    change_note: str | None = None


async def users_with_permission(session: AsyncSession, code: str) -> int:
    count = await session.scalar(
        select(func.count(func.distinct(user_roles.c.user_id)))
        .select_from(user_roles)
        .join(role_permissions, role_permissions.c.role_id == user_roles.c.role_id)
        .join(Permission, Permission.id == role_permissions.c.permission_id)
        .where(Permission.code == code)
    )
    return int(count or 0)


async def has_permission(session: AsyncSession, user_id: uuid.UUID, code: str) -> bool:
    found = await session.scalar(
        select(func.count())
        .select_from(user_roles)
        .join(Role, Role.id == user_roles.c.role_id)
        .join(role_permissions, role_permissions.c.role_id == Role.id)
        .join(Permission, Permission.id == role_permissions.c.permission_id)
        .where(user_roles.c.user_id == user_id, Permission.code == code)
    )
    return bool(found)


# ------------------------------------------------------------------------------------------ validation


async def validate_version(session: AsyncSession, data: VersionInput) -> None:
    """The rights gate (D-12) and references to modes that exist."""
    if data.source_type == "original":
        if data.knowledge_resource_id is not None:
            source = await session.get(KnowledgeSource, data.knowledge_resource_id)
            if source is None:
                raise ValidationFailed("The source does not exist.", code="source_not_found")
        return
    if data.knowledge_resource_id is None:
        raise ValidationFailed(
            "Knowledge that is not original writing must cite a registered source with a rights record.",
            code="source_required",
        )
    source = await session.get(KnowledgeSource, data.knowledge_resource_id)
    if source is None:
        raise ValidationFailed("The source does not exist.", code="source_not_found")
    if SOURCE_TYPE_FOR_RIGHTS[source.rights] != data.source_type:
        raise ValidationFailed(
            f"The source's rights ({source.rights}) do not match the source type ({data.source_type}).",
            code="rights_mismatch",
        )
    await _validate_modes(session, data.applicable_modes)


async def _validate_modes(session: AsyncSession, modes: list[str]) -> None:
    if not modes:
        return
    known = set(await session.scalars(select(WritingMode.slug).where(WritingMode.slug.in_(modes))))
    unknown = sorted(set(modes) - known)
    if unknown:
        raise ValidationFailed(f"Unknown writing modes: {', '.join(unknown)}.", code="unknown_mode")


# ------------------------------------------------------------------------------------------ reads


async def get_item(session: AsyncSession, item_id: uuid.UUID) -> KnowledgeItem:
    item = await session.get(KnowledgeItem, item_id)
    if item is None:
        raise NotFound("Knowledge item not found.", code="knowledge_not_found")
    return item


async def latest_version(session: AsyncSession, item_id: uuid.UUID) -> KnowledgeItemVersion:
    version = (
        await session.scalars(
            select(KnowledgeItemVersion)
            .where(KnowledgeItemVersion.knowledge_item_id == item_id)
            .order_by(KnowledgeItemVersion.version.desc())
            .limit(1)
        )
    ).one()
    return version


async def versions(session: AsyncSession, item_id: uuid.UUID) -> list[KnowledgeItemVersion]:
    return list(
        await session.scalars(
            select(KnowledgeItemVersion)
            .where(KnowledgeItemVersion.knowledge_item_id == item_id)
            .order_by(KnowledgeItemVersion.version.desc())
        )
    )


# ------------------------------------------------------------------------------------------ writes


async def create_item(
    session: AsyncSession,
    *,
    skill_id: uuid.UUID,
    slug: str,
    kind: str,
    priority: int,
    data: VersionInput,
    author: uuid.UUID | None,
) -> tuple[KnowledgeItem, KnowledgeItemVersion]:
    if not SLUG_RE.match(slug):
        raise ValidationFailed("Use lowercase letters, digits, dots and hyphens for the key.", code="invalid_slug")
    if await session.get(ProfessionalSkill, skill_id) is None:
        raise ValidationFailed("The skill does not exist.", code="skill_not_found")
    if await session.scalar(select(KnowledgeItem.id).where(KnowledgeItem.slug == slug)):
        raise Conflict("A knowledge item with this key already exists.", code="duplicate_slug")
    if kind == "research_finding" and data.source_type == "original":
        raise ValidationFailed("A research finding must cite its registered source.", code="source_required")
    await validate_version(session, data)
    await _validate_modes(session, data.applicable_modes)
    item = KnowledgeItem(skill_id=skill_id, slug=slug, kind=kind, priority=priority, status="draft", created_by=author)
    session.add(item)
    await session.flush()
    version = KnowledgeItemVersion(
        knowledge_item_id=item.id, version=1, created_by=author, validation_status="draft", **_content(data)
    )
    session.add(version)
    await session.flush()
    return item, version


def _content(data: VersionInput) -> dict[str, Any]:
    return {f: getattr(data, f) for f in CONTENT_FIELDS} | {"change_note": data.change_note}


async def edit_item(
    session: AsyncSession,
    item: KnowledgeItem,
    *,
    data: VersionInput,
    author: uuid.UUID | None,
    priority: int | None = None,
    skill_id: uuid.UUID | None = None,
) -> KnowledgeItemVersion:
    """Edit the open draft in place, or start a new draft version from the latest one."""
    if item.status == "retired":
        raise Conflict("Reinstate the item before editing it.", code="item_retired")
    if item.kind == "research_finding" and data.source_type == "original":
        raise ValidationFailed("A research finding must cite its registered source.", code="source_required")
    await validate_version(session, data)
    await _validate_modes(session, data.applicable_modes)
    if priority is not None:
        item.priority = priority
    if skill_id is not None and skill_id != item.skill_id:
        if await session.get(ProfessionalSkill, skill_id) is None:
            raise ValidationFailed("The skill does not exist.", code="skill_not_found")
        item.skill_id = skill_id
    latest = await latest_version(session, item.id)
    if latest.validation_status == "in_review":
        raise Conflict("This item has a version in review. Approve or reject it first.", code="version_in_review")
    if latest.validation_status == "draft":
        for name, value in _content(data).items():
            setattr(latest, name, value)
        latest.created_by = latest.created_by or author
        await session.flush()
        return latest
    version = KnowledgeItemVersion(
        knowledge_item_id=item.id,
        version=latest.version + 1,
        created_by=author,
        validation_status="draft",
        **_content(data),
    )
    session.add(version)
    await session.flush()
    return version


async def submit(session: AsyncSession, item: KnowledgeItem, actor: uuid.UUID) -> KnowledgeItemVersion:
    latest = await latest_version(session, item.id)
    if latest.validation_status != "draft":
        raise Conflict("Only a draft version can be submitted for review.", code="not_a_draft")
    latest.validation_status = "in_review"
    latest.submitted_by, latest.submitted_at = actor, _now()
    if item.current_version_id is None:
        item.status = "in_review"
    await session.flush()
    return latest


async def approve(
    session: AsyncSession, item: KnowledgeItem, actor: uuid.UUID, note: str | None = None
) -> KnowledgeItemVersion:
    latest = await latest_version(session, item.id)
    if latest.validation_status != "in_review":
        raise Conflict("Only a version in review can be approved.", code="not_in_review")
    if latest.created_by == actor and await users_with_permission(session, "mastery.approve") > 1:
        raise Forbidden("Another approver must review knowledge you wrote.", code="approver_is_author")
    if item.current_version_id is not None:
        previous = await session.get(KnowledgeItemVersion, item.current_version_id)
        if previous is not None and previous.validation_status == "approved":
            previous.validation_status = "superseded"
    latest.validation_status = "approved"
    latest.reviewed_by, latest.reviewed_at, latest.review_note = actor, _now(), note
    item.current_version_id = latest.id
    if item.status != "retired":
        item.status = "approved"
    await session.flush()
    return latest


async def reject(session: AsyncSession, item: KnowledgeItem, actor: uuid.UUID, note: str) -> KnowledgeItemVersion:
    latest = await latest_version(session, item.id)
    if latest.validation_status != "in_review":
        raise Conflict("Only a version in review can be rejected.", code="not_in_review")
    latest.validation_status = "rejected"
    latest.reviewed_by, latest.reviewed_at, latest.review_note = actor, _now(), note
    if item.current_version_id is None:
        item.status = "draft"
    await session.flush()
    return latest


async def retire(session: AsyncSession, item: KnowledgeItem) -> None:
    if item.status == "retired":
        raise Conflict("The item is already retired.", code="already_retired")
    item.status = "retired"
    await session.flush()


async def reinstate(session: AsyncSession, item: KnowledgeItem) -> None:
    if item.status != "retired":
        raise Conflict("Only a retired item can be reinstated.", code="not_retired")
    item.status = "approved" if item.current_version_id else "draft"
    await session.flush()


# ------------------------------------------------------------------------------------------ taxonomy


async def get_domain(session: AsyncSession, domain_id: uuid.UUID) -> ProfessionalDomain:
    domain = await session.get(ProfessionalDomain, domain_id)
    if domain is None:
        raise NotFound("Domain not found.", code="domain_not_found")
    return domain


async def get_skill(session: AsyncSession, skill_id: uuid.UUID) -> ProfessionalSkill:
    skill = await session.get(ProfessionalSkill, skill_id)
    if skill is None:
        raise NotFound("Skill not found.", code="skill_not_found")
    return skill


def check_slug(slug: str) -> None:
    if not SLUG_RE.match(slug):
        raise ValidationFailed("Use lowercase letters, digits and hyphens for the key.", code="invalid_slug")
