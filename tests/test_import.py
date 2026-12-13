import json
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs

from fastapi.testclient import TestClient

from api.app import app
from api.server import MAX_IMPORT_BYTES
from ingest.geojson import read_geojson
from ingest.overpass import MOSCOW_QUERY, OVERPASS_URL

from storage_test_support import configure_test_repository


TESTS = Path(__file__).resolve().parent


class TestImport(unittest.TestCase):

    def setUp(self):
        configure_test_repository(self)
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def request(self, method, path, body=None, user="import-user", headers=None):
        request_headers = {"X-User-Id": user} if user is not None else {}
        request_headers.update(headers or {})
        response = self.client.request(method, path, json=body, headers=request_headers)
        return response.status_code, response.json(), response.headers.get("set-cookie")

    def test_import_mixed_geojson_and_list_by_owner(self):
        payload = read_geojson(TESTS / "geojson_import_fixture.geojson")
        status, report, _ = self.request("POST", "/import?format=geojson", payload)
        self.assertEqual(status, 200)
        self.assertEqual(report["imported"], 2)
        self.assertEqual([entry["index"] for entry in report["errors"]], [1])

        _, saved, _ = self.request("GET", "/polygons")
        self.assertEqual(saved["count"], 2)
        by_type = {row["geometry"]["type"]: row for row in saved["polygons"]}
        self.assertEqual(set(by_type), {"Polygon", "MultiPolygon"})
        polygon = by_type["Polygon"]
        self.assertEqual(polygon["properties"]["zone"], "A")
        self.assertEqual(polygon["name"], "Тестовый район")
        self.assertEqual(len(polygon["geometry"]["coordinates"]), 2)
        _, other_owner, _ = self.request("GET", "/polygons", user="other")
        self.assertEqual(other_owner["count"], 0)

    def test_import_moscow_snapshot(self):
        source = TESTS.parent / "benchmarks/data/moscow_districts.geojson"
        data = read_geojson(source)
        status, report, _ = self.request("POST", "/import", data)
        self.assertEqual(status, 200)
        self.assertEqual(report, {"imported": 132, "errors": []})

    def test_invalid_coordinates_and_properties_are_reported(self):
        source = read_geojson(TESTS / "geojson_import_fixture.geojson")
        polygon = source["features"][0]["geometry"]
        malformed = {"type": "Polygon", "coordinates": {"wrong": []}}
        data = {"type": "FeatureCollection", "features": [
            {"type": "Feature", "properties": [], "geometry": polygon},
            {"type": "Feature", "properties": {}, "geometry": malformed},
            {"type": "Feature", "properties": {"tag": "\0"}, "geometry": polygon},
            {"type": "Feature", "properties": None, "geometry": polygon},
        ]}
        status, report, _ = self.request("POST", "/import", data)
        self.assertEqual(status, 200)
        self.assertEqual(report["imported"], 1)
        self.assertEqual([entry["index"] for entry in report["errors"]], [0, 1, 2])
        _, saved, _ = self.request("GET", "/polygons")
        self.assertEqual(saved["polygons"][0]["name"], "Полигон 4")

    def test_rejects_non_collection(self):
        status, report, _ = self.request("POST", "/import", {"type": "Point"})
        self.assertEqual(status, 400)
        self.assertIn("FeatureCollection", report["error"])

    def test_empty_collection_succeeds(self):
        status, report, _ = self.request("POST", "/import", {"type": "FeatureCollection", "features": []})
        self.assertEqual((status, report), (200, {"imported": 0, "errors": []}))

    def test_rejects_oversized_request(self):
        status, _, _ = self.request(
            "POST", "/import", headers={"Content-Length": str(MAX_IMPORT_BYTES + 1)}
        )
        self.assertEqual(status, 413)

    def test_import_sets_cookie_for_new_user(self):
        payload = read_geojson(TESTS / "geojson_import_fixture.geojson")
        status, report, cookie = self.request("POST", "/import", payload, user=None)
        self.assertEqual((status, report["imported"]), (200, 2))
        self.assertTrue(cookie.startswith("ps_uid="))
        cookie = cookie.split(";", 1)[0]
        _, saved, _ = self.request("GET", "/polygons", user=None, headers={"Cookie": cookie})
        self.assertEqual(saved["count"], 2)

    @patch("ingest.overpass.urllib.request.urlopen")
    def test_overpass_import_sends_query_and_preserves_hole(self, urlopen):
        raw = (TESTS / "overpass_import_fixture.json").read_bytes()
        urlopen.return_value.__enter__.return_value.read.return_value = raw

        status, report, _ = self.request("POST", "/import?format=overpass", {"query": MOSCOW_QUERY})
        self.assertEqual((status, report), (200, {"imported": 1, "errors": []}))
        sent = urlopen.call_args.args[0]
        self.assertEqual(sent.full_url, OVERPASS_URL)
        self.assertEqual(sent.get_method(), "POST")
        self.assertEqual(parse_qs(sent.data.decode("ascii")), {"data": [MOSCOW_QUERY]})
        self.assertGreater(urlopen.call_args.kwargs["timeout"], 0)

        _, saved, _ = self.request("GET", "/polygons")
        record = saved["polygons"][0]
        self.assertEqual(record["properties"]["osm_id"], 1)
        self.assertEqual(len(record["geometry"]["coordinates"]), 2)
        _, hole, _ = self.request("POST", "/query/point-in-polygon", {"point": [37.65, 55.75]})
        self.assertEqual(hole["matching_count"], 0)

    @patch("ingest.overpass.urllib.request.urlopen", side_effect=TimeoutError)
    def test_overpass_timeout_is_reported_without_importing(self, urlopen):
        status, report, _ = self.request("POST", "/import?format=overpass", {"query": MOSCOW_QUERY})
        self.assertEqual(status, 502)
        self.assertIn("Overpass", report["error"])
        _, saved, _ = self.request("GET", "/polygons")
        self.assertEqual(saved["count"], 0)

    @patch("ingest.overpass.urllib.request.urlopen")
    def test_overpass_incomplete_response_is_not_imported(self, urlopen):
        path = TESTS / "overpass_import_fixture.json"
        partial = json.loads(path.read_bytes())
        partial["remark"] = "runtime error: timeout"
        urlopen.return_value.__enter__.return_value.read.return_value = json.dumps(partial).encode("utf-8")

        status, _, _ = self.request("POST", "/import?format=overpass", {"query": MOSCOW_QUERY})
        self.assertEqual(status, 502)
        _, saved, _ = self.request("GET", "/polygons")
        self.assertEqual(saved["count"], 0)

    @patch("ingest.overpass.urllib.request.urlopen")
    def test_missing_query_and_unknown_format_do_not_call_overpass(self, urlopen):
        self.assertEqual(self.request("POST", "/import?format=overpass", {"query": " "})[0], 400)
        self.assertEqual(self.request("POST", "/import?format=wkt", {"query": MOSCOW_QUERY})[0], 400)
        urlopen.assert_not_called()
