"""Command line.

  python -m truckmatch.cli samples  data/             # write sample files in every format
  python -m truckmatch.cli ingest   data/incoming     # read a folder, report what was understood
  python -m truckmatch.cli train    data/history      # learn prices and acceptance from history
  python -m truckmatch.cli match    data/incoming     # best truck for every load
  python -m truckmatch.cli simulate data/             # full run: agents negotiate with simulated owners
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from datetime import date
from pathlib import Path

import pandas as pd

from . import models
from .agents import Coordinator
from .ingest import ingest_folder, read_table, _map_columns, normalise_truck_type
from .matcher import Matcher
from .simulate import make_samples, SimulatedOwner

MODEL_DIR = Path("artifacts")


def _load_models():
    """Load the trained models; if a file is missing or can't be read (e.g. it was saved with newer numpy /
    scikit-learn than installed, see requirements.txt), warn and use the untrained models, which fall back to
    the price formula and acceptance rules, instead of crashing the app."""
    pm, am = models.PriceModel(), models.AcceptModel()
    for name, default in (("price.pkl", pm), ("accept.pkl", am)):
        path = MODEL_DIR / name
        if not path.exists():
            continue
        try:
            loaded = models.load(path)
        except Exception as e:                                  # version mismatch, corrupt file
            print(f"WARNING: could not load {path} ({type(e).__name__}: {str(e)[:120]}). "
                  "Using formula pricing / rule-based acceptance. Install requirements.txt versions or retrain.")
            continue
        if name == "price.pkl":
            pm = loaded
        else:
            am = loaded
    return pm, am


def cmd_samples(a):
    make_samples(a.folder, date.today())
    print(f"Sample files written to {a.folder}/incoming and {a.folder}/history")


def cmd_ingest(a):
    loads, trucks, issues = ingest_folder(a.folder)
    print(f"Loads understood:  {len(loads)}")
    print(f"Trucks understood: {len(trucks)}")
    print(f"Rows needing attention: {len(issues)}")
    for i in issues:
        print("  -", json.dumps(i, ensure_ascii=False))
    out = Path(a.folder) / "_normalised"
    out.mkdir(exist_ok=True)
    pd.DataFrame([l.to_dict() for l in loads]).to_csv(out / "loads.csv", index=False)
    pd.DataFrame([t.to_dict() for t in trucks]).to_csv(out / "trucks.csv", index=False)
    pd.DataFrame(issues).to_csv(out / "issues.csv", index=False)
    print(f"Clean tables written to {out}")


def cmd_train(a):
    MODEL_DIR.mkdir(exist_ok=True)
    folder = Path(a.folder)
    trips_f = next((p for p in folder.iterdir() if "trip" in p.name.lower()), None)
    offers_f = next((p for p in folder.iterdir() if "offer" in p.name.lower()), None)
    if trips_f:
        df = read_table(trips_f)
        m = _map_columns(df, ["origin", "destination", "truck_type", "weight_tonnes", "pickup_date", "budget_inr"])
        df = df.rename(columns={m["origin"]: "origin", m["destination"]: "destination",
                                m["truck_type"]: "truck_type", m["weight_tonnes"]: "weight_tonnes",
                                m["pickup_date"]: "trip_date", m["budget_inr"]: "freight_inr"})
        df["truck_type"] = df["truck_type"].map(normalise_truck_type)
        df["origin"] = df["origin"].astype(str).str.lower()
        df["destination"] = df["destination"].astype(str).str.lower()
        pm = models.PriceModel()
        print("Price model:", pm.fit(df))
        models.save(pm, MODEL_DIR / "price.pkl")
    if offers_f:
        am = models.AcceptModel()
        print("Acceptance model:", am.fit(read_table(offers_f)))
        models.save(am, MODEL_DIR / "accept.pkl")


def cmd_match(a):
    loads, trucks, _ = ingest_folder(a.folder)
    matcher = Matcher(*_load_models())
    matches, unmatched = matcher.assign(loads, trucks)
    L = {l.load_id: l for l in loads}
    T = {t.truck_id: t for t in trucks}
    rows = []
    for m in matches:
        l, t = L[m.load_id], T[m.truck_id]
        rows.append({"shipper": l.shipper_name, "route": f"{l.origin.title()} → {l.destination.title()}",
                     "tonnes": l.weight_tonnes, "type": l.truck_type, "truck": t.vehicle_no, "owner": t.owner_name,
                     "truck_at": t.current_city.title(), "empty_km": m.empty_km, "trip_km": m.distance_km,
                     "fair_inr": m.fair_price_inr, "band_inr": f"{m.price_low_inr:,.0f}–{m.price_high_inr:,.0f}",
                     "accept_prob": m.accept_probability, "score": m.score, "why": "; ".join(m.reasons)})
    df = pd.DataFrame(rows)
    pd.set_option("display.width", 220, "display.max_columns", 20, "display.max_colwidth", 60)
    print(df.drop(columns=["why"]).to_string(index=False))
    print(f"\nMatched {len(matches)} of {len(loads)} loads. Unmatched: {len(unmatched)}")
    for lid in unmatched:
        l = L[lid]
        print(f"  - {l.shipper_name}: {l.origin.title()} → {l.destination.title()} {l.truck_type} {l.weight_tonnes}t")
    df.to_csv("match_plan.csv", index=False)


def cmd_simulate(a):
    rng = random.Random(a.seed)
    loads, trucks, issues = ingest_folder(Path(a.folder) / "incoming")
    co = Coordinator(Matcher(*_load_models()))
    co.add_trucks(trucks)
    owners: dict[str, SimulatedOwner] = {}
    transcript = []
    for load in loads:
        deal = co.post_load(load)
        for m in co.drain():
            transcript.append(("→ " + m.role, m.ref, m.text))
        if deal.state != "quoted":
            continue
        co.shipper_reply(load.load_id, "ok, go ahead")
        transcript.append(("← shipper", load.load_id, "ok, go ahead"))
        for _ in range(40):                       # message loop until the deal settles
            msgs = co.drain()
            if not msgs:
                break
            for m in msgs:
                transcript.append(("→ " + m.role, m.ref, m.text))
                if m.role == "carrier" and deal.state == "searching" and m.ref in deal.threads \
                        and deal.threads[m.ref].state == "open":
                    th = deal.threads[m.ref]
                    key = (load.load_id, m.ref)
                    if key not in owners:
                        owners[key] = SimulatedOwner(th.match.fair_price_inr,
                                                     load.destination in th.truck.preferred_destinations, rng)
                    # A simulated owner who reached a price confirms the read-back ("₹X pakka?").
                    reply = "haan pakka" if th.pending is not None else owners[key].respond(th.offer)
                    transcript.append(("← carrier", m.ref, reply))
                    co.carrier_reply(m.ref, reply)
                elif m.role == "shipper" and deal.state == "need_approval":
                    transcript.append(("← shipper", load.load_id, "ok book it"))
                    co.shipper_reply(load.load_id, "ok book it")

    # ---- report
    booked = [d for d in co.deals.values() if d.state == "booked"]
    print(f"Loads posted: {len(co.deals)}   Booked: {len(booked)}   "
          f"Other: {[(d.load.origin, d.load.destination, d.state) for d in co.deals.values() if d.state != 'booked']}")
    if booked:
        vs_fair = [d.price / d.band[1] for d in booked]
        rounds = [sum(1 for e in d.log if e.get('role') == 'carrier' and e['dir'] == 'in') for d in booked]
        print(f"Avg booked price vs model fair price: {sum(vs_fair)/len(vs_fair):.1%}")
        print(f"Avg owner replies per booking: {sum(rounds)/len(rounds):.1f}")
        print(f"Platform fee earned: ₹{sum(co._fee(d.price) for d in booked):,.0f}")
    Path("simulation_transcript.txt").write_text(
        "\n".join(f"{who:<11} [{ref}] {txt}" for who, ref, txt in transcript), encoding="utf-8")
    print("Full conversation log: simulation_transcript.txt")


def main(argv=None):
    p = argparse.ArgumentParser(prog="truckmatch")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name, fn in [("samples", cmd_samples), ("ingest", cmd_ingest), ("train", cmd_train),
                     ("match", cmd_match), ("simulate", cmd_simulate)]:
        sp = sub.add_parser(name)
        sp.add_argument("folder")
        sp.add_argument("--seed", type=int, default=3)
        sp.set_defaults(fn=fn)
    a = p.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
