"""
Convert HEIC/HEIF images to JPEG.

Setup (Windows 10, in Command Prompt or PowerShell):
    pip install pillow pillow-heif

Usage:
    python heic_to_jpeg.py                  # converts everything in your Downloads folder
    python heic_to_jpeg.py "C:\\Photos"      # converts a different folder
    python heic_to_jpeg.py -r               # also search subfolders
    python heic_to_jpeg.py -q 100           # set JPEG quality (default 95)
    python heic_to_jpeg.py --overwrite      # replace existing .jpg files
"""

import argparse
import sys
from pathlib import Path

import pillow_heif
from PIL import Image

pillow_heif.register_heif_opener()

EXTENSIONS = {".heic", ".heif"}


def find_images(folder: Path, recursive: bool):
    pattern = "**/*" if recursive else "*"
    return sorted(
        p for p in folder.glob(pattern)
        if p.is_file() and p.suffix.lower() in EXTENSIONS
    )


def convert(src: Path, quality: int, overwrite: bool) -> str:
    dest = src.with_suffix(".jpg")
    if dest.exists() and not overwrite:
        return f"SKIP    {src.name} -> {dest.name} already exists"

    with Image.open(src) as img:
        exif = img.info.get("exif")
        img = img.convert("RGB")
        if exif:
            img.save(dest, "JPEG", quality=quality, exif=exif)
        else:
            img.save(dest, "JPEG", quality=quality)

    return f"OK      {src.name} -> {dest.name}"


def main():
    parser = argparse.ArgumentParser(description="Convert HEIC images to JPEG.")
    parser.add_argument("folder", nargs="?", default=str(Path.home() / "Downloads"),
                        help="Folder to scan (default: your Downloads folder)")
    parser.add_argument("-r", "--recursive", action="store_true",
                        help="Include subfolders")
    parser.add_argument("-q", "--quality", type=int, default=95,
                        help="JPEG quality 1-100 (default: 95)")
    parser.add_argument("--overwrite", action="store_true",
                        help="Overwrite existing .jpg files")
    args = parser.parse_args()

    folder = Path(args.folder).expanduser()
    if not folder.is_dir():
        sys.exit(f"Not a folder: {folder}")

    images = find_images(folder, args.recursive)
    if not images:
        print(f"No HEIC files found in {folder}")
        return

    print(f"Found {len(images)} file(s) in {folder}\n")
    converted = failed = 0
    for src in images:
        try:
            print(convert(src, args.quality, args.overwrite))
            converted += 1
        except (OSError, ValueError) as e:
            print(f"FAILED  {src.name}: {e}")
            failed += 1

    print(f"\nDone. {converted} processed, {failed} failed.")


if __name__ == "__main__":
    main()
