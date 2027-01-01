"""Saved-search email alert parser for eBay, Vinted, Gem, Poshmark, Depop, and Mercari.

Handles:
  - Real eBay saved-search digests (from ebay@ebay.com, HTML & plain-text/Markdown)
  - Vinted price-drop emails (<Title>, Size <size> is now $<price>)
  - Vinted new-offer emails (New offer for <Title>)
  - Gem saved-search digests (from alerts@gem.app, https://gem.app/search?...)
  - Structured HTML card & plain-text alerts for Poshmark, Mercari, Depop, Vinted

Uses only Python stdlib (`email`, `mailbox`, `html.parser`, `re`, `urllib.parse`).
"""

from __future__ import annotations

from email import policy
from email.message import Message
from email.parser import BytesParser
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote
import html as html_lib
import mailbox
import re

from .models import RawListing

MARKETPLACE_SIGNATURES: dict[str, tuple[str, ...]] = {
    "ebay": ("ebay.com", "ebay@ebay.com", "ebay saved search", "ebay alert", "notifications@ebay"),
    "poshmark": ("poshmark.com", "poshmark", "new listings matching"),
    "mercari": ("mercari.com", "mercari", "saved search alert"),
    "depop": ("depop.com", "depop"),
    "vinted": ("vinted.com", "vinted.co.uk", "no-reply@vinted", "vinted"),
    "gem": ("gem.app", "alerts@gem.app"),
}

PRICE_RE = re.compile(r"\$\s*([0-9]{1,4}(?:,[0-9]{3})*(?:\.[0-9]{1,2})?)")
SHIPPING_FREE_RE = re.compile(r"\bfree\s+shipping\b", re.IGNORECASE)
SHIPPING_VAL_RE = re.compile(
    r"(?:\+\s*\$|\bshipping[:\s]*\$|\bship[:\s]*\$)\s*([0-9]{1,3}(?:\.[0-9]{1,2})?)",
    re.IGNORECASE,
)
SIZE_RE = re.compile(
    r"(?:\bsize[:\s]+)([A-Za-z0-9/+\- ]{1,16})", re.IGNORECASE
)
BRAND_RE = re.compile(r"(?:\bbrand[:\s]+)([^|\n•;]+)", re.IGNORECASE)
COLOR_RE = re.compile(r"(?:\bcolor[:\s]+)([^|\n•;]+)", re.IGNORECASE)
CONDITION_RE = re.compile(r"(?:\bcondition[:\s]+)([^|\n•;]+)", re.IGNORECASE)
PROFILE_TAG_RE = re.compile(r"\[(?:profile|search):\s*([^\]]+)\]", re.IGNORECASE)

# Vinted subject patterns
VINTED_PRICE_DROP_RE = re.compile(
    r"^(?P<title>.+?),\s*Size\s+(?P<size>[^,]+?)\s+is\s+now\s+\$(?P<price>[0-9]+(?:\.[0-9]{1,2})?)",
    re.IGNORECASE,
)
VINTED_NEW_OFFER_RE = re.compile(
    r"^New\s+offer\s+for\s+(?P<title>.+?)\s*$",
    re.IGNORECASE,
)

EBAY_ITEM_URL_RE = re.compile(
    r"https?://(?:www\.)?ebay\.com/itm/(?:[^/\s\"'<>?)]+/)?(\d{9,15})(?:[^\s\"'<>)]*)?",
    re.IGNORECASE,
)
EBAY_ENCODED_ITM_RE = re.compile(
    r"ebay\.com(?:%2F|/)itm(?:%2F|/)(?:[^/\s\"'<>?)]+(?:%2F|/))?(\d{9,15})",
    re.IGNORECASE,
)
LISTING_URL_PATTERNS = re.compile(
    r"https?://(?:www\.)?(?:"
    r"ebay\.com/itm/[^\s\"'<>)]+"
    r"|poshmark\.com/listing/[^\s\"'<>)]+"
    r"|mercari\.com/us/item/[^\s\"'<>)]+"
    r"|depop\.com/products/[^\s\"'<>)]+"
    r"|vinted\.(?:com|co\.uk)/items/[^\s\"'<>)]+"
    r"|gem\.app/search\?[^\s\"'<>)]+"
    r")",
    re.IGNORECASE,
)

