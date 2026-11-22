"""SQL implementation of the storage port (SQLAlchemy Core): SQLite locally, Postgres/Supabase when shared.

  open_store("sqlite:///data/ftf.db")
  open_store("postgresql+psycopg://user:pass@host:5432/postgres")   # needs the `postgres` extra

Tables are created on first use for SQLite. For Postgres the same DDL is in
ftf/storage/schema.sql and is applied by a human (see CLAUDE.md, Database).
"""

from __future__ import annotations

import datetime as dt
import os
from functools import cache

from sqlalchemy import (
    JSON,
    Column,
    Engine,
    Float,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
    delete,
    select,
)
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from ftf.models.records import FeatureRecord, Source
from ftf.models.runs import CampaignRecord, Level, Material, Membership, Run
from ftf.storage.repository import Store

metadata = MetaData()

materials_t = Table(
    "materials",
    metadata,
    Column("id", String, primary_key=True),
    Column("source", String, nullable=False, index=True),
    Column("parent", String),
    Column("title", Text, nullable=False, default=""),
    Column("domain", String, index=True),
    Column("observed_at", String),
    Column("record", JSON, nullable=False),
    Column("first_seen_run", String),
    Column("last_seen_run", String),
    Column("updated_at", String, nullable=False),
)
runs_t = Table(
    "runs",
    metadata,
    Column("id", String, primary_key=True),
    Column("created_at", String, nullable=False, index=True),
    Column("status", String, nullable=False),
    Column("params", JSON, nullable=False),
    Column("stages", JSON, nullable=False),
)
campaigns_t = Table(
    "campaigns",
    metadata,
    Column("run_id", String, primary_key=True),
    Column("level", String, primary_key=True),
    Column("id", String, primary_key=True),
    Column("size", Integer, nullable=False),
    Column("score", Float, nullable=False),
    Column("confidence", String, nullable=False),
    Column("families", JSON, nullable=False),
)
memberships_t = Table(
    "memberships",
    metadata,
    Column("run_id", String, primary_key=True),
    Column("level", String, primary_key=True),
    Column("material_id", String, primary_key=True, index=True),
    Column("campaign_id", String, nullable=False),
)


def _now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


def _domain(rec: FeatureRecord) -> str | None:
    for t in ("page_reg_domain", "page_domain"):
        if rec.features.get(t):
            return rec.features[t][0]
    return None


