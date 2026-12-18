"""Usage classification → default allowed intelligence systems (docs/INTELLIGENCE.md §4.2).

A resource is used by an intelligence system only if that system is in `allowed_systems`, is not in
`excluded_systems`, the resource is ready, not deleted, and the request falls inside its scope. These checks
run in the retrieval gateway (`search.retrieve_for_system`), never in the frontend.
"""

from __future__ import annotations

from collections.abc import Iterable

from app.models.resources import INTELLIGENCE_SYSTEMS, USAGE_CLASSIFICATIONS

DEFAULT_SYSTEMS: dict[str, tuple[str, ...]] = {
    "professional_writing_knowledge": ("generation_context", "critic_evidence"),
    # Personal samples feed Writing DNA only after the user confirms the classification.
    "personal_writing_sample": ("dna_reference",),
    "research_reference": ("generation_context", "critic_evidence", "research_evidence"),
    "industry_knowledge": ("generation_context", "critic_evidence", "research_evidence"),
    "brand_knowledge": ("generation_context", "critic_evidence"),
    "audience_knowledge": ("generation_context", "critic_evidence"),
    "competitor_reference": ("generation_context", "critic_evidence"),
    # Least privileged: used only when the user explicitly selects the resource.
    "general_reference": (),
}

assert set(DEFAULT_SYSTEMS) == set(USAGE_CLASSIFICATIONS)


def default_allowed_systems(classifications: Iterable[str], *, confirmed: bool) -> list[str]:
    systems: set[str] = set()
    for value in classifications:
        for system in DEFAULT_SYSTEMS.get(value, ()):
            if system == "dna_reference" and not confirmed:
                continue
            systems.add(system)
    return [s for s in INTELLIGENCE_SYSTEMS if s in systems]
