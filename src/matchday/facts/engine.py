"""Fact engine: run all generators for a fixture and return facts sorted by salience."""

from __future__ import annotations

from matchday.data.models import Fixture
from matchday.data.store import DataStore
from matchday.facts.generators import ALL_GENERATORS
from matchday.facts.models import Fact


def build_facts(store: DataStore, fixture: Fixture) -> list[Fact]:
    """Run all generators for fixture and return facts sorted by salience descending.

    Each generator is independent. A failure in one does not block the others.
    """
    facts: list[Fact] = []
    for gen in ALL_GENERATORS:
        try:
            facts.extend(gen(store, fixture))
        except Exception as exc:
            # Log but do not propagate; a single generator error must not kill the run.
            import warnings

            warnings.warn(f"Generator {gen.__module__} failed: {exc}", stacklevel=2)
    facts.sort(key=lambda f: f.salience, reverse=True)
    return facts
