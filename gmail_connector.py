"""Lightweight Gmail IMAP connector reading credentials strictly from environment variables.

Required environment variables:
  GMAIL_USER         Your Gmail address
  GMAIL_APP_PASSWORD Google App Password (never your regular account password)

Optional:
  GMAIL_IMAP_HOST     Default: imap.gmail.com
  GMAIL_IMAP_PORT     Default: 993
  GMAIL_LABEL         Default: INBOX (if unset or empty string "", safely falls back to INBOX)
  GMAIL_MAX_MESSAGES  Default: 100
  GMAIL_LOOKBACK_DAYS Default: 7
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email import policy
from email.parser import BytesParser
import imaplib
import os

from .email_parser import parse_email_message
from .models import RawListing

# Sender domains searched cleanly one-by-one (standard RFC 3501 IMAP syntax; avoids nested OR pitfalls)
RESALE_SENDER_DOMAINS: tuple[str, ...] = (
    "ebay.com",
    "vinted.com",
    "gem.app",
    "poshmark.com",
    "mercari.com",
    "depop.com",
)


def build_imap_sender_query(sender_domain: str, since_date: str, unseen_only: bool = False) -> list[str]:
    """Build standard RFC 3501 IMAP SEARCH criteria tokens for one sender domain."""
    tokens: list[str] = []
    if unseen_only:
        tokens.append("UNSEEN")
    tokens.extend(["SINCE", since_date, "FROM", f'"{sender_domain}"'])
    return tokens


def format_imap_since_date(days_back: int = 7, now: datetime | None = None) -> str:
    """Format IMAP SINCE date strictly as DD-Mon-YYYY (English month abbreviations)."""
    months = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
    ref = (now or datetime.now(timezone.utc)) - timedelta(days=max(1, days_back))
    return f"{ref.day:02d}-{months[ref.month - 1]}-{ref.year}"


class GmailImapConnector:
    def __init__(self) -> None:
        self.user = os.getenv("GMAIL_USER", "").strip()
        self.app_password = os.getenv("GMAIL_APP_PASSWORD", "").strip()
        self.host = os.getenv("GMAIL_IMAP_HOST", "").strip() or "imap.gmail.com"
        port_raw = os.getenv("GMAIL_IMAP_PORT", "").strip()
        self.port = int(port_raw) if port_raw else 993
        # Crucial fix: empty string "" from an unset GitHub Secret must default to "INBOX"
        self.label = os.getenv("GMAIL_LABEL", "").strip() or "INBOX"
        max_raw = os.getenv("GMAIL_MAX_MESSAGES", "").strip()
        self.max_messages = int(max_raw) if max_raw else 100
        lookback_raw = os.getenv("GMAIL_LOOKBACK_DAYS", "").strip()
        self.lookback_days = int(lookback_raw) if lookback_raw else 7

    @property
    def is_configured(self) -> bool:
        return bool(self.user and self.app_password)

    def fetch_listings(self, unseen_only: bool = False) -> list[RawListing]:
        """Connect over TLS IMAP, search resale sender alerts, and return parsed RawListings."""
        if not self.is_configured:
            raise RuntimeError(
                "Gmail IMAP credentials not set. Export GMAIL_USER and GMAIL_APP_PASSWORD "
                "before running with --gmail."
            )

        since_date = format_imap_since_date(self.lookback_days)
        listings: list[RawListing] = []
        matched_id_set: set[bytes] = set()
        per_sender_counts: dict[str, int] = {}

        with imaplib.IMAP4_SSL(self.host, self.port) as imap:
            imap.login(self.user, self.app_password)
            status, sel_data = imap.select(f'"{self.label}"', readonly=True)
            if status != "OK":
                raise RuntimeError(f"Could not open Gmail label '{self.label}'.")

            total_in_box = sel_data[0].decode("ascii", errors="ignore") if sel_data and sel_data[0] else "?"
            print(
                f"[Gmail IMAP] Opened label={self.label!r} (messages={total_in_box}) | "
                f"window=SINCE {since_date} | unseen_only={unseen_only}"
            )

            # Search each resale sender domain separately using standard RFC 3501 syntax
            for domain in RESALE_SENDER_DOMAINS:
                query_tokens = build_imap_sender_query(domain, since_date, unseen_only=unseen_only)
                s_status, data = imap.search(None, *query_tokens)
                ids = data[0].split() if (s_status == "OK" and data and data[0]) else []
                per_sender_counts[domain] = len(ids)
                matched_id_set.update(ids)

            sorted_ids = sorted(matched_id_set, key=lambda x: int(x) if x.isdigit() else 0)
            if len(sorted_ids) > self.max_messages:
                sorted_ids = sorted_ids[-self.max_messages :]

            summary_parts = ", ".join(f"{d}={c}" for d, c in per_sender_counts.items())
            print(f"[Gmail IMAP] Matched by sender: {summary_parts}")
            print(
                f"[Gmail IMAP] Unique alert messages to parse: {len(sorted_ids)} "
                f"(cap={self.max_messages})"
            )

            if not sorted_ids:
                return []

            parsed_msg_count = 0
            for msg_id in reversed(sorted_ids):
                f_status, msg_data = imap.fetch(msg_id, "(RFC822)")
                if f_status != "OK" or not msg_data:
                    continue
                raw_bytes = None
                for part in msg_data:
                    if isinstance(part, tuple) and len(part) >= 2 and isinstance(part[1], (bytes, bytearray)):
                        raw_bytes = part[1]
                        break
                if raw_bytes is None:
                    continue
                msg = BytesParser(policy=policy.default).parsebytes(raw_bytes)
                extracted = parse_email_message(
                    msg, source_label=f"gmail:{self.label}:{msg_id.decode()}"
                )
                if extracted:
                    parsed_msg_count += 1
                    listings.extend(extracted)

            print(
                f"[Gmail IMAP] Messages yielding listings: {parsed_msg_count}/{len(sorted_ids)} "
                f"-> total raw listings extracted: {len(listings)}"
            )

        return listings
