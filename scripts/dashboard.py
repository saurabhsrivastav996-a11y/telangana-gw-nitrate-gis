"""Streamlit + Folium view of paired seasonal groundwater observations."""

import html
import math
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import folium
import pandas as pd
import streamlit as st
from folium.plugins import MarkerCluster
from streamlit_folium import st_folium

from scripts.dashboard_data import (
    CGWB_SOURCE,
    CHEMICAL_LIMITS,
    SEASONAL_LABELS,
    STANDARD_REFERENCES,
    prepare_dated_cgwb_reference,
    prepare_dashboard_data,
)
from scripts.ingest_groundwater import (
    TELANGANA_LATITUDE_RANGE,
    TELANGANA_LONGITUDE_RANGE,
)


OBSERVATIONS_PATH = PROJECT_ROOT / "data" / "processed" / "observations.csv"
ENRICHED_PATH = PROJECT_ROOT / "data" / "processed" / "enriched_observations.csv"
MARKER_COLORS = {
    "within_bis_acceptable": "#238636",
    "above_bis_acceptable_within_permissible": "#d29922",
    "above_bis_permissible": "#cf222e",
    "no_measurement": "#8c959f",
}
BIS_STATUS_LABELS = {
    "within_bis_acceptable": "At or below BIS acceptable limit",
    "above_bis_acceptable_within_permissible": (
        "Above acceptable; within BIS permissible limit"
    ),
    "above_bis_permissible": "Above BIS permissible limit",
    "no_measurement": "No measurement",
}
WHO_STATUS_LABELS = {
    "at_or_below_who_guideline": "At or below WHO guideline",
    "above_who_guideline": "Above WHO guideline",
    "no_who_health_based_guideline": "No WHO health-based guideline shown",
    "no_measurement": "No measurement",
}


@st.cache_data(show_spinner=False)
def load_csv(path):
    return pd.read_csv(path, dtype="string", low_memory=False)


def _display_value(value, suffix=""):
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return "Unavailable"
    if not math.isfinite(numeric):
        return "Unavailable"
    return "{:.3g}{}".format(numeric, suffix)


def _popup_html(row, measure, suffix):
    measure_info = CHEMICAL_LIMITS[measure]
    current_value = row.get("{}_{}".format(measure, suffix))
    pre_value = row.get("{}_pre".format(measure))
    post_value = row.get("{}_post".format(measure))
    rows = [
        ("Station", row.get("station_id_{}".format(suffix), "")),
        ("Mandal", row.get("mandal_{}".format(suffix), "")),
        ("Season shown on map", SEASONAL_LABELS[
            "tg_water_quality_{}_{}.csv".format(
                "2025" if suffix == "pre" else "2024",
                "premonsoon" if suffix == "pre" else "postmonsoon",
            )
        ]),
        ("{} value".format(measure_info["label"]), _display_value(current_value, " mg/L*")),
        ("Pre-monsoon 2025", _display_value(pre_value, " mg/L*")),
        ("Post-monsoon 2024", _display_value(post_value, " mg/L*")),
        (
            "Post-2024 minus pre-2025",
            _display_value(row.get("{}_delta_post_minus_pre".format(measure)), " mg/L*"),
        ),
        (
            "BIS category",
            BIS_STATUS_LABELS.get(
                row.get("{}_bis_status_{}".format(measure, suffix), "no_measurement"),
                "Unknown",
            ),
        ),
        (
            "WHO category",
            WHO_STATUS_LABELS.get(
                row.get("{}_who_status_{}".format(measure, suffix), "no_measurement"),
                "Unknown",
            ),
        ),
        (
            "30-day rainfall",
            "{} ({})".format(
                _display_value(row.get("precipitation_30d_mm_{}".format(suffix)), " mm"),
                row.get("precipitation_status_{}".format(suffix), "not_loaded"),
            ),
        ),
        (
            "Sentinel-2 NDVI",
            "{} ({})".format(
                _display_value(row.get("sentinel2_ndvi_median_{}".format(suffix))),
                row.get("sentinel2_status_{}".format(suffix), "not_loaded"),
            ),
        ),
    ]
    html_rows = "".join(
        "<tr><th>{}</th><td>{}</td></tr>".format(
            html.escape(str(label)),
            html.escape(str(value)) if value is not None else "Unavailable",
        )
        for label, value in rows
    )
    return (
        "<div style='min-width:260px'><b>Indicative comparison (not a compliance decision)</b>"
        "<table>{}</table><small>*Assumed mg/L; verify source units.</small></div>"
    ).format(html_rows)


