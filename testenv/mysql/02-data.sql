-- Dados de exemplo gerados com CTE recursiva (o MySQL não tem generate_series).
USE shop;
SET SESSION cte_max_recursion_depth = 100000;

INSERT INTO categories (name) VALUES ('books'), ('games'), ('tools'), ('garden'), ('kitchen');
INSERT INTO categories (name, parent_id) VALUES ('board games', 2), ('video games', 2);

INSERT INTO customers (name, email, city, created_at)
WITH RECURSIVE seq (n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM seq WHERE n < 5000)
SELECT CONCAT('Customer ', n), CONCAT('customer', n, '@example.com'),
       ELT(1 + n % 5, 'Sao Paulo', 'Recife', 'Curitiba', 'Lisboa', 'Porto'),
       NOW() - INTERVAL n MINUTE
FROM seq;

INSERT INTO products (category_id, sku, name, price, stock)
WITH RECURSIVE seq (n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM seq WHERE n < 1000)
SELECT 1 + n % 7, CONCAT('SKU-', LPAD(n, 5, '0')), CONCAT('Product ', n), (n % 200) + 0.99, n % 50
FROM seq;

INSERT INTO orders (customer_id, status, created_at)
WITH RECURSIVE seq (n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM seq WHERE n < 20000)
SELECT 1 + n % 5000, ELT(1 + n % 4, 'new', 'paid', 'shipped', 'cancelled'), NOW() - INTERVAL n SECOND
FROM seq;

INSERT INTO order_items (order_id, product_id, quantity, unit_price)
WITH RECURSIVE k (n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM k WHERE n < 3)
SELECT o.id, 1 + (o.id + k.n * 331) % 1000, 1 + k.n, 9.90
FROM orders AS o CROSS JOIN k;

INSERT INTO audit_log (actor, action)
WITH RECURSIVE seq (n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM seq WHERE n < 2000)
SELECT CONCAT('user', n % 10), 'login' FROM seq;

ANALYZE TABLE categories, customers, products, orders, order_items, audit_log;

CREATE TABLE testenv_ready (ok INT);
INSERT INTO testenv_ready VALUES (1);
