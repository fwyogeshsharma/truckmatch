"""Core records the engine works with.

Every input (CSV, Excel, JSON, WhatsApp text, voice transcript) is turned into
one of these two records before anything else happens.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import date
from typing import Optional

# Canonical truck body types. Ingestion maps local names onto these.
TRUCK_TYPES = [
    "open_body",      # open / "khula" / half-body
    "container",      # closed container (20ft, 32ft SXL/MXL)
    "trailer",        # flatbed / low-bed trailer
    "tanker",         # liquid tanker
    "reefer",         # refrigerated
    "tipper",         # tipper / dumper
    "lcv",            # light commercial (Tata Ace, 407, pickup)
]


@dataclass
class Load:
    """A requirement posted by a factory or its logistics partner."""
    load_id: str
    shipper_id: str
    shipper_name: str
    phone: str
    origin: str
    destination: str
    weight_tonnes: float
    truck_type: str
    pickup_date: date
    pickup_window_days: int = 1          # how many days after pickup_date are still fine
    material: str = "general"
    budget_inr: Optional[float] = None   # shipper's ceiling, if they share one
    payment_terms_days: int = 0          # 0 = advance / on delivery
    notes: str = ""
    source: str = "manual"               # csv / xlsx / json / whatsapp ...
    company: str = ""                    # which of the shipper's companies this load is for (not named on a call)
    truck_size: str = ""                 # the size a company with size rules checks: "25 ton", "14 wheel" or "20 feet"
    truck_wheels: str = ""               # the form has a box each for ton, wheels and feet: what was chosen in the others
    truck_feet: str = ""

    def __post_init__(self):
        if self.company.strip().lower() == "radian":       # the company is spelt Raydean; chats saved before that say Radian
            self.company = "Raydean"

    def to_dict(self):
        d = asdict(self)
        d["pickup_date"] = self.pickup_date.isoformat()
        return d


@dataclass
class Truck:
    """Capacity offered by a truck owner or small fleet."""
    truck_id: str
    owner_id: str
    owner_name: str
    phone: str
    vehicle_no: str
    truck_type: str
    capacity_tonnes: float
    current_city: str
    available_date: date
    preferred_destinations: list[str] = field(default_factory=list)
    min_rate_per_km: Optional[float] = None   # owner's floor, if known
    rating: float = 4.0                       # 1-5, from past trips
    trips_completed: int = 0
    kyc_verified: bool = False
    notes: str = ""
    source: str = "manual"

    def to_dict(self):
        d = asdict(self)
        d["available_date"] = self.available_date.isoformat()
        return d


@dataclass
class Match:
    load_id: str
    truck_id: str
    score: float
    distance_km: float
    empty_km: float
    fair_price_inr: float
    price_low_inr: float
    price_high_inr: float
    accept_probability: float
    reasons: list[str] = field(default_factory=list)
