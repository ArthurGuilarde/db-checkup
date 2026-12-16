-- Dados de exemplo gerados (determinísticos o bastante para testes).
INSERT INTO categories (name) VALUES ('books'), ('games'), ('tools'), ('garden'), ('kitchen');
INSERT INTO categories (name, parent_id) VALUES ('board games', 2), ('video games', 2);

INSERT INTO customers (name, email, city, created_at)
SELECT 'Customer ' || g, 'customer' || g || '@example.com',
       (ARRAY['Sao Paulo', 'Recife', 'Curitiba', 'Lisboa', 'Porto'])[1 + g % 5],
       now() - (g || ' minutes')::interval
FROM generate_series(1, 5000) AS g;

INSERT INTO products (category_id, sku, name, price, stock)
SELECT 1 + g % 7, 'SKU-' || lpad(g::text, 5, '0'), 'Product ' || g, (g % 200) + 0.99, g % 50
FROM generate_series(1, 1000) AS g;

INSERT INTO orders (customer_id, status, created_at)
SELECT 1 + g % 5000, (ARRAY['new', 'paid', 'shipped', 'cancelled'])[1 + g % 4],
       now() - (g || ' seconds')::interval
FROM generate_series(1, 20000) AS g;

INSERT INTO order_items (order_id, product_id, quantity, unit_price)
SELECT o.id, 1 + (o.id + k * 331) % 1000, 1 + k, 9.90
FROM orders AS o CROSS JOIN generate_series(1, 3) AS k;

INSERT INTO audit_log (actor, action)
SELECT 'user' || g % 10, 'login' FROM generate_series(1, 2000) AS g;

ANALYZE;
-- zera as estatísticas para os índices de exemplo começarem "sem uso"
SELECT pg_stat_reset();

CREATE TABLE testenv_ready (ok integer);
INSERT INTO testenv_ready VALUES (1);
