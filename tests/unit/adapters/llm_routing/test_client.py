import pytest
from pydantic import BaseModel

from hw_checker.adapters.llm_routing import RoutingLLMClient
from hw_checker.domain.errors import LLMError
from hw_checker.ports.llm import LLMClient
from tests.fakes.llm import FAKE_USAGE, FakeLLMClient


class Answer(BaseModel):
    text: str


def _router() -> tuple[RoutingLLMClient, FakeLLMClient, FakeLLMClient]:
    seat = FakeLLMClient({"fixer": [Answer(text="seat")], "author": [Answer(text="seat")]})
    paid = FakeLLMClient({"judge": [Answer(text="paid")]})
    clients: dict[str, LLMClient] = {"copilot": seat, "openrouter": paid}
    roles = {"fixer": "copilot", "author": "copilot", "judge": "openrouter"}
    return RoutingLLMClient(clients, roles), seat, paid


def test_each_role_goes_to_its_providers_client() -> None:
    router, seat, paid = _router()

    assert router.complete("fixer", "p1", Answer).text == "seat"
    assert router.complete("judge", "p2", Answer).text == "paid"

    assert [(call.role, call.prompt) for call in seat.calls] == [("fixer", "p1")]
    assert [(call.role, call.prompt) for call in paid.calls] == [("judge", "p2")]


def test_usage_and_the_reply_pass_through_unchanged() -> None:
    router, _, _ = _router()

    reply, usage = router.complete_with_usage("judge", "p", Answer)

    assert reply == Answer(text="paid")
    assert usage == FAKE_USAGE


def test_an_error_of_the_underlying_client_passes_through() -> None:
    seat = FakeLLMClient(errors={"fixer": LLMError("the seat failed")})
    router = RoutingLLMClient({"copilot": seat}, {"fixer": "copilot"})

    with pytest.raises(LLMError, match="the seat failed"):
        router.complete_with_usage("fixer", "p", Answer)


def test_an_unknown_role_raises_the_no_model_error() -> None:
    router, seat, paid = _router()

    with pytest.raises(LLMError, match="No model is configured for the LLM role 'reviewer'"):
        router.complete("reviewer", "p", Answer)
    with pytest.raises(LLMError, match="role 'reviewer'"):
        router.complete_with_usage("reviewer", "p", Answer)

    assert seat.calls == paid.calls == []


def test_a_provider_without_a_client_is_refused_at_construction() -> None:
    with pytest.raises(LLMError, match="openrouter"):
        RoutingLLMClient({"copilot": FakeLLMClient()}, {"fixer": "copilot", "judge": "openrouter"})
