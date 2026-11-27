"""Prepare coordinate-safe seasonal observations and limit classifications."""

import numpy as np
import pandas as pd

from scripts.ingest_groundwater import (
    TELANGANA_LATITUDE_RANGE,
    TELANGANA_LONGITUDE_RANGE,
)
from scripts.seasonal_hypothesis import (
    COORDINATE_TOLERANCE_METERS,
    POST_SOURCE,
    PRE_SOURCE,
    _station_key,
    _distance_meters,
    pair_seasonal_observations,
)


CHEMICAL_LIMITS = {
    "nitrate": {
        "label": "Nitrate (as NO3)",
        "unit": "mg/L assumed",
        "bis_acceptable": 45.0,
        "bis_permissible": 45.0,
        "who_guideline": 50.0,
    },
    "fluoride": {
        "label": "Fluoride",
        "unit": "mg/L assumed",
        "bis_acceptable": 1.0,
        "bis_permissible": 1.5,
        "who_guideline": 1.5,
    },
    "chloride": {
        "label": "Chloride",
        "unit": "mg/L assumed",
        "bis_acceptable": 250.0,
        "bis_permissible": 1000.0,
        "who_guideline": None,
    },
    "sulfate": {
        "label": "Sulfate",
        "unit": "mg/L assumed",
        "bis_acceptable": 200.0,
        "bis_permissible": 400.0,
        "who_guideline": None,
    },
    "tds": {
        "label": "Total dissolved solids (TDS)",
        "unit": "mg/L assumed",
        "bis_acceptable": 500.0,
        "bis_permissible": 2000.0,
        "who_guideline": None,
    },
}

STANDARD_REFERENCES = {
    "bis": "BIS IS 10500:2012, Table 2 (acceptable and permissible limits)",
    "who": (
        "WHO Guidelines for Drinking-water Quality, 4th edition incorporating "
        "the first and second addenda (2022), chemical summary tables"
    ),
}

SEASONAL_LABELS = {
    PRE_SOURCE: "2025 pre-monsoon",
    POST_SOURCE: "2024 post-monsoon",
}
CGWB_SOURCE = "gwq_chemical_parameter_manual_cgwb_ts_1961_2025.csv"


def classify_measurement(measure, value):
    """Return separate BIS and WHO categories; never invent missing values."""
    if measure not in CHEMICAL_LIMITS:
        raise ValueError("unsupported chemical measure: {}".format(measure))
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = np.nan
    limits = CHEMICAL_LIMITS[measure]
    if not np.isfinite(number):
        return {
            "bis_status": "no_measurement",
            "who_status": "no_measurement",
            "value": np.nan,
        }

    if number <= limits["bis_acceptable"]:
        bis_status = "within_bis_acceptable"
    elif number <= limits["bis_permissible"]:
        bis_status = "above_bis_acceptable_within_permissible"
    else:
        bis_status = "above_bis_permissible"

    who_limit = limits["who_guideline"]
    if who_limit is None:
        who_status = "no_who_health_based_guideline"
    elif number <= who_limit:
        who_status = "at_or_below_who_guideline"
    else:
        who_status = "above_who_guideline"
    return {
        "bis_status": bis_status,
        "who_status": who_status,
        "value": number,
    }


def prepare_dashboard_data(observations, enriched=None):
    """Pair seasonal rows and attach only successful, coordinate-matched covariates."""
    pairs, pairing_counts = pair_seasonal_observations(observations)
    for measure in CHEMICAL_LIMITS:
        pre_column = "{}_pre".format(measure)
        post_column = "{}_post".format(measure)
        if pre_column not in pairs.columns or post_column not in pairs.columns:
            pairs[pre_column] = np.nan
            pairs[post_column] = np.nan
        pairs[pre_column] = pd.to_numeric(pairs[pre_column], errors="coerce")
        pairs[post_column] = pd.to_numeric(pairs[post_column], errors="coerce")
        pairs["{}_delta_post_minus_pre".format(measure)] = (
            pairs[post_column] - pairs[pre_column]
        )
        for suffix in ("pre", "post"):
            categories = pairs["{}_{}".format(measure, suffix)].map(
                lambda value: classify_measurement(measure, value)
            )
            pairs["{}_bis_status_{}".format(measure, suffix)] = categories.map(
                lambda result: result["bis_status"]
            )
            pairs["{}_who_status_{}".format(measure, suffix)] = categories.map(
                lambda result: result["who_status"]
            )

    pairs = _attach_enrichment(pairs, enriched)
    pairs["map_coordinate_in_telanganabounds"] = (
        pairs["latitude_post"].between(*TELANGANA_LATITUDE_RANGE)
        & pairs["longitude_post"].between(*TELANGANA_LONGITUDE_RANGE)
    )
    return pairs, pairing_counts


