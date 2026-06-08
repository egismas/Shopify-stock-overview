"""
Shopify → PostgreSQL ETL
========================
Fetches all products from one or more Shopify stores and upserts them
into the multi-shop schema.

Dependencies:
    pip3 install psycopg2-binary requests python-dotenv

Environment variables (set in .env or shell):
    DB_URL          PostgreSQL connection string
                    e.g. postgresql://user:pass@localhost:5432/mydb

    SHOPIFY_SHOPS   JSON array of shop configs, e.g.:
                    [
                      {
                        "name": "Shop Name",
                        "domain": "shop-name.myshopify.com",
                        "currency": "GBP",
                        "access_token": "shpat_xxxx"
                      }
                    ]

Usage:
    python get_all_stock.py                 # sync all shops
    python get_all_stock.py --shop shop-name.myshopify.com  # one shop only
"""

import argparse
import json
import logging
import os
import time
from typing import Any

import psycopg2
import psycopg2.extras
import requests
from dotenv import load_dotenv

load_dotenv("ignore/.env")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger(__name__)

SHOPIFY_API_VERSION = "2026-04"
PAGE_SIZE = 250  # max allowed by Shopify

# ----
# Shopify client
# ----

class ShopifyClient:
    def __init__(self, domain: str, access_token: str):
        self.base = f"https://{domain}/admin/api/{SHOPIFY_API_VERSION}"
        self.session = requests.Session()
        self.session.headers.update({
            "X-Shopify-Access-Token": access_token,
            "Content-Type": "application/json",
        })

    def _get(self, path: str, params: dict | None = None) -> requests.Response:
        url = f"{self.base}{path}"
        while True:
            resp = self.session.get(url, params=params)
            if resp.status_code == 429:
                retry_after = float(resp.headers.get("Retry-After", 2))
                log.warning("Rate limited — retrying in %.1fs", retry_after)
                time.sleep(retry_after)
                continue
            resp.raise_for_status()
            return resp

    def fetch_products(self) -> list[dict]:
        """Fetch all products, handling Shopify cursor-based pagination."""
        products: list[dict] = []
        params: dict[str, Any] = {"limit": PAGE_SIZE}

        while True:
            resp = self._get("/products.json", params=params)
            batch = resp.json().get("products", [])
            products.extend(batch)
            log.info("  fetched %d products (total so far: %d)", len(batch), len(products))

            # Follow the Link header for the next page
            link_header = resp.headers.get("Link", "")
            next_url = _parse_next_link(link_header)
            if not next_url:
                break

            # The next URL already includes the page_info cursor
            params = {"limit": PAGE_SIZE, "page_info": _extract_page_info(next_url)}

        return products

def _parse_next_link(link_header: str) -> str | None:
    """Extract the 'next' URL from a Shopify Link header."""
    for part in link_header.split(","):
        part = part.strip()
        if 'rel="next"' in part:
            return part.split(";")[0].strip().lstrip("<").rstrip(">")
    return None

def _extract_page_info(url: str) -> str:
    from urllib.parse import urlparse, parse_qs
    return parse_qs(urlparse(url).query).get("page_info", [""])[0]

# ----
# transform
# ----

