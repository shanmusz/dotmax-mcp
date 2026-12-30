#!/usr/bin/env python3
"""Seed and reconcile Emma's portfolio through the DOTMAX MCP gateway."""
import argparse
import base64
from collections import Counter
from dataclasses import dataclass
from datetime import date, timedelta
import json
import os
from pathlib import Path
import re
import string
import subprocess
import sys
from urllib.parse import urlsplit, urlunsplit

ANCHOR = date(2026, 12, 30)
MEDICATION = "Tirzepatide (Zepbound)"
PROFILE = {"heightCm": 162.56, "weightKg": 62}
GOALS = {"WATER_ML": 1800, "PROTEIN_G": 90, "WEIGHT_KG": 60}
INDICATORS = {"UUNCr": ("uuncr", "ratio"), "KET": ("ket", "ketones"), "HI": ("hi", None)}
SOURCE = "MCP_AGENT"
URINE_SOURCES = [SOURCE, "USER_MANUAL"]
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
COLORS = {"straw": "#F1E2A2", "amber": "#C18A30"}
READS = {
    "health.profile.get", "health.goals.get", "health.urine.snapshot",
    "health.urine.trends", "indicators.manual.list", "weight.records.list",
    "diet.records.list", "water.records.list", "medication.logs.list",
    "medication.logs.summary", "medication.plans.list", "diet.foods.search",
}
WRITES = {"health.profile.update", "health.goals.upsert", "medication.plans.create",
          "diet.foods.custom.create", "media.upload"}
RECORD_TOOLS = {
    "dose": ("medication.logs.create", "medication.logs.list"),
    "indicators": ("indicators.manual.create", "indicators.manual.list"),
    "journey": ("weight.records.create", "weight.records.list"),
    "diet": ("diet.records.create", "diet.records.list"),
    "water": ("water.records.create", "water.records.list"),
}
BASELINE = {"dose": 9, "indicators": 168, "journey": 60, "diet": 237, "water": 298,
            "foods": 26, "mealPhotos": 26, "journeyPhotos": 49}


class SeedError(RuntimeError):
    pass


@dataclass
class Seed:
    start: date
    end: date
    shift_days: int
    records: dict
    foods: dict
    meal_photos: dict
    journey_photos: dict

    def summary(self):
        counts = {kind: len(rows) for kind, rows in self.records.items()}
        counts.update(foods=len(self.foods), mealPhotos=len(self.meal_photos),
                      journeyPhotos=len(self.journey_photos))
        return {"startDate": str(self.start), "endDate": str(self.end),
                "shiftDays": self.shift_days, "counts": counts}

    def medication_plan(self):
        return {"clientRecordId": "emma-plan", "medicationName": MEDICATION,
                "medicationCategory": "GLP1", "startDate": str(self.start), "doseAmount": 5,
                "doseUnit": "MG", "route": "SUBCUTANEOUS", "frequencyType": "WEEKLY"}

    def goal_requests(self):
        return [{"goalType": goal, "targetValue": value, "effectiveFrom": str(self.start)}
                for goal, value in GOALS.items()]


def record(prefix, day, time, index=None, **fields):
    key = f"ces-{prefix}-{day}"
    if index is not None:
        key += f"-{index}"
    return {"clientRecordId": key, "localDate": str(day),
            "recordTime": f"{day}T{time}:00", **fields}


def water_servings(day_number, total, weekend):
    # Reproduce the portfolio's daily split, including its partial final day.
    if day_number == 60:
        return [("06:45", 200), ("08:05", 300), ("09:50", 250)]
    remaining = total - 150
    quarter = remaining // 4
    afternoon = (remaining * 3 + 5) // 10
    return [("08:00" if weekend else "06:45", 150),
            ("09:15" if weekend else "08:00", quarter),
            ("12:30", quarter), ("15:30", afternoon),
            ("18:45", remaining - 2 * quarter - afternoon)]


