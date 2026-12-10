#!/usr/bin/env python3
"""The GERS registry asset links the right files for the right release.

Offline. It checks the listing parser, the release check in
tools/gers_registry.py, and the `gers-registry` asset of each collection.

Run: python3 tests/test_gers_registry.py
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

import gers_registry  # noqa: E402
from catalog_config import load_config  # noqa: E402

BASE = ROOT / load_config()["publish_dir"]
ALTERNATE_EXT = "https://stac-extensions.github.io/alternate-assets/v1.2.0/schema.json"

errors: list[str] = []


def refused(files: list[dict], release: str) -> bool:
    try:
        gers_registry.check(files, release)
    except ValueError:
        return True
    return False


def check_listing() -> None:
    ns = 'xmlns="http://s3.amazonaws.com/doc/2006-03-01/"'
    page = (
        f"<ListBucketResult {ns}><IsTruncated>true</IsTruncated>"
        "<Contents><Key>registry/_SUCCESS</Key></Contents>"
        "<Contents><Key>registry/part-00000.parquet</Key></Contents>"
        "<NextContinuationToken>abc</NextContinuationToken></ListBucketResult>"
    ).encode()
    keys, token = gers_registry.parse_listing(page)
    if keys != ["registry/part-00000.parquet"] or token != "abc":
        errors.append(f"listing: truncated page read as {keys}, {token}")
    keys, token = gers_registry.parse_listing(page.replace(b"true", b"false"))
    if token is not None:
        errors.append("listing: a complete page gave a continuation token")
    try:
        gers_registry.parse_listing(page.replace(b"abc", b""))
        errors.append("listing: a truncated page with no token was accepted")
    except ValueError:
        pass


def check_release_rule() -> None:
    release = "2026-11-18.0"

    def entry(n: int, low: str, high: str, newest: str = release) -> dict:
        key = f"registry/part-{n:05d}.parquet"
        return {"key": key, "id": (low, high), "last_seen": ("2025-06-25.0", newest)}

    good = [entry(0, "00", "7f"), entry(1, "80", "ff")]
    cases = {
        "a matching registry": (good, False),
        "an empty listing": ([], True),
        "a newer registry": ([entry(0, "00", "ff", "2026-12-16.0")], True),
        "a mix of two releases": (
            [good[0], entry(1, "80", "ff", "2026-10-21.0")],
            True,
        ),
        "overlapping id ranges": ([entry(0, "00", "90"), entry(1, "80", "ff")], True),
    }
    for name, (files, want) in cases.items():
        if refused(files, release) != want:
            verb = "accepted" if want else "refused"
            errors.append(f"release check: {name} was {verb}")


def data_hrefs(collection_path: Path, doc: dict) -> list[str]:
    hrefs = [(doc.get("assets") or {}).get("data", {}).get("href")]
    for path in sorted((collection_path.parent / "items").glob("*.json")):
        hrefs.append(json.loads(path.read_text())["assets"]["data"]["href"])
    return [h for h in hrefs if h]


def check_catalog() -> int:
    release = json.loads((ROOT / "sources" / "fingerprint.json").read_text())["release"]
    found: dict[str, list[str]] = {}
    for path in sorted(BASE.glob("*/*/collection.json")):
        key = f"{path.parent.parent.name}/{path.parent.name}"
        doc = json.loads(path.read_text())
        asset = (doc.get("assets") or {}).get("gers-registry")
        if key not in gers_registry.COLLECTIONS:
            if asset is not None:
                errors.append(f"{key}: the registry does not cover this collection")
            continue
        if asset is None:
            errors.append(f"{key}: no gers-registry asset")
            continue
        files = asset.get("id_index:files") or []
        if (
            not files
            or asset["href"] != files[0]
            or files != sorted(set(files))
            or not all(f"/{gers_registry.PREFIX}" in f for f in files)
        ):
            errors.append(f"{key}: id_index:files is not a sorted registry listing")
        if asset.get("id_index:release") != {"column": "last_seen", "value": release}:
            errors.append(f"{key}: id_index:release does not name {release}")
        if ALTERNATE_EXT not in doc.get("stac_extensions", []):
            errors.append(f"{key}: the alternate assets extension is not declared")
        stem = f"theme={key.split('/')[0]}/type={key.split('/')[1]}/"
        prefix = asset.get("id_index:part_base", "") + stem
        hrefs = data_hrefs(path, doc)
        if f"/release/{release}/" not in prefix or not all(
            h.startswith(prefix) for h in hrefs
        ):
            errors.append(f"{key}: a data href does not start with {prefix}")
        found[key] = files

    if len({json.dumps(files) for files in found.values()}) > 1:
        errors.append("the collections list different registry files")
    return len(found)


check_listing()
check_release_rule()
count = check_catalog()

if errors:
    print("\n".join(f"error  {e}" for e in errors))
    raise SystemExit(1)
print(f"OK: {count} collection(s) link the GERS registry")
