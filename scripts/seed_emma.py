#!/usr/bin/env python3
"""Seed and reconcile Emma's portfolio through the DOTMAX MCP gateway."""
import argparse
import base64
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation
import json
import math
import os
from pathlib import Path
import re
import string
import subprocess
import sys
from urllib.parse import urlsplit, urlunsplit

ANCHOR = date(2026, 12, 30)
LOCKED_DEMO_EMAIL = "dev@shanmu.ltd"
MEDICATION = "Tirzepatide (Zepbound)"
PROFILE = {"heightCm": 162.56, "weightKg": 62}
PROFILE_UNITS = {"heightCm": "cm", "weightKg": "kg"}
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
                "doseUnit": "MG", "route": "SUBCUTANEOUS", "frequencyType": "WEEKLY",
                "frequencyConfig": {"weekday": "周日"}}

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
            if photo["caption"] is not None:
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


def valid_calendar_date(value):
    if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        return False
    # Go's time.DateOnly supports year zero, a leap year in the Gregorian calendar.
    date.fromisoformat("2000" + value[4:] if value.startswith("0000") else value)
    return True


def valid_clock(value):
    # contracts.go accepts local clock times, a space separator, and RFC3339 offsets.
    parts = re.fullmatch(
        r"([0-9]{4}-[0-9]{2}-[0-9]{2})[T ]([0-9]{2}:[0-9]{2}:[0-9]{2})"
        r"(?:[.,][0-9]+)?(?:Z|([+-][0-9]{2}):([0-9]{2}))?", value)
    if not parts or not valid_calendar_date(parts[1]):
        return False
    datetime.strptime(parts[2], "%H:%M:%S")
    return parts[3] is None or (abs(int(parts[3])) <= 23 and int(parts[4]) <= 59)


def valid_email(value):
    atom = r"[A-Za-z0-9!#$%&'*+/=?^_`{|}~-]+"
    label = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    return re.fullmatch(rf"{atom}(?:\.{atom})*@{label}(?:\.{label})*", value) is not None