def validate_image(path):
    with path.open("rb") as image:
        if image.read(3) != b"\xff\xd8\xff" or path.stat().st_size > 5 * 1024 * 1024:
            raise SeedError(f"Invalid JPEG or image exceeds 5 MiB: {path.name}")
    return path


def build_seed(portfolio, anchor):
    data = json.loads((portfolio / "emma.json").read_text(encoding="utf-8"))
    daily = data["daily"]
    original_days = [date.fromisoformat(row["date"]) for row in daily]
    if original_days != [date(2026, 11, 8) + timedelta(days=i) for i in range(60)]:
        raise SeedError("Emma's source must contain the 60 consecutive portfolio dates")
    shift = anchor - original_days[-1]
    if shift.days % 7:
        raise SeedError("Anchor must preserve the portfolio weekdays")
    seed = Seed(original_days[0] + shift, anchor, shift.days,
                {kind: [] for kind in RECORD_TOOLS}, {}, {}, {})
    used_codes = set("".join(row["mealCodes"] for row in daily))
    if set(data["meals"]) != set(string.ascii_uppercase) or used_codes != set(data["meals"]):
        raise SeedError("The portfolio must define meals A–Z")
    for code in string.ascii_uppercase:
        meal = data["meals"][code]
        protein, carbs, fat = meal["macros"]
        seed.foods[code] = {"name": meal["name"], "basisType": "PER_SERVING",
                            "servingName": "serving", "categoryCode": "DISHES",
                            "caloriesKcal": meal["calories"], "proteinG": protein,
                            "carbsG": carbs, "fatG": fat, "sourceNote": meal["serving"]}
        seed.meal_photos[code] = validate_image(portfolio / "meals" / f"{code}.jpg")
    for dose in data["doses"]:
        day = date.fromisoformat(dose["date"]) + shift
        if day.weekday() != 6 or not seed.start <= day <= seed.end:
            raise SeedError("Emma's dose dates must be Sundays inside the import range")
        seed.records["dose"].append(record(
            "dose", day, dose["time"], actualDoseAmount=dose["amount"],
            actualDoseUnit="MG", status="TAKEN", route="SUBCUTANEOUS"))
    for row, original in zip(daily, original_days):
        day = original + shift
        weekend = day.weekday() >= 5
        measurement = record("journey", day, "08:15" if weekend else "07:00",
                             weightKg=row["weightKg"])
        if photo := row["photo"]:
            path = portfolio / "photos" / f"{original}.jpg"
            if photo["date"] != str(original) or photo["file"] != f"photos/{path.name}":
                raise SeedError(f"Journey photo metadata does not match {original}")
            measurement["note"] = photo["caption"]
            seed.journey_photos[str(day)] = validate_image(path)
        seed.records["journey"].append(measurement)

        if test := row["test"]:
            for indicator, (prefix, field) in INDICATORS.items():
                if field:
                    value = {"valueNum": test[field]}
                else:
                    value = {"valueText": COLORS[test["referenceUrineTone"]]}
                seed.records["indicators"].append(record(
                    prefix, day, test["time"], indicatorCode=indicator, sourceType=SOURCE, **value))
        holiday = str(original) in {"2026-11-26", "2026-12-25"}
        slots = [("BREAKFAST", "09:15" if weekend else "08:00"), ("LUNCH", "12:30"),
                 ("DINNER", "17:30" if holiday else "18:45"),
                 ("SNACK", "19:30" if holiday else "15:30")]
        if not 1 <= len(row["mealCodes"]) <= len(slots):
            raise SeedError(f"Invalid meal slot count on {original}")
        for index, (code, (period, time)) in enumerate(zip(row["mealCodes"], slots), 1):
            food = seed.foods[code]
            seed.records["diet"].append(record(
                "diet", day, time, index, mealCode=code, dietPeriod=period, name=food["name"],
                calories=food["caloriesKcal"], proteins=food["proteinG"], carbs=food["carbsG"],
                fats=food["fatG"], quantity=1, unit="serving", remark=food["sourceNote"]))
        servings = water_servings(row["day"], row["water"], weekend)
        if sum(amount for _, amount in servings) != row["water"]:
            raise SeedError(f"Water entries do not add up on {original}")
        for index, (time, amount) in enumerate(servings, 1):
            seed.records["water"].append(record(
                "water", day, time, index, drinkType="WATER", drinkName="白水", amountMl=amount))

    ids = [row["clientRecordId"] for rows in seed.records.values() for row in rows]
    if len(ids) != len(set(ids)) or seed.summary()["counts"] != BASELINE:
        raise SeedError("Portfolio record counts or idempotency keys do not match the Emma baseline")
    return seed


