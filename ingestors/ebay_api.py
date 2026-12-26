"""Optional lightweight client for eBay's official Browse API (stdlib only).

Reads credentials strictly from environment variables:
  EBAY_CLIENT_ID       OAuth App ID
  EBAY_CLIENT_SECRET   OAuth Cert ID
  EBAY_ENV             'production' (default) or 'sandbox'
  EBAY_MARKETPLACE_ID  Default 'EBAY_US'
"""

from __future__ import annotations

import base64
import json
import os
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from .models import RawListing


class EbayBrowseClient:
    def __init__(self) -> None:
        self.client_id = os.getenv("EBAY_CLIENT_ID", "").strip()
        self.client_secret = os.getenv("EBAY_CLIENT_SECRET", "").strip()
        self.env = os.getenv("EBAY_ENV", "production").strip().lower()
        self.marketplace_id = os.getenv("EBAY_MARKETPLACE_ID", "EBAY_US").strip()
        self._access_token: str | None = None

        if self.env == "sandbox":
            self._token_url = "https://api.sandbox.ebay.com/identity/v1/oauth2/token"
            self._search_url = "https://api.sandbox.ebay.com/buy/browse/v1/item_summary/search"
        else:
            self._token_url = "https://api.ebay.com/identity/v1/oauth2/token"
            self._search_url = "https://api.ebay.com/buy/browse/v1/item_summary/search"

    @property
    def is_configured(self) -> bool:
        return bool(self.client_id and self.client_secret)

    def _get_token(self) -> str:
        if self._access_token:
            return self._access_token
        if not self.is_configured:
            raise RuntimeError(
                "eBay API credentials not set. Export EBAY_CLIENT_ID and EBAY_CLIENT_SECRET."
            )

        basic_raw = f"{self.client_id}:{self.client_secret}".encode("utf-8")
        basic_b64 = base64.b64encode(basic_raw).decode("ascii")
        body = urlencode(
            {
                "grant_type": "client_credentials",
                "scope": "https://api.ebay.com/oauth/api_scope",
            }
        ).encode("utf-8")

        req = Request(
            self._token_url,
            data=body,
            headers={
                "Authorization": f"Basic {basic_b64}",
                "Content-Type": "application/x-www-form-urlencoded",
            },
            method="POST",
        )
        with urlopen(req, timeout=20) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        token = payload.get("access_token")
        if not token:
            raise RuntimeError("eBay OAuth token response did not contain access_token.")
        self._access_token = str(token)
        return self._access_token

    def search(
        self,
        query: str,
        max_price: float | None = None,
        limit: int = 25,
        profile_hint: str = "",
    ) -> list[RawListing]:
        """Search eBay Browse API and return normalized RawListings."""
        if not query or not self.is_configured:
            return []

        token = self._get_token()
        params: dict[str, str] = {
            "q": query,
            "limit": str(min(max(limit, 1), 50)),
            "sort": "newlyListed",
        }
        if max_price is not None:
            params["filter"] = f"price:[..{max_price:.2f}],priceCurrency:USD"

        url = f"{self._search_url}?{urlencode(params)}"
        req = Request(
            url,
            headers={
                "Authorization": f"Bearer {token}",
                "X-EBAY-C-MARKETPLACE-ID": self.marketplace_id,
                "Accept": "application/json",
            },
            method="GET",
        )
        with urlopen(req, timeout=20) as resp:
            data = json.loads(resp.read().decode("utf-8"))

        listings: list[RawListing] = []
        for item in data.get("itemSummaries", []):
            price_obj = item.get("price") or {}
            try:
                price = float(price_obj.get("value", 0))
            except (TypeError, ValueError):
                continue
            if price <= 0:
                continue

            shipping: float | None = None
            shipping_opts = item.get("shippingOptions") or []
            if shipping_opts:
                sc = (shipping_opts[0].get("shippingCost") or {}).get("value")
                if sc is not None:
                    try:
                        shipping = float(sc)
                    except (TypeError, ValueError):
                        shipping = None

            item_url = str(item.get("itemWebUrl", ""))
            title = str(item.get("title", "")).strip()
            if not item_url or not title:
                continue

            img_url = str((item.get("image") or {}).get("imageUrl", ""))
            condition = str(item.get("condition", ""))
            listings.append(
                RawListing(
                    marketplace="ebay",
                    title=title,
                    url=item_url,
                    price=price,
                    shipping=shipping,
                    condition=condition,
                    image_url=img_url,
                    profile_hint=profile_hint,
                    source="ebay_api",
                )
            )
        return listings
