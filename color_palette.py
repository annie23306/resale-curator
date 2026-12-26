"""Light Summer color palette scoring and optional thumbnail color matcher.

Pure Python stdlib (`colorsys`, `re`) by default. Thumbnail pixel analysis
uses Pillow (`PIL`) only when installed and gracefully disables itself if absent.
"""

from __future__ import annotations

from dataclasses import dataclass
from io import BytesIO
from urllib.request import Request, urlopen
import colorsys
import re

# Curated Light Summer reference hexes (cool neutrals + soft/dusty blues + gentle accents)
LIGHT_SUMMER_HEX_PALETTE: dict[str, tuple[str, str]] = {
    # Top-priority Blues
    "#B0C4DE": ("powder blue", "blue"),
    "#87CEEB": ("sky blue", "blue"),
    "#D6EAF8": ("ice blue", "blue"),
    "#CCCCFF": ("periwinkle", "blue"),
    "#A4C2DB": ("chambray", "blue"),
    "#6495ED": ("cornflower", "blue"),
    "#89CFF0": ("baby blue", "blue"),
    "#6699CC": ("dusty blue", "blue"),
    "#4682B4": ("steel blue", "blue"),
    "#6A5ACD": ("slate blue", "blue"),
    "#9DB8D2": ("light denim", "blue"),
    "#7FDBFF": ("aqua", "blue"),
    "#6699AA": ("blue-gray", "blue"),
    "#6CA6CD": ("cerulean", "blue"),
    "#66B2B2": ("soft teal", "blue"),
    # Top-priority Cool Neutrals
    "#F8FAFC": ("soft white", "neutral"),
    "#F4F6F9": ("cool white", "neutral"),
    "#F2F3F4": ("chalk", "neutral"),
    "#EAECEE": ("pearl", "neutral"),
    "#C0C0C0": ("silver", "neutral"),
    "#D3D3D3": ("light gray", "neutral"),
    "#B8BCC2": ("dove gray", "neutral"),
    "#9EA3A8": ("heather gray", "neutral"),
    "#8E949E": ("pewter", "neutral"),
    "#A89F9D": ("cool taupe", "neutral"),
    "#B6B0A9": ("greige", "neutral"),
    "#A9A9A9": ("stone", "neutral"),
    "#778899": ("light slate", "neutral"),
    "#BCC6CC": ("misty gray", "neutral"),
    # Secondary Light Summer accents
    "#E8B4BC": ("soft rose", "accent"),
    "#F2D1D5": ("blush", "accent"),
    "#DCAEAB": ("dusty pink", "accent"),
    "#C4B7DC": ("cool lavender", "accent"),
    "#C8A2C8": ("lilac", "accent"),
    "#9FE2BF": ("seafoam", "accent"),
    "#B2E2D4": ("soft mint", "accent"),
}

DEFAULT_LIGHT_SUMMER_TERMS: dict[str, list[str]] = {
    "blues": [
        "powder blue", "sky blue", "ice blue", "periwinkle", "chambray",
        "cornflower", "baby blue", "dusty blue", "steel blue", "slate blue",
        "light denim", "aqua", "blue-gray", "blue gray", "cerulean", "soft teal",
        "light blue", "silver blue",
    ],
    "neutrals": [
        "soft white", "cool white", "chalk", "pearl", "silver gray", "silver grey",
        "silver", "light gray", "light grey", "dove gray", "dove grey",
        "heather gray", "heather grey", "pewter", "cool taupe", "greige",
        "stone", "light slate", "misty gray", "misty grey", "white",
    ],
    "accents": [
        "soft rose", "blush", "dusty pink", "cool lavender", "lilac",
        "seafoam", "soft mint", "lavender",
    ],
    "caution_warm_neutral": [
        "warm cream", "yellowy cream", "yellow cream", "buttery", "buttercream",
    ],
    "excluded_warm": [
        "yellow", "mustard", "gold", "lemon", "butter", "canary",
        "ochre", "amber", "marigold", "chartreuse", "honey",
        "warm orange", "rust", "terracotta",
    ],
}


def _hex_to_rgb(hex_code: str) -> tuple[int, int, int]:
    h = hex_code.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _rgb_distance(a: tuple[int, int, int], b: tuple[int, int, int]) -> float:
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2) ** 0.5


