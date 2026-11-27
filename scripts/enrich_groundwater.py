"""Optionally join normalized observations to precipitation and Sentinel-2 indices."""

import argparse
import csv
import datetime as dt
import hashlib
import json
import math
import os
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path


OPEN_METEO_URL = "https://archive-api.open-meteo.com/v1/archive"
PLANETARY_COMPUTER_STAC_URL = "https://planetarycomputer.microsoft.com/api/stac/v1"
SENTINEL_COLLECTION = "sentinel-2-l2a"
SENTINEL_CLOUD_LIMIT = 20.0
SCENE_WINDOW_DAYS = 30
PRECIPITATION_WINDOW_DAYS = 30
NEIGHBORHOOD_RADIUS_METERS = 2000
PIXEL_SIZE_METERS = 10
OUTPUT_FIELDS = [
    "enrichment_observation_date",
    "precipitation_30d_mm",
    "precipitation_window_start",
    "precipitation_window_end",
    "precipitation_valid_days",
    "precipitation_status",
    "precipitation_error",
    "sentinel2_scene_datetime",
    "sentinel2_scene_id",
    "sentinel2_scene_cloud_cover",
    "sentinel2_window_start",
    "sentinel2_window_end",
    "sentinel2_radius_m",
    "sentinel2_ndvi_median",
    "sentinel2_ndwi_green_nir_median",
    "sentinel2_valid_pixel_count",
    "sentinel2_status",
    "sentinel2_error",
]


def observation_date(row):
    for field in ("sample_date", "sample_timestamp"):
        value = (row.get(field) or "").strip()
        if not value or value.lower() in {"na", "n/a", "null", "none", "nan", "-"}:
            continue
        try:
            return dt.date.fromisoformat(value)
        except ValueError:
            try:
                return dt.datetime.fromisoformat(value.replace("Z", "+00:00")).date()
            except ValueError:
                continue
    return None


def precipitation_window(sample_day):
    """Return 30 inclusive UTC calendar dates ending on the sample date."""
    end_date = sample_day
    start_date = end_date - dt.timedelta(days=PRECIPITATION_WINDOW_DAYS - 1)
    return start_date, end_date


def sentinel_window(sample_day):
    """Return the inclusive 30-calendar-day-before/after search interval."""
    return (
        sample_day - dt.timedelta(days=SCENE_WINDOW_DAYS),
        sample_day + dt.timedelta(days=SCENE_WINDOW_DAYS),
    )


def _cache_key(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _write_json_cache(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=str(path.parent), suffix=".tmp", delete=False
        ) as temporary:
            temporary_path = Path(temporary.name)
            json.dump(value, temporary, ensure_ascii=True)
        os.replace(str(temporary_path), str(path))
    finally:
        if temporary_path is not None and temporary_path.exists():
            temporary_path.unlink()


def _read_json_cache(path):
    with path.open("r", encoding="utf-8") as cached:
        return json.load(cached)


def _http_json(url, payload=None, timeout=45):
    if payload is None:
        request = urllib.request.Request(
            url, headers={"User-Agent": "Telangana-Groundwater-Quality-Mapper/0.1"}
        )
    else:
        request = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Accept": "application/geo+json, application/json",
                "User-Agent": "Telangana-Groundwater-Quality-Mapper/0.1",
            },
            method="POST",
        )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


class OpenMeteoClient:
    def __init__(self, cache_dir, timeout=45):
        self.cache_dir = Path(cache_dir) / "open_meteo"
        self.timeout = timeout

    def precipitation(self, latitude, longitude, sample_day):
        start_date, end_date = precipitation_window(sample_day)
        query = {
            "latitude": "{:.6f}".format(latitude),
            "longitude": "{:.6f}".format(longitude),
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
            "daily": "precipitation_sum",
            "timezone": "UTC",
        }
        cache_path = self.cache_dir / (_cache_key(query) + ".json")
        if cache_path.exists():
            payload = _read_json_cache(cache_path)
        else:
            url = "{}?{}".format(OPEN_METEO_URL, urllib.parse.urlencode(query))
            payload = _http_json(url, timeout=self.timeout)
            _write_json_cache(cache_path, payload)

        if payload.get("error"):
            raise RuntimeError(payload.get("reason", "Open-Meteo returned an error"))
        daily = payload.get("daily") or {}
        dates = daily.get("time") or []
        values = daily.get("precipitation_sum") or []
        expected_dates = [
            (start_date + dt.timedelta(days=offset)).isoformat()
            for offset in range(PRECIPITATION_WINDOW_DAYS)
        ]
        parsed_values = []
        for value in values:
            try:
                number = float(value)
            except (TypeError, ValueError):
                parsed_values.append(None)
                continue
            parsed_values.append(number if math.isfinite(number) else None)

        valid_days = sum(value is not None for value in parsed_values)
        result = {
            "precipitation_30d_mm": None,
            "precipitation_window_start": start_date.isoformat(),
            "precipitation_window_end": end_date.isoformat(),
            "precipitation_valid_days": valid_days,
            "precipitation_status": "incomplete_window",
            "precipitation_error": "",
        }
        if dates == expected_dates and len(parsed_values) == PRECIPITATION_WINDOW_DAYS:
            if valid_days == PRECIPITATION_WINDOW_DAYS:
                result["precipitation_30d_mm"] = round(sum(parsed_values), 3)
                result["precipitation_status"] = "ok"
        return result


