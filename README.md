# telangana-gw-nitrate-gis

## Step 1: download and normalize groundwater observations

This first pipeline step uses the CGWB Telangana chemical-parameter CSV URL
and the two seasonal Telangana Ground Water Department JSON sources listed in
`scripts/telangana_official_csv_downloader.py`. It requires Python 3.9 or
newer and uses only the standard library.

From the repository root, run:

```powershell
python scripts/telangana_official_csv_downloader.py
python scripts/ingest_groundwater.py
```

Downloaded files are saved in `data/raw/`. Ingestion combines their CSV rows
into `data/processed/observations.csv`, standardizes common column names and
dates, and writes `data/processed/quality_report.json`. The report flags
duplicate rows, invalid dates or coordinates, inconsistent row widths, and
malformed or missing recognized measurements. Common GIS coordinate, ID,
timestamp, and chemistry headers (including `lat_gis`, `long_gis`, `NO3`,
`SO4`, `F`, `Cl`, and `TDS`) are normalized. Parsed dates/timestamps retain
their source text in `*_raw` columns; unparseable values and malformed rows
remain in the output and are reported. Duplicate sample IDs are flagged;
well/station IDs are only flagged when repeated for the same observation
period, so repeat seasonal monitoring is retained. The report also records
each original source header alongside its normalized field name. A likely swapped Telangana
latitude/longitude pair is flagged as a review heuristic.

These are data-quality checks only; they do not judge water safety or apply
concentration thresholds.

If a source is unavailable, the downloader prints the failed source and exits
with a non-zero status. Check connectivity and the source URL before running
ingestion; ingestion requires at least one CSV in `data/raw/`. No sample
observations are included in this repository.

Run the focused tests with:

```powershell
python -m unittest discover -s tests -v
```

The pipeline, optional environmental enrichment, seasonal analysis notebook,
and exploratory dashboard are provided in the following sections. Continue to
review the source notes and limitations before interpreting observations.

## Step 2: optional precipitation and Sentinel-2 enrichment

Install the extra geospatial dependencies (the download/ingestion step does
not need them):

```powershell
python -m pip install -r requirements-enrichment.txt
```

Run the enrichment command after Step 1:

```powershell
python scripts/enrich_groundwater.py
```

It reads `data/processed/observations.csv` and writes
`data/processed/enriched_observations.csv`. Use `--input`, `--output`, and
`--cache-dir` to select other paths; `--limit 1` is available for a small
validation before a full run. Each source has separate status and error
columns. Rows without usable coordinates or an observation date are retained
with a missing/invalid status, and a failure from one service does not erase
the other enrichment or drop the row.

For an observation date **D**, precipitation is the sum of daily
Open-Meteo Archive `precipitation_sum` values for the 30 UTC calendar dates
from **D-29 through D**, inclusive. The result is only populated when all 30
daily values are present and numeric. Sentinel-2 L2A items are searched from
**D-30 through D+30**, inclusive; items with `eo:cloud_cover` above 20% are
excluded. In calendar-day order, the nearest scene that also has clear pixels
inside the well's 2-km circle is selected (ties prefer the earlier
acquisition); if none has clear pixels, the nearest scene is reported with a
`no_valid_pixels` status. `NDVI = (NIR - Red) / (NIR + Red)` and
Green/NIR `NDWI = (Green - NIR) / (Green + NIR)` are reported as medians over
clear SCL classes 4, 5, and 6 inside a circular 2,000-metre radius. The circle
and pixel membership are measured in the well's UTM zone; this is not a
2-kilometre bounding box. If the selected scene has no valid clear pixels,
the imagery status says so and the indices remain empty.

Open-Meteo responses, STAC search metadata, and per-well raster summaries are
cached under `data/cache/enrichment/`. Full Sentinel-2 COG scenes are read
remotely by the required raster window rather than copied into the repository.
Raw, cached, processed, and enriched data paths are ignored by Git. This step
adds environmental covariates only; it does not test the seasonal hypothesis
or make water-safety claims.

