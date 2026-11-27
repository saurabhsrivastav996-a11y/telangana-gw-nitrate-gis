import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts.ingest_groundwater import ingest, normalize_header, read_source
from scripts.telangana_official_csv_downloader import (
    CGWB_TS_URL,
    TG_GWD_JSON_SOURCES,
    download_sources,
    find_records_list,
    flatten_record,
)


class GroundwaterIngestionTests(unittest.TestCase):
    def test_normalizes_actual_cgwb_headers_and_acquisition_timestamp(self):
        source_headers = [
            "SlNo", "Station", "Data Acquisition Time", "Latitude", "Longitude",
            "Potential of Hydrogen (pH)", "Electric Conductivity (µS/cm)",
            "Total Dissolved Solids (mg/L)", "Carbonate (mg/L)",
            "Bicarbonate (mg/L)", "Total Alkalinity (mg/L as CaCO3)",
            "Chloride (mg/L)", "Nitrate N (mgN/L)", "Sulphate (mg/L)",
            "Phosphate(mg/L)", "Silica(mg/L)", "Fluoride (mg/L)",
            "Total Hardness (mgCaCO3/L)", "Calcium (mg/L)", "Magnesium (mg/L)",
            "Sodium (mg/L)", "Potassium (mg/L)", "Iron(mg/L)", "Arsenic (mg/L)",
            "Uranium(mg/L)", "Manganese (mg/L)", "Copper (mg/L)", "Lead (mg/L)",
            "Zinc (mg/L)", "Nickel (mg/L)", "Cadmium (mg/L)", "Chromium (mg/L)",
        ]
        normalized = [normalize_header(header) for header in source_headers]
        self.assertEqual(normalized[:5], [
            "sample_id", "well_name", "sample_timestamp", "latitude", "longitude",
        ])
        self.assertEqual(normalized[5:18], [
            "ph", "electrical_conductivity_s_cm", "tds_mg_l", "carbonate_mg_l",
            "bicarbonate_mg_l", "alkalinity_mg_l_as_caco3", "chloride_mg_l",
            "nitrate_mgn_l", "sulfate_mg_l", "phosphate_mg_l", "silica_mg_l",
            "fluoride_mg_l", "hardness_mgcaco3_l",
        ])
        self.assertEqual(normalize_header("Tehsil"), "tehsil")
        self.assertEqual(normalize_header("Block"), "block")
        self.assertTrue(all(normalize_header(header) for header in source_headers))
        seasonal_headers = [
            "id", "lon", "lat", "ec", "tds", "co3", "hco3", "cl", "f",
            "no3", "so4", "na", "k", "ca", "mg", "th",
        ]
        self.assertEqual(
            [normalize_header(header) for header in seasonal_headers],
            [
                "station_id", "longitude", "latitude", "electrical_conductivity",
                "tds", "carbonate", "bicarbonate", "chloride", "fluoride",
                "nitrate", "sulfate", "sodium", "potassium", "calcium",
                "magnesium", "hardness",
            ],
        )

    def test_parses_live_style_acquisition_timestamp_and_retains_source_text(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            source = Path(temporary_directory) / "cgwb.csv"
            source.write_text(
                "SlNo,Station,Data Acquisition Time,Potential of Hydrogen (pH),"
                "Total Dissolved Solids (mg/L),Nitrate N (mgN/L)\n"
                "1,Abdullapur,25-05-2000 00:00,7.68,350,2.1\n",
                encoding="utf-8",
            )
            headers, rows, anomalies = read_source(source)
        self.assertIn("sample_timestamp_raw", headers)
        self.assertEqual(rows[0]["sample_id"], "1")
        self.assertEqual(rows[0]["well_name"], "Abdullapur")
        self.assertEqual(rows[0]["sample_timestamp"], "2000-05-25T00:00:00")
        self.assertEqual(rows[0]["sample_timestamp_raw"], "25-05-2000 00:00")
        self.assertEqual(rows[0]["ph"], "7.68")
        self.assertEqual(rows[0]["tds_mg_l"], "350")
        self.assertEqual(rows[0]["nitrate_mgn_l"], "2.1")
        self.assertEqual(anomalies, [])

    def test_normalizes_aliases_and_reports_quality_anomalies(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            raw_dir = root / "raw"
            processed_dir = root / "processed"
            raw_dir.mkdir()
            source = raw_dir / "monitoring.csv"
            source.write_text(
                "District Name,Sampling Date,Lat,Lon,Nitrate,Well Name\n"
                "Nalgonda,2024-07-12,17.05,79.27,12.5,Well A\n"
                "Nalgonda,not-a-date,95,79.27,high,Well B\n"
                "Nalgonda,not-a-date,95,79.27,high,Well B\n",
                encoding="utf-8",
            )

            rows, anomalies = ingest(raw_dir, processed_dir)

            self.assertEqual((rows, anomalies), (3, 7))
            with (processed_dir / "observations.csv").open(
                newline="", encoding="utf-8-sig"
            ) as output:
                result = list(csv.DictReader(output))
            self.assertEqual(result[0]["district"], "Nalgonda")
            self.assertEqual(result[0]["sample_date"], "2024-07-12")
            report = json.loads((processed_dir / "quality_report.json").read_text())
            categories = [
                issue["category"]
                for issue in report["sources"][0]["anomaly_details"]
            ]
            header_map = {
                item["source"]: item["normalized"]
                for item in report["sources"][0]["headers"]
            }
            self.assertEqual(header_map["District Name"], "district")
            self.assertEqual(header_map["Sampling Date"], "sample_date")
            self.assertEqual(categories.count("invalid_date"), 2)
            self.assertEqual(categories.count("invalid_coordinate"), 2)
            self.assertEqual(categories.count("invalid_measurement"), 2)
            self.assertEqual(categories.count("duplicate_row"), 1)

    def test_rejects_empty_source_directory(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            with self.assertRaisesRegex(ValueError, "no CSV source files"):
                ingest(root, root / "processed")

    def test_reports_malformed_numeric_measurement(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            source = Path(temporary_directory) / "measurements.csv"
            source.write_text("pH (field)\nnot numeric\n", encoding="utf-8")
            _headers, _rows, anomalies = read_source(source)
        self.assertEqual(anomalies[0]["category"], "invalid_measurement")

    def test_reports_short_csv_rows(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            source = Path(temporary_directory) / "short.csv"
            source.write_text("District,Nitrate,Year\nNalgonda,4.2\n", encoding="utf-8")
            _headers, rows, anomalies = read_source(source)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["year"], "")
        self.assertEqual(anomalies[0]["category"], "inconsistent_row_width")

    def test_normalizes_production_headers_and_allows_seasonal_station_repeats(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            raw_dir = root / "raw"
            processed_dir = root / "processed"
            raw_dir.mkdir()
            (raw_dir / "production.csv").write_text(
                "lat_gis,long_gis,sample_id,well_id,station_id,timestamp,season,"
                "NO3,SO4,F,Cl,TDS\n"
                "17.1,79.2,S-1,W-1,ST-1,2025-05-01T10:00:00Z,pre_monsoon,"
                "10,5,0.5,20,300\n"
                "17.1,79.2,S-2,W-1,ST-1,2025-11-01T10:00:00Z,post_monsoon,"
                "11,6,0.4,21,310\n"
                "17.1,79.2,S-2,W-1,ST-1,2025-11-01T10:00:00Z,post_monsoon,"
                "12,6,0.4,21,310\n",
                encoding="utf-8",
            )

            row_count, _anomaly_count = ingest(raw_dir, processed_dir)

            self.assertEqual(row_count, 3)
            with (processed_dir / "observations.csv").open(
                newline="", encoding="utf-8-sig"
            ) as output:
                rows = list(csv.DictReader(output))
            self.assertEqual(rows[0]["latitude"], "17.1")
            self.assertEqual(rows[0]["longitude"], "79.2")
            self.assertEqual(rows[0]["sample_id"], "S-1")
            self.assertEqual(rows[0]["well_id"], "W-1")
            self.assertEqual(rows[0]["station_id"], "ST-1")
            self.assertEqual(rows[0]["nitrate"], "10")
            self.assertEqual(rows[0]["sulfate"], "5")
            self.assertEqual(rows[0]["fluoride"], "0.5")
            self.assertEqual(rows[0]["chloride"], "20")
            self.assertEqual(rows[0]["tds"], "300")
            self.assertEqual(
                rows[0]["sample_timestamp_raw"], "2025-05-01T10:00:00Z"
            )
            self.assertEqual(
                rows[0]["sample_timestamp"], "2025-05-01T10:00:00+00:00"
            )
            report = json.loads((processed_dir / "quality_report.json").read_text())
            categories = [
                anomaly["category"]
                for anomaly in report["sources"][0]["anomaly_details"]
            ]
            self.assertEqual(categories.count("duplicate_sample_id"), 1)
            self.assertEqual(categories.count("duplicate_station_observation"), 1)

    def test_flags_missing_readings_swapped_coordinates_and_keeps_raw_values(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            raw_dir = root / "raw"
            processed_dir = root / "processed"
            raw_dir.mkdir()
            source = raw_dir / "quality.csv"
            source.write_text(
                "lat_gis,long_gis,sample_id,timestamp,NO3,SO4,F,Cl,TDS\n"
                "79.2,17.1,S-1,not-a-timestamp,N/A,,0.4,20,-\n",
                encoding="utf-8",
            )
            row_count, _anomaly_count = ingest(raw_dir, processed_dir)
            with (processed_dir / "observations.csv").open(
                newline="", encoding="utf-8-sig"
            ) as output:
                rows = list(csv.DictReader(output))
            report = json.loads((processed_dir / "quality_report.json").read_text())

        self.assertEqual(row_count, 1)
        self.assertEqual(rows[0]["latitude"], "79.2")
        self.assertEqual(rows[0]["longitude"], "17.1")
        self.assertEqual(rows[0]["nitrate"], "N/A")
        self.assertEqual(rows[0]["sulfate"], "")
        self.assertEqual(rows[0]["tds"], "-")
        self.assertEqual(rows[0]["sample_timestamp"], "not-a-timestamp")
        self.assertEqual(rows[0]["sample_timestamp_raw"], "not-a-timestamp")
        categories = [
            anomaly["category"]
            for anomaly in report["sources"][0]["anomaly_details"]
        ]
        self.assertEqual(categories.count("missing_measurement"), 3)
        self.assertIn("invalid_timestamp", categories)
        self.assertIn("likely_swapped_coordinates", categories)

    def test_retains_blank_csv_rows_and_reports_them(self):
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            raw_dir = root / "raw"
            processed_dir = root / "processed"
            raw_dir.mkdir()
            (raw_dir / "blank.csv").write_text(
                "sample_id,NO3\n\nS-1,4.2\n",
                encoding="utf-8",
            )
            row_count, _anomaly_count = ingest(raw_dir, processed_dir)
            with (processed_dir / "observations.csv").open(
                newline="", encoding="utf-8-sig"
            ) as output:
                rows = list(csv.DictReader(output))
            report = json.loads((processed_dir / "quality_report.json").read_text())
        self.assertEqual(row_count, 2)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["source_file"], "blank.csv")
        self.assertEqual(
            report["sources"][0]["anomaly_details"][0]["category"], "blank_row"
        )

    def test_unwraps_localized_json_records(self):
        payload = {
            "data": [
                {"district": {"en": "Nalgonda", "te": "నల్గొండ"}, "well": "A"}
            ]
        }
        records = find_records_list(payload)
        self.assertEqual(flatten_record(records[0]), {"district": "Nalgonda", "well": "A"})

    def test_downloads_csv_and_flattens_seasonal_json_sources(self):
        seasonal_records = {
            "data": [
                {"district": {"en": "Nalgonda", "te": "నల్గొండ"}, "nitrate": 4.2}
            ]
        }
        source_responses = [b"District,Nitrate\nNalgonda,3.8\n"] + [
            json.dumps(seasonal_records).encode("utf-8")
            for _source in TG_GWD_JSON_SOURCES.values()
        ]
        with tempfile.TemporaryDirectory() as temporary_directory:
            with patch(
                "scripts.telangana_official_csv_downloader.fetch_bytes",
                side_effect=source_responses,
            ) as fetch:
                failures = download_sources(Path(temporary_directory))

            self.assertEqual(failures, [])
            self.assertEqual(
                fetch.call_args_list[0].args[0],
                CGWB_TS_URL,
            )
            for filename in TG_GWD_JSON_SOURCES:
                with (Path(temporary_directory) / filename).open(
                    newline="", encoding="utf-8-sig"
                ) as source:
                    row = next(csv.DictReader(source))
                self.assertEqual(row["district"], "Nalgonda")
                self.assertIn("season", row)
                self.assertIn("year", row)


if __name__ == "__main__":
    unittest.main()
