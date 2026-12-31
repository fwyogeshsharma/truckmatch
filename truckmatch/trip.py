"""A confirmed booking's trip: where it goes, how long it is, when the RR agent phones the driver, and where he is now.

    schedule     the route from the loading point to the unloading point (road distance and time), and the check-in time:
                 7 hours after the loading time (9:00 am on the pickup date); a trip under 5 hours: 12 hours after the booking
    locate       the village or highway the driver names on the call -> its latitude and longitude, chosen among the places
                 of that name the one nearest the route, and how far along the route he is
    map_html     the page that draws the road from start to end, the driver's place, and the road still to go

Places and roads come from OpenStreetMap (Nominatim for places, OSRM for roads): free, no account. Only place names are sent.
If a service is down, the answer says so (never a made-up place); distances fall back to the built-in estimate.
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
from datetime import date, datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

import httpx

from . import geo

log = logging.getLogger("truckmatch.trip")

IST = ZoneInfo("Asia/Kolkata")
LOADING_TIME = dtime(9, 0)                  # the load has a pickup date only: loading is taken as 9:00 am
CHECKIN_AFTER_LOADING_H = 7                 # the first check-in call: 7 hours after loading
SHORT_TRIP_H = 5                            # a trip under this many hours ...
SHORT_TRIP_AFTER_BOOKING_H = 12             # ... is called this many hours after it was booked
TRUCK_KPH = float(os.environ.get("TRUCK_AVG_KPH", 40))     # a loaded truck's average speed while it is moving
# A truck does not drive round the clock: about 10 hours a day (~400 km), then the driver rests. Indian trucks cover about
# 250-300 km per calendar day (KPMG 2026, IIM-A); drivers report up to ~417 km (SaveLIFE 2020). See
# docs/truck-availability-research.md. Below one day's driving, the time is simply km / speed.
DRIVE_H_PER_DAY = float(os.environ.get("TRUCK_DRIVE_HOURS_PER_DAY", 10))        # central guess: ~400 km a day
DRIVE_H_FAST, DRIVE_H_SLOW = 11.25, 7.5                     # ~450 km a day (earliest) / ~300 km a day (latest), at 40 km/h
UA = {"User-Agent": "TruckMatch/1.0 (freight check-in)"}
NOMINATIM = os.environ.get("NOMINATIM_URL", "https://nominatim.openstreetmap.org")
OSRM = os.environ.get("OSRM_URL", "https://router.project-osrm.org")
FAR_KM = 60                                 # a place this far from the road is "off the route"


# ------------------------------------------------------------------ the network (one place, so tests can replace it)
def fetch(url: str, params: dict | None = None, timeout: float = 12.0):
    try:
        r = httpx.get(url, params=params, headers=UA, timeout=timeout)
        r.raise_for_status()
        return r.json()
    except (httpx.HTTPError, ValueError) as e:
        log.warning("map service failed: %s %s", url.split("/")[2], type(e).__name__)
        return None


# ------------------------------------------------------------------ geometry
def haversine(a, b) -> float:
    (la1, lo1), (la2, lo2) = a, b
    p1, p2 = math.radians(la1), math.radians(la2)
    h = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lo2 - lo1) / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(h))


def snap(points: list, pos) -> dict:
    """Where `pos` is on the road `points` [(lat, lon) ...]: its nearest point on the road, how far off the road it is, and
    how far along the road (from the start) that point is. All in km."""
    best = None
    done = 0.0
    k = math.cos(math.radians(pos[0]))                      # longitude shrinks with latitude: a flat map near `pos`
    for a, b in zip(points, points[1:]):
        seg = haversine(a, b)
        ax, ay, bx, by = a[1] * k, a[0], b[1] * k, b[0]
        dx, dy = bx - ax, by - ay
        t = 0.0 if dx == dy == 0 else max(0.0, min(1.0, ((pos[1] * k - ax) * dx + (pos[0] - ay) * dy) / (dx * dx + dy * dy)))
        p = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
        off = haversine(pos, p)
        if best is None or off < best["off_km"]:
            best = {"point": p, "off_km": off, "along_km": done + seg * t}
        done += seg
    best = best or {"point": points[0], "off_km": haversine(points[0], pos), "along_km": 0.0}
    best["total_km"] = done
    return best


def _length(points: list) -> float:
    return sum(haversine(a, b) for a, b in zip(points, points[1:]))


# ------------------------------------------------------------------ places and roads
_CITY_CACHE: dict[str, tuple[float, float] | None] = {}


def city_latlon(name: str) -> tuple[float, float] | None:
    """The exact place of a trip's start or end. A freight hub named exactly (Pune, Chennai) comes from the built-in table;
    any other town is looked up in OpenStreetMap (India): the matching table also files Sandila, Hardoi and Unnao under
    "lucknow", which is right for finding trucks but not for a map pin. If the map service is down, the hub it is filed under."""
    key = re.sub(r"\s+", " ", re.sub(r"[^a-z ]", " ", re.sub(r"\(.*?\)", "", str(name or "")).lower())).strip()
    if key in geo.CITIES:
        return geo.CITIES[key]
    if key in _CITY_CACHE and _CITY_CACHE[key]:
        return _CITY_CACHE[key]
    base = {"q": name, "format": "jsonv2", "limit": 1, "countrycodes": "in"}
    data = fetch(f"{NOMINATIM}/search", {**base, "featureType": "settlement"})       # the town or village itself, not its district
    if data == []:
        data = fetch(f"{NOMINATIM}/search", base)
    if data:
        _CITY_CACHE[key] = (float(data[0]["lat"]), float(data[0]["lon"]))
        return _CITY_CACHE[key]
    return geo.CITIES.get(geo.ALIASES.get(key, key))        # the hub it is filed under; None if there is none


def road(a, b) -> dict | None:
    """The driving road a -> b: {"km", "points": [(lat, lon)...]} from OSRM, or None if the service is down."""
    data = fetch(f"{OSRM}/route/v1/driving/{a[1]},{a[0]};{b[1]},{b[0]}", {"overview": "full", "geometries": "geojson"}, timeout=20)
    try:
        r = data["routes"][0]
        return {"km": r["distance"] / 1000.0, "points": [(lat, lon) for lon, lat in r["geometry"]["coordinates"]]}
    except (TypeError, KeyError, IndexError):
        return None


def truck_hours(km: float, drive_h_per_day: float | None = None) -> float:
    """Hours from leaving to arriving: driving at TRUCK_KPH, about DRIVE_H_PER_DAY hours a day, the rest of each day resting.
    200 km -> 5 h; 400 km -> 10 h; 800 km -> 34 h (two days' driving, one night's rest); 1400 km -> about 3 days."""
    per_day = drive_h_per_day or DRIVE_H_PER_DAY
    drive = max(km, 0.0) / TRUCK_KPH
    rests = max(math.ceil(drive / per_day - 1e-9) - 1, 0)    # nights stopped between the days of driving
    return drive + rests * (24 - per_day)


def truck_hours_window(km: float) -> tuple[float, float, float]:
    """(earliest, likely, latest) hours for the trip: ~450 / ~400 / ~300 km a day of driving."""
    return truck_hours(km, DRIVE_H_FAST), truck_hours(km), truck_hours(km, DRIVE_H_SLOW)


def trip_route(origin: str, destination: str) -> dict:
    """The trip's road: {"from", "to", "a", "b", "km", "hours", "points", "source"}. source: "road" (OSRM) or "estimate"."""
    a, b = city_latlon(origin), city_latlon(destination)
    if not a or not b:
        raise ValueError(f"place not found: {origin if not a else destination}")
    r = road(a, b)
    if r:
        km, pts, src = r["km"], r["points"], "road"
    else:
        km, pts, src = (geo.road_km(origin, destination) or haversine(a, b) * geo.ROAD_FACTOR), [a, b], "estimate"
    early, likely, late = truck_hours_window(km)
    return {"from": origin.title(), "to": destination.title(), "a": a, "b": b, "km": round(km, 1),
            "hours": round(likely, 1), "hours_early": round(early, 1), "hours_late": round(late, 1),
            "points": _thin(pts), "source": src}


