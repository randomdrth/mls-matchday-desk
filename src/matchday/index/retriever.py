"""Retriever interface and SalienceRetriever implementation.

The Retriever interface is the single point of contact between the MCP
search_storylines tool and the underlying index.  SalienceRetriever uses the
in-memory fact engine.  Future retrievers (pgvector, hybrid) implement the same
interface.
"""

from __future__ import annotations

import sys
from abc import ABC, abstractmethod

from matchday.data.asof import get_fixture
from matchday.data.models import Fixture
from matchday.data.store import DataStore
from matchday.facts.engine import build_facts
from matchday.facts.models import Fact, FactType


class Retriever(ABC):
    """Abstract retriever: given a fixture and a free-text query, return ranked Facts."""

    @abstractmethod
    def search(self, fixture_id: str, query: str, k: int) -> list[Fact]:
        """Return up to k facts ranked by relevance for fixture_id.

        A healthy response is a non-empty list of Fact objects with salience
        values in [0, 1].  An empty list means no facts were generated for the
        fixture.
        """

    @abstractmethod
    def get_by_id(self, fact_id: str) -> Fact | None:
        """Return the Fact with this fact_id, or None if not found."""


class SalienceRetriever(Retriever):
    """In-memory retriever backed by the deterministic fact engine.

    Facts are built once per fixture and cached for the lifetime of the server.
    Query handling:
      - If the query contains a FactType name (e.g. "TEAM_FORM", "streak",
        "player scoring"), only facts of that type are returned.
      - Otherwise all facts are returned, ranked by salience descending.
    """

    def __init__(self, store: DataStore) -> None:
        self._store = store
        self._cache: dict[str, list[Fact]] = {}

    def _build(self, fixture_id: str) -> list[Fact]:
        if fixture_id not in self._cache:
            fixture: Fixture = get_fixture(self._store, fixture_id)
            facts = build_facts(self._store, fixture)
            self._cache[fixture_id] = facts
            print(
                f"[SalienceRetriever] built {len(facts)} facts for {fixture_id}",
                file=sys.stderr,
            )
        return self._cache[fixture_id]

    def _filter_by_query(self, facts: list[Fact], query: str) -> list[Fact]:
        """Return a subset matching the query's FactType hint, or all facts."""
        q = query.upper().replace(" ", "_").replace("-", "_")
        for ft in FactType:
            # Match exact enum value or space-separated variant
            if ft.value in q:
                return [f for f in facts if f.fact_type == ft]
        return facts

    def search(self, fixture_id: str, query: str, k: int) -> list[Fact]:
        """Return up to k facts for fixture_id ranked by salience.

        A healthy response is a list of FactOut-serialisable Fact objects.
        Empty means no facts generated (new expansion team, early season).
        """
        facts = self._build(fixture_id)
        filtered = self._filter_by_query(facts, query)
        return filtered[:k]

    def get_by_id(self, fact_id: str) -> Fact | None:
        """Return the Fact with this fact_id, or None.

        Parses the fixture_id from the first segment of the fact_id and loads
        that fixture's facts if not already cached.
        """
        fixture_id = fact_id.split(":")[0]
        try:
            facts = self._build(fixture_id)
        except KeyError:
            return None
        for f in facts:
            if f.fact_id == fact_id:
                return f
        return None
