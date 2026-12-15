"""Professional Writing Mastery: seed import, governance workflow, rights gate, publishing and retrieval."""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.ai import registry
from app.core.db import system_session
from app.core.errors import Conflict, Forbidden, ValidationFailed
from app.intelligence.professional_mastery import service
from app.intelligence.professional_mastery.retrieval import retrieve
from app.models.mastery import (
    KnowledgeChunk,
    KnowledgeEmbedding,
    KnowledgeItem,
    KnowledgeItemVersion,
    KnowledgeSource,
    MasteryGoldenQuery,
    MasteryPublication,
    ProfessionalSkill,
    WritingMode,
)
from tests.mastery_support import API, approve_all, item_id, make_admin, seed
from tests.resource_support import FakeEmbeddings, run_jobs


@pytest.fixture
def embeddings() -> Iterator[FakeEmbeddings]:
    fake = FakeEmbeddings()
    registry.register_embedding_provider(fake)
    yield fake
    registry.register_embedding_provider(None)


def _input(**overrides: object) -> service.VersionInput:
    data: dict[str, object] = {
        "title": "Answer first",
        "principle": "Put the conclusion in the first sentence.",
        "explanation": "Readers decide quickly whether to continue.",
        "application": "Write the ask before the background.",
        "examples": [],
        "limitations": "",
        "source_type": "original",
        "knowledge_resource_id": None,
        "applicable_modes": [],
        "applicable_content_types": [],
    }
    data.update(overrides)
    return service.VersionInput(**data)  # type: ignore[arg-type]


async def _skill_id() -> uuid.UUID:
    async with system_session() as db:
        found = await db.scalar(select(ProfessionalSkill.id).where(ProfessionalSkill.slug == "plain-language"))
    assert found
    return found


async def _publish(admin) -> dict:  # type: ignore[no-untyped-def]
    r = await admin.client.post(f"{API}/publish", headers=admin.headers)
    assert r.status_code == 202, r.text
    done = await run_jobs(limit=5)
    assert ("mastery.publish", "succeeded") in done, done
    r = await admin.client.get(f"{API}/publications/{r.json()['publication_id']}")
    assert r.status_code == 200
    return r.json()


async def test_seed_import_is_complete_and_idempotent() -> None:
    first = await seed()
    assert (first.domains, first.skills, first.modes, first.rubrics) == (10, 66, 10, 10)
    assert first.items >= 90 and first.golden_queries >= 10 and not first.warnings
    second = await seed()
    assert (second.domains, second.skills, second.modes, second.items, second.golden_queries) == (0, 0, 0, 0, 0)
    assert second.items_skipped == first.items
    async with system_session() as db:
        statuses = set(await db.scalars(select(KnowledgeItemVersion.validation_status)))
        authors = set(await db.scalars(select(KnowledgeItemVersion.created_by)))
        sources = set(await db.scalars(select(KnowledgeItemVersion.source_type)))
    # Seeded knowledge is original writing waiting for an owner's review; nothing is approved automatically.
    assert statuses == {"in_review"} and authors == {None} and sources == {"original"}


async def test_nothing_is_retrievable_before_approval_and_publication(make_account) -> None:  # type: ignore[no-untyped-def]
    await seed()
    async with system_session() as db:
        result = await retrieve(db, "how to write a strong hook", mode="thought-leadership")
    assert result.hits == [] and result.publication_id is None


async def test_rights_gate_in_service_and_database(make_account) -> None:  # type: ignore[no-untyped-def]
    admin = await make_admin(make_account)
    await seed()
    skill = await _skill_id()
    async with system_session() as db:
        with pytest.raises(ValidationFailed) as missing:
            await service.create_item(
                db,
                skill_id=skill,
                slug="x.licensed",
                kind="principle",
                priority=3,
                data=_input(source_type="licensed"),
                author=admin.user_id,
            )
        assert missing.value.code == "source_required"
        cc = KnowledgeSource(
            title="Open guide",
            rights="cc_by",
            rights_evidence="CC BY 4.0 notice on the page",
            license_url="https://creativecommons.org/licenses/by/4.0/",
        )
        db.add(cc)
        await db.flush()
        with pytest.raises(ValidationFailed) as mismatch:
            await service.create_item(
                db,
                skill_id=skill,
                slug="x.mismatch",
                kind="principle",
                priority=3,
                data=_input(source_type="licensed", knowledge_resource_id=cc.id),
                author=admin.user_id,
            )
        assert mismatch.value.code == "rights_mismatch"
        item, version = await service.create_item(
            db,
            skill_id=skill,
            slug="x.cc",
            kind="research_finding",
            priority=3,
            data=_input(source_type="cc_by", knowledge_resource_id=cc.id),
            author=admin.user_id,
        )
        assert version.source_type == "cc_by"
        with pytest.raises(ValidationFailed):
            await service.create_item(
                db,
                skill_id=skill,
                slug="x.finding",
                kind="research_finding",
                priority=3,
                data=_input(),
                author=admin.user_id,
            )
    # The database refuses an unsourced non-original version even if application code were bypassed.
    async with system_session() as db:
        db.add(
            KnowledgeItemVersion(
                knowledge_item_id=item.id,
                version=9,
                title="t",
                principle="p",
                explanation="e",
                application="a",
                source_type="licensed",
                validation_status="draft",
            )
        )
        with pytest.raises(IntegrityError):
            await db.flush()


