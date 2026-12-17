"""Feedback capture and learning proposals (docs/INTELLIGENCE.md §10, individual channel).

Nothing here changes the Writing DNA on its own. An edit or a rating is stored as feedback; repeated patterns
become **proposals**; only when the user approves one does it become a preference (`source = learned_approved`)
and a new Writing DNA version (`trigger = learning`) that records which proposal produced it. A rejected
proposal is never proposed again.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import Conflict, NotFound
from app.domain.learning import diffs
from app.models.content import DraftVersion, GeneratedDraft
from app.models.dna import DnaObservation, UserWritingPreference, WritingDnaProfile, WritingDnaVersion
from app.models.evaluation import LearningEvent, UserFeedback


def _now() -> datetime:
    return datetime.now(UTC)


async def record_feedback(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID | None,
    draft: GeneratedDraft | None,
    version_id: uuid.UUID | None,
    kind: str,
    target_type: str,
    target_id: uuid.UUID | None,
    value: dict[str, Any],
) -> UserFeedback:
    row = UserFeedback(
        workspace_id=workspace_id,
        created_by=user_id,
        draft_id=draft.id if draft else None,
        draft_version_id=version_id,
        kind=kind,
        target_type=target_type,
        target_id=target_id,
        value=value,
    )
    session.add(row)
    await session.flush()
    return row


async def record_edit(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID | None,
    draft: GeneratedDraft,
    base: DraftVersion,
    edited: DraftVersion,
) -> list[LearningEvent]:
    """Store the diff of a user's edit over an AI-written version, then look for patterns. Returns new proposals."""
    if base.origin not in ("ai_generate", "ai_refine"):
        return []
    summary = diffs.summarise(base.plain_text, edited.plain_text)
    feedback = await record_feedback(
        session,
        workspace_id=workspace_id,
        user_id=user_id,
        draft=draft,
        version_id=edited.id,
        kind="edit_diff",
        target_type="draft_version",
        target_id=base.id,
        value=summary,
    )
    return await propose(session, workspace_id, feedback.id)


async def _recent_edits(session: AsyncSession, window: int) -> list[tuple[str, dict[str, Any]]]:
    """The latest edit per draft, newest first, at most `window` drafts."""
    rows = await session.execute(
        select(UserFeedback.draft_id, UserFeedback.value)
        .where(UserFeedback.kind == "edit_diff", UserFeedback.draft_id.is_not(None))
        .order_by(UserFeedback.created_at.desc())
        .limit(window * 5)
    )
    out: list[tuple[str, dict[str, Any]]] = []
    seen: set[uuid.UUID] = set()
    for draft_id, value in rows:
        if draft_id in seen:
            continue
        seen.add(draft_id)
        out.append((str(draft_id), dict(value)))
        if len(out) >= window:
            break
    return out


async def propose(session: AsyncSession, workspace_id: uuid.UUID, feedback_id: uuid.UUID | None) -> list[LearningEvent]:
    s = get_settings()
    edits = await _recent_edits(session, s.learning_window)
    found = diffs.detect(edits, min_occurrences=s.learning_min_occurrences, min_share=s.learning_min_share)
    if not found:
        return []
    decided = set(
        await session.scalars(
            select(LearningEvent.pattern_key).where(LearningEvent.status.in_(("proposed", "rejected", "applied")))
        )
    )
    existing = {
        (p.kind, p.value.lower())
        for p in await session.scalars(select(UserWritingPreference).where(UserWritingPreference.active.is_(True)))
    }
    created: list[LearningEvent] = []
    for p in found:
        if p.pattern_key in decided or (p.preference_kind, p.preference_value.lower()) in existing:
            continue
        stmt = (
            insert(LearningEvent)
            .values(
                id=uuid.uuid4(),
                workspace_id=workspace_id,
                source_feedback_id=feedback_id,
                event_type="edit_pattern",
                pattern_key=p.pattern_key,
                status="proposed",
                title=p.title,
                description=p.description,
                payload={
                    "preference": {"kind": p.preference_kind, "value": p.preference_value},
                    "evidence": {"occurrences": p.occurrences, "eligible": p.eligible, "drafts": p.drafts},
                },
            )
            .on_conflict_do_nothing()
            .returning(LearningEvent.id)
        )
        new_id = await session.scalar(stmt)
        if new_id is not None:
            event = await session.get(LearningEvent, new_id)
            assert event is not None
            created.append(event)
    return created


