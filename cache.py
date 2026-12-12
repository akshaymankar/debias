"""Disk cache for annotated articles, keyed by URL.

One JSON file per URL under CACHE_DIR, written atomically. Entries expire
after CACHE_TTL_HOURS (default: 7 days). A cache entry holds the full
annotation result, so a repeat submit skips both the fetch and the API call.
"""

import hashlib
import json
import logging
import os
import time

log = logging.getLogger("bias-reader.cache")

CACHE_DIR = os.environ.get(
    "CACHE_DIR", os.path.join(os.getcwd(), "cache")
)
DEFAULT_TTL_HOURS = float(os.environ.get("CACHE_TTL_HOURS", "168"))


def _path(url):
    digest = hashlib.sha256(url.encode("utf-8")).hexdigest()
    return os.path.join(CACHE_DIR, digest + ".json")


def load(url):
    """Return the cached annotation result for this URL, or None."""
    try:
        with open(_path(url), encoding="utf-8") as handle:
            entry = json.load(handle)
    except (OSError, ValueError):
        return None
    age_hours = (time.time() - entry.get("cached_at", 0)) / 3600
    if age_hours > DEFAULT_TTL_HOURS:
        log.info("Cache entry for %s expired (%.1fh old)", url, age_hours)
        return None
    log.info("Cache hit for %s (%.1fh old)", url, age_hours)
    return entry


def store(url, result):
    """Cache the annotation result for this URL; failures are logged, not raised."""
    try:
        os.makedirs(CACHE_DIR, exist_ok=True)
        entry = {"url": url, "cached_at": time.time(), **result}
        tmp = _path(url) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as handle:
            json.dump(entry, handle)
        os.replace(tmp, _path(url))
        log.info("Cached annotation for %s", url)
    except OSError as exc:
        log.warning("Could not cache annotation for %s: %s", url, exc)
