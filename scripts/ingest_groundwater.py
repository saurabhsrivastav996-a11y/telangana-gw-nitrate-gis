"""Normalize downloaded groundwater CSV files and report data-quality anomalies."""

import argparse
import csv
import datetime as dt
import json
import math
import re
import sys
from pathlib import Path


ALIASES = {
    "district": {"district", "district_name"},
    "mandal": {"mandal"},
    "village": {"village", "village_name"},
    "well_name": {"well", "well_name", "station", "station_name", "monitoring_well"},
    "sample_date": {"date", "sample_date", "sampling_date", "observation_date"},
    "sample_timestamp": {
        "timestamp", "sample_timestamp", "sample_datetime", "sampling_timestamp",
        "sampling_datetime", "collection_datetime", "datetime", "date_time",
        "sample_date_time", "sampling_date_time", "data_acquisition_time",
        "acquisition_time",
    },
    "sample_id": {"sample_id", "sampleid", "sample_code", "sample_no", "slno", "sl_no"},
    "well_id": {"well_id", "wellid", "well_code", "monitoring_well_id"},
    "station_id": {"station_id", "stationid", "station_code", "monitoring_station_id", "id"},
    "season": {"season", "season_name"},
    "year": {"year", "sample_year"},
    "latitude": {"latitude", "lat", "lat_gis"},
    "longitude": {"longitude", "lon", "lng", "long", "long_gis"},
    "ph": {"ph", "potential_of_hydrogen_ph"},
    "electrical_conductivity": {"electrical_conductivity", "electric_conductivity", "ec"},
    "tds": {"tds", "total_dissolved_solids"},
    "carbonate": {"carbonate", "co3"},
    "bicarbonate": {"bicarbonate", "hco3"},
    "alkalinity": {"alkalinity", "total_alkalinity"},
    "hardness": {"hardness", "total_hardness", "th"},
    "nitrate": {"nitrate", "nitrate_n", "no3", "no3_n"},
    "sulfate": {"sulfate", "sulphate", "so4"},
    "fluoride": {"fluoride", "fluorine", "f"},
    "chloride": {"chloride", "cl"},
    "phosphate": {"phosphate"},
    "silica": {"silica"},
    "sodium": {"sodium", "na"},
    "potassium": {"potassium", "k"},
    "calcium": {"calcium", "ca"},
    "magnesium": {"magnesium", "mg"},
    "iron": {"iron"},
    "arsenic": {"arsenic"},
    "uranium": {"uranium"},
    "manganese": {"manganese"},
    "copper": {"copper"},
    "lead": {"lead"},
    "zinc": {"zinc"},
    "nickel": {"nickel"},
    "cadmium": {"cadmium"},
    "chromium": {"chromium"},
    "result_value": {"value", "result", "result_value", "concentration"},
    "unit": {"unit", "units", "result_unit"},
}
ALIAS_LOOKUP = {
    alias: canonical
    for canonical, aliases in ALIASES.items()
    for alias in aliases
}
MEASUREMENT_COLUMNS = {
    "result_value", "ph", "nitrate", "fluoride", "chloride", "arsenic",
    "iron", "tds", "electrical_conductivity", "hardness", "alkalinity",
    "sulfate", "bicarbonate", "carbonate", "phosphate", "silica", "uranium",
    "manganese", "copper", "lead", "zinc", "nickel", "cadmium", "chromium",
    "calcium", "magnesium", "sodium", "potassium",
}
MEASUREMENT_HEADER_ALIASES = {
    alias
    for canonical, aliases in ALIASES.items()
    if canonical in MEASUREMENT_COLUMNS
    for alias in aliases
}
MISSING_VALUES = {
    "", "na", "n/a", "null", "none", "nan", "-", "nd", "n.d.", "bdl",
    "b.d.l.", "below detection limit", "not detected", "not available",
    "not reported", "missing",
}
OUTPUT_NAME = "observations.csv"
REPORT_NAME = "quality_report.json"
TELANGANA_LATITUDE_RANGE = (15.8, 19.9)
TELANGANA_LONGITUDE_RANGE = (77.2, 81.3)


def normalize_header(header):
    normalized = re.sub(r"[^a-z0-9]+", "_", header.strip().lower()).strip("_")
    if normalized in ALIAS_LOOKUP:
        return ALIAS_LOOKUP[normalized]
    for alias in sorted(MEASUREMENT_HEADER_ALIASES, key=len, reverse=True):
        if normalized.startswith(alias + "_"):
            return "{}{}".format(ALIAS_LOOKUP[alias], normalized[len(alias):])
    return normalized or "unnamed_column"