async def get_event(session: AsyncSession, event_id: uuid.UUID) -> LearningEvent:
    event = await session.get(LearningEvent, event_id)
    if event is None:
        raise NotFound("Learning proposal not found.", code="learning_event_not_found")
    return event


async def list_events(session: AsyncSession, status: str | None = None) -> list[LearningEvent]:
    q = select(LearningEvent).order_by(LearningEvent.created_at.desc()).limit(100)
    if status:
        q = q.where(LearningEvent.status == status)
    return list(await session.scalars(q))


async def _learning_version(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID, event: LearningEvent
) -> WritingDnaVersion | None:
    """A new Writing DNA version that carries the current one forward and records the approved change."""
    profile = await session.scalar(
        select(WritingDnaProfile).where(WritingDnaProfile.workspace_id == workspace_id).with_for_update()
    )
    if profile is None or profile.current_version_id is None:
        return None
    current = await session.get(WritingDnaVersion, profile.current_version_id)
    if current is None:
        return None
    number = (
        await session.scalar(
            select(func.coalesce(func.max(WritingDnaVersion.version_number), 0)).where(
                WritingDnaVersion.profile_id == profile.id
            )
        )
        or 0
    ) + 1
    snapshot = dict(current.snapshot or {})
    snapshot["learning"] = {
        "event_id": str(event.id),
        "title": event.title,
        "preference": event.payload.get("preference"),
        "from_version": current.version_number,
    }
    version = WritingDnaVersion(
        profile_id=profile.id,
        workspace_id=workspace_id,
        version_number=number,
        status=current.status,
        trigger="learning",
        stylometry=current.stylometry,
        snapshot=snapshot,
        sample_ids=list(current.sample_ids),
        model_info={**(current.model_info or {}), "learning_event_id": str(event.id)},
        quality=current.quality,
        created_by=user_id,
    )
    session.add(version)
    await session.flush()
    for o in await session.scalars(select(DnaObservation).where(DnaObservation.version_id == current.id)):
        session.add(
            DnaObservation(
                version_id=version.id,
                workspace_id=workspace_id,
                layer=o.layer,
                key=o.key,
                statement=o.statement,
                classification=o.classification,
                confidence=o.confidence,
                support_count=o.support_count,
                sample_count=o.sample_count,
                source=o.source,
                evidence=o.evidence,
                metrics=o.metrics,
                applies_to=list(o.applies_to or []),
            )
        )
    profile.current_version_id = version.id
    await session.flush()
    return version


async def approve(
    session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID, event: LearningEvent
) -> LearningEvent:
    if event.status != "proposed":
        raise Conflict("This proposal has already been decided.", code="learning_event_decided")
    pref = dict(event.payload.get("preference") or {})
    preference = UserWritingPreference(
        workspace_id=workspace_id,
        kind=pref["kind"],
        value=" ".join(str(pref["value"]).split()),
        source="learned_approved",
    )
    session.add(preference)
    await session.flush()
    version = await _learning_version(session, workspace_id, user_id, event)
    event.status = "applied"
    event.decided_by = user_id
    event.decided_at = _now()
    event.resulting_preference_id = preference.id
    event.resulting_dna_version_id = version.id if version else None
    await session.flush()
    return event


async def reject(session: AsyncSession, user_id: uuid.UUID, event: LearningEvent) -> LearningEvent:
    if event.status != "proposed":
        raise Conflict("This proposal has already been decided.", code="learning_event_decided")
    event.status = "rejected"
    event.decided_by = user_id
    event.decided_at = _now()
    await session.flush()
    return event
