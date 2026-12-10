"""The GERS registry: which collections it covers, how to list it, and its check.

Overture's GERS registry is one set of Parquet files sorted by `id`. A row gives
the `path` of the part that holds the feature, relative to the release root.
Overture's STAC does not list the registry, so the harvest lists the bucket
prefix. Each release overwrites the registry in place under new file names, so
the harvest refuses any file whose newest `last_seen` is not the release.

This module holds no pyarrow import. The harvest reads the footers and passes
their statistics in, so the gates check this logic offline.
"""

from __future__ import annotations

import itertools
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from typing import Any

PREFIX = "registry/"

# Quoted from https://docs.overturemaps.org/gers/ on 2026-12-10: "The registry
# currently includes building, division, division_area, division_boundary,
# place, segment, and connector."
COLLECTIONS = frozenset(
    {
        "buildings/building",
        "divisions/division",
        "divisions/division_area",
        "divisions/division_boundary",
        "places/place",
        "transportation/connector",
        "transportation/segment",
    }
)

_S3 = "{http://s3.amazonaws.com/doc/2006-03-01/}"
TIMEOUT = 60


def parse_listing(body: bytes) -> tuple[list[str], str | None]:
    """The Parquet keys of one ListObjectsV2 page, and the next page token."""
    root = ET.fromstring(body)
    keys = [
        key
        for key in (c.findtext(f"{_S3}Key") for c in root.iter(f"{_S3}Contents"))
        if key and key.endswith(".parquet")
    ]
    if root.findtext(f"{_S3}IsTruncated") != "true":
        return keys, None
    token = root.findtext(f"{_S3}NextContinuationToken")
    if not token:
        raise ValueError("a truncated registry listing gave no continuation token")
    return keys, token


def list_keys(bucket_url: str) -> list[str]:
    """Every registry key, read anonymously over HTTPS, in key order."""
    keys: list[str] = []
    token = None
    while True:
        query = {"list-type": "2", "prefix": PREFIX}
        if token:
            query["continuation-token"] = token
        url = f"{bucket_url}/?{urllib.parse.urlencode(query)}"
        with urllib.request.urlopen(url, timeout=TIMEOUT) as response:
            page, token = parse_listing(response.read())
        keys.extend(page)
        if token is None:
            return sorted(keys)


def check(files: list[dict[str, Any]], release: str) -> None:
    """Refuse a registry that does not match `release`.

    Each entry holds `key`, and `id` and `last_seen` as `(min, max)` from the
    footer statistics, in key order. The newest `last_seen` of every file must
    be `release`, and the `id` ranges must rise with no overlap.
    """
    if not files:
        raise ValueError(f"the registry listing under {PREFIX} is empty")
    for entry in files:
        newest = entry["last_seen"][1]
        if newest != release:
            raise ValueError(
                f"{entry['key']} has newest last_seen {newest}, not release "
                f"{release}. The registry belongs to another release."
            )
    for before, after in itertools.pairwise(files):
        if not before["id"][1] < after["id"][0]:
            raise ValueError(
                f"the id ranges of {before['key']} and {after['key']} overlap "
                "or are out of key order"
            )