async def test_licensed_source_needs_licence_url_and_evidence() -> None:
    async with system_session() as db:
        db.add(KnowledgeSource(title="Book", rights="licensed", rights_evidence="Contract 2026-14 signed"))
        with pytest.raises(IntegrityError):
            await db.flush()
    async with system_session() as db:
        db.add(KnowledgeSource(title="Mine", rights="owned", rights_evidence="short"))
        with pytest.raises(IntegrityError):
            await db.flush()


async def test_version_content_is_frozen_after_draft(make_account) -> None:  # type: ignore[no-untyped-def]
    admin = await make_admin(make_account)
    await seed()
    await approve_all(admin.user_id)
    async with system_session() as db:
        version = await db.scalar(select(KnowledgeItemVersion).limit(1))
        assert version is not None
        await db.execute(
            text("UPDATE knowledge_item_versions SET review_note = 'ok' WHERE id = :id"), {"id": version.id}
        )
    async with system_session() as db:
        with pytest.raises(DBAPIError, match="immutable after submission"):
            await db.execute(
                text("UPDATE knowledge_item_versions SET principle = 'changed' WHERE id = :id"), {"id": version.id}
            )


async def test_workflow_edit_submit_approve_supersedes(make_account) -> None:  # type: ignore[no-untyped-def]
    admin = await make_admin(make_account)
    await seed()
    await approve_all(admin.user_id)
    target = await item_id("business-writing.bluf")
    async with system_session() as db:
        item = await db.get(KnowledgeItem, target)
        assert item is not None
        first = item.current_version_id
        draft = await service.edit_item(db, item, data=_input(change_note="Tighter wording"), author=admin.user_id)
        assert draft.version == 2 and draft.validation_status == "draft"
        again = await service.edit_item(db, item, data=_input(title="Answer first, always"), author=admin.user_id)
        assert again.id == draft.id and again.title == "Answer first, always"  # drafts are edited in place
        with pytest.raises(Conflict):
            await service.approve(db, item, admin.user_id)  # not submitted
        await service.submit(db, item, admin.user_id)
        with pytest.raises(Conflict):
            await service.edit_item(db, item, data=_input(), author=admin.user_id)  # in review
        # The only approver may approve their own work; it is recorded.
        await service.approve(db, item, admin.user_id, "Reads better")
        assert item.current_version_id == draft.id and item.status == "approved"
        old = await db.get(KnowledgeItemVersion, first)
        assert old is not None and old.validation_status == "superseded"


async def test_approver_cannot_approve_own_work_when_another_approver_exists(make_account) -> None:  # type: ignore[no-untyped-def]
    author = await make_admin(make_account, "author@example.com")
    reviewer = await make_admin(make_account, "reviewer@example.com")
    await seed()
    skill = await _skill_id()
    async with system_session() as db:
        item, _ = await service.create_item(
            db, skill_id=skill, slug="x.own", kind="principle", priority=3, data=_input(), author=author.user_id
        )
        await service.submit(db, item, author.user_id)
        with pytest.raises(Forbidden) as denied:
            await service.approve(db, item, author.user_id)
        assert denied.value.code == "approver_is_author"
        await service.approve(db, item, reviewer.user_id)
        assert item.status == "approved"


async def test_reject_needs_resubmission_and_retire_reinstate(make_account) -> None:  # type: ignore[no-untyped-def]
    admin = await make_admin(make_account)
    await seed()
    target = await item_id("copywriting.cta-specific-proportionate")
    async with system_session() as db:
        item = await db.get(KnowledgeItem, target)
        assert item is not None
        await service.reject(db, item, admin.user_id, "Needs an example")
        assert item.status == "draft"
        follow_up = await service.edit_item(db, item, data=_input(), author=admin.user_id)
        assert follow_up.version == 2
        await service.submit(db, item, admin.user_id)
        await service.approve(db, item, admin.user_id)
        await service.retire(db, item)
        with pytest.raises(Conflict):
            await service.edit_item(db, item, data=_input(), author=admin.user_id)
        await service.reinstate(db, item)
        assert item.status == "approved"


