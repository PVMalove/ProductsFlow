CREATE EXTENSION pg_stat_statements;
INSERT INTO catalog_product_cards
(product_id, name, description, category, status, price, created_at_utc,
 owner_id, owner_role, owner_is_active, available_stock, total_sold_count)
SELECT lpad(to_hex(i),32,'0')::uuid, 'Product '||i, repeat('description ', 16),
 'Tools', 'active', 1 + i / 100.0, '2026-01-01'::timestamptz + i * interval '1 second',
 md5((i%500)::text)::uuid, 'seller', true, i%20, i%40
FROM generate_series(1,50000) i;
ANALYZE catalog_product_cards;
