"""Pair real seasonal groundwater observations and summarize cautious contrasts."""

import numpy as np
import pandas as pd


PRE_SOURCE = "tg_water_quality_2025_premonsoon.csv"
POST_SOURCE = "tg_water_quality_2024_postmonsoon.csv"
COORDINATE_TOLERANCE_METERS = 100.0
MIN_MANDAL_PAIRS = 5
MIN_ASSOCIATION_PAIRS = 10
MIN_NDVI_GROUP_PAIRS = 5


def _station_key(values):
    keys = values.astype("string").str.strip().str.casefold()
    return keys.mask(keys.isin(["", "nan", "<na>"]))


def _distance_meters(latitude_a, longitude_a, latitude_b, longitude_b):
    earth_radius_m = 6371008.8
    lat_a = np.radians(latitude_a.astype(float))
    lon_a = np.radians(longitude_a.astype(float))
    lat_b = np.radians(latitude_b.astype(float))
    lon_b = np.radians(longitude_b.astype(float))
    delta_lat = lat_b - lat_a
    delta_lon = lon_b - lon_a
    haversine = (
        np.sin(delta_lat / 2) ** 2
        + np.cos(lat_a) * np.cos(lat_b) * np.sin(delta_lon / 2) ** 2
    )
    return 2 * earth_radius_m * np.arcsin(np.sqrt(np.clip(haversine, 0, 1)))


def _season_rows(observations, source_file):
    rows = observations.loc[observations["source_file"] == source_file].copy()
    rows["_station_key"] = _station_key(rows["station_id"])
    rows["_latitude"] = pd.to_numeric(rows["latitude"], errors="coerce")
    rows["_longitude"] = pd.to_numeric(rows["longitude"], errors="coerce")
    duplicate_keys = rows.loc[
        rows["_station_key"].notna()
        & rows["_station_key"].duplicated(keep=False),
        "_station_key",
    ].unique()
    if len(duplicate_keys):
        raise ValueError(
            "{} contains duplicate station IDs; refusing ambiguous pairing ({} IDs)".format(
                source_file, len(duplicate_keys)
            )
        )
    valid_coordinates = (
        rows["_latitude"].between(-90, 90)
        & rows["_longitude"].between(-180, 180)
    )
    eligible = rows.loc[
        rows["_station_key"].notna()
        & rows["_latitude"].notna()
        & rows["_longitude"].notna()
        & valid_coordinates
    ].copy()
    return rows, eligible


def pair_seasonal_observations(
    observations,
    pre_source=PRE_SOURCE,
    post_source=POST_SOURCE,
    coordinate_tolerance_m=COORDINATE_TOLERANCE_METERS,
):
    """Pair rows by station ID, retaining only coordinate matches within tolerance."""
    required = {
        "source_file", "station_id", "latitude", "longitude",
        "nitrate", "fluoride", "mandal",
    }
    missing_columns = required.difference(observations.columns)
    if missing_columns:
        raise ValueError("normalized observations missing columns: {}".format(
            ", ".join(sorted(missing_columns))
        ))

    pre_all, pre = _season_rows(observations, pre_source)
    post_all, post = _season_rows(observations, post_source)
    optional_measures = [
        measure
        for measure in ("chloride", "sulfate", "tds")
        if measure in observations.columns
    ]
    selected_columns = [
        "_station_key", "station_id", "_latitude", "_longitude",
        "nitrate", "fluoride", "mandal",
    ] + optional_measures
    pre = pre[selected_columns].rename(columns={
        "station_id": "station_id_pre",
        "_latitude": "latitude_pre",
        "_longitude": "longitude_pre",
        "nitrate": "nitrate_pre",
        "fluoride": "fluoride_pre",
        "mandal": "mandal_pre",
    })
    pre = pre.rename(columns={
        measure: "{}_pre".format(measure) for measure in optional_measures
    })
    post = post[selected_columns].rename(columns={
        "station_id": "station_id_post",
        "_latitude": "latitude_post",
        "_longitude": "longitude_post",
        "nitrate": "nitrate_post",
        "fluoride": "fluoride_post",
        "mandal": "mandal_post",
    })
    post = post.rename(columns={
        measure: "{}_post".format(measure) for measure in optional_measures
    })
    shared = pre.merge(post, on="_station_key", how="inner", validate="one_to_one")
    if not shared.empty:
        shared["coordinate_distance_m"] = _distance_meters(
            shared["latitude_pre"],
            shared["longitude_pre"],
            shared["latitude_post"],
            shared["longitude_post"],
        )
    else:
        shared["coordinate_distance_m"] = pd.Series(dtype=float)
    compatible = shared.loc[
        shared["coordinate_distance_m"] <= coordinate_tolerance_m
    ].copy()

    counts = {
        "pre_monsoon_rows": int(len(pre_all)),
        "post_monsoon_rows": int(len(post_all)),
        "pre_missing_station_id": int(pre_all["_station_key"].isna().sum()),
        "post_missing_station_id": int(post_all["_station_key"].isna().sum()),
        "pre_missing_or_invalid_coordinates": int(
            (~(
                pre_all["_latitude"].between(-90, 90)
                & pre_all["_longitude"].between(-180, 180)
            )).sum()
        ),
        "post_missing_or_invalid_coordinates": int(
            (~(
                post_all["_latitude"].between(-90, 90)
                & post_all["_longitude"].between(-180, 180)
            )).sum()
        ),
        "pre_eligible_stations": int(len(pre)),
        "post_eligible_stations": int(len(post)),
        "shared_station_ids": int(len(shared)),
        "coordinate_incompatible_pairs": int(
            (shared["coordinate_distance_m"] > coordinate_tolerance_m).sum()
        ),
        "coordinate_compatible_pairs": int(len(compatible)),
        "coordinate_tolerance_m": float(coordinate_tolerance_m),
    }
    return compatible, counts


