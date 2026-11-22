"""The storage port: what the pipeline and the API need from a database, independent of the backend."""

from __future__ import annotations

from abc import ABC, abstractmethod

from ftf.models.records import FeatureRecord, Source
from ftf.models.runs import CampaignRecord, Level, Material, Membership, Run


class Store(ABC):
    """Materials, runs and the groups each run published.

    Runs are append-only history; materials are upserted by item id, so the
    same material seen in many runs is one row with its campaign history.
    """

    @abstractmethod
    def upsert_materials(self, records: list[FeatureRecord], run_id: str) -> int:
        """Insert or update materials from their feature records; returns how many were written."""

    @abstractmethod
    def save_run(self, run: Run) -> None:
        """Insert or update a run with its stages."""

    @abstractmethod
    def save_groups(self, run_id: str, groups: list[CampaignRecord]) -> None:
        """Store the groups a run published at every level, replacing earlier ones of the same run."""

    @abstractmethod
    def materials(self, source: Source | None = None) -> list[Material]: ...

    @abstractmethod
    def get_material(self, material_id: str) -> Material | None: ...

    @abstractmethod
    def get_record(self, material_id: str) -> FeatureRecord | None: ...

    @abstractmethod
    def get_run(self, run_id: str) -> Run | None: ...

    @abstractmethod
    def list_runs(self, limit: int = 50) -> list[Run]: ...

    @abstractmethod
    def campaigns(self, run_id: str, level: Level | str) -> list[CampaignRecord]: ...

    @abstractmethod
    def material_history(self, material_id: str, level: Level | str) -> list[Membership]:
        """The groups a material belonged to, newest run first."""
