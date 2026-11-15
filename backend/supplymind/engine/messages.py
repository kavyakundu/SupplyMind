"""Structured messages exchanged by agents (the only information channel between them)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

KINDS = ("ORDER", "ORDER_ACK", "CANCEL", "CANCEL_ACK", "SHIP_NOTICE", "DELAY_NOTICE",
         "DELIVERY", "DELIVERY_CONFIRM", "STATUS")


@dataclass
class Message:
    kind: str
    sender: str
    receiver: str
    sent: int        # day the sender emitted it
    deliver: int     # day it appears in the receiver's inbox (> sent, except physical DELIVERY on ETA)
    body: dict[str, Any] = field(default_factory=dict)
    seq: int = 0     # global emission counter (deterministic tie-break)


@dataclass
class Shipment:
    """Goods handed to the logistics agent. Owned by Logistics until delivered."""
    sid: str
    oid: str
    seller: str
    buyer: str
    qty: int
    deadline: int | None      # delivery day promised to the buyer (None = no promise)
    returned: bool = False    # True when a buyer refuses goods and sends them back to the seller

    @property
    def lane(self) -> tuple[str, str]:
        # physical lane (seller -> buyer); returned goods travel it in reverse, with the same lead time
        return (self.seller, self.buyer)
