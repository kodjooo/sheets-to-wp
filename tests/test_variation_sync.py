import os
import sys
import unittest
from unittest.mock import patch
import types

RUN_DIR = os.path.join(os.path.dirname(__file__), "..", "run")
if RUN_DIR not in sys.path:
    sys.path.insert(0, RUN_DIR)

# Локальный stub, чтобы тест не зависел от установленного пакета woocommerce.
if "woocommerce" not in sys.modules:
    woocommerce_stub = types.ModuleType("woocommerce")
    class _APIStub:  # noqa: D401
        def __init__(self, *args, **kwargs):
            pass
    woocommerce_stub.API = _APIStub
    sys.modules["woocommerce"] = woocommerce_stub

sys.modules.pop("_1_google_loader", None)

google_loader_stub = types.ModuleType("_1_google_loader")
def _load_config_stub():
    return {
        "wp_url": "https://example.test",
        "consumer_key": "ck",
        "consumer_secret": "cs",
        "wcapi_timeout_sec": "10",
        "wcapi_max_attempts": "2",
        "wcapi_base_delay_sec": "0.1",
    }
google_loader_stub.load_config = _load_config_stub
sys.modules["_1_google_loader"] = google_loader_stub

sys.modules.pop("_6_create_variations", None)

from _6_create_variations import sync_variations_by_ids, reapply_price_schedules


class _FakeResponse:
    def __init__(self, status_code=200, json_data=None):
        self.status_code = status_code
        self._json_data = json_data if json_data is not None else {}

    def json(self):
        return self._json_data

    def raise_for_status(self):
        return None


