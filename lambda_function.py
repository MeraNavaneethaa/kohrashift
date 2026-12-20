"""KohraShift Hub backend (AWS Lambda, Python 3.12).

One Lambda handles every route through a Lambda Function URL.

Routes
  GET  /                                                health check
  GET  /areas?city=Delhi&start=6&end=12&day=tomorrow&demo=1   risky areas first
  POST /assign       {city, area, rider, bonus, start, end, day, demo}
  GET  /assignment?id=...                               rider page data
  POST /respond      {id, answer: "accept" | "reject"}      accept starts the simulated ride
  POST /deliver      {id}                               rider marks an accepted order delivered
  GET  /assignments                                     manager sees answers + delivered counts
  POST /reset        {confirm: "RESET"}                 clears demo data (for recording a clean video)

DynamoDB table: name from env TABLE_NAME (default "kohrashift"), partition key "id" (String).

Two data sources:
  live  - real hourly forecast from Open-Meteo (free, no key)
  demo  - a SIMULATED foggy morning, so the demo always shows red areas.
          It is always labelled "simulated" in the app.
"""
import json
import math
import os
import time
import uuid
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal

IST = timezone(timedelta(hours=5, minutes=30))
TABLE_NAME = os.environ.get("TABLE_NAME", "kohrashift")

# ---------- SAMPLE DATA (we cannot connect to real delivery apps) ----------
AREAS = {
    "Delhi": [
        {"name": "Connaught Place", "lat": 28.63, "lon": 77.22, "orders": 14},
        {"name": "Dwarka", "lat": 28.59, "lon": 77.05, "orders": 22},
        {"name": "Rohini", "lat": 28.74, "lon": 77.12, "orders": 18},
        {"name": "Noida Sector 62", "lat": 28.62, "lon": 77.37, "orders": 11},
        {"name": "Saket", "lat": 28.52, "lon": 77.21, "orders": 9},
    ],
    "Hyderabad": [
        {"name": "Gachibowli", "lat": 17.44, "lon": 78.35, "orders": 20},
        {"name": "Madhapur", "lat": 17.45, "lon": 78.39, "orders": 25},
        {"name": "Kukatpally", "lat": 17.49, "lon": 78.40, "orders": 16},
        {"name": "Secunderabad", "lat": 17.44, "lon": 78.50, "orders": 12},
    ],
}
RIDERS = ["Ravi", "Imran", "Sai", "Vikram", "Anil", "Farhan"]

# ---------- INCOME PROTECTION (assumptions, change them freely) ----------
BASE_PER_ORDER = 40      # Rs paid per delivery (assumption)
ORDERS_PER_HOUR = 3      # normal deliveries per hour (assumption)
SLOWDOWN = {1: 0.15, 2: 0.30}   # fewer deliveries per hour: amber 15%, red 30% (assumption)

RIDE_SECONDS = 30        # length of the SIMULATED demo ride (the app shows it as simulated)

# ---------- SAFETY RULES (open and simple) ----------
GREEN, AMBER, RED = 0, 1, 2
NAMES = {GREEN: "green", AMBER: "amber", RED: "red"}


def score_hour(visibility_m, feels_c, pm25):
    """Return (level, reasons). The worst signal decides the colour."""
    level, reasons = GREEN, []
    if visibility_m is not None:
        if visibility_m < 200:          # IMD: dense / very dense fog
            level = max(level, RED)
            reasons.append(f"dense fog, visibility {int(visibility_m)} m")
        elif visibility_m < 1000:       # IMD: moderate / shallow fog
            level = max(level, AMBER)
            reasons.append(f"fog, visibility {int(visibility_m)} m")
    if pm25 is not None:
        if pm25 > 120:                  # CPCB PM2.5: very poor / severe
            level = max(level, RED)
            reasons.append(f"very bad air, PM2.5 {int(pm25)}")
        elif pm25 > 60:                 # CPCB PM2.5: moderate / poor
            level = max(level, AMBER)
            reasons.append(f"poor air, PM2.5 {int(pm25)}")
    if feels_c is not None:
        if feels_c < 4:
            level = max(level, RED)
            reasons.append(f"very cold, feels like {int(feels_c)}°C")
        elif feels_c < 8:
            level = max(level, AMBER)
            reasons.append(f"cold, feels like {int(feels_c)}°C")
    return level, reasons