def is_warm_yellow_rgb(rgb: tuple[int, int, int]) -> bool:
    """Detect dominant warm yellow / mustard / amber tones via HSL."""
    r, g, b = (c / 255.0 for c in rgb)
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    hue_deg = h * 360.0
    # Warm yellow/amber/orange-yellow band: 32°–66° with noticeable saturation
    return (32.0 <= hue_deg <= 66.0) and s >= 0.24 and (0.20 <= l <= 0.85)


def match_hex_to_light_summer(hex_code: str) -> dict[str, object]:
    """Compare a single hex color against the Light Summer reference palette."""
    rgb = _hex_to_rgb(hex_code)
    best_hex = ""
    best_name = ""
    best_group = ""
    best_dist = 1e9

    for ref_hex, (ref_name, ref_group) in LIGHT_SUMMER_HEX_PALETTE.items():
        d = _rgb_distance(rgb, _hex_to_rgb(ref_hex))
        if d < best_dist:
            best_dist = d
            best_hex = ref_hex
            best_name = ref_name
            best_group = ref_group

    warm_yellow = is_warm_yellow_rgb(rgb)
    # Soft score 0..1 (closer to Light Summer = higher; warm yellow penalized softly)
    alignment = max(0.0, min(1.0, 1.0 - (best_dist / 220.0)))
    if warm_yellow:
        alignment = max(0.0, alignment - 0.45)

    return {
        "input_hex": hex_code,
        "closest_hex": best_hex,
        "closest_name": best_name,
        "group": best_group,
        "distance": round(best_dist, 1),
        "is_warm_yellow": warm_yellow,
        "alignment_score": round(alignment, 2),
    }


def _contains_term(text: str, term: str) -> bool:
    t = term.strip()
    if not t:
        return False
    escaped = re.escape(t)
    pattern = rf"(?<![A-Za-z0-9]){escaped}(?![A-Za-z0-9])"
    return re.search(pattern, text, re.IGNORECASE) is not None


@dataclass
class ColorTextEvaluation:
    rejected: bool
    score_norm: float          # 0.0 .. 1.0 for weighted color dimension
    badge: str                 # Compact UI badge (e.g., "Light Summer · Blue")
    badge_tone: str            # "blue" | "neutral" | "accent" | "caution" | "plain"
    matched_term: str = ""
    reason: str = ""