SPONSORED_CUTOFF_RE = re.compile(
    r"(?:you might also like|recommended for you|similar sponsored items)",
    re.IGNORECASE,
)


class _AnchorCardParser(HTMLParser):
    """Lightweight HTML extractor that collects structured listing blocks/links."""

    def __init__(self) -> None:
        super().__init__()
        self.cards: list[dict[str, str]] = []
        self._in_card = False
        self._card_depth = 0
        self._cur_text: list[str] = []
        self._cur_href = ""
        self._cur_img = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        cls = attr_map.get("class", "").lower()

        if tag in ("div", "article", "tr", "section") and (
            "listing" in cls or "item-card" in cls or attr_map.get("data-listing") == "true"
        ):
            self._in_card = True
            self._card_depth = 1
            self._cur_text = []
            self._cur_href = ""
            self._cur_img = ""
            return

        if self._in_card:
            if tag in ("div", "article", "tr", "section"):
                self._card_depth += 1
            if tag == "a" and not self._cur_href and attr_map.get("href"):
                self._cur_href = attr_map["href"]
            if tag == "img" and not self._cur_img and attr_map.get("src"):
                self._cur_img = attr_map["src"]

    def handle_data(self, data: str) -> None:
        if self._in_card:
            text = " ".join(data.split())
            if text:
                self._cur_text.append(text)

    def handle_endtag(self, tag: str) -> None:
        if self._in_card and tag in ("div", "article", "tr", "section"):
            self._card_depth -= 1
            if self._card_depth <= 0:
                if self._cur_href:
                    self.cards.append(
                        {
                            "url": self._cur_href,
                            "text": " | ".join(self._cur_text),
                            "image_url": self._cur_img,
                        }
                    )
                self._in_card = False
                self._card_depth = 0


def detect_marketplace(sender: str, subject: str, body: str, url: str = "") -> str:
    """Identify marketplace from sender, subject, URL, or body keywords."""
    url_lower = url.lower()
    for mp in ("ebay", "poshmark", "mercari", "depop", "vinted", "gem"):
        if mp == "gem" and "gem.app" in url_lower:
            return "gem"
        if mp != "gem" and f"{mp}." in url_lower:
            return mp

    haystack = f"{sender}\n{subject}\n{body[:1500]}".lower()
    for mp, sigs in MARKETPLACE_SIGNATURES.items():
        if any(sig in haystack for sig in sigs):
            return mp
    return "unknown"


def _parse_money(raw: str | None) -> float | None:
    if not raw:
        return None
    try:
        return round(float(raw.replace(",", "").strip()), 2)
    except ValueError:
        return None


def _extract_field(pattern: re.Pattern[str], text: str) -> str:
    match = pattern.search(text)
    if not match:
        return ""
    value = match.group(1).strip(" .|•;,-")
    return re.sub(r"\s+", " ", value)


def _extract_shipping(text: str) -> float | None:
    if SHIPPING_FREE_RE.search(text):
        return 0.0
    m = SHIPPING_VAL_RE.search(text)
    if m:
        return _parse_money(m.group(1))
    return None


def _extract_profile_hint(subject: str, body: str) -> str:
    for source in (subject, body[:500]):
        m = PROFILE_TAG_RE.search(source)
        if m:
            return m.group(1).strip()
    return ""


def _trim_sponsored(text: str) -> str:
    """Drop 'You might also like' sponsored section if present."""
    m = SPONSORED_CUTOFF_RE.search(text)
    if m:
        return text[: m.start()]
    return text


