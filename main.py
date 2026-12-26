#!/usr/bin/env python3
"""Resale Listing Curator — CLI entrypoint.

Usage:
  python3 main.py --demo
  python3 main.py --emails path/to/alerts_folder
  python3 main.py --mbox path/to/alerts.mbox
  python3 main.py --gmail --ebay-api
  python3 main.py --set-status ebay:123456789 "Winter Coats" saved
"""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path
import sys

from config_loader import CuratorConfig, ProfileConfig, load_config
from digest import print_terminal_summary, render_html_digest
from ingestors import (
    EbayBrowseClient,
    GmailImapConnector,
    RawListing,
    parse_eml_directory,
    parse_mbox_file,
)
from scorer import evaluate_listing
from store import ListingStore


def _profile_matches_listing(profile: ProfileConfig, listing: RawListing) -> bool:
    """Route tagged alerts strictly to their hinted profile; untagged ones test all."""
    if not profile.enabled:
        return False
    if listing.profile_hint:
        return listing.profile_hint.strip().lower() == profile.name.strip().lower()
    return True


def run_pipeline(
    config: CuratorConfig,
    raw_listings: list[RawListing],
    mode: str,
    db_path_override: str | None = None,
    output_path_override: str | None = None,
    reset_db: bool = False,
) -> tuple[Path, dict[str, int], list]:
    db_path = Path(db_path_override or config.settings.database_path)
    out_path = Path(output_path_override or config.settings.digest_output_path)

    if reset_db and db_path.exists():
        db_path.unlink()

    store = ListingStore(db_path)
    accepted_items = []
    rejection_counts: Counter[str] = Counter()

    for raw in raw_listings:
        for profile in config.profiles:
            if not _profile_matches_listing(profile, raw):
                continue
            outcome = evaluate_listing(
                raw,
                profile,
                config.settings,
                measurements=config.measurements,
                color_palette=config.color_palette,
            )
            if outcome.accepted is not None:
                if outcome.accepted.score >= config.settings.min_score_to_show:
                    accepted_items.append(outcome.accepted)
                else:
                    rejection_counts["below min_score_to_show"] += 1
            elif outcome.rejection_reason:
                rejection_counts[outcome.rejection_reason] += 1

    inserted, duplicates = store.upsert_listings(accepted_items)
    filtered_count = sum(rejection_counts.values())
    store.record_run(
        mode=mode,
        ingested_count=len(raw_listings),
        inserted_count=inserted,
        duplicate_count=duplicates,
        filtered_count=filtered_count,
    )

    display_listings = store.get_listings(
        statuses=("new", "saved"),
        min_score=config.settings.min_score_to_show,
    )
    stats = {
        "ingested": len(raw_listings),
        "inserted": inserted,
        "duplicates": duplicates,
        "filtered": filtered_count,
    }
    digest_file = render_html_digest(display_listings, out_path, stats=stats)
    store.close()

    print_terminal_summary(display_listings, stats, digest_file)
    if rejection_counts:
        print("\nFilter breakdown:")
        for reason, cnt in rejection_counts.most_common(12):
            print(f"  - {cnt}× {reason}")

    return digest_file, stats, display_listings


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Curate saved-search resale alert emails into a scored HTML digest & PWA."
    )
    parser.add_argument(
        "--config",
        default="config.yaml",
        help="Path to YAML taste profile config (default: config.yaml).",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Run end-to-end using bundled sample_emails/ with zero credentials.",
    )
    parser.add_argument(
        "--emails",
        default=None,
        help="Directory containing .eml (or .mbox) saved-search alert files.",
    )
    parser.add_argument(
        "--mbox",
        default=None,
        help="Single .mbox archive file containing saved-search alert emails.",
    )
    parser.add_argument(
        "--gmail",
        action="store_true",
        help="Fetch unseen alerts via Gmail IMAP (requires GMAIL_USER & GMAIL_APP_PASSWORD).",
    )
    parser.add_argument(
        "--gmail-all",
        action="store_true",
        help="With --gmail, read all recent emails in GMAIL_LABEL (not just UNSEEN).",
    )
    parser.add_argument(
        "--ebay-api",
        action="store_true",
        help="Supplement with eBay Browse API (requires EBAY_CLIENT_ID & EBAY_CLIENT_SECRET).",
    )
    parser.add_argument(
        "--db",
        default=None,
        help="Override SQLite database path from config.yaml.",
    )
    parser.add_argument(
        "--output",
        default=None,
        help="Override HTML digest output path from config.yaml.",
    )
    parser.add_argument(
        "--reset-db",
        action="store_true",
        help="Clear the database before running (useful for fresh demo previews).",
    )
    parser.add_argument(
        "--set-status",
        nargs=3,
        metavar=("CANONICAL_ID", "PROFILE", "STATUS"),
        help="Update a stored listing status to 'new', 'saved', or 'dismissed'.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config_path = Path(args.config)
    if not config_path.exists():
        print(f"Error: config file not found: {config_path}", file=sys.stderr)
        return 1

    config = load_config(config_path)

    if args.set_status:
        cid, profile, status = args.set_status
        store = ListingStore(args.db or config.settings.database_path)
        updated = store.set_status(cid, profile, status)
        store.close()
        if updated:
            print(f"Updated {cid} ({profile}) -> {status}")
            return 0
        print(f"No listing found for {cid} in profile '{profile}'.", file=sys.stderr)
        return 1

    raw_listings: list[RawListing] = []
    modes: list[str] = []

    if args.demo:
        sample_dir = Path(__file__).resolve().parent / "sample_emails"
        raw_listings.extend(parse_eml_directory(sample_dir))
        modes.append("demo")

    if args.emails:
        raw_listings.extend(parse_eml_directory(args.emails))
        modes.append("emails")

    if args.mbox:
        raw_listings.extend(parse_mbox_file(args.mbox))
        modes.append("mbox")

    if args.gmail:
        gmail = GmailImapConnector()
        if not gmail.is_configured:
            print(
                "Error: GMAIL_USER and GMAIL_APP_PASSWORD must be set for --gmail.",
                file=sys.stderr,
            )
            return 1
        raw_listings.extend(gmail.fetch_listings(unseen_only=not args.gmail_all))
        modes.append("gmail")

    if args.ebay_api:
        ebay = EbayBrowseClient()
        if not ebay.is_configured:
            print(
                "Notice: EBAY_CLIENT_ID / EBAY_CLIENT_SECRET not set — skipping eBay API.",
                file=sys.stderr,
            )
        else:
            for profile in config.profiles:
                if profile.enabled and profile.ebay_query:
                    raw_listings.extend(
                        ebay.search(
                            query=profile.ebay_query,
                            max_price=profile.max_total_price,
                            profile_hint=profile.name,
                        )
                    )
            modes.append("ebay_api")

    if not modes:
        print("No input source specified. Try: python3 main.py --demo", file=sys.stderr)
        return 1

    run_pipeline(
        config=config,
        raw_listings=raw_listings,
        mode="+".join(modes),
        db_path_override=args.db,
        output_path_override=args.output,
        reset_db=args.reset_db,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
