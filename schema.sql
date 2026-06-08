-- ============================================================
-- Multi-shop product schema
-- 
-- Design:
--   - `products` is a shared catalogue, keyed on handle.
--     It holds fields that are common across all shops
--     (title, description, type, vendor).
--   - `shops` holds one Shopify store per row.
--   - `shop_products` links a shop to a product and carries
--     any shop-level overrides (status, published_at, tags,
--     the shop's own Shopify product id, etc).
--   - `shop_product_options`, `shop_product_variants`, and
--     `shop_product_images` are all scoped to (shop, product)
--     so each shop can have its own set of variants, prices,
--     stock levels, and images.
-- ============================================================


-- ------------------------------------------------------------
-- shops
-- ------------------------------------------------------------
CREATE TABLE shops (
    id            SERIAL        PRIMARY KEY,
    name          TEXT          NOT NULL,
    domain        TEXT          UNIQUE NOT NULL,
    currency      CHAR(3)       NOT NULL DEFAULT 'GBP',
    created_at    TIMESTAMPTZ   NOT NULL DEFAULT NOW()
);


-- ------------------------------------------------------------
-- products  (shared catalogue, handle is the global key)
-- ------------------------------------------------------------
CREATE TABLE products (
    handle            TEXT    PRIMARY KEY,
    title             TEXT    NOT NULL,
    body_html         TEXT,
    vendor            TEXT,
    product_type      TEXT,
    template_suffix   TEXT
);


-- ------------------------------------------------------------
-- shop_products  (one row per shop × product)
-- Carries the shop-specific Shopify id and any fields that
-- can differ between shops.
-- ------------------------------------------------------------
CREATE TABLE shop_products (
    shop_id               INT         NOT NULL REFERENCES shops(id)       ON DELETE CASCADE,
    product_handle        TEXT        NOT NULL REFERENCES products(handle) ON DELETE CASCADE,
    shopify_product_id    BIGINT      UNIQUE,
    tags                  TEXT,
    published_scope       TEXT,
    status                TEXT,
    admin_graphql_api_id  TEXT,
    created_at            TIMESTAMPTZ,
    updated_at            TIMESTAMPTZ,
    published_at          TIMESTAMPTZ,
    PRIMARY KEY (shop_id, product_handle)
);

CREATE INDEX ON shop_products (product_handle);
CREATE INDEX ON shop_products (shopify_product_id);


-- ------------------------------------------------------------
-- shop_product_options
-- Each shop defines its own option axes for a product
-- (e.g. one shop sells "Size", another sells "Size + Colour").
-- ------------------------------------------------------------
CREATE TABLE shop_product_options (
    id                BIGINT      PRIMARY KEY,
    shop_id           INT         NOT NULL,
    product_handle    TEXT        NOT NULL,
    name              TEXT        NOT NULL,
    position          SMALLINT    NOT NULL,
    values            TEXT[]      NOT NULL,
    FOREIGN KEY (shop_id, product_handle)
        REFERENCES shop_products(shop_id, product_handle) ON DELETE CASCADE
);

CREATE INDEX ON shop_product_options (shop_id, product_handle);


-- ------------------------------------------------------------
-- shop_product_variants
-- Price, inventory, and option values are all per-shop.
-- ------------------------------------------------------------
CREATE TABLE shop_product_variants (
    id                      BIGINT          PRIMARY KEY,
    shop_id                 INT             NOT NULL,
    product_handle          TEXT            NOT NULL,
    title                   TEXT,
    sku                     TEXT,
    barcode                 TEXT,
    position                SMALLINT,
    price                   NUMERIC(12, 2)  NOT NULL,
    compare_at_price        NUMERIC(12, 2),
    option1                 TEXT,
    option2                 TEXT,
    option3                 TEXT,
    taxable                 BOOLEAN         NOT NULL DEFAULT TRUE,
    requires_shipping       BOOLEAN         NOT NULL DEFAULT TRUE,
    fulfillment_service     TEXT,
    inventory_management    TEXT,
    inventory_policy        TEXT,
    inventory_item_id       BIGINT,
    inventory_quantity      INTEGER         NOT NULL DEFAULT 0,
    old_inventory_quantity  INTEGER,
    weight                  NUMERIC(10, 4),
    weight_unit             TEXT,
    grams                   INTEGER,
    image_id                BIGINT,
    admin_graphql_api_id    TEXT,
    created_at              TIMESTAMPTZ,
    updated_at              TIMESTAMPTZ,
    FOREIGN KEY (shop_id, product_handle)
        REFERENCES shop_products(shop_id, product_handle) ON DELETE CASCADE
);

CREATE INDEX ON shop_product_variants (shop_id, product_handle);
CREATE INDEX ON shop_product_variants (sku);


-- ------------------------------------------------------------
-- shop_product_images
-- ------------------------------------------------------------
CREATE TABLE shop_product_images (
    id                    BIGINT      PRIMARY KEY,
    shop_id               INT         NOT NULL,
    product_handle        TEXT        NOT NULL,
    position              SMALLINT,
    alt                   TEXT,
    src                   TEXT        NOT NULL,
    width                 INTEGER,
    height                INTEGER,
    variant_ids           BIGINT[]    NOT NULL DEFAULT '{}',
    admin_graphql_api_id  TEXT,
    created_at            TIMESTAMPTZ,
    updated_at            TIMESTAMPTZ,
    FOREIGN KEY (shop_id, product_handle)
        REFERENCES shop_products(shop_id, product_handle) ON DELETE CASCADE
);

CREATE INDEX ON shop_product_images (shop_id, product_handle);


-- Add FK from variants to images now that both tables exist
ALTER TABLE shop_product_variants
    ADD CONSTRAINT fk_variant_image
    FOREIGN KEY (image_id) REFERENCES shop_product_images(id)
    ON DELETE SET NULL
    DEFERRABLE INITIALLY DEFERRED;