def load_catalog():
    return json.loads(Path(__file__).with_name("catalog-v0.9.1.json").read_text(encoding="utf-8"))


def catalog_scopes(catalog):
    return {name: scope for scope, names in catalog["scopes"].items() for name in names}


def accepts_fields(schema, fields):
    if not set(schema.get("required", ())) <= fields:
        return False
    if not all(accepts_fields(branch, fields) for branch in schema.get("allOf", ())):
        return False
    if "anyOf" in schema and not any(accepts_fields(branch, fields) for branch in schema["anyOf"]):
        return False
    if "oneOf" in schema:
        return sum(accepts_fields(branch, fields) for branch in schema["oneOf"]) == 1
    return True


def check_input_schema(tool, schema, contract):
    def fail(reason):
        raise SeedError(f"Gateway inputSchema drift for {tool}: {reason}")

    if not isinstance(schema, dict) or schema.get("type") != "object":
        fail("expected an object schema")
    properties = schema.get("properties", {})
    if not isinstance(properties, dict):
        fail("expected a properties object")
    for variant in contract.get("variants", [[]]):
        fields = set(contract["fields"]) | set(variant)
        if missing := fields - properties.keys():
            fail("missing properties " + ", ".join(sorted(missing)))
        if not accepts_fields(schema, fields):
            fail("required fields reject an Emma request variant")

    for field, values in contract.get("enums", {}).items():
        name = field.removesuffix("[]")
        prop = properties[name]
        if field.endswith("[]"):
            if prop.get("type") != "array":
                fail(f"{name} is no longer an array")
            prop = prop.get("items", {})
        if not set(values) <= set(prop.get("enum", ())):
            fail(f"{field} no longer accepts the required enum values")

    for field, nested in contract.get("objects", {}).items():
        name = field.removesuffix("[]")
        prop = properties[name]
        if field.endswith("[]"):
            if prop.get("type") != "array":
                fail(f"{name} is no longer an array")
            prop = prop.get("items", {})
        check_input_schema(f"{tool}.{field}", prop, nested)


def validate_endpoint(endpoint, resolve):
    parsed = urlsplit(endpoint)
    if (parsed.scheme not in {"https", "http"} or not parsed.hostname
            or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment):
        raise SeedError("Provide an HTTP(S) MCP URL without credentials, query or fragment")
    if parsed.scheme == "http" and (parsed.hostname not in LOOPBACK_HOSTS or resolve):
        raise SeedError("HTTPS is required for non-loopback MCP endpoints and for --resolve")
    return parsed