def tips_for(reasons):
    text = " ".join(reasons)
    tips = []
    if "fog" in text:
        tips.append("Switch on your fog light and ride slowly")
    if "air" in text:
        tips.append("Wear a face mask")
    if "cold" in text:
        tips.append("Wear gloves and a warm jacket")
    return tips or ["Ride safe"]


def summarize(hours, start, end):
    """hours: list of {hour, vis, feels, pm25}. Returns area summary for the shift."""
    per_hour, worst, worst_reasons = [], GREEN, []
    for h in hours:
        if not (start <= h["hour"] < end):
            continue
        level, reasons = score_hour(h["vis"], h["feels"], h["pm25"])
        per_hour.append({"hour": h["hour"], "level": level})
        if level > worst:
            worst, worst_reasons = level, reasons
    risky_hours = sum(1 for p in per_hour if p["level"] > GREEN)
    return {"level": worst, "reasons": worst_reasons, "hours": per_hour,
            "risky_hours": risky_hours}


def income_plan(level, orders):
    """How much bonus keeps a rider's hourly income the same when fog slows him down."""
    if level == GREEN:
        return {"slowdown_pct": 0, "loss_per_hour": 0, "suggested_bonus": 0, "hub_cost": 0}
    f = SLOWDOWN[level]
    exact = BASE_PER_ORDER * f / (1 - f)          # extra pay per order to keep hourly income
    bonus = int(math.ceil(exact / 5.0) * 5)       # round up to the next Rs 5
    return {
        "slowdown_pct": int(round(f * 100)),
        "loss_per_hour": int(round(BASE_PER_ORDER * ORDERS_PER_HOUR * f)),
        "suggested_bonus": bonus,
        "hub_cost": bonus * orders,
    }


# ---------- DATA SOURCE 1: live weather (Open-Meteo, free, no key) ----------
def _get_json(url):
    with urllib.request.urlopen(url, timeout=8) as r:
        return json.loads(r.read())


def live_hours(area, date_str):
    q = f"latitude={area['lat']}&longitude={area['lon']}&timezone=Asia%2FKolkata&forecast_days=3"
    w = _get_json(f"https://api.open-meteo.com/v1/forecast?{q}&hourly=visibility,apparent_temperature")
    a = _get_json(f"https://air-quality-api.open-meteo.com/v1/air-quality?{q}&hourly=pm2_5")
    out = []
    for i, t in enumerate(w["hourly"]["time"]):
        if t.startswith(date_str):
            out.append({
                "hour": int(t[11:13]),
                "vis": w["hourly"]["visibility"][i],
                "feels": w["hourly"]["apparent_temperature"][i],
                "pm25": a["hourly"]["pm2_5"][i] if i < len(a["hourly"]["pm2_5"]) else None,
            })
    return out


# ---------- DATA SOURCE 2: simulated foggy morning (demo mode) ----------
# area name -> (strength 0-3, first foggy hour, last foggy hour + 1)
DEMO = {
    "Dwarka": (3, 5, 10), "Rohini": (2, 6, 9), "Noida Sector 62": (1, 7, 10),
    "Connaught Place": (1, 5, 9), "Saket": (0, 0, 0),
    "Madhapur": (1, 5, 8), "Gachibowli": (0, 0, 0), "Kukatpally": (0, 0, 0),
    "Secunderabad": (0, 0, 0),
}
PROFILE = {3: (90, 5, 150), 2: (160, 7, 110), 1: (700, 10, 75)}   # visibility m, feels C, PM2.5


def demo_hours(area, date_str):
    strength, fs, fe = DEMO.get(area["name"], (0, 0, 0))
    out = []
    for h in range(24):
        if strength and fs <= h < fe:
            vis, feels, pm = PROFILE[strength]
        elif strength and (h == fs - 1 or h == fe):
            vis, feels, pm = 900, 11, 70            # fog building up / clearing
        else:
            vis, feels, pm = 8000, 14, 35
        out.append({"hour": h, "vis": vis, "feels": feels, "pm25": pm})
    return out


def target_date(day):
    d = datetime.now(IST)
    if day != "today":
        d += timedelta(days=1)
    return d.strftime("%Y-%m-%d")


