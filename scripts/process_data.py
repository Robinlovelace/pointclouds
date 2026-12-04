#!/usr/bin/env python3
"""Process street & urban point cloud datasets into web-viewable binaries and metrics.

Supports:
  - Single or multi-tile LAZ / LAS LiDAR point clouds (with optional circular
    spatial buffer clipping, UTM/OSGB36 float64 centering, RGB, percentile-
    stretched NIR intensity, ASPRS/custom classification, and IFP active-travel
    extra dimensions such as sidewalk_width_discrete and Verticality)
  - LingBot-Map 2.0 ``.pcbin`` (``LM2P`` v2 gzipped RGB streaming 3D outputs)

For each configured dataset in ``datasets.json`` whose source file(s) exist
under ``data/``, writes:

    viz/datasets/<id>/pc.bin        25-byte little-endian interleaved records:
                                      [0:12]   float32 x3  position (x, y, z), Z-up
                                      [12:15]  uint8   x3  sRGB colour
                                      [15]     uint8       classification code
                                      [16]     uint8       scalar (intensity or keyframe 0-255)
                                      [17:21]  float32     sidewalk_width_discrete (m) or NaN
                                      [21:25]  float32     verticality (0-1) or NaN
    viz/datasets/<id>/manifest.json per-dataset metadata, classes, active-travel
                                    metrics, and reliability assessment

and builds a combined catalog index at ``viz/catalog.json`` for the viewer.

Usage:
    python scripts/process_data.py
    python scripts/process_data.py --dataset defra-chapeltown-leeds
"""
from __future__ import annotations

import argparse
import gzip
import json
import math
import pathlib
import struct
from typing import Any

import laspy
import numpy as np

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = REPO_ROOT / "datasets.json"
RECORD_BYTES = 25

RECORD_DTYPE = np.dtype(
    [
        ("xyz", "<f4", 3),
        ("rgb", "u1", 3),
        ("cls", "u1"),
        ("intensity", "u1"),
        ("width", "<f4"),
        ("vert", "<f4"),
    ]
)
assert RECORD_DTYPE.itemsize == RECORD_BYTES


def entry_local_paths(entry: dict[str, Any]) -> list[pathlib.Path]:
    if "sources" in entry:
        return [REPO_ROOT / s["local_path"] for s in entry["sources"]]
    return [REPO_ROOT / entry["local_path"]]


def voxel_decimate(points: np.ndarray, max_points: int) -> tuple[np.ndarray, float | None]:
    """Deterministic adaptive voxel-grid decimation.

    If ``len(points) <= max_points`` no decimation is performed. Otherwise keeps
    the first point falling inside each voxel of side ``size``, growing ``size``
    until at most ``max_points`` points remain. Uses an injective mixed-radix
    int64 key (``(ix * ny + iy) * nz + iz``).
    """
    n = len(points)
    if n <= max_points:
        return np.arange(n, dtype=np.int64), None

    xyz = points
    lo = xyz.min(axis=0)
    span = float(np.max(xyz.max(axis=0) - lo))
    base_steps = (0.02, 0.03, 0.05, 0.075, 0.1, 0.15, 0.2, 0.3, 0.5, 0.75, 1.0, 1.5, 2.0)
    scale = max(span / 100.0, 1e-4) if span < 10.0 else 1.0
    for step in base_steps:
        size = step * scale
        idx = np.floor((xyz - lo) / size).astype(np.int64)
        nx, ny, nz = (int(v) for v in (idx.max(axis=0) + 1))
        if nx * ny * nz >= 2**63:
            continue
        keys = (idx[:, 0] * ny + idx[:, 1]) * nz + idx[:, 2]
        _, first = np.unique(keys, return_index=True)
        if len(first) <= max_points:
            sel = np.sort(first)
            return sel, float(size)
    raise RuntimeError("Voxel decimation failed to reach target max_points")


def occupied_footprint_m2(xyz: np.ndarray, cell: float = 0.5) -> float:
    """Estimate 2D horizontal footprint area (m^2) via occupied grid cells."""
    if len(xyz) == 0:
        return 0.0
    xy = xyz[:, :2]
    lo = xy.min(axis=0)
    idx = np.floor((xy - lo) / cell).astype(np.int64)
    ny = int(idx[:, 1].max()) + 1
    keys = idx[:, 0] * ny + idx[:, 1]
    n_cells = int(np.unique(keys).size)
    return float(n_cells * cell * cell)


def scale_intensity_u8(raw_int: np.ndarray) -> tuple[np.ndarray, bool]:
    """Scale 8-bit or 16-bit LAS intensity into 0-255 uint8.

    Stretches the [p1, p99] range into 0-255 whenever the survey is 16-bit OR
    an 8-bit survey whose practical reflectance sits compressed in the low end
    (e.g., FJD Trion handheld LiDAR with p50 ~ 10 and p99 ~ 125), so road
    markings, tarmac, paving, and facades retain clear greyscale contrast.
    """
    max_i = int(raw_int.max(initial=0))
    if max_i <= 0:
        return np.zeros(len(raw_int), dtype=np.uint8), False
    p1, p99 = np.percentile(raw_int, [1, 99])
    if max_i <= 255 and p99 >= 180:
        return raw_int.astype(np.uint8), True
    hi = float(p99) if p99 > p1 else float(max_i)
    lo = float(p1) if p99 > p1 else 0.0
    scaled = np.clip((raw_int.astype(np.float32) - lo) / max(hi - lo, 1.0) * 255.0, 0, 255)
    return scaled.astype(np.uint8), True