def duration_words(hours: float) -> str:
    """"about 7 hours" / "about 1.5 days" (a trip of a day or more is told in days)."""
    if hours < 24:
        return f"about {hours:.0f} hours"
    days = round(hours / 24 * 2) / 2
    return f"about {days:g} day" + ("" if days == 1 else "s")


def _thin(points: list, limit: int = 600) -> list:
    """Keep a long road light (it is stored and drawn): at most `limit` points, the ends always kept."""
    if len(points) <= limit:
        return [list(p) for p in points]
    step = len(points) / limit
    out = [points[int(i * step)] for i in range(limit)] + [points[-1]]
    return [list(p) for p in out]


# ------------------------------------------------------------------ when to phone
def loading_at(pickup: date) -> datetime:
    return datetime.combine(pickup, LOADING_TIME, tzinfo=IST)


def checkin_at(booked_at: datetime, pickup: date, trip_hours: float) -> datetime:
    """Loading + 7 hours; a trip under 5 hours (by truck): 12 hours after the booking."""
    if booked_at.tzinfo is None:
        booked_at = booked_at.replace(tzinfo=timezone.utc)
    if trip_hours < SHORT_TRIP_H:
        return booked_at + timedelta(hours=SHORT_TRIP_AFTER_BOOKING_H)
    return loading_at(pickup) + timedelta(hours=CHECKIN_AFTER_LOADING_H)


