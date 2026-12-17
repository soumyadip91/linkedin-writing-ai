"""Writing DNA domain service: samples, documents, thresholds, profile, versions, overrides and preferences.

All functions take a workspace-scoped session (row-level security applies) and never trust IDs from the
client without loading the row through that session.
"""

from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import Conflict, NotFound, ValidationFailed
from app.domain.dna import quotes
from app.domain.dna.brief import EffectiveProfile, Preference, effective
from app.domain.dna.text import masked_text, normalize, own_text, spans_from, words
from app.domain.jobs.service import create_job
from app.domain.resources.clean import clean_text
from app.domain.resources.files import SniffedFile, safe_filename
from app.domain.storage import get_storage, new_key
from app.models import BackgroundJob
from app.models.dna import (
    ANALYSABLE_AUTHORSHIP,
    DnaObservation,
    DnaObservationOverride,
    UploadedDocument,
    UserWritingPreference,
    WritingDnaProfile,
    WritingDnaVersion,
    WritingExample,
)

PROCESS_SAMPLE = "dna.process_sample"
PROCESS_DOCUMENT = "dna.process_document"
ANALYZE = "dna.analyze"
TEST = "dna.test"
MIN_SAMPLE_WORDS = 20
TERMINAL_JOB_STATES = ("succeeded", "failed", "cancelled", "dead")


# ------------------------------------------------------------------------------------------------ samples


def sample_hash(body: str) -> bytes:
    return hashlib.sha256(normalize(body).encode()).digest()


def prepare_body(raw: str) -> str:
    body = clean_text(raw)
    limit = get_settings().dna_sample_max_chars
    if len(body) > limit:
        raise ValidationFailed(
            f"A writing sample can be at most {limit:,} characters. Split longer pieces into several samples.",
            code="sample_too_long",
        )
    if len(words(body)) < MIN_SAMPLE_WORDS:
        raise ValidationFailed(f"A writing sample needs at least {MIN_SAMPLE_WORDS} words.", code="sample_too_short")
    return body


def resolve_inclusion(authorship: str, included: bool | None) -> bool:
    """AI-assisted text is stored but never analysed: it is not the user's own voice."""
    if authorship not in ANALYSABLE_AUTHORSHIP:
        if included:
            raise ValidationFailed(
                "AI-assisted samples cannot be included in the analysis.", code="ai_assisted_excluded"
            )
        return False
    return True if included is None else included


