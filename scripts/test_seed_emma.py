import base64
from copy import deepcopy
import os
from collections import Counter
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, timedelta
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import Mock, patch

import seed_emma as emma


class PortfolioTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.portfolio = Path(temp.name)
        for folder in ("meals", "photos"):
            (self.portfolio / folder).mkdir()
        meals = {}
        jpeg = b"\xff\xd8\xff\xd9"
        for code in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
            meals[code] = {"name": f"Test meal {code}", "serving": "one bowl",
                           "macros": [18, 30, 10], "calories": 282}
            (self.portfolio / "meals" / f"{code}.jpg").write_bytes(jpeg)
        daily, doses = [], []
        codes = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        for i in range(60):
            meal_codes = "A" + (codes * 7)[i * 3:i * 3 + 3] if i < 59 else "A"
            original = date(2026, 11, 8) + timedelta(days=i)
            day = str(original)
            photo = None
            if i < 49:
                file = f"photos/{day}.jpg"
                (self.portfolio / file).write_bytes(jpeg)
                photo = {"date": day, "file": file, "caption": "Test caption" if i else None}
            daily.append({
                "day": i + 1, "date": day, "mealCodes": meal_codes,
                "water": 1800 if i < 59 else 750, "photo": photo, "weightKg": 62,
                "test": {"time": "08:23", "ratio": 9.44, "ketones": 0,
                         "referenceUrineTone": "straw" if i % 2 == 0 else "amber"} if i < 56 else None,
            })
            if original.weekday() == 6:
                doses.append({"date": day, "time": "20:06", "amount": 2.5 if i < 28 else 5})
        (self.portfolio / "emma.json").write_text(
            json.dumps({"daily": daily, "doses": doses, "meals": meals}), encoding="utf-8")

    def test_dry_run_emits_frozen_summary_without_network(self):
        output = io.StringIO()
        with patch.object(emma, "connect") as connect, redirect_stdout(output):
            self.assertEqual(emma.main(["--portfolio-dir", str(self.portfolio), "--dry-run"]), 0)
        connect.assert_not_called()
        result = json.loads(output.getvalue())
        self.assertEqual((result["startDate"], result["endDate"], result["shiftDays"]),
                         ("2026-11-01", "2026-12-30", -7))
        self.assertEqual(result["counts"], {"dose": 9, "indicators": 168, "journey": 60,
                                           "diet": 237, "water": 298, "foods": 26,
                                           "mealPhotos": 26, "journeyPhotos": 49})
        hi = result["samples"]["indicators.manual.create"]
        self.assertEqual([row["valueText"] for row in hi], ["#F1E2A2", "#C18A30"])
        for row in hi:
            self.assertNotIn("valueNum", row)
            self.assertEqual(row["clientRecordId"], "ces-hi-" + row["localDate"])

    def test_medication_plan_declares_sunday_and_passes_write_schema(self):
        seed = emma.build_seed(self.portfolio, emma.ANCHOR)
        plan = seed.medication_plan()
        self.assertEqual(plan["frequencyConfig"], {"weekday": "周日"})
        schema = emma.load_catalog()["writeSchemas"]["medication.plans.create"]
        self.assertIsNone(emma.schema_error(schema, plan))

    def test_dates_slot_ids_and_partial_day_preserve_cronjob_contract(self):
        seed = emma.build_seed(self.portfolio, emma.ANCHOR)
        self.assertEqual(seed.records["indicators"][0]["clientRecordId"], "ces-uuncr-2026-11-01")
        self.assertEqual(seed.records["indicators"][1]["clientRecordId"], "ces-ket-2026-11-01")
        self.assertEqual(seed.records["journey"][0]["clientRecordId"], "ces-journey-2026-11-01")
        self.assertNotIn("note", seed.records["journey"][0])
        self.assertEqual(seed.records["diet"][3]["clientRecordId"], "ces-diet-2026-11-01-4")
        self.assertEqual(seed.records["water"][4]["clientRecordId"], "ces-water-2026-11-01-5")
        self.assertEqual(seed.records["diet"][-1]["clientRecordId"], "ces-diet-2026-12-30-1")
        last = [row for row in seed.records["water"] if row["localDate"] == "2026-12-30"]
        self.assertEqual([row["amountMl"] for row in last], [200, 300, 250])
        self.assertEqual([row["clientRecordId"] for row in last],
                         [f"ces-water-2026-12-30-{i}" for i in range(1, 4)])
        for i, dose in enumerate(seed.records["dose"]):
            self.assertEqual(dose["clientRecordId"], f"ces-dose-{date(2026, 11, 1) + timedelta(weeks=i)}")
            self.assertEqual(dose["actualDoseUnit"], "MG")

    def test_resume_skips_existing_records_and_reuses_meal_upload(self):
        seed = emma.build_seed(self.portfolio, emma.ANCHOR)
        skips = {"journey": seed.records["journey"][1:]}
        # Keep two pending diet rows that share a code, all other rows already exist.
        skips["diet"] = [row for row in seed.records["diet"] if row["clientRecordId"] not in
                         {"ces-diet-2026-11-01-1", "ces-diet-2026-11-02-1"}]
        observed = {emma.RECORD_TOOLS[kind][1]: skips.get(kind, rows)
                    for kind, rows in seed.records.items()}
        foods = {food["name"]: dict(food, id=1, dataVersion=1, sourceType="USER_CUSTOM")
                 for food in seed.foods.values()}

        def invoke(tool, arguments):
            if tool in observed:
                rows = observed[tool]
                return {"records": rows} if tool in {"water.records.list", "indicators.manual.list"} else rows
            if tool == "diet.foods.search":
                return {"customFoods": [foods[arguments["keyword"]]]}
            if tool == "medication.plans.create":
                return {"id": 1}
            if tool == "media.upload":
                return {"mediaId": "med_" + "A" * 43}
            return {}

        mcp = Mock()
        mcp.invoke.side_effect = invoke
        emma.import_seed(mcp, seed)
        calls = mcp.invoke.call_args_list
        uploads = [(args[1]["purpose"], args[1]["filename"]) for args, _ in calls if args[0] == "media.upload"]
        self.assertEqual(uploads, [("diet", "A.jpg"), ("journey", "2026-11-01.jpg")])
        writes = Counter(args[0] for args, _ in calls)
        self.assertEqual(writes["diet.records.create"], 2)
        self.assertEqual(writes["weight.records.create"], 1)
        for tool in ("water.records.create", "indicators.manual.create", "medication.logs.create",
                     "diet.foods.custom.create"):
            self.assertEqual(writes[tool], 0)
        for args, _ in calls:
            if args[0] == "diet.records.create":
                self.assertEqual(args[1]["mediaIds"], ["med_" + "A" * 43])
                self.assertEqual(args[1]["remark"], "one bowl")

    def test_full_write_preflight_rejects_incompatible_gateway_before_first_write(self):
        seed = emma.build_seed(self.portfolio, emma.ANCHOR)
        cases = (
            ("indicators.manual.create", ("properties", "valueText"), {"format": "date"}, "format date"),
            ("indicators.manual.create", ("properties", "valueText"),
             {"format": "date-time"}, "format date-time"),
            ("indicators.manual.create", ("properties", "valueText"),
             {"format": "unrecognized"}, "unsupported format"),
            ("indicators.manual.create", ("properties", "valueText"), {"pattern": "^blue$"}, "pattern"),
            ("indicators.manual.create", ("properties", "valueText"), {"pattern": "["}, "invalid pattern"),
            ("health.profile.update", ("properties", "heightCm"), {"type": "string"}, "type"),
            ("water.records.create", ("properties", "amountMl"), {"maximum": 100}, "maximum"),
            ("water.records.create", ("properties", "amountMl"), {"minimum": 3000}, "minimum"),
            ("water.records.create", ("properties", "amountMl"), {"exclusiveMaximum": 100}, "exclusiveMaximum"),
            ("water.records.create", ("properties", "amountMl"), {"exclusiveMinimum": 3000}, "exclusiveMinimum"),
            ("media.upload", ("properties", "filename"), {"minLength": 300}, "minLength"),
            ("media.upload", ("properties", "contentBase64"), {"maxLength": 1}, "maxLength"),
            ("diet.records.create", ("properties", "mediaIds"), {"minItems": 2}, "minItems"),
            ("diet.records.create", ("properties", "mediaIds"), {"maxItems": 0}, "maxItems"),
            ("diet.records.create", ("properties", "mediaIds", "items"), {"type": "integer"}, "items type"),
            ("weight.records.create", ("properties", "photos", "items", "properties", "angle"),
             {"minLength": 10}, "nested properties"),
        )
        for tool, path, patch_schema, label in (*cases, ("diet.records.create", (), {}, "additionalProperties")):
            with self.subTest(tool=tool, constraint=label):
                mcp = emma.Mcp("https://gateway.invalid/mcp", "test-token")
                mcp.schemas = deepcopy(mcp.local_schemas)
                schema = mcp.schemas[tool]
                for key in path:
                    schema = schema[key]
                schema.update(patch_schema)
                if label == "additionalProperties":
                    del schema["properties"]["remark"]
                mcp.invoke = Mock(side_effect=lambda invoked, _:
                                  {"customFoods": []} if invoked == "diet.foods.search"
                                  else {"records": []} if invoked in {"indicators.manual.list", "water.records.list"}
                                  else [])
                expected = "gateway inputSchema"
                if tool == "indicators.manual.create":
                    expected += rf" at \$\.valueText: {label}"
                with self.assertRaisesRegex(emma.SeedError, expected):
                    emma.import_seed(mcp, seed)
                self.assertTrue(mcp.invoke.call_args_list)
                self.assertFalse(any(call.args[0] in mcp.local_schemas for call in mcp.invoke.call_args_list))

    def test_preflight_accepts_all_portfolio_indicator_dates_clocks_and_hex_colors(self):
        seed = emma.build_seed(self.portfolio, emma.ANCHOR)
        mcp = emma.Mcp("https://gateway.invalid/mcp", "test-token")
        mcp.schemas = deepcopy(mcp.local_schemas)
        tool = "indicators.manual.create"
        props = mcp.schemas[tool]["properties"]
        props["recordTime"]["format"] = "date-time"
        props["valueText"]["pattern"] = "^#[0-9A-F]{6}$"
        samples = [(tool, row) for row in seed.records["indicators"]]
        mcp.preflight(samples)
        self.assertEqual(mcp.write_samples, samples)

    def test_known_string_formats_validate_content(self):
        examples = (
            ("date", "2028-02-29", "2026-02-29"),
            ("date-time", "2026-11-01 08:23:00", "2026-11-01T25:23:00"),
            ("date-time", "2026-11-01T08:23:00.123-08:00", "2026-11-01"),
            ("email", "seed+tag@example.test", "seed example.test"),
            ("uri", "urn:example:emma", "relative/path"),
            ("url", "https://example.test/path", "https:///path"),
            ("uuid", "550e8400-e29b-41d4-a716-446655440000", "not-a-uuid"),
        )
        for name, valid, invalid in examples:
            with self.subTest(name=name, valid=valid):
                schema = {"type": "string", "format": name}
                self.assertIsNone(emma.schema_error(schema, valid))
                self.assertEqual(emma.schema_error(schema, invalid), f"$: format {name}")
        self.assertIsNone(emma.schema_error({"pattern": "F1E2"}, "#F1E2A2"))

    def test_boolean_is_rejected_as_integer_in_local_write_preflight(self):
        seed = emma.build_seed(self.portfolio, emma.ANCHOR)
        seed.records["water"][-1]["amountMl"] = True
        mcp = emma.Mcp("https://gateway.invalid/mcp", "test-token")
        mcp.schemas = deepcopy(mcp.local_schemas)
        mcp.invoke = Mock(side_effect=lambda tool, _:
                          {"customFoods": []} if tool == "diet.foods.search"
                          else {"records": []} if tool in {"indicators.manual.list", "water.records.list"}
                          else [])
        with self.assertRaisesRegex(emma.SeedError, r"local inputSchema at .*amountMl: type"):
            emma.import_seed(mcp, seed)
        self.assertFalse(any(call.args[0] in mcp.local_schemas for call in mcp.invoke.call_args_list))

    def test_auth_identity_gates_import(self):
        argv = ["--portfolio-dir", str(self.portfolio), "--expected-user-id", "17",
                "--expected-platform-id", "31"]
        mcp = emma.Mcp("https://gateway.invalid/mcp", "test-token", resolve="gateway.invalid:443:192.0.2.1")
        identity = {"email": " DEV@SHANMU.LTD ", "user_id": 17, "platform_id": 31}
        cases = (
            ("matching identity", identity, "200", None),
            ("wrong email", dict(identity, email="other@example.test"), "200", None),
            ("missing email", {"user_id": 17, "platform_id": 31}, "200", None),
            ("blank email", dict(identity, email="  "), "200", None),
            ("wrong user_id", dict(identity, user_id=16), "200", None),
            ("wrong platform_id", dict(identity, platform_id=30), "200", None),
            ("bool user_id", dict(identity, user_id=True), "200", None),
            ("non-200", identity, "401", None),
            ("endpoint unavailable", identity, "000", emma.SeedError("Auth user-context transport failed")),
        )
        for label, context, status, transport in cases:
            with self.subTest(label):
                mcp.tool = Mock()
                with patch.object(emma, "post", return_value=(json.dumps(context), status), side_effect=transport) as post, \
                     patch.object(emma, "connect", return_value=mcp), patch.object(mcp, "start"), \
                     patch.object(emma, "import_seed") as importer, patch.object(emma, "reconcile", return_value={}), \
                     redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                    self.assertEqual(emma.main(argv), 0 if label == "matching identity" else 1)
                post.assert_called_once_with("https://gateway.invalid/oauth2/user-context", "test-token",
                                             None, None, "gateway.invalid:443:192.0.2.1", "Auth user-context")
                if label == "matching identity":
                    importer.assert_called_once()
                else:
                    importer.assert_not_called()
                    mcp.tool.assert_not_called()

    def test_explicit_auth_url_requires_tls_for_remote_and_uses_own_resolve(self):
        mcp = emma.Mcp("https://gateway.invalid/mcp", "test-token", host="gateway.invalid")
        base = ["--portfolio-dir", "."]
        with patch.object(emma, "post") as post, self.assertRaisesRegex(emma.SeedError, "HTTPS is required"):
            emma.verify_identity(mcp, emma.parse_args(base + ["--auth-url", "http://auth.invalid"]))
        post.assert_not_called()
        context = {"email": " DEV@SHANMU.LTD ", "user_id": 17, "platform_id": 31}
        with patch.object(emma, "post", return_value=(json.dumps(context), "200")) as post:
            emma.verify_identity(mcp, emma.parse_args(base + [
                "--auth-url", "https://auth.invalid/auth", "--auth-resolve", "auth.invalid:443:192.0.2.2"]))
        post.assert_called_once_with("https://auth.invalid/auth/oauth2/user-context", "test-token",
                                     None, None, "auth.invalid:443:192.0.2.2", "Auth user-context")

    def test_cli_cannot_override_the_locked_account(self):
        with patch.object(emma, "connect") as connect, redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as failure:
                emma.main(["--portfolio-dir", str(self.portfolio), "--expected-email", "other@example.test"])
        self.assertEqual(failure.exception.code, 2)
        connect.assert_not_called()

    def test_verify_only_requires_auth_before_any_mcp_request(self):
        argv = ["--portfolio-dir", str(self.portfolio), "--verify-only",
                "--expected-user-id", "17", "--expected-platform-id", "31"]
        identity = {"email": " DEV@SHANMU.LTD ", "user_id": 17, "platform_id": 31}
        cases = (
            ("authorized", identity, "200", None),
            ("wrong account", {**identity, "email": "other@example.test"}, "200", None),
            ("wrong user", {**identity, "user_id": 18}, "200", None),
            ("wrong platform", {**identity, "platform_id": 32}, "200", None),
            ("Auth rejected", identity, "401", None),
            ("Auth unavailable", identity, "000", emma.SeedError("Auth user-context transport failed")),
        )
        for label, context, status, error in cases:
            with self.subTest(label), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                mcp = emma.Mcp("https://gateway.invalid/mcp", "test-token")
                calls = Mock()
                with patch.object(emma, "connect", return_value=mcp), \
                     patch.object(emma, "import_seed") as importer, \
                     patch.object(emma, "post", calls.auth), patch.object(mcp, "start", calls.start), \
                     patch.object(emma, "reconcile", calls.reconcile):
                    calls.auth.return_value = (json.dumps(context), status)
                    calls.auth.side_effect = error
                    calls.reconcile.return_value = {"ok": True}
                    self.assertEqual(emma.main(argv), 0 if label == "authorized" else 1)
                call_order = [call[0] for call in calls.mock_calls]
                self.assertEqual(call_order, ["auth", "start", "reconcile"] if label == "authorized" else ["auth"])
                importer.assert_not_called()

    def test_verify_only_reports_missing_records_without_writes(self):
        mcp = Mock()
        values = {
            "medication.logs.summary": {"takenDays": 0, "firstTakenDate": None},
            "diet.foods.search": {"customFoods": []},
            "water.records.list": {"records": []},
            "indicators.manual.list": {"records": []},
            "health.profile.get": {},
        }
        mcp.invoke.side_effect = lambda tool, *_: values.get(tool, [])
        output = io.StringIO()
        with patch.object(emma, "connect", return_value=mcp), patch.object(emma, "verify_identity"), \
             redirect_stdout(output):
            status = emma.main(["--portfolio-dir", str(self.portfolio), "--verify-only"])
        self.assertEqual(status, 1)
        result = json.loads(output.getvalue())
        self.assertFalse(result["ok"])
        self.assertEqual(result["records"]["indicators"]["matched"], 0)
        self.assertIn("ces-hi-2026-11-01", result["records"]["indicators"]["missingIds"])
        calls = {call.args[0] for call in mcp.invoke.call_args_list}
        self.assertEqual(calls, emma.READS)
        mcp.start.assert_called_once_with(emma.READS)


    def test_reconciliation_counts_matching_seed_records_and_attachments(self):
        seed = emma.build_seed(self.portfolio, emma.ANCHOR)
        rows = {tool: [dict(record, id=i) for i, record in enumerate(seed.records[kind], 1)]
                for kind, (_, tool) in emma.RECORD_TOOLS.items()}
        for row in rows["medication.logs.list"]:
            row["planId"] = 91
            row["medicationNameSnapshot"] = "Tirzepatide (Zepbound)"
        for row in rows["diet.records.list"]:
            row["photoCount"] = 1
        for row in rows["weight.records.list"]:
            row["photos"] = [{"angle": "FRONT"}] if row["localDate"] in seed.journey_photos else []
        regimen = {"doseAmount": 5, "doseUnit": "MG", "route": "SUBCUTANEOUS", "frequencyType": "WEEKLY",
                   "effectiveDate": "2026-11-01", "frequencyConfig": {"weekday": "周日"}}
        plan = {"clientRecordId": "emma-plan", "id": "91", "medicationName": "Tirzepatide (Zepbound)",
                "medicationCategory": "GLP1", "startDate": "2026-11-01", "status": "ACTIVE",
                "activeVersion": regimen}
        values = {
            "medication.logs.summary": {"takenDays": 9, "firstTakenDate": "2026-11-01"},
            "health.urine.snapshot": [{"code": "HI", "value": "#F1E2A2"}],
            "medication.plans.list": [plan],
            "health.goals.get": seed.goal_requests(),
            "health.profile.get": {"heightCm": "162.56", "weightKg": "62.00"},
            **rows,
            "water.records.list": {"records": rows["water.records.list"]},
            "indicators.manual.list": {"records": rows["indicators.manual.list"]},
        }
        foods = {food["name"]: food for food in seed.foods.values()}

        def invoke(tool, arguments=None):
            if tool == "diet.foods.search":
                return {"customFoods": [foods[arguments["keyword"]]]}
            if tool == "health.urine.trends":
                return [{"recordId": str(row["id"])} for row in rows["indicators.manual.list"]
                        if row["indicatorCode"] == arguments["code"]
                        and row["localDate"][:7] == arguments["date"][:7]]
            return values[tool]

        mcp = Mock()
        mcp.invoke.side_effect = invoke
        report = emma.reconcile(mcp, seed)
        self.assertTrue(report["ok"])
        self.assertEqual(report["records"]["indicators"]["matched"], 168)
        self.assertEqual(report["urineTrends"]["HI"], {"expected": 56, "matched": 56})
        self.assertEqual(report["medicationPlan"]["matched"], 1)
        self.assertEqual(report["attachments"]["dietWithPhotos"], 237)
        self.assertEqual(report["attachments"]["journeyWithFrontPhotos"], 49)
        self.assertIn("cannot compare image bytes", report["attachments"]["verificationScope"])

        meal = rows["diet.records.list"][0]
        water = rows["water.records.list"][0]
        journey = rows["weight.records.list"][0]
        dose = rows["medication.logs.list"][0]
        numeric, _, color = rows["indicators.manual.list"][:3]

        equivalent_time = meal["recordTime"].replace("T", " ") + ".000"
        with patch.dict(meal, {"recordTime": equivalent_time, "carbs": meal["carbs"] + 1e-8}):
            self.assertTrue(emma.reconcile(mcp, seed)["ok"])

        cases = {
            "diet": (meal, {"name": "Wrong dish", "dietPeriod": "DINNER",
                            "localDate": "2026-11-02", "recordTime": "2026-11-01T18:45:00",
                            "calories": 1234, "proteins": 0, "carbs": 100, "fats": 100, "photoCount": 0}),
            "water": (water, {"amountMl": 12, "localDate": "2026-11-02",
                              "recordTime": "2026-11-01T11:00:00"}),
            "journey": (journey, {"weightKg": 123, "photos": [{"angle": "SIDE"}]}),
            "indicators": (numeric, {"indicatorCode": "KET", "valueNum": 123}),
            "dose": (dose, {"planId": 92, "actualDoseAmount": 1, "actualDoseUnit": "ML"}),
        }
        checks = [(kind, row, field, bad_value) for kind, (row, changes) in cases.items()
                  for field, bad_value in changes.items()]
        no_photo = rows["weight.records.list"][-1]
        self.assertEqual(no_photo["photos"], [])
        checks.extend([
            ("indicators", color, "valueText", "#FFFFFF"),
            ("indicators", color, "valueNum", 1),
            ("indicators", color, "sourceType", "USER_MANUAL"),
            ("dose", dose, "medicationNameSnapshot", "Wrong drug"),
            ("dose", dose, "status", "SKIPPED"),
            ("dose", dose, "route", "ORAL"),
            ("diet", meal, "photoCount", 2),
            ("journey", journey, "photos", [{"angle": "FRONT"}, {"angle": "SIDE"}]),
            ("journey", no_photo, "photos", [{"angle": "FRONT"}]),
        ])
        for kind, row, field, bad_value in checks:
            with self.subTest(kind=kind, field=field):
                client_id = row["clientRecordId"]
                with patch.dict(row, {field: bad_value}):
                    report = emma.reconcile(mcp, seed)
                self.assertFalse(report["ok"])
                self.assertEqual(report["records"][kind]["mismatchedIds"], [client_id])
                self.assertEqual(report["records"][kind]["mismatchedFields"], {client_id: [field]})
                self.assertEqual(report["records"][kind]["matched"], len(seed.records[kind]) - 1)
                if kind == "indicators":
                    self.assertEqual(sum(item["matched"] for item in report["urineTrends"].values()), 167)

        plan_changes = [
            (plan, "medicationName", "Wrong drug", "medicationName"),
            (plan, "medicationCategory", "OTHER", "medicationCategory"),
            (plan, "startDate", "2026-11-02", "startDate"),
            (plan, "activeVersion", None, "activeVersion"),
            (plan, "activeVersion", {}, "activeVersion"),
            (plan, "status", "PAUSED", "status"),
            (regimen, "effectiveDate", "2026-11-02", "activeVersion.effectiveDate"),
            (regimen, "doseAmount", 2.5, "activeVersion.doseAmount"),
            (regimen, "doseUnit", "ML", "activeVersion.doseUnit"),
            (regimen, "route", "ORAL", "activeVersion.route"),
            (regimen, "frequencyType", "DAILY", "activeVersion.frequencyType"),
            (regimen, "frequencyConfig", {}, "activeVersion.frequencyConfig.weekday"),
            (regimen, "frequencyConfig", {"weekday": "周一"}, "activeVersion.frequencyConfig.weekday"),
        ]
        for target, field, value, expected_field in plan_changes:
            with self.subTest(planField=expected_field), patch.dict(target, {field: value}):
                output = io.StringIO()
                with patch.object(emma, "connect", return_value=mcp), patch.object(emma, "verify_identity"), \
                     redirect_stdout(output):
                    self.assertEqual(emma.main(["--portfolio-dir", str(self.portfolio), "--verify-only"]), 1)
                report = json.loads(output.getvalue())
                self.assertFalse(report["ok"])
                self.assertEqual(report["medicationPlan"]["matched"], 0)
                self.assertEqual(report["medicationPlan"]["mismatchedFields"], [expected_field])
                self.assertEqual(report["records"]["dose"]["matched"], 0)

        raw_profile = values["health.profile.get"]
        for height, weight in (("162.56cm", "62kg"), (" 162.56 CM ", "62 Kg   ")):
            with self.subTest(height=height, weight=weight), patch.dict(raw_profile, {
                "heightCm": height, "weightKg": weight,
            }):
                self.assertTrue(emma.reconcile(mcp, seed)["ok"])
        for field, bad_value in (("heightCm", "61.5"), ("weightKg", "61.5"),
                                 ("heightCm", "64in"), ("weightKg", "136lb"),
                                 ("heightCm", "162.56kg"), ("weightKg", "62cm"),
                                 ("heightCm", "unknown cm"), ("weightKg", "kg")):
            with self.subTest(profileField=field, actual=bad_value), patch.dict(raw_profile, {field: bad_value}):
                report = emma.reconcile(mcp, seed)
                self.assertFalse(report["ok"])
                self.assertEqual(report["profile"]["mismatchedFields"], [field])
        for goal in values["health.goals.get"]:
            with self.subTest(goal=goal["goalType"]), patch.dict(goal, {"targetValue": 51}):
                report = emma.reconcile(mcp, seed)
                self.assertFalse(report["ok"])
                self.assertEqual(report["goals"]["mismatchedFields"], [goal["goalType"]])

        for empty_snapshot in (None, [], [{"code": "HI", "value": None}]):
            with self.subTest(snapshot=empty_snapshot):
                with patch.dict(values, {"health.urine.snapshot": empty_snapshot}):
                    report = emma.reconcile(mcp, seed)
                self.assertFalse(report["ok"])
                self.assertFalse(report["urineSnapshot"]["present"])

        with patch.dict(values, {"medication.plans.list": [{"clientRecordId": "other", "id": 91}]}):
            report = emma.reconcile(mcp, seed)
        self.assertFalse(report["ok"])
        self.assertFalse(report["medicationPlan"]["found"])