def _datetime_from_item(item):
    item_datetime = getattr(item, "datetime", None)
    if item_datetime is None:
        properties = item.get("properties", {}) if isinstance(item, dict) else item.properties
        value = properties.get("datetime")
        if not value:
            return None
        try:
            item_datetime = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if item_datetime.tzinfo is None:
        return item_datetime.replace(tzinfo=dt.timezone.utc)
    return item_datetime.astimezone(dt.timezone.utc)


def _item_property(item, key):
    properties = item.get("properties", {}) if isinstance(item, dict) else item.properties
    return properties.get(key)


def _item_id(item):
    return item.get("id", "") if isinstance(item, dict) else item.id


def rank_scenes(items, sample_day, max_cloud_cover=SENTINEL_CLOUD_LIMIT):
    """Order in-window, cloud-filtered scenes by distance; ties prefer earlier."""
    start_date, end_date = sentinel_window(sample_day)
    candidates = []
    for item in items:
        scene_datetime = _datetime_from_item(item)
        cloud_cover = _item_property(item, "eo:cloud_cover")
        if scene_datetime is None or cloud_cover is None:
            continue
        try:
            cloud_cover = float(cloud_cover)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(cloud_cover) or cloud_cover > max_cloud_cover:
            continue
        if not start_date <= scene_datetime.date() <= end_date:
            continue
        candidates.append((item, scene_datetime, cloud_cover))
    if not candidates:
        return []
    return sorted(
        candidates,
        key=lambda candidate: (
            abs((candidate[1].date() - sample_day).days),
            candidate[1].date() > sample_day,
            candidate[1],
        ),
    )


def select_nearest_scene(items, sample_day, max_cloud_cover=SENTINEL_CLOUD_LIMIT):
    """Select the nearest in-window, cloud-filtered item; ties prefer earlier scenes."""
    candidates = rank_scenes(items, sample_day, max_cloud_cover)
    return candidates[0] if candidates else None


def _utm_circle(latitude, longitude, radius_meters):
    from shapely import transform as transform_geometry
    from pyproj import CRS, Transformer
    from shapely.geometry import Point

    zone = max(1, min(60, int(math.floor((longitude + 180) / 6)) + 1))
    epsg = (32600 if latitude >= 0 else 32700) + zone
    utm_crs = CRS.from_epsg(epsg)
    to_utm = Transformer.from_crs("EPSG:4326", utm_crs, always_xy=True)
    to_wgs84 = Transformer.from_crs(utm_crs, "EPSG:4326", always_xy=True)
    center_x, center_y = to_utm.transform(longitude, latitude)
    circle = Point(center_x, center_y).buffer(radius_meters, quad_segs=128)
    wgs84_circle = transform_geometry(circle, to_wgs84.transform, interleaved=False)
    return center_x, center_y, utm_crs, circle, wgs84_circle