class Mcp:
    def __init__(self, endpoint, token, host=None, resolve=None):
        parsed = validate_endpoint(endpoint, resolve)
        if parsed.scheme == "http" and parsed.hostname == "localhost":
            resolve = f"localhost:{parsed.port or 80}:127.0.0.1,[::1]"
        self.endpoint = endpoint
        self.token = token
        self.host = host
        self.resolve = resolve
        self.request_id = 0
        self.catalog_version = None
        self.required = set()

    def rpc(self, method, params=None, notification=False):
        request = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notification:
            self.request_id += 1
            request["id"] = self.request_id
        # Supply both the credential and the JSON payload over stdin, outside curl's argv.
        options = {"header": [f"Authorization: Bearer {self.token}",
                              "Content-Type: application/json",
                              "Accept: application/json, text/event-stream"],
                   "data-binary": [json.dumps(request, allow_nan=False)]}
        if self.host:
            options["header"].append(f"Host: {self.host}")
        if self.resolve:
            options["resolve"] = [self.resolve]
        config = "".join(f"{key} = {json.dumps(value)}\n"
                         for key, values in options.items() for value in values)
        sent = subprocess.run(
            ["curl", "-q", "--silent", "--max-time", "90", "--connect-timeout", "10",
             "--noproxy", "*", "--proto", "=http,https", "--write-out", "\n%{http_code}",
             "--config", "-", "--", self.endpoint],
            input=config, capture_output=True, encoding="utf-8", check=False)
        if sent.returncode:
            raise SeedError(f"MCP {method} transport failed (curl exit {sent.returncode})")
        body, _, status = sent.stdout.rpartition("\n")
        if not status.startswith("2"):
            raise SeedError(f"MCP {method} failed (HTTP {status})")
        if notification:
            return None
        if body.lstrip().startswith(("event:", "data:")):
            body = "\n".join(line[5:].lstrip() for line in body.splitlines()
                             if line.startswith("data:"))
        response = json.loads(body)
        if response.get("id") != self.request_id or "result" not in response:
            error = response.get("error", {}).get("code")
            raise SeedError(f"MCP {method} failed (JSON-RPC code {error})")
        return response["result"]

    def tool(self, name, arguments):
        result = self.rpc("tools/call", {"name": name, "arguments": arguments})
        return result["structuredContent"]

    def start(self, required):
        info = self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                      "clientInfo": {"name": "emma-portfolio-seed", "version": "1.0"}})
        if info.get("serverInfo", {}).get("version") != "0.9.1":
            raise SeedError("Emma seed requires a DOTMAX MCP v0.9.1 gateway")
        self.rpc("notifications/initialized", notification=True)
        self.required = required
        self.refresh()

    def refresh(self):
        result = self.tool("search", {"limit": 100})
        items = result["items"]
        catalog = load_catalog()
        discovered = {item["tool"]: item["requiredScope"] for item in items}
        if len(items) != 34 or result.get("moreTools") or discovered != catalog_scopes(catalog):
            raise SeedError("Gateway discovery does not match the 34-tool v0.9.1 catalog")
        missing = self.required - {item["tool"] for item in items if item["authorized"]}
        if missing:
            scopes = ", ".join(sorted({discovered[tool] for tool in missing}))
            raise SeedError(f"Bearer grant is missing required scopes: {scopes}")
        for item in items:
            name = item["tool"]
            if name in self.required:
                check_input_schema(name, item.get("inputSchema"), catalog["inputContracts"][name])
        self.catalog_version = result["catalogVersion"]

    def invoke(self, tool, arguments=None):
        request = {"tool": tool, "arguments": arguments or {}, "catalogVersion": self.catalog_version}
        result = self.tool("invoke", request)
        if result.get("code") == "CATALOG_OUTDATED":
            self.refresh()
            request["catalogVersion"] = self.catalog_version
            result = self.tool("invoke", request)
        if not 200 <= result["status"] < 300:
            key = request["arguments"].get("clientRecordId", "")
            suffix = f" ({key})" if key else ""
            raise SeedError(f"{tool}{suffix} failed (MCP status {result['status']})")
        return result["body"]


def window(seed):
    return {"startTime": f"{seed.start}T00:00:00", "endTime": f"{seed.end}T23:59:59"}


def list_records(mcp, seed, kind):
    _, tool = RECORD_TOOLS[kind]
    result = mcp.invoke(tool, window(seed))
    return result["records"] if kind in {"indicators", "water"} else result