def transform_product(raw: dict) -> dict:
    """Split a raw Shopify product dict into catalogue + shop-level records."""
    handle = raw["handle"]

    catalogue = {
        "handle": handle,
        "title": raw.get("title", ""),
        "body_html": raw.get("body_html"),
        "vendor": raw.get("vendor"),
        "product_type": raw.get("product_type"),
        "template_suffix": raw.get("template_suffix"),
    }

    shop_product = {
        "product_handle": handle,
        "shopify_product_id": raw.get("id"),
        "tags": raw.get("tags"),
        "published_scope": raw.get("published_scope"),
        "status": raw.get("status"),
        "admin_graphql_api_id": raw.get("admin_graphql_api_id"),
        "created_at": raw.get("created_at"),
        "updated_at": raw.get("updated_at"),
        "published_at": raw.get("published_at"),
    }

    options = [
        {
            "id": opt["id"],
            "product_handle": handle,
            "name": opt["name"],
            "position": opt["position"],
            "values": opt["values"],
        }
        for opt in raw.get("options", [])
    ]

    images = [
        {
            "id": img["id"],
            "product_handle": handle,
            "position": img.get("position"),
            "alt": img.get("alt"),
            "src": img["src"],
            "width": img.get("width"),
            "height": img.get("height"),
            "variant_ids": img.get("variant_ids", []),
            "admin_graphql_api_id": img.get("admin_graphql_api_id"),
            "created_at": img.get("created_at"),
            "updated_at": img.get("updated_at"),
        }
        for img in raw.get("images", [])
    ]

    variants = [
        {
            "id": v["id"],
            "product_handle": handle,
            "title": v.get("title"),
            "sku": v.get("sku"),
            "barcode": v.get("barcode"),
            "position": v.get("position"),
            "price": v.get("price"),
            "compare_at_price": v.get("compare_at_price"),
            "option1": v.get("option1"),
            "option2": v.get("option2"),
            "option3": v.get("option3"),
            "taxable": v.get("taxable", True),
            "requires_shipping": v.get("requires_shipping", True),
            "fulfillment_service": v.get("fulfillment_service"),
            "inventory_management": v.get("inventory_management"),
            "inventory_policy": v.get("inventory_policy"),
            "inventory_item_id": v.get("inventory_item_id"),
            "inventory_quantity": v.get("inventory_quantity", 0),
            "old_inventory_quantity": v.get("old_inventory_quantity"),
            "weight": v.get("weight"),
            "weight_unit": v.get("weight_unit"),
            "grams": v.get("grams"),
            "image_id": v.get("image_id"),
            "admin_graphql_api_id": v.get("admin_graphql_api_id"),
            "created_at": v.get("created_at"),
            "updated_at": v.get("updated_at"),
        }
        for v in raw.get("variants", [])
    ]

    return {
        "catalogue": catalogue,
        "shop_product": shop_product,
        "options": options,
        "images": images,
        "variants": variants,
    }



# ----
# load
# ----

def upsert_shop(cur, shop_cfg: dict) -> int:
    """Insert or update a shop row and return its id."""
    cur.execute(
        """
        INSERT INTO shops (name, domain, currency)
        VALUES (%(name)s, %(domain)s, %(currency)s)
        ON CONFLICT (domain) DO UPDATE
            SET name     = EXCLUDED.name,
                currency = EXCLUDED.currency
        RETURNING id
        """,
        shop_cfg,
    )
    return cur.fetchone()[0]

def upsert_catalogue(cur, catalogue: dict) -> None:
    cur.execute(
        """
        INSERT INTO products (handle, title, body_html, vendor, product_type, template_suffix)
        VALUES (%(handle)s, %(title)s, %(body_html)s, %(vendor)s, %(product_type)s, %(template_suffix)s)
        ON CONFLICT (handle) DO UPDATE
            SET title           = EXCLUDED.title,
                body_html       = EXCLUDED.body_html,
                vendor          = EXCLUDED.vendor,
                product_type    = EXCLUDED.product_type,
                template_suffix = EXCLUDED.template_suffix
        """,
        catalogue,
    )

def upsert_shop_product(cur, shop_id: int, sp: dict) -> None:
    sp = {**sp, "shop_id": shop_id}
    cur.execute(
        """
        INSERT INTO shop_products
            (shop_id, product_handle, shopify_product_id, tags, published_scope,
             status, admin_graphql_api_id, created_at, updated_at, published_at)
        VALUES
            (%(shop_id)s, %(product_handle)s, %(shopify_product_id)s, %(tags)s,
             %(published_scope)s, %(status)s, %(admin_graphql_api_id)s,
             %(created_at)s, %(updated_at)s, %(published_at)s)
        ON CONFLICT (shop_id, product_handle) DO UPDATE
            SET shopify_product_id  = EXCLUDED.shopify_product_id,
                tags                = EXCLUDED.tags,
                published_scope     = EXCLUDED.published_scope,
                status              = EXCLUDED.status,
                admin_graphql_api_id= EXCLUDED.admin_graphql_api_id,
                updated_at          = EXCLUDED.updated_at,
                published_at        = EXCLUDED.published_at
        """,
        sp,
    )