def derive_street_geometry(
    xyz: np.ndarray,
    gps_time: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """Derive verticality, 5-class structural labels, and active-travel geometry metrics.

    Designed for unclassified metric handheld street LiDAR scans (pure NumPy):
      - Local ground surface ``z_ground`` via 1.0 m 5th-percentile grid + 3x3 nanmedian filter
      - Per-point verticality (0-1) from vectorized 0.35 m voxel covariance PCA (1 - |n_z|)
      - 5-class structural segmentation (sub-ground noise, ground, pedestrian-zone obstacles,
        overhead canopy/signage, and building facades/upper structures)
      - Walkable ground area, 2 m-grid local ground slope bands (LTN 1/20 & ADA), 0.5 m ground
        surface roughness (mm), overhead cover / pedestrian-envelope clearance, and canyon height
    """
    x = xyz[:, 0].astype(np.float64)
    y = xyz[:, 1].astype(np.float64)
    z = xyz[:, 2].astype(np.float64)
    n = len(x)

    # 1. Local ground elevation grid (1.0 m cells, 5th percentile + 3x3 median smoothing)
    cell = 1.0
    x0, y0 = float(x.min()), float(y.min())
    ix = np.floor((x - x0) / cell).astype(np.int32)
    iy = np.floor((y - y0) / cell).astype(np.int32)
    nx, ny = int(ix.max()) + 1, int(iy.max()) + 1
    keys = ix.astype(np.int64) * ny + iy
    order = np.argsort(keys)
    ks = keys[order]
    zs = z[order]
    uniq_k, starts, counts = np.unique(ks, return_index=True, return_counts=True)

    z_grid = np.full((nx, ny), np.nan, dtype=np.float64)
    for k_val, s, c in zip(uniq_k, starts, counts):
        gx, gy = divmod(int(k_val), ny)
        seg = zs[s : s + c]
        z_grid[gx, gy] = float(np.percentile(seg, 5)) if c >= 5 else float(seg.min())

    padded = np.pad(z_grid, 1, mode="constant", constant_values=np.nan)
    stack = np.stack(
        [
            padded[0:nx, 0:ny],
            padded[0:nx, 1 : ny + 1],
            padded[0:nx, 2 : ny + 2],
            padded[1 : nx + 1, 0:ny],
            padded[1 : nx + 1, 1 : ny + 1],
            padded[1 : nx + 1, 2 : ny + 2],
            padded[2 : nx + 2, 0:ny],
            padded[2 : nx + 2, 1 : ny + 1],
            padded[2 : nx + 2, 2 : ny + 2],
        ],
        axis=0,
    )
    has_any = np.isfinite(stack).any(axis=0)
    z_smooth = np.full((nx, ny), np.nan, dtype=np.float64)
    if has_any.any():
        with np.errstate(all="ignore"):
            z_smooth[has_any] = np.nanmedian(stack[:, has_any], axis=0)
    z_ground = np.where(np.isfinite(z_smooth), z_smooth, z_grid)
    hag = z - z_ground[ix, iy]

    # 2. Vectorized 0.35 m voxel covariance PCA verticality (1 - |n_z|)
    vsize = 0.35
    vlo = np.array([x0, y0, float(z.min())], dtype=np.float64)
    vidx = np.floor((np.column_stack([x, y, z]) - vlo) / vsize).astype(np.int64)
    vny = int(vidx[:, 1].max()) + 1
    vnz = int(vidx[:, 2].max()) + 1
    vkeys = (vidx[:, 0] * vny + vidx[:, 1]) * vnz + vidx[:, 2]
    u_vk, inv_vk, v_cnt = np.unique(vkeys, return_inverse=True, return_counts=True)
    nv = len(u_vk)
    mx = np.bincount(inv_vk, weights=x) / v_cnt
    my = np.bincount(inv_vk, weights=y) / v_cnt
    mz = np.bincount(inv_vk, weights=z) / v_cnt
    dxv = x - mx[inv_vk]
    dyv = y - my[inv_vk]
    dzv = z - mz[inv_vk]
    cov = np.empty((nv, 3, 3), dtype=np.float64)
    cov[:, 0, 0] = np.bincount(inv_vk, weights=dxv * dxv) / v_cnt
    cov[:, 1, 1] = np.bincount(inv_vk, weights=dyv * dyv) / v_cnt
    cov[:, 2, 2] = np.bincount(inv_vk, weights=dzv * dzv) / v_cnt
    cxy = np.bincount(inv_vk, weights=dxv * dyv) / v_cnt
    cxz = np.bincount(inv_vk, weights=dxv * dzv) / v_cnt
    cyz = np.bincount(inv_vk, weights=dyv * dzv) / v_cnt
    cov[:, 0, 1] = cov[:, 1, 0] = cxy
    cov[:, 0, 2] = cov[:, 2, 0] = cxz
    cov[:, 1, 2] = cov[:, 2, 1] = cyz
    good_v = v_cnt >= 5
    vert_vox = np.full(nv, np.nan, dtype=np.float32)
    if good_v.any():
        _, evecs = np.linalg.eigh(cov[good_v])
        vert_vox[good_v] = (1.0 - np.abs(evecs[:, 2, 0])).astype(np.float32)
    vert_pt = vert_vox[inv_vk]
    valid_v = np.isfinite(vert_pt)

    # 3. Derived 5-class geometric structural segmentation
    cls = np.zeros(n, dtype=np.uint8)
    is_ground = (hag >= -0.25) & (hag <= 0.22) & (~valid_v | (vert_pt <= 0.55))
    cls[is_ground] = 1
    cls[(~is_ground) & (hag >= -0.25) & (hag <= 2.4)] = 2
    cls[(hag > 2.4) & (hag <= 5.0)] = 3
    cls[hag > 5.0] = 4

    # 4. Walkable ground cells, overhead cover (2.4-8 m) & pedestrian-envelope returns (1.5-2.4 m)
    g_counts = np.zeros((nx, ny), dtype=np.int32)
    np.add.at(g_counts, (ix[is_ground], iy[is_ground]), 1)
    walkable = g_counts >= 8
    n_walkable = max(int(walkable.sum()), 1)

    oh_counts = np.zeros((nx, ny), dtype=np.int32)
    oh_m = (hag >= 1.5) & (hag < 2.4)
    np.add.at(oh_counts, (ix[oh_m], iy[oh_m]), 1)

    can_counts = np.zeros((nx, ny), dtype=np.int32)
    can_m = (hag >= 2.4) & (hag <= 8.0)
    np.add.at(can_counts, (ix[can_m], iy[can_m]), 1)

    # 5. Local ground surface slope (2.0 m grid, 4 m central-difference baseline)
    scell = 2.0
    six = np.floor((x - x0) / scell).astype(np.int32)
    siy = np.floor((y - y0) / scell).astype(np.int32)
    snx, sny = int(six.max()) + 1, int(siy.max()) + 1
    skeys = six.astype(np.int64) * sny + siy
    sord = np.argsort(skeys)
    sks, szs = skeys[sord], z[sord]
    suk, sst, scnt = np.unique(sks, return_index=True, return_counts=True)
    szg = np.full((snx, sny), np.nan, dtype=np.float64)
    for kv, s, c in zip(suk, sst, scnt):
        if c >= 10:
            gx, gy = divmod(int(kv), sny)
            szg[gx, gy] = float(np.percentile(szs[s : s + c], 5))
    dzx = (szg[2:, 1:-1] - szg[:-2, 1:-1]) / (2.0 * scell)
    dzy = (szg[1:-1, 2:] - szg[1:-1, :-2]) / (2.0 * scell)
    smask = np.isfinite(dzx) & np.isfinite(dzy)
    slopes = np.hypot(dzx[smask], dzy[smask]) * 100.0
    slopes = slopes[slopes <= 18.0]

    # 6. Ground surface roughness (0.5 m patches, p90-p10 vertical spread in mm)
    rcell = 0.5
    g_idx = np.where((hag >= -0.20) & (hag <= 0.20))[0]
    rix = np.floor((x[g_idx] - x0) / rcell).astype(np.int64)
    riy = np.floor((y[g_idx] - y0) / rcell).astype(np.int64)
    rny = int(riy.max()) + 1 if len(g_idx) else 1
    rkeys = rix * rny + riy
    rord = np.argsort(rkeys)
    rks, rzs = rkeys[rord], z[g_idx[rord]]
    _, rstarts, rcounts = np.unique(rks, return_index=True, return_counts=True)
    rough_list = []
    for s, c in zip(rstarts, rcounts):
        if c >= 8:
            seg = rzs[s : s + c]
            rough_list.append(float((np.percentile(seg, 90) - np.percentile(seg, 10)) * 1000.0))
    rough_mm = np.array(rough_list, dtype=np.float64)

    geom_metrics: dict[str, Any] = {
        "walkable_ground_m2": int(walkable.sum()),
        "ped_envelope_1_5_to_2_4m_pct": round(100.0 * float(((oh_counts >= 5) & walkable).sum()) / n_walkable, 1),
        "overhead_cover_2_4_to_8m_pct": round(100.0 * float(((can_counts >= 5) & walkable).sum()) / n_walkable, 1),
        "canyon_height_p95_m": round(float(np.percentile(hag, 95)), 1),
        "canyon_height_p99_m": round(float(np.percentile(hag, 99)), 1),
    }
    if len(slopes) > 0:
        geom_metrics["local_ground_slope"] = {
            "cells_2m": int(len(slopes)),
            "median_pct": round(float(np.median(slopes)), 2),
            "p90_pct": round(float(np.percentile(slopes, 90)), 2),
            "pct_le_2": round(100.0 * float((slopes <= 2.0).mean()), 1),
            "pct_2_to_5": round(100.0 * float(((slopes > 2.0) & (slopes <= 5.0)).mean()), 1),
            "pct_5_to_8_3": round(100.0 * float(((slopes > 5.0) & (slopes <= 8.33)).mean()), 1),
            "pct_gt_8_3": round(100.0 * float((slopes > 8.33).mean()), 1),
        }
    if len(rough_mm) > 0:
        geom_metrics["ground_roughness_mm"] = {
            "patches_0_5m": int(len(rough_mm)),
            "median_mm": round(float(np.median(rough_mm)), 0),
            "p90_mm": round(float(np.percentile(rough_mm, 90)), 0),
        }
    if gps_time is not None and len(gps_time) > 0:
        finite_t = gps_time[np.isfinite(gps_time)]
        if len(finite_t) > 1:
            dur_s = float(finite_t.max() - finite_t.min())
            if dur_s > 1.0:
                geom_metrics["scan_duration_min"] = round(dur_s / 60.0, 1)

    return cls, vert_pt, geom_metrics


def load_laz_sources(paths: list[pathlib.Path], entry: dict[str, Any]) -> dict[str, Any]:
    """Read one or more LAS/LAZ files, optionally clip to a circle, and normalize."""
    clip = entry.get("clip_circle")
    cx = float(clip["cx"]) if clip else None
    cy = float(clip["cy"]) if clip else None
    r2 = float(clip["radius_m"]) ** 2 if clip else None

    xs, ys, zs = [], [], []
    rgbs, ints, clss, widths, verts, gtimes = [], [], [], [], [], []
    has_rgb_any = False
    has_width_any = False
    has_vert_any = False
    has_gtime_any = False
    ignore_rgb = bool(entry.get("ignore_rgb", False))
    las_versions: set[str] = set()
    point_formats: set[int] = set()
    tile_counts: dict[str, int] = {}

    for src in paths:
        las = laspy.read(src)
        header = las.header
        las_versions.add(str(header.version))
        point_formats.add(int(header.point_format.id))
        dim_names = set(las.point_format.dimension_names)

        x64 = np.asarray(las.x, dtype=np.float64)
        y64 = np.asarray(las.y, dtype=np.float64)
        z64 = np.asarray(las.z, dtype=np.float64)
        mask = np.isfinite(x64) & np.isfinite(y64) & np.isfinite(z64)
        if clip is not None:
            mask &= (x64 - cx) ** 2 + (y64 - cy) ** 2 <= r2
        n_sel = int(mask.sum())
        tile_counts[src.name] = n_sel
        if n_sel == 0:
            continue

        xs.append(x64[mask])
        ys.append(y64[mask])
        zs.append(z64[mask])

        if not ignore_rgb and {"red", "green", "blue"} <= dim_names:
            r = np.asarray(las.red)[mask]
            g = np.asarray(las.green)[mask]
            b = np.asarray(las.blue)[mask]
            max_c = int(max(r.max(initial=0), g.max(initial=0), b.max(initial=0)))
            if max_c > 0:
                has_rgb_any = True
                if max_c > 255:
                    rgbs.append((np.column_stack([r, g, b]) >> 8).astype(np.uint8))
                else:
                    rgbs.append(np.column_stack([r, g, b]).astype(np.uint8))
            else:
                rgbs.append(np.zeros((n_sel, 3), dtype=np.uint8))
        else:
            rgbs.append(np.zeros((n_sel, 3), dtype=np.uint8))

        if "intensity" in dim_names:
            ints.append(np.asarray(las.intensity)[mask])
        else:
            ints.append(np.zeros(n_sel, dtype=np.uint16))

        if "classification" in dim_names:
            clss.append(np.asarray(las.classification)[mask].astype(np.uint8))
        else:
            clss.append(np.zeros(n_sel, dtype=np.uint8))

        if "sidewalk_width_discrete" in dim_names:
            has_width_any = True
            widths.append(np.asarray(las["sidewalk_width_discrete"])[mask].astype(np.float32))
        else:
            widths.append(np.full(n_sel, np.nan, dtype=np.float32))

        if "Verticality" in dim_names:
            has_vert_any = True
            verts.append(np.asarray(las["Verticality"])[mask].astype(np.float32))
        else:
            verts.append(np.full(n_sel, np.nan, dtype=np.float32))

        if "gps_time" in dim_names:
            has_gtime_any = True
            gtimes.append(np.asarray(las.gps_time, dtype=np.float64)[mask])
        else:
            gtimes.append(np.full(n_sel, np.nan, dtype=np.float64))

    if not xs:
        raise RuntimeError(f"Zero points remained after loading/clipping {[p.name for p in paths]}")

    x64 = np.concatenate(xs)
    y64 = np.concatenate(ys)
    z64 = np.concatenate(zs)
    rgb8 = np.concatenate(rgbs, axis=0)
    raw_int = np.concatenate(ints)
    cls = np.concatenate(clss)
    width = np.concatenate(widths)
    vert = np.concatenate(verts)
    gtime = np.concatenate(gtimes) if has_gtime_any else None

    intensity, has_intensity = scale_intensity_u8(raw_int)

    # Optional Z-axis rotation to align local SLAM XY frame with True North (+Y)
    rot_deg = float(entry.get("rotate_z_deg", 0.0))
    if abs(rot_deg) > 1e-6:
        rad = math.radians(rot_deg)
        c_ang, s_ang = math.cos(rad), math.sin(rad)
        x_rot = x64 * c_ang - y64 * s_ang
        y_rot = x64 * s_ang + y64 * c_ang
        x64, y64 = x_rot, y_rot

    # Center coordinates in float64 before float32 cast for jitter-free WebGL rendering
    if clip is not None and entry.get("center_xy", True):
        origin = np.array([cx, cy, float(z64.min())], dtype=np.float64)
    elif entry.get("center_xy", False):
        origin = np.array([float(x64.mean()), float(y64.mean()), float(z64.min())], dtype=np.float64)
    else:
        origin = np.array([0.0, 0.0, 0.0], dtype=np.float64)

    xyz = np.column_stack([x64 - origin[0], y64 - origin[1], z64 - origin[2]]).astype(np.float32)

    street_geometry: dict[str, Any] | None = None
    if entry.get("derive_geometry", False):
        cls_d, vert_d, street_geometry = derive_street_geometry(xyz, gtime)
        if len(np.unique(cls)) <= 1:
            cls = cls_d
        if not has_vert_any:
            vert = vert_d
            has_vert_any = True

    has_class = len(np.unique(cls)) > 1

    extra: dict[str, Any] = {
        "las_version": ", ".join(sorted(las_versions)),
        "point_format_id": sorted(point_formats)[0] if len(point_formats) == 1 else sorted(point_formats),
        "origin_offset": [round(float(v), 3) for v in origin],
    }
    if abs(rot_deg) > 1e-6:
        extra["north_alignment_rot_z_deg"] = rot_deg
    if len(tile_counts) > 1:
        extra["tile_point_counts"] = tile_counts
    if clip is not None:
        extra["clip_circle"] = clip
        extra["z_odn_min_m"] = round(float(z64.min()), 2)
        extra["z_odn_max_m"] = round(float(z64.max()), 2)

    return {
        "xyz": xyz,
        "rgb": rgb8,
        "cls": cls,
        "scalar": intensity,
        "width": width,
        "vert": vert,
        "has_rgb": has_rgb_any,
        "has_class": has_class,
        "has_intensity": has_intensity,
        "has_frame": False,
        "has_width": has_width_any,
        "has_vert": has_vert_any,
        "street_geometry": street_geometry,
        "extra": extra,
    }


def load_lm2p(src: pathlib.Path, entry: dict[str, Any]) -> dict[str, Any]:
    """Read a LingBot-Map 2.0 gzipped ``.pcbin`` (``LM2P`` v2) point cloud.

    Rotates OpenGL Y-up ``(x, y, z)`` into geospatial Z-up ``(x, -z, y)`` and
    stores normalized per-point capture keyframe IDs (0-255) in ``scalar``.
    """
    raw = gzip.decompress(src.read_bytes())
    magic, version, n_pts, n_frames, n_cams, cam_scale, minx, miny, minz, sx, sy, sz = (
        struct.unpack_from("<4sIIIIf6f", raw, 0)
    )
    if magic != b"LM2P" or version != 2:
        raise ValueError(f"Unsupported pcbin header in {src}: magic={magic!r}, version={version}")

    qpos = np.frombuffer(raw, dtype="<u2", count=n_pts * 3, offset=48).reshape(n_pts, 3)
    pts_yup = (
        np.array([minx, miny, minz], dtype=np.float64)
        + (qpos.astype(np.float64) / 65535.0) * np.array([sx, sy, sz], dtype=np.float64)
    )

    off_col = 48 + n_pts * 6
    rgb8 = np.frombuffer(raw, dtype=np.uint8, count=n_pts * 3, offset=off_col).reshape(n_pts, 3).copy()

    off_fid = off_col + n_pts * 3
    fids = np.frombuffer(raw, dtype="<u2", count=n_pts, offset=off_fid).copy()

    pts_zup = np.column_stack([pts_yup[:, 0], -pts_yup[:, 2], pts_yup[:, 1]])
    raw_span_zup = pts_zup.max(axis=0) - pts_zup.min(axis=0)

    if entry.get("center_xy", True):
        origin = np.array(
            [float(pts_zup[:, 0].mean()), float(pts_zup[:, 1].mean()), float(pts_zup[:, 2].min())],
            dtype=np.float64,
        )
    else:
        origin = np.zeros(3, dtype=np.float64)
    xyz = (pts_zup - origin).astype(np.float32)

    max_fid = max(int(n_frames) - 1, int(fids.max(initial=1)), 1)
    frame_u8 = np.clip(np.rint(fids.astype(np.float32) / max_fid * 255.0), 0, 255).astype(np.uint8)

    extra = {
        "lm2p_version": int(version),
        "num_frames": int(n_frames),
        "num_cameras": int(n_cams),
        "cam_scale": float(cam_scale),
        "raw_span_units": [round(float(v), 3) for v in raw_span_zup],
        "origin_offset": [round(float(v), 4) for v in origin],
    }

    return {
        "xyz": xyz,
        "rgb": rgb8,
        "cls": np.zeros(n_pts, dtype=np.uint8),
        "scalar": frame_u8,
        "width": np.full(n_pts, np.nan, dtype=np.float32),
        "vert": np.full(n_pts, np.nan, dtype=np.float32),
        "has_rgb": True,
        "has_class": False,
        "has_intensity": False,
        "has_frame": True,
        "has_width": False,
        "has_vert": False,
        "extra": extra,
    }


def compute_metrics(
    data: dict[str, Any],
    entry: dict[str, Any],
    counts_full: dict[int, int],
) -> dict[str, Any]:
    """Compute quantitative geometric and active-travel LoS summary metrics."""
    xyz = data["xyz"]
    n_full = len(xyz)
    bmin = xyz.min(axis=0)
    bmax = xyz.max(axis=0)
    extent = bmax - bmin
    z_p2, z_p98 = np.percentile(xyz[:, 2], [2, 98])

    metrics: dict[str, Any] = {
        "metric_scale": bool(entry.get("metric_scale", True)),
        "coordinate_units": entry.get("coordinate_units", "m"),
        "extent_xyz": [round(float(v), 2) for v in extent],
        "z_display_range": [round(float(z_p2), 2), round(float(z_p98), 2)],
        "vertical_relief": round(float(extent[2]), 2),
    }

    if entry.get("metric_scale", True):
        # Use 1 m occupied cells for wide airborne buffers (>300 m) and 0.5 m for dense street MLS
        cell = 1.0 if max(float(extent[0]), float(extent[1])) > 300.0 else 0.5
        fp_m2 = occupied_footprint_m2(xyz, cell=cell)
        metrics["occupied_area_m2"] = round(fp_m2, 1)
        if entry.get("clip_circle"):
            buf_area = math.pi * float(entry["clip_circle"]["radius_m"]) ** 2
            metrics["buffer_area_m2"] = round(buf_area, 1)
            metrics["mean_density_pts_m2"] = round(n_full / buf_area, 2)
        else:
            metrics["mean_density_pts_m2"] = round(n_full / fp_m2, 1) if fp_m2 > 0 else None
    else:
        metrics["occupied_area_m2"] = None
        metrics["mean_density_pts_m2"] = None

    if data["has_class"] and n_full > 0:
        class_shares = {}
        cls_meta = entry.get("classes", {})
        for cid, cnt in sorted(counts_full.items()):
            cname = cls_meta.get(str(cid), {}).get("name", f"Class {cid}")
            class_shares[str(cid)] = {
                "name": cname,
                "count": int(cnt),
                "pct": round(100.0 * cnt / n_full, 1),
            }
        metrics["class_shares"] = class_shares

    if data["has_width"]:
        w = data["width"]
        valid = np.isfinite(w) & (w > 0)
        if valid.any():
            wv = w[valid]
            p10, p50, p90 = np.percentile(wv, [10, 50, 90])
            metrics["sidewalk_width"] = {
                "valid_points": int(valid.sum()),
                "valid_pct_of_cloud": round(100.0 * float(valid.mean()), 1),
                "min_m": round(float(wv.min()), 2),
                "p10_m": round(float(p10), 2),
                "median_m": round(float(p50), 2),
                "p90_m": round(float(p90), 2),
                "max_m": round(float(wv.max()), 2),
                "pct_lt_1_0m": round(100.0 * float((wv < 1.0).mean()), 1),
                "pct_1_0_to_1_5m": round(100.0 * float(((wv >= 1.0) & (wv < 1.5)).mean()), 1),
                "pct_1_5_to_2_0m": round(100.0 * float(((wv >= 1.5) & (wv < 2.0)).mean()), 1),
                "pct_ge_2_0m": round(100.0 * float((wv >= 2.0).mean()), 1),
            }

    if data["has_vert"]:
        v = data["vert"]
        valid = np.isfinite(v)
        if valid.any():
            vv = v[valid]
            metrics["verticality"] = {
                "valid_points": int(valid.sum()),
                "pct_horizontal_le_0_2": round(100.0 * float((vv <= 0.2).mean()), 1),
                "pct_transition_0_2_to_0_8": round(
                    100.0 * float(((vv > 0.2) & (vv < 0.8)).mean()), 1
                ),
                "pct_vertical_ge_0_8": round(100.0 * float((vv >= 0.8).mean()), 1),
            }

    if data.get("street_geometry"):
        metrics["street_geometry"] = data["street_geometry"]

    if entry.get("rtk_survey"):
        metrics["rtk_survey"] = entry["rtk_survey"]

    if entry.get("benchmark_metrics"):
        metrics["benchmark"] = entry["benchmark_metrics"]

    if data["extra"]:
        metrics["capture_details"] = data["extra"]

    return metrics


def process_dataset(
    entry: dict[str, Any],
    outdir: pathlib.Path,
    max_points: int,
) -> dict[str, Any]:
    did = entry["id"]
    paths = entry_local_paths(entry)
    missing = [p for p in paths if not p.is_file()]
    if missing:
        raise FileNotFoundError(f"Source file(s) missing for {did}: {missing}")

    size_mb = sum(p.stat().st_size for p in paths) / 1e6
    names = ", ".join(p.name for p in paths)
    print(f"[{did}] Reading {names} ({size_mb:.2f} MB) ...")
    fmt = entry["format"]
    if fmt == "laz":
        data = load_laz_sources(paths, entry)
    elif fmt == "lm2p":
        data = load_lm2p(paths[0], entry)
    else:
        raise ValueError(f"Unsupported format {fmt!r} for dataset {did}")

    xyz = data["xyz"]
    n_full = len(xyz)
    counts_full = {
        int(c): int(k) for c, k in zip(*np.unique(data["cls"], return_counts=True))
    }

    metrics = compute_metrics(data, entry, counts_full)

    # Allow slightly higher point retention (up to 1.65M) for pre-clipped airborne buffers
    # so sparse 2 pts/m^2 grids don't get coarsened unnecessarily by 1 m voxels.
    effective_max = max(max_points, 1_650_000) if entry.get("clip_circle") else max_points
    print(f"[{did}] {n_full:,} points -> decimating to <= {effective_max:,} ...")
    sel, voxel_size = voxel_decimate(xyz, effective_max)
    xyz_s = xyz[sel]
    rgb_s = data["rgb"][sel]
    cls_s = data["cls"][sel]
    scalar_s = data["scalar"][sel]
    width_s = data["width"][sel]
    vert_s = data["vert"][sel]
    n = len(sel)
    if voxel_size is None:
        print(f"[{did}] kept all {n:,} points (no decimation needed)")
    else:
        print(f"[{did}] kept {n:,} points with {voxel_size:.3f} {entry['coordinate_units']} voxels")

    ds_dir = outdir / "datasets" / did
    ds_dir.mkdir(parents=True, exist_ok=True)

    rec = np.zeros(n, dtype=RECORD_DTYPE)
    rec["xyz"] = xyz_s
    rec["rgb"] = rgb_s
    rec["cls"] = cls_s
    rec["intensity"] = scalar_s
    rec["width"] = width_s
    rec["vert"] = vert_s
    bin_path = ds_dir / "pc.bin"
    rec.tofile(bin_path)
    print(f"[{did}] Wrote {bin_path} ({bin_path.stat().st_size / 1e6:.2f} MB)")

    counts_sampled = {
        int(c): int(k) for c, k in zip(*np.unique(cls_s, return_counts=True))
    }

    available_modes: list[str] = []
    if data["has_class"]:
        available_modes.append("class")
    if data["has_rgb"]:
        available_modes.append("rgb")
    if data["has_width"]:
        available_modes.append("width")
    if data["has_vert"]:
        available_modes.append("vert")
    if data["has_intensity"]:
        available_modes.append("intensity")
    if data["has_frame"]:
        available_modes.append("frame")
    available_modes.append("elevation")

    default_mode = entry.get("default_mode", available_modes[0])
    if default_mode not in available_modes:
        default_mode = available_modes[0]

    cls_cfg = entry.get("classes", {})
    classes_out = {}
    for cid in sorted(set(counts_full) | set(counts_sampled)):
        meta = cls_cfg.get(str(cid), {})
        classes_out[str(cid)] = {
            "name": meta.get("name", f"Class {cid}"),
            "color": meta.get("color", "#ffffff"),
            "count_full": counts_full.get(cid, 0),
            "count_sampled": counts_sampled.get(cid, 0),
        }

    bmin = [float(v) for v in xyz_s.min(axis=0)]
    bmax = [float(v) for v in xyz_s.max(axis=0)]

    fields_doc: dict[str, str] = {
        "elevation": f"Relative height Z ({entry['coordinate_units']}) above local dataset minimum."
    }
    if data["has_rgb"]:
        fields_doc["rgb"] = "sRGB photographic colour per point."
    if data["has_class"]:
        fields_doc["classification"] = "Semantic class code per point."
    if data["has_width"]:
        fields_doc["width"] = (
            "sidewalk_width_discrete: usable clear width in metres, aggregated along the "
            "sidewalk axis (lower = tighter); NaN = not computed (rendered grey)."
        )
    if data["has_vert"]:
        fields_doc["verticality"] = (
            "0 = horizontal surface, 1 = vertical surface; NaN = not computed (rendered grey)."
        )
    if data["has_intensity"]:
        fields_doc["intensity"] = "Near-infrared laser return strength (percentile-stretched 0-255)."
    if data["has_frame"]:
        n_frames = data["extra"].get("num_frames", 0)
        fields_doc["frame"] = (
            f"Capture keyframe index along the monocular RGB video sequence (0 to {n_frames - 1}), "
            "useful for spotting streaming trajectory drift."
        )

    source_urls = [s["url"] for s in entry["sources"]] if "sources" in entry else [entry["url"]]

    manifest = {
        "id": did,
        "name": entry["name"],
        "short_name": entry["short_name"],
        "group": entry["group"],
        "format": fmt,
        "source_url": source_urls[0],
        "source_urls": source_urls,
        "source_page": entry["source_page"],
        "source_attribution": entry["attribution"],
        "license": entry["license"],
        "scan": entry["scan"],
        "metric_scale": bool(entry.get("metric_scale", True)),
        "georeferenced_north": bool(entry.get("georeferenced_north", False)),
        "coordinate_units": entry.get("coordinate_units", "m"),
        "full_point_count": n_full,
        "point_count": n,
        "voxel_size_m": voxel_size,
        "bounds_min": bmin,
        "bounds_max": bmax,
        "available_modes": available_modes,
        "default_mode": default_mode,
        "classes": classes_out,
        "metrics": metrics,
        "reliability": entry["reliability"],
        "fields": fields_doc,
        "bin": {
            "path": "pc.bin",
            "record_bytes": RECORD_BYTES,
            "layout": [
                "xyz:3:f32",
                "rgb:3:u8",
                "cls:1:u8",
                "scalar:1:u8",
                "width:1:f32",
                "vert:1:f32",
            ],
        },
    }

    mpath = ds_dir / "manifest.json"
    mpath.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"[{did}] Wrote {mpath}")

    return {
        "id": did,
        "name": entry["name"],
        "short_name": entry["short_name"],
        "group": entry["group"],
        "location": entry["scan"]["location"],
        "sensor_type": entry["scan"]["sensor_type"],
        "metric_scale": manifest["metric_scale"],
        "georeferenced_north": manifest["georeferenced_north"],
        "coordinate_units": manifest["coordinate_units"],
        "full_point_count": n_full,
        "point_count": n,
        "available_modes": available_modes,
        "license": entry["license"],
        "reliability_rating": entry["reliability"]["rating"],
        "manifest_path": f"datasets/{did}/manifest.json",
        "metrics_summary": {
            "extent_xyz": metrics["extent_xyz"],
            "mean_density_pts_m2": metrics.get("mean_density_pts_m2"),
            "sidewalk_width_median_m": metrics.get("sidewalk_width", {}).get("median_m"),
            "sidewalk_pct_ge_2m": metrics.get("sidewalk_width", {}).get("pct_ge_2_0m"),
            "published_ate_oxford_m": metrics.get("benchmark", {}).get(
                "published_ate_oxford_spires_m"
            ),
        },
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", default=str(DEFAULT_CONFIG), help="Path to datasets.json")
    ap.add_argument(
        "--dataset",
        action="append",
        dest="datasets",
        help="Dataset ID to process (repeatable; default: all downloaded datasets)",
    )
    ap.add_argument("--output", default="viz", help="Output viewer directory (default: viz)")
    ap.add_argument("--max-points", type=int, default=1_500_000)
    args = ap.parse_args()

    cfg = json.loads(pathlib.Path(args.config).read_text(encoding="utf-8"))
    entries = cfg["datasets"]
    by_id = {d["id"]: d for d in entries}

    if args.datasets:
        unknown = [i for i in args.datasets if i not in by_id]
        if unknown:
            raise SystemExit(f"Unknown dataset id(s): {unknown}. Available: {list(by_id)}")
        targets = [by_id[i] for i in args.datasets]
    else:
        targets = [d for d in entries if all(p.is_file() for p in entry_local_paths(d))]
        missing = [d["id"] for d in entries if not all(p.is_file() for p in entry_local_paths(d))]
        if missing:
            print(f"Skipping not-yet-downloaded dataset(s): {missing} (run scripts/download_data.py)")
        if not targets:
            raise SystemExit("No source datasets found under data/. Run scripts/download_data.py first.")

    outdir = pathlib.Path(args.output)
    outdir.mkdir(parents=True, exist_ok=True)

    catalog_path = outdir / "catalog.json"
    existing_summaries: dict[str, dict[str, Any]] = {}
    if args.datasets and catalog_path.is_file():
        old = json.loads(catalog_path.read_text(encoding="utf-8"))
        for item in old.get("datasets", []):
            existing_summaries[item["id"]] = item

    for entry in targets:
        summary = process_dataset(entry, outdir, args.max_points)
        existing_summaries[entry["id"]] = summary

    ordered = [existing_summaries[d["id"]] for d in entries if d["id"] in existing_summaries]
    default_id = cfg.get("default_dataset", ordered[0]["id"])
    if default_id not in {d["id"] for d in ordered}:
        default_id = ordered[0]["id"]

    catalog = {
        "schema_version": 2,
        "default_dataset": default_id,
        "datasets": ordered,
    }
    catalog_path.write_text(json.dumps(catalog, indent=2), encoding="utf-8")
    print(f"Wrote {catalog_path} ({len(ordered)} datasets)")


if __name__ == "__main__":
    main()