def find_food(mcp, food):
    result = mcp.invoke("diet.foods.search", {"keyword": food["name"]})
    matches = [candidate for candidate in result["customFoods"]
               if candidate["name"].casefold() == food["name"].casefold()]
    if not matches:
        return None
    if len(matches) != 1 or any(matches[0].get(key) != food[key] for key in
                                ("basisType", "caloriesKcal", "proteinG", "carbsG", "fatG")):
        raise SeedError(f"Conflicting private food matches for {food['name']}")
    return matches[0]


def upload(mcp, source, purpose, filename):
    photo = mcp.invoke("media.upload", {
        "purpose": purpose, "contentBase64": base64.b64encode(source.read_bytes()).decode("ascii"),
        "filename": filename,
    })
    media_id = photo.get("mediaId")
    if not isinstance(media_id, str) or not media_id:
        raise SeedError(f"media.upload did not return a mediaId for {filename}")
    return media_id


def import_seed(mcp, seed):
    existing = {kind: {row.get("clientRecordId") for row in list_records(mcp, seed, kind)}
                for kind in RECORD_TOOLS}
    pending = {kind: [row for row in rows if row["clientRecordId"] not in existing[kind]]
               for kind, rows in seed.records.items()}

    mcp.invoke("health.profile.update", PROFILE)
    for goal in seed.goal_requests():
        mcp.invoke("health.goals.upsert", goal)
    plan_id = int(mcp.invoke("medication.plans.create", seed.medication_plan())["id"])

    foods = {}
    for code, food in seed.foods.items():
        foods[code] = find_food(mcp, food) or mcp.invoke("diet.foods.custom.create", food)

    needed_codes = {row["mealCode"] for row in pending["diet"]}
    meal_media = {code: upload(mcp, path, "diet", path.name)
                  for code, path in seed.meal_photos.items() if code in needed_codes}
    needed_dates = {row["localDate"] for row in pending["journey"]}
    journey_media = {day: upload(mcp, path, "journey", f"{day}.jpg")
                     for day, path in seed.journey_photos.items() if day in needed_dates}

    for kind, (tool, _) in RECORD_TOOLS.items():
        for planned in pending[kind]:
            row = dict(planned)
            if kind == "dose":
                row["planId"] = plan_id
            if kind == "journey" and row["localDate"] in journey_media:
                row["photos"] = [{"mediaId": journey_media[row["localDate"]], "angle": "FRONT"}]
            if kind == "diet":
                code = row.pop("mealCode")
                food = foods[code]
                row["mediaIds"] = [meal_media[code]]
                row["foodSnapshot"] = {"catalogScope": "USER", "foodId": food["id"],
                                       "dataVersion": food["dataVersion"],
                                       "sourceType": food["sourceType"]}
            mcp.invoke(tool, row)


def has_front_photo(row):
    return any(photo.get("angle") == "FRONT" for photo in row.get("photos") or [])


def compare_records(seed, kind, observed, plan_id):
    expected = {row["clientRecordId"]: row for row in seed.records[kind]}
    ids = [row["clientRecordId"] for row in observed if row.get("clientRecordId") in expected]
    counts = Counter(ids)
    actual = {row["clientRecordId"]: row for row in observed if row.get("clientRecordId") in expected}
    mismatched = []
    for key, row in actual.items():
        planned = expected[key]
        matches = row.get("localDate") == planned["localDate"]
        if kind == "dose":
            matches &= all(row.get(field) == planned[field] for field in
                           ("actualDoseAmount", "actualDoseUnit", "status"))
            matches &= plan_id is not None and str(row.get("planId")) == str(plan_id)
        elif kind == "indicators":
            matches &= all(row.get(field) == planned.get(field) for field in
                           ("indicatorCode", "valueNum", "valueText"))
        elif kind == "journey":
            matches &= (row.get("weightKg") == planned["weightKg"]
                        and row.get("note") == planned.get("note")
                        and (has_front_photo(row) if planned["localDate"] in seed.journey_photos
                             else not row.get("photos")))
        elif kind == "diet":
            matches &= row.get("photoCount", 0) >= 1 and row.get("remark") == planned["remark"]
        elif kind == "water":
            matches &= row.get("amountMl") == planned["amountMl"]
        if not matches:
            mismatched.append(key)
    return {
        "expected": len(expected), "matched": len(actual), "observedInRange": len(observed),
        "missingIds": sorted(expected.keys() - actual.keys()),
        "duplicateIds": sorted(key for key, count in counts.items() if count > 1),
        "mismatchedIds": sorted(mismatched),
    }, actual


