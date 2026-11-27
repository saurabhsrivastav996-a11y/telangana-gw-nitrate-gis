"""Download the Telangana groundwater-quality sources used by this project."""

import csv
import json
import os
import sys
import tempfile
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RAW_DIR = ROOT / "data" / "raw"
HEADERS = {"User-Agent": "Telangana-Groundwater-Quality-Mapper/0.1"}

CGWB_TS_URL = (
    "https://nwdp.nwic.gov.in/dataset/7bb1e7c7-bcc1-48bb-8bcd-32c19473804a/"
    "resource/11128af1-112d-4693-8510-ad39b0a1032f/download/"
    "gwq_chemical_parameter_manual_cgwb_ts_1961_2025.csv"
)

TG_GWD_JSON_SOURCES = {
    "tg_water_quality_2024_postmonsoon.csv": (
        "https://data.opentelugu.org/v1/groundwater-quality/tg-2024-post.r1.json",
        "post_monsoon",
        2024,
    ),
    "tg_water_quality_2025_premonsoon.csv": (
        "https://data.opentelugu.org/v1/groundwater-quality/tg-2025-pre.r1.json",
        "pre_monsoon",
        2025,
    ),
}


def fetch_bytes(url):
    request = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.read()


def unwrap_value(value):
    """Unwrap bilingual text fields into their English value."""
    if isinstance(value, dict) and "en" in value and set(value).issubset({"en", "te"}):
        return value["en"]
    return value


def flatten_record(record):
    """Flatten one level of nested JSON fields into CSV-compatible columns."""
    flattened = {}
    for key, value in record.items():
        value = unwrap_value(value)
        if isinstance(value, dict):
            for sub_key, sub_value in value.items():
                flattened["{}_{}".format(key, sub_key)] = unwrap_value(sub_value)
        else:
            flattened[key] = value
    return flattened


def find_records_list(payload):
    """Find a likely list of records in a JSON API envelope."""
    if isinstance(payload, list) and all(isinstance(item, dict) for item in payload):
        return payload
    if isinstance(payload, dict):
        for key in ("data", "wells", "rows", "records", "items"):
            if key in payload:
                found = find_records_list(payload[key])
                if found:
                    return found
        candidates = [find_records_list(value) for value in payload.values()]
        return max(candidates, key=len, default=[])
    return []


def write_records_csv(destination, records):
    if not records:
        raise ValueError("the JSON response contained no well records")
    fieldnames = list(dict.fromkeys(key for record in records for key in record))
    with destination.open("w", newline="", encoding="utf-8-sig") as output:
        writer = csv.DictWriter(output, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(records)


def _download_one(destination, url, metadata):
    content = fetch_bytes(url)
    if not content:
        raise ValueError("source returned an empty response")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=str(destination.parent), suffix=".tmp", delete=False
        ) as temporary:
            temporary_path = Path(temporary.name)
        if metadata is None:
            first_row = next(
                csv.reader(content.decode("utf-8-sig", errors="replace").splitlines()),
                [],
            )
            if not first_row or not any(field.strip() for field in first_row):
                raise ValueError("source response does not contain a CSV header")
            temporary_path.write_bytes(content)
        else:
            payload = json.loads(content.decode("utf-8"))
            records = find_records_list(payload)
            if not records:
                raise ValueError("could not locate well records in the JSON response")
            rows = [flatten_record(record) for record in records]
            season, year = metadata
            for row in rows:
                row.setdefault("season", season)
                row.setdefault("year", year)
            write_records_csv(temporary_path, rows)
        os.replace(str(temporary_path), str(destination))
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def download_sources(raw_dir=RAW_DIR):
    """Fetch all configured sources, returning any per-source failures."""
    raw_dir.mkdir(parents=True, exist_ok=True)
    sources = [
        ("gwq_chemical_parameter_manual_cgwb_ts_1961_2025.csv", CGWB_TS_URL, None),
    ]
    sources.extend(
        (filename, url, (season, year))
        for filename, (url, season, year) in TG_GWD_JSON_SOURCES.items()
    )
    failures = []
    for index, (filename, url, metadata) in enumerate(sources, start=1):
        destination = raw_dir / filename
        print("[{}/{}] Downloading {}".format(index, len(sources), filename))
        try:
            _download_one(destination, url, metadata)
            print("      Saved {:,} bytes to {}".format(destination.stat().st_size, destination))
        except Exception as error:
            failures.append((filename, error))
            print("      Failed: {}".format(error), file=sys.stderr)
    return failures


def main():
    failures = download_sources()
    if failures:
        print(
            "\n{} source download(s) failed; see the source URLs in {}.".format(
                len(failures), Path(__file__).name
            ),
            file=sys.stderr,
        )
        return 1
    print("\nAll configured source files were downloaded.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
