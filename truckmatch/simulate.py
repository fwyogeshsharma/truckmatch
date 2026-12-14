"""Synthetic data and simulated people, for testing before real data arrives.

Writes sample files in every supported format with deliberately messy column
names, and provides SimulatedOwner, who bargains the way truck owners usually
do: opens high, comes down slowly, sometimes walks away.
"""
from __future__ import annotations

import json
import random
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from .geo import CITIES, road_km
from .models import BASE_RATE_PER_KM, LOW_RETURN_DESTS

HUBS = ["mumbai", "pune", "ahmedabad", "surat", "delhi", "gurgaon", "jaipur", "indore", "nagpur",
        "hyderabad", "bengaluru", "chennai", "kolkata", "ludhiana", "vadodara", "nashik", "hosur",
        "coimbatore", "kanpur", "lucknow", "raipur", "vapi"]
TYPES = ["container", "open_body", "open_body", "container", "trailer", "reefer", "tanker"]
TYPE_LABEL = {"container": ["32ft SXL", "32 ft MXL container", "20ft container"],
              "open_body": ["Open body 10 wheel", "14 wheeler open", "Taurus open", "half body"],
              "trailer": ["40ft trailer", "flatbed trailer"], "reefer": ["Reefer", "refrigerated"],
              "tanker": ["Tanker"], "tipper": ["Tipper"], "lcv": ["Tata 407"]}
CAP = {"container": (7, 16), "open_body": (16, 28), "trailer": (25, 32), "reefer": (8, 12),
       "tanker": (18, 24), "tipper": (20, 30), "lcv": (1, 3)}
FIRST = ["Ramesh", "Suresh", "Gurpreet", "Manoj", "Imran", "Rajesh", "Harjeet", "Prakash", "Vijay",
         "Arjun", "Salim", "Deepak", "Kuldeep", "Mahesh", "Anil", "Sunil", "Baldev", "Murugan", "Ravi"]
LAST = ["Yadav", "Singh", "Patel", "Sharma", "Khan", "Reddy", "Gill", "Naik", "Kumar", "Verma"]
FACTORIES = ["Shree Polymers", "Apex Auto Components", "Ganesh Steel Tubes", "Kaveri Textiles",
             "Sunrise Pharma", "Om Ceramics", "Bharat Agro Foods", "Precision Castings", "Navkar Plastics",
             "Kiran Paper Mills", "Vardhman Yarns", "Delta Electricals"]
MATERIALS = ["auto parts", "steel coils", "yarn bales", "pharma cartons", "tiles", "packaged food",
             "plastic granules", "paper rolls", "cables", "machinery"]


def _phone(rng):
    return str(rng.choice([9, 8, 7])) + "".join(str(rng.randint(0, 9)) for _ in range(9))


def _true_rate(origin, dest, ttype, weight, when, rng):
    km = road_km(origin, dest)
    rate = BASE_RATE_PER_KM[ttype] * rng.uniform(0.85, 1.18)
    rate *= 1 + max(0, weight - 15) * 0.006
    rate *= 1.07 if when.month in (10, 11, 3) else 1.0
    rate *= LOW_RETURN_DESTS.get(dest, 1.0)
    rate *= 1.10 if km < 300 else (0.95 if km > 1500 else 1.0)   # short haul costs more per km
    return km, rate


