"""Hard-filter, measurement matching, Light Summer palette & weighted 0-100 scoring engine."""

from __future__ import annotations

from dataclasses import dataclass, field
import re

from color_palette import analyze_thumbnail_url, evaluate_color_text
from config_loader import AppSettings, ProfileConfig, UserMeasurements
from ingestors.models import RawListing, ScoredListing

CONDITION_SCORES: list[tuple[tuple[str, ...], float, str]] = [
    (("nwt", "new with tags", "brand new", "bnwt", "new in box"), 1.0, "New with tags"),
    (("nwot", "new without tags", "like new", "mint"), 0.92, "Like new condition"),
    (("excellent", "euc", "great condition", "barely worn", "lightly worn"), 0.85, "Excellent condition"),
    (("very good", "gently used", "gently worn"), 0.72, "Very good condition"),
    (("good", "pre-owned", "preowned", "used"), 0.58, "Good pre-owned condition"),
    (("fair", "worn", "visible wear"), 0.30, "Fair condition"),
]

# Regex patterns capturing both "label value" and "value label" resale conventions
_MEAS_PATTERNS: dict[str, list[re.Pattern[str]]] = {
    "p2p": [
        re.compile(r"\b(?:p2p|pit[\s\-]*to[\s\-]*pit|armpit[\s\-]*to[\s\-]*armpit|chest\s+flat)\s*[:=\-]?\s*(\d{2}(?:\.\d{1,2})?)\s*(?:\"|in\b|inches\b)?", re.IGNORECASE),
        re.compile(r"(\d{2}(?:\.\d{1,2})?)\s*(?:\"|in\b|inches\b)?\s*(?:p2p|pit[\s\-]*to[\s\-]*pit|armpit[\s\-]*to[\s\-]*armpit)", re.IGNORECASE),
    ],
    "bust": [
        re.compile(r"\b(?:full\s+)?bust\s*[:=\-]?\s*(\d{2}(?:\.\d{1,2})?)\s*(?:\"|in\b|inches\b)?", re.IGNORECASE),
        re.compile(r"(\d{2}(?:\.\d{1,2})?)\s*(?:\"|in\b|inches\b)\s*bust\b", re.IGNORECASE),
    ],
    "waist": [
        re.compile(r"\bwaist\s*[:=\-]?\s*(\d{2}(?:\.\d{1,2})?)\s*(?:\"|in\b|inches\b)?", re.IGNORECASE),
        re.compile(r"(\d{2}(?:\.\d{1,2})?)\s*(?:\"|in\b|inches\b)\s*waist\b", re.IGNORECASE),
    ],
    "hips": [
        re.compile(r"\bhips?\s*[:=\-]?\s*(\d{2}(?:\.\d{1,2})?)\s*(?:\"|in\b|inches\b)?", re.IGNORECASE),
        re.compile(r"(\d{2}(?:\.\d{1,2})?)\s*(?:\"|in\b|inches\b)\s*hips?\b", re.IGNORECASE),
    ],
    "inseam": [
        re.compile(r"\binseam\s*[:=\-]?\s*(\d{2}(?:\.\d{1,2})?)\s*(?:\"|in\b|inches\b)?", re.IGNORECASE),
        re.compile(r"(\d{2}(?:\.\d{1,2})?)\s*(?:\"|in\b|inches\b)\s*inseam\b", re.IGNORECASE),
    ],
    "rise": [
        re.compile(r"\b(?:front\s+)?rise\s*[:=\-]?\s*(\d{1,2}(?:\.\d{1,2})?)\s*(?:\"|in\b|inches\b)?", re.IGNORECASE),
        re.compile(r"(\d{1,2}(?:\.\d{1,2})?)\s*(?:\"|in\b|inches\b)\s*(?:front\s+)?rise\b", re.IGNORECASE),
    ],
    "length": [
        re.compile(r"\blength\s*[:=\-]?\s*(\d{2}(?:\.\d{1,2})?)\s*(?:\"|in\b|inches\b)?", re.IGNORECASE),
    ],
    "leg_opening": [
        re.compile(r"\b(?:leg\s+opening|hem\s+opening|ankle\s+opening)\s*[:=\-]?\s*(\d{1,2}(?:\.\d{1,2})?)\s*(?:\"|in\b|inches\b)?", re.IGNORECASE),
        re.compile(r"(\d{1,2}(?:\.\d{1,2})?)\s*(?:\"|in\b|inches\b)\s*(?:leg\s+opening|hem\s+opening)", re.IGNORECASE),
    ],
}


