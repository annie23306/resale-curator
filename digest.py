"""Self-contained PWA + HTML digest generator and compact terminal summary printer.

Generates:
  - output/index.html     (mobile-first PWA with localStorage Save/Dismiss)
  - output/digest.html    (identical copy for standalone desktop/email links)
  - output/manifest.json  (Web App Manifest for Add to Home Screen)
  - output/sw.js          (minimal offline-capable service worker)
  - output/icon-192.png   (192x192 app icon, pure Python stdlib)
  - output/icon-512.png   (512x512 app icon, pure Python stdlib)
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from html import escape
from pathlib import Path
import json
import struct
import zlib

from ingestors.models import ScoredListing

MARKETPLACE_LABELS = {
    "ebay": "eBay",
    "poshmark": "Poshmark",
    "mercari": "Mercari",
    "depop": "Depop",
    "vinted": "Vinted",
    "gem": "Gem",
    "unknown": "Marketplace",
}


def _score_tier(score: float) -> tuple[str, str]:
    if score >= 80:
        return "tier-high", "Top Match"
    if score >= 62:
        return "tier-mid", "Strong"
    return "tier-low", "Good"


def _format_price_breakdown(item: ScoredListing) -> tuple[str, str]:
    total_str = f"${item.total_price:,.2f}"
    if item.shipping_unknown:
        detail = f"${item.price:,.2f} + shipping TBD"
    elif item.shipping == 0.0:
        detail = f"${item.price:,.2f} · Free shipping"
    else:
        detail = f"${item.price:,.2f} + ${item.shipping:,.2f} ship"
    return total_str, detail


def _png_chunk(chunk_type: bytes, data: bytes) -> bytes:
    crc = zlib.crc32(chunk_type + data) & 0xFFFFFFFF
    return struct.pack(">I", len(data)) + chunk_type + data + struct.pack(">I", crc)


def _generate_app_icon_png(path: Path, size: int) -> None:
    """Create a crisp RGBA PNG app icon using pure Python stdlib (no Pillow needed)."""
    raw_rows = bytearray()
    s = float(size)

    for y in range(size):
        raw_rows.append(0)
        ny = y / s
        for x in range(size):
            nx = x / s
            t = 0.5 * nx + 0.5 * ny
            r = int(22 + (38 - 22) * t)
            g = int(58 + (102 - 58) * t)
            b = int(71 + (119 - 71) * t)
            a = 255

            dist_glow = ((nx - 0.25) ** 2 + (ny - 0.22) ** 2) ** 0.5
            if dist_glow < 0.55:
                boost = (1.0 - dist_glow / 0.55) * 18.0
                r = min(255, int(r + boost))
                g = min(255, int(g + boost * 1.1))
                b = min(255, int(b + boost * 1.15))

            dx = nx - 0.50
            dy = ny - 0.51
            rx = dx * 0.7071 - dy * 0.7071
            ry = dx * 0.7071 + dy * 0.7071

            in_tag_body = abs(rx) <= 0.23 and -0.17 <= ry <= 0.26
            if in_tag_body and ry < -0.05 and (abs(rx) + (-0.05 - ry) > 0.23):
                in_tag_body = False

            if in_tag_body:
                r, g, b = 248, 250, 252
                hx = rx
                hy = ry + 0.105
                if (hx * hx + hy * hy) ** 0.5 <= 0.042:
                    r, g, b = 22, 68, 82
                if 0.01 <= ry <= 0.045 and -0.13 <= rx <= 0.13:
                    r, g, b = 16, 185, 129
                elif 0.095 <= ry <= 0.125 and -0.13 <= rx <= 0.08:
                    r, g, b = 31, 78, 95
                elif 0.165 <= ry <= 0.195 and -0.13 <= rx <= 0.03:
                    r, g, b = 100, 116, 139

            sp_dist = ((nx - 0.76) ** 2 + (ny - 0.24) ** 2) ** 0.5
            if sp_dist <= 0.055:
                r, g, b = 110, 231, 183

            raw_rows.extend((r, g, b, a))

    ihdr = struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw_rows), level=6)
    png_bytes = (
        b"\x89PNG\r\n\x1a\n"
        + _png_chunk(b"IHDR", ihdr)
        + _png_chunk(b"IDAT", idat)
        + _png_chunk(b"IEND", b"")
    )
    path.write_bytes(png_bytes)


def write_pwa_assets(out_dir: Path) -> None:
    """Write manifest.json, sw.js, icon-192.png, and icon-512.png into `out_dir`."""
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest = {
        "name": "Resale Curator",
        "short_name": "Resale Curator",
        "description": "Curated daily resale listings matched to your measurements and Light Summer palette.",
        "start_url": "./index.html",
        "scope": "./",
        "display": "standalone",
        "background_color": "#f4f6f8",
        "theme_color": "#163a47",
        "orientation": "portrait-primary",
        "icons": [
            {
                "src": "icon-192.png",
                "sizes": "192x192",
                "type": "image/png",
                "purpose": "any maskable",
            },
            {
                "src": "icon-512.png",
                "sizes": "512x512",
                "type": "image/png",
                "purpose": "any maskable",
            },
        ],
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )

    sw_js = """/* Resale Curator minimal service worker */