def media_schema():
    return {
        "type": "object",
        "properties": {"purpose": {"type": "string", "enum": ["diet", "journey"]},
                       "contentBase64": {"type": "string"}, "filename": {"type": "string"}},
        "required": ["purpose", "contentBase64"],
    }


class DiscoveryTest(unittest.TestCase):
    def gateway(self, tool, schema):
        scopes = emma.catalog_scopes(emma.load_catalog())
        client = emma.Mcp("https://gateway.invalid/mcp", "test-token")
        search = {"catalogVersion": "fixture", "items": [
            {"tool": name, "requiredScope": scope, "authorized": True,
             "inputSchema": schema if name == tool else None}
            for name, scope in scopes.items()
        ]}
        client.rpc = Mock(side_effect=[
            {"serverInfo": {"version": "0.9.1"}}, None, {"structuredContent": search}
        ])
        return client

    def test_gateway_preflight_accepts_compatible_schema_expansion(self):
        schema = media_schema()
        schema["properties"]["optionalMetadata"] = {"type": "string"}
        schema["properties"]["purpose"]["enum"].append("other")
        client = self.gateway("media.upload", schema)
        client.start({"media.upload"})
        self.assertEqual(client.catalog_version, "fixture")

    def test_gateway_preflight_rejects_breaking_input_schema_before_mutations(self):
        def remove_property(schema):
            del schema["properties"]["contentBase64"]

        def add_requirement(schema):
            schema["properties"]["checksum"] = {"type": "string"}
            schema["required"].append("checksum")

        def narrow_enum(schema):
            schema["properties"]["purpose"]["enum"].remove("journey")

        def remove_enum(schema):
            del schema["properties"]["purpose"]["enum"]

        for change, error in [(remove_property, "missing properties contentBase64"),
                              (add_requirement, "required fields"), (narrow_enum, "enum values"),
                              (remove_enum, "enum values")]:
            with self.subTest(change=change.__name__):
                schema = media_schema()
                change(schema)
                client = self.gateway("media.upload", schema)
                with self.assertRaisesRegex(emma.SeedError, rf"media\.upload: .*{error}"):
                    client.start({"media.upload"})
                tool_calls = [args[1]["name"] for args, _ in client.rpc.call_args_list
                              if args[0] == "tools/call"]
                self.assertEqual(tool_calls, ["search"])

    def test_gateway_preflight_rejects_hi_number_requirement(self):
        schema = {"type": "object", "properties": {
            name: {} for name in ("clientRecordId", "localDate", "recordTime", "indicatorCode",
                                 "sourceType", "valueNum", "valueText")},
            "anyOf": [{"required": ["valueNum"]}]}
        schema["properties"]["sourceType"]["enum"] = ["MCP_AGENT"]
        tool = "indicators.manual.create"
        with self.assertRaisesRegex(emma.SeedError, "required fields"):
            self.gateway(tool, schema).start({tool})