def parse_number(value):
    try:
        number = float(value.replace(",", "").strip())
    except (AttributeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def parse_date(value):
    text = value.strip()
    if not text:
        return None
    try:
        return dt.datetime.fromisoformat(text.replace("Z", "+00:00")).date().isoformat()
    except ValueError:
        pass
    for date_format in ("%d/%m/%Y", "%m/%d/%Y", "%d-%m-%Y", "%Y/%m/%d"):
        try:
            return dt.datetime.strptime(text, date_format).date().isoformat()
        except ValueError:
            continue
    return None


def parse_timestamp(value):
    text = value.strip()
    if not text:
        return None
    try:
        return dt.datetime.fromisoformat(text.replace("Z", "+00:00")).isoformat()
    except ValueError:
        for timestamp_format in (
            "%d/%m/%Y %H:%M:%S",
            "%d/%m/%Y %H:%M",
            "%d-%m-%Y %H:%M:%S",
            "%d-%m-%Y %H:%M",
            "%Y/%m/%d %H:%M:%S",
            "%Y/%m/%d %H:%M",
        ):
            try:
                return dt.datetime.strptime(text, timestamp_format).isoformat()
            except ValueError:
                continue
    return None


def is_missing(value):
    return value.strip().lower() in MISSING_VALUES


def is_measurement_column(column):
    return any(
        column == measurement or column.startswith(measurement + "_")
        for measurement in MEASUREMENT_COLUMNS
    )


def _add_anomaly(anomalies, row_number, category, detail, column="", value=""):
    anomalies.append({
        "row": row_number,
        "category": category,
        "column": column,
        "value": value,
        "detail": detail,
    })


def normalized_headers(raw_headers):
    headers = []
    seen_headers = {}
    for raw_header in raw_headers:
        normalized = normalize_header(raw_header or "")
        seen_headers[normalized] = seen_headers.get(normalized, 0) + 1
        if seen_headers[normalized] > 1:
            normalized = "{}_{}".format(normalized, seen_headers[normalized])
        headers.append(normalized)
    return headers


def source_header_schema(path):
    with path.open("r", newline="", encoding="utf-8-sig", errors="replace") as source:
        raw_headers = next(csv.reader(source), [])
    return [
        {"source": raw_header, "normalized": normalized}
        for raw_header, normalized in zip(raw_headers, normalized_headers(raw_headers))
    ]


def read_source(path):
    anomalies = []
    with path.open("r", newline="", encoding="utf-8-sig", errors="replace") as source:
        reader = csv.reader(source)
        raw_headers = next(reader, None)
        if not raw_headers or not any(name and name.strip() for name in raw_headers):
            raise ValueError("CSV has no header row")

        headers = normalized_headers(raw_headers)
        raw_value_headers = {}
        for header in headers:
            if header in {"sample_date", "sample_timestamp"}:
                raw_header = "{}_raw".format(header)
                if raw_header in headers:
                    raw_header = "{}_source".format(header)
                raw_value_headers[header] = raw_header
        output_headers = headers + list(raw_value_headers.values())

        rows = []
        seen_rows = set()
        seen_sample_ids = {}
        seen_station_observations = set()
        for row_number, raw_values in enumerate(reader, start=2):
            if not raw_values:
                _add_anomaly(
                    anomalies, row_number, "blank_row",
                    "blank CSV row was retained in the normalized output",
                )
            elif len(raw_values) != len(raw_headers):
                _add_anomaly(
                    anomalies,
                    row_number,
                    "inconsistent_row_width",
                    "row has {} values; header has {}".format(len(raw_values), len(raw_headers)),
                    value=" | ".join(raw_values[len(raw_headers):]),
                )
            normalized = {}
            for index, header in enumerate(headers):
                value = raw_values[index].strip() if index < len(raw_values) else ""
                normalized[header] = value

            row_signature = tuple(normalized[header] for header in headers)
            if row_signature in seen_rows:
                _add_anomaly(
                    anomalies,
                    row_number,
                    "duplicate_row",
                    "row exactly duplicates an earlier row in this source file",
                )
            else:
                seen_rows.add(row_signature)

            for coordinate in ("latitude", "longitude"):
                value = normalized.get(coordinate, "")
                if value:
                    number = parse_number(value)
                    low, high = (-90, 90) if coordinate == "latitude" else (-180, 180)
                    if number is None or not low <= number <= high:
                        _add_anomaly(
                            anomalies,
                            row_number,
                            "invalid_coordinate",
                            "coordinate is not numeric or outside the valid global range",
                            coordinate,
                            value,
                        )

            for date_field, parser, anomaly_category in (
                ("sample_date", parse_date, "invalid_date"),
                ("sample_timestamp", parse_timestamp, "invalid_timestamp"),
            ):
                value = normalized.get(date_field, "")
                if value and not is_missing(value):
                    normalized[raw_value_headers[date_field]] = value
                    parsed_value = parser(value)
                    if parsed_value is None:
                        _add_anomaly(
                            anomalies,
                            row_number,
                            anomaly_category,
                            "value could not be parsed; original value was retained",
                            date_field,
                            value,
                        )
                    else:
                        normalized[date_field] = parsed_value

            sample_id = normalized.get("sample_id", "")
            if sample_id and not is_missing(sample_id):
                if sample_id in seen_sample_ids:
                    _add_anomaly(
                        anomalies,
                        row_number,
                        "duplicate_sample_id",
                        "sample ID was already used on row {}".format(seen_sample_ids[sample_id]),
                        "sample_id",
                        sample_id,
                    )
                else:
                    seen_sample_ids[sample_id] = row_number

            observation_time = tuple(
                (field, normalized[field])
                for field in ("sample_timestamp", "sample_date", "season", "year")
                if normalized.get(field) and not is_missing(normalized[field])
            )
            if observation_time:
                for id_field in ("station_id", "well_id"):
                    station_id = normalized.get(id_field, "")
                    if not station_id or is_missing(station_id):
                        continue
                    observation_key = (id_field, station_id, observation_time)
                    if observation_key in seen_station_observations:
                        _add_anomaly(
                            anomalies,
                            row_number,
                            "duplicate_station_observation",
                            "station/well ID repeats for the same date, timestamp, season, or year",
                            id_field,
                            station_id,
                        )
                        break
                    seen_station_observations.add(observation_key)

            for column in normalized:
                value = normalized[column]
                if not is_measurement_column(column):
                    continue
                if is_missing(value):
                    _add_anomaly(
                        anomalies,
                        row_number,
                        "missing_measurement",
                        "recognized chemical reading is blank or uses a missing-value marker",
                        column,
                        value,
                    )
                elif parse_number(value) is None:
                    _add_anomaly(
                        anomalies,
                        row_number,
                        "invalid_measurement",
                        "measurement is not a finite numeric value",
                        column,
                        value,
                    )

            latitude = parse_number(normalized.get("latitude", ""))
            longitude = parse_number(normalized.get("longitude", ""))
            if (
                latitude is not None
                and longitude is not None
                and TELANGANA_LONGITUDE_RANGE[0] <= latitude <= TELANGANA_LONGITUDE_RANGE[1]
                and TELANGANA_LATITUDE_RANGE[0] <= longitude <= TELANGANA_LATITUDE_RANGE[1]
            ):
                _add_anomaly(
                    anomalies,
                    row_number,
                    "likely_swapped_coordinates",
                    "latitude falls in Telangana's longitude range and longitude in its latitude range",
                    "latitude,longitude",
                    "{},{}".format(normalized.get("latitude", ""), normalized.get("longitude", "")),
                )
            rows.append(normalized)

    return output_headers, rows, anomalies


def ingest(input_dir, output_dir):
    files = sorted(path for path in input_dir.glob("*.csv") if path.is_file())
    if not files:
        raise ValueError("no CSV source files found in {}".format(input_dir))

    source_results = []
    all_headers = ["source_file"]
    total_rows = 0
    total_anomalies = 0
    for path in files:
        headers, rows, anomalies = read_source(path)
        source_results.append((path, headers, rows, anomalies, source_header_schema(path)))
        for header in headers:
            if header not in all_headers:
                all_headers.append(header)
        total_rows += len(rows)
        total_anomalies += len(anomalies)

    if total_rows == 0:
        raise ValueError("the CSV source files contained no observation rows")

    output_dir.mkdir(parents=True, exist_ok=True)
    with (output_dir / OUTPUT_NAME).open("w", newline="", encoding="utf-8-sig") as output:
        writer = csv.DictWriter(output, fieldnames=all_headers, extrasaction="ignore")
        writer.writeheader()
        for path, _headers, rows, _anomalies, _schema in source_results:
            for row in rows:
                writer.writerow(dict({"source_file": path.name}, **row))

    report = {
        "input_directory": str(input_dir),
        "output_file": OUTPUT_NAME,
        "total_rows": total_rows,
        "total_anomalies": total_anomalies,
        "sources": [
            {
                "file": path.name,
                "rows": len(rows),
                "anomalies": len(anomalies),
                "headers": schema,
                "anomaly_details": anomalies,
            }
            for path, _headers, rows, anomalies, schema in source_results
        ],
        "notes": [
            "Anomalies are data-quality flags, not findings about groundwater safety.",
            "No concentration thresholds or environmental conclusions are applied.",
            "Date and timestamp source strings are retained in *_raw columns when parsed.",
            "Repeated well/station IDs are only flagged for the same observation period.",
        ],
    }
    with (output_dir / REPORT_NAME).open("w", encoding="utf-8") as output:
        json.dump(report, output, indent=2, ensure_ascii=False)
        output.write("\n")
    return total_rows, total_anomalies


def main(argv=None):
    project_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, default=project_root / "data" / "raw")
    parser.add_argument("--output-dir", type=Path, default=project_root / "data" / "processed")
    args = parser.parse_args(argv)
    try:
        row_count, anomaly_count = ingest(args.input_dir, args.output_dir)
    except (OSError, csv.Error, ValueError) as error:
        print("Ingestion failed: {}".format(error), file=sys.stderr)
        return 1
    print("Processed {:,} rows with {:,} data-quality flag(s).".format(row_count, anomaly_count))
    print("Observations: {}".format(args.output_dir / OUTPUT_NAME))
    print("Quality report: {}".format(args.output_dir / REPORT_NAME))
    return 0


if __name__ == "__main__":
    sys.exit(main())