def _clean_html_text(fragment: str) -> str:
    text = re.sub(r"<[^>]+>", " ", fragment)
    text = html_lib.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _parse_vinted_price_drop(
    subject: str,
    plain_body: str,
    html_body: str,
    profile_hint: str,
    source: str,
) -> list[RawListing]:
    """Parse Vinted price-drop emails whose key fields live in the Subject line."""
    m = VINTED_PRICE_DROP_RE.search(subject.strip())
    if not m:
        return []
    title = m.group("title").strip()
    size = m.group("size").strip()
    price = _parse_money(m.group("price"))
    if not price or price <= 0:
        return []

    combined = f"{plain_body}\n{html_body}"
    url_m = re.search(
        r"https?://(?:www\.)?vinted\.(?:com|co\.uk)/items/[^\s\"'<>)]+",
        combined,
        re.IGNORECASE,
    )
    fallback_q = re.sub(r"\s+", "+", title)
    url = (
        url_m.group(0).rstrip(".,);")
        if url_m
        else f"https://www.vinted.com/catalog?search_text={fallback_q}"
    )
    shipping = _extract_shipping(combined)
    return [
        RawListing(
            marketplace="vinted",
            title=title,
            url=url,
            price=price,
            shipping=shipping,
            size=size,
            description=subject,
            profile_hint=profile_hint,
            source=source,
        )
    ]


def _parse_vinted_new_offer(
    subject: str,
    plain_body: str,
    html_body: str,
    profile_hint: str,
    source: str,
) -> list[RawListing]:
    """Parse Vinted 'New offer for <Title>' emails where the offer price is in the body."""
    m = VINTED_NEW_OFFER_RE.search(subject.strip())
    if not m:
        return []
    title = m.group("title").strip()
    body_text = plain_body if plain_body.strip() else _clean_html_text(html_body)

    price = None
    for pm in PRICE_RE.finditer(body_text):
        prefix = body_text[max(0, pm.start() - 18) : pm.start()].lower()
        if "ship" in prefix or prefix.rstrip().endswith("+"):
            continue
        price = _parse_money(pm.group(1))
        if price and price > 0:
            break
    if not price or price <= 0:
        return []

    combined = f"{plain_body}\n{html_body}"
    url_m = re.search(
        r"https?://(?:www\.)?vinted\.(?:com|co\.uk)/items/[^\s\"'<>)]+",
        combined,
        re.IGNORECASE,
    )
    fallback_q = re.sub(r"\s+", "+", title)
    url = (
        url_m.group(0).rstrip(".,);")
        if url_m
        else f"https://www.vinted.com/catalog?search_text={fallback_q}"
    )
    return [
        RawListing(
            marketplace="vinted",
            title=title,
            url=url,
            price=price,
            shipping=_extract_shipping(body_text),
            size=_extract_field(SIZE_RE, body_text),
            description=f"{subject} | {body_text[:280]}",
            profile_hint=profile_hint,
            source=source,
        )
    ]