def upsert_options(cur, shop_id: int, options: list[dict]) -> None:
    for opt in options:
        cur.execute(
            """
            INSERT INTO shop_product_options
                (id, shop_id, product_handle, name, position, values)
            VALUES
                (%(id)s, %(shop_id)s, %(product_handle)s, %(name)s, %(position)s, %(values)s)
            ON CONFLICT (id) DO UPDATE
                SET name           = EXCLUDED.name,
                    position       = EXCLUDED.position,
                    values         = EXCLUDED.values
            """,
            {**opt, "shop_id": shop_id},
        )

def upsert_images(cur, shop_id: int, images: list[dict]) -> None:
    for img in images:
        cur.execute(
            """
            INSERT INTO shop_product_images
                (id, shop_id, product_handle, position, alt, src,
                 width, height, variant_ids, admin_graphql_api_id, created_at, updated_at)
            VALUES
                (%(id)s, %(shop_id)s, %(product_handle)s, %(position)s, %(alt)s, %(src)s,
                 %(width)s, %(height)s, %(variant_ids)s, %(admin_graphql_api_id)s,
                 %(created_at)s, %(updated_at)s)
            ON CONFLICT (id) DO UPDATE
                SET position            = EXCLUDED.position,
                    alt                 = EXCLUDED.alt,
                    src                 = EXCLUDED.src,
                    width               = EXCLUDED.width,
                    height              = EXCLUDED.height,
                    variant_ids         = EXCLUDED.variant_ids,
                    updated_at          = EXCLUDED.updated_at
            """,
            {**img, "shop_id": shop_id},
        )

def upsert_variants(cur, shop_id: int, variants: list[dict]) -> None:
    for v in variants:
        cur.execute(
            """
            INSERT INTO shop_product_variants
                (id, shop_id, product_handle, title, sku, barcode, position,
                 price, compare_at_price, option1, option2, option3,
                 taxable, requires_shipping, fulfillment_service,
                 inventory_management, inventory_policy, inventory_item_id,
                 inventory_quantity, old_inventory_quantity,
                 weight, weight_unit, grams, image_id,
                 admin_graphql_api_id, created_at, updated_at)
            VALUES
                (%(id)s, %(shop_id)s, %(product_handle)s, %(title)s, %(sku)s,
                 %(barcode)s, %(position)s, %(price)s, %(compare_at_price)s,
                 %(option1)s, %(option2)s, %(option3)s, %(taxable)s,
                 %(requires_shipping)s, %(fulfillment_service)s,
                 %(inventory_management)s, %(inventory_policy)s, %(inventory_item_id)s,
                 %(inventory_quantity)s, %(old_inventory_quantity)s,
                 %(weight)s, %(weight_unit)s, %(grams)s, %(image_id)s,
                 %(admin_graphql_api_id)s, %(created_at)s, %(updated_at)s)
            ON CONFLICT (id) DO UPDATE
                SET title                = EXCLUDED.title,
                    sku                  = EXCLUDED.sku,
                    barcode              = EXCLUDED.barcode,
                    position             = EXCLUDED.position,
                    price                = EXCLUDED.price,
                    compare_at_price     = EXCLUDED.compare_at_price,
                    option1              = EXCLUDED.option1,
                    option2              = EXCLUDED.option2,
                    option3              = EXCLUDED.option3,
                    taxable              = EXCLUDED.taxable,
                    requires_shipping    = EXCLUDED.requires_shipping,
                    inventory_management = EXCLUDED.inventory_management,
                    inventory_policy     = EXCLUDED.inventory_policy,
                    inventory_item_id    = EXCLUDED.inventory_item_id,
                    inventory_quantity   = EXCLUDED.inventory_quantity,
                    old_inventory_quantity = EXCLUDED.old_inventory_quantity,
                    weight               = EXCLUDED.weight,
                    weight_unit          = EXCLUDED.weight_unit,
                    grams                = EXCLUDED.grams,
                    image_id             = EXCLUDED.image_id,
                    updated_at           = EXCLUDED.updated_at
            """,
            {**v, "shop_id": shop_id},
        )