Run the offline enrichment tests with:

```powershell
python -m unittest discover -s tests -p "test_enrich_groundwater.py" -v
```

## Step 3: seasonal nitrate/fluoride hypothesis notebook

Install the analysis and notebook dependencies:

```powershell
python -m pip install -r requirements-analysis.txt
```

Open `notebooks/seasonal_nitrate_fluoride_hypothesis.ipynb` in Jupyter from
the repository checkout and run its cells. It compares the available
**2024 post-monsoon** and **2025 pre-monsoon** observations, so the comparison
is cross-year rather than a same-year seasonal pair. Rows are paired only
when normalized station IDs match and coordinates are within 100 metres;
ambiguous duplicate IDs stop the analysis. The notebook reports source
missingness, analyte-specific paired shifts, and per-mandal descriptive
summaries. The complete mandal table is written locally to
`data/processed/seasonal_mandal_summary.csv`, which is ignored by Git.

Mandal summaries require at least five complete nitrate/fluoride pairs.
Optional Spearman associations require at least ten paired results, and each
median-NDVI group requires at least five pairs. These are minimum analysis
counts, not water-quality thresholds. The comparison is descriptive and
cannot establish causation. The data contain no rural/urban classification;
NDVI is not evidence of rural status. Seasonal rows lack actual sampling
timestamps, so precipitation and Sentinel-2 comparisons remain pending unless
an existing enriched file contains successful, coordinate-compatible values.
The notebook only reads that file if already present; it does not launch
enrichment or a satellite batch.

Run the focused seasonal tests with:

```powershell
python -m unittest discover -s tests -p "test_seasonal_hypothesis.py" -v
```

## Step 4: interactive map and limit comparisons

Install the dashboard dependencies and launch the app from the repository root:

```powershell
python -m pip install -r requirements-dashboard.txt
streamlit run scripts/dashboard.py
```

The app reads the normalized seasonal observations and, if already present,
`data/processed/enriched_observations.csv`. It pairs the 2024 post-monsoon and
2025 pre-monsoon rows by station ID and coordinates (within 100 m), colors map
markers by the selected season's BIS category, and shows pre/post values and
deltas for nitrate, fluoride, chloride, sulfate, and TDS. WHO comparisons are
shown separately for nitrate and fluoride; chloride, sulfate, and TDS are
labelled as having no WHO health-based guideline in this view. BIS thresholds
are from **IS 10500:2012, Table 2**: nitrate 45 mg/L; fluoride 1.0/1.5 mg/L;
chloride 250/1,000 mg/L; sulfate 200/400 mg/L; and TDS 500/2,000 mg/L
(acceptable/permissible where two values apply). WHO guideline values shown
are nitrate 50 mg/L as NO3 and fluoride 1.5 mg/L, from the
[WHO Guidelines for Drinking-water Quality (2022)](https://www.who.int/publications/i/item/9789240045064).

**Unit limitation:** the published seasonal JSON schema does not declare units.
The app therefore labels limit comparisons as indicative, assumes mg/L, and
interprets `NO3` as nitrate ion rather than nitrate-nitrogen. Verify those
assumptions and the analytical basis before using the categories; the map is
not a potable-water safety or regulatory compliance determination. The source
records are provisional and attributed to the Telangana Ground Water
Department via the [Telangana Open Data Portal](https://data.telangana.gov.in/dataset/b1b18cf8-a103-4f42-b569-42ee629e7dbd).

Rainfall and Sentinel-2 NDVI are displayed only when an existing enrichment row
has successful status and coordinates matching the seasonal observation.
Unavailable values remain blank with their status; this app does not download
data or start enrichment. The source comparison is cross-year, not a same-year
seasonal pair, and does not establish causation.

Run the dashboard data tests with:

```powershell
python -m unittest discover -s tests -p "test_dashboard_data.py" -v
```