async def _check_sample_quota(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    count = await session.scalar(
        select(func.count()).select_from(WritingExample).where(WritingExample.workspace_id == workspace_id)
    )
    if int(count or 0) >= get_settings().workspace_max_writing_samples:
        raise Conflict("You have reached the maximum number of writing samples.", code="sample_quota_exceeded")


async def _check_duplicate(session: AsyncSession, content_hash: bytes, exclude: uuid.UUID | None = None) -> None:
    query = select(WritingExample.id).where(WritingExample.content_hash == content_hash)
    if exclude is not None:
        query = query.where(WritingExample.id != exclude)
    existing = await session.scalar(query)
    if existing is not None:
        raise Conflict(
            "This writing sample is already in your library.",
            code="duplicate_sample",
            extra={"sample_id": str(existing)},
        )


def analyse_quotes(body: str) -> tuple[list[dict[str, Any]], str, int, int]:
    """Quote spans, the masked analysis text, total words and the user's own words."""
    spans = quotes.detect(body)
    own = own_text(body, spans)
    return [s.as_dict() for s in spans], masked_text(body, spans), len(words(body)), len(words(own))


@dataclass
class SampleFields:
    title: str | None
    content_type: str
    authorship: str
    topic: str | None = None
    written_at: date | None = None
    included_in_analysis: bool | None = None


def default_title(body: str) -> str:
    first = next((line.strip() for line in body.split("\n") if line.strip()), "Untitled sample")
    return first if len(first) <= 80 else first[:77].rstrip() + "..."


async def create_sample(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID | None,
    *,
    body: str,
    fields: SampleFields,
    uploaded_document_id: uuid.UUID | None = None,
    source_resource_id: uuid.UUID | None = None,
) -> WritingExample:
    """Validate and store a sample. Quote detection runs here (cheap and deterministic), so the sample is
    immediately honest about what is the user's own text; segmentation and embedding run in a job."""
    body = prepare_body(body)
    included = resolve_inclusion(fields.authorship, fields.included_in_analysis)
    await _check_sample_quota(session, workspace_id)
    digest = sample_hash(body)
    await _check_duplicate(session, digest)
    spans, masked, total, own_words = analyse_quotes(body)
    example = WritingExample(
        workspace_id=workspace_id,
        created_by=user_id,
        uploaded_document_id=uploaded_document_id,
        source_resource_id=source_resource_id,
        title=(fields.title or default_title(body))[:300],
        content_type=fields.content_type,
        topic=fields.topic,
        authorship=fields.authorship,
        written_at=fields.written_at,
        body=body,
        body_for_analysis=masked,
        quote_spans=spans,
        word_count=total,
        own_word_count=own_words,
        content_hash=digest,
        included_in_analysis=included,
        status="pending",
    )
    session.add(example)
    await session.flush()
    return example


async def queue_sample_processing(
    session: AsyncSession, example: WritingExample, user_id: uuid.UUID | None
) -> tuple[uuid.UUID, str]:
    job = await create_job(
        session,
        job_type=PROCESS_SAMPLE,
        queue="ingest",
        workspace_id=example.workspace_id,
        created_by=user_id,
        payload={"sample_id": str(example.id)},
    )
    return job.id, job.queue


async def get_sample(session: AsyncSession, sample_id: uuid.UUID) -> WritingExample:
    example = await session.get(WritingExample, sample_id)
    if example is None:
        raise NotFound("Writing sample not found.", code="sample_not_found")
    return example


async def update_sample(session: AsyncSession, example: WritingExample, changes: dict[str, Any]) -> list[str]:
    changed: list[str] = []
    authorship = changes.get("authorship", example.authorship)
    if "included_in_analysis" in changes:
        included = resolve_inclusion(authorship, changes["included_in_analysis"])
    elif authorship not in ANALYSABLE_AUTHORSHIP:
        included = False
    else:
        included = example.included_in_analysis
    if included != example.included_in_analysis:
        example.included_in_analysis = included
        changed.append("included_in_analysis")
    for name in ("title", "content_type", "topic", "authorship", "written_at", "is_representative"):
        if name in changes and getattr(example, name) != changes[name]:
            setattr(example, name, changes[name])
            changed.append(name)
    if "body" in changes and changes["body"] is not None:
        body = prepare_body(changes["body"])
        if body != example.body:
            digest = sample_hash(body)
            await _check_duplicate(session, digest, exclude=example.id)
            spans, masked, total, own_words = analyse_quotes(body)
            example.body = body
            example.body_for_analysis = masked
            example.quote_spans = spans
            example.word_count = total
            example.own_word_count = own_words
            example.content_hash = digest
            example.status = "pending"
            example.llm_analysis = None
            example.analysis_key = None
            changed.append("body")
    return changed


# ---------------------------------------------------------------------------------------------- documents


async def create_document(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    filename: str,
    data: bytes,
    sniffed: SniffedFile,
    content_type: str,
    authorship: str,
    topic: str | None,
) -> tuple[UploadedDocument, tuple[uuid.UUID, str]]:
    await _check_sample_quota(session, workspace_id)
    existing = await session.scalar(select(UploadedDocument.id).where(UploadedDocument.content_hash == sniffed.sha256))
    if existing is not None:
        raise Conflict(
            "This file has already been uploaded.", code="duplicate_document", extra={"document_id": str(existing)}
        )
    key = new_key(workspace_id, "samples")
    await get_storage().put(key, data, sniffed.mime_type)
    document = UploadedDocument(
        workspace_id=workspace_id,
        created_by=user_id,
        filename=safe_filename(filename),
        mime_type=sniffed.mime_type,
        size_bytes=sniffed.size,
        storage_key=key,
        content_hash=sniffed.sha256,
        content_type=content_type,
        authorship=authorship,
        topic=topic,
        status="pending",
    )
    session.add(document)
    await session.flush()
    job = await create_job(
        session,
        job_type=PROCESS_DOCUMENT,
        queue="ingest",
        workspace_id=workspace_id,
        created_by=user_id,
        payload={"document_id": str(document.id)},
    )
    return document, (job.id, job.queue)


# ------------------------------------------------------------------------------------- profile and status


async def get_or_create_profile(session: AsyncSession, workspace_id: uuid.UUID) -> WritingDnaProfile:
    profile = await session.scalar(select(WritingDnaProfile).where(WritingDnaProfile.workspace_id == workspace_id))
    if profile is None:
        profile = WritingDnaProfile(workspace_id=workspace_id)
        session.add(profile)
        await session.flush()
    return profile


@dataclass
class SampleStats:
    samples: int
    words: int
    content_types: list[str]
    excluded: int
    pending: int
    status: str
    next_requirements: list[str]

    def as_dict(self) -> dict[str, Any]:
        return {
            "samples": self.samples,
            "words": self.words,
            "content_types": self.content_types,
            "excluded": self.excluded,
            "pending": self.pending,
            "status": self.status,
            "next_requirements": self.next_requirements,
        }


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}" + ("" if n == 1 else "s")


