"""Check the gift catalogue against the bundled gift pictures.

The Actions editor matches a gift to ``assets/gifts_picture/<Name>.png`` by
normalising the display name (lowercase, punctuation as spaces). A rename on
either side silently removes the picture, so this script reports:

* **missing** — catalogue entries without a matching picture,
* **orphaned** — pictures that match no catalogue entry,
* **duplicates** — several catalogue entries normalising to the same name.

By default the report is informational (exit code 0). ``--strict`` exits 1
when catalogue entries have no picture; orphaned pictures and duplicate
display names never fail because the picture set keeps older gift names and
the catalogue legitimately lists the same display name under several IDs.

Usage::

    python tools/check_gift_assets.py
    python tools/check_gift_assets.py --strict
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _normalize_name(name: str) -> str:
    """Normalise a gift name exactly like the Actions editor.

    Kept in sync with ``core.api.routes.actions._normalize_name``; the script
    stays standalone so it also runs in a bare checkout without FastAPI.
    """
    import re

    name = name.lower().strip()
    name = name.replace("_", " ")
    name = re.sub(r"[^a-z0-9\s]", " ", name)
    name = re.sub(r"\s+", " ", name)
    return name.strip()


def _load_gift_names(path: Path) -> list[str]:
    """Return the display names of all catalogue entries.

    Raises:
        ValueError: If the file cannot be read or parsed.
        TypeError: If the file is not a JSON list of objects with a string
            ``name`` field.
    """
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read {path}: {exc}") from exc
    if not isinstance(data, list):
        raise TypeError(f"{path} must contain a JSON list")
    names: list[str] = []
    for entry in data:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            raise TypeError(f"{path} contains an entry without a string 'name'")
        names.append(entry["name"])
    return names


def _picture_stems(path: Path) -> list[str]:
    """Return the file stems of all ``*.png`` files in *path*.

    Raises:
        ValueError: If *path* is not a directory.
    """
    if not path.is_dir():
        raise ValueError(f"Picture directory not found: {path}")
    return [p.stem for p in sorted(path.iterdir()) if p.suffix.lower() == ".png"]


def check_assets(gifts_file: Path, pictures_dir: Path) -> dict[str, object]:
    """Compare *gifts_file* with *pictures_dir*.

    Args:
        gifts_file: Path to ``gifts.json`` (JSON list with ``name`` fields).
        pictures_dir: Directory containing the gift ``*.png`` files.

    Returns:
        A report dict with ``gifts``, ``pictures``, ``missing`` (names),
        ``orphaned`` (stems) and ``duplicates`` (normalised name -> count).

    Raises:
        ValueError: If an input file or directory cannot be read.
        TypeError: If the gift catalogue has the wrong JSON shape.
    """

    names = _load_gift_names(gifts_file)
    stems = _picture_stems(pictures_dir)

    normalized_gifts = Counter(_normalize_name(name) for name in names)
    normalized_pictures = {_normalize_name(stem) for stem in stems}

    missing = sorted(
        name for name in names if _normalize_name(name) not in normalized_pictures
    )
    orphaned = sorted(
        stem for stem in stems if _normalize_name(stem) not in normalized_gifts
    )
    duplicates = {name: count for name, count in normalized_gifts.items() if count > 1}
    return {
        "gifts": len(names),
        "pictures": len(stems),
        "missing": missing,
        "orphaned": orphaned,
        "duplicates": duplicates,
    }


def main(argv: list[str] | None = None) -> int:
    """Run the checker and print a human-readable report.

    Args:
        argv: Optional argument list (defaults to ``sys.argv[1:]``).

    Returns:
        Process exit code: 0 for an informational run, 1 under ``--strict``
        when catalogue entries have no matching picture.
    """
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--gifts",
        type=Path,
        default=ROOT / "defaults" / "gifts.json",
        help="gift catalogue (default: defaults/gifts.json)",
    )
    parser.add_argument(
        "--pictures",
        type=Path,
        default=ROOT / "assets" / "gifts_picture",
        help="gift picture directory (default: assets/gifts_picture)",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="exit 1 when catalogue entries have no picture",
    )
    args = parser.parse_args(argv)

    try:
        report = check_assets(args.gifts, args.pictures)
    except (ValueError, TypeError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    missing = report["missing"]
    orphaned = report["orphaned"]
    duplicates = report["duplicates"]
    assert isinstance(missing, list)
    assert isinstance(orphaned, list)
    assert isinstance(duplicates, dict)

    print(
        f"gifts: {report['gifts']}  pictures: {report['pictures']}  "
        f"missing: {len(missing)}  orphaned: {len(orphaned)}  "
        f"duplicates: {len(duplicates)}"
    )
    for name in missing:
        print(f"  missing picture: {name}")
    for stem in orphaned:
        print(f"  orphaned picture: {stem}")
    for name, count in sorted(duplicates.items()):
        print(f"  duplicate name: {name!r} ({count} entries)")

    if args.strict and missing:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