# ----
# orchestration
# ----

def sync_shop(conn, shop_cfg: dict) -> None:
    domain = shop_cfg["domain"]
    log.info("─── Syncing shop: %s", domain)

    client = ShopifyClient(domain, shop_cfg["access_token"])
    raw_products = client.fetch_products()
    log.info("  total products fetched: %d", len(raw_products))

    with conn.cursor() as cur:
        shop_id = upsert_shop(cur, shop_cfg)
        log.info("  shop_id = %d", shop_id)

        for raw in raw_products:
            data = transform_product(raw)

            # Order matters: catalogue → shop_product → images → variants
            # (variants have a deferred FK to images)
            upsert_catalogue(cur, data["catalogue"])
            upsert_shop_product(cur, shop_id, data["shop_product"])
            upsert_options(cur, shop_id, data["options"])
            upsert_images(cur, shop_id, data["images"])
            upsert_variants(cur, shop_id, data["variants"])

        conn.commit()

    log.info("  ✓ committed %d products for %s", len(raw_products), domain)

# ----
# clear
# ----

_TABLES_ORDERED = [
    "shop_product_variants",   # FK → shop_product_images (deferred), shop_products
    "shop_product_images",     # FK → shop_products
    "shop_product_options",    # FK → shop_products
    "shop_products",           # FK → shops, products
    "products",
    "shops",
]


def clear_tables(conn) -> None:
    """Truncate all tables if any of them contain data."""
    with conn.cursor() as cur:
        # Check whether there is any data at all
        cur.execute(
            "SELECT EXISTS (SELECT 1 FROM shops LIMIT 1)"
            " OR EXISTS (SELECT 1 FROM products LIMIT 1)"
        )
        has_data = cur.fetchone()[0]

        if not has_data:
            log.info("Tables are empty — skipping clear")
            return

        log.info("Existing data detected — clearing all tables before reload")
        # Single TRUNCATE statement; CASCADE handles the deferred FK from
        # shop_product_variants → shop_product_images automatically.
        tables_sql = ", ".join(_TABLES_ORDERED)
        cur.execute(f"TRUNCATE {tables_sql} RESTART IDENTITY CASCADE")
        conn.commit()
        log.info("All tables cleared")

def main() -> None:
    parser = argparse.ArgumentParser(description="Shopify → PostgreSQL ETL")
    parser.add_argument("--shop", help="Sync only this domain (all shops if omitted)")
    args = parser.parse_args()

    db_url = os.environ["DB_URL"]
    shops: list[dict] = json.loads(os.environ["SHOPIFY_SHOPS"])

    if args.shop:
        shops = [s for s in shops if s["domain"] == args.shop]
        if not shops:
            raise SystemExit(f"No shop config found for domain: {args.shop}")

    conn = psycopg2.connect(db_url)
    # Use RealDictCursor so psycopg2 handles Python lists → Postgres arrays
    psycopg2.extras.register_default_jsonb(conn)

    try:
        clear_tables(conn)
        for shop_cfg in shops:
            sync_shop(conn, shop_cfg)
    except Exception:
        conn.rollback()
        log.exception("ETL failed — rolled back")
        raise
    finally:
        conn.close()

    log.info("═══ All shops synced successfully")


if __name__ == "__main__":
    main()