class TransportTest(unittest.TestCase):
    def connect(self, endpoint, environment="dev", resolve=None):
        argv = ["--portfolio-dir", ".", "--token", "test-token",
                "--endpoint", endpoint, "--environment", environment]
        if resolve:
            argv += ["--resolve", resolve]
        with patch.dict(os.environ, {}, clear=True):
            return emma.connect(emma.parse_args(argv))

    def test_http_rejected_for_remote_dev_and_prod(self):
        for environment in ("dev", "prod"):
            for host in ("gateway.invalid", "120.79.214.83", "localhost.invalid", "127.0.0.2"):
                with self.subTest(environment=environment, host=host):
                    with self.assertRaisesRegex(emma.SeedError, "HTTPS is required"):
                        self.connect(f"http://{host}/mcp", environment)

    def test_http_allows_loopback_but_rejects_resolve_override(self):
        for environment in ("dev", "prod"):
            for host in ("127.0.0.1", "localhost", "[::1]"):
                with self.subTest(environment=environment, host=host):
                    endpoint = f"http://{host}/mcp"
                    self.assertEqual(self.connect(endpoint, environment).endpoint, endpoint)
                    with self.assertRaisesRegex(emma.SeedError, "HTTPS is required"):
                        self.connect(endpoint, environment, f"{host}:80:192.0.2.1")

    def test_https_allows_remote_resolve(self):
        endpoint = "https://gateway.invalid/mcp"
        resolve = "gateway.invalid:443:120.79.214.83"
        for environment in ("dev", "prod"):
            client = self.connect(endpoint, environment, resolve)
            self.assertEqual((client.endpoint, client.resolve), (endpoint, resolve))

    def test_mcp_curl_envelope_and_authorization(self):
        requests = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                requests.append((self.path, self.headers["Host"], self.headers["Authorization"], data))
                method = data["method"]
                if method == "notifications/initialized":
                    self.send_response(202)
                    self.end_headers()
                    return
                if method == "initialize":
                    result = {"serverInfo": {"version": "0.9.1"}}
                elif data["params"]["name"] == "search":
                    result = {"structuredContent": {
                        "catalogVersion": "fixture-version",
                        "items": [{"tool": tool, "requiredScope": scope, "authorized": True,
                                   "inputSchema": media_schema() if tool == "media.upload" else None}
                                  for tool, scope in emma.catalog_scopes(emma.load_catalog()).items()],
                    }}
                else:
                    result = {"structuredContent": {"status": 200, "body": {"mediaId": "fixture"}}}
                response = json.dumps({"jsonrpc": "2.0", "id": data["id"], "result": result})
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(f"event: message\ndata: {response}\n\n".encode())

        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever)
            thread.start()
            try:
                mcp = emma.Mcp(f"http://localhost:{server.server_port}/mcp", "test-token",
                              "edge.invalid")
                mcp.start({"media.upload"})
                arguments = {"filename": '公益"img.jpg', "purpose": "diet",
                             "contentBase64": base64.b64encode(b"fixture image").decode("ascii")}
                self.assertEqual(mcp.invoke("media.upload", arguments), {"mediaId": "fixture"})
            finally:
                server.shutdown()
                thread.join()
        self.assertEqual([item[3]["method"] for item in requests],
                         ["initialize", "notifications/initialized", "tools/call", "tools/call"])
        path, host, auth, request = requests[-1]
        self.assertEqual((path, host, auth), ("/mcp", "edge.invalid", "Bearer test-token"))
        self.assertEqual(request["params"]["arguments"], {
            "arguments": arguments, "tool": "media.upload", "catalogVersion": "fixture-version",
        })


if __name__ == "__main__":
    unittest.main()
