"""A node cache that never keeps a failed step (the fixer's and the judge rails' replies).

A guarded node catches its failure and returns it as a normal update (the fixer's `failed`,
the rails' `round_errors`), which LangGraph would cache like a reply; replaying it would
repeat the failure without a call. `SuccessOnlyCache` drops such an entry before it is
stored, so the next run with the same key asks again.
"""

import logging
from collections.abc import Collection, Iterable, Mapping, Sequence

from langgraph.cache.base import BaseCache, FullKey, Namespace

logger = logging.getLogger(__name__)
FIXER_FAILURE_CHANNELS = ("failed",)
"""The channel a failed fixer step sets."""
RAILS_FAILURE_CHANNELS = ("round_errors",)
"""The channel a failed reviewer or judge step sets."""


class SuccessOnlyCache(BaseCache[object]):
    """A cache that keeps only steps that did not fail.

    A step failed when its writes set one of `failure_channels` to a non-empty value.
    """

    def __init__(self, inner: BaseCache[object], failure_channels: Collection[str]) -> None:
        super().__init__(serde=inner.serde)
        self._inner = inner
        self._failure_channels = frozenset(failure_channels)

    def get(self, keys: Sequence[FullKey]) -> dict[FullKey, object]:
        found = self._inner.get(keys)
        _log_hits(found)
        return found

    async def aget(self, keys: Sequence[FullKey]) -> dict[FullKey, object]:
        found = await self._inner.aget(keys)
        _log_hits(found)
        return found

    def set(self, pairs: Mapping[FullKey, tuple[object, int | None]]) -> None:
        kept = self._succeeded(pairs)
        if kept:
            self._inner.set(kept)

    async def aset(self, pairs: Mapping[FullKey, tuple[object, int | None]]) -> None:
        kept = self._succeeded(pairs)
        if kept:
            await self._inner.aset(kept)

    def clear(self, namespaces: Sequence[Namespace] | None = None) -> None:
        self._inner.clear(namespaces)

    async def aclear(self, namespaces: Sequence[Namespace] | None = None) -> None:
        await self._inner.aclear(namespaces)

    def _succeeded(
        self, pairs: Mapping[FullKey, tuple[object, int | None]]
    ) -> dict[FullKey, tuple[object, int | None]]:
        """The entries whose node writes do not mark the step failed."""
        return {key: entry for key, entry in pairs.items() if not self._failed(entry[0])}

    def _failed(self, writes: object) -> bool:
        """Whether a node's cached writes, `(channel, value)` pairs, set a failure channel."""
        if not isinstance(writes, Iterable):
            return False
        return any(
            isinstance(write, tuple)
            and len(write) == 2
            and write[0] in self._failure_channels
            and write[1]
            for write in writes
        )


def _log_hits(found: Mapping[FullKey, object]) -> None:
    """One line per reply taken from the cache: the node's name only, never a key or a reply."""
    for namespace, _ in found:
        logger.info("Cache hit: %s", namespace[-1])