def reconcile(mcp, seed):
    plan_key = seed.medication_plan()["clientRecordId"]
    plans = [plan for plan in mcp.invoke("medication.plans.list")
             if plan.get("clientRecordId") == plan_key]
    plan_id = plans[0].get("id") if len(plans) == 1 else None
    count_checks = {}
    family_records = {}
    for kind in RECORD_TOOLS:
        count_checks[kind], actual = compare_records(seed, kind, list_records(mcp, seed, kind), plan_id)
        family_records[kind] = actual
    manual = family_records["indicators"]
    attachments = {
        "dietWithPhotos": sum(row.get("photoCount", 0) >= 1 for row in family_records["diet"].values()),
        "journeyWithFrontPhotos": sum(has_front_photo(row) for row in family_records["journey"].values()),
        "verificationScope": "Record attachment metadata only; list tools cannot compare image bytes.",
    }
    checked_foods = sum(find_food(mcp, food) is not None for food in seed.foods.values())
    snapshot = mcp.invoke("health.urine.snapshot", {"sourceTypes": URINE_SOURCES})
    snapshot_present = isinstance(snapshot, list) and any(
        isinstance(item, dict) and item.get("code") in INDICATORS
        and item.get("value") not in (None, "") for item in snapshot
    )
    expected_trends = {code: [row for row in seed.records["indicators"]
                              if row["indicatorCode"] == code] for code in INDICATORS}
    trends = {}
    for code, expected in expected_trends.items():
        months = {row["localDate"][:7] for row in expected}
        points = [point for month in sorted(months)
                  for point in mcp.invoke("health.urine.trends", {
                      "period": "month", "code": code, "date": f"{month}-01",
                      "timeZone": "America/Los_Angeles", "sourceTypes": URINE_SOURCES
                  })]
        point_counts = Counter(str(point.get("recordId")) for point in points)
        matched = sum(1 for row in expected if row["clientRecordId"] in manual
                      and point_counts[str(manual[row["clientRecordId"]]["id"])] == 1)
        trends[code] = {"expected": len(expected), "matched": matched}
    summary = mcp.invoke("medication.logs.summary",
                         {"startDate": str(seed.start), "endDate": str(seed.end)})
    medication = {"takenDays": summary["takenDays"], "firstTakenDate": summary["firstTakenDate"]}
    goals = {item["goalType"]: item for item in mcp.invoke("health.goals.get", {"date": str(seed.start)})}
    goals_ok = all(goals.get(goal, {}).get("targetValue") == value
                   and goals[goal]["effectiveFrom"] == str(seed.start) for goal, value in GOALS.items())
    raw_profile = mcp.invoke("health.profile.get")
    profile = {key: raw_profile.get(key) for key in PROFILE}
    profile_ok = all(value not in (None, "") and float(value) == PROFILE[key]
                     for key, value in profile.items())
    ok = (
        all(not any(item[field] for field in ("missingIds", "duplicateIds", "mismatchedIds"))
            for item in count_checks.values())
        and checked_foods == len(seed.foods)
        and all(item["expected"] == item["matched"] for item in trends.values())
        and medication == {"takenDays": len(seed.records["dose"]), "firstTakenDate": str(seed.start)}
        and plan_id is not None and snapshot_present and goals_ok and profile_ok
    )
    return {
        **seed.summary(), "ok": ok, "records": count_checks,
        "foods": {"expected": len(seed.foods), "matched": checked_foods},
        "urineSnapshot": {"read": True, "present": snapshot_present},
        "medicationPlan": {"clientRecordId": plan_key, "found": plan_id is not None},
        "urineTrends": trends, "medicationSummary": medication, "attachments": attachments,
        "goals": {"ok": goals_ok, "targetValues": {key: goals.get(key, {}).get("targetValue") for key in GOALS}},
        "profile": {"ok": profile_ok, **profile},
    }


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--portfolio-dir", required=True, type=Path)
    parser.add_argument("--anchor-date", default=ANCHOR, type=date.fromisoformat)
    parser.add_argument("--environment", choices=["dev", "prod"],
                        default=os.environ.get("DOTMAX_MCP_ENVIRONMENT", "dev"))
    address = parser.add_mutually_exclusive_group()
    address.add_argument("--endpoint", help="Full MCP URL")
    address.add_argument("--base-url", help="Gateway origin or base path; /mcp is appended")
    parser.add_argument("--host", help="Override the HTTP Host header")
    parser.add_argument("--resolve", help="curl resolve entry (HOST:PORT:ADDRESS)")
    parser.add_argument("--token", help="OAuth bearer token; prefer DOTMAX_MCP_TOKEN")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--verify-only", action="store_true")
    return parser.parse_args(argv)