const CACHE_NAME = 'resale-curator-v2';
const APP_SHELL = [
  './',
  './index.html',
  './digest.html',
  './manifest.json',
  './icon-192.png',
  './icon-512.png'
];

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_NAME).then((cache) => cache.addAll(APP_SHELL)).catch(() => {})
  );
  self.skipWaiting();
});

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener('fetch', (event) => {
  if (event.request.method !== 'GET') return;
  const reqUrl = new URL(event.request.url);
  if (reqUrl.origin !== self.location.origin) return;

  event.respondWith(
    fetch(event.request)
      .then((res) => {
        if (res && res.status === 200) {
          const copy = res.clone();
          caches.open(CACHE_NAME).then((cache) => cache.put(event.request, copy));
        }
        return res;
      })
      .catch(() => caches.match(event.request).then((hit) => hit || caches.match('./index.html')))
  );
});
"""
    (out_dir / "sw.js").write_text(sw_js, encoding="utf-8")

    _generate_app_icon_png(out_dir / "icon-192.png", 192)
    _generate_app_icon_png(out_dir / "icon-512.png", 512)


def render_html_digest(
    listings: list[ScoredListing],
    output_path: str | Path,
    stats: dict[str, int] | None = None,
    generate_pwa_files: bool = True,
) -> Path:
    """Write responsive PWA HTML digest to `output_path` and sibling `index.html`."""
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    if generate_pwa_files:
        write_pwa_assets(out.parent)

    stats = stats or {}
    generated_at = datetime.now().strftime("%b %d, %Y · %I:%M %p").replace(" 0", " ")

    profiles = sorted({x.profile for x in listings})
    mp_counts = Counter(x.marketplace for x in listings)
    marketplaces = [mp for mp, _ in mp_counts.most_common()]
    avg_score = round(sum(x.score for x in listings) / len(listings), 1) if listings else 0.0
    top_count = sum(1 for x in listings if x.score >= 80)

    profile_buttons = [
        f'<button class="pill active" data-profile="ALL">All ({len(listings)})</button>'
    ]
    for p in profiles:
        count = sum(1 for x in listings if x.profile == p)
        profile_buttons.append(
            f'<button class="pill" data-profile="{escape(p)}">{escape(p)} ({count})</button>'
        )

    mp_buttons = ['<button class="pill active" data-mp="ALL">All Sites</button>']
    for mp in marketplaces:
        label = MARKETPLACE_LABELS.get(mp, mp.title())
        mp_buttons.append(
            f'<button class="pill" data-mp="{escape(mp)}">{escape(label)} ({mp_counts[mp]})</button>'
        )

    cards_html: list[str] = []
    for item in listings:
        tier_cls, tier_label = _score_tier(item.score)
        mp_key = item.marketplace.lower()
        mp_label = MARKETPLACE_LABELS.get(mp_key, mp_key.title())
        total_str, detail_str = _format_price_breakdown(item)

        reasons_html = "".join(
            f'<span class="reason-pill">{escape(r)}</span>' for r in item.match_reasons[:5]
        )

        # Measurement & Light Summer palette badges
        fit_badges: list[str] = []
        for mtag in item.measurement_tags or []:
            if mtag.lower().startswith("fit verified"):
                fit_badges.append(f'<span class="fit-pill fit-ok">✓ {escape(mtag)}</span>')
            elif mtag.lower().startswith(("check", "verify")):
                fit_badges.append(f'<span class="fit-pill fit-check">{escape(mtag)}</span>')
            else:
                fit_badges.append(f'<span class="fit-pill fit-note">{escape(mtag)}</span>')

        if item.color_badge:
            tone = item.color_badge_tone or "plain"
            fit_badges.append(
                f'<span class="pal-pill pal-{escape(tone)}">{escape(item.color_badge)}</span>'
            )

        fit_row_html = (
            f'<div class="tag-strip">{"".join(fit_badges)}</div>' if fit_badges else ""
        )

        meta_chips: list[str] = []
        if item.size:
            meta_chips.append(f"Size {escape(item.size)}")
        if item.brand:
            meta_chips.append(escape(item.brand))
        if item.color:
            meta_chips.append(escape(item.color.title()))
        if item.condition and item.condition.lower() != "unspecified":
            meta_chips.append(escape(item.condition))
        meta_html = " · ".join(meta_chips) if meta_chips else "Details in listing"

        ship_badge = (
            '<span class="warn-pill">Shipping TBD</span>'
            if item.shipping_unknown
            else ""
        )
        score_int = int(round(item.score))
        bd = item.score_breakdown or {}
        breakdown_title = (
            f"Price: {bd.get('price_headroom', 0)} | "
            f"Brand: {bd.get('brand_match', 0)} | "
            f"Features: {bd.get('material_feature_keywords', 0)} | "
            f"Color: {bd.get('color_match', 0)} | "
            f"Condition: {bd.get('condition', 0)} | "
            f"Fit bonus: {bd.get('fit_bonus', 0)}"
        )
        item_key = f"{item.profile}::{item.canonical_id}"

        cards_html.append(
            f"""
            <article class="card"
                     data-id="{escape(item_key)}"
                     data-profile="{escape(item.profile)}"
                     data-marketplace="{escape(mp_key)}"
                     data-score="{item.score:.1f}"
                     data-price="{item.total_price:.2f}">
              <div class="card-top">
                <div class="badges">
                  <span class="mp-pill mp-{escape(mp_key)}">{escape(mp_label)}</span>
                  <span class="profile-tag">{escape(item.profile)}</span>
                  {ship_badge}
                </div>
                <div class="score-badge {tier_cls}" title="{escape(breakdown_title)}">
                  <strong>{score_int}</strong>
                  <span>{tier_label}</span>
                </div>
              </div>

              <h2 class="card-title">
                <a href="{escape(item.url)}" target="_blank" rel="noopener noreferrer">{escape(item.title)}</a>
              </h2>

              <p class="card-meta">{meta_html}</p>

              {fit_row_html}

              <div class="price-row">
                <div class="price-main">{total_str}</div>
                <div class="price-sub">{escape(detail_str)}</div>
              </div>

              <div class="why-box">
                <div class="why-label">Why this matched</div>
                <div class="reasons">{reasons_html}</div>
              </div>

              <div class="card-actions">
                <button type="button" class="act-btn save-btn" data-action="save">☆ Save</button>
                <button type="button" class="act-btn dismiss-btn" data-action="dismiss">✕ Dismiss</button>
                <a class="cta-link" href="{escape(item.url)}" target="_blank" rel="noopener noreferrer">Open →</a>
              </div>
            </article>
            """
        )

    empty_default_html = (
        '<div class="empty-state" id="emptyState" style="display:none;">'
        '<h3>No listings in this view</h3>'
        '<p>Try switching tabs, clearing filters, or restoring dismissed items.</p>'
        '</div>'
    )
    if not cards_html:
        empty_default_html = (
            '<div class="empty-state" id="emptyState">'
            '<h3>No matching listings yet</h3>'
            '<p>Try widening your price cap, adding alert emails, or lowering <code>min_score_to_show</code> in <code>config.yaml</code>.</p>'
            '</div>'
        )

    mp_summary = " · ".join(
        f"{MARKETPLACE_LABELS.get(k, k.title())}: {v}" for k, v in mp_counts.most_common()
    ) or "None"

    ingested = stats.get("ingested", len(listings))
    deduped = stats.get("duplicates", 0)
    filtered = stats.get("filtered", 0)

    html = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />
  <title>Resale Curator</title>
  <meta name="description" content="Curated daily resale listings matched to your measurements and Light Summer palette." />
  <meta name="theme-color" content="#163a47" />
  <meta name="mobile-web-app-capable" content="yes" />
  <meta name="apple-mobile-web-app-capable" content="yes" />
  <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent" />
  <meta name="apple-mobile-web-app-title" content="Resale Curator" />
  <link rel="manifest" href="manifest.json" />
  <link rel="icon" type="image/png" sizes="192x192" href="icon-192.png" />
  <link rel="apple-touch-icon" sizes="192x192" href="icon-192.png" />
  <style>
    :root {{
      --bg: #f4f6f8;
      --surface: #ffffff;
      --text: #161c24;
      --muted: #586474;
      --border: #e2e7ee;
      --accent: #163a47;
      --accent-mid: #245b6e;
      --accent-soft: #e9f2f5;
      --high-bg: #e6f4ea;
      --high-fg: #14532d;
      --mid-bg: #e8f1fb;
      --mid-fg: #1e40af;
      --low-bg: #f1f5f9;
      --low-fg: #334155;
      --warn-bg: #fef3c7;
      --warn-fg: #92400e;
      --saved-bg: #fef9c3;
      --saved-fg: #854d0e;
      --saved-border: #eab308;
      --radius: 16px;
      --shadow: 0 2px 10px rgba(15, 23, 42, 0.05);
    }}
    * {{ box-sizing: border-box; -webkit-tap-highlight-color: transparent; }}
    body {{
      margin: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Inter, Helvetica, Arial, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.45;
      padding-top: env(safe-area-inset-top);
      padding-bottom: env(safe-area-inset-bottom);
    }}
    .wrap {{
      max-width: 1120px;
      margin: 0 auto;
      padding: 18px 14px 48px;
    }}
    header {{
      background: linear-gradient(135deg, var(--accent) 0%, var(--accent-mid) 100%);
      color: #fff;
      border-radius: 20px;
      padding: 22px 22px 20px;
      box-shadow: 0 8px 24px rgba(22, 58, 71, 0.18);
      margin-bottom: 16px;
    }}
    header .eyebrow {{
      font-size: 11px;
      text-transform: uppercase;
      letter-spacing: 0.09em;
      opacity: 0.82;
      margin-bottom: 4px;
    }}
    header h1 {{
      margin: 0 0 4px;
      font-size: 24px;
      font-weight: 750;
      letter-spacing: -0.02em;
    }}
    header p {{
      margin: 0;
      font-size: 13px;
      opacity: 0.9;
    }}
    .stats-grid {{
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 10px;
      margin-bottom: 16px;
    }}
    .stat {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 11px 12px;
      box-shadow: var(--shadow);
      text-align: center;
    }}
    .stat .val {{
      font-size: 20px;
      font-weight: 750;
      color: var(--accent);
      line-height: 1.15;
    }}
    .stat .lbl {{
      font-size: 11px;
      color: var(--muted);
      margin-top: 2px;
    }}
    .status-tabs {{
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 6px;
      background: #e9eef3;
      padding: 5px;
      border-radius: 14px;
      margin-bottom: 12px;
    }}
    .stab {{
      border: none;
      background: transparent;
      color: var(--muted);
      padding: 10px 8px;
      border-radius: 10px;
      font-size: 13.5px;
      font-weight: 650;
      cursor: pointer;
    }}
    .stab.active {{
      background: var(--surface);
      color: var(--accent);
      box-shadow: 0 1px 4px rgba(15, 23, 42, 0.08);
    }}
    .filter-row {{
      display: flex;
      gap: 8px;
      overflow-x: auto;
      padding-bottom: 6px;
      margin-bottom: 6px;
      scrollbar-width: none;
    }}
    .filter-row::-webkit-scrollbar {{ display: none; }}
    .pill {{
      border: 1px solid var(--border);
      background: var(--surface);
      color: var(--text);
      padding: 8px 14px;
      border-radius: 999px;
      font-size: 13px;
      font-weight: 550;
      white-space: nowrap;
      cursor: pointer;
      flex-shrink: 0;
    }}
    .pill.active {{
      background: var(--accent);
      border-color: var(--accent);
      color: #fff;
    }}
    .search-sort {{
      display: flex;
      gap: 8px;
      margin: 8px 0 16px;
      flex-wrap: wrap;
    }}
    .search-sort input {{
      flex: 1 1 200px;
      min-height: 44px;
      border: 1px solid var(--border);
      background: var(--surface);
      color: var(--text);
      border-radius: 12px;
      padding: 10px 14px;
      font-size: 15px;
    }}
    .search-sort select {{
      min-height: 44px;
      border: 1px solid var(--border);
      background: var(--surface);
      color: var(--text);
      border-radius: 12px;
      padding: 10px 12px;
      font-size: 14px;
      font-weight: 550;
    }}
    .grid {{
      display: grid;
      grid-template-columns: repeat(auto-fill, minmax(310px, 1fr));
      gap: 14px;
    }}
    .card {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: var(--radius);
      padding: 16px;
      display: flex;
      flex-direction: column;
      gap: 10px;
      box-shadow: var(--shadow);
    }}
    .card.is-saved {{
      border-color: var(--saved-border);
      box-shadow: 0 2px 12px rgba(234, 179, 8, 0.14);
    }}
    .card.is-dismissed {{ opacity: 0.72; }}
    .card-top {{
      display: flex;
      justify-content: space-between;
      align-items: flex-start;
      gap: 10px;
    }}
    .badges {{
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      align-items: center;
    }}
    .mp-pill {{
      font-size: 11px;
      font-weight: 700;
      letter-spacing: 0.02em;
      padding: 4px 9px;
      border-radius: 999px;
      color: #fff;
      background: #475569;
    }}
    .mp-ebay {{ background: #0064d2; }}
    .mp-poshmark {{ background: #7f2940; }}
    .mp-mercari {{ background: #5a4fcf; }}
    .mp-depop {{ background: #c5221f; }}
    .mp-vinted {{ background: #09727b; }}
    .mp-gem {{ background: #334155; }}
    .profile-tag {{
      font-size: 11px;
      font-weight: 600;
      padding: 4px 8px;
      border-radius: 999px;
      background: var(--accent-soft);
      color: var(--accent);
    }}
    .warn-pill {{
      font-size: 11px;
      font-weight: 600;
      padding: 4px 8px;
      border-radius: 999px;
      background: var(--warn-bg);
      color: var(--warn-fg);
    }}
    .tag-strip {{
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
    }}
    .fit-pill, .pal-pill {{
      font-size: 11.5px;
      font-weight: 650;
      padding: 4px 9px;
      border-radius: 8px;
      border: 1px solid transparent;
    }}
    .fit-ok {{ background: #dcfce7; color: #166534; border-color: #bbf7d0; }}
    .fit-check {{ background: #f1f5f9; color: #475569; border-color: #cbd5e1; }}
    .fit-note {{ background: #fef3c7; color: #92400e; border-color: #fde68a; }}
    .pal-blue {{ background: #e0f2fe; color: #0c4a6e; border-color: #bae6fd; }}
    .pal-neutral {{ background: #f1f5f9; color: #334155; border-color: #cbd5e1; }}
    .pal-accent {{ background: #f3e8ff; color: #6b21a8; border-color: #e9d5ff; }}
    .pal-caution {{ background: #fef3c7; color: #92400e; border-color: #fcd34d; }}
    .score-badge {{
      min-width: 58px;
      text-align: center;
      padding: 6px 8px;
      border-radius: 10px;
      line-height: 1.1;
      flex-shrink: 0;
    }}
    .score-badge strong {{ display: block; font-size: 18px; }}
    .score-badge span {{ font-size: 10px; font-weight: 700; text-transform: uppercase; letter-spacing: 0.04em; }}
    .tier-high {{ background: var(--high-bg); color: var(--high-fg); }}
    .tier-mid {{ background: var(--mid-bg); color: var(--mid-fg); }}
    .tier-low {{ background: var(--low-bg); color: var(--low-fg); }}
    .card-title {{
      margin: 2px 0 0;
      font-size: 16px;
      font-weight: 680;
      line-height: 1.32;
    }}
    .card-title a {{ color: var(--text); text-decoration: none; }}
    .card-title a:hover {{ color: var(--accent); text-decoration: underline; }}
    .card-meta {{
      margin: 0;
      font-size: 13px;
      color: var(--muted);
    }}
    .price-row {{
      display: flex;
      align-items: baseline;
      gap: 10px;
      padding: 9px 12px;
      background: #f8fafc;
      border: 1px solid #edf0f5;
      border-radius: 10px;
    }}
    .price-main {{
      font-size: 20px;
      font-weight: 760;
      color: var(--text);
    }}
    .price-sub {{
      font-size: 12.5px;
      color: var(--muted);
    }}
    .why-box {{
      display: flex;
      flex-direction: column;
      gap: 6px;
      flex-grow: 1;
    }}
    .why-label {{
      font-size: 11px;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      color: var(--muted);
    }}
    .reasons {{
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
    }}
    .reason-pill {{
      font-size: 12px;
      padding: 4px 8px;
      border-radius: 7px;
      background: #f1f5f9;
      color: #243040;
    }}
    .card-actions {{
      display: grid;
      grid-template-columns: 1fr 1fr 1fr;
      gap: 8px;
      padding-top: 10px;
      border-top: 1px solid var(--border);
    }}
    .act-btn, .cta-link {{
      min-height: 40px;
      border-radius: 10px;
      font-size: 13px;
      font-weight: 650;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      text-decoration: none;
      cursor: pointer;
    }}
    .act-btn {{
      border: 1px solid var(--border);
      background: #f8fafc;
      color: var(--text);
    }}
    .save-btn.active {{
      background: var(--saved-bg);
      border-color: var(--saved-border);
      color: var(--saved-fg);
    }}
    .cta-link {{
      background: var(--accent);
      color: #fff;
      border: 1px solid var(--accent);
    }}
    .empty-state {{
      grid-column: 1 / -1;
      text-align: center;
      padding: 36px 20px;
      background: var(--surface);
      border: 1px dashed var(--border);
      border-radius: var(--radius);
      color: var(--muted);
    }}
    footer {{
      margin-top: 26px;
      text-align: center;
      font-size: 12px;
      color: var(--muted);
    }}
    footer .reset-link {{
      background: none;
      border: none;
      color: var(--accent);
      font-weight: 600;
      text-decoration: underline;
      cursor: pointer;
      font-size: 12px;
      padding: 0;
    }}
    @media (min-width: 720px) {{
      .wrap {{ padding: 26px 20px 56px; }}
      header {{ padding: 28px 30px; }}
      header h1 {{ font-size: 28px; }}
      .stats-grid {{ grid-template-columns: repeat(6, 1fr); }}
      .card:hover {{ transform: translateY(-2px); box-shadow: 0 8px 20px rgba(15, 23, 42, 0.08); }}
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <div class="eyebrow">Resale Curator · Light Summer &amp; Fit-Matched</div>
      <h1>Curated Saved-Search Picks</h1>
      <p>Updated {escape(generated_at)} · {escape(mp_summary)}</p>
    </header>

    <section class="stats-grid">
      <div class="stat"><div class="val" id="statShown">{len(listings)}</div><div class="lbl">Matches</div></div>
      <div class="stat"><div class="val">{top_count}</div><div class="lbl">Top (80+)</div></div>
      <div class="stat"><div class="val">{avg_score:.1f}</div><div class="lbl">Avg score</div></div>
      <div class="stat"><div class="val">{ingested}</div><div class="lbl">Ingested</div></div>
      <div class="stat"><div class="val">{deduped}</div><div class="lbl">Dupes skipped</div></div>
      <div class="stat"><div class="val">{filtered}</div><div class="lbl">Filtered</div></div>
    </section>

    <div class="status-tabs" id="statusTabs" role="tablist">
      <button type="button" class="stab active" data-status="active">Active (<span id="cntActive">{len(listings)}</span>)</button>
      <button type="button" class="stab" data-status="saved">Saved (<span id="cntSaved">0</span>)</button>
      <button type="button" class="stab" data-status="dismissed">Dismissed (<span id="cntDismissed">0</span>)</button>
    </div>

    <div class="filter-row" id="profileTabs" aria-label="Filter by profile">
      {"".join(profile_buttons)}
    </div>

    <div class="filter-row" id="mpTabs" aria-label="Filter by marketplace">
      {"".join(mp_buttons)}
    </div>

    <div class="search-sort">
      <input id="searchBox" type="search" placeholder="Search brand, color, p2p, inseam…" />
      <select id="sortSelect" aria-label="Sort listings">
        <option value="score-desc">Highest Score</option>
        <option value="price-asc">Lowest Price</option>
        <option value="price-desc">Highest Price</option>
      </select>
    </div>

    <main class="grid" id="cardGrid">
      {"".join(cards_html)}
      {empty_default_html}
    </main>

    <footer>
      Saved &amp; dismissed choices stay on this device via browser storage ·
      <button type="button" class="reset-link" id="resetLocalBtn">Reset saved/dismissed</button>
    </footer>
  </div>

  <script>
    (function () {{
      const STORE_KEY = 'resale_curator_states_v1';
      let itemStates = {{}};
      try {{
        itemStates = JSON.parse(localStorage.getItem(STORE_KEY) || '{{}}') || {{}};
      }} catch (e) {{
        itemStates = {{}};
      }}

      function persist() {{
        try {{
          localStorage.setItem(STORE_KEY, JSON.stringify(itemStates));
        }} catch (e) {{}}
      }}

      const statusTabs = Array.from(document.querySelectorAll('.stab'));
      const profilePills = Array.from(document.querySelectorAll('#profileTabs .pill'));
      const mpPills = Array.from(document.querySelectorAll('#mpTabs .pill'));
      const searchBox = document.getElementById('searchBox');
      const sortSelect = document.getElementById('sortSelect');
      const grid = document.getElementById('cardGrid');
      const cards = Array.from(document.querySelectorAll('.card'));
      const emptyState = document.getElementById('emptyState');

      let activeStatus = 'active';
      let activeProfile = 'ALL';
      let activeMp = 'ALL';

      function getState(id) {{
        return itemStates[id] || 'new';
      }}

      function syncCardUI() {{
        let cntActive = 0, cntSaved = 0, cntDismissed = 0;
        cards.forEach(card => {{
          const st = getState(card.dataset.id);
          const saveBtn = card.querySelector('.save-btn');
          const dismissBtn = card.querySelector('.dismiss-btn');
          card.classList.toggle('is-saved', st === 'saved');
          card.classList.toggle('is-dismissed', st === 'dismissed');

          if (st === 'saved') {{
            cntSaved++;
            cntActive++;
            saveBtn.classList.add('active');
            saveBtn.textContent = '★ Saved';
            dismissBtn.textContent = '✕ Dismiss';
          }} else if (st === 'dismissed') {{
            cntDismissed++;
            saveBtn.classList.remove('active');
            saveBtn.textContent = '☆ Save';
            dismissBtn.textContent = '↺ Restore';
          }} else {{
            cntActive++;
            saveBtn.classList.remove('active');
            saveBtn.textContent = '☆ Save';
            dismissBtn.textContent = '✕ Dismiss';
          }}
        }});

        document.getElementById('cntActive').textContent = cntActive;
        document.getElementById('cntSaved').textContent = cntSaved;
        document.getElementById('cntDismissed').textContent = cntDismissed;
      }}

      function applyFilters() {{
        const q = (searchBox.value || '').trim().toLowerCase();
        const mode = sortSelect.value;

        const sorted = [...cards].sort((a, b) => {{
          if (mode === 'price-asc') return parseFloat(a.dataset.price) - parseFloat(b.dataset.price);
          if (mode === 'price-desc') return parseFloat(b.dataset.price) - parseFloat(a.dataset.price);
          return parseFloat(b.dataset.score) - parseFloat(a.dataset.score);
        }});

        let visibleCount = 0;
        sorted.forEach(card => {{
          const st = getState(card.dataset.id);
          const matchStatus =
            (activeStatus === 'active' && st !== 'dismissed') ||
            (activeStatus === 'saved' && st === 'saved') ||
            (activeStatus === 'dismissed' && st === 'dismissed');
          const matchProfile = activeProfile === 'ALL' || card.dataset.profile === activeProfile;
          const matchMp = activeMp === 'ALL' || card.dataset.marketplace === activeMp;
          const matchText = !q || card.innerText.toLowerCase().includes(q);
          const show = matchStatus && matchProfile && matchMp && matchText;
          card.style.display = show ? '' : 'none';
          if (show) visibleCount++;
          grid.appendChild(card);
        }});
        if (emptyState) {{
          emptyState.style.display = visibleCount === 0 ? '' : 'none';
          grid.appendChild(emptyState);
        }}
        document.getElementById('statShown').textContent = visibleCount;
      }}

      cards.forEach(card => {{
        const id = card.dataset.id;
        card.querySelector('.save-btn').addEventListener('click', () => {{
          const cur = getState(id);
          itemStates[id] = cur === 'saved' ? 'new' : 'saved';
          persist();
          syncCardUI();
          applyFilters();
        }});
        card.querySelector('.dismiss-btn').addEventListener('click', () => {{
          const cur = getState(id);
          itemStates[id] = cur === 'dismissed' ? 'new' : 'dismissed';
          persist();
          syncCardUI();
          applyFilters();
        }});
      }});

      statusTabs.forEach(btn => btn.addEventListener('click', () => {{
        statusTabs.forEach(t => t.classList.remove('active'));
        btn.classList.add('active');
        activeStatus = btn.dataset.status;
        applyFilters();
      }}));

      profilePills.forEach(btn => btn.addEventListener('click', () => {{
        profilePills.forEach(t => t.classList.remove('active'));
        btn.classList.add('active');
        activeProfile = btn.dataset.profile;
        applyFilters();
      }}));

      mpPills.forEach(btn => btn.addEventListener('click', () => {{
        mpPills.forEach(t => t.classList.remove('active'));
        btn.classList.add('active');
        activeMp = btn.dataset.mp;
        applyFilters();
      }}));

      searchBox.addEventListener('input', applyFilters);
      sortSelect.addEventListener('change', applyFilters);

      document.getElementById('resetLocalBtn').addEventListener('click', () => {{
        itemStates = {{}};
        persist();
        syncCardUI();
        applyFilters();
      }});

      syncCardUI();
      applyFilters();

      if ('serviceWorker' in navigator && window.location.protocol.startsWith('http')) {{
        navigator.serviceWorker.register('./sw.js').catch(() => {{}});
      }}
    }})();
  </script>
</body>
</html>
"""
    out.write_text(html, encoding="utf-8")

    index_path = out.parent / "index.html"
    if index_path.resolve() != out.resolve():
        index_path.write_text(html, encoding="utf-8")

    return out