# ------------------------------------------------------------------ what the driver said
_FILL = re.compile(
    r"\b(?:main|mai|me|mein|abhi|ab|hoon|hun|hu|hai|hain|ho|hum|hm|ji|haan|han|sir|sahab|bhai|ke|ki|ka|ko|se|pe|par|paas|pas|"
    r"aaspaas|najdeek|nazdik|pahunch|pahuch|pahunche|raha|rahe|rahi|chal|chala|chalu|aa|aaya|aaye|nikla|nikal|gaya|gaye|"
    r"thoda|aage|peeche|pichhe|bas|wahan|yahan|abhi|currently|near|at|in|on|the|i|am|is|crossing|reached|reaching|"
    r"cross|kar|rha|rhe|raha|hoga|hogi|wala|wali)\b|"
    r"(?:मैं|में|मे|अभी|अब|हूँ|हूं|हु|है|हैं|हो|हम|जी|हाँ|हां|सर|साहब|भाई|के|की|का|को|से|पे|पर|पास|आसपास|नज़दीक|नजदीक|"
    r"पहुँच|पहुंच|पहुँचा|पहुंचा|पहुँचे|पहुंचे|रहा|रहे|रही|चल|चला|चलू|आ|आया|आए|निकला|निकल|गया|गए|थोड़ा|थोड़ी|आगे|पीछे|"
    r"बस|वहाँ|वहां|यहाँ|यहां|क्रॉस|कर|रहा|वाला|वाली|हूँगा)(?=\s|$)", re.I)


def clean_place(text: str) -> str:
    """The place name inside what the driver said: "मैं अभी सोराओं के पास हूँ" -> "सोराओं"; "I am near Kanpur" -> "Kanpur".
    "" when nothing is left (a plain yes, a question)."""
    t = re.sub(r"[।.,!?;:\"“”'‘’()]", " ", text or "")
    t = _FILL.sub(" ", t)
    t = re.sub(r"\s+", " ", t).strip()
    if re.search(r"(?:नहीं|नही|पता|मालूम|nahi|nahin|pata|malum|maloom|don.?t know|not sure)", t, re.I):
        return ""                                            # "पता नहीं", "nahi pata": he does not know, or says no: not a place
    if re.fullmatch(r"(?:क्या|kya|kaun|kaunsa|कौन|कौनसा|कहाँ|कहां|kahan|nahi|nahin|नहीं|नही|ok|okay|ठीक|theek|thik|hello|हैलो|हेलो)?", t, re.I):
        return ""
    return t


def locate(place: str, route: dict) -> dict:
    """The driver's place on the map. Looks the name up in OpenStreetMap (India), takes the match nearest the route and says
    how far along the road he is. Returns {"found": False, "why"} if the service is down or the name is not found."""
    place = (place or "").strip()
    if not place:
        return {"found": False, "why": "no place said"}
    a, b = route["a"], route["b"]
    pad = 1.5                                                 # a box around the trip: matches inside it come first
    box = f"{min(a[1], b[1]) - pad},{max(a[0], b[0]) + pad},{max(a[1], b[1]) + pad},{min(a[0], b[0]) - pad}"
    def search(q: str):
        return fetch(f"{NOMINATIM}/search", {"q": q, "format": "jsonv2", "limit": 8, "countrycodes": "in", "viewbox": box,
                                             "addressdetails": 0})
    data = search(place)
    bare = re.sub(r"\b(?:toll|plaza|naka|dhaba|highway|hwy|chowk|crossing|bypass|petrol|pump)\b|टोल|प्लाज़ा|नाका|ढाबा|हाईवे|हाइवे|चौक|"
                  r"क्रॉसिंग|बाईपास|पेट्रोल|पंप", " ", place, flags=re.I)
    bare = re.sub(r"\s+", " ", bare).strip()
    if data == [] and bare and bare != place:                 # "Unnao toll plaza" is not on the map by that name: "Unnao" is
        data = search(bare)
    if data is None:
        return {"found": False, "why": "the map service did not answer", "place": place}
    best = None
    for d in data:
        try:
            pos = (float(d["lat"]), float(d["lon"]))
        except (KeyError, ValueError):
            continue
        s = snap([tuple(p) for p in route["points"]], pos)
        if best is None or s["off_km"] < best["off_km"]:
            best = {**s, "pos": pos, "name": d.get("display_name", place), "kind": d.get("type", ""), "matches": len(data)}
    if not best:
        return {"found": False, "why": "no such place on the map", "place": place}
    total = best["total_km"] or route["km"]
    return {"found": True, "place": place, "name": best["name"], "lat": round(best["pos"][0], 5), "lon": round(best["pos"][1], 5),
            "off_route_km": round(best["off_km"], 1), "along_km": round(best["along_km"], 1),
            "left_km": round(max(total - best["along_km"], 0), 1), "total_km": round(total, 1),
            "on_route": best["off_km"] <= FAR_KM, "matches": best["matches"]}


