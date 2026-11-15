"""Which node fields matter to which node type, and in which engine.

This table is the single source of truth for the designer's inspector (the frontend reads it through the generated fixture
`node_relevance.json`, and `nodeFields.test.ts` checks `nodeFields.ts` against it). `test_node_relevance.py` PROVES it against
both engines: a field listed for a type changes simulation output; a field not listed for it does not.

Scope: proven on a network where every node has a single source (the template). In multi-source networks, non-supplier
`unit_cost` / `reliability` also influence source ranking; the designer deliberately does not expose them in v1.
"""

# field -> "both" (legacy and agent engines) | "agent" (agent engine only) | "legacy" (legacy engine only)
RELEVANT = {
    "supplier": {"capacity": "both", "reliability": "both", "unit_cost": "both", "advertised_reliability": "agent"},
    "manufacturer": {"capacity": "both", "initial_inventory": "both", "reorder_point": "both", "order_up_to": "both",
                     "holding_cost": "both", "bom_ratio": "both", "storage_capacity": "agent", "service_level_z": "agent", "advertised_reliability": "agent"},
    "warehouse": {"capacity": "both", "initial_inventory": "both", "reorder_point": "both", "order_up_to": "both",
                  "holding_cost": "both", "storage_capacity": "agent", "service_level_z": "agent", "advertised_reliability": "agent"},
    "distributor": {"capacity": "both", "initial_inventory": "both", "reorder_point": "both", "order_up_to": "both",
                    "holding_cost": "both", "storage_capacity": "agent", "service_level_z": "agent", "advertised_reliability": "agent"},
    "retailer": {"initial_inventory": "both", "reorder_point": "legacy", "order_up_to": "legacy", "holding_cost": "both",
                 "demand_mean": "both", "stockout_penalty": "both", "unit_price": "both", "storage_capacity": "agent",
                 "service_level_z": "agent"},
}
COMMON = ["key", "name", "type", "x", "y"]          # identity and layout: never change a simulation
TUNABLE = ["capacity", "initial_inventory", "reorder_point", "order_up_to", "reliability", "unit_cost", "holding_cost",
           "demand_mean", "stockout_penalty", "bom_ratio", "storage_capacity", "unit_price", "advertised_reliability",
           "service_level_z"]
