-- Esquema de exemplo (loja) para o PostgreSQL 17 do ambiente de teste.
-- Situações de propósito, para os diagnósticos acharem algo:
--   * chaves estrangeiras entre todas as tabelas (diagrama ER);
--   * idx_customers_created_at: índice que nenhuma consulta usa (índice sem uso);
--   * idx_orders_customer_dup: duplica idx_orders_customer (índice duplicado);
--   * idx_orders_status: coberto por idx_orders_status_created, que começa pela mesma coluna (índice redundante);
--   * order_items sem índice na FK product_id (FK sem índice);
--   * audit_log sem chave primária.
CREATE EXTENSION IF NOT EXISTS pg_stat_statements;

CREATE TABLE categories (
    id          serial PRIMARY KEY,
    name        text NOT NULL UNIQUE,
    parent_id   integer REFERENCES categories (id)
);

CREATE TABLE customers (
    id          bigserial PRIMARY KEY,
    name        text NOT NULL,
    email       text NOT NULL UNIQUE,
    city        text,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_customers_created_at ON customers (created_at);

CREATE TABLE products (
    id           bigserial PRIMARY KEY,
    category_id  integer NOT NULL REFERENCES categories (id),
    sku          text NOT NULL UNIQUE,
    name         text NOT NULL,
    price        numeric(10, 2) NOT NULL,
    stock        integer NOT NULL DEFAULT 0
);
CREATE INDEX idx_products_category ON products (category_id);

CREATE TABLE orders (
    id           bigserial PRIMARY KEY,
    customer_id  bigint NOT NULL REFERENCES customers (id),
    status       text NOT NULL DEFAULT 'new',
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX idx_orders_customer ON orders (customer_id);
CREATE INDEX idx_orders_customer_dup ON orders (customer_id);
CREATE INDEX idx_orders_status ON orders (status);
CREATE INDEX idx_orders_status_created ON orders (status, created_at);

CREATE TABLE order_items (
    order_id     bigint NOT NULL REFERENCES orders (id) ON DELETE CASCADE,
    product_id   bigint NOT NULL REFERENCES products (id),
    quantity     integer NOT NULL,
    unit_price   numeric(10, 2) NOT NULL,
    PRIMARY KEY (order_id, product_id)
);

CREATE TABLE audit_log (
    happened_at  timestamptz NOT NULL DEFAULT now(),
    actor        text,
    action       text NOT NULL
);