def evaluate_color_text(
    color_text: str,
    palette_cfg: dict[str, list[str]] | None = None,
    fallback_colors: list[str] | None = None,
) -> ColorTextEvaluation:
    """Score text color against tiered Light Summer rules (blues/neutrals highest, no yellows)."""
    cfg = palette_cfg or DEFAULT_LIGHT_SUMMER_TERMS
    blues = cfg.get("blues") or DEFAULT_LIGHT_SUMMER_TERMS["blues"]
    neutrals = cfg.get("neutrals") or DEFAULT_LIGHT_SUMMER_TERMS["neutrals"]
    accents = cfg.get("accents") or DEFAULT_LIGHT_SUMMER_TERMS["accents"]
    caution_warm = cfg.get("caution_warm_neutral") or DEFAULT_LIGHT_SUMMER_TERMS["caution_warm_neutral"]
    excluded = cfg.get("excluded_warm") or DEFAULT_LIGHT_SUMMER_TERMS["excluded_warm"]

    # 1. Check warm cream / buttery caution FIRST (do NOT hard-reject "buttercream" / "warm cream")
    caution_hit = next((t for t in caution_warm if _contains_term(color_text, t)), "")

    # 2. Strictly exclude warm yellows / mustards / golds (skip bare "butter" if matched as "buttercream"/"buttery")
    for bad in excluded:
        if bad.lower() in ("butter",) and caution_hit:
            continue
        if _contains_term(color_text, bad):
            return ColorTextEvaluation(
                rejected=True,
                score_norm=0.0,
                badge=f"Excluded · {bad.title()}",
                badge_tone="caution",
                matched_term=bad,
                reason=f"excluded warm/yellow color '{bad}'",
            )

    # 3. Top-priority Light Summer Blues (1.0)
    blue_hit = next((t for t in blues if _contains_term(color_text, t)), "")
    if blue_hit:
        return ColorTextEvaluation(
            rejected=False,
            score_norm=1.0,
            badge=f"Light Summer · {blue_hit.title()}",
            badge_tone="blue",
            matched_term=blue_hit,
            reason=f"Light Summer blue: {blue_hit}",
        )

    # 4. Top-priority Cool Neutrals (0.95)
    neutral_hit = next((t for t in neutrals if _contains_term(color_text, t)), "")
    if neutral_hit:
        return ColorTextEvaluation(
            rejected=False,
            score_norm=0.95,
            badge=f"Light Summer · {neutral_hit.title()}",
            badge_tone="neutral",
            matched_term=neutral_hit,
            reason=f"Light Summer neutral: {neutral_hit}",
        )

    # 5. Caution warm cream / buttery neutral (soft lower, NOT hard-rejected)
    if caution_hit:
        return ColorTextEvaluation(
            rejected=False,
            score_norm=0.25,
            badge=f"Caution · {caution_hit.title()}",
            badge_tone="caution",
            matched_term=caution_hit,
            reason=f"Caution: warm-leaning neutral ({caution_hit})",
        )

    # 6. Soft ivory / cream / off-white (allowed gently, neutral-positive)
    for soft_cream in ("ivory", "off-white", "off white", "cream"):
        if _contains_term(color_text, soft_cream):
            return ColorTextEvaluation(
                rejected=False,
                score_norm=0.68,
                badge=f"Neutral · {soft_cream.title()}",
                badge_tone="neutral",
                matched_term=soft_cream,
                reason=f"Neutral tone: {soft_cream} (verify cool undertone)",
            )

    # 7. Secondary Light Summer accents (gentle boost, lower than blues/neutrals)
    accent_hit = next((t for t in accents if _contains_term(color_text, t)), "")
    if accent_hit:
        return ColorTextEvaluation(
            rejected=False,
            score_norm=0.72,
            badge=f"Accent · {accent_hit.title()}",
            badge_tone="accent",
            matched_term=accent_hit,
            reason=f"Light Summer accent: {accent_hit}",
        )

    # 8. Optional profile fallback color terms
    for fc in fallback_colors or []:
        if _contains_term(color_text, fc):
            return ColorTextEvaluation(
                rejected=False,
                score_norm=0.80,
                badge=f"Match · {fc.title()}",
                badge_tone="neutral",
                matched_term=fc,
                reason=f"Color match: {fc}",
            )

    return ColorTextEvaluation(
        rejected=False,
        score_norm=0.22,
        badge="",
        badge_tone="plain",
    )


def analyze_thumbnail_bytes(image_bytes: bytes) -> dict[str, object] | None:
    """Analyze dominant thumbnail colors using Pillow when installed.

    Returns None gracefully if Pillow is unavailable or bytes cannot be decoded.
    """
    try:
        from PIL import Image  # type: ignore
    except ImportError:
        return None

    try:
        img = Image.open(BytesIO(image_bytes)).convert("RGB")
        # Crop slightly toward the center where the garment usually sits
        w, h = img.size
        margin_x = int(w * 0.15)
        margin_y = int(h * 0.15)
        if w > 20 and h > 20:
            img = img.crop((margin_x, margin_y, w - margin_x, h - margin_y))
        img = img.resize((48, 48))
        pixels = list(img.getdata())
        if not pixels:
            return None

        # Average top-saturated non-extreme pixels for a robust dominant swatch
        avg_r = int(sum(p[0] for p in pixels) / len(pixels))
        avg_g = int(sum(p[1] for p in pixels) / len(pixels))
        avg_b = int(sum(p[2] for p in pixels) / len(pixels))
        dom_hex = f"#{avg_r:02X}{avg_g:02X}{avg_b:02X}"
        warm_pixels = sum(1 for p in pixels if is_warm_yellow_rgb(p))
        warm_ratio = warm_pixels / len(pixels)

        result = match_hex_to_light_summer(dom_hex)
        result["warm_yellow_ratio"] = round(warm_ratio, 2)
        result["dominant_warm_flag"] = warm_ratio >= 0.35
        return result
    except Exception:
        return None


def analyze_thumbnail_url(image_url: str, timeout: float = 5.0) -> dict[str, object] | None:
    """Optionally download and score a listing thumbnail. Never raises; returns None on skip/failure."""
    if not image_url or not image_url.startswith(("http://", "https://")):
        return None
    try:
        from PIL import Image  # type: ignore  # noqa: F401
    except ImportError:
        return None
    try:
        req = Request(image_url, headers={"User-Agent": "ResaleCurator/1.0"})
        with urlopen(req, timeout=timeout) as resp:
            data = resp.read(512_000)
        return analyze_thumbnail_bytes(data)
    except Exception:
        return None