async def test_publish_activates_and_retrieval_explains_hits(make_account) -> None:  # type: ignore[no-untyped-def]
    admin = await make_admin(make_account)
    await seed()
    await approve_all(admin.user_id)
    pub = await _publish(admin)
    assert pub["status"] == "active", pub
    candidate = pub["regression"]["candidate"]
    assert candidate["evaluated"] >= 10 and candidate["mean_recall"] >= 0.6
    async with system_session() as db:
        result = await retrieve(db, "Write a contrarian post about hiring", mode="thought-leadership", k=5)
        modes = await db.scalar(select(WritingMode).where(WritingMode.slug == "thought-leadership"))
    assert result.publication_number == 1 and result.semantic_used is False
    assert "keyword" in (result.notice or "")
    required = [h for h in result.hits if h.required_by_mode]
    assert required and all(any("Required by the" in r for r in h.reasons) for h in required)
    assert "thought-leadership.arguable-thesis" in {h.item_slug for h in result.hits}
    assert modes is not None
    searched = [h for h in result.hits if not h.required_by_mode]
    assert len(searched) <= 5 and all(h.reasons for h in searched)


async def test_regression_blocks_publication_and_active_one_keeps_serving(make_account) -> None:  # type: ignore[no-untyped-def]
    admin = await make_admin(make_account)
    await seed()
    await approve_all(admin.user_id)
    assert (await _publish(admin))["status"] == "active"
    # Retire the first expected item of every golden query: recall collapses.
    async with system_session() as db:
        firsts = {q.expected_item_slugs[0] for q in await db.scalars(select(MasteryGoldenQuery))}
        for item in await db.scalars(select(KnowledgeItem).where(KnowledgeItem.slug.in_(firsts))):
            await service.retire(db, item)
    blocked = await _publish(admin)
    assert blocked["status"] == "blocked", blocked
    assert "fell from" in blocked["blocked_reason"] or "below the minimum" in blocked["blocked_reason"]
    assert blocked["regression"]["regressions"]
    async with system_session() as db:
        active = await db.scalar(select(MasteryPublication).where(MasteryPublication.status == "active"))
        result = await retrieve(db, "contrarian thesis interview rounds", mode="thought-leadership")
    assert active is not None and active.number == 1
    assert result.publication_number == 1


async def test_publish_with_embeddings_uses_semantic_search(make_account, embeddings: FakeEmbeddings) -> None:  # type: ignore[no-untyped-def]
    admin = await make_admin(make_account)
    await seed()
    await approve_all(admin.user_id)
    pub = await _publish(admin)
    assert pub["status"] == "active" and pub["embedding_model"] == "voyage-4"
    async with system_session() as db:
        stored = await db.scalar(select(func.count()).select_from(KnowledgeEmbedding))
        chunks = await db.scalar(select(func.count()).select_from(KnowledgeChunk))
    assert stored == chunks == pub["item_count"]
    r = await admin.client.post(
        f"{API}/retrieval-test", json={"query": "jargon and buzzwords in my draft", "k": 5}, headers=admin.headers
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["semantic_used"] is True
    assert any(h["semantic_rank"] is not None for h in body["hits"])


async def test_failed_publication_is_marked_failed(make_account) -> None:  # type: ignore[no-untyped-def]
    admin = await make_admin(make_account)
    await seed()
    await approve_all(admin.user_id)
    async with system_session() as db:
        await db.execute(text("UPDATE knowledge_items SET status = 'retired'"))
    r = await admin.client.post(f"{API}/publish", headers=admin.headers)
    assert r.status_code == 422  # nothing approved
    async with system_session() as db:
        await db.execute(text("UPDATE knowledge_items SET status = 'approved'"))
    r = await admin.client.post(f"{API}/publish", headers=admin.headers)
    assert r.status_code == 202
    async with system_session() as db:  # knowledge withdrawn between request and job
        await db.execute(text("UPDATE knowledge_items SET status = 'retired'"))
    await run_jobs(limit=5)
    r = await admin.client.get(f"{API}/publications/{r.json()['publication_id']}")
    assert r.json()["status"] == "failed" and "no approved knowledge" in r.json()["blocked_reason"]