def _parse_real_ebay_digest(
    plain_body: str,
    html_body: str,
    profile_hint: str,
    source: str,
) -> list[RawListing]:
    """Parse real eBay saved-search digests (Markdown `### Title` or HTML anchors + `$price`)."""
    seen_ids: set[str] = set()
    listings: list[RawListing] = []

    # A. Plain-text / Markdown style (`### Title` followed by ebay.com/itm/<id> and $price)
    if plain_body:
        trimmed = _trim_sponsored(plain_body)
        lines = trimmed.splitlines()
        cur_title = ""
        for idx, raw_line in enumerate(lines):
            line = raw_line.strip()
            if line.startswith("#"):
                cand = line.lstrip("#").strip()
                if len(cand) >= 4:
                    cur_title = cand
                continue

            url_m = EBAY_ITEM_URL_RE.search(line) or EBAY_ENCODED_ITM_RE.search(line)
            if not url_m:
                continue
            item_id = url_m.group(1)
            if item_id in seen_ids:
                continue

            window_start = max(0, idx - 2)
            window_end = min(len(lines), idx + 5)
            window_text = " | ".join(l.strip() for l in lines[window_start:window_end] if l.strip())

            price = None
            joined_after = " ".join(lines[idx:window_end])
            for pm in PRICE_RE.finditer(joined_after):
                prefix = joined_after[max(0, pm.start() - 15) : pm.start()].lower()
                if "ship" in prefix or prefix.rstrip().endswith("+"):
                    continue
                price = _parse_money(pm.group(1))
                break
            if price is None or price <= 0:
                continue

            title = cur_title
            if not title:
                for back in range(idx - 1, max(-1, idx - 3), -1):
                    cand = lines[back].strip(" #-*|")
                    if cand and not cand.startswith("http") and len(cand) >= 6:
                        title = cand
                        break
            if not title:
                continue

            seen_ids.add(item_id)
            canonical_url = f"https://www.ebay.com/itm/{item_id}"
            listings.append(
                RawListing(
                    marketplace="ebay",
                    title=title,
                    url=canonical_url,
                    price=price,
                    shipping=_extract_shipping(window_text),
                    size=_extract_field(SIZE_RE, window_text),
                    brand=_extract_field(BRAND_RE, window_text),
                    color=_extract_field(COLOR_RE, window_text),
                    condition=_extract_field(CONDITION_RE, window_text),
                    description=window_text,
                    profile_hint=profile_hint,
                    source=source,
                )
            )
            cur_title = ""

    # B. HTML anchor fallback (also handles image-wrapped anchors via img alt & redirect URLs)
    if not listings and html_body:
        trimmed_html = html_lib.unescape(_trim_sponsored(html_body))
        anchor_re = re.compile(
            r'<a\s+[^>]*href=["\']([^"\']*(?:ebay\.com(?:/|%2F)itm(?:/|%2F))[^"\']*)["\'][^>]*>(.*?)</a>',
            re.IGNORECASE | re.DOTALL,
        )
        for m in anchor_re.finditer(trimmed_html):
            href = unquote(m.group(1))
            id_m = EBAY_ENCODED_ITM_RE.search(href) or EBAY_ITEM_URL_RE.search(href)
            if not id_m:
                continue
            item_id = id_m.group(1)
            if item_id in seen_ids:
                continue

            inner = m.group(2)
            anchor_text = _clean_html_text(inner)
            if len(anchor_text) < 6:
                alt_m = re.search(r'alt=["\']([^"\']{6,})["\']', inner, re.IGNORECASE)
                if alt_m:
                    anchor_text = html_lib.unescape(alt_m.group(1)).strip()

            if len(anchor_text) < 6 or anchor_text.lower() in ("view item", "shop now", "buy it now"):
                continue

            after_html = trimmed_html[m.end() : min(len(trimmed_html), m.end() + 700)]
            after_text = _clean_html_text(after_html)
            price = None
            for pm in PRICE_RE.finditer(after_text):
                prefix = after_text[max(0, pm.start() - 15) : pm.start()].lower()
                if "ship" in prefix or prefix.rstrip().endswith("+"):
                    continue
                price = _parse_money(pm.group(1))
                break
            if price is None or price <= 0:
                continue

            seen_ids.add(item_id)
            canonical_url = f"https://www.ebay.com/itm/{item_id}"
            listings.append(
                RawListing(
                    marketplace="ebay",
                    title=anchor_text,
                    url=canonical_url,
                    price=price,
                    shipping=_extract_shipping(after_text),
                    size=_extract_field(SIZE_RE, after_text),
                    brand=_extract_field(BRAND_RE, after_text),
                    color=_extract_field(COLOR_RE, after_text),
                    condition=_extract_field(CONDITION_RE, after_text),
                    description=f"{anchor_text} | {after_text}",
                    profile_hint=profile_hint,
                    source=source,
                )
            )

    return listings


