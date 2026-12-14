"""The two machine-learning models.

1. PriceModel  - what is a fair freight for this lane, truck and weight?
                 Gives a band (low / fair / high), not one number, because
                 negotiation happens inside the band.
2. AcceptModel - how likely is this truck owner to accept this load at this price?

Both start with sensible rule-based defaults (so the system works on day one)
and switch to learned models once historical trips are supplied.
Historical trip columns expected (names are matched loosely by ingest aliases):
    origin, destination, truck_type, weight_tonnes, trip_date, freight_inr
and, for the acceptance model, one row per offer made:
    ... , offered_inr, empty_km, matched_preference, rating, accepted (0/1)
"""
from __future__ import annotations

import math
import pickle
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import GradientBoostingRegressor, GradientBoostingClassifier
from sklearn.model_selection import train_test_split
from sklearn.metrics import mean_absolute_percentage_error, roc_auc_score

from .geo import road_km, normalise_city
from .ingest import normalise_truck_type

# Starting rates in INR per loaded km. These are PLACEHOLDERS for a cold start;
# they are replaced by the learned model as soon as your trip history is loaded.
BASE_RATE_PER_KM = {
    "lcv": 22, "open_body": 55, "container": 62, "trailer": 85,
    "tanker": 68, "reefer": 95, "tipper": 60,
}
MIN_TRIP_INR = {"lcv": 2500, "open_body": 9000, "container": 11000, "trailer": 16000,
                "tanker": 12000, "reefer": 15000, "tipper": 8000}
# Lanes where trucks struggle to find return loads cost more (one-way premium).
LOW_RETURN_DESTS = {"guwahati": 1.25, "patna": 1.15, "bhubaneswar": 1.10, "kochi": 1.10,
                    "jamshedpur": 1.08, "raipur": 1.08}

TYPES = list(BASE_RATE_PER_KM)


def _features(origin, dest, truck_type, weight, km, when: date):
    t = normalise_truck_type(truck_type)
    row = {
        "km": km, "log_km": math.log1p(km), "weight": weight,
        "month": when.month, "dow": when.weekday(),
        "dest_premium": LOW_RETURN_DESTS.get(normalise_city(dest), 1.0),
    }
    for tt in TYPES:
        row[f"type_{tt}"] = 1.0 if t == tt else 0.0
    return row


class PriceModel:
    def __init__(self):
        self.models = None  # (low, mid, high) regressors on freight per km
        self.metrics = {}

    # ---------------- cold-start rule
    def rule_price(self, origin, dest, truck_type, weight, when: date):
        km = road_km(origin, dest) or 0
        t = normalise_truck_type(truck_type)
        rate = BASE_RATE_PER_KM.get(t, 55)
        # Heavier loads within the same truck class cost slightly more (fuel, tolls by axle).
        weight_factor = 1.0 + max(0.0, (weight - 15)) * 0.006
        # Festive / year-end months tighten supply in India.
        season = 1.07 if when.month in (10, 11, 3) else 1.0
        fair = max(MIN_TRIP_INR.get(t, 9000),
                   km * rate * weight_factor * season * LOW_RETURN_DESTS.get(normalise_city(dest), 1.0))
        return round(fair * 0.90, -2), round(fair, -2), round(fair * 1.12, -2), km

    # ---------------- learned
    def fit(self, trips: pd.DataFrame):
        """trips: origin, destination, truck_type, weight_tonnes, trip_date, freight_inr"""
        rows, y = [], []
        for _, r in trips.iterrows():
            km = road_km(r["origin"], r["destination"])
            if not km or not r.get("freight_inr"):
                continue
            when = pd.to_datetime(r["trip_date"], dayfirst=True).date()
            rows.append(_features(r["origin"], r["destination"], r["truck_type"],
                                  float(r["weight_tonnes"]), km, when))
            y.append(float(r["freight_inr"]) / km)
        if len(rows) < 50:
            raise ValueError(f"Need at least 50 usable trips to learn prices, got {len(rows)}")
        X, y = pd.DataFrame(rows), np.array(y)
        Xtr, Xte, ytr, yte = train_test_split(X, y, test_size=0.2, random_state=7)
        mk = lambda **kw: GradientBoostingRegressor(n_estimators=250, max_depth=3, learning_rate=0.05,
                                                    random_state=7, **kw)
        lo, mid, hi = mk(loss="quantile", alpha=0.2), mk(), mk(loss="quantile", alpha=0.8)
        for m in (lo, mid, hi):
            m.fit(Xtr, ytr)
        pred = mid.predict(Xte)
        self.metrics = {"trips_used": len(rows),
                        "mape_rate_per_km": round(float(mean_absolute_percentage_error(yte, pred)), 3)}
        self.models = (lo, mid, hi)
        self.columns = list(X.columns)
        return self.metrics

    def price(self, origin, dest, truck_type, weight, when: date):
        """Returns (low, fair, high, km) in INR."""
        if self.models is None:
            return self.rule_price(origin, dest, truck_type, weight, when)
        km = road_km(origin, dest) or 0
        X = pd.DataFrame([_features(origin, dest, truck_type, weight, km, when)])[self.columns]
        lo, mid, hi = (float(m.predict(X)[0]) * km for m in self.models)
        lo, hi = min(lo, mid * 0.97), max(hi, mid * 1.03)
        floor = MIN_TRIP_INR.get(normalise_truck_type(truck_type), 9000)
        return round(max(lo, floor * .9), -2), round(max(mid, floor), -2), round(max(hi, floor * 1.1), -2), km


class AcceptModel:
    FEATURES = ["price_ratio", "empty_km", "matched_preference", "rating", "days_gap", "payment_terms_days"]

    def __init__(self):
        self.model = None
        self.metrics = {}

    def rule_prob(self, price_ratio, empty_km, matched_preference, rating, days_gap, payment_terms_days):
        z = (-0.3 + 6.0 * (price_ratio - 1.0) - 0.006 * empty_km + 0.9 * matched_preference
             + 0.15 * (rating - 4) - 0.35 * days_gap - 0.02 * payment_terms_days)
        return 1 / (1 + math.exp(-z))

    def fit(self, offers: pd.DataFrame):
        df = offers.dropna(subset=self.FEATURES + ["accepted"])
        if len(df) < 100 or df["accepted"].nunique() < 2:
            raise ValueError("Need at least 100 past offers with both accepts and rejects")
        X, y = df[self.FEATURES], df["accepted"].astype(int)
        Xtr, Xte, ytr, yte = train_test_split(X, y, test_size=0.2, random_state=7, stratify=y)
        self.model = GradientBoostingClassifier(n_estimators=200, max_depth=3, random_state=7).fit(Xtr, ytr)
        self.metrics = {"offers_used": len(df),
                        "auc": round(float(roc_auc_score(yte, self.model.predict_proba(Xte)[:, 1])), 3)}
        return self.metrics

    def prob(self, **f):
        if self.model is None:
            return self.rule_prob(**f)
        return float(self.model.predict_proba(pd.DataFrame([f])[self.FEATURES])[0, 1])


def save(obj, path):
    Path(path).write_bytes(pickle.dumps(obj))


def load(path):
    return pickle.loads(Path(path).read_bytes())
