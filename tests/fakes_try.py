"""Stand-ins for models, for the tests of `mhd-bench try`. No real model is ever called.

A `World` knows how every fake model behaves and counts every request that
reaches it (`world.requests`). `world.factory` has the signature of
`trial.AdapterFactory`, so it goes where the real adapter factory goes.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from mhd_pos_benchmark.adapters.cache import ResultCache
from mhd_pos_benchmark.data.corpus import Document
from mhd_pos_benchmark.modelspec import ModelSpec, RunSettings


def wrong_at(index: int, rate: float, seed: int) -> bool:
    """Whether the fake model gets word number `index` wrong: about `rate` of all words."""
    return ((index * 7919 + seed * 104729 + (index * index) % 17) % 1000) < rate * 1000


def tags_with_errors(document: Document, rate: float, seed: int) -> list[str]:
    return [
        "WRONG" if wrong_at(i, rate, seed) else t.pos_mhdbdb
        for i, t in enumerate(document.mappable_tokens)
    ]


class FakeModelError(RuntimeError):
    pass


class World:
    """The behaviour of the fake models by `ROUTE:MODEL`, and a log of every request."""

    def __init__(self) -> None:
        # name -> function(document, chunk_size, spec) -> list of tags, or raises
        self.behaviour: dict[str, Callable[[Document, int], list[str]]] = {}
        self.requests: list[tuple[str, str, int]] = []   # (model, document id, piece size)
        self.created: list[tuple[str, int]] = []         # (model, piece size) of every adapter
        self.on_request: Callable[[str, str, int], None] | None = None

    def rate(self, name: str, rate: float, seed: int = 1) -> None:
        self.behaviour[name] = lambda doc, chunk: tags_with_errors(doc, rate, seed)

    def factory(self, spec: ModelSpec, settings: RunSettings, cache_dir: Path):
        self.created.append((str(spec), settings.chunk_size))
        return FakeAdapter(self, spec, settings, cache_dir)

    def requests_for(self, name: str) -> list[tuple[str, str, int]]:
        return [r for r in self.requests if r[0] == name]


class FakeAdapter:
    def __init__(self, world: World, spec: ModelSpec, settings: RunSettings, cache_dir: Path):
        self.world, self.spec, self.settings = world, spec, settings
        self.name = spec.model
        self.closed = False
        self._cache = ResultCache(spec.model, cache_dir, config_hash=f"fake-{settings.chunk_size}")

    def predict(self, document: Document) -> list[str]:
        count = len(document.mappable_tokens)
        cached = self._cache.get(document.id, count)
        if cached is not None:
            return cached
        name = str(self.spec)
        self.world.requests.append((name, document.id, self.settings.chunk_size))
        if self.world.on_request is not None:
            self.world.on_request(name, document.id, self.settings.chunk_size)
        tags = self.world.behaviour[name](document, self.settings.chunk_size)
        self._cache.put(document.id, tags)
        return tags

    def close(self) -> None:
        self.closed = True