def _parse_gem_digest(
    plain_body: str,
    html_body: str,
    profile_hint: str,
    source: str,
) -> list[RawListing]:
    """Parse Gem saved-search digest emails (alerts@gem.app)."""
    text = f"{plain_body}\n{_clean_html_text(html_body)}"
    listings: list[RawListing] = []
    seen_urls: set[str] = set()

    for m in re.finditer(r"https?://(?:www\.)?gem\.app/search\?[^\s\"'<>)]+", text, re.IGNORECASE):
        url = m.group(0).rstrip(".,);")
        if url in seen_urls:
            continue
        seen_urls.add(url)
        ws = max(0, m.start() - 160)
        we = min(len(text), m.end() + 140)
        snippet = text[ws:we]
        pm = PRICE_RE.search(snippet)
        price = _parse_money(pm.group(1)) if pm else None
        if price is None or price <= 0:
            continue
        qm = re.search(r"[?&]q=([^&]+)", url)
        title = (
            qm.group(1).replace("+", " ").replace("%20", " ").title()
            if qm
            else "Gem Saved Search Match"
        )
        listings.append(
            RawListing(
                marketplace="gem",
                title=title,
                url=url,
                price=price,
                shipping=_extract_shipping(snippet),
                size=_extract_field(SIZE_RE, snippet),
                description=snippet,
                profile_hint=profile_hint,
                source=source,
            )
        )
    return listings


def _parse_card_to_listing(
    text: str,
    url: str,
    default_marketplace: str,
    profile_hint: str,
    source: str,
    image_url: str = "",
) -> RawListing | None:
    mp = detect_marketplace("", "", text, url)
    if mp == "unknown":
        mp = default_marketplace

    price_match = None
    for m in PRICE_RE.finditer(text):
        prefix = text[max(0, m.start() - 18) : m.start()].lower()
        if "ship" in prefix or prefix.rstrip().endswith("+"):
            continue
        price_match = m
        break
    if not price_match:
        return None

    price = _parse_money(price_match.group(1))
    if price is None or price <= 0:
        return None

    shipping = _extract_shipping(text)
    size = _extract_field(SIZE_RE, text)
    brand = _extract_field(BRAND_RE, text)
    color = _extract_field(COLOR_RE, text)
    condition = _extract_field(CONDITION_RE, text)

    parts = [p.strip() for p in re.split(r"\||\n|•", text) if p.strip()]
    title = ""
    for part in parts:
        lower = part.lower()
        if lower.startswith(("size:", "brand:", "color:", "condition:", "shipping:", "price:")):
            continue
        if PRICE_RE.fullmatch(part.strip()):
            continue
        if len(part) >= 6:
            title = part
            break
    if not title:
        title = text[:100].strip()

    return RawListing(
        marketplace=mp,
        title=title,
        url=url.strip(),
        price=price,
        shipping=shipping,
        size=size,
        color=color,
        condition=condition,
        brand=brand,
        description=text,
        image_url=image_url,
        profile_hint=profile_hint,
        source=source,
    )


def _extract_body_parts(msg: Message) -> tuple[str, str]:
    plain_parts: list[str] = []
    html_parts: list[str] = []

    if msg.is_multipart():
        for part in msg.walk():
            ctype = part.get_content_type()
            disp = str(part.get("Content-Disposition", "")).lower()
            if "attachment" in disp:
                continue
            payload = part.get_payload(decode=True)
            if payload is None:
                continue
            charset = part.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if ctype == "text/plain":
                plain_parts.append(decoded)
            elif ctype == "text/html":
                html_parts.append(decoded)
    else:
        payload = msg.get_payload(decode=True)
        if payload is None:
            raw = msg.get_payload()
            decoded = raw if isinstance(raw, str) else ""
        else:
            charset = msg.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
        if msg.get_content_type() == "text/html":
            html_parts.append(decoded)
        else:
            plain_parts.append(decoded)

    return "\n".join(plain_parts), "\n".join(html_parts)


def _parse_plain_text_blocks(
    plain_text: str,
    default_marketplace: str,
    profile_hint: str,
    source: str,
) -> list[RawListing]:
    listings: list[RawListing] = []
    blocks = re.split(r"(?:\r?\n\s*){2,}|-{3,}", plain_text)
    for block in blocks:
        url_match = LISTING_URL_PATTERNS.search(block)
        if not url_match:
            continue
        url = url_match.group(0).rstrip(".,);")
        cleaned_block = block.replace(url, "").strip()
        item = _parse_card_to_listing(
            cleaned_block,
            url,
            default_marketplace=default_marketplace,
            profile_hint=profile_hint,
            source=source,
        )
        if item:
            listings.append(item)
    return listings


