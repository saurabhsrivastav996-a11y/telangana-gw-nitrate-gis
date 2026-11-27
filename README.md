# Telangana groundwater quality and runoff mapper

This project compares Telangana's 2024 post-monsoon and 2025 pre-monsoon groundwater observations to describe paired nitrate and fluoride shifts. Stations are paired by source ID and checked against coordinates; this is a cross-year comparison, not a same-year seasonal experiment. It also maps BIS/WHO reference categories and explores real rainfall/Sentinel-2 enrichment where observations have actual sampling dates.

## Key findings and visuals

![Paired nitrate and fluoride observations from the reproducible notebook](docs/seasonal_nitrate_fluoride_shifts.png)

![Seasonal station map in the Streamlit dashboard](docs/dashboard_seasonal_map.png)

![Thirty dated CGWB wells with Open-Meteo precipitation and Sentinel-2 NDVI](docs/dashboard_cgwb_reference_map.png)

Running the pipeline locally ingested **8,614 source rows**: 5,072 CGWB records and 1,771 rows in each seasonal file. The seasonal comparison found:

- **1,771/1,771** station IDs paired with coordinates within 100 m; no coordinate-incompatible seasonal pairs.
- **1,587** pairs with nitrate and fluoride measurements in both seasons. Median post-2024-minus-pre-2025 changes were **+2.53 nitrate** and **-0.06 fluoride** in source units.
- At the five-pair minimum, the proposed direction (nitrate higher and fluoride lower) appeared descriptively in **31 mandals**, did not appear in **47**, and **491** had too few complete pairs.
- Across the 1,587 complete pairs, nitrate and fluoride *shifts* had a weak positive Spearman association (**rho = 0.160**, *p* = 1.47e-10). The effect size is weak despite the small p-value at this sample size. This is an exploratory chemical-change association, not rainfall/NDVI evidence or causation.
- No seasonal rainfall/NDVI correlation was calculated: the two seasonal files have **0/3,542 sample timestamps**. Separately, all **30/30** distinct-coordinate CGWB observations dated **2021-05-30** returned complete Open-Meteo and usable Sentinel-2 results for the reference map. Their 30-day precipitation ranged from **3.2 to 41.1 mm** (median **19.65 mm**) and NDVI from **0.123 to 0.558** (median **0.221**); these older records are not seasonal pairs.

The generated quality report contains **91,770 missing-measurement flags** (87,752 CGWB, 2,534 post-monsoon, 1,484 pre-monsoon); the report classifies these as data-quality flags, not safety findings. Inspect `data/processed/quality_report.json` for source headers and per-row details.

## Data quirks and limitations

- The Telangana Open Data seasonal records identify season and year but provide no sample dates. Because exact sampling dates are missing, I did not assign synthetic dates to the seasonal rows. Weather and imagery associations for these rows remain pending.
- CGWB has actual dates from **2000-05-25 to 2021-05-30**, but those historic records are a separate source and are not matched to seasonal stations. Environmental values from that source appear only on a separate reference map.
- Seasonal source metadata does not declare chemical units or specify whether nitrate is reported as NO3 or nitrate-N. Dashboard limit categories are illustrative assumptions of **mg/L as NO3**, not compliance results.
- BIS values are from IS 10500:2012 Table 2; WHO guideline comparisons are shown only for nitrate and fluoride. A category above a guideline is not a determination that a specific supply is unsafe; sampling, treatment, exposure, and applicable standards require qualified review.
- The comparison is cross-year, descriptive, and observational. No causal inference or rural/urban classification is available; NDVI is not a rurality label.
- Sample counts are uneven and measurements are missing: 1,590/1,771 post-monsoon and 1,665/1,771 pre-monsoon rows have numeric nitrate and fluoride. Mandal status requires at least five complete pairs.
- Raw files, processed data, API caches, and the local validation subset are ignored by Git. Public source files are attributed in their source metadata and scripts; no downloaded observation data is committed.

## Pipeline and reproduction

1. `scripts/telangana_official_csv_downloader.py` fetches the configured public CGWB and Telangana seasonal sources.
2. `scripts/ingest_groundwater.py` normalizes schemas, preserves source values, and writes the observations and quality report.
3. `scripts/enrich_groundwater.py` joins Open-Meteo precipitation and Sentinel-2 NDVI/NDWI only when an actual observation date exists. Use `--source-file`, `--date-from`, `--date-to`, and repeatable `--well-name` filters for a traceable sample. Full enrichment can make thousands of external requests; the dashboard and notebook do not start it automatically. The local visual validation uses 30 real, timestamped CGWB rows with distinct coordinates.
4. `notebooks/seasonal_nitrate_fluoride_hypothesis.ipynb` produces paired summaries and the plot above; `scripts/dashboard.py` serves the Streamlit/Folium maps and paired-chemistry table.

From the repository root, install the optional dependencies and run the workflow:

```powershell
python -m pip install -r requirements-enrichment.txt -r requirements-analysis.txt -r requirements-dashboard.txt
python scripts/telangana_official_csv_downloader.py
python scripts/ingest_groundwater.py
# Reproduce a 30-row actual-dated CGWB map sample; cached API results are reused.
python scripts/enrich_groundwater.py --source-file gwq_chemical_parameter_manual_cgwb_ts_1961_2025.csv --date-from 2021-05-30 --date-to 2021-05-30 --limit 30 --cache-dir data/cache/enrichment-live
jupyter notebook notebooks/seasonal_nitrate_fluoride_hypothesis.ipynb
streamlit run scripts/dashboard.py
python -m unittest discover -s tests -v
```

To enrich all actual-dated rows rather than this 30-row validation, run `python scripts/enrich_groundwater.py` separately; this may issue thousands of weather and satellite requests. The seasonal JSON rows still cannot be enriched until the provider supplies actual sample dates. For an actual sample date **D**, precipitation is the complete sum of the 30 UTC calendar dates **D-29 through D**. Sentinel-2 L2A scenes are searched from **D-30 through D+30**; the nearest suitable scene is summarized over a true 2 km radius. Status columns preserve incomplete, missing, or failed source results.
