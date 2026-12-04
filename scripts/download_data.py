#!/usr/bin/env python3
"""Download configured street point cloud datasets.

Reads datasets from ``datasets.json`` (defaulting to all entries) and saves
each raw source file under ``data/``. Supports both single-file entries and
multi-source / zipped entries (e.g., UK DEFRA National LiDAR Programme tiles,
where ZIP wrappers have dynamic timestamps and SHA-256 checksums are verified
against the extracted ``.laz`` member).

Usage:
    python scripts/download_data.py                      # download all datasets
    python scripts/download_data.py --list               # list configured datasets
    python scripts/download_data.py --dataset defra-chapeltown-leeds
    python scripts/download_data.py --url URL --out PATH # single ad-hoc file
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import shutil
import sys
import urllib.error
import urllib.request
import zipfile

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = REPO_ROOT / "datasets.json"
CHUNK = 1024 * 1024
TIMEOUT_S = 180


def sha256_file(path: pathlib.Path, chunk: int = CHUNK) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            block = f.read(chunk)
            if not block:
                break
            h.update(block)
    return h.hexdigest()


def load_config(path: pathlib.Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def verify_file(
    path: pathlib.Path,
    expected_sha256: str | None = None,
    expected_size_bytes: int | None = None,
    label: str = "",
) -> None:
    prefix = f"[{label}] " if label else ""
    size = path.stat().st_size
    digest = sha256_file(path)
    print(f"{prefix}Verified {path.name} ({size / 1e6:.2f} MB)")
    print(f"{prefix}sha256: {digest}")
    if expected_sha256 and digest != expected_sha256:
        raise SystemExit(
            f"{prefix}Checksum mismatch: expected {expected_sha256}.\n"
            f"Got {digest}. The source file may have changed — inspect it before use,\n"
            "or update expected_sha256 in datasets.json if verified."
        )
    if expected_size_bytes and size != expected_size_bytes:
        print(
            f"{prefix}Warning: size {size:,} bytes differs from expected "
            f"{expected_size_bytes:,} bytes."
        )


def download_file(url: str, out: pathlib.Path, label: str = "") -> None:
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(out.suffix + ".part")
    prefix = f"[{label}] " if label else ""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "pointclouds/2.1"})
        with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp, tmp.open("wb") as f:
            if resp.status != 200:
                raise SystemExit(f"{prefix}Download failed: HTTP {resp.status} for {url}")
            length = resp.headers.get("Content-Length")
            total = int(length) if length and length.isdigit() else 0
            done = 0
            while True:
                block = resp.read(CHUNK)
                if not block:
                    break
                f.write(block)
                done += len(block)
                if total:
                    sys.stdout.write(
                        f"\r{prefix}Downloading {done / 1e6:7.1f} / {total / 1e6:.1f} MB"
                    )
                else:
                    sys.stdout.write(f"\r{prefix}Downloading {done / 1e6:7.1f} MB")
                sys.stdout.flush()
        sys.stdout.write("\n")
        tmp.replace(out)
    except (urllib.error.URLError, OSError) as e:
        tmp.unlink(missing_ok=True)
        raise SystemExit(
            f"{prefix}Download failed: {e}\n"
            f"Check your network connection and that {url} is reachable."
        )
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def extract_zip_member(zip_path: pathlib.Path, member_name: str, dest: pathlib.Path, label: str = "") -> None:
    prefix = f"[{label}] " if label else ""
    dest.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        matches = [m for m in zf.namelist() if m.endswith(member_name)]
        if not matches:
            raise SystemExit(
                f"{prefix}Expected member {member_name!r} not found in {zip_path.name}. "
                f"Contents: {zf.namelist()}"
            )
        chosen = matches[0]
        tmp = dest.with_suffix(dest.suffix + ".part")
        try:
            with zf.open(chosen, "r") as src_f, tmp.open("wb") as dst_f:
                shutil.copyfileobj(src_f, dst_f, length=CHUNK)
            tmp.replace(dest)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
    print(f"{prefix}Extracted {chosen} -> {dest.name}")


def entry_sources(entry: dict) -> list[dict]:
    if "sources" in entry:
        return entry["sources"]
    return [
        {
            "url": entry["url"],
            "local_path": entry["local_path"],
            "expected_sha256": entry.get("expected_sha256"),
            "expected_size_bytes": entry.get("expected_size_bytes"),
        }
    ]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--config", default=str(DEFAULT_CONFIG), help="Path to datasets.json registry")
    ap.add_argument(
        "--dataset",
        action="append",
        dest="datasets",
        help="Dataset ID to download (repeatable; default: all configured datasets)",
    )
    ap.add_argument("--list", action="store_true", help="List configured datasets and exit")
    ap.add_argument("--force", action="store_true", help="Re-download even if local file exists")
    ap.add_argument("--url", help="Ad-hoc single-file URL (bypasses datasets.json)")
    ap.add_argument("--out", help="Output path when using --url")
    args = ap.parse_args()

    if args.url:
        if not args.out:
            raise SystemExit("--out is required when using --url")
        out = pathlib.Path(args.out)
        if out.exists() and not args.force:
            print(f"{out} already exists ({out.stat().st_size / 1e6:.2f} MB); use --force to re-download.")
            return
        download_file(args.url, out)
        verify_file(out)
        return

    cfg = load_config(pathlib.Path(args.config))
    entries = cfg["datasets"]

    if args.list:
        for d in entries:
            srcs = entry_sources(d)
            total_b = sum(s.get("expected_size_bytes") or 0 for s in srcs)
            size_mb = f"{total_b / 1e6:.1f} MB" if total_b else "unknown"
            tag = " [default]" if d["id"] == cfg.get("default_dataset") else ""
            multi = f" ({len(srcs)} tiles)" if len(srcs) > 1 else ""
            print(f"  {d['id']:<24} {size_mb:>9}  {d['format']:<4}  {d['name']}{multi}{tag}")
        return

    by_id = {d["id"]: d for d in entries}
    selected_ids = args.datasets or [d["id"] for d in entries]
    unknown = [i for i in selected_ids if i not in by_id]
    if unknown:
        raise SystemExit(f"Unknown dataset id(s): {unknown}. Available: {list(by_id)}")

    for did in selected_ids:
        entry = by_id[did]
        for idx, src in enumerate(entry_sources(entry), start=1):
            label = f"{did}#{idx}" if len(entry_sources(entry)) > 1 else did
            out = REPO_ROOT / src["local_path"]
            if out.exists() and not args.force:
                print(
                    f"[{label}] {out.relative_to(REPO_ROOT)} already exists "
                    f"({out.stat().st_size / 1e6:.2f} MB); skipping."
                )
                continue

            if src.get("zip_path") and src.get("extract_member"):
                zpath = REPO_ROOT / src["zip_path"]
                if not zpath.exists() or args.force:
                    download_file(src["url"], zpath, label=label)
                extract_zip_member(zpath, src["extract_member"], out, label=label)
                verify_file(
                    out,
                    expected_sha256=src.get("expected_sha256"),
                    expected_size_bytes=src.get("expected_size_bytes"),
                    label=label,
                )
            else:
                download_file(src["url"], out, label=label)
                verify_file(
                    out,
                    expected_sha256=src.get("expected_sha256"),
                    expected_size_bytes=src.get("expected_size_bytes"),
                    label=label,
                )


if __name__ == "__main__":
    main()