def _status_counts(series, labels):
    display_values = series.map(labels).fillna("Unknown")
    return display_values.value_counts(dropna=False).rename_axis("category").to_frame("stations")


st.set_page_config(page_title="Telangana Groundwater Quality", layout="wide")
st.title("Telangana groundwater quality")
st.caption(
    "Paired 2024 post-monsoon vs. 2025 pre-monsoon observations; cross-year, "
    "descriptive comparison only."
)
st.warning(
    "The source JSON does not declare measurement units. The limit coding assumes "
    "mg/L and interprets NO3 as nitrate ion (not nitrate-N). Verify units and "
    "analytical basis before use. This exploratory view is not a drinking-water "
    "safety or regulatory compliance determination."
)
st.markdown(
    "BIS categories use **IS 10500:2012, Table 2**. WHO comparisons are shown "
    "only for nitrate and fluoride; chloride, sulfate and TDS have no WHO "
    "health-based guideline value listed here. "
    "[WHO guideline source](https://www.who.int/publications/i/item/9789240045064)."
)

if not OBSERVATIONS_PATH.is_file():
    st.error(
        "Normalized observations are missing. Run the downloader and ingestion "
        "steps in the README first."
    )
    st.stop()

observations = load_csv(str(OBSERVATIONS_PATH))
enriched = load_csv(str(ENRICHED_PATH)) if ENRICHED_PATH.is_file() else None
pairs, pairing_counts = prepare_dashboard_data(observations, enriched)
if pairs.empty:
    st.error("No coordinate-compatible 2024/2025 seasonal station pairs are available.")
    st.stop()

with st.sidebar:
    st.header("Map filters")
    measure = st.selectbox(
        "Chemical measure",
        options=list(CHEMICAL_LIMITS),
        format_func=lambda key: CHEMICAL_LIMITS[key]["label"],
    )
    selected_season = st.selectbox(
        "Season used for marker color",
        options=list(SEASONAL_LABELS),
        format_func=lambda source: SEASONAL_LABELS[source],
    )
    season_suffix = "pre" if "premonsoon" in selected_season else "post"
    mandal_column = "mandal_{}".format(season_suffix)
    mandals = sorted(
        pairs[mandal_column].dropna().astype(str).str.strip().replace("", pd.NA)
        .dropna().unique()
    )
    selected_mandal = st.selectbox("Mandal", options=["All mandals"] + mandals)

filtered = pairs.copy()
if selected_mandal != "All mandals":
    filtered = filtered.loc[filtered[mandal_column].astype(str) == selected_mandal]

value_column = "{}_{}".format(measure, season_suffix)
delta_column = "{}_delta_post_minus_pre".format(measure)
bis_column = "{}_bis_status_{}".format(measure, season_suffix)
who_column = "{}_who_status_{}".format(measure, season_suffix)
complete_deltas = filtered[delta_column].dropna()
median_delta = complete_deltas.median() if not complete_deltas.empty else float("nan")

metric_columns = st.columns(3)
metric_columns[0].metric("Compatible station pairs", "{:,}".format(len(filtered)))
metric_columns[1].metric(
    "Median change (post-2024 minus pre-2025)",
    _display_value(median_delta, " mg/L*"),
)
metric_columns[2].metric(
    "Stations with this measurement",
    "{:,}".format(int(filtered[value_column].notna().sum())),
)

limit_rows = CHEMICAL_LIMITS[measure]
st.caption(
    "BIS acceptable: {} mg/L; BIS permissible: {} mg/L; WHO guideline: {}. "
    "WHO values are health-based guideline values only where published."
    .format(
        limit_rows["bis_acceptable"],
        limit_rows["bis_permissible"],
        (
            "{} mg/L".format(limit_rows["who_guideline"])
            if limit_rows["who_guideline"] is not None
            else "no health-based value shown"
        ),
    )
)

summary_columns = st.columns(2)
with summary_columns[0]:
    st.subheader("BIS category counts")
    st.dataframe(
        _status_counts(filtered[bis_column], BIS_STATUS_LABELS),
        width="stretch",
    )
