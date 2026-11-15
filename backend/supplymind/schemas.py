from typing import Any, Literal

from pydantic import BaseModel, Field

from . import limits as L


class NodeIn(BaseModel):
    key: str = Field(min_length=1, max_length=40)
    name: str = Field(max_length=L.MAX_NAME)
    type: Literal["supplier", "manufacturer", "warehouse", "distributor", "retailer"]
    # every number has an upper bound (also rejects infinity and NaN): see limits.py
    capacity: int = Field(1000, ge=0, le=L.MAX_UNITS)
    initial_inventory: int = Field(0, ge=0, le=L.MAX_UNITS)
    reorder_point: int = Field(0, ge=0, le=L.MAX_UNITS)
    order_up_to: int = Field(0, ge=0, le=L.MAX_UNITS)
    reliability: float = Field(1.0, ge=0, le=1)
    unit_cost: float = Field(0.0, ge=0, le=L.MAX_MONEY)
    holding_cost: float = Field(0.1, ge=0, le=L.MAX_MONEY)
    demand_mean: float = Field(0.0, ge=0, le=L.MAX_DEMAND)
    stockout_penalty: float = Field(5.0, ge=0, le=L.MAX_MONEY)
    bom_ratio: float = Field(1.0, gt=0, le=L.MAX_BOM)
    storage_capacity: int = Field(0, ge=0, le=L.MAX_UNITS)
    unit_price: float = Field(0.0, ge=0, le=L.MAX_MONEY)
    advertised_reliability: float | None = Field(None, ge=0, le=1)
    service_level_z: float = Field(1.65, ge=0, le=4)
    # canvas position for the network designer; ignored by both simulation engines and excluded from run snapshots
    x: float | None = Field(None, ge=-1_000_000, le=1_000_000)
    y: float | None = Field(None, ge=-1_000_000, le=1_000_000)


class LaneIn(BaseModel):
    source: str = Field(max_length=40)
    target: str = Field(max_length=40)
    lead_time: int = Field(2, ge=1, le=L.MAX_LEAD_TIME)
    unit_cost: float = Field(0.5, ge=0, le=L.MAX_MONEY)
    capacity: int = Field(10_000, ge=1, le=L.MAX_UNITS)


class NetworkIn(BaseModel):
    name: str = Field(min_length=1, max_length=L.MAX_NAME)
    description: str = Field("", max_length=L.MAX_DESCRIPTION)
    nodes: list[NodeIn] = Field(max_length=L.MAX_NODES)
    lanes: list[LaneIn] = Field(max_length=L.MAX_LANES)
    # Drafts: when true, "completeness" errors (e.g. a node nobody supplies) do not block saving. Running a
    # simulation always requires a complete, valid network. Default false = the original strict behaviour.
    allow_incomplete: bool = False


class NetworkValidateIn(BaseModel):
    """Dry-run validation payload. Nodes/lanes are raw dicts so that field-level problems (e.g. a negative capacity
    typed into a form) come back as located issues instead of a generic request error."""
    name: str = Field("", max_length=L.MAX_NAME)
    nodes: list[dict[str, Any]] = Field([], max_length=L.MAX_NODES)
    lanes: list[dict[str, Any]] = Field([], max_length=L.MAX_LANES)


class DisruptionIn(BaseModel):
    type: Literal["supplier_outage", "demand_spike", "transport_delay", "capacity_loss"]
    start: int = Field(ge=0, le=L.MAX_DISRUPTION_DAYS)
    duration: int = Field(ge=1, le=L.MAX_DISRUPTION_DAYS)
    target: str | None = Field(None, max_length=40)
    magnitude: float = Field(1.0, ge=0, le=1000)          # finite; tighter per-type bounds in limits.disruption_errors
    ramp: int = Field(0, ge=0, le=L.MAX_DISRUPTION_DAYS)


class ScenarioIn(BaseModel):
    network_id: int = Field(ge=1, le=L.MAX_ID)
    name: str = Field(min_length=1, max_length=L.MAX_NAME)
    horizon: int = Field(90, ge=1, le=L.MAX_HORIZON)
    seed: int = Field(0, ge=L.SEED_MIN, le=L.SEED_MAX)
    disruptions: list[DisruptionIn] = Field([], max_length=L.MAX_DISRUPTIONS)
    policy: dict[str, Any] = {}


class BatchArmIn(BaseModel):
    """One arm of a batch. `disruptions`: omitted = the arm's default (treatment: the scenario's; baseline: none); a list replaces it.
    `policy`: overrides merged over the scenario's policy."""
    disruptions: list[DisruptionIn] | None = Field(None, max_length=L.MAX_DISRUPTIONS)
    policy: dict[str, Any] = {}


class BatchIn(BaseModel):
    name: str = Field("", max_length=L.MAX_NAME)
    mode: Literal["monte_carlo", "paired"] = "monte_carlo"
    trials: int = Field(30, ge=1, le=L.MAX_TRIALS)
    seed_strategy: Literal["sequential", "explicit"] = "sequential"
    base_seed: int | None = Field(None, ge=L.SEED_MIN, le=L.SEED_MAX)
    seeds: list[int] | None = Field(None, max_length=L.MAX_TRIALS)
    confidence: float = Field(0.95, gt=0.5, lt=1.0)
    baseline: BatchArmIn | None = None
    treatment: BatchArmIn | None = None


class CompareIn(BaseModel):
    run_ids: list[int] = Field(min_length=2, max_length=L.MAX_COMPARE_RUNS)
