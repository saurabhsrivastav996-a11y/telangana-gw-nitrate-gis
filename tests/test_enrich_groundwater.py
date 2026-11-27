import csv
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pystac

from scripts.enrich_groundwater import (
    OpenMeteoClient,
    Sentinel2Client,
    _utm_circle,
    enrich_file,
    enrich_row,
    precipitation_window,
    select_nearest_scene,
    sentinel_window,
)


class MockResponse:
    def __init__(self, value):
        self.value = value

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return json.dumps(self.value).encode("utf-8")


class FakeSearch:
    def __init__(self, items):
        self._items = items

    def items(self):
        return iter(self._items)


class FakeCatalog:
    def __init__(self, items):
        self._items = items
        self.search_arguments = None

    def search(self, **kwargs):
        self.search_arguments = kwargs
        return FakeSearch(self._items)


class GroundwaterEnrichmentTests(unittest.TestCase):
    def test_enrichment_filters_use_actual_source_date_and_well_names(self):
        rows = [
            {
                "source_file": "cgwb.csv",
                "sample_id": "keep-1",
                "well_name": "Aliabad",
                "sample_timestamp": "2021-05-30T08:00:00",
            },
            {
                "source_file": "cgwb.csv",
                "sample_id": "keep-2",
                "well_name": "Amberpet-PZ",
                "sample_timestamp": "2021-05-30",
            },
            {
                "source_file": "cgwb.csv",
                "sample_id": "wrong-well",
                "well_name": "Other",
                "sample_timestamp": "2021-05-30",
            },
            {
                "source_file": "cgwb.csv",
                "sample_id": "wrong-date",
                "well_name": "Aliabad",
                "sample_timestamp": "2019-05-30",
            },
            {
                "source_file": "seasonal.csv",
                "sample_id": "wrong-source",
                "well_name": "Aliabad",
                "sample_timestamp": "2021-05-30",
            },
            {
                "source_file": "cgwb.csv",
                "sample_id": "undated",
                "well_name": "Aliabad",
                "sample_timestamp": "",
            },
        ]
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            source = root / "observations.csv"
            output = root / "enriched.csv"
            with source.open("w", newline="", encoding="utf-8") as handle:
                writer = csv.DictWriter(handle, fieldnames=rows[0].keys())
                writer.writeheader()
                writer.writerows(rows)
            with patch(
                "scripts.enrich_groundwater.enrich_row",
                side_effect=lambda row, *_args: dict(row),
            ):
                count = enrich_file(
                    source,
                    output,
                    root / "cache",
                    limit=3,
                    source_file="cgwb.csv",
                    date_from="2021-05-30",
                    date_to="2021-05-30",
                    well_names=["Aliabad", "Amberpet-PZ"],
                )
            with output.open("r", newline="", encoding="utf-8-sig") as handle:
                enriched_rows = list(csv.DictReader(handle))

        self.assertEqual(count, 2)
        self.assertEqual(
            [row["sample_id"] for row in enriched_rows], ["keep-1", "keep-2"]
        )

    def test_date_window_semantics_are_explicit_and_inclusive(self):
        sample_day = dt.date(2025, 3, 1)
        self.assertEqual(
            precipitation_window(sample_day),
            (dt.date(2025, 1, 31), dt.date(2025, 3, 1)),
        )
        self.assertEqual(
            sentinel_window(sample_day),
            (dt.date(2025, 1, 30), dt.date(2025, 3, 31)),
        )

    def test_open_meteo_sums_all_30_days_and_uses_response_cache(self):
        sample_day = dt.date(2025, 3, 1)
        start, _end = precipitation_window(sample_day)
        dates = [
            (start + dt.timedelta(days=index)).isoformat()
            for index in range(30)
        ]
        payload = {
            "daily": {
                "time": dates,
                "precipitation_sum": [1.5] * 30,
            }
        }
        with tempfile.TemporaryDirectory() as temporary_directory:
            client = OpenMeteoClient(temporary_directory)
            with patch(
                "scripts.enrich_groundwater.urllib.request.urlopen",
                return_value=MockResponse(payload),
            ) as urlopen:
                first = client.precipitation(17.1, 79.2, sample_day)
                second = client.precipitation(17.1, 79.2, sample_day)

            self.assertEqual(first["precipitation_status"], "ok")
            self.assertEqual(first["precipitation_30d_mm"], 45.0)
            self.assertEqual(first["precipitation_valid_days"], 30)
            self.assertEqual(first, second)
            self.assertEqual(urlopen.call_count, 1)
            query = urlopen.call_args.args[0].full_url
            self.assertIn("start_date=2025-01-31", query)
            self.assertIn("end_date=2025-03-01", query)
            self.assertIn("timezone=UTC", query)

    def test_open_meteo_does_not_present_partial_window_as_a_sum(self):
        sample_day = dt.date(2025, 3, 1)
        start, _end = precipitation_window(sample_day)
        dates = [
            (start + dt.timedelta(days=index)).isoformat()
            for index in range(30)
        ]
        payload = {
            "daily": {
                "time": dates,
                "precipitation_sum": [1.0] * 29 + [None],
            }
        }
        with tempfile.TemporaryDirectory() as temporary_directory:
            client = OpenMeteoClient(temporary_directory)
            with patch(
                "scripts.enrich_groundwater.urllib.request.urlopen",
                return_value=MockResponse(payload),
            ):
                result = client.precipitation(17.1, 79.2, sample_day)
        self.assertEqual(result["precipitation_status"], "incomplete_window")
        self.assertIsNone(result["precipitation_30d_mm"])
        self.assertEqual(result["precipitation_valid_days"], 29)

    def test_selects_nearest_cloud_filtered_scene_and_prefers_earlier_ties(self):
        sample_day = dt.date(2025, 5, 1)
        items = [
            {
                "id": "earlier",
                "properties": {
                    "datetime": "2025-04-30T09:00:00Z",
                    "eo:cloud_cover": 10,
                },
            },
            {
                "id": "later",
                "properties": {
                    "datetime": "2025-05-02T09:00:00Z",
                    "eo:cloud_cover": 5,
                },
            },
            {
                "id": "cloudy",
                "properties": {
                    "datetime": "2025-05-01T09:00:00Z",
                    "eo:cloud_cover": 90,
                },
            },
            {
                "id": "outside-window",
                "properties": {
                    "datetime": "2025-03-31T09:00:00Z",
                    "eo:cloud_cover": 1,
                },
            },
        ]
        selected = select_nearest_scene(items, sample_day)
        self.assertEqual(selected[0]["id"], "earlier")

    def test_stac_search_uses_cloud_filter_date_window_and_2km_geometry(self):
        observation_day = dt.date(2025, 5, 1)
        items = [
            pystac.Item(
                id="earlier",
                geometry={"type": "Point", "coordinates": [79.2, 17.1]},
                bbox=[79.2, 17.1, 79.2, 17.1],
                datetime=dt.datetime(2025, 4, 30, 9, tzinfo=dt.timezone.utc),
                properties={"eo:cloud_cover": 10},
                assets={},
            ),
            pystac.Item(
                id="later",
                geometry={"type": "Point", "coordinates": [79.2, 17.1]},
                bbox=[79.2, 17.1, 79.2, 17.1],
                datetime=dt.datetime(2025, 5, 2, 9, tzinfo=dt.timezone.utc),
                properties={"eo:cloud_cover": 5},
                assets={},
            ),
            pystac.Item(
                id="cloudy",
                geometry={"type": "Point", "coordinates": [79.2, 17.1]},
                bbox=[79.2, 17.1, 79.2, 17.1],
                datetime=dt.datetime(2025, 5, 1, 9, tzinfo=dt.timezone.utc),
                properties={"eo:cloud_cover": 80},
                assets={},
            ),
        ]
        catalog = FakeCatalog(items)
        with tempfile.TemporaryDirectory() as temporary_directory:
            client = Sentinel2Client(temporary_directory)
            client._scene_indices = lambda *_args: {
                "sentinel2_status": "ok",
                "sentinel2_error": "",
                "sentinel2_valid_pixel_count": 123,
                "sentinel2_ndvi_median": 0.4,
                "sentinel2_ndwi_green_nir_median": -0.2,
            }
            with patch("pystac_client.Client.open", return_value=catalog) as open_client:
                result = client.enrich(17.1, 79.2, observation_day)
                cached_result = client.enrich(17.1, 79.2, observation_day)

        self.assertEqual(result["sentinel2_status"], "ok")
        self.assertEqual(result, cached_result)
        self.assertEqual(open_client.call_count, 1)
        self.assertEqual(result["sentinel2_scene_id"], "earlier")
        self.assertEqual(result["sentinel2_radius_m"], 2000)
        self.assertEqual(result["sentinel2_ndvi_median"], 0.4)
        query = catalog.search_arguments
        self.assertEqual(query["collections"], ["sentinel-2-l2a"])
        self.assertEqual(
            query["datetime"],
            "2025-04-01T00:00:00Z/2025-05-31T23:59:59Z",
        )
        self.assertEqual(query["query"], {"eo:cloud_cover": {"lte": 20.0}})
        self.assertEqual(query["intersects"]["type"], "Polygon")

    def test_skips_nearest_scene_without_clear_pixels_for_next_suitable_scene(self):
        sample_day = dt.date(2025, 5, 1)
        candidates = [
            {
                "id": "nearest-cloudy-at-well",
                "properties": {
                    "datetime": "2025-04-30T09:00:00Z",
                    "eo:cloud_cover": 10,
                },
                "assets": {},
            },
            {
                "id": "next-clear-scene",
                "properties": {
                    "datetime": "2025-05-02T09:00:00Z",
                    "eo:cloud_cover": 15,
                },
                "assets": {},
            },
        ]
        with tempfile.TemporaryDirectory() as temporary_directory:
            client = Sentinel2Client(temporary_directory)
            client._search_items = lambda *_args: candidates
            client._scene_indices = lambda item, *_args: {
                "sentinel2_status": (
                    "no_valid_pixels"
                    if item["id"] == "nearest-cloudy-at-well"
                    else "ok"
                ),
                "sentinel2_error": "",
                "sentinel2_valid_pixel_count": 0 if item["id"] == "nearest-cloudy-at-well" else 10,
                "sentinel2_ndvi_median": None if item["id"] == "nearest-cloudy-at-well" else 0.3,
                "sentinel2_ndwi_green_nir_median": None if item["id"] == "nearest-cloudy-at-well" else -0.1,
            }
            result = client.enrich(17.1, 79.2, sample_day)
        self.assertEqual(result["sentinel2_scene_id"], "next-clear-scene")
        self.assertEqual(result["sentinel2_status"], "ok")
        self.assertEqual(result["sentinel2_ndvi_median"], 0.3)

    def test_pixel_summary_uses_clear_pixels_inside_the_two_kilometer_circle(self):
        center_x, center_y, _crs, circle, _geojson = _utm_circle(17.1, 79.2, 2000)
        max_radius = max(
            ((x - center_x) ** 2 + (y - center_y) ** 2) ** 0.5
            for x, y in circle.exterior.coords
        )
        self.assertAlmostEqual(max_radius, 2000, places=6)

        item = {
            "id": "scene",
            "assets": {
                "B03": {"href": "green"},
                "B04": {"href": "red"},
                "B08": {"href": "nir"},
                "SCL": {"href": "scl"},
            },
        }
        with tempfile.TemporaryDirectory() as temporary_directory:
            client = Sentinel2Client(temporary_directory)

            def fake_band(href, _grid, shape, categorical=False):
                values = {"green": 200, "red": 100, "nir": 300, "scl": 4}
                return np.full(shape, values[href], dtype=np.uint8 if categorical else np.float32)

            client._read_band = fake_band
            with patch("planetary_computer.sign", side_effect=lambda value: value):
                result = client._scene_indices(item, 17.1, 79.2, 2000)
            client._read_band = lambda *_args, **_kwargs: self.fail(
                "cached per-well raster summary should avoid reading assets again"
            )
            cached_result = client._scene_indices(item, 17.1, 79.2, 2000)

        self.assertEqual(result["sentinel2_status"], "ok")
        self.assertEqual(result, cached_result)
        self.assertGreater(result["sentinel2_valid_pixel_count"], 120000)
        self.assertLess(result["sentinel2_valid_pixel_count"], 130000)
        self.assertAlmostEqual(result["sentinel2_ndvi_median"], 0.5, places=6)
        self.assertAlmostEqual(result["sentinel2_ndwi_green_nir_median"], -0.2, places=6)

    def test_enrichment_keeps_rows_and_reports_independent_source_errors(self):
        class FailingPrecipitation:
            def precipitation(self, *_args):
                raise RuntimeError("weather service unavailable")

        class SuccessfulSentinel:
            def enrich(self, *_args):
                return {
                    "sentinel2_status": "no_suitable_scene",
                    "sentinel2_scene_id": "",
                }

        row = {
            "sample_id": "S-1",
            "sample_timestamp": "2025-05-01T00:00:00",
            "latitude": "17.1",
            "longitude": "79.2",
        }
        result = enrich_row(row, FailingPrecipitation(), SuccessfulSentinel())
        self.assertEqual(result["sample_id"], "S-1")
        self.assertEqual(result["precipitation_status"], "error")
        self.assertEqual(result["precipitation_error"], "weather service unavailable")
        self.assertEqual(result["sentinel2_status"], "no_suitable_scene")

    def test_rows_without_dates_or_coordinates_are_preserved_without_requests(self):
        class UnexpectedRequest:
            def precipitation(self, *_args):
                raise AssertionError("precipitation should not be requested")

            def enrich(self, *_args):
                raise AssertionError("imagery should not be requested")

        row = {"sample_id": "S-2", "latitude": "", "longitude": ""}
        result = enrich_row(row, UnexpectedRequest(), UnexpectedRequest())
        self.assertEqual(result["sample_id"], "S-2")
        self.assertEqual(
            result["precipitation_status"],
            "missing_or_unparseable_observation_date",
        )
        self.assertEqual(
            result["sentinel2_status"],
            "missing_or_unparseable_observation_date",
        )


if __name__ == "__main__":
    unittest.main()
