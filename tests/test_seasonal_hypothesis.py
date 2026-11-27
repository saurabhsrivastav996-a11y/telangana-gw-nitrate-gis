import unittest

import numpy as np
import pandas as pd

from scripts.seasonal_hypothesis import (
    POST_SOURCE,
    PRE_SOURCE,
    environmental_associations,
    pair_seasonal_observations,
    summarize_paired_changes,
)


def seasonal_rows(stations):
    rows = []
    for station in stations:
        station_id = station["station_id"]
        for source_file, suffix in ((PRE_SOURCE, "pre"), (POST_SOURCE, "post")):
            rows.append({
                "source_file": source_file,
                "station_id": station_id,
                "latitude": station.get("latitude_{}".format(suffix), 17.0),
                "longitude": station.get("longitude_{}".format(suffix), 79.0),
                "nitrate": station.get("nitrate_{}".format(suffix), 10),
                "fluoride": station.get("fluoride_{}".format(suffix), 1),
                "mandal": station.get("mandal_{}".format(suffix), "Mandal A"),
            })
    return pd.DataFrame(rows)


class SeasonalHypothesisTests(unittest.TestCase):
    def test_pairs_normalized_station_ids_and_rejects_coordinate_mismatch(self):
        observations = seasonal_rows([
            {"station_id": " ST-1 ", "latitude_post": 17.0001},
            {"station_id": "ST-2", "latitude_post": 17.002},
            {"station_id": "", "latitude_pre": None, "latitude_post": None},
        ])

        pairs, counts = pair_seasonal_observations(observations)

        self.assertEqual(pairs["station_id_pre"].tolist(), [" ST-1 "])
        self.assertEqual(counts["shared_station_ids"], 2)
        self.assertEqual(counts["coordinate_incompatible_pairs"], 1)
        self.assertEqual(counts["pre_missing_station_id"], 1)
        self.assertEqual(counts["pre_missing_or_invalid_coordinates"], 1)

    def test_duplicate_station_ids_are_rejected_even_with_invalid_coordinates(self):
        observations = seasonal_rows([{"station_id": "ST-1"}])
        duplicate = observations.iloc[[0]].copy()
        duplicate["latitude"] = 95
        observations = pd.concat([observations, duplicate], ignore_index=True)

        with self.assertRaisesRegex(ValueError, "duplicate station IDs"):
            pair_seasonal_observations(observations)

    def test_missing_analytes_are_excluded_from_parameter_counts(self):
        observations = seasonal_rows([
            {
                "station_id": "ST-1",
                "nitrate_pre": None,
                "fluoride_post": "unreported",
            },
            {"station_id": "ST-2"},
        ])

        pairs, _counts = pair_seasonal_observations(observations)
        paired, parameter_summary, mandal_summary = summarize_paired_changes(
            pairs, min_mandal_pairs=1
        )
        parameter_counts = parameter_summary.set_index("parameter")[
            "complete_station_pairs"
        ].to_dict()

        self.assertTrue(np.isnan(paired.loc[0, "nitrate_delta_post_minus_pre"]))
        self.assertEqual(parameter_counts, {"nitrate": 1, "fluoride": 1})
        self.assertEqual(mandal_summary.iloc[0]["complete_nitrate_fluoride_pairs"], 1)
        self.assertEqual(
            mandal_summary.iloc[0]["descriptive_status"],
            "pattern_not_present_descriptively",
        )

    def test_mandal_summary_requires_minimum_pairs_for_sign_pattern(self):
        observations = seasonal_rows([
            {
                "station_id": "A-{}".format(index),
                "nitrate_pre": 1,
                "nitrate_post": 2,
                "fluoride_pre": 2,
                "fluoride_post": 1,
                "mandal_pre": "Mandal A" if index < 5 else "Mandal B",
                "mandal_post": "Mandal A" if index < 5 else "Mandal B",
            }
            for index in range(6)
        ])

        pairs, _counts = pair_seasonal_observations(observations)
        _paired, _parameters, mandals = summarize_paired_changes(pairs)
        statuses = mandals.set_index("mandal")["descriptive_status"].to_dict()

        self.assertEqual(statuses["Mandal A"], "pattern_present_descriptively")
        self.assertEqual(statuses["Mandal B"], "insufficient_n")

    def test_environmental_associations_require_successful_compatible_coordinates(self):
        observations = seasonal_rows([
            {
                "station_id": "ST-{}".format(index),
                "nitrate_pre": 10 + index,
                "nitrate_post": 11 + 2 * index,
                "fluoride_pre": 1 + index * 0.1,
                "fluoride_post": 2 - index * 0.05,
            }
            for index in range(12)
        ])
        pairs, _counts = pair_seasonal_observations(observations)
        paired, _parameters, _mandals = summarize_paired_changes(pairs)
        enriched_rows = []
        for index in range(12):
            for source_file, latitude, longitude in (
                (PRE_SOURCE, 17.0, 79.0),
                (POST_SOURCE, 17.0, 79.0),
            ):
                if index == 0:
                    latitude += 0.002
                enriched_rows.append({
                    "source_file": source_file,
                    "station_id": "ST-{}".format(index),
                    "latitude": latitude,
                    "longitude": longitude,
                    "precipitation_status": "ok",
                    "precipitation_30d_mm": (
                        10 + index if source_file == PRE_SOURCE else 20 + 2 * index
                    ),
                    "sentinel2_status": "ok",
                    "sentinel2_ndvi_median": (
                        0.2 + index * 0.01
                        if source_file == PRE_SOURCE else 0.3 + index * 0.02
                    ),
                })

        features, counts, correlations, ndvi_groups = environmental_associations(
            paired, pd.DataFrame(enriched_rows)
        )
        correlation_statuses = set(correlations["status"])

        self.assertEqual(counts["complete_station_pairs_with_both_environmental_sources"], 11)
        self.assertEqual(counts["enriched_coordinate_mismatches_against_observations"], 1)
        self.assertEqual(counts["environment_coordinate_mismatches"], 0)
        self.assertTrue((features["enriched_pre_coordinate_distance_m"] <= 100).all())
        self.assertEqual(correlation_statuses, {"computed"})
        self.assertEqual(set(ndvi_groups["ndvi_group"]), {"low", "high"})
        self.assertTrue((ndvi_groups["station_pairs"] >= 5).all())

    def test_environmental_pre_post_coordinate_mismatches_are_counted(self):
        observations = seasonal_rows([{"station_id": "ST-1"}])
        pairs, _counts = pair_seasonal_observations(observations)
        paired, _parameters, _mandals = summarize_paired_changes(pairs)
        enriched = pd.DataFrame([
            {
                "source_file": source_file,
                "station_id": "ST-1",
                "latitude": 17 if source_file == PRE_SOURCE else 17.002,
                "longitude": 79,
                "precipitation_status": "ok",
                "precipitation_30d_mm": 1,
                "sentinel2_status": "ok",
                "sentinel2_ndvi_median": 0.3,
            }
            for source_file in (PRE_SOURCE, POST_SOURCE)
        ])

        _features, counts, _correlations, _groups = environmental_associations(
            paired, enriched
        )

        self.assertEqual(counts["environment_coordinate_mismatches"], 1)
        self.assertEqual(counts["complete_station_pairs_with_both_environmental_sources"], 0)

    def test_duplicate_enriched_station_rows_are_rejected_even_when_one_failed(self):
        observations = seasonal_rows([{"station_id": "ST-1"}])
        pairs, _counts = pair_seasonal_observations(observations)
        paired, _parameters, _mandals = summarize_paired_changes(pairs)
        enriched_rows = [
            {
                "source_file": source_file,
                "station_id": "ST-1",
                "latitude": 17,
                "longitude": 79,
                "precipitation_status": "ok",
                "precipitation_30d_mm": 1,
                "sentinel2_status": "ok",
                "sentinel2_ndvi_median": 0.3,
            }
            for source_file in (PRE_SOURCE, POST_SOURCE)
        ]
        failed_duplicate = dict(enriched_rows[0])
        failed_duplicate["precipitation_status"] = "error"
        enriched_rows.append(failed_duplicate)

        with self.assertRaisesRegex(ValueError, "duplicate enriched station rows"):
            environmental_associations(paired, pd.DataFrame(enriched_rows))

    def test_environmental_associations_return_pending_counts_without_successful_rows(self):
        observations = seasonal_rows([{"station_id": "ST-1"}])
        pairs, _counts = pair_seasonal_observations(observations)
        paired, _parameters, _mandals = summarize_paired_changes(pairs)
        empty_enriched = pd.DataFrame(columns=[
            "source_file", "station_id", "latitude", "longitude",
            "precipitation_status", "precipitation_30d_mm",
            "sentinel2_status", "sentinel2_ndvi_median",
        ])

        _features, counts, correlations, ndvi_groups = environmental_associations(
            paired, empty_enriched
        )

        self.assertEqual(counts["complete_station_pairs_with_both_environmental_sources"], 0)
        self.assertEqual(set(correlations["status"]), {"pending_insufficient_pairs"})
        self.assertTrue(ndvi_groups.empty)


if __name__ == "__main__":
    unittest.main()
