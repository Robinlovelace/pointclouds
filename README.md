# pointclouds

An open teaching and research resource for **downloading, processing, comparing and visualising 3D street point clouds** with a focus on **active travel planning** (walking, wheeling and cycling Level of Service).

The repository supports **multiple point cloud datasets** declared in [`datasets.json`](datasets.json) — spanning **handheld metric LiDAR** and **monocular RGB streaming 3D foundation models** — and computes standardised geometric and active-travel metrics for side-by-side inspection in a zero-build [three.js](https://threejs.org) web viewer (`viz/`).

![Demo of the sidewalk point cloud viewer](https://github.com/Robinlovelace/pointclouds/releases/download/viewer-demo-v1/viewer-demo.gif)

*Full-size demo assets: [MP4 (2.7 MB)](https://github.com/Robinlovelace/pointclouds/releases/download/viewer-demo-v1/viewer-demo.mp4)
and [WebM (4.9 MB)](https://github.com/Robinlovelace/pointclouds/releases/download/viewer-demo-v1/viewer-demo.webm)
on the [viewer-demo-v1 release](https://github.com/Robinlovelace/pointclouds/releases/tag/viewer-demo-v1).*

---

## Included Datasets

| ID | Dataset | Acquisition / Model | Metric Scale? | Raw Points | Extent / Density | Key Modes | Licence |
| :--- | :--- | :--- | :---: | ---: | :--- | :--- | :--- |
| **`ifp-budapest`** *(default)* | **IFP SidewalkScanner — József St, Budapest** | Handheld mobile 3D LiDAR + RGB | **Yes (m)** | 59,394,466 | 126.7 × 23.3 × 18.6 m (~38,288 pts/m²) | Classification, RGB, Clear Width, Verticality, Intensity, Elevation | IFP teaching / demo |
| **`leeds-roundhay-road`** | **Leeds Roundhay Road (Chapeltown) — Handheld RTK-SLAM LiDAR** | FJDynamics Trion handheld 3D LiDAR + 10 Hz RTK GNSS (North-aligned) | **Yes (m)** | 1,910,299 | 498.5 × 292.0 × 40.8 m (~76.7 pts/m²) | Derived Structural Classes, Verticality, Intensity, Elevation | **CC BY 4.0** |
| **`leeds-central`** | **Leeds Central (Bus Station & Kirkgate) — Handheld RTK-SLAM LiDAR** | FJDynamics Trion handheld 3D LiDAR + 10 Hz RTK GNSS (North-aligned) | **Yes (m)** | 1,963,148 | 241.2 × 332.9 × 60.8 m (~77.9 pts/m²) | Derived Structural Classes, Verticality, Intensity, Elevation | **CC BY 4.0** |
| **`defra-chapeltown-leeds`** | **DEFRA National LiDAR — Chapeltown Cohousing, Leeds (500 m buffer)** | Airborne LiDAR (EA NLP 2019, merged `SE33sw`+`SE33nw`, OSGB36) | **Yes (m)** | 1,613,310 | 1,000 × 1,000 × 56.0 m (~2.05 pts/m²) | Classification (7 ASPRS), Intensity, Elevation (ODN) | **UK OGL v3.0** |
| **`sud-santiago`** | **Santiago Urban Dataset (SUD) — Segment B** | Georeferenced Handheld LiDAR (GeoSLAM ZEB-GO, UTM 29N) | **Yes (m)** | 8,717,573 | 169.5 × 146.4 × 37.4 m (~2,695 pts/m²) | Classification (7 classes), Elevation | **CC BY 4.0** |
| **`lingbot-v2-keble`** | **LingBot-Map 2.0 — Keble College, Oxford** | Monocular RGB video → [LingBot-Map 2.0](https://github.com/Robbyant/lingbot-map-v2) (320 keyframes) | **No** *(up-to-scale)* | 600,000 | 2.64 × 1.99 × 0.52 *arbitrary units* | RGB, Capture Keyframe, Elevation | CC BY-NC 4.0 |
| **`lingbot-v2-bund`** | **LingBot-Map 2.0 — The Bund, Shanghai** | Monocular RGB video → [LingBot-Map 2.0](https://github.com/Robbyant/lingbot-map-v2) (480 frames / 320 keyframes) | **No** *(up-to-scale)* | 600,000 | 4.12 × 4.11 × 0.30 *arbitrary units* | RGB, Capture Keyframe, Elevation | CC BY-NC 4.0 |

You can link directly to any dataset in the viewer via `?dataset=<id>` (e.g. `?dataset=leeds-roundhay-road`, `?dataset=leeds-central`, `?dataset=defra-chapeltown-leeds`, `?dataset=ifp-budapest`, `?dataset=lingbot-v2-keble`) or switch interactively using the **Dataset** selector and **Compare all datasets** dialog.

### Viewer Navigation & Interactive Measurement

- **Orbit / Pan / Zoom to cursor:** Left-drag orbits, right-drag pans horizontally across the street plane (`screenSpacePanning = false`), scroll zooms directly toward the cursor.
- **Double-click to focus:** Double-clicking any point in the cloud smoothly glides and re-pivots the camera onto that kerb, junction, or building.
- **Street-level keyboard flight:** `WASD` / `Arrow` keys move horizontally along the view plane, `Q` / `E` move down / up, hold `Shift` for 3.5× speed.
- **Camera presets (`1` / `2` / `3` / `R`):** **Iso** (`1`), **Plan** top-down North-up (`2`), **Street** eye-level (`1.7 m`) aligned along the corridor's PCA axis (`3`), and **Reset** (`R` / `4`). Smooth transitions automatically respect `prefers-reduced-motion: reduce`.
- **Interactive 2-point distance & slope tool (`M`):** Click two points on the cloud to measure horizontal width, vertical ΔZ, 3D distance, and slope/gradient (`%` and `1:N`) with ATE/CROW width & ADA/LTN 1/20 gradient cues—and an explicit non-metric warning on up-to-scale RGB datasets.
- **Collapsible inspector (`H`) + Scale Bar & Compass:** Toggle the sidebar for a full-bleed 3D canvas; bottom-right HUD shows a live metric scale bar and clickable Z-up orientation triad (`N`/`E`/`Z` for georeferenced scans).

---

## Quick Start

Python 3.10+ with `laspy[lazrs]` and `numpy` is required:

```bash
pip install -r requirements.txt
```

Download, process, and view all configured datasets:

```bash
# 1. List or download datasets (verifies SHA-256 digests against datasets.json)
python scripts/download_data.py --list
python scripts/download_data.py
# Or fetch a subset, e.g.:
# python scripts/download_data.py --dataset ifp-budapest --dataset lingbot-v2-keble

# 2. Compute full-resolution metrics, decimate, and write viz/datasets/<id>/ + viz/catalog.json
python scripts/process_data.py

# 3. View locally (any static file server works)
python -m http.server -d viz 8000
# then open http://localhost:8000
```

No JavaScript build step is needed: `viz/index.html` is plain HTML + CSS + ES-module `three.js` loaded from a CDN.

---

## Key Empirical Results & Active-Travel Metrics

All summary metrics are computed on the **full, un-decimated point clouds** inside `scripts/process_data.py` and written into each dataset's `manifest.json`.

### 1. IFP SidewalkScanner — József Street, Budapest (`ifp-budapest`, default)

Published by the [International Federation of Pedestrians (IFP)](https://ifpedestrians.org) from a May 2026 handheld laser scan (`https://data.ifpedestrians.org/etc/sidewalk_demo.laz`, 371.5 MB compressed).

- **Geometry & Density:** 59,394,466 raw points (decimated to 1,141,001 points at 0.10 m voxels for web display) across a 126.7 × 23.3 × 18.6 m street section (~1,551 m² occupied ground footprint, **~38,288 pts/m²** mean density).
- **Semantic Breakdown (full cloud):** Tree cover 46.9%, Not classified 16.9%, Objects & facades 15.3%, Sidewalk (pedestrian footway) 14.4% (8.54M pts), Roadway/carriageway 6.6% (3.90M pts).
- **Sidewalk Clear-Width Distribution (8,489,310 valid sidewalk points; Active Travel England / CROW bands):**
  - **Min:** `0.83 m` · **p10:** `1.41 m` · **Median:** `2.27 m` · **p90:** `2.65 m` · **Max:** `2.81 m`
  - **`< 1.0 m` (Critical bottleneck — fails wheelchair/pram clearance):** **4.4%**
  - **`1.0 – 1.5 m` (Tight / constrained — below ATE 1.5 m threshold):** **7.4%**
  - **`1.5 – 2.0 m` (Minimum acceptable — below 2.0 m desirable):** **15.5%**
  - **`≥ 2.0 m` (Desirable clear footway):** **72.8%**
  - *Policy takeaway:* Even though the street's median clear width looks comfortable (`2.27 m`), **11.8%** of measured footway points fall below `1.5 m` and **4.4%** drop below the `1.0 m` critical safety threshold—pinpointing discrete pinch points (poles, parked-car overhangs, bins, tree pits) that 2D centreline datasets miss completely.
- **Verticality (31.53M valid points):** 49.8% horizontal (`≤ 0.2`), 15.4% sloped/kerb transition (`0.2–0.8`), 34.8% vertical walls/obstacles (`≥ 0.8`).

### 2. Leeds Handheld RTK-SLAM LiDAR — Roundhay Road & Leeds Central (`leeds-roundhay-road`, `leeds-central`)

Two FJDynamics Trion handheld RTK-SLAM LiDAR walking surveys captured in Leeds on 3 December 2026 (~26 min / >2.1 km walked each; lossless `.laz` assets hosted on the [`leeds-lidar-v1` release](https://github.com/Robinlovelace/pointclouds/releases/tag/leeds-lidar-v1), North-aligned to True North `+Y` via the paired 10 Hz `.fjdrtk` UTM 30N trajectories). Because the raw LAS exports ship unclassified and store a synthetic Z-elevation colour ramp in RGB (`corr(R, Z) = -0.91` / `corr(B, Z) = +0.98`), `scripts/process_data.py` excludes the false-colour RGB, stretches 8-bit NIR intensity (`[p1, p99]`), and derives per-point **0.35 m voxel PCA verticality**, **5 geometric structural classes**, **walkable ground area**, **ground roughness**, **overhead headroom/canopy cover**, and **street-canyon heights**:

- **Leeds Roundhay Road / Chapeltown (`leeds-roundhay-road`):** 1,910,299 raw points (1,349,821 displayed at 0.15 m voxels), ~24,908 m² occupied footprint (~76.7 pts/m²), **15,533 m² walkable ground**, canyon height **p95 = 10.0 m / p99 = 14.0 m**, overhead cover (2.4–8 m) **21.2%**, ground roughness median **94 mm**. Paired RTK walk (2.12 km, **99.0% RTK Fixed**, median 22 satellites): **1.32% median longitudinal slope** (p90 5.07%; **89.6% ≤ 5%** LTN 1/20 accessible, +19.9 m / −20.5 m). Directly overlaps the `defra-chapeltown-leeds` airborne buffer for airborne vs handheld comparison.
- **Leeds Central / Bus Station & Kirkgate (`leeds-central`):** 1,963,148 raw points (1,314,762 displayed at 0.15 m voxels), ~25,214 m² occupied footprint (~77.9 pts/m²), **14,611 m² walkable ground**, **50.1% horizontal surfaces** (flat plazas/concourses), taller city-centre canyon **p95 = 11.8 m / p99 = 19.0 m**, overhead cover **24.2%** (bus station roofs/canopies), ground roughness median **86 mm**. Paired RTK walk (2.20 km): **1.19% median longitudinal slope** (p90 3.33%; **97.2% ≤ 5%**), while taller urban-canyon facades dropped **RTK Fixed lock to 79.2%** (14.7% Float, 6.1% DGPS).

### 3. UK DEFRA / Environment Agency National LiDAR — Chapeltown Cohousing, Leeds (`defra-chapeltown-leeds`)

Direct, no-auth **UK Open Government Licence v3.0** download from the [DEFRA Data Services Platform](https://environment.data.gov.uk/dataset/094d4ec8-4c21-4aa6-817f-b7e45843c5e0) (National LIDAR Programme Survey `P_10708`, flown `2019-12-30`). Because Chapeltown Cohousing ([OSM way 1110600199](https://www.openstreetmap.org/way/1110600199), `53.8106374, -1.5278958`, OSGB36 `E 431184.87, N 435030.89`) sits just 31 m north of the `N = 435,000 m` 5 km OS National Grid boundary, the pipeline merges two 5 km tiles (`SE33sw` / `SE3030` and `SE33nw` / `SE3035`, verifying SHA-256 checksums on the extracted `.laz` files) and clips to an exact **500 m circular buffer** (`0.7854 km²`).

- **Geometry & Density:** **1,613,310 points** kept at full original resolution (zero decimation; `794,754` from `SE33sw` + `818,556` from `SE33nw`), **2.05 pts/m²** mean density, **56.0 m vertical relief** (`32.53–88.57 m` ODN). The viewer renders a cyan 500 m buffer ring and yellow centre beacon at Chapeltown Cohousing.
- **ASPRS Breakdown:** Ground 58.5%, Buildings 19.5%, Medium vegetation 8.8%, High vegetation (tree canopy) 6.0%, Unclassified 3.8%, Low vegetation 3.2%, Noise 0.1%.
- **Reliability & Caveats:** Metric British National Grid (`EPSG:27700`) / ODN heights (~15 cm vertical RMSE) are ideal for neighbourhood cycling hilliness, street-corridor gradients, and canopy shade—but at ~2.05 pts/m² (~0.7 m spacing) cannot resolve kerbs or sub-metre sidewalk bottlenecks. Note also that the winter leaf-off survey was flown in **December 2019**, prior to Chapeltown Cohousing's 2022–2023 completion.

### 3. Santiago Urban Dataset (SUD) — Segment B (`sud-santiago`)

Open **CC BY 4.0** handheld mobile laser scan (GeoSLAM ZEB-GO) from González-Collazo et al. (2024), Universidade de Vigo ([Zenodo 24084470](https://doi.org/10.5281/zenodo.24084470), 17.9 MB `.laz`).

- **Geometry & Density:** 8,717,573 raw points (1,436,366 displayed at 0.075 m voxels) across 169.5 × 146.4 × 37.4 m (~3,235 m² occupied footprint, **~2,695 pts/m²**), georeferenced in UTM Zone 29N (centered to local coordinates for WebGL float32 precision; exact UTM origin stored in `manifest.json`).
- **Semantic Breakdown:** Buildings & facades 50.7%, Sidewalk 22.0%, Road 11.9%, Vegetation 5.3%, Vehicles 5.2%, Other urban elements 4.0%, Poles 0.8%.
- **Empirical metadata caveat:** Unlike the 8-class vehicle MLS files in SUD, the Zenodo HMLS files omit class `curb` and shift classes `2–6` to Buildings → Other (verified empirically via per-class Z-height distributions). No RGB or laser intensity channels are stored in the HMLS export; use **Classification** or **Elevation**.

### 4. LingBot-Map 2.0 — Keble College & The Bund (`lingbot-v2-keble`, `lingbot-v2-bund`)

Causal online streaming 3D reconstructions produced from **monocular RGB video alone** by [Robbyant/lingbot-map-v2](https://github.com/Robbyant/lingbot-map-v2) (`LM2P` v2 `.pcbin` exports cached in [robbyant/lingbot-v2-space](https://huggingface.co/spaces/robbyant/lingbot-v2-space), ~4.8–4.9 MB each, 600,000 points kept without decimation, rotated from OpenGL Y-up to geospatial Z-up).

- **Visual & Coverage Strengths:** Generates dense, textured 3D street/courtyard geometry from commodity video at high speed (~20 FPS streaming) with no LiDAR hardware, capturing visual street context, facades, crossings, and surface clutter. The **Capture keyframe** colour mode reveals temporal scan order and where trajectory drift accumulates.
- **Critical Reliability Limitations for Active Travel Metrics:**
  1. **Not metric (arbitrary scale):** Raw outputs live in up-to-scale model units (`2.64 × 1.99 × 0.52` units for Keble College quad; `4.12 × 4.11 × 0.30` units for The Bund). Without external Sim(3) calibration against GNSS, IMU, or LiDAR ground truth, **you cannot measure footway clear widths (1.5 m / 2.0 m), kerb heights (0.05–0.15 m), or ADA/LTN 1/20 slopes**.
  2. **Metre-scale trajectory drift:** Even after global Sim(3) alignment, LingBot-Map 2.0's own Technical Report (Table 2) reports sequence-averaged ATE of **6.17 m** on Oxford Spires (improved from 8.25 m in LingBot-Map v1), **17.01 m** on VBR, and **17.56 m** on KITTI—two orders of magnitude coarser than cm-level active-travel micro-geometry.
  3. **No semantic classes & non-commercial licence:** Outputs carry RGB and keyframe index only (requiring a downstream 3D or 2D→3D segmentation model) and are released under **CC BY-NC 4.0**.

---

## Reliability Comparison & Data Prioritisation for Walking & Cycling LoS at Scale

If your goal is to **estimate walking and cycling Level of Service (LoS) at city or national scale**, no single modality solves everything; prioritise a **three-tier data stack**:

| Priority | Data Modality | Scale & Cost | What LoS Metrics It Reliably Supports | Primary Role at Scale |
| :---: | :--- | :--- | :--- | :--- |
| **1 (Backbone)** | **Open National / Municipal High-Density ALS (≥10–50 pts/m²)** *(e.g. IGN LiDAR HD, swisstopo, AHN4/5, USGS 3DEP QL0/QL1, Vancouver, UK DEFRA/Scotland)* + **Open Vector Networks** *(OSM / OS / OpenSidewalks)* | City → National (COPC/EPT streaming, CC0/CC BY/OGL) | Longitudinal gradients / hilliness, bridge/underpass clearances, street-canyon right-of-way width, tree-canopy solar shade, drainage/flood exposure | **Universal baseline** for 100% network coverage of cycling & walking LoS slopes, shade, and corridor width. |
| **2 (Calibration & Audits)** | **Open Street-Level MLS & Handheld/Bike LiDAR** *(e.g. YEG3D, SUD, IFP SidewalkScanner, BikeScenes-lidarseg, Vienna Kappazunder, Virtual Shizuoka MMS)* | Corridor → City (cm precision, metric) | Usable clear footway/cycleway width, kerb heights & dropped kerbs, bollards/obstacles, cross-fall, pavement cracks/drains | **Ground-truth auditing & ML training** for micro-geometry compliance (ATE / CROW / LTN 1/20) on priority corridors and high-need areas. |
| **3 (Rapid Screening & Change)** | **RGB Streaming 3D Foundation Models** *(e.g. LingBot-Map 2.0, paired with GNSS/IMU or street-level imagery like Mapillary/KartaView)* | Low-cost crowd/bike-cam capture | Visual streetscape context, qualitative barrier/obstruction spotting, rapid presence/absence screening | **Low-cost screening & change detection** — *only* usable for metric width/slope LoS once fused with metric depth priors or GNSS/LiDAR scale anchoring. |

---

## Adding a New Dataset

Add an entry to [`datasets.json`](datasets.json) (`format: "laz"` for any `.las`/`.laz` file, or `format: "lm2p"` for LingBot-Map 2.0 `.pcbin` files), then run:

```bash
python scripts/download_data.py --dataset <your-id>
python scripts/process_data.py --dataset <your-id>
```

`scripts/process_data.py` automatically detects available channels (`rgb`, `classification`, `intensity`, `frame`, `sidewalk_width_discrete`, `Verticality`), centers large UTM coordinates to prevent WebGL jitter, computes summary metrics, and updates `viz/catalog.json`.

---

## Repository Layout

```text
datasets.json              declarative registry of datasets, URLs, SHA-256 digests,
                           class taxonomies, and reliability metadata
scripts/download_data.py   downloads all (or selected) raw datasets into data/
scripts/process_data.py    parses LAZ/LAS & LingBot-Map 2.0 LM2P, computes full-res
                           active-travel metrics, decimates, writes viz/datasets/<id>/
                           and viz/catalog.json
viz/index.html             self-contained multi-dataset three.js viewer with metrics,
                           reliability commentary, and side-by-side comparison dialog
viz/catalog.json           generated dataset index (gitignored; rebuilt in CI)
viz/datasets/<id>/         generated pc.bin + manifest.json per dataset (gitignored)
```

---

## Deployment

The static viewer (`viz/`) is deployed automatically to:

- **GitHub Pages** (canonical, rebuilt from scripts on every push via [CI](.github/workflows/deploy-pages.yml)): <https://robinlovelace.github.io/pointclouds/>
- **Netlify** (manual `netlify deploy --prod --dir viz`): <https://pointclouds-teaching.netlify.app>

## Licences

- Code in this repository: **MIT** (see [`LICENSE`](LICENSE)).
- Raw point cloud datasets remain under their respective licences (see table above and `datasets.json`); they are fetched at build time rather than committed to git.