with summary_columns[1]:
    st.subheader("WHO category counts")
    st.dataframe(
        _status_counts(filtered[who_column], WHO_STATUS_LABELS),
        width="stretch",
    )

map_latitude = "latitude_{}".format(season_suffix)
map_longitude = "longitude_{}".format(season_suffix)
in_telanganabounds = (
    filtered[map_latitude].between(*TELANGANA_LATITUDE_RANGE)
    & filtered[map_longitude].between(*TELANGANA_LONGITUDE_RANGE)
)
map_rows = filtered.loc[in_telanganabounds]
outside_count = int((~in_telanganabounds).sum())
st.subheader("{} station map".format(SEASONAL_LABELS[selected_season]))
if outside_count:
    st.info(
        "{} otherwise-paired row(s) fall outside the approximate Telangana "
        "map bounds and are kept in the table but not mapped.".format(outside_count)
    )
if map_rows.empty:
    st.warning("No stations with coordinates inside the Telangana map bounds.")
else:
    center = [
        float(map_rows[map_latitude].median()),
        float(map_rows[map_longitude].median()),
    ]
    map_view = folium.Map(location=center, zoom_start=7, control_scale=True)
    cluster = MarkerCluster(name="Paired wells").add_to(map_view)
    for _, row in map_rows.iterrows():
        status = row.get(bis_column, "no_measurement")
        color = MARKER_COLORS.get(status, MARKER_COLORS["no_measurement"])
        folium.CircleMarker(
            location=[float(row[map_latitude]), float(row[map_longitude])],
            radius=5,
            color=color,
            fill=True,
            fill_color=color,
            fill_opacity=0.8,
            tooltip="{}: {}".format(
                html.escape(str(row.get("station_id_{}".format(season_suffix), ""))),
                html.escape(_display_value(row.get(value_column), " mg/L")),
            ),
            popup=folium.Popup(_popup_html(row, measure, season_suffix), max_width=420),
        ).add_to(cluster)
    folium.LayerControl(collapsed=True).add_to(map_view)
    legend = folium.Element(
        "<div style='position:fixed;bottom:25px;left:25px;z-index:9999;"
        "background:white;padding:8px 10px;border:1px solid #999;font-size:12px'>"
        "<b>Marker color: BIS category</b><br>"
        "<span style='color:#238636'>●</span> At/below acceptable<br>"
        "<span style='color:#d29922'>●</span> Above acceptable, within permissible<br>"
        "<span style='color:#cf222e'>●</span> Above permissible<br>"
        "<span style='color:#8c959f'>●</span> No measurement</div>"
    )
    map_view.get_root().html.add_child(legend)
    st_folium(map_view, height=610, use_container_width=True, returned_objects=[])

st.subheader("Dated CGWB environmental reference observations")
st.caption(
    "Separate from the seasonal comparison: these points use the dates actually "
    "recorded in the CGWB source. They are not paired to seasonal station IDs and "
    "do not supply seasonal rainfall/NDVI associations."
)
dated_reference = prepare_dated_cgwb_reference(enriched)
if dated_reference.empty:
    st.info(
        "No timestamped CGWB rows with usable coordinates are available in the "
        "loaded enrichment file. Seasonal Telangana rows have no sample dates."
    )
