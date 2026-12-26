"""SQLite deduplication and persistence store for Resale Listing Curator."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
import json
import sqlite3

from ingestors.models import ScoredListing

VALID_STATUSES = {"new", "saved", "dismissed"}


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class ListingStore:
    def __init__(self, db_path: str | Path = "data/curator.db") -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS listings (
                canonical_id     TEXT NOT NULL,
                profile          TEXT NOT NULL,
                marketplace      TEXT NOT NULL,
                title            TEXT NOT NULL,
                url              TEXT NOT NULL,
                price            REAL NOT NULL,
                shipping         REAL,
                total_price      REAL NOT NULL,
                shipping_unknown INTEGER NOT NULL DEFAULT 0,
                size             TEXT NOT NULL DEFAULT '',
                color            TEXT NOT NULL DEFAULT '',
                condition        TEXT NOT NULL DEFAULT '',
                brand            TEXT NOT NULL DEFAULT '',
                score            REAL NOT NULL,
                match_reasons    TEXT NOT NULL DEFAULT '[]',
                score_breakdown  TEXT NOT NULL DEFAULT '{}',
                measurement_tags TEXT NOT NULL DEFAULT '[]',
                color_badge      TEXT NOT NULL DEFAULT '',
                color_badge_tone TEXT NOT NULL DEFAULT 'plain',
                status           TEXT NOT NULL DEFAULT 'new',
                source           TEXT NOT NULL DEFAULT 'email',
                image_url        TEXT NOT NULL DEFAULT '',
                first_seen_at    TEXT NOT NULL,
                last_seen_at     TEXT NOT NULL,
                PRIMARY KEY (canonical_id, profile)
            );

            CREATE INDEX IF NOT EXISTS idx_listings_profile_status
                ON listings (profile, status, score DESC);

            CREATE TABLE IF NOT EXISTS runs (
                id               INTEGER PRIMARY KEY AUTOINCREMENT,
                ran_at           TEXT NOT NULL,
                mode             TEXT NOT NULL,
                ingested_count   INTEGER NOT NULL,
                inserted_count   INTEGER NOT NULL,
                duplicate_count  INTEGER NOT NULL,
                filtered_count   INTEGER NOT NULL
            );
            """
        )
        # Safe additive migration for existing v1/v2 databases
        existing_cols = {
            row["name"] for row in self.conn.execute("PRAGMA table_info(listings)").fetchall()
        }
        if "measurement_tags" not in existing_cols:
            self.conn.execute(
                "ALTER TABLE listings ADD COLUMN measurement_tags TEXT NOT NULL DEFAULT '[]'"
            )
        if "color_badge" not in existing_cols:
            self.conn.execute(
                "ALTER TABLE listings ADD COLUMN color_badge TEXT NOT NULL DEFAULT ''"
            )
        if "color_badge_tone" not in existing_cols:
            self.conn.execute(
                "ALTER TABLE listings ADD COLUMN color_badge_tone TEXT NOT NULL DEFAULT 'plain'"
            )
        self.conn.commit()

    def upsert_listings(self, items: list[ScoredListing]) -> tuple[int, int]:
        """Insert new listings and update timestamps on duplicates without resetting status."""
        now = _utc_now_iso()
        inserted = 0
        duplicates = 0

        for item in items:
            cur = self.conn.execute(
                "SELECT status, first_seen_at FROM listings WHERE canonical_id = ? AND profile = ?",
                (item.canonical_id, item.profile),
            )
            existing = cur.fetchone()
            if existing is not None:
                duplicates += 1
                self.conn.execute(
                    """
                    UPDATE listings
                       SET last_seen_at = ?,
                           price = ?,
                           shipping = ?,
                           total_price = ?,
                           shipping_unknown = ?,
                           score = ?,
                           match_reasons = ?,
                           score_breakdown = ?,
                           measurement_tags = ?,
                           color_badge = ?,
                           color_badge_tone = ?
                     WHERE canonical_id = ? AND profile = ?
                    """,
                    (
                        now,
                        item.price,
                        item.shipping,
                        item.total_price,
                        1 if item.shipping_unknown else 0,
                        item.score,
                        json.dumps(item.match_reasons),
                        json.dumps(item.score_breakdown),
                        json.dumps(item.measurement_tags),
                        item.color_badge,
                        item.color_badge_tone,
                        item.canonical_id,
                        item.profile,
                    ),
                )
            else:
                inserted += 1
                self.conn.execute(
                    """
                    INSERT INTO listings (
                        canonical_id, profile, marketplace, title, url,
                        price, shipping, total_price, shipping_unknown,
                        size, color, condition, brand, score,
                        match_reasons, score_breakdown,
                        measurement_tags, color_badge, color_badge_tone,
                        status, source, image_url, first_seen_at, last_seen_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item.canonical_id,
                        item.profile,
                        item.marketplace,
                        item.title,
                        item.url,
                        item.price,
                        item.shipping,
                        item.total_price,
                        1 if item.shipping_unknown else 0,
                        item.size,
                        item.color,
                        item.condition,
                        item.brand,
                        item.score,
                        json.dumps(item.match_reasons),
                        json.dumps(item.score_breakdown),
                        json.dumps(item.measurement_tags),
                        item.color_badge,
                        item.color_badge_tone,
                        item.status if item.status in VALID_STATUSES else "new",
                        item.source,
                        item.image_url,
                        now,
                        now,
                    ),
                )

        self.conn.commit()
        return inserted, duplicates

    def record_run(
        self,
        mode: str,
        ingested_count: int,
        inserted_count: int,
        duplicate_count: int,
        filtered_count: int,
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO runs (ran_at, mode, ingested_count, inserted_count, duplicate_count, filtered_count)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (_utc_now_iso(), mode, ingested_count, inserted_count, duplicate_count, filtered_count),
        )
        self.conn.commit()

    def set_status(self, canonical_id: str, profile: str, status: str) -> bool:
        if status not in VALID_STATUSES:
            raise ValueError(f"Invalid status '{status}'. Expected one of {sorted(VALID_STATUSES)}.")
        cur = self.conn.execute(
            "UPDATE listings SET status = ? WHERE canonical_id = ? AND profile = ?",
            (status, canonical_id, profile),
        )
        self.conn.commit()
        return cur.rowcount > 0

    def get_listings(
        self,
        profile: str | None = None,
        statuses: tuple[str, ...] = ("new", "saved"),
        min_score: float = 0.0,
    ) -> list[ScoredListing]:
        placeholders = ",".join("?" for _ in statuses)
        params: list[object] = list(statuses)
        sql = f"""
            SELECT * FROM listings
             WHERE status IN ({placeholders})
               AND score >= ?
        """
        params.append(min_score)
        if profile:
            sql += " AND profile = ?"
            params.append(profile)
        sql += " ORDER BY score DESC, total_price ASC, last_seen_at DESC"

        rows = self.conn.execute(sql, params).fetchall()
        results: list[ScoredListing] = []
        for r in rows:
            results.append(
                ScoredListing(
                    canonical_id=r["canonical_id"],
                    marketplace=r["marketplace"],
                    profile=r["profile"],
                    title=r["title"],
                    url=r["url"],
                    price=float(r["price"]),
                    shipping=float(r["shipping"]) if r["shipping"] is not None else None,
                    total_price=float(r["total_price"]),
                    shipping_unknown=bool(r["shipping_unknown"]),
                    size=r["size"],
                    color=r["color"],
                    condition=r["condition"],
                    brand=r["brand"],
                    score=float(r["score"]),
                    match_reasons=json.loads(r["match_reasons"] or "[]"),
                    score_breakdown=json.loads(r["score_breakdown"] or "{}"),
                    measurement_tags=json.loads(r["measurement_tags"] or "[]"),
                    color_badge=r["color_badge"] or "",
                    color_badge_tone=r["color_badge_tone"] or "plain",
                    status=r["status"],
                    source=r["source"],
                    image_url=r["image_url"],
                    first_seen_at=r["first_seen_at"],
                    last_seen_at=r["last_seen_at"],
                )
            )
        return results

    def close(self) -> None:
        self.conn.close()
