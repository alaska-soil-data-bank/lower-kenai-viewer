# Lower Kenai Peatland Viewer

Compares peatland products for the Lower Kenai study area. Same design as
[aksdb-viewer](https://github.com/alaska-soil-data-bank/aksdb-viewer):

```text
Leaflet frontend (Cloudflare Pages) → FastAPI backend (Cloud Run) → Google Earth Engine
```

## Run locally

```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate   # first time only
pip install -r requirements.txt                      # first time only
uvicorn app:app --reload
```

In a second terminal:

```bash
cd frontend && python3 -m http.server 5500
```

Open <http://127.0.0.1:5500>. `frontend/config.js` uses the local backend on localhost and the
Cloud Run service everywhere else.

## Layers

All layers are defined in `backend/layers.json`. Order in the file = order in the panel = draw
order (first on top). `group` sets the panel section; `"enabled": false` hides a layer.

- Continuous layers use `vis` (min, max, palette).
- Categorical layers use `classes`. Values not listed are transparent. Several classes can share
  one legend row through `legend`; `absent_label` is what a click reports for value 0.

Colors:

- **AKVEG** types: `akveg_v2p1p2_mapclass_schema.csv` colors. Simplified peatland/wetland types:
  same raster, colors from `peatland_wetland_simplified_10m_3338.lyrx`.
- **NWI classes**: the 88 codes are grouped into 12 legend rows by system, vegetation and water
  regime, using the closest AKVEG colors. The grouping was made for this viewer and is not an NWI
  standard. The separate NWI peatland label layer carries the project's peat labels.
- **Lara et al. 2025**: 1 = wet peat, 2 = moist peat, per Table 1 of the paper
  (doi:10.1038/s41597-025-04502-1) and the dataset metadata (doi:10.18739/A2BZ6198H).
- **Peat-ML**: percent peatland (about 0.7–14% here), on a red ramp from 0 to 15%. The asset name says
  250 m, but the actual cells are about 5 × 9 km (5 arc-minutes).
- **AKSDB peat 3-class**: derived from the two AKSDB binaries as in aksdb-viewer (1 = all peat and
  not deep, 2 = deep), limited to the all-peat binary. About 45% of deep-binary pixels fall outside
  the all-peat binary, so they are not drawn in this layer.

- **Soil & Land Use Mask**: same asset, coastal water fill and rule as aksdb-viewer, clipped to the
  study area. AKSDB predictions are hidden where it shows water, snow/ice or urban (codes 101–103,
  `exclude_under_mask`), and clicks there return "No data". Other sources are not masked.
- **Field data**: study-area points with a `peat_depth` value (`peat_depth_best`, cut to 10 characters
  by the shapefile). Black = at least 40 cm, white = less. Locations come from `lon_wgs84` /
  `lat_wgs84`, because many rows, including all Homer Drawdown points, have no geometry in the
  asset. Depths inferred from a Histosol classification read "At least 40 cm".
- **Peatland agreement**: how many of six maps call each 10 m cell peatland: gSSURGO deep peat
  > 10% of map unit, AKSDB deep peat binary, AKVEG peatland binary, Lara et al. (wet or moist), NWI
  peatland label (1 = peatland or 2 = maybe peatland), and Chen et al. PeatCover. Peat-ML is not included. No data
  counts as no vote, so cells under the AKSDB mask can reach at most 5. Edit `inputs` to change the
  rule. Colors are six discrete magma stops (dark = 1 map, light = 6 maps); 0 maps is clear.

`frontend/_headers` makes browsers check for new website files on every load.

`frontend/boundary.json` is the dissolved outline (15 m simplification) of the
`lowerkenai_PEW_Lower_Kenai_Study_Area` asset. Re-export it if the study area changes.

## Deploy

Backend, from the repo root:

```bash
gcloud run deploy lower-kenai-api \
  --source backend \
  --region us-central1 \
  --allow-unauthenticated \
  --service-account=aksdb-api-runner@ee-jeli0026.iam.gserviceaccount.com \
  --set-env-vars="^;^GEE_PROJECT_ID=ee-jeli0026;CORS_ORIGINS=https://lower-kenai-maps.aksoildatabank.org,http://127.0.0.1:5500,http://localhost:5500" \
  --project=ee-jeli0026
```

Check that the printed URL matches `frontend/config.js`. Redeploy after changing `layers.json`.

Frontend: Cloudflare Pages project connected to this repo, no build command, output directory
`frontend`, custom domain `lower-kenai-maps.aksoildatabank.org`. If the domain changes, update
`CORS_ORIGINS` and redeploy the backend.
