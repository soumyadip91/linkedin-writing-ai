"""Token budgeting for the drafting prompt (docs/INTELLIGENCE.md §8.3).

Each slot has a budget. Fixed slots are always included (and trimmed by their builders). Variable slots keep their
items in priority order until the budget is spent:

- exemplars: highest similarity first, so the lowest-similarity exemplar is dropped first;
- knowledge: items required by the writing mode are always kept, then the most relevant retrieved items;
- research: `supported` claims before `single_source` claims, so `single_source` is dropped first;
- resources: highest fused retrieval score first.

After the slots are filled, the total is checked against the hard ceiling. If it is still over, the lowest-priority
variable items are removed (resources, then research, then exemplars, then retrieved knowledge) until it fits.
The returned report is stored on the run so a reviewer can see what was included, what was dropped and why.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from app.domain.resources.clean import estimate_tokens

LONG_FORM = ("linkedin_article", "newsletter", "blog_post")

# Slot budgets for a LinkedIn post; long-form content doubles every slot.
SLOT_BUDGETS: dict[str, int] = {
    "system": 2000,
    "editorial": 400,
    "style": 1200,
    "exemplars": 3000,
    "knowledge": 2000,
    "research": 3000,
    "resources": 4000,
    "request": 600,
}
FIXED_SLOTS = ("system", "editorial", "style", "request")
# Order in which variable slots give up items when the total exceeds the hard ceiling.
CEILING_DROP_ORDER = ("resources", "research", "exemplars", "knowledge")


def slot_budgets(content_type: str) -> dict[str, int]:
    factor = 2 if content_type in LONG_FORM else 1
    return {slot: budget * factor for slot, budget in SLOT_BUDGETS.items()}


def tokens(text: str) -> int:
    return estimate_tokens(text) if text else 0


def trim_to_tokens(text: str, budget: int) -> str:
    """Cut text to roughly `budget` tokens at a paragraph or sentence boundary."""
    if tokens(text) <= budget:
        return text
    limit = max(0, budget * 4)
    cut = text[:limit]
    for sep in ("\n\n", "\n", ". "):
        at = cut.rfind(sep)
        if at > limit // 2:
            return cut[: at + (1 if sep == ". " else 0)].rstrip() + " …"
    return cut.rstrip() + " …"


@dataclass
class Candidate:
    key: str
    tokens: int
    priority: float
    required: bool = False
    note: str | None = None


@dataclass
class SlotReport:
    slot: str
    budget: int
    used: int = 0
    included: list[str] = field(default_factory=list)
    dropped: list[dict[str, str]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "budget": self.budget,
            "used": self.used,
            "included": list(self.included),
            "dropped": list(self.dropped),
        }


def fit_slot(slot: str, budget: int, candidates: list[Candidate]) -> SlotReport:
    report = SlotReport(slot=slot, budget=budget)
    required = [c for c in candidates if c.required]
    optional = sorted((c for c in candidates if not c.required), key=lambda c: (-c.priority, c.key))
    for c in required:
        report.included.append(c.key)
        report.used += c.tokens
    for c in optional:
        if report.used + c.tokens <= budget:
            report.included.append(c.key)
            report.used += c.tokens
        else:
            report.dropped.append({"key": c.key, "reason": "over_slot_budget"})
    return report


@dataclass
class BudgetReport:
    content_type: str
    target: int
    ceiling: int
    slots: dict[str, SlotReport]
    estimator: str = "chars/4 and words*1.33, whichever is larger"

    @property
    def total(self) -> int:
        return sum(s.used for s in self.slots.values())

    def included(self, slot: str) -> list[str]:
        return self.slots[slot].included if slot in self.slots else []

    def as_dict(self) -> dict[str, Any]:
        return {
            "content_type": self.content_type,
            "target_tokens": self.target,
            "ceiling_tokens": self.ceiling,
            "total_tokens": self.total,
            "within_target": self.total <= self.target,
            "estimator": self.estimator,
            "slots": {k: v.as_dict() for k, v in self.slots.items()},
        }


def build_report(
    content_type: str,
    fixed: dict[str, int],
    variable: dict[str, list[Candidate]],
    *,
    target: int,
    ceiling: int,
) -> BudgetReport:
    """`fixed` maps fixed slots to their (already trimmed) token counts; `variable` maps slots to candidates."""
    budgets = slot_budgets(content_type)
    factor = 2 if content_type in LONG_FORM else 1
    slots: dict[str, SlotReport] = {}
    for slot in FIXED_SLOTS:
        used = fixed.get(slot, 0)
        slots[slot] = SlotReport(slot=slot, budget=budgets[slot], used=used, included=[slot] if used else [])
    for slot in ("exemplars", "knowledge", "research", "resources"):
        slots[slot] = fit_slot(slot, budgets[slot], variable.get(slot, []))
    report = BudgetReport(content_type=content_type, target=target * factor, ceiling=ceiling * factor, slots=slots)
    by_key = {(slot, c.key): c for slot, cands in variable.items() for c in cands}
    for slot in CEILING_DROP_ORDER:
        s = slots[slot]
        while report.total > report.ceiling:
            removable = [k for k in s.included if not by_key[(slot, k)].required]
            if not removable:
                break
            weakest = min(removable, key=lambda k: (by_key[(slot, k)].priority, k))
            s.included.remove(weakest)
            s.used -= by_key[(slot, weakest)].tokens
            s.dropped.append({"key": weakest, "reason": "over_total_ceiling"})
        if report.total <= report.ceiling:
            break
    return report
