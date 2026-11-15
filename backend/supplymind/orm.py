from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from .db import Base


def now():
    return datetime.now(timezone.utc)


class Network(Base):
    __tablename__ = "networks"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    nodes: Mapped[list] = mapped_column(JSON)
    lanes: Mapped[list] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)     # set on every PUT
    # Set when a network that has simulation history is "deleted": it is archived (read-only, history kept), never removed.
    archived_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class Scenario(Base):
    __tablename__ = "scenarios"
    id: Mapped[int] = mapped_column(primary_key=True)
    network_id: Mapped[int] = mapped_column(ForeignKey("networks.id", ondelete="RESTRICT"))
    name: Mapped[str] = mapped_column(String(200))
    horizon: Mapped[int] = mapped_column(Integer, default=90)
    seed: Mapped[int] = mapped_column(Integer, default=0)
    disruptions: Mapped[list] = mapped_column(JSON, default=list)
    policy: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Run(Base):
    __tablename__ = "runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    scenario_id: Mapped[int] = mapped_column(ForeignKey("scenarios.id", ondelete="RESTRICT"))
    status: Mapped[str] = mapped_column(String(20), default="completed")
    metrics: Mapped[dict] = mapped_column(JSON, default=dict)
    timeseries: Mapped[list] = mapped_column(JSON, default=list)
    duration_ms: Mapped[float] = mapped_column(Float, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    # Immutable copy of the network + scenario configuration the run executed with (see snapshots.py).
    # none_as_null: "no snapshot" is SQL NULL so it can be queried and backfilled.
    network_snapshot: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)


class EventRow(Base):
    __tablename__ = "events"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    day: Mapped[int] = mapped_column(Integer)
    type: Mapped[str] = mapped_column(String(40))
    node: Mapped[str] = mapped_column(String(80))
    target: Mapped[str | None] = mapped_column(String(80), nullable=True)
    qty: Mapped[float] = mapped_column(Float, default=0)
    reason: Mapped[str] = mapped_column(Text, default="")
    __table_args__ = (Index("ix_events_run_day", "run_id", "day"),)


class DecisionRow(Base):
    """An agent's own record of a decision (agent engine only)."""
    __tablename__ = "decisions"
    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"))
    day: Mapped[int] = mapped_column(Integer)
    agent: Mapped[str] = mapped_column(String(80))
    kind: Mapped[str] = mapped_column(String(40))
    reason: Mapped[str] = mapped_column(Text, default="")
    # PC-10: structured trace (observations, beliefs, objective, constraints, alternatives, selection, state change); NULL for older runs and plain decisions
    detail: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    __table_args__ = (Index("ix_decisions_run_agent_day", "run_id", "agent", "day"),)


class Job(Base):
    """A background simulation run (PC-07). The job owns a frozen copy of the network + scenario (`snapshot`) taken at submission;
    the worker runs from that copy only, and the resulting Run stores the very same snapshot. Status moves
    queued -> running -> completed | failed | cancelled (or queued -> cancelled); a terminal job never changes again."""
    __tablename__ = "jobs"
    id: Mapped[int] = mapped_column(primary_key=True)
    scenario_id: Mapped[int] = mapped_column(Integer, index=True)
    network_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    engine: Mapped[str] = mapped_column(String(20))
    snapshot: Mapped[dict] = mapped_column(JSON)
    work: Mapped[int] = mapped_column(Integer, default=0)                         # lanes x horizon
    progress_day: Mapped[int] = mapped_column(Integer, default=0)
    progress_total: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    worker_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    cancel_requested: Mapped[bool] = mapped_column(default=False)
    error: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)   # {code, message, error_id?}
    run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    retry_of: Mapped[int | None] = mapped_column(Integer, nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(120), nullable=True, unique=True)


class Batch(Base):
    """A Monte-Carlo / paired-baseline experiment (PC-08): many trials of one scenario over different seeds. Frozen configuration:
    `snapshot` (network + base scenario, like a job's) and `arms` (the resolved scenario configuration of each arm). Trials are `BatchTrial`
    rows executed by the same worker threads as ordinary jobs (supplymind/montecarlo.py)."""
    __tablename__ = "batches"
    id: Mapped[int] = mapped_column(primary_key=True)
    scenario_id: Mapped[int] = mapped_column(Integer, index=True)
    network_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(200), default="")
    mode: Mapped[str] = mapped_column(String(20))                              # "monte_carlo" | "paired"
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    snapshot: Mapped[dict] = mapped_column(JSON)
    arms: Mapped[dict] = mapped_column(JSON)                                   # {"baseline": cfg | None, "treatment": cfg}
    n_trials: Mapped[int] = mapped_column(Integer)
    seed_strategy: Mapped[str] = mapped_column(String(20))
    base_seed: Mapped[int | None] = mapped_column(Integer, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.95)
    work: Mapped[int] = mapped_column(Integer, default=0)                      # trials x arms x lanes x horizon
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cancel_requested: Mapped[bool] = mapped_column(default=False)
    error: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    idempotency_key: Mapped[str | None] = mapped_column(String(120), nullable=True, unique=True)


class BatchTrial(Base):
    __tablename__ = "batch_trials"
    id: Mapped[int] = mapped_column(primary_key=True)
    batch_id: Mapped[int] = mapped_column(Integer, index=True)
    idx: Mapped[int] = mapped_column(Integer)
    seed: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20), default="queued", index=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    worker_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    duration_ms: Mapped[float | None] = mapped_column(Float, nullable=True)
    error: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    result: Mapped[dict | None] = mapped_column(JSON(none_as_null=True), nullable=True)   # {"baseline": summary | None, "treatment": summary}
    __table_args__ = (Index("ux_batch_trial", "batch_id", "idx", unique=True),)
