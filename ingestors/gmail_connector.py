"""Lightweight Gmail IMAP connector reading credentials strictly from environment variables.

Required environment variables:
  GMAIL_USER         Your Gmail address
  GMAIL_APP_PASSWORD Google App Password (never your regular account password)

Optional:
  GMAIL_IMAP_HOST    Default: imap.gmail.com
  GMAIL_IMAP_PORT    Default: 993
  GMAIL_LABEL        Default: INBOX (recommended: a dedicated filter label like "ResaleAlerts")
  GMAIL_MAX_MESSAGES Default: 50
"""

from __future__ import annotations

from email import policy
from email.parser import BytesParser
import imaplib
import os

from .email_parser import parse_email_message
from .models import RawListing


class GmailImapConnector:
    def __init__(self) -> None:
        self.user = os.getenv("GMAIL_USER", "").strip()
        self.app_password = os.getenv("GMAIL_APP_PASSWORD", "").strip()
        self.host = os.getenv("GMAIL_IMAP_HOST", "imap.gmail.com").strip()
        self.port = int(os.getenv("GMAIL_IMAP_PORT", "993"))
        self.label = os.getenv("GMAIL_LABEL", "INBOX").strip()
        self.max_messages = int(os.getenv("GMAIL_MAX_MESSAGES", "50"))

    @property
    def is_configured(self) -> bool:
        return bool(self.user and self.app_password)

    def fetch_listings(self, unseen_only: bool = True) -> list[RawListing]:
        """Connect over TLS IMAP, fetch alert emails, and return parsed RawListings."""
        if not self.is_configured:
            raise RuntimeError(
                "Gmail IMAP credentials not set. Export GMAIL_USER and GMAIL_APP_PASSWORD "
                "before running with --gmail."
            )

        listings: list[RawListing] = []
        criteria = "UNSEEN" if unseen_only else "ALL"

        with imaplib.IMAP4_SSL(self.host, self.port) as imap:
            imap.login(self.user, self.app_password)
            status, _ = imap.select(f'"{self.label}"', readonly=True)
            if status != "OK":
                raise RuntimeError(f"Could not open Gmail label '{self.label}'.")

            status, data = imap.search(None, criteria)
            if status != "OK" or not data or not data[0]:
                return []

            msg_ids = data[0].split()[-self.max_messages :]
            for msg_id in reversed(msg_ids):
                f_status, msg_data = imap.fetch(msg_id, "(RFC822)")
                if f_status != "OK" or not msg_data:
                    continue
                raw_bytes = msg_data[0][1]
                if not isinstance(raw_bytes, (bytes, bytearray)):
                    continue
                msg = BytesParser(policy=policy.default).parsebytes(raw_bytes)
                listings.extend(
                    parse_email_message(msg, source_label=f"gmail:{self.label}:{msg_id.decode()}")
                )
        return listings
