const express = require('express');
const { Pool } = require('pg');
const path = require('path');
require('dotenv').config({ path: path.join(__dirname, 'ignore/.env') });

const app = express();

const pool = new Pool({
  host:     process.env.DB_HOST,
  port:     process.env.DB_PORT,
  database: process.env.DB_NAME,
  user:     process.env.DB_USER,
  password: process.env.DB_PASSWORD,
});

app.use(express.static(path.join(__dirname)));

app.get('/api/data', async (req, res) => {
  const table = req.query.table;
  if (!table || !/^[a-zA-Z_][a-zA-Z0-9_]*$/.test(table)) {
    return res.status(400).json({ error: 'Invalid or missing table name' });
  }

  try {
    const result = await pool.query(`SELECT * FROM ${table} LIMIT 500`);
    res.json({ columns: result.fields.map(f => f.name), rows: result.rows });
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

app.get('/api/tables', async (req, res) => {
  try {
    const result = await pool.query(
      `SELECT table_name FROM information_schema.tables
       WHERE table_schema = 'public' ORDER BY table_name`
    );
    res.json(result.rows.map(r => r.table_name));
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

// ── Stock pivot endpoint ────────────────────────────────────────────────────
// Returns:
//   shops  : [{ id, name, currency }]
//   rows   : [{ product_title, vendor, variant_title,
//               stock: { [shop_id]: { qty, price } | null } }]
app.get('/api/stock', async (req, res) => {
  try {
    // 1. All shops
    const shopsResult = await pool.query(
      `SELECT id, name, currency FROM shops ORDER BY name`
    );
    const shops = shopsResult.rows;

    // 2. Every (product × variant) row for every shop, including shops where
    //    the variant is absent (LEFT JOIN so we still see the variant).
    //    We union-find all unique variants globally by matching on
    //    (product_handle, coalesced variant title / options).
    const dataResult = await pool.query(`
      SELECT
        p.handle          AS product_handle,
        p.title           AS product_title,
        p.product_type,
        p.vendor,
        COALESCE(v.title, 'Default')   AS variant_title,
        COALESCE(v.option1, '')        AS option1,
        COALESCE(v.option2, '')        AS option2,
        COALESCE(v.option3, '')        AS option3,
        v.price,
        v.inventory_quantity           AS qty,
        s.id                           AS shop_id
      FROM products p
      -- All shops that carry this product
      JOIN shop_products sp  ON sp.product_handle = p.handle
      JOIN shops          s  ON s.id = sp.shop_id
      -- Variants for that shop×product (may be absent)
      LEFT JOIN shop_product_variants v
             ON v.shop_id = sp.shop_id
            AND v.product_handle = sp.product_handle
      ORDER BY p.title, variant_title, s.name
    `);

    // 3. Pivot in JS: key = "product_handle||variant_title"
    const rowMap = new Map();   // key → pivot row
    const shopIds = shops.map(s => s.id);

    for (const r of dataResult.rows) {
      const key = `${r.product_handle}||${r.variant_title}`;

      if (!rowMap.has(key)) {
        const stock = {};
        shopIds.forEach(id => { stock[id] = null; });
        rowMap.set(key, {
          product_handle: r.product_handle,
          product_title:  r.product_title,
          product_type:   r.product_type,
          vendor:         r.vendor,
          variant_title:  r.variant_title,
          stock,
        });
      }

      if (r.price !== null || r.qty !== null) {
        rowMap.get(key).stock[r.shop_id] = {
          qty:   r.qty   ?? 'N/A',
          price: r.price ?? 'N/A',
        };
      }
    }

    res.json({ shops, rows: [...rowMap.values()] });
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

// ── Product detail endpoint ─────────────────────────────────────────────────
// GET /api/product/:handle
// Returns full product detail: description, variants per shop, images
app.get('/api/product/:handle', async (req, res) => {
  const handle = req.params.handle;
  try {
    // Base product info
    const prodResult = await pool.query(
      `SELECT handle, title, body_html, vendor, product_type FROM products WHERE handle = $1`,
      [handle]
    );
    if (prodResult.rows.length === 0) return res.status(404).json({ error: 'Product not found' });
    const product = prodResult.rows[0];

    // All shops
    const shopsResult = await pool.query(`SELECT id, name, currency FROM shops ORDER BY name`);
    const shops = shopsResult.rows;

    // Variants per shop
    const varResult = await pool.query(`
      SELECT
        v.title          AS variant_title,
        v.sku,
        v.option1, v.option2, v.option3,
        v.price,
        v.compare_at_price,
        v.inventory_quantity AS qty,
        v.weight, v.weight_unit,
        v.image_id,
        s.id   AS shop_id,
        s.name AS shop_name
      FROM shop_product_variants v
      JOIN shops s ON s.id = v.shop_id
      WHERE v.product_handle = $1
      ORDER BY v.title, s.name
    `, [handle]);

    // Pivot variants: key = variant_title
    const varMap = new Map();
    for (const r of varResult.rows) {
      if (!varMap.has(r.variant_title)) {
        varMap.set(r.variant_title, {
          variant_title: r.variant_title,
          sku:           r.sku,
          option1: r.option1, option2: r.option2, option3: r.option3,
          weight: r.weight, weight_unit: r.weight_unit,
          image_id: r.image_id,   // first shop's image_id wins; good enough for display
          shops: {},
        });
      }
      varMap.get(r.variant_title).shops[r.shop_id] = {
        qty:              r.qty,
        price:            r.price,
        compare_at_price: r.compare_at_price,
        shop_name:        r.shop_name,
      };
    }

    // Images (deduplicated across shops — take first src per position)
    const imgResult = await pool.query(`
      SELECT DISTINCT ON (position, src) id, src, alt, width, height, position, variant_ids
      FROM shop_product_images
      WHERE product_handle = $1
      ORDER BY position, src
    `, [handle]);

    res.json({
      product,
      shops,
      variants: [...varMap.values()],
      images:   imgResult.rows,
    });
  } catch (err) {
    res.status(500).json({ error: err.message });
  }
});

const PORT = process.env.PORT;
app.listen(PORT, () => console.log(`Server running at http://localhost:${PORT}/stock.html`));
