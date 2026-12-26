"""Shared data models and URL normalization helpers for Resale Listing Curator."""

from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
import hashlib
import re

TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "utm_id",
    "fbclid",
    "gclid",
    "mc_cid",
    "mc_eid",
    "ref",
    "source",
    "alert_id",
    "email_id",
    "trk",
    "src",
    "amdata",
    "hash",
    "epid",
    "_trkparms",
    "_trksid",
}


def canonicalize_url(url: str) -> str:
    """Strip tracking query parameters and normalize scheme/host for deduplication."""
    if not url:
        return ""
    parts = urlsplit(url.strip())
    scheme = (parts.scheme or "https").lower()
    netloc = parts.netloc.lower()
    if netloc.startswith("www."):
        netloc = netloc[4:]
    path = parts.path.rstrip("/")

    filtered_params = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if k.lower() not in TRACKING_PARAMS and not k.lower().startswith("utm_")
    ]
    filtered_params.sort()
    query = urlencode(filtered_params)
    return urlunsplit((scheme, netloc, path, query, ""))


def extract_canonical_id(marketplace: str, url: str, fallback_title: str = "") -> str:
    """Build a stable canonical ID using marketplace item IDs when recognizable."""
    clean_url = canonicalize_url(url)
    mp = marketplace.lower().strip()

    if mp == "ebay":
        m = re.search(r"/itm/(?:[^/]+/)?(\d{9,15})", clean_url)
        if m:
            return f"ebay:{m.group(1)}"
    elif mp == "poshmark":
        m = re.search(r"-([a-f0-9]{24})(?:$|[/?#])", clean_url)
        if m:
            return f"poshmark:{m.group(1)}"
    elif mp == "mercari":
        m = re.search(r"/item/(m\d+)", clean_url)
        if m:
            return f"mercari:{m.group(1)}"
    elif mp == "vinted":
        m = re.search(r"/items/(\d+)", clean_url)
        if m:
            return f"vinted:{m.group(1)}"
    elif mp == "depop":
        m = re.search(r"/products/([^/?#]+)", clean_url)
        if m:
            return f"depop:{m.group(1)}"

    basis = clean_url or f"{mp}:{fallback_title.lower().strip()}"
    digest = hashlib.sha256(basis.encode("utf-8")).hexdigest()[:20]
    return f"{mp}:{digest}"


@dataclass
class RawListing:
    marketplace: str
    title: str
    url: str
    price: float
    shipping: float | None = None
    size: str = ""
    color: str = ""
    condition: str = ""
    brand: str = ""
    description: str = ""
    image_url: str = ""
    profile_hint: str = ""
    source: str = "email"

    @property
    def canonical_url(self) -> str:
        return canonicalize_url(self.url)

    @property
    def canonical_id(self) -> str:
        return extract_canonical_id(self.marketplace, self.url, self.title)

    @property
    def shipping_unknown(self) -> bool:
        return self.shipping is None


@dataclass
class ScoredListing:
    canonical_id: str
    marketplace: str
    profile: str
    title: str
    url: str
    price: float
    shipping: float | None
    total_price: float
    shipping_unknown: bool
    size: str
    color: str
    condition: str
    brand: str
    score: float
    match_reasons: list[str] = field(default_factory=list)
    score_breakdown: dict[str, float] = field(default_factory=dict)
    measurement_tags: list[str] = field(default_factory=list)
    color_badge: str = ""
    color_badge_tone: str = "plain"
    status: str = "new"
    source: str = "email"
    image_url: str = ""
    first_seen_at: str = ""
    last_seen_at: str = ""