def prepare_dated_cgwb_reference(enriched):
    """Keep actual-dated CGWB enrichment separate from undated seasonal rows."""
    required = {
        "source_file", "sample_timestamp", "well_name", "latitude", "longitude",
        "precipitation_status", "precipitation_30d_mm",
        "sentinel2_status", "sentinel2_ndvi_median",
    }
    if enriched is None:
        return pd.DataFrame(columns=sorted(required))
    missing_columns = required.difference(enriched.columns)
    if missing_columns:
        raise ValueError(
            "enriched observations missing columns: {}".format(
                ", ".join(sorted(missing_columns))
            )
        )
    dated = enriched.loc[enriched["source_file"] == CGWB_SOURCE].copy()
    dated["observation_date"] = pd.to_datetime(
        dated["sample_timestamp"], errors="coerce", utc=True
    )
    dated["latitude"] = pd.to_numeric(dated["latitude"], errors="coerce")
    dated["longitude"] = pd.to_numeric(dated["longitude"], errors="coerce")
    dated["precipitation_30d_mm"] = pd.to_numeric(
        dated["precipitation_30d_mm"], errors="coerce"
    )
    dated["sentinel2_ndvi_median"] = pd.to_numeric(
        dated["sentinel2_ndvi_median"], errors="coerce"
    )
    valid = (
        dated["observation_date"].notna()
        & dated["latitude"].between(*TELANGANA_LATITUDE_RANGE)
        & dated["longitude"].between(*TELANGANA_LONGITUDE_RANGE)
    )
    return dated.loc[valid].copy()


def _attach_enrichment(pairs, enriched):
    result = pairs.copy()
    enrichment_fields = {
        "precipitation_status": "precipitation_status",
        "precipitation_30d_mm": "precipitation_30d_mm",
        "sentinel2_status": "sentinel2_status",
        "sentinel2_ndvi_median": "sentinel2_ndvi_median",
    }
    if enriched is not None:
        required = {
            "source_file", "station_id", "latitude", "longitude",
            *enrichment_fields,
        }
        missing_columns = required.difference(enriched.columns)
        if missing_columns:
            raise ValueError(
                "enriched observations missing columns: {}".format(
                    ", ".join(sorted(missing_columns))
                )
            )
        seasonal_enriched = enriched.loc[
            enriched["source_file"].isin(SEASONAL_LABELS)
        ].copy()
        seasonal_enriched["_station_key"] = _station_key(
            seasonal_enriched["station_id"]
        )
        seasonal_enriched["_latitude"] = pd.to_numeric(
            seasonal_enriched["latitude"], errors="coerce"
        )
        seasonal_enriched["_longitude"] = pd.to_numeric(
            seasonal_enriched["longitude"], errors="coerce"
        )
        for source_file in SEASONAL_LABELS:
            station_keys = seasonal_enriched.loc[
                seasonal_enriched["source_file"] == source_file, "_station_key"
            ].dropna()
            if station_keys.duplicated().any():
                raise ValueError(
                    "{} has duplicate enriched station rows; refusing ambiguous pairing".format(
                        source_file
                    )
                )

        for source_file, suffix in ((PRE_SOURCE, "pre"), (POST_SOURCE, "post")):
            source_rows = seasonal_enriched.loc[
                seasonal_enriched["source_file"] == source_file,
                ["_station_key", "_latitude", "_longitude"] + list(enrichment_fields),
            ].copy()
            source_rows = source_rows.rename(columns={
                "_latitude": "_enrichment_latitude",
                "_longitude": "_enrichment_longitude",
                **{
                    column: "{}_{}".format(column, suffix)
                    for column in enrichment_fields
                },
            })
            source_rows["_enrichment_row_found"] = True
            result = result.merge(
                source_rows,
                on="_station_key",
                how="left",
                validate="one_to_one",
            )
            distance = _distance_meters(
                result["latitude_{}".format(suffix)],
                result["longitude_{}".format(suffix)],
                result["_enrichment_latitude"],
                result["_enrichment_longitude"],
            )
            found = result["_enrichment_row_found"].astype("boolean").fillna(False)
            coordinates_valid = (
                result["_enrichment_latitude"].between(-90, 90)
                & result["_enrichment_longitude"].between(-180, 180)
            )
            coordinate_match = (
                found
                & coordinates_valid
                & (distance <= COORDINATE_TOLERANCE_METERS)
            )
            for value_field, status_field in (
                ("precipitation_30d_mm", "precipitation_status"),
                ("sentinel2_ndvi_median", "sentinel2_status"),
            ):
                value_column = "{}_{}".format(value_field, suffix)
                status_column = "{}_{}".format(status_field, suffix)
                status_ok = result[status_column].astype("string").eq("ok").fillna(False)
                result[value_column] = pd.to_numeric(
                    result[value_column], errors="coerce"
                )
                result.loc[
                    ~coordinate_match | ~status_ok,
                    value_column,
                ] = np.nan
                missing_status = result[status_column].isna() | (
                    result[status_column].astype("string").str.strip().eq("").fillna(False)
                )
                result.loc[~found & missing_status, status_column] = "no_enrichment_row"
                result.loc[
                    found & ~coordinates_valid, status_column
                ] = "invalid_enrichment_coordinates"
                result.loc[
                    found & coordinates_valid & ~coordinate_match, status_column
                ] = "coordinate_mismatch"
                result.loc[
                    coordinate_match
                    & result[status_column].astype("string").eq("ok").fillna(False)
                    & result[value_column].isna(),
                    status_column,
                ] = "missing_value"
            result = result.drop(columns=[
                "_enrichment_latitude", "_enrichment_longitude",
                "_enrichment_row_found",
            ])
    else:
        for suffix in ("pre", "post"):
            result["precipitation_status_{}".format(suffix)] = "not_loaded"
            result["precipitation_30d_mm_{}".format(suffix)] = np.nan
            result["sentinel2_status_{}".format(suffix)] = "not_loaded"
            result["sentinel2_ndvi_median_{}".format(suffix)] = np.nan
    return result