class VariationSyncTests(unittest.TestCase):
    @patch("_6_create_variations._wcapi_request_with_retry")
    def test_sync_variations_updates_creates_and_deletes(self, mock_wcapi):
        calls = []

        def side_effect(method, endpoint, payload=None):
            calls.append((method, endpoint, payload))

            if method == "GET" and endpoint == "products/100":
                return _FakeResponse(
                    json_data={"attributes": [{"id": 9, "name": "Distance"}]}
                )
            if method == "GET" and endpoint == "products/100/variations?per_page=100&page=1":
                return _FakeResponse(
                    json_data=[
                        {"id": 11, "regular_price": "10", "attributes": [{"id": 9, "option": "5 km"}]},
                        {"id": 22, "regular_price": "20", "attributes": [{"id": 9, "option": "10 km"}]},
                    ]
                )
            if method == "GET" and endpoint == "products/100/variations?per_page=100&page=2":
                return _FakeResponse(json_data=[])
            if method == "PUT" and endpoint == "products/100/variations/11":
                return _FakeResponse(json_data={"id": 11})
            if method == "POST" and endpoint == "products/100/variations":
                return _FakeResponse(json_data={"id": 33})
            if method == "DELETE" and endpoint == "products/100/variations/22":
                return _FakeResponse(json_data={"id": 22, "deleted": True})
            raise AssertionError(f"Unexpected call: {method} {endpoint} {payload}")

        mock_wcapi.side_effect = side_effect

        mapping = sync_variations_by_ids(
            100,
            [
                {
                    "row_index": 5001,
                    "existing_variation_id": "11",
                    "regular_price": "15",
                    "attributes": [{"name": "Distance", "option": "5 km"}],
                },
                {
                    "row_index": 5002,
                    "existing_variation_id": "",
                    "regular_price": "25",
                    "attributes": [{"name": "Distance", "option": "21 km"}],
                },
            ],
        )

        self.assertEqual(mapping[5001], 11)
        self.assertEqual(mapping[5002], 33)
        self.assertIn(("PUT", "products/100/variations/11", {"regular_price": "15", "attributes": [{"id": 9, "option": "5 km"}]}), calls)
        self.assertIn(("DELETE", "products/100/variations/22", {"force": True}), calls)

    @patch("_6_create_variations._wcapi_request_with_retry")
    def test_sync_variations_keeps_explicit_ids_when_attributes_change(self, mock_wcapi):
        class DummyResponse:
            def __init__(self, payload):
                self._payload = payload
                self.status_code = 200
                self.text = ""

            def raise_for_status(self):
                return None

            def json(self):
                return self._payload

        calls = []

        def side_effect(method, endpoint, payload=None):
            calls.append((method, endpoint, payload))
            if method == "GET" and endpoint == "products/100":
                return DummyResponse({"attributes": [{"id": 9, "name": "Distance"}]})
            if method == "GET" and endpoint == "products/100/variations?per_page=100&page=1":
                # Изменение полей не должно менять ID или переносить комиссию.
                return DummyResponse(
                    [
                        {"id": 11, "regular_price": "10", "attributes": [{"id": 9, "option": "5 km"}]},
                        {"id": 22, "regular_price": "20", "attributes": [{"id": 9, "option": "10 km"}]},
                    ]
                )
            if method == "GET" and endpoint == "products/100/variations?per_page=100&page=2":
                return DummyResponse([])
            if method == "DELETE":
                return DummyResponse({})
            if method == 'PUT':
                return DummyResponse({'id':int(endpoint.rsplit('/',1)[1])})
            if method == 'POST':
                self.fail(f"Unexpected mutation call {method} {endpoint} {payload}")
            raise AssertionError(f"Unexpected call: {method} {endpoint}")

        mock_wcapi.side_effect = side_effect

        mapping = sync_variations_by_ids(
            100,
            [
                {
                    "row_index": 2,
                    "existing_variation_id": "22",
                    "regular_price": "10",
                    "attributes": [{"name": "Distance", "option": "5 km"}],
                },
                {
                    "row_index": 3,
                    "existing_variation_id": "11",
                    "regular_price": "20",
                    "attributes": [{"name": "Distance", "option": "10 km"}],
                },
            ],
        )

        self.assertEqual(mapping, {2: 22, 3: 11})
        self.assertFalse(any(c[0] == 'DELETE' for c in calls))

    @patch("_6_create_variations._wcapi_request_with_retry")
    def test_sync_variations_attribute_name_is_case_insensitive(self, mock_wcapi):
        class DummyResponse:
            def __init__(self, payload):
                self._payload = payload
                self.status_code = 200
                self.text = ""

            def raise_for_status(self):
                return None

            def json(self):
                return self._payload

        calls = []

        def side_effect(method, endpoint, payload=None):
            calls.append((method, endpoint, payload))
            if method == "GET" and endpoint == "products/100":
                return DummyResponse({"attributes": [{"id": 1, "name": "Running"}]})
            if method == "GET" and endpoint == "products/100/variations?per_page=100&page=1":
                return DummyResponse([])
            if method == "POST" and endpoint == "products/100/variations":
                return DummyResponse({"id": 777})
            raise AssertionError(f"Unexpected call: {method} {endpoint} {payload}")

        mock_wcapi.side_effect = side_effect

        mapping = sync_variations_by_ids(
            100,
            [
                {
                    "row_index": 10,
                    "existing_variation_id": "",
                    "regular_price": "15",
                    "attributes": [{"name": "RUnning", "option": "Walk"}],
                }
            ],
        )

        self.assertEqual(mapping, {10: 777})
        self.assertIn(
            ("POST", "products/100/variations", {"regular_price": "15", "attributes": [{"id": 1, "option": "Walk"}]}),
            calls,
        )


    @patch("_6_create_variations._wcapi_request_with_retry")
    def test_price_schedule_put_issued_even_when_variation_unchanged(self, mock_wcapi):
        calls = []

        def side_effect(method, endpoint, payload=None):
            calls.append((method, endpoint, payload))
            if method == "GET" and endpoint == "products/100":
                return _FakeResponse(json_data={"attributes": [{"id": 9, "name": "Distance"}]})
            if method == "GET" and endpoint == "products/100/variations?per_page=100&page=1":
                # вариация уже полностью соответствует строке (цена+атрибуты совпадают)
                return _FakeResponse(json_data=[
                    {"id": 11, "regular_price": "15", "attributes": [{"id": 9, "option": "5 km"}]},
                ])
            if method == "GET" and endpoint == "products/100/variations?per_page=100&page=2":
                return _FakeResponse(json_data=[])
            if method == "PUT" and endpoint == "products/100/variations/11":
                return _FakeResponse(json_data={"id": 11})
            raise AssertionError(f"Unexpected call: {method} {endpoint} {payload}")

        mock_wcapi.side_effect = side_effect

        schedule = [{"datetime": "2026-07-20 18:00", "price": "20.00"}]
        mapping = sync_variations_by_ids(
            100,
            [{
                "row_index": 7,
                "existing_variation_id": "11",
                "regular_price": "15",
                "attributes": [{"name": "Distance", "option": "5 km"}],
                "price_schedule": schedule,
            }],
        )

        self.assertEqual(mapping[7], 11)
        # несмотря на то, что цена/атрибуты не менялись, расписание всё равно применяется
        self.assertIn(
            ("PUT", "products/100/variations/11", {"miss_events": {"price_schedule": schedule}}),
            calls,
        )


    @patch("_6_create_variations._wcapi_request_with_retry")
    def test_reapply_price_schedules_matches_current_variations_by_attributes(self, mock_wcapi):
        calls = []
        schedule = [{"datetime": "2026-07-20 18:00", "price": "15.00"}]

        def side_effect(method, endpoint, payload=None):
            calls.append((method, endpoint, payload))
            if method == "GET" and endpoint == "products/200/variations?per_page=100&page=1&lang=en":
                # текущие (стабильные после WPML) вариации с ДРУГИМИ ID, чем во время прохода
                return _FakeResponse(json_data=[
                    {"id": 900, "regular_price": "10", "attributes": [{"id": 9, "option": "5 km"}]},
                    {"id": 901, "regular_price": "10", "attributes": [{"id": 9, "option": "10 km"}]},
                ])
            if method == "GET" and endpoint == "products/200/variations?per_page=100&page=2&lang=en":
                return _FakeResponse(json_data=[])
            if method == "PUT" and endpoint == "products/200/variations/900?lang=en":
                return _FakeResponse(json_data={"id": 900})
            raise AssertionError(f"Unexpected call: {method} {endpoint} {payload}")

        mock_wcapi.side_effect = side_effect

        # запись с расписанием только для «5 km»; ID вариации из прохода (999) уже неактуален
        entries = [
            {"existing_variation_id": "999", "attributes": [{"name": "Distance", "option": "5 km"}],
             "price_schedule": schedule},
            {"existing_variation_id": "998", "attributes": [{"name": "Distance", "option": "10 km"}],
             "price_schedule": []},
        ]
        reapply_price_schedules(200, entries, lang="en")

        # PUT ушёл на ТЕКУЩУЮ вариацию 900 (сматчилась по option «5 km»), не на устаревший 999
        self.assertIn(
            ("PUT", "products/200/variations/900?lang=en", {"miss_events": {"price_schedule": schedule}}),
            calls,
        )
        # для «10 km» расписания нет → PUT не делаем
        self.assertFalse(any(c[0] == "PUT" and "901" in c[1] for c in calls))


if __name__ == "__main__":
    unittest.main()