def make_samples(folder: str | Path, ref: date, n_loads=25, n_trucks=70, n_trips=1500, seed=11):
    rng = random.Random(seed)
    folder = Path(folder)
    (folder / "incoming").mkdir(parents=True, exist_ok=True)
    (folder / "history").mkdir(parents=True, exist_ok=True)

    # ---- loads: CSV with factory-style headers
    loads = []
    for i in range(n_loads):
        o, d = rng.sample(HUBS, 2)
        t = rng.choice(TYPES)
        w = round(rng.uniform(*CAP[t]) * rng.uniform(0.6, 0.95), 1)
        pd_ = ref + timedelta(days=rng.randint(0, 3))
        km, rate = _true_rate(o, d, t, w, pd_, rng)
        budget = round(km * rate * rng.uniform(0.9, 1.15), -3) if rng.random() < 0.5 else ""
        loads.append({"Consignor": rng.choice(FACTORIES), "Contact No": _phone(rng),
                      "Loading Point": o.title(), "Unloading Point": d.title(),
                      "Weight (MT)": w, "Vehicle Type": rng.choice(TYPE_LABEL[t]),
                      "Loading Date": pd_.strftime("%d/%m/%Y"), "Material": rng.choice(MATERIALS),
                      "Budget": budget, "Credit Days": rng.choice([0, 0, 7, 15])})
    loads.append({"Consignor": "Bad Row Ltd", "Contact No": "", "Loading Point": "Atlantis",
                  "Unloading Point": "Delhi", "Weight (MT)": "", "Vehicle Type": "open",
                  "Loading Date": "", "Material": "x", "Budget": "", "Credit Days": 0})
    pd.DataFrame(loads[:18] + loads[-1:]).to_csv(folder / "incoming" / "factory_loads.csv", index=False)

    # ---- loads: JSON from a logistics partner's system
    js = [{"shipper": l["Consignor"], "mobile": l["Contact No"], "from": l["Loading Point"],
           "to": l["Unloading Point"], "weight": f'{int(l["Weight (MT)"] * 1000)} kg',
           "truck_type": l["Vehicle Type"], "pickup_date": l["Loading Date"], "material": l["Material"]}
          for l in loads[18:-1]]
    (folder / "incoming" / "partner_loads.json").write_text(json.dumps({"loads": js}, indent=2), encoding="utf-8")

    # ---- trucks: Excel, two sheets (two fleet operators' lists)
    trucks = []
    hub_bias = HUBS + ["mumbai", "pune", "delhi", "gurgaon", "ahmedabad", "chennai", "bengaluru"] * 2
    for i in range(n_trucks):
        t = rng.choice(TYPES)
        city = rng.choice(hub_bias)
        state = {"mumbai": "MH", "pune": "MH", "nashik": "MH", "nagpur": "MH", "delhi": "DL", "gurgaon": "HR",
                 "ahmedabad": "GJ", "surat": "GJ", "vadodara": "GJ", "vapi": "GJ", "chennai": "TN",
                 "hosur": "TN", "coimbatore": "TN", "bengaluru": "KA", "hyderabad": "TS"}.get(city, "RJ")
        trucks.append({"Truck No": f"{state} {rng.randint(1, 50):02d} {rng.choice('ABCDEFGHJK')}"
                                   f"{rng.choice('ABCDEFGHJK')} {rng.randint(1000, 9999)}",
                       "Owner": f"{rng.choice(FIRST)} {rng.choice(LAST)}", "Mobile": _phone(rng),
                       "Body Type": rng.choice(TYPE_LABEL[t]), "Capacity (MT)": rng.randint(*CAP[t]),
                       "Current Location": city.title(),
                       "Available From": (ref + timedelta(days=rng.randint(-1, 2))).strftime("%d-%m-%Y"),
                       "Return Route": ", ".join(c.title() for c in rng.sample(HUBS, rng.randint(0, 3))),
                       "Rating": round(rng.uniform(3.2, 5.0), 1), "Trips": rng.randint(0, 120),
                       "KYC": rng.choice(["Yes", "Yes", "No"])})
    with pd.ExcelWriter(folder / "incoming" / "fleet_trucks.xlsx") as xw:
        pd.DataFrame(trucks[:40]).to_excel(xw, sheet_name="Fleet A", index=False)
        pd.DataFrame(trucks[40:]).to_excel(xw, sheet_name="Fleet B", index=False)

    # ---- WhatsApp group export (mixed loads and empty trucks, Hinglish)
    d1 = ref.strftime("%d/%m/%y")
    chat = f"""{d1}, 9:02 am - Sanjay Transport: Gaadi khali MH 04 KL 7781 32ft SXL at Bhiwandi, available today. Return Delhi / Jaipur side. 9820011223
{d1}, 9:15 am - Kaveri Textiles Dispatch: Load available Tirupur to Delhi 9 ton yarn bales, 32 ft container required, loading tomorrow. Rate 98k. Call 9443322110
{d1}, 9:31 am - Gill Roadlines: Truck available PB 10 HX 4410 open body 25 ton at Ludhiana, kal se free, going towards Mumbai, Pune
{d1}, 10:05 am - Om Ceramics: Need truck Morbi to Hyderabad 24 ton tiles, open body, 14 Dec. 9998877766
{d1}, 10:40 am - Unknown: good morning sabko 🙏
{d1}, 11:12 am - Reddy Carriers: Empty container TS 08 UA 3321 20 ft at Hyderabad today, return Chennai or Bengaluru. 9000012345
{d1}, 11:50 am - Apex Auto: Urgent load Pune to Chennai 12 ton auto parts, 32ft MXL, today, budget 1.1 lakh, 9822033445
"""
    (folder / "incoming" / "whatsapp_group.txt").write_text(chat, encoding="utf-8")

    # ---- history: completed trips (for the price model) and past offers (for the accept model)
    trips, offers = [], []
    for _ in range(n_trips):
        o, d = rng.sample(HUBS, 2)
        t = rng.choice(TYPES)
        w = round(rng.uniform(*CAP[t]) * rng.uniform(0.6, 1.0), 1)
        when = ref - timedelta(days=rng.randint(5, 400))
        km, rate = _true_rate(o, d, t, w, when, rng)
        trips.append({"From": o.title(), "To": d.title(), "Vehicle Type": t, "Weight (MT)": w,
                      "Trip Date": when.strftime("%d/%m/%Y"), "Freight": round(km * rate, -2)})
        for _ in range(2):
            ratio = rng.uniform(0.8, 1.2)
            empty = rng.uniform(0, 350)
            pref = rng.random() < 0.4
            rating = rng.uniform(3, 5)
            gap = rng.randint(0, 3)
            terms = rng.choice([0, 0, 7, 15, 30])
            z = -0.2 + 7 * (ratio - 1) - 0.005 * empty + 1.1 * pref - 0.4 * gap - 0.03 * terms
            acc = int(rng.random() < 1 / (1 + np.exp(-z)))
            offers.append({"price_ratio": round(ratio, 3), "empty_km": round(empty), "matched_preference": int(pref),
                           "rating": round(rating, 1), "days_gap": gap, "payment_terms_days": terms,
                           "accepted": acc})
    pd.DataFrame(trips).to_csv(folder / "history" / "past_trips.csv", index=False)
    pd.DataFrame(offers).to_csv(folder / "history" / "past_offers.csv", index=False)
    return folder


class SimulatedOwner:
    """A truck owner with a private minimum price who bargains like a real one."""

    def __init__(self, fair_price: float, wants_this_route: bool, rng: random.Random):
        self.rng = rng
        floor_mult = rng.uniform(0.86, 1.10) - (0.05 if wants_this_route else 0)
        self.floor = round(fair_price * floor_mult, -2)
        self.anchor = round(self.floor * rng.uniform(1.10, 1.22), -2)
        self.turn = 0
        self.walks_away = rng.random() < 0.12

    def respond(self, offer: float) -> str:
        self.turn += 1
        if self.walks_away and self.turn >= 2:
            return self.rng.choice(["nahi bhai, gaadi busy hai", "No, not available"])
        if offer >= self.floor:
            return self.rng.choice(["ok chalega", "Done, confirm karo", "theek hai 👍", "ok"])
        ask = max(self.floor, self.anchor - (self.anchor - self.floor) * (self.turn - 1) / 2.5)
        ask = round(ask, -2)
        return self.rng.choice([f"{ask/1000:.0f}k lagega", f"₹{ask:,.0f} dedo bhai",
                                f"{ask:.0f} final", f"kam se kam {ask/1000:.0f} hazar"])
