import unittest

import pandas as pd

from scripts.dashboard_data import (
    CGWB_SOURCE,
    CHEMICAL_LIMITS,
    classify_measurement,
    prepare_dated_cgwb_reference,
    prepare_dashboard_data,
)
from scripts.seasonal_hypothesis import POST_SOURCE, PRE_SOURCE


def observations(station_ids=("ST-1", "ST-2")):
    rows = []
    for index, station_id in enumerate(station_ids):
        for source_file, suffix in ((PRE_SOURCE, "pre"), (POST_SOURCE, "post")):
            rows.append({
                "source_file": source_file,
                "station_id": station_id,
                "latitude": 17.0,
                "longitude": 79.0 + index * 0.01,
                "mandal": "Mandal A",
                "nitrate": 40 + index if suffix == "pre" else 48 + index,
                "fluoride": 0.8 if suffix == "pre" else 1.1,
                "chloride": 100 if suffix == "pre" else 260,
                "sulfate": 50 if suffix == "pre" else 210,
                "tds": 400 if suffix == "pre" else 550,
            })
    return pd.DataFrame(rows)


class GroundwaterDashboardDataTests(unittest.TestCase):
    def test_limit_classification_keeps_bis_and_who_separate(self):
        nitrate_at_bis = classify_measurement("nitrate", 45)
        nitrate_between_limits = classify_measurement("nitrate", 50)
        nitrate_above_who = classify_measurement("nitrate", 50.1)
        fluoride_between_limits = classify_measurement("fluoride", 1.1)
        chloride_without_who = classify_measurement("chloride", 260)
        missing = classify_measurement("tds", None)

        self.assertEqual(nitrate_at_bis["bis_status"], "within_bis_acceptable")
        self.assertEqual(nitrate_between_limits["bis_status"], "above_bis_permissible")
        self.assertEqual(
            nitrate_between_limits["who_status"], "at_or_below_who_guideline"
        )
        self.assertEqual(nitrate_above_who["who_status"], "above_who_guideline")
        self.assertEqual(
            fluoride_between_limits["bis_status"],
            "above_bis_acceptable_within_permissible",
        )
        self.assertEqual(
            fluoride_between_limits["who_status"], "at_or_below_who_guideline"
        )
        self.assertEqual(
            chloride_without_who["who_status"], "no_who_health_based_guideline"
        )
        self.assertEqual(missing["bis_status"], "no_measurement")
        self.assertEqual(missing["who_status"], "no_measurement")
        self.assertEqual(CHEMICAL_LIMITS["nitrate"]["bis_permissible"], 45)

    def test_pairs_calculate_all_supported_shifts_without_enrichment(self):
        pairs, counts = prepare_dashboard_data(observations())

        self.assertEqual(counts["coordinate_compatible_pairs"], 2)
        self.assertEqual(len(pairs), 2)
        self.assertEqual(pairs.loc[0, "nitrate_delta_post_minus_pre"], 8)
        self.assertAlmostEqual(pairs.loc[0, "fluoride_delta_post_minus_pre"], 0.3)
        self.assertEqual(pairs.loc[0, "chloride_delta_post_minus_pre"], 160)
        self.assertEqual(pairs.loc[0, "sulfate_delta_post_minus_pre"], 160)
        self.assertEqual(pairs.loc[0, "tds_delta_post_minus_pre"], 150)
        self.assertEqual(set(pairs["precipitation_status_pre"]), {"not_loaded"})
        self.assertTrue(pairs["sentinel2_ndvi_median_post"].isna().all())

    def test_environmental_values_need_ok_status_and_matching_coordinates(self):
        base = observations()
        enriched_rows = []
        for station_index, station_id in enumerate(("ST-1", "ST-2")):
            for source_file, offset in ((PRE_SOURCE, 0), (POST_SOURCE, 0)):
                latitude = 17.0001
                if station_id == "ST-2" and source_file == POST_SOURCE:
                    latitude = 17.002
                enriched_rows.append({
                    "source_file": source_file,
                    "station_id": station_id,
                    "latitude": latitude,
                    "longitude": 79.0 + station_index * 0.01,
                    "precipitation_status": "ok",
                    "precipitation_30d_mm": 20 + station_index + offset,
                    "sentinel2_status": "ok",
                    "sentinel2_ndvi_median": 0.2 + station_index * 0.1 + offset,
                })

        pairs, _counts = prepare_dashboard_data(base, pd.DataFrame(enriched_rows))
        station_one = pairs.set_index("station_id_pre").loc["ST-1"]
        station_two = pairs.set_index("station_id_pre").loc["ST-2"]

        self.assertEqual(station_one["precipitation_status_pre"], "ok")
        self.assertAlmostEqual(station_one["precipitation_30d_mm_pre"], 20)
        self.assertEqual(station_two["precipitation_status_post"], "coordinate_mismatch")
        self.assertTrue(pd.isna(station_two["precipitation_30d_mm_post"]))
        self.assertEqual(station_two["sentinel2_status_post"], "coordinate_mismatch")

    def test_duplicate_enrichment_rows_are_rejected_even_when_failed(self):
        enriched = pd.DataFrame([
            {
                "source_file": source_file,
                "station_id": "ST-1",
                "latitude": 17,
                "longitude": 79,
                "precipitation_status": "error",
                "precipitation_30d_mm": None,
                "sentinel2_status": "error",
                "sentinel2_ndvi_median": None,
            }
            for source_file in (PRE_SOURCE, POST_SOURCE)
        ])
        enriched = pd.concat([enriched, enriched.iloc[[0]]], ignore_index=True)

        with self.assertRaisesRegex(ValueError, "duplicate enriched station rows"):
            prepare_dashboard_data(observations(("ST-1",)), enriched)

    def test_dated_cgwb_reference_requires_real_timestamp_and_valid_telanga_coordinates(self):
        enriched = pd.DataFrame([
            {
                "source_file": CGWB_SOURCE,
                "sample_timestamp": "2021-05-30T08:00:00",
                "well_name": "Well A",
                "latitude": "17.1",
                "longitude": "79.2",
                "precipitation_status": "ok",
                "precipitation_30d_mm": "14.3",
                "sentinel2_status": "ok",
                "sentinel2_ndvi_median": "0.42",
            },
            {
                "source_file": CGWB_SOURCE,
                "sample_timestamp": "",
                "well_name": "Undated",
                "latitude": "17.1",
                "longitude": "79.2",
                "precipitation_status": "ok",
                "precipitation_30d_mm": "1",
                "sentinel2_status": "ok",
                "sentinel2_ndvi_median": "0.1",
            },
            {
                "source_file": CGWB_SOURCE,
                "sample_timestamp": "2021-05-30",
                "well_name": "Invalid location",
                "latitude": "95",
                "longitude": "79.2",
                "precipitation_status": "ok",
                "precipitation_30d_mm": "1",
                "sentinel2_status": "ok",
                "sentinel2_ndvi_median": "0.1",
            },
        ])

        reference = prepare_dated_cgwb_reference(enriched)

        self.assertEqual(len(reference), 1)
        self.assertEqual(reference.iloc[0]["well_name"], "Well A")
        self.assertEqual(reference.iloc[0]["precipitation_30d_mm"], 14.3)
        self.assertAlmostEqual(reference.iloc[0]["sentinel2_ndvi_median"], 0.42)


if __name__ == "__main__":
    unittest.main()