def parse_email_message(msg: Message, source_label: str = "email") -> list[RawListing]:
    """Extract normalized RawListing records from a single parsed email Message."""
    subject = str(msg.get("Subject", ""))
    sender = str(msg.get("From", ""))
    plain_body, html_body = _extract_body_parts(msg)
    combined_for_detect = plain_body or html_body
    default_mp = detect_marketplace(sender, subject, combined_for_detect)
    profile_hint = _extract_profile_hint(subject, combined_for_detect)

    # 1. Vinted price-drop and "New offer for <Title>" emails
    if default_mp == "vinted" or "is now $" in subject.lower() or "new offer for " in subject.lower():
        vinted_drops = _parse_vinted_price_drop(subject, plain_body, html_body, profile_hint, source_label)
        if vinted_drops:
            return vinted_drops
        vinted_offers = _parse_vinted_new_offer(subject, plain_body, html_body, profile_hint, source_label)
        if vinted_offers:
            return vinted_offers

    # 2. Structured HTML card parsing
    results: list[RawListing] = []
    if html_body:
        parser = _AnchorCardParser()
        parser.feed(html_body)
        for card in parser.cards:
            item = _parse_card_to_listing(
                card["text"],
                card["url"],
                default_marketplace=default_mp,
                profile_hint=profile_hint,
                source=source_label,
                image_url=card.get("image_url", ""),
            )
            if item:
                results.append(item)
    if results:
        return results

    # 3. Real eBay saved-search digest parser (Markdown `### Title`, HTML anchors, redirect URLs)
    if default_mp == "ebay" or "ebay.com/itm/" in (plain_body + html_body).lower() or "ebay.com%2fitm%2f" in html_body.lower():
        ebay_items = _parse_real_ebay_digest(plain_body, html_body, profile_hint, source_label)
        if ebay_items:
            return ebay_items

    # 4. Gem saved-search digest parser
    if default_mp == "gem":
        gem_items = _parse_gem_digest(plain_body, html_body, profile_hint, source_label)
        if gem_items:
            return gem_items

    # 5. Plain-text block parser
    if plain_body:
        results = _parse_plain_text_blocks(
            plain_body,
            default_marketplace=default_mp,
            profile_hint=profile_hint,
            source=source_label,
        )

    # 6. Last-resort HTML URL scan
    if not results and html_body:
        for m in LISTING_URL_PATTERNS.finditer(html_body):
            url = m.group(0).rstrip(".,);")
            window_start = max(0, m.start() - 300)
            window_end = min(len(html_body), m.end() + 200)
            snippet = re.sub(r"<[^>]+>", " | ", html_body[window_start:window_end])
            snippet = re.sub(r"\s+", " ", snippet)
            item = _parse_card_to_listing(
                snippet,
                url,
                default_marketplace=default_mp,
                profile_hint=profile_hint,
                source=source_label,
            )
            if item:
                results.append(item)

    return results


def parse_eml_file(path: str | Path) -> list[RawListing]:
    eml_path = Path(path)
    with eml_path.open("rb") as fh:
        msg = BytesParser(policy=policy.default).parse(fh)
    return parse_email_message(msg, source_label=f"eml:{eml_path.name}")


def parse_eml_directory(directory: str | Path) -> list[RawListing]:
    dir_path = Path(directory)
    if not dir_path.exists():
        return []
    listings: list[RawListing] = []
    for eml_file in sorted(dir_path.glob("*.eml")):
        listings.extend(parse_eml_file(eml_file))
    for mbox_file in sorted(dir_path.glob("*.mbox")):
        listings.extend(parse_mbox_file(mbox_file))
    return listings


def parse_mbox_file(path: str | Path) -> list[RawListing]:
    mbox_path = Path(path)
    listings: list[RawListing] = []
    mbox = mailbox.mbox(str(mbox_path))
    for idx, msg in enumerate(mbox):
        listings.extend(parse_email_message(msg, source_label=f"mbox:{mbox_path.name}#{idx}"))
    return listings
