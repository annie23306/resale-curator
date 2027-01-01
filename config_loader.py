"""Configuration loader with optional PyYAML and built-in stdlib YAML subset fallback."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from color_palette import DEFAULT_LIGHT_SUMMER_TERMS


@dataclass
class UserMeasurements:
    upper_bust: float = 42.0
    full_bust: float = 48.0
    waist_min: float = 40.0
    waist_max: float = 41.0
    hips: float = 48.0
    inseam: float = 28.0
    rise_min: float = 12.0
    rise_max: float = 13.0
    ankle: float = 12.0


@dataclass
class ProfileConfig:
    name: str
    enabled: bool = True
    category: str = "tops"  # "outerwear" | "tops" | "bottoms"
    description: str = ""
    marketplaces: list[str] = field(
        default_factory=lambda: ["ebay", "poshmark", "mercari", "depop", "vinted", "gem"]
    )
    sizes: list[str] = field(default_factory=list)
    excluded_sizes: list[str] = field(default_factory=list)
    max_total_price: float = 100.0
    preferred_colors: list[str] = field(default_factory=list)
    preferred_brands: list[str] = field(default_factory=list)
    boosted_terms: list[str] = field(default_factory=list)
    penalized_terms: list[str] = field(default_factory=list)
    excluded_terms: list[str] = field(default_factory=list)
    weights: dict[str, float] = field(
        default_factory=lambda: {
            "price_headroom": 25.0,
            "brand_match": 20.0,
            "material_feature_keywords": 20.0,
            "color_match": 20.0,
            "condition": 15.0,
        }
    )
    ebay_query: str = ""


@dataclass
class AppSettings:
    database_path: str = "data/curator.db"
    digest_output_path: str = "output/digest.html"
    default_shipping_estimate: float = 0.0
    treat_missing_shipping_as_pass: bool = True
    allow_missing_size: bool = True
    min_score_to_show: float = 35.0
    enable_thumbnail_color_check: bool = False


@dataclass
class CuratorConfig:
    settings: AppSettings
    profiles: list[ProfileConfig]
    measurements: UserMeasurements = field(default_factory=UserMeasurements)
    color_palette: dict[str, list[str]] = field(
        default_factory=lambda: {k: list(v) for k, v in DEFAULT_LIGHT_SUMMER_TERMS.items()}
    )


def _parse_scalar(raw: str) -> Any:
    text = raw.strip()
    if not text:
        return ""
    if (text.startswith('"') and text.endswith('"')) or (
        text.startswith("'") and text.endswith("'")
    ):
        return text[1:-1]
    lower = text.lower()
    if lower == "true":
        return True
    if lower == "false":
        return False
    if lower in ("null", "none", "~"):
        return None
    try:
        if "." in text:
            return float(text)
        return int(text)
    except ValueError:
        return text


def _strip_comment(line: str) -> str:
    in_single = False
    in_double = False
    for idx, ch in enumerate(line):
        if ch == "'" and not in_double:
            in_single = not in_single
        elif ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "#" and not in_single and not in_double:
            if idx == 0 or line[idx - 1].isspace():
                return line[:idx]
    return line


def _simple_yaml_load(text: str) -> dict[str, Any]:
    """Minimal indentation-based YAML parser for config.yaml when PyYAML is absent."""
    tokens: list[tuple[int, str]] = []
    for raw_line in text.splitlines():
        cleaned = _strip_comment(raw_line).rstrip()
        if not cleaned.strip():
            continue
        indent = len(cleaned) - len(cleaned.lstrip(" "))
        tokens.append((indent, cleaned.strip()))

    def parse_block(index: int, min_indent: int) -> tuple[Any, int]:
        if index >= len(tokens):
            return {}, index
        indent, content = tokens[index]
        if content.startswith("- "):
            items: list[Any] = []
            while index < len(tokens):
                cur_indent, cur_content = tokens[index]
                if cur_indent < min_indent or not cur_content.startswith("- "):
                    break
                if cur_indent > min_indent:
                    break
                rest = cur_content[2:].strip()
                if not rest:
                    child, index = parse_block(index + 1, cur_indent + 2)
                    items.append(child)
                elif ":" in rest and not (rest.startswith('"') or rest.startswith("'")):
                    key, val = rest.split(":", 1)
                    obj: dict[str, Any] = {}
                    val = val.strip()
                    if val == "":
                        child, next_idx = parse_block(index + 1, cur_indent + 2)
                        obj[key.strip()] = child
                        index = next_idx
                    else:
                        obj[key.strip()] = _parse_scalar(val)
                        index += 1
                    while index < len(tokens) and tokens[index][0] > cur_indent:
                        sub_indent, sub_content = tokens[index]
                        if sub_content.startswith("- "):
                            break
                        if ":" not in sub_content:
                            index += 1
                            continue
                        sk, sv = sub_content.split(":", 1)
                        sk = sk.strip()
                        sv = sv.strip()
                        if sv == "":
                            child, next_idx = parse_block(index + 1, sub_indent + 2)
                            obj[sk] = child
                            index = next_idx
                        else:
                            obj[sk] = _parse_scalar(sv)
                            index += 1
                    items.append(obj)
                else:
                    items.append(_parse_scalar(rest))
                    index += 1
            return items, index

        mapping: dict[str, Any] = {}
        while index < len(tokens):
            cur_indent, cur_content = tokens[index]
            if cur_indent < min_indent or cur_content.startswith("- "):
                break
            if ":" not in cur_content:
                index += 1
                continue
            key, val = cur_content.split(":", 1)
            key = key.strip()
            val = val.strip()
            if val == "":
                if index + 1 < len(tokens) and tokens[index + 1][0] > cur_indent:
                    child, next_idx = parse_block(index + 1, tokens[index + 1][0])
                    mapping[key] = child
                    index = next_idx
                else:
                    mapping[key] = []
                    index += 1
            else:
                mapping[key] = _parse_scalar(val)
                index += 1
        return mapping, index

    parsed, _ = parse_block(0, 0)
    return parsed if isinstance(parsed, dict) else {}


def load_config(path: str | Path) -> CuratorConfig:
    """Load config.yaml using PyYAML when installed, else stdlib fallback."""
    cfg_path = Path(path)
    raw_text = cfg_path.read_text(encoding="utf-8")

    try:
        import yaml  # type: ignore

        data = yaml.safe_load(raw_text) or {}
    except ImportError:
        data = _simple_yaml_load(raw_text)

    s_raw = data.get("settings", {}) or {}
    settings = AppSettings(
        database_path=str(s_raw.get("database_path", "data/curator.db")),
        digest_output_path=str(s_raw.get("digest_output_path", "output/digest.html")),
        default_shipping_estimate=float(s_raw.get("default_shipping_estimate", 0.0)),
        treat_missing_shipping_as_pass=bool(s_raw.get("treat_missing_shipping_as_pass", True)),
        allow_missing_size=bool(s_raw.get("allow_missing_size", True)),
        min_score_to_show=float(s_raw.get("min_score_to_show", 35.0)),
        enable_thumbnail_color_check=bool(s_raw.get("enable_thumbnail_color_check", False)),
    )

    m_raw = data.get("measurements", {}) or {}
    measurements = UserMeasurements(
        upper_bust=float(m_raw.get("upper_bust", 42.0)),
        full_bust=float(m_raw.get("full_bust", 48.0)),
        waist_min=float(m_raw.get("waist_min", 40.0)),
        waist_max=float(m_raw.get("waist_max", 41.0)),
        hips=float(m_raw.get("hips", 48.0)),
        inseam=float(m_raw.get("inseam", 28.0)),
        rise_min=float(m_raw.get("rise_min", 12.0)),
        rise_max=float(m_raw.get("rise_max", 13.0)),
        ankle=float(m_raw.get("ankle", 12.0)),
    )

    cp_raw = data.get("color_palette", {}) or {}
    color_palette: dict[str, list[str]] = {}
    for key, defaults in DEFAULT_LIGHT_SUMMER_TERMS.items():
        if key in cp_raw and isinstance(cp_raw[key], list):
            color_palette[key] = [str(x) for x in cp_raw[key]]
        else:
            color_palette[key] = list(defaults)

    default_weights = {
        k: float(v)
        for k, v in (data.get("default_weights") or {
            "price_headroom": 25.0,
            "brand_match": 20.0,
            "material_feature_keywords": 20.0,
            "color_match": 20.0,
            "condition": 15.0,
        }).items()
    }

    profiles: list[ProfileConfig] = []
    for p_raw in data.get("profiles", []) or []:
        merged_weights = dict(default_weights)
        for k, v in (p_raw.get("weights") or {}).items():
            merged_weights[k] = float(v)
        profiles.append(
            ProfileConfig(
                name=str(p_raw["name"]),
                enabled=bool(p_raw.get("enabled", True)),
                category=str(p_raw.get("category", "tops")).lower(),
                description=str(p_raw.get("description", "")),
                marketplaces=[str(m).lower() for m in (p_raw.get("marketplaces") or [])]
                or ["ebay", "poshmark", "mercari", "depop", "vinted", "gem"],
                sizes=[str(s) for s in (p_raw.get("sizes") or [])],
                excluded_sizes=[str(s) for s in (p_raw.get("excluded_sizes") or [])],
                max_total_price=float(p_raw.get("max_total_price", 100.0)),
                preferred_colors=[str(c) for c in (p_raw.get("preferred_colors") or [])],
                preferred_brands=[str(b) for b in (p_raw.get("preferred_brands") or [])],
                boosted_terms=[str(t) for t in (p_raw.get("boosted_terms") or [])],
                penalized_terms=[str(t) for t in (p_raw.get("penalized_terms") or [])],
                excluded_terms=[str(t) for t in (p_raw.get("excluded_terms") or [])],
                weights=merged_weights,
                ebay_query=str(p_raw.get("ebay_query", "")),
            )
        )

    return CuratorConfig(
        settings=settings,
        profiles=profiles,
        measurements=measurements,
        color_palette=color_palette,
    )