def status_for(samples: int, word_total: int, types: int, single_content_type: bool) -> tuple[str, list[str]]:
    s = get_settings()
    if samples < s.dna_min_samples or word_total < s.dna_min_words:
        needs = []
        if samples < s.dna_min_samples:
            needs.append(f"Add {_count(s.dna_min_samples - samples, 'more sample')} (minimum {s.dna_min_samples}).")
        if word_total < s.dna_min_words:
            needs.append(f"Add about {s.dna_min_words - word_total:,} more words of your own writing.")
        return "insufficient", needs
    if (
        samples >= s.dna_established_samples
        and word_total >= s.dna_established_words
        and (types >= 2 or single_content_type)
    ):
        return "established", []
    needs = []
    if samples < s.dna_established_samples:
        needs.append(f"Add {_count(s.dna_established_samples - samples, 'more sample')} for an established profile.")
    if word_total < s.dna_established_words:
        needs.append(f"Add about {s.dna_established_words - word_total:,} more words for an established profile.")
    if types < 2 and not single_content_type:
        needs.append("Add a second content type, or confirm that you write only one type.")
    return "provisional", needs


async def sample_stats(session: AsyncSession, profile: WritingDnaProfile) -> SampleStats:
    rows = (
        await session.execute(
            select(
                WritingExample.status,
                WritingExample.included_in_analysis,
                WritingExample.authorship,
                WritingExample.own_word_count,
                WritingExample.content_type,
            )
        )
    ).all()
    usable = [
        r for r in rows if r.status == "ready" and r.included_in_analysis and r.authorship in ANALYSABLE_AUTHORSHIP
    ]
    types = sorted({r.content_type for r in usable})
    total_words = sum(r.own_word_count for r in usable)
    status, needs = status_for(len(usable), total_words, len(types), profile.single_content_type)
    return SampleStats(
        samples=len(usable),
        words=total_words,
        content_types=types,
        excluded=sum(1 for r in rows if not r.included_in_analysis),
        pending=sum(1 for r in rows if r.status in ("pending", "processing")),
        status=status,
        next_requirements=needs,
    )


async def analysis_state(session: AsyncSession, profile: WritingDnaProfile) -> tuple[str, BackgroundJob | None]:
    """The profile's analysis state, healed when its job ended without updating the profile (worker crash)."""
    job = await session.get(BackgroundJob, profile.analysis_job_id) if profile.analysis_job_id else None
    state = profile.analysis_state
    if state in ("queued", "running") and (job is None or job.status in TERMINAL_JOB_STATES):
        state = "idle" if job is not None and job.status == "succeeded" else "failed"
    return state, job


async def usable_samples(session: AsyncSession, limit: int) -> list[WritingExample]:
    """Samples for analysis: representative first, then most recent; capped to bound cost."""
    return list(
        await session.scalars(
            select(WritingExample)
            .where(
                WritingExample.status == "ready",
                WritingExample.included_in_analysis.is_(True),
                WritingExample.authorship.in_(ANALYSABLE_AUTHORSHIP),
            )
            .order_by(
                WritingExample.is_representative.desc(),
                func.coalesce(WritingExample.written_at, func.date(WritingExample.created_at)).desc(),
                WritingExample.id,
            )
            .limit(limit)
        )
    )


# ---------------------------------------------------------------------------------- versions and overrides


async def current_version(session: AsyncSession, profile: WritingDnaProfile) -> WritingDnaVersion | None:
    if profile.current_version_id is None:
        return None
    return await session.get(WritingDnaVersion, profile.current_version_id)


async def get_version(session: AsyncSession, version_id: uuid.UUID) -> WritingDnaVersion:
    version = await session.get(WritingDnaVersion, version_id)
    if version is None:
        raise NotFound("Profile version not found.", code="version_not_found")
    return version


async def version_observations(session: AsyncSession, version_id: uuid.UUID) -> list[DnaObservation]:
    return list(
        await session.scalars(
            select(DnaObservation).where(DnaObservation.version_id == version_id).order_by(DnaObservation.key)
        )
    )


def observation_dict(o: DnaObservation) -> dict[str, Any]:
    return {
        "id": o.id,
        "layer": o.layer,
        "key": o.key,
        "statement": o.statement,
        "classification": o.classification,
        "confidence": o.confidence,
        "support_count": o.support_count,
        "sample_count": o.sample_count,
        "source": o.source,
        "evidence": o.evidence,
        "metrics": o.metrics,
        "applies_to": list(o.applies_to or []),
    }


async def overrides_by_key(session: AsyncSession) -> dict[str, dict[str, Any]]:
    rows = await session.scalars(select(DnaObservationOverride))
    return {
        r.observation_key: {"action": r.action, "edited_statement": r.edited_statement, "reason": r.reason}
        for r in rows
    }


async def preferences(session: AsyncSession) -> list[Preference]:
    rows = await session.scalars(
        select(UserWritingPreference).order_by(UserWritingPreference.kind, UserWritingPreference.created_at)
    )
    return [Preference(id=str(r.id), kind=r.kind, value=r.value, source=r.source, active=r.active) for r in rows]


