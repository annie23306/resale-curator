"""Ingestion modules for saved-search email alerts and optional APIs."""

from .models import RawListing, ScoredListing
from .email_parser import parse_eml_file, parse_eml_directory, parse_mbox_file, parse_email_message
from .ebay_api import EbayBrowseClient
from .gmail_connector import GmailImapConnector

__all__ = [
    "RawListing",
    "ScoredListing",
    "parse_eml_file",
    "parse_eml_directory",
    "parse_mbox_file",
    "parse_email_message",
    "EbayBrowseClient",
    "GmailImapConnector",
]
