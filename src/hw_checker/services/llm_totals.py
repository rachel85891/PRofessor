"""LLM totals service: what a round's LLM calls cost, per role (counts only)."""

from collections.abc import Sequence
from dataclasses import dataclass

from hw_checker.domain import LlmUsage, calls_paid_by


@dataclass(frozen=True)
class RoleTotals:
    """The calls and tokens one role used in a round."""

    role: str
    calls: int
    input_tokens: int
    output_tokens: int


class LlmTotalsService:
    """Sums the stored LLM usage of a round per role."""

    def by_role(self, run_id: str, usages: Sequence[LlmUsage]) -> tuple[RoleTotals, ...]:
        """One entry per role that made calls, in role-name order.

        Only calls paid by `run_id` count, each once: a reply served from a cache keeps the
        `run_id` of the run that paid for it, so it is left out. No calls gives an empty tuple.
        """
        by_role: dict[str, list[LlmUsage]] = {}
        for usage in calls_paid_by(run_id, usages):
            by_role.setdefault(usage.role, []).append(usage)
        return tuple(
            RoleTotals(
                role=role,
                calls=len(calls),
                input_tokens=sum(call.input_tokens for call in calls),
                output_tokens=sum(call.output_tokens for call in calls),
            )
            for role, calls in sorted(by_role.items())
        )