@dataclass
class MeasurementResult:
    extracted: dict[str, float] = field(default_factory=dict)
    rejected: bool = False
    rejection_reason: str = ""
    score_bonus: float = 0.0   # -10 .. +10 adjustment
    tags: list[str] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)


@dataclass
class FilterOutcome:
    accepted: ScoredListing | None
    rejection_reason: str | None = None


def _fmt_in(val: float) -> str:
    return f'{val:g}"'


def extract_measurements(text: str) -> dict[str, float]:
    """Parse common flat/full garment measurements in inches from listing text."""
    found: dict[str, float] = {}
    for key, patterns in _MEAS_PATTERNS.items():
        for pat in patterns:
            m = pat.search(text)
            if m:
                try:
                    found[key] = float(m.group(1))
                    break
                except ValueError:
                    continue
    return found


def evaluate_measurements(
    text: str,
    category: str,
    user_m: UserMeasurements,
) -> MeasurementResult:
    """Compare extracted garment measurements against category-appropriate user ranges."""
    ext = extract_measurements(text)
    if not ext:
        return MeasurementResult(
            extracted={},
            rejected=False,
            score_bonus=0.0,
            tags=["Check measurements"],
            reasons=[],
        )

    cat = (category or "tops").lower()
    verified: list[str] = []
    cautions: list[str] = []
    bonus = 0.0

    # Derive flat targets from user's body measurements
    full_bust = user_m.full_bust
    if cat == "outerwear":
        p2p_lo, p2p_hi = full_bust / 2.0 + 1.5, full_bust / 2.0 + 3.5   # 25.5–27.5"
        p2p_min_reject = full_bust / 2.0 + 0.5                          # < 24.5" too tight for coat
    else:
        p2p_lo, p2p_hi = full_bust / 2.0, full_bust / 2.0 + 1.5         # 24.0–25.5"
        p2p_min_reject = full_bust / 2.0 - 0.5                          # < 23.5" too small

    flat_waist_lo, flat_waist_hi = user_m.waist_min / 2.0, user_m.waist_max / 2.0 + 1.0  # 20–21.5"
    flat_hip_lo, flat_hip_hi = user_m.hips / 2.0, user_m.hips / 2.0 + 1.5                # 24–25.5"
    inseam_lo, inseam_hi = user_m.inseam - 1.0, user_m.inseam + 1.0                      # 27–29"
    min_hem_flat = user_m.ankle / 2.0                                                     # 6.0"

    # Pit-to-pit check (tops & outerwear)
    if "p2p" in ext and cat in ("tops", "outerwear", "dresses"):
        val = ext["p2p"]
        if val < p2p_min_reject:
            return MeasurementResult(
                extracted=ext,
                rejected=True,
                rejection_reason=f"p2p too small ({_fmt_in(val)} < {_fmt_in(p2p_min_reject)} min)",
            )
        if p2p_lo <= val <= p2p_hi:
            verified.append(f"p2p {_fmt_in(val)}")
            bonus += 5.0
        elif val > p2p_hi + 2.5:
            cautions.append(f"p2p {_fmt_in(val)} (roomy)")
            bonus += 1.0
        else:
            verified.append(f"p2p {_fmt_in(val)}")
            bonus += 2.5

    # Full bust check
    if "bust" in ext and cat in ("tops", "outerwear", "dresses"):
        val = ext["bust"]
        # If someone writes "bust 25", treat as flat
        if val <= 32.0:
            if val < p2p_min_reject:
                return MeasurementResult(
                    extracted=ext,
                    rejected=True,
                    rejection_reason=f"flat bust too small ({_fmt_in(val)} < {_fmt_in(p2p_min_reject)} min)",
                )
            if p2p_lo <= val <= p2p_hi:
                verified.append(f"bust flat {_fmt_in(val)}")
                bonus += 4.5
        else:
            if val < full_bust - 1.0:
                return MeasurementResult(
                    extracted=ext,
                    rejected=True,
                    rejection_reason=f"bust too small ({_fmt_in(val)} vs {_fmt_in(full_bust)})",
                )
            if full_bust <= val <= full_bust + (6.0 if cat == "outerwear" else 4.0):
                verified.append(f"bust {_fmt_in(val)}")
                bonus += 4.5

    # Waist check (distinguish flat vs full)
    if "waist" in ext:
        val = ext["waist"]
        if val <= 28.0:  # flat waist
            if val < flat_waist_lo - 1.0:
                return MeasurementResult(
                    extracted=ext,
                    rejected=True,
                    rejection_reason=f"flat waist too small ({_fmt_in(val)} < {_fmt_in(flat_waist_lo - 1.0)})",
                )
            if flat_waist_lo <= val <= flat_waist_hi:
                verified.append(f"waist flat {_fmt_in(val)}")
                bonus += 3.5
            else:
                verified.append(f"waist flat {_fmt_in(val)}")
                bonus += 1.5
        else:  # full waist
            if val < user_m.waist_min - 2.0:
                return MeasurementResult(
                    extracted=ext,
                    rejected=True,
                    rejection_reason=f"waist too small ({_fmt_in(val)} vs {_fmt_in(user_m.waist_min)})",
                )
            if user_m.waist_min - 0.5 <= val <= user_m.waist_max + 2.0:
                verified.append(f"waist {_fmt_in(val)}")
                bonus += 3.5

    # Hip check
    if "hips" in ext:
        val = ext["hips"]
        if val <= 32.0:  # flat hip
            if val < flat_hip_lo - 1.0:
                return MeasurementResult(
                    extracted=ext,
                    rejected=True,
                    rejection_reason=f"flat hip too small ({_fmt_in(val)} < {_fmt_in(flat_hip_lo - 1.0)})",
                )
            if flat_hip_lo <= val <= flat_hip_hi:
                verified.append(f"hips flat {_fmt_in(val)}")
                bonus += 3.0
        else:
            if val < user_m.hips - 2.0:
                return MeasurementResult(
                    extracted=ext,
                    rejected=True,
                    rejection_reason=f"hips too small ({_fmt_in(val)} vs {_fmt_in(user_m.hips)})",
                )
            if user_m.hips <= val <= user_m.hips + 3.0:
                verified.append(f"hips {_fmt_in(val)}")
                bonus += 3.0

    # Inseam check (bottoms)
    if "inseam" in ext and cat == "bottoms":
        val = ext["inseam"]
        if val < inseam_lo - 2.0 or val > inseam_hi + 2.5:
            return MeasurementResult(
                extracted=ext,
                rejected=True,
                rejection_reason=f"inseam off ({_fmt_in(val)} vs {_fmt_in(inseam_lo)}–{_fmt_in(inseam_hi)} target)",
            )
        if inseam_lo <= val <= inseam_hi:
            verified.append(f"inseam {_fmt_in(val)}")
            bonus += 4.5
        else:
            cautions.append(f"inseam {_fmt_in(val)}")
            bonus -= 1.5

    # Rise check (bottoms)
    if "rise" in ext and cat == "bottoms":
        val = ext["rise"]
        if val < user_m.rise_min - 2.0:
            return MeasurementResult(
                extracted=ext,
                rejected=True,
                rejection_reason=f"rise too low ({_fmt_in(val)} vs {_fmt_in(user_m.rise_min)}–{_fmt_in(user_m.rise_max)} high-rise)",
            )
        if user_m.rise_min - 0.5 <= val <= user_m.rise_max + 0.5:
            verified.append(f"rise {_fmt_in(val)}")
            bonus += 3.5
        else:
            cautions.append(f"rise {_fmt_in(val)}")

    # Leg / hem opening check (bottoms)
    if "leg_opening" in ext and cat == "bottoms":
        val = ext["leg_opening"]
        if val < min_hem_flat - 0.5:
            return MeasurementResult(
                extracted=ext,
                rejected=True,
                rejection_reason=f"hem opening too narrow ({_fmt_in(val)} < {_fmt_in(min_hem_flat)})",
            )
        if val >= min_hem_flat:
            verified.append(f"hem {_fmt_in(val)}")
            bonus += 2.0

    # Length note (informational)
    if "length" in ext and not verified and not cautions:
        cautions.append(f"length {_fmt_in(ext['length'])}")

    tags: list[str] = []
    reasons: list[str] = []
    if verified:
        summary = ", ".join(verified[:2])
        tags.append(f"Fit verified: {summary}")
        reasons.append(f"Fit verified ({', '.join(verified[:3])})")
    if cautions:
        tags.append(f"Note: {', '.join(cautions[:2])}")
    if not verified and not cautions:
        tags.append("Check measurements")

    return MeasurementResult(
        extracted=ext,
        rejected=False,
        score_bonus=max(-10.0, min(10.0, bonus)),
        tags=tags,
        reasons=reasons,
    )