else:
    reference_center = [
        float(dated_reference["latitude"].median()),
        float(dated_reference["longitude"].median()),
    ]
    reference_map = folium.Map(
        location=reference_center,
        zoom_start=9 if len(dated_reference) <= 25 else 7,
        control_scale=True,
    )
    reference_cluster = MarkerCluster(name="Dated CGWB observations").add_to(
        reference_map
    )
    for _, row in dated_reference.iterrows():
        precipitation_status = str(row.get("precipitation_status", "missing"))
        sentinel_status = str(row.get("sentinel2_status", "missing"))
        if precipitation_status == "ok" and sentinel_status == "ok":
            color = "#238636"
        elif precipitation_status == "ok" or sentinel_status == "ok":
            color = "#d29922"
        else:
            color = "#8c959f"
        popup_rows = [
            ("Source", CGWB_SOURCE),
            ("Station", row.get("well_name", "")),
            ("Actual sample date", row["observation_date"].date().isoformat()),
            (
                "30-day precipitation",
                "{} ({})".format(
                    _display_value(row.get("precipitation_30d_mm"), " mm"),
                    precipitation_status,
                ),
            ),
            (
                "Sentinel-2 NDVI",
                "{} ({})".format(
                    _display_value(row.get("sentinel2_ndvi_median")),
                    sentinel_status,
                ),
            ),
            ("Sentinel scene", row.get("sentinel2_scene_id", "Unavailable")),
            ("Sentinel acquisition", row.get("sentinel2_scene_datetime", "Unavailable")),
        ]
        popup_content = "<table>{}</table>".format("".join(
            "<tr><th>{}</th><td>{}</td></tr>".format(
                html.escape(str(label)),
                html.escape(str(value)) if value is not None else "Unavailable",
            )
            for label, value in popup_rows
        ))
        folium.CircleMarker(
            location=[float(row["latitude"]), float(row["longitude"])],
            radius=7,
            color=color,
            fill=True,
            fill_color=color,
            fill_opacity=0.85,
            tooltip="{} | {}".format(
                html.escape(str(row.get("well_name", "CGWB site"))),
                row["observation_date"].date().isoformat(),
            ),
            popup=folium.Popup(popup_content, max_width=420),
        ).add_to(reference_cluster)
    folium.LayerControl(collapsed=True).add_to(reference_map)
    st_folium(
        reference_map,
        height=500,
        use_container_width=True,
        returned_objects=[],
        key="dated_cgwb_reference_map",
    )

st.subheader("Paired chemical shifts and environmental values")
table_columns = [
    "station_id_pre",
    "mandal_post",
    "nitrate_pre", "nitrate_post", "nitrate_delta_post_minus_pre",
    "fluoride_pre", "fluoride_post", "fluoride_delta_post_minus_pre",
    "chloride_pre", "chloride_post", "chloride_delta_post_minus_pre",
    "sulfate_pre", "sulfate_post", "sulfate_delta_post_minus_pre",
    "tds_pre", "tds_post", "tds_delta_post_minus_pre",
    "precipitation_30d_mm_pre", "precipitation_status_pre",
    "precipitation_30d_mm_post", "precipitation_status_post",
    "sentinel2_ndvi_median_pre", "sentinel2_status_pre",
    "sentinel2_ndvi_median_post", "sentinel2_status_post",
]
available_columns = [column for column in table_columns if column in filtered.columns]
st.dataframe(
    filtered[available_columns].rename(columns={
        "nitrate_delta_post_minus_pre": "nitrate delta (post-2024 minus pre-2025)",
        "fluoride_delta_post_minus_pre": "fluoride delta (post-2024 minus pre-2025)",
        "chloride_delta_post_minus_pre": "chloride delta (post-2024 minus pre-2025)",
        "sulfate_delta_post_minus_pre": "sulfate delta (post-2024 minus pre-2025)",
        "tds_delta_post_minus_pre": "TDS delta (post-2024 minus pre-2025)",
    }),
    width="stretch",
    hide_index=True,
)

with st.expander("Methods and sources"):
    st.write(
        "- Station matching uses normalized IDs and a 100 m coordinate tolerance; "
        "ambiguous duplicate IDs stop processing.\n"
        "- Map marker color uses the selected season's BIS category. WHO status is "
        "shown separately and is not inferred for chloride, sulfate, or TDS.\n"
        "- Rainfall is the 30-day precipitation sum and NDVI is the Sentinel-2 "
        "median only when existing enrichment rows have successful status and "
        "coordinates matching the observation within 100 m. Missing/error results "
        "remain unavailable; this dashboard does not launch enrichment.\n"
        "- The sources are different years. Seasonal deltas are not same-year "
        "changes, do not establish causation, and are not safety classifications."
    )
    st.caption("BIS: {}.".format(STANDARD_REFERENCES["bis"]))
    st.caption(
        "WHO: {}. {}".format(
            STANDARD_REFERENCES["who"],
            "Nitrate 50 mg/L as NO3; fluoride 1.5 mg/L. Other displayed "
            "measures have no WHO health-based guideline value in this view.",
        )
    )
    st.caption("Official dataset: https://data.telangana.gov.in/dataset/b1b18cf8-a103-4f42-b569-42ee629e7dbd")
