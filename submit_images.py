#!/usr/bin/env python3
import argparse
import os
import re
import sys
import zipfile
from pathlib import Path
from typing import Dict, List, Optional, Tuple

IMAGE_EXTENSIONS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".tif", ".tiff", ".bmp"}
MAX_ZIP_BYTES = 50 * 1024 * 1024  # 50 MB

# Patterns (case-insensitive)
# 1) Floor Plan: lotX_unitY
FLOOR_PLAN_RE = re.compile(r"^lot(?P<lot>\d+)_unit(?P<unit>\d+)$", re.IGNORECASE)
# 2) CGI Images: CGI_lotX_unitY
CGI_RE = re.compile(r"^CGI_lot(?P<lot>\d+)_unit(?P<unit>\d+)$", re.IGNORECASE)
# 3) Home & land: lotX.<design>_unitY, optionally prefixed by CGI_
#    Example: lot1407.rhodes_15_unit1407 or CGI_lot1407.rhodes_15_unit1407
HOME_LAND_RE = re.compile(
    r"^(?P<prefix>CGI_)?lot(?P<lot>\d+)\.(?P<design>[a-z0-9._-]+)_unit(?P<unit>\d+)$",
    re.IGNORECASE,
)


def is_image_file(path: Path) -> bool:
    return path.is_file() and path.suffix.lower() in IMAGE_EXTENSIONS


def classify_filename(stem: str) -> Optional[Dict[str, str]]:
    """
    Classify filename stem (without extension) according to rules.
    Returns dict with keys: category, lot, unit, design (optional), cgi ("yes"/"no"), or None if invalid.
    """
    m = FLOOR_PLAN_RE.match(stem)
    if m:
        return {
            "category": "Floor Plan",
            "lot": m.group("lot"),
            "unit": m.group("unit"),
            "cgi": "no",
        }

    m = CGI_RE.match(stem)
    if m:
        return {
            "category": "CGI Images",
            "lot": m.group("lot"),
            "unit": m.group("unit"),
            "cgi": "yes",
        }

    m = HOME_LAND_RE.match(stem)
    if m:
        is_cgi = "yes" if (m.group("prefix") or "").upper() == "CGI_" else "no"
        return {
            "category": "CGI Images" if is_cgi == "yes" else "Floor Plan",
            "lot": m.group("lot"),
            "unit": m.group("unit"),
            "design": m.group("design"),
            "cgi": is_cgi,
        }

    return None


def scan_images(input_dir: Path, recursive: bool = True) -> List[Path]:
    if not input_dir.exists():
        raise FileNotFoundError(f"Input directory does not exist: {input_dir}")
    images: List[Path] = []
    if recursive:
        for root, _dirs, files in os.walk(input_dir):
            for f in files:
                p = Path(root) / f
                if is_image_file(p):
                    images.append(p)
    else:
        for p in input_dir.iterdir():
            if is_image_file(p):
                images.append(p)
    return images


def validate_images(paths: List[Path]) -> Tuple[List[Tuple[Path, Dict[str, str]]], List[Tuple[Path, str]]]:
    valid: List[Tuple[Path, Dict[str, str]]] = []
    invalid: List[Tuple[Path, str]] = []

    for p in paths:
        stem = p.stem
        meta = classify_filename(stem)
        if meta is None:
            invalid.append((p, "Filename does not match required formats"))
            continue
        valid.append((p, meta))

    # Detect duplicate basenames that would collide inside zip
    basename_counts: Dict[str, int] = {}
    for p, _ in valid:
        bn = p.name  # include extension
        basename_counts[bn] = basename_counts.get(bn, 0) + 1
    for p, _ in list(valid):
        if basename_counts[p.name] > 1:
            valid.remove((p, _))
            invalid.append((p, f"Duplicate filename '{p.name}' would collide inside ZIP"))

    return valid, invalid


def ensure_zip_size(max_bytes: int, zip_path: Path) -> bool:
    try:
        size = zip_path.stat().st_size
        return size <= max_bytes
    except FileNotFoundError:
        return False


def create_zip(output_zip: Path, files: List[Path]) -> None:
    # Ensure parent exists
    output_zip.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output_zip, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for p in files:
            # Use basename to place files at zip root
            zf.write(p, arcname=p.name)


def format_bytes(num: int) -> str:
    for unit in ["B", "KB", "MB", "GB"]:
        if num < 1024.0 or unit == "GB":
            return f"{num:.2f} {unit}"
        num /= 1024.0
    return f"{num} B"


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Validate image filenames and package valid ones into a ZIP (<= 50 MB).\n"
            "Accepted formats: 'lotX_unitY', 'CGI_lotX_unitY', or 'lotX.<design>_unitY' (optionally prefixed by 'CGI_')."
        )
    )
    parser.add_argument("--input-dir", type=Path, default=Path.cwd(), help="Directory containing images to validate")
    parser.add_argument("--output", type=Path, default=Path.cwd() / "images_submission.zip", help="Path to output ZIP file")
    parser.add_argument("--no-recursive", action="store_true", help="Do not scan subdirectories")
    parser.add_argument("--dry-run", action="store_true", help="Validate only, do not create ZIP")
    parser.add_argument("--allow-invalid", action="store_true", help="Proceed to ZIP even if invalid files exist (invalid files are excluded)")

    args = parser.parse_args()

    try:
        images = scan_images(args.input_dir, recursive=not args.no_recursive)
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        return 2

    if not images:
        print("No image files found.")
        return 1

    valid, invalid = validate_images(images)

    print("Validation Report:")
    print(f"  Total images scanned: {len(images)}")
    print(f"  Valid images: {len(valid)}")
    print(f"  Invalid images: {len(invalid)}")

    if invalid:
        print("\nInvalid files:")
        for p, reason in invalid:
            print(f"  - {p} :: {reason}")

    if not valid:
        print("\nNo valid images to package. Nothing to do.")
        return 2

    if args.dry_run:
        print("\nDry-run: Skipping ZIP creation.")
        return 0 if (not invalid or args.allow_invalid) else 2

    if invalid and not args.allow_invalid:
        print("\nErrors detected. Re-run with --allow-invalid to create a ZIP with only valid files, or fix filenames and retry.")
        return 2

    try:
        create_zip(args.output, [p for p, _ in valid])
    except Exception as e:
        print(f"Failed to create ZIP: {e}", file=sys.stderr)
        return 2

    ok = ensure_zip_size(MAX_ZIP_BYTES, args.output)
    size = args.output.stat().st_size if args.output.exists() else 0
    print(f"\nCreated ZIP: {args.output} ({format_bytes(size)})")

    if not ok:
        print(
            f"ERROR: ZIP exceeds 50 MB limit ({format_bytes(size)}). Remove or compress images, then retry.",
            file=sys.stderr,
        )
        return 2

    if invalid:
        print("Note: Invalid files were excluded from the ZIP.")

    print("Done.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
