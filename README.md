# TruckMatch: direct load-to-truck matching, without brokers

The engine talks to two sides:

- **Factories and their logistics partners**, who have loads to move.
- **Truck owners and small fleets**, who have trucks to fill.

It matches them, sets a fair price from data, and runs the negotiation over WhatsApp
or any other channel. It charges a flat fee that both sides can see, in place of the
broker's hidden margin.

```
 Data in any format ──► Ingest ──► Matcher (filters + ML scoring + global assignment)
 (CSV, Excel, JSON,       │                │
  WhatsApp, SMS)          ▼                ▼
                     Clean records    Price model (fair band)  +  Acceptance model
                                           │
                       ┌───────────────────┴───────────────────┐
                       ▼                                       ▼
                 Shipper agent  ◄──── Coordinator ────►  Carrier agents (3 owners at a time)
                 quote, ceiling,      (holds state,       offer, counter, final,
                 booking report        decides)           confirm / release
                       │                                       │
                       └──── WhatsApp / SMS / IVR / app ◄──────┘
```

## Quick start

```bash
pip install -r requirements.txt

python -m truckmatch.cli samples  data            # sample files in every format
python -m truckmatch.cli ingest   data/incoming   # what was understood, what needs fixing
python -m truckmatch.cli train    data/history    # learn prices and acceptance from history
python -m truckmatch.cli match    data/incoming   # best truck for each load -> match_plan.csv
python -m truckmatch.cli simulate data            # agents negotiate with simulated owners
python -m pytest -q tests

python -m uvicorn truckmatch.api:app --reload
# HTTP + WhatsApp webhook
```

To use your own data, put your files in a folder and run `ingest` on it. It prints
every row it could not understand and the reason. Column names do not need to match
exactly: `Loading Point`, `From` and `Source` all map to origin. To add more header
names, extend `FIELD_ALIASES` in `ingest.py`.

## Modules

| File | Job |
|---|---|
| `schemas.py` | `Load`, `Truck` and `Match` records |
| `ingest.py` | Reads CSV, TSV, XLSX (all sheets), JSON/JSONL and WhatsApp exports. Handles loose column names, Indian date styles, kg or tonnes, "1.1 lakh", Hinglish |
| `geo.py` | City aliases (Bhiwandi → Mumbai, BLR → Bengaluru) and road-distance estimates |
| `models.py` | **PriceModel**: quantile gradient boosting that gives a low, fair and high band. **AcceptModel**: the chance that an owner says yes. Both use rules until history is loaded |
| `matcher.py` | Hard filters (body type, capacity, empty km, dates), then a score, then the Hungarian algorithm for a one-to-one plan |
| `agents.py` | The coordinator, the shipper side and the carrier side. Negotiation is bounded by the shipper's approved ceiling |
| `llm.py` | Language layer. Claude reads free text and polishes the wording. The **price is never decided by the LLM** |
| `api.py` | FastAPI service, file upload, WhatsApp Cloud API webhook |
| `simulate.py` | Synthetic data and simulated bargaining owners, for testing |

## Data that will improve the models most

1. **Past trips**: origin, destination, truck type, weight, date, freight paid. This trains the price model; 50 trips is the minimum and 2,000 or more is good.
2. **Past offers and outcomes**: what was offered, and whether the owner accepted. This trains the acceptance model. It can be collected from the system's own logs once it is live.
3. **Truck master**: vehicle number, owner, phone, body type, capacity, usual routes, RC and KYC status.
4. **Live availability**: WhatsApp group exports, fleet lists, GPS pings if available.
5. **Lane-level costs**: diesel price, tolls (FASTag statements), loading and unloading detention.

## Settings to tune

- `matcher.py`: `MAX_EMPTY_KM`, `WEIGHTS`, `COMPATIBLE`
- `agents.py`: `PLATFORM_FEE_PCT`, `PARALLEL_OFFERS`, `MAX_ROUNDS`
- `models.py`: `BASE_RATE_PER_KM` holds cold-start **placeholders**. Replace them with your own lane rates, or train on your history.

## Before going live

- Use WhatsApp Business **approved message templates** for the first message to an owner (Meta requires this outside the 24-hour window).
- Replace the in-memory state with Postgres, and the geo table with a routing API (OSRM, Google or MapmyIndia).
- Add owner KYC (RC, PAN, bank account verification via Vahan/Sarathi-linked APIs), e-way bill and POD capture, and an escrow or payment link for the advance.
- Keep a person in the loop for the first few hundred bookings. Let the system propose, and let a person approve.