def build_areas(city, start, end, day, demo=False, only=None, fetcher=None, delivered=None):
    date_str = target_date(day)
    fetch = fetcher or (demo_hours if demo else live_hours)
    areas = [a for a in AREAS[city] if only is None or a["name"] == only]
    delivered = delivered or {}

    def one(area):
        try:
            s = summarize(fetch(area, date_str), start, end)
        except Exception as e:  # keep the demo alive if one call fails
            s = {"level": GREEN, "reasons": [], "hours": [], "risky_hours": 0, "error": str(e)}
        done = delivered.get(f"{city}|{area['name']}", 0)
        left = max(0, area["orders"] - done)
        s.update({"name": area["name"], "orders": left, "total_orders": area["orders"], "delivered": done})
        s["colour"] = NAMES[s["level"]]
        s["tips"] = tips_for(s["reasons"]) if s["level"] else []
        s.update(income_plan(s["level"], left))
        return s

    with ThreadPoolExecutor(max_workers=5) as ex:
        result = list(ex.map(one, areas))
    result.sort(key=lambda x: (-x["level"], -x["orders"]))  # risky first
    return {
        "city": city, "date": date_str, "start": start, "end": end,
        "areas": result, "riders": RIDERS,
        "source": "demo" if demo else "live",
        "failed": sum(1 for a in result if "error" in a),
        "updated": datetime.now(IST).strftime("%d %b %H:%M IST"),
        "assumptions": {"base_per_order": BASE_PER_ORDER, "orders_per_hour": ORDERS_PER_HOUR,
                        "slowdown_red_pct": 30, "slowdown_amber_pct": 15},
    }


# ---------- DATABASE (DynamoDB) ----------
_table = None


def table():
    global _table
    if _table is None:
        import boto3
        _table = boto3.resource("dynamodb").Table(TABLE_NAME)
    return _table


def today_start():
    d = datetime.now(IST).replace(hour=0, minute=0, second=0, microsecond=0)
    return int(d.timestamp())


def delivered_today(items):
    """Count orders completed today (IST), per 'City|Area'."""
    t0, out, total = today_start(), {}, 0
    for it in items:
        if it.get("status") == "completed" and int(it.get("completed_at", 0)) >= t0:
            k = f"{it.get('city')}|{it.get('area')}"
            out[k] = out.get(k, 0) + 1
            total += 1
    return out, total


def load_delivered():
    try:
        return delivered_today(table().scan().get("Items", []))
    except Exception:       # never let the database break the weather view
        return {}, 0


def make_assignment(body, areas_data):
    area = next(a for a in areas_data["areas"] if a["name"] == body["area"])
    n = int(time.time()) % 9000 + 1000
    km = 2 + n % 5
    return {
        "id": uuid.uuid4().hex[:8],
        "city": body["city"], "area": area["name"], "rider": body["rider"],
        "bonus": int(body.get("bonus", 0)),
        "level": area["level"], "colour": area["colour"],
        "reasons": area["reasons"], "tips": area["tips"],
        "hours": area["hours"],
        "order": f"Order #{n}: pickup in {area['name']}, about {km} km drop",
        "km": km, "trip_min": km * 2 + 2,
        "status": "pending", "created": int(time.time()),
        "demo": bool(areas_data["source"] == "demo"),
    }


# ---------- HTTP HANDLER ----------
CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Headers": "Content-Type",
    "Access-Control-Allow-Methods": "GET,POST,OPTIONS",
}


def _enc(o):
    if isinstance(o, Decimal):
        return int(o)
    raise TypeError


def reply(code, data):
    return {"statusCode": code, "headers": {**CORS, "Content-Type": "application/json"},
            "body": json.dumps(data, default=_enc)}


def _flag(v):
    return str(v).lower() in ("1", "true", "yes", "on")


def _err_code(e):
    return getattr(e, "response", {}).get("Error", {}).get("Code")


SLIM = ("id", "city", "area", "rider", "bonus", "status", "colour", "created",
        "accepted_at", "completed_at", "km", "trip_min", "demo")