def valid_uri(value, require_host=False):
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9+.-]*:[A-Za-z0-9._~:/?#\[\]@!$&'()*+,;=%-]+", value):
        return False
    if re.search(r"%(?![0-9A-Fa-f]{2})", value):
        return False
    parsed = urlsplit(value)
    if require_host or parsed.netloc or parsed.scheme in {"http", "https", "ftp"}:
        return bool(parsed.hostname) and (parsed.port is None or parsed.port > 0)
    return bool(parsed.path)


STRING_FORMATS = {
    "date": valid_calendar_date, "date-time": valid_clock, "email": valid_email,
    "uri": valid_uri, "url": lambda value: valid_uri(value, require_host=True),
    "uuid": lambda value: re.fullmatch(r"[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}",
                                       value) is not None,
}


def string_error(schema, value, path):
    if "format" in schema:
        name = schema["format"]
        if not isinstance(name, str) or name not in STRING_FORMATS:
            raise SeedError(f"{path}: unsupported format")
        try:
            valid = STRING_FORMATS[name](value)
        except ValueError:
            valid = False
        if not valid:
            return f"{path}: format {name}"
    if "pattern" in schema:
        try:
            matches = re.search(schema["pattern"], value, re.ASCII)
        except (re.error, TypeError, OverflowError) as exc:
            raise SeedError(f"{path}: invalid pattern") from exc
        if matches is None:
            return f"{path}: pattern"
    return None


def schema_error(schema, value, path="$"):
    """Return the first violation without including argument values in errors."""
    if schema is False:
        return f"{path}: disallowed"
    if schema is True:
        return None
    types = {
        "object": (dict,), "array": (list,), "string": (str,), "integer": (int,),
        "number": (int, float), "boolean": (bool,), "null": (type(None),),
    }
    allowed = schema.get("type", list(types))
    if isinstance(allowed, str):
        allowed = [allowed]
    if not any(type(value) in types.get(name, ()) for name in allowed):
        return f"{path}: type"
    if "enum" in schema and not any(
        value == option and isinstance(value, bool) == isinstance(option, bool)
        for option in schema["enum"]
    ):
        return f"{path}: enum"
    if isinstance(value, (str, list, dict)):
        lower, upper = {str: ("minLength", "maxLength"), list: ("minItems", "maxItems"),
                        dict: ("minProperties", "maxProperties")}[type(value)]
        if len(value) < schema.get(lower, 0):
            return f"{path}: {lower}"
        if upper in schema and len(value) > schema[upper]:
            return f"{path}: {upper}"
    if isinstance(value, str):
        if error := string_error(schema, value, path):
            return error
    if type(value) in (int, float):
        number = Decimal(str(value))
        if not number.is_finite():
            return f"{path}: non-finite number"
        for keyword, op in (("minimum", "<"), ("maximum", ">"),
                            ("exclusiveMinimum", "<="), ("exclusiveMaximum", ">=")):
            if keyword in schema:
                bound = Decimal(str(schema[keyword]))
                if {"<": number < bound, ">": number > bound,
                    "<=": number <= bound, ">=": number >= bound}[op]:
                    return f"{path}: {keyword}"
        if "multipleOf" in schema and number % Decimal(str(schema["multipleOf"])):
            return f"{path}: multipleOf"
    if isinstance(value, dict):
        if missing := set(schema.get("required", ())) - value.keys():
            return f"{path}: required {', '.join(sorted(missing))}"
        properties = schema.get("properties", {})
        for key, item in value.items():
            if error := schema_error(properties.get(key, schema.get("additionalProperties", True)),
                                     item, f"{path}.{key}"):
                return error
    if isinstance(value, list):
        for i, item in enumerate(value):
            if error := schema_error(schema.get("items", True), item, f"{path}[{i}]"):
                return error
    for keyword, accepted in (("allOf", lambda count, total: count == total),
                              ("anyOf", lambda count, total: count > 0),
                              ("oneOf", lambda count, _: count == 1)):
        if keyword in schema:
            branches = schema[keyword]
            matches = sum(schema_error(branch, value, path) is None for branch in branches)
            if not accepted(matches, len(branches)):
                return f"{path}: {keyword}"
    return None


def validate_endpoint(endpoint, resolve):
    parsed = urlsplit(endpoint)
    if (parsed.scheme not in {"https", "http"} or not parsed.hostname
            or parsed.username is not None or parsed.password is not None
            or parsed.query or parsed.fragment):
        raise SeedError("Provide an HTTP(S) MCP URL without credentials, query or fragment")
    if parsed.scheme == "http" and (parsed.hostname not in LOOPBACK_HOSTS or resolve):
        raise SeedError("HTTPS is required for non-loopback MCP endpoints and for --resolve")
    return parsed


def transport_resolve(endpoint, resolve):
    parsed = validate_endpoint(endpoint, resolve)
    if parsed.scheme == "http" and parsed.hostname == "localhost":
        return f"localhost:{parsed.port or 80}:127.0.0.1,[::1]"
    return resolve


def post(endpoint, token, request, host, resolve, label):
    # Supply both the credential and the JSON payload over stdin, outside curl's argv.
    options = {"header": [f"Authorization: Bearer {token}",
                          "Content-Type: application/json",
                          "Accept: application/json, text/event-stream"],
               "request": ["POST"]}
    if request is not None:
        options["data-binary"] = [json.dumps(request, allow_nan=False)]
    if host:
        options["header"].append(f"Host: {host}")
    if resolve:
        options["resolve"] = [resolve]
    config = "".join(f"{key} = {json.dumps(value)}\n"
                     for key, values in options.items() for value in values)
    sent = subprocess.run(
        ["curl", "-q", "--silent", "--max-time", "90", "--connect-timeout", "10",
         "--noproxy", "*", "--proto", "=http,https", "--write-out", "\n%{http_code}",
         "--config", "-", "--", endpoint],
        input=config, capture_output=True, encoding="utf-8", check=False)
    if sent.returncode:
        raise SeedError(f"{label} transport failed (curl exit {sent.returncode})")
    body, _, status = sent.stdout.rpartition("\n")
    return body, status


class Mcp:
    def __init__(self, endpoint, token, host=None, resolve=None):
        resolve = transport_resolve(endpoint, resolve)
        self.endpoint = endpoint
        self.token = token
        self.host = host
        self.resolve = resolve
        self.request_id = 0
        self.catalog_version = None
        self.required = set()
        self.write_samples = []
        self.schemas = {}
        self.local_schemas = load_catalog()["writeSchemas"]

    def rpc(self, method, params=None, notification=False):
        request = {"jsonrpc": "2.0", "method": method, "params": params or {}}
        if not notification:
            self.request_id += 1
            request["id"] = self.request_id
        body, status = post(self.endpoint, self.token, request, self.host, self.resolve, f"MCP {method}")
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
        self.schemas = {item["tool"]: item.get("inputSchema") for item in items}
        self.preflight(self.write_samples)
        self.catalog_version = result["catalogVersion"]

    def validate_write(self, tool, arguments):
        for source, schemas in (("local", self.local_schemas), ("gateway", self.schemas)):
            try:
                error = schema_error(schemas[tool], arguments)
            except SeedError as exc:
                error = str(exc)
            if error:
                raise SeedError(f"{tool} rejected by {source} inputSchema at {error}")

    def preflight(self, samples):
        for tool, arguments in samples:
            self.validate_write(tool, arguments)
        self.write_samples = samples

    def invoke(self, tool, arguments=None):
        if tool in self.local_schemas:
            self.validate_write(tool, arguments)
        request = {"tool": tool, "arguments": arguments or {}, "catalogVersion": self.catalog_version}
        result = self.tool("invoke", request)
        if result.get("code") == "CATALOG_OUTDATED":
            self.refresh()
            if tool in self.local_schemas:
                self.validate_write(tool, arguments)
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


@dataclass(frozen=True)
class WriteResult:
    name: tuple
    field: str
    low: object
    high: object


def resolve_arguments(value, results, high=False):
    if isinstance(value, WriteResult):
        if results is None:
            return value.high if high else value.low
        result = results[value.name][value.field]
        if type(value.low) is int:
            if type(result) is str and re.fullmatch(r"[0-9]+", result):
                result = int(result)
            if type(result) is not int or not value.low <= result <= value.high:
                raise SeedError(f"Unexpected write response field: {value.field}")
        elif type(result) is not str or (value.field == "mediaId" and
                                      not re.fullmatch(r"med_[A-Za-z0-9_-]{43}", result)):
            raise SeedError(f"Unexpected write response field: {value.field}")
        return result
    if isinstance(value, list):
        return [resolve_arguments(item, results, high) for item in value]
    if isinstance(value, dict):
        return {key: resolve_arguments(item, results, high) for key, item in value.items()}
    return value


def plan_import(mcp, seed):
    existing = {kind: {row.get("clientRecordId") for row in list_records(mcp, seed, kind)}
                for kind in RECORD_TOOLS}
    pending = {kind: [row for row in rows if row["clientRecordId"] not in existing[kind]]
               for kind, rows in seed.records.items()}
    writes = [("health.profile.update", PROFILE, None)]
    writes.extend(("health.goals.upsert", goal, None) for goal in seed.goal_requests())
    plan_key = ("plan", "emma")
    writes.append(("medication.plans.create", seed.medication_plan(), plan_key))

    foods = {}
    for code, food in seed.foods.items():
        if found := find_food(mcp, food):
            foods[code] = found
        else:
            key = ("food", code)
            writes.append(("diet.foods.custom.create", dict(food, sourceType="USER_CUSTOM"), key))
            foods[code] = {"id": WriteResult(key, "id", 1, 2**63 - 1),
                           "dataVersion": WriteResult(key, "dataVersion", 1, 1),
                           "sourceType": "USER_CUSTOM"}

    def add_photo(key, path, purpose, filename):
        writes.append(("media.upload", {
            "purpose": purpose, "filename": filename,
            "contentBase64": base64.b64encode(path.read_bytes()).decode("ascii"),
        }, key))
        # v0.9.1 creates med_ followed by a 43-character base64url ID.
        sample = "med_" + "A" * 43
        return WriteResult(key, "mediaId", sample, sample)

    needed_codes = {row["mealCode"] for row in pending["diet"]}
    meal_media = {code: add_photo(("diet", code), path, "diet", path.name)
                  for code, path in seed.meal_photos.items() if code in needed_codes}
    needed_dates = {row["localDate"] for row in pending["journey"]}
    journey_media = {day: add_photo(("journey", day), path, "journey", f"{day}.jpg")
                     for day, path in seed.journey_photos.items() if day in needed_dates}
    for kind, (tool, _) in RECORD_TOOLS.items():
        for planned in pending[kind]:
            row = dict(planned)
            if kind == "dose":
                row["planId"] = WriteResult(plan_key, "id", 1, 2**63 - 1)
            if kind == "journey" and row["localDate"] in journey_media:
                row["photos"] = [{"mediaId": journey_media[row["localDate"]], "angle": "FRONT"}]
            if kind == "diet":
                code = row.pop("mealCode")
                food = foods[code]
                row["mediaIds"] = [meal_media[code]]
                row["foodSnapshot"] = {"catalogScope": "USER", "foodId": food["id"],
                                       "dataVersion": food["dataVersion"],
                                       "sourceType": food["sourceType"]}
            writes.append((tool, row, None))
    return writes


def import_seed(mcp, seed):
    writes = plan_import(mcp, seed)
    samples = []
    for tool, arguments, _ in writes:
        low = resolve_arguments(arguments, None)
        high = resolve_arguments(arguments, None, high=True)
        samples.append((tool, low))
        if high != low:
            samples.append((tool, high))
    mcp.preflight(samples)
    results = {}
    for tool, arguments, key in writes:
        receipt = mcp.invoke(tool, resolve_arguments(arguments, results))
        if key is not None:
            results[key] = receipt


def has_single_front_photo(row):
    photos = row.get("photos")
    return (isinstance(photos, list) and len(photos) == 1
            and isinstance(photos[0], dict) and photos[0].get("angle") == "FRONT")


RECORD_FIELDS = {
    "dose": ("medicationNameSnapshot", "actualDoseAmount", "actualDoseUnit", "status", "route"),
    "indicators": ("indicatorCode", "valueNum", "valueText", "sourceType"),
    "journey": ("weightKg", "note"),
    "diet": ("dietPeriod", "name", "quantity", "unit", "calories", "proteins", "carbs", "fats", "remark"),
    "water": ("amountMl", "drinkType", "drinkName"),
}


def same_value(actual, expected):
    if type(expected) in (int, float):
        return type(actual) in (int, float) and math.isclose(
            actual, expected, rel_tol=1e-9, abs_tol=1e-6)
    return actual == expected


def same_record_time(actual, expected):
    if not isinstance(actual, str):
        return False
    try:
        return datetime.fromisoformat(actual) == datetime.fromisoformat(expected)
    except ValueError:
        return False


def has_single_diet_photo(row):
    count = row.get("photoCount")
    return type(count) is int and count == 1


def compare_records(seed, kind, observed, plan_id, plan_ok):
    expected = {row["clientRecordId"]: row for row in seed.records[kind]}
    ids = [row["clientRecordId"] for row in observed if row.get("clientRecordId") in expected]
    counts = Counter(ids)
    duplicates = {key for key, count in counts.items() if count > 1}
    actual = {row["clientRecordId"]: row for row in observed if row.get("clientRecordId") in expected}
    mismatched = {}
    for key, row in actual.items():
        planned = expected[key]
        fields = ("localDate", *RECORD_FIELDS[kind])
        expected_fields = planned if kind != "dose" else {**planned, "medicationNameSnapshot": MEDICATION}
        differences = [field for field in fields if not same_value(row.get(field), expected_fields.get(field))]
        if not same_record_time(row.get("recordTime"), planned["recordTime"]):
            differences.append("recordTime")
        if kind == "dose":
            if plan_id is None or str(row.get("planId")) != str(plan_id):
                differences.append("planId")
            elif not plan_ok:
                differences.append("medicationPlan")
        if kind == "journey":
            should_have_photo = planned["localDate"] in seed.journey_photos
            photos_ok = has_single_front_photo(row) if should_have_photo else row.get("photos") in (None, [])
            if not photos_ok:
                differences.append("photos")
        if kind == "diet" and not has_single_diet_photo(row):
            differences.append("photoCount")
        if differences:
            mismatched[key] = sorted(differences)
    return {
        "expected": len(expected), "matched": len(actual.keys() - (duplicates | mismatched.keys())),
        "observedInRange": len(observed),
        "missingIds": sorted(expected.keys() - actual.keys()),
        "duplicateIds": sorted(duplicates),
        "mismatchedIds": sorted(mismatched),
        "mismatchedFields": dict(sorted(mismatched.items())),
    }, actual


def exact_number(actual, expected):
    try:
        number = Decimal(str(actual))
    except InvalidOperation:
        return False
    return number.is_finite() and number == Decimal(str(expected))


def profile_measurement_matches(field, actual):
    if isinstance(actual, str):
        unit = PROFILE_UNITS[field]
        match = re.fullmatch(rf"([+-]?[0-9]+(?:\.[0-9]+)?)(?:\s*{unit})?",
                             actual.strip(), re.IGNORECASE | re.ASCII)
        if not match:
            return False
        actual = match[1]
    return exact_number(actual, PROFILE[field])


def reconcile_plan(seed, plans):
    expected = seed.medication_plan()
    key = expected["clientRecordId"]
    matches = [plan for plan in plans if plan.get("clientRecordId") == key]
    plan = matches[0] if len(matches) == 1 else {}
    plan_id = plan.get("id")
    differences = []
    if plan:
        try:
            plan_id = identity_id(plan_id)
        except SeedError:
            plan_id = None
            differences.append("id")
        differences.extend(field for field in ("medicationName", "medicationCategory", "startDate")
                           if plan.get(field) != expected[field])
        if plan.get("status") != "ACTIVE":
            differences.append("status")
        version = plan.get("activeVersion")
        if not isinstance(version, dict) or not version:
            differences.append("activeVersion")
        else:
            differences.extend(f"activeVersion.{field}" for field in ("doseUnit", "route", "frequencyType")
                               if version.get(field) != expected[field])
            frequency = version.get("frequencyConfig")
            if not isinstance(frequency, dict) or frequency.get("weekday") != expected["frequencyConfig"]["weekday"]:
                differences.append("activeVersion.frequencyConfig.weekday")
            if version.get("effectiveDate") != expected["startDate"]:
                differences.append("activeVersion.effectiveDate")
            if not exact_number(version.get("doseAmount"), expected["doseAmount"]):
                differences.append("activeVersion.doseAmount")
    return plan_id, {"clientRecordId": key, "found": bool(plan), "observed": len(matches),
                     "matched": int(plan_id is not None and not differences),
                     "mismatchedFields": sorted(differences)}


def reconcile(mcp, seed):
    plan_id, plan_check = reconcile_plan(seed, mcp.invoke("medication.plans.list"))
    plan_ok = plan_check["matched"] == 1
    count_checks = {}
    family_records = {}
    for kind in RECORD_TOOLS:
        count_checks[kind], actual = compare_records(seed, kind, list_records(mcp, seed, kind), plan_id, plan_ok)
        family_records[kind] = actual
    indicator_checks = count_checks["indicators"]
    invalid_indicator_ids = set(indicator_checks["mismatchedIds"]) | set(indicator_checks["duplicateIds"])
    manual = {key: row for key, row in family_records["indicators"].items()
              if key not in invalid_indicator_ids}
    attachments = {
        "dietWithPhotos": sum(has_single_diet_photo(row) for row in family_records["diet"].values()),
        "journeyWithFrontPhotos": sum(has_single_front_photo(row) for row in family_records["journey"].values()),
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
    goal_rows = mcp.invoke("health.goals.get", {"date": str(seed.start)})
    goals = {item["goalType"]: item for item in goal_rows}
    goal_counts = Counter(item["goalType"] for item in goal_rows)
    goal_differences = [goal for goal, value in GOALS.items() if goal_counts[goal] != 1
                        or not exact_number(goals[goal].get("targetValue"), value)
                        or goals[goal].get("effectiveFrom") != str(seed.start)]
    raw_profile = mcp.invoke("health.profile.get")
    profile = {key: raw_profile.get(key) for key in PROFILE}
    profile_differences = [key for key, value in profile.items() if not profile_measurement_matches(key, value)]
    ok = (
        all(not any(item[field] for field in ("missingIds", "duplicateIds", "mismatchedIds"))
            for item in count_checks.values())
        and checked_foods == len(seed.foods)
        and all(item["expected"] == item["matched"] for item in trends.values())
        and medication == {"takenDays": len(seed.records["dose"]), "firstTakenDate": str(seed.start)}
        and plan_ok and snapshot_present and not goal_differences and not profile_differences
    )
    return {
        **seed.summary(), "ok": ok, "records": count_checks,
        "foods": {"expected": len(seed.foods), "matched": checked_foods},
        "urineSnapshot": {"read": True, "present": snapshot_present},
        "medicationPlan": plan_check,
        "urineTrends": trends, "medicationSummary": medication, "attachments": attachments,
        "goals": {"ok": not goal_differences, "mismatchedFields": goal_differences,
                  "targetValues": {key: goals.get(key, {}).get("targetValue") for key in GOALS}},
        "profile": {"ok": not profile_differences, "mismatchedFields": profile_differences, **profile},
    }


def identity_id(value):
    if type(value) is int and value > 0:
        return str(value)
    if type(value) is str and re.fullmatch(r"[1-9][0-9]*", value):
        return value
    raise SeedError("Auth user-context returned an invalid user_id or platform_id")


def verify_identity(mcp, args):
    prefix = f"DOTMAX_MCP_{args.environment.upper()}"
    auth = (args.auth_url or os.environ.get(f"{prefix}_AUTH_URL")
            or os.environ.get("DOTMAX_MCP_AUTH_URL"))
    mcp_url = urlsplit(mcp.endpoint)
    auth_url = urlsplit(auth) if auth else mcp_url._replace(path="")
    path = auth_url.path.rstrip("/")
    if not path.endswith("/oauth2/user-context"):
        path += "/oauth2/user-context"
    endpoint = urlunsplit(auth_url._replace(path=path))
    same_origin = (auth_url.scheme, auth_url.netloc) == (mcp_url.scheme, mcp_url.netloc)
    resolve = args.auth_resolve
    if same_origin and not resolve and mcp_url.scheme == "https":
        resolve = mcp.resolve
    resolve = transport_resolve(endpoint, resolve)
    host = mcp.host if same_origin else None
    body, status = post(endpoint, mcp.token, None, host, resolve, "Auth user-context")
    if status != "200":
        raise SeedError(f"Auth user-context failed (HTTP {status})")
    context = json.loads(body)
    if not isinstance(context, dict):
        raise SeedError("Auth user-context must return a JSON object")
    email = context.get("email")
    if not isinstance(email, str) or email.strip().casefold() != LOCKED_DEMO_EMAIL:
        raise SeedError(f"Auth user-context email must match the locked demo account {LOCKED_DEMO_EMAIL}")
    for field in ("user_id", "platform_id"):
        actual = identity_id(context.get(field))
        expected = getattr(args, f"expected_{field}")
        if expected is not None and actual != identity_id(expected):
            raise SeedError(f"Auth user-context {field} does not match the expected account")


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
    parser.add_argument("--auth-url", help="Auth base URL or full /oauth2/user-context URL")
    parser.add_argument("--auth-resolve", help="curl resolve for a separate Auth origin")
    parser.add_argument("--expected-user-id")
    parser.add_argument("--expected-platform-id")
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
            verify_identity(mcp, args)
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