def summarize_paired_changes(pairs, min_mandal_pairs=MIN_MANDAL_PAIRS):
    paired = pairs.copy()
    for metric in ("nitrate", "fluoride"):
        paired["{}_pre".format(metric)] = pd.to_numeric(
            paired["{}_pre".format(metric)], errors="coerce"
        )
        paired["{}_post".format(metric)] = pd.to_numeric(
            paired["{}_post".format(metric)], errors="coerce"
        )
        paired["{}_delta_post_minus_pre".format(metric)] = (
            paired["{}_post".format(metric)] - paired["{}_pre".format(metric)]
        )

    parameter_rows = []
    for metric in ("nitrate", "fluoride"):
        complete = paired.dropna(subset=[
            "{}_pre".format(metric), "{}_post".format(metric),
        ])
        delta = complete["{}_delta_post_minus_pre".format(metric)]
        parameter_rows.append({
            "parameter": metric,
            "complete_station_pairs": int(len(complete)),
            "median_pre_2025": complete["{}_pre".format(metric)].median(),
            "median_post_2024": complete["{}_post".format(metric)].median(),
            "median_post_2024_minus_pre_2025": delta.median(),
            "mean_post_2024_minus_pre_2025": delta.mean(),
        })
    parameter_summary = pd.DataFrame(parameter_rows)

    complete_both = paired.dropna(subset=[
        "nitrate_delta_post_minus_pre", "fluoride_delta_post_minus_pre",
    ]).copy()
    complete_both["_mandal_summary"] = (
        complete_both["mandal_post"].fillna("").astype(str).str.strip()
    )
    complete_both.loc[
        complete_both["_mandal_summary"] == "", "_mandal_summary"
    ] = "Unknown/missing"
    complete_both["expected_sign_pattern"] = (
        (complete_both["nitrate_delta_post_minus_pre"] > 0)
        & (complete_both["fluoride_delta_post_minus_pre"] < 0)
    )
    mandal_rows = []
    for mandal, group in complete_both.groupby("_mandal_summary", sort=True):
        count = int(len(group))
        nitrate_median = group["nitrate_delta_post_minus_pre"].median()
        fluoride_median = group["fluoride_delta_post_minus_pre"].median()
        if count < min_mandal_pairs:
            status = "insufficient_n"
        elif nitrate_median > 0 and fluoride_median < 0:
            status = "pattern_present_descriptively"
        else:
            status = "pattern_not_present_descriptively"
        mandal_rows.append({
            "mandal": mandal,
            "complete_nitrate_fluoride_pairs": count,
            "median_nitrate_post_2024_minus_pre_2025": nitrate_median,
            "median_fluoride_post_2024_minus_pre_2025": fluoride_median,
            "expected_sign_pattern_fraction": group["expected_sign_pattern"].mean(),
            "minimum_pairs": min_mandal_pairs,
            "descriptive_status": status,
        })
    mandal_summary = pd.DataFrame(mandal_rows)
    return paired, parameter_summary, mandal_summary