async def effective_profile(
    session: AsyncSession, profile: WritingDnaProfile
) -> tuple[WritingDnaVersion | None, EffectiveProfile]:
    version = await current_version(session, profile)
    prefs = await preferences(session)
    if version is None:
        return None, EffectiveProfile(
            status="insufficient", observations=[], preferences=[p for p in prefs if p.active]
        )
    observations = [observation_dict(o) for o in await version_observations(session, version.id)]
    return version, effective(version.status, observations, await overrides_by_key(session), prefs)


async def set_override(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    user_id: uuid.UUID,
    key: str,
    action: str | None,
    edited_statement: str | None,
    reason: str | None,
) -> DnaObservationOverride | None:
    """Create, change or clear (action None) the override for an observation key."""
    existing = await session.scalar(select(DnaObservationOverride).where(DnaObservationOverride.observation_key == key))
    if action is None:
        if existing is not None:
            await session.delete(existing)
        return None
    if action == "edit" and not (edited_statement and edited_statement.strip()):
        raise ValidationFailed("An edit needs the corrected statement.", code="edited_statement_required")
    if existing is None:
        existing = DnaObservationOverride(
            workspace_id=workspace_id, observation_key=key, action=action, created_by=user_id
        )
        session.add(existing)
    existing.action = action
    existing.edited_statement = edited_statement.strip() if action == "edit" and edited_statement else None
    existing.reason = reason.strip() if reason else None
    await session.flush()
    return existing


async def replace_preferences(
    session: AsyncSession, workspace_id: uuid.UUID, items: list[tuple[str, str]]
) -> list[Preference]:
    """Make the user's rules exactly `items` (kind, value): the full list they see and edit.

    A rule that matches one learned from their edits (`learned_approved`) keeps that source, so approving a
    proposal and then saving the rules never duplicates it; a learned rule left out of the list is removed, like
    any other rule the user deletes. Its learning proposal stays decided, so it is not proposed again."""
    rows = list(await session.scalars(select(UserWritingPreference)))
    wanted = {(kind, " ".join(value.split())) for kind, value in items if value.strip()}
    have = {(r.kind, r.value): r for r in rows}
    for pair, row in have.items():
        if pair not in wanted:
            await session.delete(row)
    for kind, value in sorted(wanted):
        if (kind, value) not in have:
            session.add(UserWritingPreference(workspace_id=workspace_id, kind=kind, value=value, source="explicit"))
    await session.flush()
    return await preferences(session)


def compare_versions(
    a: WritingDnaVersion, a_obs: list[DnaObservation], b: WritingDnaVersion, b_obs: list[DnaObservation]
) -> dict[str, Any]:
    """Field-level diff from version `a` to version `b`: observations and stylometry statistics."""
    left = {o.key: o for o in a_obs}
    right = {o.key: o for o in b_obs}
    added = [observation_dict(right[k]) for k in sorted(right.keys() - left.keys())]
    removed = [observation_dict(left[k]) for k in sorted(left.keys() - right.keys())]
    changed = []
    for key in sorted(left.keys() & right.keys()):
        fields = {}
        for name in ("statement", "classification", "confidence", "support_count", "sample_count", "applies_to"):
            before, after = getattr(left[key], name), getattr(right[key], name)
            if name == "applies_to":
                before, after = list(before or []), list(after or [])
            if before != after:
                fields[name] = {"from": before, "to": after}
        if fields:
            changed.append({"key": key, "layer": right[key].layer, "changes": fields})
    stylometry = []
    a_feat = (a.stylometry or {}).get("features", {})
    b_feat = (b.stylometry or {}).get("features", {})
    for name in sorted(a_feat.keys() | b_feat.keys()):
        before = a_feat.get(name, {}).get("mean")
        after = b_feat.get(name, {}).get("mean")
        if before != after:
            stylometry.append({"feature": name, "from": before, "to": after})
    a_ids, b_ids = {str(x) for x in a.sample_ids}, {str(x) for x in b.sample_ids}
    return {
        "from_version": a.version_number,
        "to_version": b.version_number,
        "status": {"from": a.status, "to": b.status},
        "samples_added": sorted(b_ids - a_ids),
        "samples_removed": sorted(a_ids - b_ids),
        "observations_added": added,
        "observations_removed": removed,
        "observations_changed": changed,
        "stylometry_changed": stylometry,
    }


def require_ids(raw: list[str]) -> list[uuid.UUID]:
    try:
        return [uuid.UUID(x) for x in raw]
    except ValueError as exc:
        raise ValidationFailed("Invalid id.", code="invalid_id") from exc


def spans_of(example: WritingExample) -> list[Any]:
    return spans_from(example.quote_spans or [])