def remaining_road(here: dict, route: dict) -> list:
    """The road from the driver's place to the unloading point: OSRM from where he is; else what is left of the planned road."""
    r = road((here["lat"], here["lon"]), tuple(route["b"]))
    if r:
        return _thin(r["points"], 400)
    s = snap([tuple(p) for p in route["points"]], (here["lat"], here["lon"]))
    pts, done = [s["point"]], 0.0
    for a, b in zip(route["points"], route["points"][1:]):
        done += haversine(a, b)
        if done > s["along_km"]:
            pts.append(tuple(b))
    return [list(p) for p in pts]


def summary_line(route: dict, here: dict) -> str:
    if not here.get("found"):
        return f"Could not place '{here.get('place', '')}' on the map ({here.get('why', 'not found')})."
    near = "" if here["on_route"] else f" It is {here['off_route_km']:.0f} km away from the road {route['from']} → {route['to']}: please check it."
    return (f"The driver says '{here['place']}': {here['name']} ({here['lat']}, {here['lon']}). About {here['along_km']:.0f} km done, "
            f"{here['left_km']:.0f} km left of {here['total_km']:.0f} km.{near}")


# ------------------------------------------------------------------ the map page
def map_html(route: dict, here: dict | None, remaining: list | None, title: str) -> str:
    data = {"route": route["points"], "a": route["a"], "b": route["b"], "from": route["from"], "to": route["to"],
            "here": ({"lat": here["lat"], "lon": here["lon"], "name": here["name"], "place": here["place"]}
                     if here and here.get("found") else None), "remaining": remaining or []}
    blob = json.dumps(data, ensure_ascii=False).replace("</", "<\\/")
    return f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title>
<link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css">
<style>html,body,#m{{height:100%;margin:0}}.k{{position:absolute;z-index:1000;left:8px;bottom:8px;background:#fff;padding:6px 9px;
border-radius:6px;font:12px/1.5 system-ui;box-shadow:0 1px 4px #0005}}.k i{{display:inline-block;width:22px;height:0;vertical-align:middle;margin-right:5px}}</style>
</head><body><div id="m"></div><div class="k"><b>{title}</b><br>
<i style="border-top:4px solid #1d4ed8"></i>Road {route['from']} → {route['to']}<br>
<i style="border-top:4px dashed #16a34a"></i>Road still to go from the driver<br>&#9679; Driver's place</div>
<script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
<script>
const D={blob};
const map=L.map('m');L.tileLayer('https://tile.openstreetmap.org/{{z}}/{{x}}/{{y}}.png',{{maxZoom:18,attribution:'© OpenStreetMap'}}).addTo(map);
const road=L.polyline(D.route,{{color:'#1d4ed8',weight:5,opacity:.85}}).addTo(map);
L.marker(D.a).addTo(map).bindTooltip('Start: '+D.from,{{permanent:true,direction:'top'}});
L.marker(D.b).addTo(map).bindTooltip('End: '+D.to,{{permanent:true,direction:'top'}});
let box=road.getBounds();
if(D.remaining.length){{box=box.extend(L.polyline(D.remaining,{{color:'#16a34a',weight:5,dashArray:'8 8'}}).addTo(map).getBounds());}}
if(D.here){{L.circleMarker([D.here.lat,D.here.lon],{{radius:9,color:'#fff',weight:2,fillColor:'#dc2626',fillOpacity:1}}).addTo(map)
 .bindTooltip('Driver: '+D.here.place,{{permanent:true,direction:'right'}});box=box.extend([[D.here.lat,D.here.lon]]);}}
map.fitBounds(box.pad(.15));
</script></body></html>"""