def environmental_associations(
    paired_changes,
    enriched,
    min_association_pairs=MIN_ASSOCIATION_PAIRS,
    min_ndvi_group_pairs=MIN_NDVI_GROUP_PAIRS,
    coordinate_tolerance_m=COORDINATE_TOLERANCE_METERS,
):
    """Associate paired chemical shifts with paired environmental differences."""
    required = {
        "source_file", "station_id", "latitude", "longitude",
        "precipitation_status", "precipitation_30d_mm",
        "sentinel2_status", "sentinel2_ndvi_median",
    }
    missing_columns = required.difference(enriched.columns)
    if missing_columns:
        raise ValueError("enriched observations missing columns: {}".format(
            ", ".join(sorted(missing_columns))
        ))

    seasonal = enriched.loc[
        enriched["source_file"].isin({PRE_SOURCE, POST_SOURCE})
    ].copy()
    seasonal["_station_key"] = _station_key(seasonal["station_id"])
    seasonal["_latitude"] = pd.to_numeric(seasonal["latitude"], errors="coerce")
    seasonal["_longitude"] = pd.to_numeric(seasonal["longitude"], errors="coerce")
    seasonal["_rainfall"] = pd.to_numeric(
        seasonal["precipitation_30d_mm"], errors="coerce"
    )
    seasonal["_ndvi"] = pd.to_numeric(
        seasonal["sentinel2_ndvi_median"], errors="coerce"
    )
    for source_file in (PRE_SOURCE, POST_SOURCE):
        source_keys = seasonal.loc[
            seasonal["source_file"] == source_file, "_station_key"
        ].dropna()
        if source_keys.duplicated().any():
            raise ValueError(
                "{} has duplicate enriched station rows; refusing ambiguous pairing".format(
                    source_file
                )
            )
    usable = seasonal.loc[
        seasonal["_station_key"].notna()
        & seasonal["_latitude"].notna()
        & seasonal["_longitude"].notna()
        & seasonal["_latitude"].between(-90, 90)
        & seasonal["_longitude"].between(-180, 180)
        & (seasonal["precipitation_status"] == "ok")
        & (seasonal["sentinel2_status"] == "ok")
        & seasonal["_rainfall"].notna()
        & seasonal["_ndvi"].notna()
    ].copy()
    pre = usable.loc[usable["source_file"] == PRE_SOURCE]
    post = usable.loc[usable["source_file"] == POST_SOURCE]

    pre = pre[[
        "_station_key", "_latitude", "_longitude", "_rainfall", "_ndvi",
    ]].rename(columns={
        "_latitude": "environment_latitude_pre",
        "_longitude": "environment_longitude_pre",
        "_rainfall": "precipitation_pre_mm",
        "_ndvi": "ndvi_pre",
    })
    post = post[[
        "_station_key", "_latitude", "_longitude", "_rainfall", "_ndvi",
    ]].rename(columns={
        "_latitude": "environment_latitude_post",
        "_longitude": "environment_longitude_post",
        "_rainfall": "precipitation_post_mm",
        "_ndvi": "ndvi_post",
    })
    environment = pre.merge(post, on="_station_key", how="inner", validate="one_to_one")
    if not environment.empty:
        environment["coordinate_distance_m"] = _distance_meters(
            environment["environment_latitude_pre"],
            environment["environment_longitude_pre"],
            environment["environment_latitude_post"],
            environment["environment_longitude_post"],
        )
    else:
        environment["coordinate_distance_m"] = pd.Series(dtype=float)
    environment_coordinate_mismatches = int(
        (environment["coordinate_distance_m"] > coordinate_tolerance_m).sum()
    )
    environment = environment.loc[
        environment["coordinate_distance_m"] <= coordinate_tolerance_m
    ].copy()
    features = paired_changes.merge(
        environment,
        on="_station_key",
        how="inner",
        validate="one_to_one",
    )
    features["enriched_pre_coordinate_distance_m"] = _distance_meters(
        features["latitude_pre"],
        features["longitude_pre"],
        features["environment_latitude_pre"],
        features["environment_longitude_pre"],
    )
    features["enriched_post_coordinate_distance_m"] = _distance_meters(
        features["latitude_post"],
        features["longitude_post"],
        features["environment_latitude_post"],
        features["environment_longitude_post"],
    )
    compatible_enrichment_coordinates = (
        (features["enriched_pre_coordinate_distance_m"] <= coordinate_tolerance_m)
        & (features["enriched_post_coordinate_distance_m"] <= coordinate_tolerance_m)
    )
    enriched_coordinate_mismatches = int((~compatible_enrichment_coordinates).sum())
    features = features.loc[compatible_enrichment_coordinates].copy()
    features["precipitation_delta_post_minus_pre_mm"] = (
        features["precipitation_post_mm"] - features["precipitation_pre_mm"]
    )
    features["ndvi_delta_post_minus_pre"] = (
        features["ndvi_post"] - features["ndvi_pre"]
    )
    features["ndvi_pair_mean"] = (features["ndvi_post"] + features["ndvi_pre"]) / 2

    from scipy.stats import spearmanr

    correlation_rows = []
    for outcome in ("nitrate_delta_post_minus_pre", "fluoride_delta_post_minus_pre"):
        for predictor in (
            "precipitation_delta_post_minus_pre_mm",
            "ndvi_delta_post_minus_pre",
        ):
            complete = features[[outcome, predictor]].dropna()
            count = int(len(complete))
            row = {
                "outcome": outcome,
                "predictor": predictor,
                "complete_pairs": count,
                "minimum_pairs": min_association_pairs,
                "spearman_rho": np.nan,
                "p_value": np.nan,
                "status": "pending_insufficient_pairs",
            }
            if count >= min_association_pairs:
                correlation = spearmanr(
                    complete[outcome], complete[predictor], nan_policy="omit"
                )
                row["spearman_rho"] = float(correlation.statistic)
                row["p_value"] = float(correlation.pvalue)
                row["status"] = (
                    "computed" if np.isfinite(correlation.statistic) else "constant_input"
                )
            correlation_rows.append(row)

    complete_ndvi = features.dropna(subset=[
        "ndvi_post",
        "nitrate_delta_post_minus_pre",
        "fluoride_delta_post_minus_pre",
    ]).copy()
    if complete_ndvi.empty:
        ndvi_threshold = np.nan
        ndvi_summary = pd.DataFrame(columns=[
            "ndvi_group", "station_pairs", "minimum_pairs",
            "median_nitrate_post_2024_minus_pre_2025",
            "median_fluoride_post_2024_minus_pre_2025", "status",
        ])
    else:
        ndvi_threshold = float(complete_ndvi["ndvi_post"].median())
        complete_ndvi["ndvi_group"] = np.where(
            complete_ndvi["ndvi_post"] >= ndvi_threshold, "high", "low"
        )
        rows = []
        for label in ("low", "high"):
            group = complete_ndvi.loc[complete_ndvi["ndvi_group"] == label]
            count = int(len(group))
            rows.append({
                "ndvi_group": label,
                "station_pairs": count,
                "minimum_pairs": min_ndvi_group_pairs,
                "median_nitrate_post_2024_minus_pre_2025": (
                    group["nitrate_delta_post_minus_pre"].median()
                ),
                "median_fluoride_post_2024_minus_pre_2025": (
                    group["fluoride_delta_post_minus_pre"].median()
                ),
                "status": "computed" if count >= min_ndvi_group_pairs else "insufficient_n",
            })
        ndvi_summary = pd.DataFrame(rows)

    counts = {
        "enriched_pre_rows": int(len(pre)),
        "enriched_post_rows": int(len(post)),
        "coordinate_compatible_environment_pairs": int(len(environment)),
        "environment_coordinate_mismatches": environment_coordinate_mismatches,
        "complete_station_pairs_with_both_environmental_sources": int(len(features)),
        "enriched_coordinate_mismatches_against_observations": enriched_coordinate_mismatches,
        "minimum_association_pairs": int(min_association_pairs),
        "ndvi_median_threshold": ndvi_threshold,
    }
    return features, counts, pd.DataFrame(correlation_rows), ndvi_summary