def _contains_term(text: str, term: str) -> bool:
    """Case-insensitive word-boundary match so 'stain' never matches 'stainless'."""
    t = term.strip()
    if not t:
        return False
    escaped = re.escape(t)
    pattern = rf"(?<![A-Za-z0-9]){escaped}(?![A-Za-z0-9])"
    return re.search(pattern, text, re.IGNORECASE) is not None


def _normalize_size_tokens(text: str) -> set[str]:
    """Extract normalized apparel size tokens like 18W, 20W, 1X, 2X, 3X from text."""
    tokens: set[str] = set()
    for m in re.finditer(
        r"(?<![A-Za-z0-9])(\d{1,2}\s*[WwXx]|[1-5]\s*[Xx][Ll]?|XXL|XL|XS|S|M|L)(?![A-Za-z0-9])",
        text,
    ):
        cleaned = re.sub(r"\s+", "", m.group(1)).upper()
        tokens.add(cleaned)
    return tokens


def _match_size(listing: RawListing, profile: ProfileConfig) -> tuple[bool, str]:
    size_field = listing.size.strip()
    title_and_size = f"{size_field} {listing.title}"

    extracted_field = _normalize_size_tokens(size_field)
    extracted_title = _normalize_size_tokens(listing.title)
    combined = extracted_field | extracted_title

    excluded_norm = {re.sub(r"\s+", "", s).upper() for s in profile.excluded_sizes}
    allowed_norm = {re.sub(r"\s+", "", s).upper() for s in profile.sizes}

    hit_excluded = sorted(combined & excluded_norm)
    if hit_excluded:
        return False, f"excluded size ({', '.join(hit_excluded)})"

    if not allowed_norm:
        return True, ""

    hit_allowed = sorted((extracted_field & allowed_norm) or (extracted_title & allowed_norm))
    if hit_allowed:
        return True, hit_allowed[0]

    for s in profile.sizes:
        if _contains_term(title_and_size, s):
            return True, s

    return False, f"size '{size_field or 'unknown'}' not in allowed sizes"


