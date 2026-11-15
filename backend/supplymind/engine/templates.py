"""Sample networks."""
from __future__ import annotations

from typing import Any


def four_tier_network() -> dict[str, Any]:
    nodes = [
        dict(key="S1", name="PrimeParts Co", type="supplier", capacity=200, reliability=0.95, advertised_reliability=0.95, unit_cost=10),
        dict(key="S2", name="BackupSource Ltd", type="supplier", capacity=200, reliability=0.90, advertised_reliability=0.90, unit_cost=12),
        dict(key="M1", name="Central Factory", type="manufacturer", capacity=150, initial_inventory=300,
             reorder_point=300, order_up_to=600, holding_cost=0.2, storage_capacity=1500),
        dict(key="W1", name="Main Warehouse", type="warehouse", capacity=300, initial_inventory=400,
             reorder_point=250, order_up_to=550, holding_cost=0.1, storage_capacity=1200),
        dict(key="D1", name="North Distributor", type="distributor", capacity=200, initial_inventory=150,
             reorder_point=100, order_up_to=250, holding_cost=0.15, storage_capacity=600),
        dict(key="D2", name="South Distributor", type="distributor", capacity=200, initial_inventory=150,
             reorder_point=100, order_up_to=250, holding_cost=0.15, storage_capacity=600),
        dict(key="R1", name="Store North-1", type="retailer", initial_inventory=60, reorder_point=45,
             order_up_to=100, demand_mean=18, holding_cost=0.3, storage_capacity=300,
             unit_price=30, stockout_penalty=10),
        dict(key="R2", name="Store North-2", type="retailer", initial_inventory=60, reorder_point=45,
             order_up_to=100, demand_mean=18, holding_cost=0.3, storage_capacity=300,
             unit_price=30, stockout_penalty=10),
        dict(key="R3", name="Store South-1", type="retailer", initial_inventory=60, reorder_point=45,
             order_up_to=100, demand_mean=18, holding_cost=0.3, storage_capacity=300,
             unit_price=30, stockout_penalty=10),
        dict(key="R4", name="Store South-2", type="retailer", initial_inventory=60, reorder_point=45,
             order_up_to=100, demand_mean=18, holding_cost=0.3, storage_capacity=300,
             unit_price=30, stockout_penalty=10),
    ]
    lanes = [
        dict(source="S1", target="M1", lead_time=3, unit_cost=0.5),
        dict(source="S2", target="M1", lead_time=5, unit_cost=0.8),
        dict(source="M1", target="W1", lead_time=2, unit_cost=0.4),
        dict(source="W1", target="D1", lead_time=2, unit_cost=0.4),
        dict(source="W1", target="D2", lead_time=2, unit_cost=0.4),
        dict(source="D1", target="R1", lead_time=1, unit_cost=0.3),
        dict(source="D1", target="R2", lead_time=1, unit_cost=0.3),
        dict(source="D2", target="R3", lead_time=1, unit_cost=0.3),
        dict(source="D2", target="R4", lead_time=1, unit_cost=0.3),
    ]
    return {"name": "Four-tier consumer goods chain",
            "description": "2 suppliers (primary + backup), 1 factory, 1 warehouse, 2 distributors, 4 retailers.",
            "nodes": nodes, "lanes": lanes}


from ..benchmark import BENCHMARK_ID, benchmark_network      # noqa: E402  (pure data module: no engine imports)

from ..benchmark_ms import MS_ID, network as multi_supplier_network      # noqa: E402  (PC-43; pure data module)

from ..benchmark_ms11 import MS_ID as MS11_ID, network as multi_supplier_network_v11      # noqa: E402  (PC-48; pure data module)
from ..benchmark_ms12 import MS_ID as MS12_ID, network as multi_supplier_network_v12      # noqa: E402  (PC-50; pure data module)

TEMPLATES = {"four_tier": four_tier_network, BENCHMARK_ID: benchmark_network, MS_ID: multi_supplier_network, MS11_ID: multi_supplier_network_v11, MS12_ID: multi_supplier_network_v12}
