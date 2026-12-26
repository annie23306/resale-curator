"""Saved-search email alert parser for Vinted, Poshmark, Depop, eBay, and Mercari.

Uses only Python stdlib (`email`, `mailbox`, `html.parser`, `re`) so it works
out of the box with zero external dependencies.
"""

from __future__ import annotations

from email import policy
from email.message import Message
from email.parser import BytesParser
from html.parser import HTMLParser
from pathlib import Path
import mailbox
import re

from .models import RawListing

MARKETPLACE_SIGNATURES: dict[str, tuple[str, ...]] = {
    "ebay": ("ebay.com", "ebay saved search", "ebay alert", "notifications@ebay"),
    "poshmark": ("poshmark.com", "poshmark", "new listings matching"),
    "mercari": ("mercari.com", "mercari", "saved search alert"),
    "depop": ("depop.com", "depop"),
    "vinted": ("vinted.com", "vinted.co.uk", "vinted"),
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
LISTING_URL_PATTERNS = re.compile(
    r"https?://(?:www\.)?(?:"
    r"ebay\.com/itm/[^\s\"'<>)]+"
    r"|poshmark\.com/listing/[^\s\"'<>)]+"
    r"|mercari\.com/us/item/[^\s\"'<>)]+"
    r"|depop\.com/products/[^\s\"'<>)]+"
    r"|vinted\.(?:com|co\.uk)/items/[^\s\"'<>)]+"
    r")",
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
    for mp in ("ebay", "poshmark", "mercari", "depop", "vinted"):
        if f"{mp}." in url_lower:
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

    # Price: first dollar amount that isn't explicitly a shipping charge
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

    # First meaningful segment before metadata separators becomes the title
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
    # Split on blank lines or dashed separators commonly used in alert emails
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

    results: list[RawListing] = []

    # 1. Try structured HTML card parsing first when HTML is present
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

    # 2. Fallback to plain-text block parsing if HTML yielded nothing
    if not results and plain_body:
        results = _parse_plain_text_blocks(
            plain_body,
            default_marketplace=default_mp,
            profile_hint=profile_hint,
            source=source_label,
        )

    # 3. Last-resort URL scan inside HTML when cards didn't use expected classes
    if not results and html_body:
        stripped = re.sub(r"<[^>]+>", " | ", html_body)
        stripped = re.sub(r"\s+", " ", stripped)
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