class Sentinel2Client:
    def __init__(self, cache_dir, timeout=45):
        self.cache_dir = Path(cache_dir) / "sentinel2"
        self.timeout = timeout

    def _search_items(self, circle_geojson, start_date, end_date):
        from pystac import Item
        from pystac_client import Client

        query = {
            "collections": [SENTINEL_COLLECTION],
            "intersects": circle_geojson,
            "datetime": "{}T00:00:00Z/{}T23:59:59Z".format(start_date, end_date),
            "query": {"eo:cloud_cover": {"lte": SENTINEL_CLOUD_LIMIT}},
            "max_items": 500,
        }
        cache_path = self.cache_dir / ("search-" + _cache_key(query) + ".json")
        if cache_path.exists():
            item_dicts = _read_json_cache(cache_path).get("items", [])
            return [Item.from_dict(item_dict) for item_dict in item_dicts]

        catalog = Client.open(PLANETARY_COMPUTER_STAC_URL, timeout=self.timeout)
        search = catalog.search(
            collections=query["collections"],
            intersects=query["intersects"],
            datetime=query["datetime"],
            query=query["query"],
            max_items=query["max_items"],
        )
        items = list(search.items())
        _write_json_cache(cache_path, {"items": [item.to_dict() for item in items]})
        return items

    def _read_band(self, href, grid, destination_shape, categorical=False):
        import numpy as np
        import rasterio
        from rasterio.enums import Resampling
        from rasterio.warp import reproject

        fill = 0 if categorical else np.nan
        destination = np.full(destination_shape, fill, dtype=np.uint8 if categorical else np.float32)
        with rasterio.Env(GDAL_HTTP_TIMEOUT=str(self.timeout)):
            with rasterio.open(href) as source:
                reproject(
                    source=rasterio.band(source, 1),
                    destination=destination,
                    src_transform=source.transform,
                    src_crs=source.crs,
                    src_nodata=source.nodata,
                    dst_transform=grid["transform"],
                    dst_crs=grid["crs"],
                    dst_nodata=fill,
                    resampling=Resampling.nearest if categorical else Resampling.bilinear,
                )
        return destination

    def _scene_indices(self, item, latitude, longitude, radius_meters):
        import numpy as np
        import planetary_computer
        from rasterio.transform import from_origin

        item_id = _item_id(item)
        cache_key = {
            "item_id": item_id,
            "latitude": round(latitude, 6),
            "longitude": round(longitude, 6),
            "radius_meters": radius_meters,
            "pixel_size_meters": PIXEL_SIZE_METERS,
        }
        result_cache = self.cache_dir / ("sample-" + _cache_key(cache_key) + ".json")
        if result_cache.exists():
            return _read_json_cache(result_cache)

        assets = item.assets if not isinstance(item, dict) else item.get("assets", {})
        missing_assets = [name for name in ("B03", "B04", "B08", "SCL") if name not in assets]
        if missing_assets:
            return {
                "sentinel2_status": "missing_asset",
                "sentinel2_error": "missing required asset(s): {}".format(", ".join(missing_assets)),
                "sentinel2_valid_pixel_count": 0,
            }

        center_x, center_y, utm_crs, _circle, _wgs84_circle = _utm_circle(
            latitude, longitude, radius_meters
        )
        width = int(math.ceil(2 * radius_meters / PIXEL_SIZE_METERS))
        height = width
        xmin = center_x - width * PIXEL_SIZE_METERS / 2
        ymax = center_y + height * PIXEL_SIZE_METERS / 2
        grid_transform = from_origin(xmin, ymax, PIXEL_SIZE_METERS, PIXEL_SIZE_METERS)
        grid = {"transform": grid_transform, "crs": utm_crs}
        shape = (height, width)

        signed_item = planetary_computer.sign(item) if not isinstance(item, dict) else item
        signed_assets = signed_item.assets if not isinstance(signed_item, dict) else signed_item.get("assets", {})

        def href_for(asset):
            value = signed_assets[asset]
            return value.href if hasattr(value, "href") else value.get("href")

        green = self._read_band(href_for("B03"), grid, shape)
        red = self._read_band(href_for("B04"), grid, shape)
        nir = self._read_band(href_for("B08"), grid, shape)
        scl = self._read_band(href_for("SCL"), grid, shape, categorical=True)
        x = xmin + (np.arange(width, dtype=np.float64) + 0.5) * PIXEL_SIZE_METERS
        y = ymax - (np.arange(height, dtype=np.float64) + 0.5) * PIXEL_SIZE_METERS
        inside_circle = (
            (x[np.newaxis, :] - center_x) ** 2
            + (y[:, np.newaxis] - center_y) ** 2
            <= radius_meters ** 2
        )
        clear_surface = np.isin(scl, (4, 5, 6))
        denominators_valid = ((nir + red) != 0) & ((green + nir) != 0)
        valid = (
            inside_circle
            & clear_surface
            & np.isfinite(green)
            & np.isfinite(red)
            & np.isfinite(nir)
            & (green > 0)
            & (red > 0)
            & (nir > 0)
            & denominators_valid
        )
        count = int(valid.sum())
        result = {
            "sentinel2_status": "no_valid_pixels",
            "sentinel2_error": "",
            "sentinel2_valid_pixel_count": count,
        }
        if count:
            ndvi = (nir[valid] - red[valid]) / (nir[valid] + red[valid])
            ndwi = (green[valid] - nir[valid]) / (green[valid] + nir[valid])
            result.update({
                "sentinel2_status": "ok",
                "sentinel2_ndvi_median": float(np.median(ndvi)),
                "sentinel2_ndwi_green_nir_median": float(np.median(ndwi)),
            })
        _write_json_cache(result_cache, result)
        return result

    def enrich(self, latitude, longitude, sample_day):
        start_date, end_date = sentinel_window(sample_day)
        _center_x, _center_y, _utm_crs, circle, wgs84_circle = _utm_circle(
            latitude, longitude, NEIGHBORHOOD_RADIUS_METERS
        )
        search_items = self._search_items(
            wgs84_circle.__geo_interface__, start_date.isoformat(), end_date.isoformat()
        )
        ranked_scenes = rank_scenes(search_items, sample_day)
        result = {
            "sentinel2_scene_datetime": "",
            "sentinel2_scene_id": "",
            "sentinel2_scene_cloud_cover": "",
            "sentinel2_window_start": start_date.isoformat(),
            "sentinel2_window_end": end_date.isoformat(),
            "sentinel2_radius_m": NEIGHBORHOOD_RADIUS_METERS,
            "sentinel2_ndvi_median": None,
            "sentinel2_ndwi_green_nir_median": None,
            "sentinel2_valid_pixel_count": 0,
            "sentinel2_status": "no_suitable_scene",
            "sentinel2_error": "",
        }
        if not ranked_scenes:
            return result
        nearest_result = None
        failures = []
        for item, scene_datetime, cloud_cover in ranked_scenes:
            try:
                indices = self._scene_indices(
                    item, latitude, longitude, NEIGHBORHOOD_RADIUS_METERS
                )
            except Exception as error:
                failures.append(str(error))
                continue
            scene_result = {
                "sentinel2_scene_datetime": scene_datetime.isoformat(),
                "sentinel2_scene_id": _item_id(item),
                "sentinel2_scene_cloud_cover": cloud_cover,
            }
            scene_result.update(indices)
            if indices.get("sentinel2_status") == "ok":
                result.update(scene_result)
                return result
            if nearest_result is None:
                nearest_result = scene_result
        if nearest_result is not None:
            result.update(nearest_result)
        elif failures:
            raise RuntimeError("; ".join(failures))
        return result


