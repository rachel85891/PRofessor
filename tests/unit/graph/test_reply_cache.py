"""`SuccessOnlyCache`: a step that marks itself failed is never stored (fakes only)."""

import asyncio
from pathlib import Path

from langgraph.cache.base import FullKey
from langgraph.cache.memory import InMemoryCache

from hw_checker.graph import reply_cache
from hw_checker.graph.reply_cache import (
    FIXER_FAILURE_CHANNELS,
    RAILS_FAILURE_CHANNELS,
    SuccessOnlyCache,
)

OK: FullKey = (("ns",), "ok")
FAILED: FullKey = (("ns",), "failed")


def _stored(cache: SuccessOnlyCache, *keys: FullKey) -> set[FullKey]:
    return set(cache.get(list(keys)))


def test_a_step_without_a_failure_channel_is_stored() -> None:
    cache = SuccessOnlyCache(InMemoryCache(), RAILS_FAILURE_CHANNELS)

    cache.set({OK: ([("llm_usage", [1])], None)})

    assert _stored(cache, OK) == {OK}


def test_a_step_that_sets_a_failure_channel_is_not_stored() -> None:
    cache = SuccessOnlyCache(InMemoryCache(), RAILS_FAILURE_CHANNELS)

    cache.set({FAILED: ([("round_errors", ["repo: it failed"])], None), OK: ([], None)})

    assert _stored(cache, OK, FAILED) == {OK}


def test_each_cache_knows_only_its_own_failure_channels() -> None:
    rails = SuccessOnlyCache(InMemoryCache(), RAILS_FAILURE_CHANNELS)
    fixer = SuccessOnlyCache(InMemoryCache(), FIXER_FAILURE_CHANNELS)
    writes = [("failed", True)]

    rails.set({OK: (writes, None)})
    fixer.set({OK: (writes, None)})

    assert _stored(rails, OK) == {OK}
    assert _stored(fixer, OK) == set()


def test_an_empty_failure_value_is_not_a_failure() -> None:
    cache = SuccessOnlyCache(InMemoryCache(), RAILS_FAILURE_CHANNELS)

    cache.set({OK: ([("round_errors", [])], None)})

    assert _stored(cache, OK) == {OK}


def test_the_async_set_drops_a_failed_step_too() -> None:
    async def scenario() -> set[FullKey]:
        cache = SuccessOnlyCache(InMemoryCache(), RAILS_FAILURE_CHANNELS)
        await cache.aset({FAILED: ([("round_errors", ["x"])], None), OK: ([], None)})
        return set(await cache.aget([OK, FAILED]))

    assert asyncio.run(scenario()) == {OK}


def test_the_module_imports_no_adapter() -> None:
    source = Path(reply_cache.__file__).read_text(encoding="utf-8")

    assert "hw_checker.adapters" not in source
