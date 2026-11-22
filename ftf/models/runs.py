"""Pipeline runs and their stages, and the stored outcome of a run (campaigns and memberships)."""
from __future__ import annotations

import os
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field

from ftf.models.records import Source


class Status(StrEnum):
    pending = "pending"
    running = "running"
    done = "done"
    skipped = "skipped"
    failed = "failed"


class Level(StrEnum):
    page = "page"
    campaign = "campaign"
    operator = "operator"
    tooling = "tooling"


class RunParams(BaseModel):
    """What a run reads and where it writes."""

    data: str | None = None
    features: str | None = None
    rdap: str | None = None
    rdap_live: bool = False       # look up domains missing from `rdap` over RDAP (cached under data/)
    rdap_offline: bool = False    # registration data from that cache only
    judge: bool = False           # optional Decisions API second opinion for borderline pairs (ftf/judge.py)
    judge_all: bool = False       # also send non-public materials to the judge
    config: str
    state: str | None = None
    no_video: bool = False
    jobs: int = 4
    database: str | None = None


class Stage(BaseModel):
    model_config = ConfigDict(validate_assignment=True)

    name: str
    title: str
    status: Status = Status.pending
    started_at: str | None = None
    finished_at: str | None = None
    seconds: float | None = None
    inputs: dict[str, object] = Field(default_factory=dict)
    outputs: dict[str, object] = Field(default_factory=dict)
    artifacts: list[str] = Field(default_factory=list)
    error: str | None = None


class Run(BaseModel):
    """One pipeline run. `dir` is where its artifacts live; it is not part of run.json."""

    model_config = ConfigDict(validate_assignment=True)

    id: str
    dir: str = Field(exclude=True)
    created_at: str
    params: RunParams
    status: Status = Status.pending
    stages: list[Stage]

    def stage(self, name: str) -> Stage:
        return next(s for s in self.stages if s.name == name)

    def path(self, *parts: str) -> str:
        return os.path.join(self.dir, *parts)


class Material(BaseModel):
    """A material as stored in the database: identity and summary, plus its full feature record."""

    id: str
    source: Source
    parent: str | None = None
    title: str = ""
    domain: str | None = None
    observed_at: str | None = None
    first_seen_run: str | None = None
    last_seen_run: str | None = None


class CampaignRecord(BaseModel):
    """A group published by one run at one level."""

    run_id: str
    level: Level
    id: str
    size: int
    score: float
    confidence: str
    families: list[str] = Field(default_factory=list)
    members: list[str] = Field(default_factory=list)
    representative: str | None = None   # member most strongly linked to the rest; stands for the group
    weakest_link: float | None = None   # lowest linked edge weight inside the group


class Membership(BaseModel):
    """Which group a material belonged to in one run (its campaign history)."""

    run_id: str
    run_created_at: str
    level: Level
    campaign_id: str
    size: int
    members: list[str] = Field(default_factory=list)
