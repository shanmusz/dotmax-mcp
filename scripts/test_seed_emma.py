import base64
from collections import Counter
from contextlib import redirect_stdout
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
                photo = {"date": day, "file": file, "caption": "Test caption"}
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

    def test_dates_slot_ids_and_partial_day_preserve_cronjob_contract(self):
        seed = emma.build_seed(self.portfolio, emma.ANCHOR)
        self.assertEqual(seed.records["indicators"][0]["clientRecordId"], "ces-uuncr-2026-11-01")
        self.assertEqual(seed.records["indicators"][1]["clientRecordId"], "ces-ket-2026-11-01")
        self.assertEqual(seed.records["journey"][0]["clientRecordId"], "ces-journey-2026-11-01")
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
                return {"mediaId": f"media-{arguments['filename']}"}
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
                self.assertEqual(args[1]["mediaIds"], ["media-A.jpg"])
                self.assertEqual(args[1]["remark"], "one bowl")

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
        with patch.object(emma, "connect", return_value=mcp), redirect_stdout(output):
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
        for row in rows["diet.records.list"]:
            row["photoCount"] = 1
        for row in rows["weight.records.list"]:
            row["photos"] = [{"angle": "FRONT"}] if row["localDate"] in seed.journey_photos else []
        values = {
            "medication.logs.summary": {"takenDays": 9, "firstTakenDate": "2026-11-01"},
            "health.urine.snapshot": {"HI": {"valueText": "#F1E2A2"}},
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
        self.assertEqual(report["attachments"], {"dietWithPhotos": 237, "journeyWithPhotos": 49})


class TransportTest(unittest.TestCase):
    def test_mcp_curl_envelope_authorization_and_resolve(self):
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
                        "items": [{"tool": tool, "requiredScope": scope, "authorized": True}
                                  for tool, scope in emma.catalog_scopes().items()],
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
                mcp = emma.Mcp(f"http://gateway.invalid:{server.server_port}/mcp", "test-token",
                              "edge.invalid", f"gateway.invalid:{server.server_port}:127.0.0.1")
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