class SqlStore(Store):
    def __init__(self, engine: Engine):
        self.engine = engine
        if engine.dialect.name == "sqlite":
            metadata.create_all(engine)

    def _upsert(self, table: Table, rows: list[dict[str, object]], keys: list[str], update: list[str]) -> None:
        if not rows:
            return
        insert = pg_insert if self.engine.dialect.name == "postgresql" else sqlite_insert
        stmt = insert(table).values(rows)
        stmt = stmt.on_conflict_do_update(index_elements=keys, set_={c: stmt.excluded[c] for c in update})
        with self.engine.begin() as con:
            con.execute(stmt)

    def upsert_materials(self, records: list[FeatureRecord], run_id: str) -> int:
        now = _now()
        rows = [
            dict(
                id=r.id,
                source=r.source.value,
                parent=r.parent,
                title=r.title[:500],
                domain=_domain(r),
                observed_at=r.timestamps[0][1] if r.timestamps else None,
                record=r.model_dump(mode="json"),
                first_seen_run=run_id,
                last_seen_run=run_id,
                updated_at=now,
            )
            for r in records
        ]
        for start in range(0, len(rows), 500):
            self._upsert(
                materials_t,
                rows[start : start + 500],
                ["id"],
                ["source", "parent", "title", "domain", "observed_at", "record", "last_seen_run", "updated_at"],
            )
        return len(rows)

    def save_run(self, run: Run) -> None:
        dumped = run.model_dump(mode="json")
        self._upsert(
            runs_t,
            [
                dict(
                    id=run.id,
                    created_at=run.created_at,
                    status=run.status.value,
                    params=dumped["params"],
                    stages=dumped["stages"],
                )
            ],
            ["id"],
            ["status", "params", "stages"],
        )

    def save_groups(self, run_id: str, groups: list[CampaignRecord]) -> None:
        with self.engine.begin() as con:
            con.execute(delete(campaigns_t).where(campaigns_t.c.run_id == run_id))
            con.execute(delete(memberships_t).where(memberships_t.c.run_id == run_id))
            if groups:
                con.execute(
                    campaigns_t.insert(),
                    [
                        dict(
                            run_id=run_id,
                            level=g.level.value,
                            id=g.id,
                            size=g.size,
                            score=g.score,
                            confidence=g.confidence,
                            families=g.families,
                        )
                        for g in groups
                    ],
                )
                members = [
                    dict(run_id=run_id, level=g.level.value, material_id=m, campaign_id=g.id)
                    for g in groups
                    for m in g.members
                ]
                if members:
                    con.execute(memberships_t.insert(), members)

    def materials(self, source: Source | None = None) -> list[Material]:
        q = select(materials_t).order_by(materials_t.c.id)
        if source is not None:
            q = q.where(materials_t.c.source == source.value)
        with self.engine.connect() as con:
            return [_material(r._mapping) for r in con.execute(q)]

    def get_material(self, material_id: str) -> Material | None:
        with self.engine.connect() as con:
            row = con.execute(select(materials_t).where(materials_t.c.id == material_id)).first()
        return _material(row._mapping) if row else None

    def get_record(self, material_id: str) -> FeatureRecord | None:
        with self.engine.connect() as con:
            row = con.execute(select(materials_t.c.record).where(materials_t.c.id == material_id)).first()
        return FeatureRecord.model_validate(row.record) if row else None

    def get_run(self, run_id: str) -> Run | None:
        with self.engine.connect() as con:
            row = con.execute(select(runs_t).where(runs_t.c.id == run_id)).first()
        return _run(row._mapping) if row else None

    def list_runs(self, limit: int = 50) -> list[Run]:
        with self.engine.connect() as con:
            rows = con.execute(select(runs_t).order_by(runs_t.c.created_at.desc(), runs_t.c.id.desc()).limit(limit))
            return [_run(r._mapping) for r in rows]

    def campaigns(self, run_id: str, level: Level | str) -> list[CampaignRecord]:
        lvl = Level(level).value
        with self.engine.connect() as con:
            groups = con.execute(
                select(campaigns_t).where(campaigns_t.c.run_id == run_id, campaigns_t.c.level == lvl)
            ).all()
            members = con.execute(
                select(memberships_t).where(memberships_t.c.run_id == run_id, memberships_t.c.level == lvl)
            ).all()
        by_group: dict[str, list[str]] = {}
        for m in members:
            by_group.setdefault(m.campaign_id, []).append(m.material_id)
        return [
            CampaignRecord(
                run_id=run_id,
                level=Level(g.level),
                id=g.id,
                size=g.size,
                score=g.score,
                confidence=g.confidence,
                families=list(g.families),
                members=sorted(by_group.get(g.id, [])),
            )
            for g in groups
        ]

    def material_history(self, material_id: str, level: Level | str) -> list[Membership]:
        lvl = Level(level).value
        mine = (
            select(memberships_t.c.run_id, memberships_t.c.campaign_id, runs_t.c.created_at, campaigns_t.c.size)
            .join(runs_t, runs_t.c.id == memberships_t.c.run_id)
            .join(
                campaigns_t,
                (campaigns_t.c.run_id == memberships_t.c.run_id)
                & (campaigns_t.c.level == memberships_t.c.level)
                & (campaigns_t.c.id == memberships_t.c.campaign_id),
            )
            .where(memberships_t.c.material_id == material_id, memberships_t.c.level == lvl)
            .order_by(runs_t.c.created_at.desc(), runs_t.c.id.desc())
        )
        with self.engine.connect() as con:
            rows = con.execute(mine).all()
            out = []
            for r in rows:
                peers = (
                    con.execute(
                        select(memberships_t.c.material_id).where(
                            memberships_t.c.run_id == r.run_id,
                            memberships_t.c.level == lvl,
                            memberships_t.c.campaign_id == r.campaign_id,
                        )
                    )
                    .scalars()
                    .all()
                )
                out.append(
                    Membership(
                        run_id=r.run_id,
                        run_created_at=r.created_at,
                        level=Level(lvl),
                        campaign_id=r.campaign_id,
                        size=r.size,
                        members=sorted(peers),
                    )
                )
        return out


def _material(m) -> Material:
    return Material(
        id=m["id"],
        source=Source(m["source"]),
        parent=m["parent"],
        title=m["title"],
        domain=m["domain"],
        observed_at=m["observed_at"],
        first_seen_run=m["first_seen_run"],
        last_seen_run=m["last_seen_run"],
    )


def _run(m) -> Run:
    return Run.model_validate(
        dict(id=m["id"], dir="", created_at=m["created_at"], status=m["status"], params=m["params"], stages=m["stages"])
    )


def default_url() -> str:
    """FTF_DATABASE_URL, or a SQLite file under data/ (ignored by git)."""
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    return os.environ.get("FTF_DATABASE_URL") or f"sqlite:///{os.path.join(root, 'data', 'ftf.db')}"


@cache
def open_store(url: str | None = None) -> Store:
    url = url or default_url()
    if url.startswith("sqlite:///"):
        os.makedirs(os.path.dirname(os.path.abspath(url.removeprefix("sqlite:///"))) or ".", exist_ok=True)
    return SqlStore(create_engine(url, future=True))