def _base_enrichment_fields(sample_day):
    precipitation_start, precipitation_end = (
        precipitation_window(sample_day) if sample_day else (None, None)
    )
    scene_start, scene_end = sentinel_window(sample_day) if sample_day else (None, None)
    values = {field: "" for field in OUTPUT_FIELDS}
    values.update({
        "enrichment_observation_date": sample_day.isoformat() if sample_day else "",
        "precipitation_30d_mm": None,
        "precipitation_window_start": precipitation_start.isoformat() if precipitation_start else "",
        "precipitation_window_end": precipitation_end.isoformat() if precipitation_end else "",
        "precipitation_valid_days": 0,
        "precipitation_status": "",
        "precipitation_error": "",
        "sentinel2_scene_datetime": "",
        "sentinel2_scene_id": "",
        "sentinel2_scene_cloud_cover": "",
        "sentinel2_window_start": scene_start.isoformat() if scene_start else "",
        "sentinel2_window_end": scene_end.isoformat() if scene_end else "",
        "sentinel2_radius_m": NEIGHBORHOOD_RADIUS_METERS,
        "sentinel2_ndvi_median": None,
        "sentinel2_ndwi_green_nir_median": None,
        "sentinel2_valid_pixel_count": 0,
        "sentinel2_status": "",
        "sentinel2_error": "",
    })
    return values


