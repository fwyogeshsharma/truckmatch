"""Finds which truck should carry which load.

Step 1 - hard filters (truck type, capacity, date, distance to pickup).
Step 2 - score every feasible pair.
Step 3 - global assignment so the best trucks are not all handed to one load
         (Hungarian algorithm over the score matrix).
"""
from __future__ import annotations

from datetime import timedelta

import numpy as np
from scipy.optimize import linear_sum_assignment

from .geo import road_km
from .models import PriceModel, AcceptModel
from .schemas import Load, Truck, Match

# Which truck bodies can serve which load requirement.
COMPATIBLE = {
    "open_body": {"open_body", "trailer"},
    "container": {"container"},
    "trailer": {"trailer"},
    "tanker": {"tanker"},
    "reefer": {"reefer"},
    "tipper": {"tipper", "open_body"},
    "lcv": {"lcv"},
}

MAX_EMPTY_KM = 350       # furthest a truck should run empty to reach pickup
KM_PER_DAY = 400         # used to check the truck can reach pickup in time

WEIGHTS = {              # tune after first weeks of live data
    "accept": 45,        # likelihood owner says yes at fair price
    "empty": 20,         # less empty running
    "backhaul": 12,      # load goes where the owner wants to go
    "trust": 13,         # rating, trips done, KYC
    "fit": 10,           # capacity utilisation
}


class Matcher:
    def __init__(self, price_model: PriceModel | None = None, accept_model: AcceptModel | None = None):
        self.price = price_model or PriceModel()
        self.accept = accept_model or AcceptModel()

    def feasible(self, load: Load, truck: Truck):
        if truck.truck_type not in COMPATIBLE.get(load.truck_type, {load.truck_type}):
            return False, "truck type mismatch"
        if truck.capacity_tonnes < load.weight_tonnes:
            return False, "capacity too small"
        empty = road_km(truck.current_city, load.origin)
        if empty is None:
            return False, "unknown location"
        if empty > MAX_EMPTY_KM:
            return False, f"too far from pickup ({empty:.0f} km)"
        reach = truck.available_date + timedelta(days=int(empty // KM_PER_DAY))
        latest = load.pickup_date + timedelta(days=load.pickup_window_days)
        if reach > latest:
            return False, "cannot reach pickup in time"
        if (load.pickup_date - truck.available_date).days > 4:
            return False, "truck would wait too long"
        return True, ""

    def score(self, load: Load, truck: Truck) -> Match | None:
        ok, _ = self.feasible(load, truck)
        if not ok:
            return None
        low, fair, high, km = self.price.price(load.origin, load.destination, load.truck_type,
                                               load.weight_tonnes, load.pickup_date)
        empty = road_km(truck.current_city, load.origin) or 0
        matched_pref = 1.0 if (not truck.preferred_destinations
                               or load.destination in truck.preferred_destinations) else 0.0
        days_gap = abs((load.pickup_date - truck.available_date).days)

        # The owner's floor, if known, shifts what "fair" means to him.
        owner_floor = (truck.min_rate_per_km or 0) * km
        price_ratio = fair / owner_floor if owner_floor else 1.0
        p = self.accept.prob(price_ratio=price_ratio, empty_km=empty, matched_preference=matched_pref,
                             rating=truck.rating, days_gap=days_gap,
                             payment_terms_days=load.payment_terms_days)

        trust = (min(truck.rating, 5) / 5) * 0.6 + min(truck.trips_completed, 50) / 50 * 0.25 \
            + (0.15 if truck.kyc_verified else 0)
        util = load.weight_tonnes / truck.capacity_tonnes
        s = (WEIGHTS["accept"] * p
             + WEIGHTS["empty"] * (1 - empty / MAX_EMPTY_KM)
             + WEIGHTS["backhaul"] * (1.0 if load.destination in truck.preferred_destinations else 0.0)
             + WEIGHTS["trust"] * trust
             + WEIGHTS["fit"] * util)

        reasons = [f"{empty:.0f} km empty run to pickup",
                   f"uses {util:.0%} of capacity",
                   f"owner acceptance chance {p:.0%}"]
        if load.destination in truck.preferred_destinations:
            reasons.append(f"owner already wants to go towards {load.destination.title()}")
        if load.budget_inr and load.budget_inr < low:
            reasons.append(f"shipper budget ₹{load.budget_inr:,.0f} is below market band")
        if not truck.kyc_verified:
            reasons.append("owner KYC pending")
        return Match(load.load_id, truck.truck_id, round(s, 2), km, empty, fair, low, high, round(p, 3), reasons)

    def candidates(self, load: Load, trucks: list[Truck], k: int = 5) -> list[Match]:
        ms = [m for t in trucks if (m := self.score(load, t))]
        return sorted(ms, key=lambda m: -m.score)[:k]

    def assign(self, loads: list[Load], trucks: list[Truck]) -> tuple[list[Match], list[str]]:
        """Best one-to-one plan across all loads and trucks. Returns (matches, unmatched load ids)."""
        if not loads or not trucks:
            return [], [l.load_id for l in loads]
        S = np.full((len(loads), len(trucks)), -1e6)
        cache = {}
        for i, l in enumerate(loads):
            for j, t in enumerate(trucks):
                m = self.score(l, t)
                if m:
                    S[i, j] = m.score
                    cache[(i, j)] = m
        rows, cols = linear_sum_assignment(-S)
        out, matched = [], set()
        for i, j in zip(rows, cols):
            if (i, j) in cache:
                out.append(cache[(i, j)])
                matched.add(i)
        unmatched = [loads[i].load_id for i in range(len(loads)) if i not in matched]
        return sorted(out, key=lambda m: -m.score), unmatched