def lambda_handler(event, context=None):
    http = event.get("requestContext", {}).get("http", {})
    method = http.get("method", event.get("httpMethod", "GET"))
    path = event.get("rawPath", event.get("path", "/")).rstrip("/") or "/"
    q = event.get("queryStringParameters") or {}
    if method == "OPTIONS":
        return reply(200, {})
    try:
        body = json.loads(event["body"]) if event.get("body") else {}

        if method == "GET" and path == "/":
            return reply(200, {"ok": True, "service": "KohraShift Hub API"})

        if method == "GET" and path.endswith("/areas"):
            city = q.get("city", "Delhi")
            if city not in AREAS:
                return reply(400, {"error": "unknown city"})
            delivered, completed = load_delivered()
            data = build_areas(city, int(q.get("start", 6)), int(q.get("end", 12)),
                               q.get("day", "tomorrow"), demo=_flag(q.get("demo", "0")),
                               delivered=delivered)
            data["completed_today"] = completed
            return reply(200, data)

        if method == "POST" and path.endswith("/assign"):
            data = build_areas(body["city"], int(body.get("start", 6)), int(body.get("end", 12)),
                               body.get("day", "tomorrow"), demo=_flag(body.get("demo", False)),
                               only=body["area"])
            item = make_assignment(body, data)
            table().put_item(Item=item)
            return reply(200, item)

        if method == "GET" and path.endswith("/assignment"):
            item = table().get_item(Key={"id": q.get("id", "")}).get("Item")
            if not item:
                return reply(404, {"error": "not found"})
            if item.get("demo"):
                now_level = item["level"]
                item["now_note"] = "Demo: showing the riskiest hour of the shift"
            else:
                hour_now = datetime.now(IST).hour
                now_level = next((h["level"] for h in item["hours"] if h["hour"] == hour_now),
                                 item["level"])
                item["now_note"] = ""
            item["now_colour"] = NAMES[int(now_level)]
            item.setdefault("km", 4)
            item.setdefault("trip_min", 8)
            if item.get("status") in ("accepted", "completed"):
                item.setdefault("accepted_at", item.get("created"))
            item["server_now"] = int(time.time())
            item["ride_seconds"] = RIDE_SECONDS
            return reply(200, item)

        if method == "POST" and path.endswith("/respond"):
            if body.get("answer") not in ("accept", "reject"):
                return reply(400, {"error": "answer must be accept or reject"})
            accept = body["answer"] == "accept"
            names = {"#s": "status"}
            vals = {":s": "accepted" if accept else "rejected", ":p": "pending"}
            expr = "SET #s = :s"
            if accept:
                expr += ", accepted_at = :t"
                vals[":t"] = int(time.time())
            try:
                table().update_item(Key={"id": body["id"]}, UpdateExpression=expr,
                                    ConditionExpression="#s = :p",
                                    ExpressionAttributeNames=names, ExpressionAttributeValues=vals)
            except Exception as e:
                if _err_code(e) == "ConditionalCheckFailedException":
                    return reply(409, {"error": "this order was already answered"})
                raise
            return reply(200, {"id": body["id"], "status": vals[":s"]})

        if method == "POST" and path.endswith("/deliver"):
            try:
                table().update_item(Key={"id": body["id"]},
                                    UpdateExpression="SET #s = :s, completed_at = :t",
                                    ConditionExpression="#s = :a",
                                    ExpressionAttributeNames={"#s": "status"},
                                    ExpressionAttributeValues={":s": "completed", ":a": "accepted",
                                                               ":t": int(time.time())})
            except Exception as e:
                if _err_code(e) == "ConditionalCheckFailedException":
                    return reply(409, {"error": "only an accepted order can be marked delivered"})
                raise
            return reply(200, {"id": body["id"], "status": "completed"})

        if method == "GET" and path.endswith("/assignments"):
            items = table().scan().get("Items", [])
            items.sort(key=lambda x: -int(x["created"]))
            delivered, completed = delivered_today(items)
            slim = [{k: it[k] for k in SLIM if k in it} for it in items]
            return reply(200, {"assignments": slim, "delivered": delivered,
                               "completed_today": completed, "server_now": int(time.time()),
                               "ride_seconds": RIDE_SECONDS})

        if method == "POST" and path.endswith("/reset"):
            if body.get("confirm") != "RESET":
                return reply(400, {"error": "send {\"confirm\": \"RESET\"} to clear demo data"})
            items = table().scan().get("Items", [])
            for it in items:
                table().delete_item(Key={"id": it["id"]})
            return reply(200, {"deleted": len(items)})

        return reply(404, {"error": "no such route"})
    except Exception as e:
        return reply(500, {"error": str(e)})