def _score_condition(condition_text: str) -> tuple[float, str]:
    if not condition_text.strip():
        return 0.55, "Condition unspecified"
    lower = condition_text.lower()
    for keywords, score, label in CONDITION_SCORES:
        if any(kw in lower for kw in keywords):
            return score, label
    return 0.55, f"Condition: {condition_text.strip()}"


def evaluate_listing(
    listing: RawListing,
    profile: ProfileConfig,
    settings: AppSettings,
    measurements: UserMeasurements | None = None,
    color_palette: dict[str, list[str]] | None = None,
) -> FilterOutcome:
    """Apply hard filters, measurement matching, Light Summer color scoring, and 0-100 taste score."""
    if profile.marketplaces and listing.marketplace.lower() not in profile.marketplaces:
        return FilterOutcome(None, f"marketplace '{listing.marketplace}' disabled")

    full_text = " ".join([listing.title, listing.description, listing.condition])
    for bad_term in profile.excluded_terms:
        if _contains_term(full_text, bad_term):
            return FilterOutcome(None, f"excluded term '{bad_term}'")

    # Size filters
    size_ok, size_info = _match_size(listing, profile)
    if not size_ok:
        return FilterOutcome(None, size_info)
    matched_size = size_info

    # Light Summer color evaluation (rejects yellows/mustards/golds; flags warm cream softly)
    color_text = " ".join([listing.color, listing.title, listing.description])
    color_eval = evaluate_color_text(
        color_text=color_text,
        palette_cfg=color_palette,
        fallback_colors=profile.preferred_colors,
    )
    if color_eval.rejected:
        return FilterOutcome(None, color_eval.reason)

    # Measurement extraction & category-aware matching
    user_m = measurements or UserMeasurements()
    meas_result = evaluate_measurements(full_text, profile.category, user_m)
    if meas_result.rejected:
        return FilterOutcome(None, meas_result.rejection_reason)

    # Shipping + max total price
    shipping_unknown = listing.shipping is None
    if shipping_unknown and not settings.treat_missing_shipping_as_pass:
        return FilterOutcome(None, "missing shipping cost")

    effective_shipping = (
        settings.default_shipping_estimate if shipping_unknown else float(listing.shipping or 0.0)
    )
    total_price = round(listing.price + effective_shipping, 2)
    if total_price > profile.max_total_price:
        return FilterOutcome(
            None,
            f"over budget (${total_price:.2f} > ${profile.max_total_price:.2f})",
        )

    # --- Weighted 0-100 Taste Scoring ---
    weights = profile.weights
    w_price = max(0.0, float(weights.get("price_headroom", 25.0)))
    w_brand = max(0.0, float(weights.get("brand_match", 15.0)))
    w_kw = max(0.0, float(weights.get("material_feature_keywords", 25.0)))
    w_color = max(0.0, float(weights.get("color_match", 20.0)))
    w_cond = max(0.0, float(weights.get("condition", 15.0)))
    total_w = w_price + w_brand + w_kw + w_color + w_cond
    if total_w <= 0:
        total_w = 100.0
        w_price, w_brand, w_kw, w_color, w_cond = 25.0, 15.0, 25.0, 20.0, 15.0

    reasons: list[str] = []
    if matched_size:
        reasons.append(f"Size {matched_size}")
    reasons.extend(meas_result.reasons)

    # 1. Price headroom
    cap = max(profile.max_total_price, 1.0)
    headroom_ratio = max(0.0, min(1.0, (cap - total_price) / cap))
    price_norm = min(1.0, 0.25 + 1.5 * headroom_ratio)
    if total_price <= cap * 0.65:
        reasons.append(f"Great value (${total_price:.0f} vs ${cap:.0f} max)")
    elif total_price <= cap * 0.85:
        reasons.append(f"Under budget (${total_price:.0f} / ${cap:.0f})")
    if shipping_unknown:
        reasons.append("Shipping TBD — verify before buying")
    elif effective_shipping == 0.0:
        reasons.append("Free shipping")

    # 2. Brand match
    brand_text = f"{listing.brand} {listing.title}"
    matched_brand = next((b for b in profile.preferred_brands if _contains_term(brand_text, b)), "")
    if matched_brand:
        brand_norm = 1.0
        reasons.append(f"Preferred brand: {matched_brand}")
    else:
        brand_norm = 0.25 if listing.brand else 0.15

    # 3. Material / feature keywords
    kw_hits = [t for t in profile.boosted_terms if _contains_term(full_text, t)]
    pen_hits = [t for t in profile.penalized_terms if _contains_term(full_text, t)]
    kw_raw = min(1.0, len(kw_hits) * 0.34) - (len(pen_hits) * 0.30)
    kw_norm = max(0.0, min(1.0, kw_raw))
    if kw_hits:
        reasons.append(f"Features: {', '.join(kw_hits[:3])}")
    if pen_hits:
        reasons.append(f"Note: mentions {', '.join(pen_hits[:2])}")

    # 4. Light Summer color match (+ optional thumbnail soft adjustment)
    color_norm = color_eval.score_norm
    color_badge = color_eval.badge
    color_tone = color_eval.badge_tone
    if color_eval.reason:
        reasons.append(color_eval.reason)

    thumb_adjust = 0.0
    if settings.enable_thumbnail_color_check and listing.image_url:
        thumb = analyze_thumbnail_url(listing.image_url)
        if thumb:
            if thumb.get("dominant_warm_flag"):
                thumb_adjust = -6.0
                reasons.append("Photo check: warm/yellow cast — verify lighting")
                if not color_badge:
                    color_badge = "Photo · Warm Cast"
                    color_tone = "caution"
            elif float(thumb.get("alignment_score", 0.0)) >= 0.78:
                thumb_adjust = 3.0

    # 5. Condition
    cond_norm, cond_label = _score_condition(listing.condition)
    if cond_norm >= 0.85:
        reasons.append(cond_label)

    breakdown = {
        "price_headroom": round((price_norm * w_price / total_w) * 100, 1),
        "brand_match": round((brand_norm * w_brand / total_w) * 100, 1),
        "material_feature_keywords": round((kw_norm * w_kw / total_w) * 100, 1),
        "color_match": round((color_norm * w_color / total_w) * 100, 1),
        "condition": round((cond_norm * w_cond / total_w) * 100, 1),
        "fit_bonus": round(meas_result.score_bonus, 1),
    }
    if thumb_adjust:
        breakdown["thumbnail_adjust"] = thumb_adjust

    final_score = round(max(0.0, min(100.0, sum(breakdown.values()))), 1)

    scored = ScoredListing(
        canonical_id=listing.canonical_id,
        marketplace=listing.marketplace.lower(),
        profile=profile.name,
        title=listing.title,
        url=listing.canonical_url or listing.url,
        price=round(listing.price, 2),
        shipping=round(listing.shipping, 2) if listing.shipping is not None else None,
        total_price=total_price,
        shipping_unknown=shipping_unknown,
        size=listing.size or matched_size,
        color=listing.color or color_eval.matched_term,
        condition=listing.condition or "Unspecified",
        brand=listing.brand or matched_brand,
        score=final_score,
        match_reasons=reasons,
        score_breakdown=breakdown,
        measurement_tags=meas_result.tags,
        color_badge=color_badge,
        color_badge_tone=color_tone,
        status="new",
        source=listing.source,
        image_url=listing.image_url,
    )
    return FilterOutcome(scored, None)
