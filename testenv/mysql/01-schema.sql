-- Esquema de exemplo (loja) para o MySQL 8 do ambiente de teste.
-- As mesmas situações do PostgreSQL:
--   * chaves estrangeiras entre todas as tabelas (diagrama ER);
--   * idx_customers_created_at: índice que nenhuma consulta usa (índice sem uso);
--   * idx_orders_customer_dup: duplica idx_orders_customer (índice duplicado);
--   * idx_orders_status: coberto por idx_orders_status_created, que começa pela mesma coluna (índice redundante);
--   * audit_log sem chave primária.
-- No InnoDB toda FK ganha índice, então não há "FK sem índice" aqui.
USE shop;

CREATE TABLE categories (
    id          INT AUTO_INCREMENT PRIMARY KEY,
    name        VARCHAR(100) NOT NULL UNIQUE,
    parent_id   INT NULL,
    CONSTRAINT fk_categories_parent FOREIGN KEY (parent_id) REFERENCES categories (id)
) ENGINE = InnoDB;

CREATE TABLE customers (
    id          BIGINT AUTO_INCREMENT PRIMARY KEY,
    name        VARCHAR(200) NOT NULL,
    email       VARCHAR(200) NOT NULL UNIQUE,
    city        VARCHAR(100),
    created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_customers_created_at (created_at)
) ENGINE = InnoDB;

CREATE TABLE products (
    id           BIGINT AUTO_INCREMENT PRIMARY KEY,
    category_id  INT NOT NULL,
    sku          VARCHAR(20) NOT NULL UNIQUE,
    name         VARCHAR(200) NOT NULL,
    price        DECIMAL(10, 2) NOT NULL,
    stock        INT NOT NULL DEFAULT 0,
    INDEX idx_products_category (category_id),
    CONSTRAINT fk_products_category FOREIGN KEY (category_id) REFERENCES categories (id)
) ENGINE = InnoDB;

CREATE TABLE orders (
    id           BIGINT AUTO_INCREMENT PRIMARY KEY,
    customer_id  BIGINT NOT NULL,
    status       VARCHAR(20) NOT NULL DEFAULT 'new',
    created_at   DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    INDEX idx_orders_customer (customer_id),
    INDEX idx_orders_customer_dup (customer_id),
    INDEX idx_orders_status (status),
    INDEX idx_orders_status_created (status, created_at),
    CONSTRAINT fk_orders_customer FOREIGN KEY (customer_id) REFERENCES customers (id)
) ENGINE = InnoDB;

CREATE TABLE order_items (
    order_id     BIGINT NOT NULL,
    product_id   BIGINT NOT NULL,
    quantity     INT NOT NULL,
    unit_price   DECIMAL(10, 2) NOT NULL,
    PRIMARY KEY (order_id, product_id),
    CONSTRAINT fk_items_order FOREIGN KEY (order_id) REFERENCES orders (id) ON DELETE CASCADE,
    CONSTRAINT fk_items_product FOREIGN KEY (product_id) REFERENCES products (id)
) ENGINE = InnoDB;

CREATE TABLE audit_log (
    happened_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    actor        VARCHAR(100),
    action       VARCHAR(100) NOT NULL
) ENGINE = InnoDB;
