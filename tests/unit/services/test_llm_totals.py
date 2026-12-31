"""The LLM totals service: counts per role, from the run's stored usage."""

from hw_checker.domain import LlmUsage
from hw_checker.services.llm_totals import LlmTotalsService, RoleTotals

RUN = "run-2"


def usage(
    call_id: str, role: str, run_id: str = RUN, tokens: tuple[int, int] = (100, 10)
) -> LlmUsage:
    return LlmUsage(
        run_id=run_id,
        call_id=call_id,
        role=role,
        input_tokens=tokens[0],
        output_tokens=tokens[1],
    )


def test_two_roles_are_summed_separately_in_role_order() -> None:
    usages = [
        usage("a", "reviewer", tokens=(1000, 100)),
        usage("b", "reviewer", tokens=(2000, 50)),
        usage("c", "judge", tokens=(300, 30)),
    ]

    totals = LlmTotalsService().by_role(RUN, usages)

    assert totals == (
        RoleTotals(role="judge", calls=1, input_tokens=300, output_tokens=30),
        RoleTotals(role="reviewer", calls=2, input_tokens=3000, output_tokens=150),
    )


def test_a_reply_served_from_the_cache_is_not_counted() -> None:
    """A replayed reply keeps the `run_id` of the run that paid for it."""
    usages = [usage("a", "reviewer"), usage("b", "reviewer", run_id="run-1")]

    totals = LlmTotalsService().by_role(RUN, usages)

    assert totals == (RoleTotals(role="reviewer", calls=1, input_tokens=100, output_tokens=10),)


def test_a_call_repeated_within_its_run_is_counted_once() -> None:
    usages = [usage("a", "judge"), usage("a", "judge")]

    totals = LlmTotalsService().by_role(RUN, usages)

    assert totals == (RoleTotals(role="judge", calls=1, input_tokens=100, output_tokens=10),)


def test_a_round_without_calls_has_no_totals() -> None:
    assert LlmTotalsService().by_role(RUN, []) == ()
    assert LlmTotalsService().by_role(RUN, [usage("a", "reviewer", run_id="run-1")]) == ()
