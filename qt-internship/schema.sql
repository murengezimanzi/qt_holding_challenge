-- ----------
-- Star schema for the QT Holding transaction warehouse.
--
-- I chose a classic star over a snowflake because the dimension tables
-- are small (3–5 rows each) and the simpler join path makes ad-hoc SQL
-- easier to write without sacrificing any query performance.
--
-- dim_date is pre-populated for the full date range so time-series
-- aggregations never need to touch the fact table for calendar logic.
--
-- Rejected records land in quarantine_transactions with a structured
-- rejection_reason code rather than being silently dropped, so they
-- can be audited and re-processed once the upstream issue is fixed.


CREATE TABLE IF NOT EXISTS dim_date (
    date_key     INTEGER    PRIMARY KEY,  -- YYYYMMDD
    full_date    DATE       NOT NULL,
    year         SMALLINT   NOT NULL,
    quarter      TINYINT    NOT NULL,
    month        TINYINT    NOT NULL,
    month_name   VARCHAR(9) NOT NULL,
    week_of_year TINYINT    NOT NULL,
    day_of_week  TINYINT    NOT NULL,    -- 0=Mon, 6=Sun
    day_name     VARCHAR(9) NOT NULL,
    is_weekend   BOOLEAN    NOT NULL
);


CREATE TABLE IF NOT EXISTS dim_channel (
    channel_key  INTEGER    PRIMARY KEY,
    channel_name VARCHAR(30) NOT NULL UNIQUE
);

INSERT INTO dim_channel VALUES
    (1, 'Web'),
    (2, 'Mobile App'),
    (3, 'Partner Marketplace')
ON CONFLICT DO NOTHING;


CREATE TABLE IF NOT EXISTS dim_product (
    product_key      INTEGER    PRIMARY KEY,
    product_category VARCHAR(30) NOT NULL UNIQUE
);

INSERT INTO dim_product VALUES
    (1, 'Electronics'),
    (2, 'Apparel'),
    (3, 'Home'),
    (4, 'Grocery'),
    (5, 'Beauty')
ON CONFLICT DO NOTHING;


CREATE TABLE IF NOT EXISTS dim_payment (
    payment_key    INTEGER    PRIMARY KEY,
    payment_method VARCHAR(20) NOT NULL UNIQUE
);

INSERT INTO dim_payment VALUES
    (1, 'Card'),
    (2, 'Wallet'),
    (3, 'BankTransfer')
ON CONFLICT DO NOTHING;


CREATE TABLE IF NOT EXISTS fact_transactions (
    transaction_id  VARCHAR(10)   PRIMARY KEY,
    date_key        INTEGER       NOT NULL REFERENCES dim_date(date_key),
    order_timestamp TIMESTAMP     NOT NULL,
    channel_key     INTEGER       NOT NULL REFERENCES dim_channel(channel_key),
    product_key     INTEGER       NOT NULL REFERENCES dim_product(product_key),
    payment_key     INTEGER       NOT NULL REFERENCES dim_payment(payment_key),
    customer_id     VARCHAR(10)   NOT NULL,
    quantity        TINYINT       NOT NULL CHECK (quantity > 0),
    amount          DECIMAL(10,2) NOT NULL CHECK (amount > 0),
    status          VARCHAR(15)   NOT NULL,
    loaded_at       TIMESTAMP     NOT NULL DEFAULT CURRENT_TIMESTAMP
);


-- Every rejected record lands here instead of being silently dropped.
-- The rejection_reason code is structured so batches can be grouped
-- by fix type when re-processing.
CREATE TABLE IF NOT EXISTS quarantine_transactions (
    quarantine_id      INTEGER  PRIMARY KEY,
    raw_transaction_id VARCHAR,
    raw_timestamp      VARCHAR,
    raw_channel        VARCHAR,
    raw_product        VARCHAR,
    raw_quantity       VARCHAR,
    raw_amount         VARCHAR,
    raw_payment        VARCHAR,
    raw_customer_id    VARCHAR,
    raw_status         VARCHAR,
    rejection_reason   VARCHAR(100) NOT NULL,
    rejection_detail   VARCHAR(255),
    quarantined_at     TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);


CREATE SEQUENCE IF NOT EXISTS run_id_seq START 1;

CREATE TABLE IF NOT EXISTS etl_run_log (
    run_id           INTEGER   PRIMARY KEY DEFAULT nextval('run_id_seq'),
    run_started_at   TIMESTAMP NOT NULL,
    run_finished_at  TIMESTAMP,
    source_file      VARCHAR(255),
    rows_read        INTEGER,
    rows_loaded      INTEGER,
    rows_quarantined INTEGER,
    rows_deduplicated INTEGER,
    status           VARCHAR(10),
    error_message    VARCHAR(500)
);