def enrich_row(row, precipitation_client, sentinel_client):
    enriched = dict(row)
    sample_day = observation_date(row)
    enriched.update(_base_enrichment_fields(sample_day))
    if sample_day is None:
        enriched["precipitation_status"] = "missing_or_unparseable_observation_date"
        enriched["sentinel2_status"] = "missing_or_unparseable_observation_date"
        return enriched

    try:
        latitude = float((row.get("latitude") or "").strip())
        longitude = float((row.get("longitude") or "").strip())
        if not math.isfinite(latitude) or not math.isfinite(longitude):
            raise ValueError("coordinates must be finite numbers")
        if not -90 <= latitude <= 90 or not -180 <= longitude <= 180:
            raise ValueError("coordinates outside the valid global range")
    except (AttributeError, ValueError) as error:
        enriched["precipitation_status"] = "invalid_or_missing_coordinates"
        enriched["sentinel2_status"] = "invalid_or_missing_coordinates"
        enriched["precipitation_error"] = str(error)
        enriched["sentinel2_error"] = str(error)
        return enriched

    try:
        enriched.update(
            precipitation_client.precipitation(latitude, longitude, sample_day)
        )
    except Exception as error:
        enriched["precipitation_status"] = "error"
        enriched["precipitation_error"] = str(error)

    try:
        enriched.update(sentinel_client.enrich(latitude, longitude, sample_day))
    except Exception as error:
        enriched["sentinel2_status"] = "error"
        enriched["sentinel2_error"] = str(error)
    return enriched


def enrich_file(
    input_path,
    output_path,
    cache_dir,
    limit=None,
    source_file=None,
    date_from=None,
    date_to=None,
    well_names=None,
):
    if limit is not None and limit < 1:
        raise ValueError("--limit must be a positive integer")
    try:
        date_from = dt.date.fromisoformat(date_from) if date_from else None
        date_to = dt.date.fromisoformat(date_to) if date_to else None
    except ValueError as error:
        raise ValueError("--date-from and --date-to must use YYYY-MM-DD") from error
    if date_from and date_to and date_from > date_to:
        raise ValueError("--date-from must not be later than --date-to")
    selected_well_names = {
        name.strip().casefold()
        for name in (well_names or [])
        if name.strip()
    }
    input_path = Path(input_path)
    output_path = Path(output_path)
    with input_path.open("r", newline="", encoding="utf-8-sig", errors="replace") as source:
        reader = csv.DictReader(source)
        if not reader.fieldnames:
            raise ValueError("input CSV has no header row")
        input_fields = reader.fieldnames
        rows = []
        for row in reader:
            if limit is not None and len(rows) >= limit:
                break
            if source_file and row.get("source_file") != source_file:
                continue
            if selected_well_names and (
                (row.get("well_name") or "").strip().casefold()
                not in selected_well_names
            ):
                continue
            if date_from or date_to:
                sample_day = observation_date(row)
                if sample_day is None:
                    continue
                if date_from and sample_day < date_from:
                    continue
                if date_to and sample_day > date_to:
                    continue
            rows.append(row)
    if not rows:
        raise ValueError(
            "input CSV contains no observations matching the selected filters"
        )

    precipitation_client = OpenMeteoClient(cache_dir)
    sentinel_client = Sentinel2Client(cache_dir)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_fields = list(dict.fromkeys(input_fields + OUTPUT_FIELDS))
    with output_path.open("w", newline="", encoding="utf-8-sig") as output:
        writer = csv.DictWriter(output, fieldnames=output_fields, extrasaction="ignore")
        writer.writeheader()
        for index, row in enumerate(rows, start=1):
            writer.writerow(enrich_row(row, precipitation_client, sentinel_client))
            print("Enriched {}/{} observation(s)".format(index, len(rows)))
    return len(rows)


def main(argv=None):
    project_root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input",
        type=Path,
        default=project_root / "data" / "processed" / "observations.csv",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=project_root / "data" / "processed" / "enriched_observations.csv",
    )
    parser.add_argument(
        "--cache-dir",
        type=Path,
        default=project_root / "data" / "cache" / "enrichment",
    )
    parser.add_argument(
        "--limit",
        type=int,
        help="process at most this many rows (useful for a small live validation)",
    )
    parser.add_argument(
        "--source-file",
        help="enrich only rows whose source_file exactly matches this name",
    )
    parser.add_argument(
        "--date-from",
        help="include only observations on or after this actual YYYY-MM-DD sample date",
    )
    parser.add_argument(
        "--date-to",
        help="include only observations on or before this actual YYYY-MM-DD sample date",
    )
    parser.add_argument(
        "--well-name",
        action="append",
        help="include only this well name; may be supplied more than once",
    )
    args = parser.parse_args(argv)
    try:
        count = enrich_file(
            args.input,
            args.output,
            args.cache_dir,
            args.limit,
            args.source_file,
            args.date_from,
            args.date_to,
            args.well_name,
        )
    except (OSError, csv.Error, ValueError) as error:
        print("Enrichment failed: {}".format(error), file=sys.stderr)
        return 1
    print("Wrote {} enriched row(s) to {}".format(count, args.output))
    return 0


if __name__ == "__main__":
    sys.exit(main())