def connect(args):
    prefix = f"DOTMAX_MCP_{args.environment.upper()}"
    endpoint = args.endpoint
    base_url = args.base_url
    if not endpoint and not base_url:
        endpoint = os.environ.get(f"{prefix}_ENDPOINT") or os.environ.get("DOTMAX_MCP_ENDPOINT")
        base_url = os.environ.get(f"{prefix}_BASE_URL") or os.environ.get("DOTMAX_MCP_BASE_URL")
    if not endpoint and not base_url:
        raise SeedError("Set --endpoint, --base-url or the corresponding environment variable")
    host = args.host or os.environ.get(f"{prefix}_HOST") or os.environ.get("DOTMAX_MCP_HOST")
    resolve = args.resolve or os.environ.get(f"{prefix}_RESOLVE") or os.environ.get("DOTMAX_MCP_RESOLVE")
    if any(value and any(char.isspace() for char in value) for value in (endpoint or base_url, host, resolve)):
        raise SeedError("MCP URL, host and resolve must be free of whitespace")
    parsed = validate_endpoint(endpoint or base_url, resolve)
    if endpoint is None:
        endpoint = urlunsplit(parsed._replace(path=parsed.path.rstrip("/") + "/mcp"))
    token = args.token or os.environ.get(f"{prefix}_TOKEN") or os.environ.get("DOTMAX_MCP_TOKEN", "")
    if not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", token):
        raise SeedError("Provide a valid OAuth bearer token through DOTMAX_MCP_TOKEN or --token")
    return Mcp(endpoint, token, host, resolve)


def main(argv=None):
    args = parse_args(argv)
    try:
        seed = build_seed(args.portfolio_dir, args.anchor_date)
        if args.dry_run:
            colors = {}
            for row in seed.records["indicators"]:
                if row["indicatorCode"] == "HI":
                    colors.setdefault(row["valueText"], row)
            output = {**seed.summary(), "mode": "dry-run", "profile": PROFILE,
                      "goals": seed.goal_requests(), "medicationPlan": seed.medication_plan(),
                      "samples": {"indicators.manual.create": list(colors.values())}}
        else:
            mcp = connect(args)
            required = READS if args.verify_only else READS | WRITES | {
                tool for tool, _ in RECORD_TOOLS.values()
            }
            mcp.start(required)
            if not args.verify_only:
                import_seed(mcp, seed)
            output = reconcile(mcp, seed)
            output["mode"] = "verify-only" if args.verify_only else "import"
        print(json.dumps(output, indent=2, ensure_ascii=False))
        return 0 if output.get("ok", True) else 1
    except (SeedError, OSError, ValueError, KeyError, TypeError) as exc:
        # Never print transport bodies or other remote data in errors.
        print(str(exc) if isinstance(exc, SeedError) else f"Emma seed failed ({type(exc).__name__})",
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