def print_terminal_summary(
    listings: list[ScoredListing],
    stats: dict[str, int],
    digest_path: Path,
) -> None:
    """Print a compact summary table to stdout."""
    print("\n=== Resale Listing Curator Summary ===")
    print(
        f"Ingested: {stats.get('ingested', 0)} | "
        f"New saved: {stats.get('inserted', 0)} | "
        f"Duplicates skipped: {stats.get('duplicates', 0)} | "
        f"Filtered out: {stats.get('filtered', 0)}"
    )
    print(f"Digest & PWA written to: {digest_path.parent}\n")

    if not listings:
        print("No matching listings found.")
        return

    print(f"{'SCORE':>5}  {'TOTAL':>8}  {'MARKET':<9}  {'PROFILE':<23}  TITLE")
    print("-" * 96)
    for item in listings[:15]:
        ship_flag = "*" if item.shipping_unknown else " "
        title = item.title[:38] + ("…" if len(item.title) > 38 else "")
        prof = item.profile[:22] + ("…" if len(item.profile) > 22 else "")
        print(
            f"{item.score:5.1f}  ${item.total_price:6.2f}{ship_flag}  "
            f"{item.marketplace:<9}  {prof:<23}  {title}"
        )
    if any(x.shipping_unknown for x in listings[:15]):
        print("\n* Shipping cost missing in alert email — verify on listing page.")
