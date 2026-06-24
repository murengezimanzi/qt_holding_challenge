-- ---------------------
-- Ten analytical queries against the QT Holding star schema.
-- All GMV metrics use completed transactions only — refunded and failed
-- orders are excluded from revenue figures.
--
-- Queries:
--   Q1  Overall KPIs
--   Q2  Monthly GMV with MoM growth
--   Q3  Weekly GMV with WoW growth
--   Q4  Channel mix
--   Q5  Product category mix
--   Q6  Payment method mix
--   Q7  Status breakdown
--   Q8  Day-of-week pattern (the Saturday spike)
--   Q9  Top 10 customers by GMV
--   Q10 Refund rate by channel


-- Q1: Overall KPIs
-- Single-row summary for the dashboard header.
WITH completed AS (
    SELECT amount, customer_id
    FROM fact_transactions
    WHERE status = 'completed'
)
SELECT
    COUNT(*)                                            AS total_transactions,
    ROUND(SUM(amount), 2)                               AS total_gmv,
    ROUND(AVG(amount), 2)                               AS avg_order_value,
    COUNT(DISTINCT customer_id)                         AS unique_customers,
    ROUND(SUM(amount) / COUNT(DISTINCT customer_id), 2) AS revenue_per_customer
FROM completed;


-- Q2: Monthly GMV with month-over-month growth
-- LAG() compares each month to the prior month.
WITH monthly AS (
    SELECT
        d.year,
        d.month,
        d.month_name,
        CONCAT(d.year, '-', LPAD(CAST(d.month AS VARCHAR), 2, '0')) AS year_month,
        COUNT(f.transaction_id) AS transactions,
        ROUND(SUM(f.amount), 2) AS gmv,
        ROUND(AVG(f.amount), 2) AS aov
    FROM fact_transactions f
    JOIN dim_date d ON f.date_key = d.date_key
    WHERE f.status = 'completed'
    GROUP BY d.year, d.month, d.month_name
)
SELECT
    year_month,
    month_name,
    year,
    transactions,
    gmv,
    aov,
    LAG(gmv) OVER (ORDER BY year, month) AS prev_month_gmv,
    ROUND(
        (gmv - LAG(gmv) OVER (ORDER BY year, month))
        / NULLIF(LAG(gmv) OVER (ORDER BY year, month), 0) * 100
    , 2) AS mom_growth_pct
FROM monthly
ORDER BY year, month;


-- Q3: Weekly GMV with week-over-week growth
-- WoW smooths out the within-week seasonality that makes daily numbers noisy.
WITH weekly AS (
    SELECT
        d.year,
        d.week_of_year,
        CONCAT(d.year, '-W', LPAD(CAST(d.week_of_year AS VARCHAR), 2, '0')) AS iso_week,
        MIN(d.full_date)              AS week_start,
        COUNT(f.transaction_id)       AS transactions,
        ROUND(SUM(f.amount), 2)       AS gmv,
        ROUND(AVG(f.amount), 2)       AS aov,
        COUNT(DISTINCT f.customer_id) AS unique_customers
    FROM fact_transactions f
    JOIN dim_date d ON f.date_key = d.date_key
    WHERE f.status = 'completed'
    GROUP BY d.year, d.week_of_year
)
SELECT
    iso_week,
    week_start,
    transactions,
    gmv,
    aov,
    unique_customers,
    ROUND(
        (gmv - LAG(gmv) OVER (ORDER BY year, week_of_year))
        / NULLIF(LAG(gmv) OVER (ORDER BY year, week_of_year), 0) * 100
    , 2) AS wow_gmv_growth_pct,
    ROUND(
        (transactions - LAG(transactions) OVER (ORDER BY year, week_of_year))
        / NULLIF(LAG(transactions) OVER (ORDER BY year, week_of_year), 0.0) * 100
    , 2) AS wow_txn_growth_pct
FROM weekly
ORDER BY year, week_of_year;


-- Q4: Channel mix
-- SUM() OVER() gives share of total without a subquery.
WITH channel_stats AS (
    SELECT
        c.channel_name,
        COUNT(f.transaction_id)         AS transactions,
        ROUND(SUM(f.amount), 2)         AS gmv,
        ROUND(AVG(f.amount), 2)         AS aov,
        COUNT(DISTINCT f.customer_id)   AS unique_customers
    FROM fact_transactions f
    JOIN dim_channel c ON f.channel_key = c.channel_key
    WHERE f.status = 'completed'
    GROUP BY c.channel_name
)
SELECT
    channel_name,
    transactions,
    gmv,
    aov,
    unique_customers,
    ROUND(transactions * 100.0 / SUM(transactions) OVER (), 2) AS txn_share_pct,
    ROUND(gmv          * 100.0 / SUM(gmv)          OVER (), 2) AS gmv_share_pct
FROM channel_stats
ORDER BY gmv DESC;


-- Q5: Product category mix
WITH cat_stats AS (
    SELECT
        p.product_category,
        COUNT(f.transaction_id) AS transactions,
        ROUND(SUM(f.amount), 2) AS gmv,
        ROUND(AVG(f.amount), 2) AS aov,
        SUM(f.quantity)         AS total_units
    FROM fact_transactions f
    JOIN dim_product p ON f.product_key = p.product_key
    WHERE f.status = 'completed'
    GROUP BY p.product_category
)
SELECT
    product_category,
    transactions,
    total_units,
    gmv,
    aov,
    ROUND(transactions * 100.0 / SUM(transactions) OVER (), 2) AS txn_share_pct,
    ROUND(gmv          * 100.0 / SUM(gmv)          OVER (), 2) AS gmv_share_pct,
    RANK() OVER (ORDER BY gmv DESC)                             AS gmv_rank
FROM cat_stats
ORDER BY gmv DESC;


-- Q6: Payment method mix
SELECT
    pm.payment_method,
    COUNT(f.transaction_id)                                        AS transactions,
    ROUND(SUM(f.amount), 2)                                        AS gmv,
    ROUND(AVG(f.amount), 2)                                        AS aov,
    ROUND(COUNT(*) * 100.0 / SUM(COUNT(*)) OVER (), 2)            AS txn_share_pct
FROM fact_transactions f
JOIN dim_payment pm ON f.payment_key = pm.payment_key
WHERE f.status = 'completed'
GROUP BY pm.payment_method
ORDER BY transactions DESC;


-- Q7: Status breakdown
SELECT
    status,
    COUNT(*)                                                        AS transactions,
    ROUND(SUM(amount), 2)                                           AS gross_amount,
    ROUND(COUNT(*) * 100.0 / SUM(COUNT(*)) OVER (), 2)             AS pct_of_total
FROM fact_transactions
GROUP BY status
ORDER BY transactions DESC;


-- Q8: Day-of-week GMV pattern
-- Saturday runs ~45% above the average day. The pct_vs_avg_day column
-- makes that easy to spot without eyeballing the raw numbers.
WITH dow_stats AS (
    SELECT
        d.day_of_week,
        d.day_name,
        d.is_weekend,
        COUNT(f.transaction_id) AS transactions,
        ROUND(SUM(f.amount), 2) AS gmv,
        ROUND(AVG(f.amount), 2) AS aov
    FROM fact_transactions f
    JOIN dim_date d ON f.date_key = d.date_key
    WHERE f.status = 'completed'
    GROUP BY d.day_of_week, d.day_name, d.is_weekend
)
SELECT
    day_name,
    is_weekend,
    transactions,
    gmv,
    aov,
    ROUND(gmv * 100.0 / SUM(gmv) OVER (), 2)              AS gmv_share_pct,
    RANK() OVER (ORDER BY gmv DESC)                        AS gmv_rank,
    ROUND((gmv - AVG(gmv) OVER()) / AVG(gmv) OVER() * 100, 1) AS pct_vs_avg_day
FROM dow_stats
ORDER BY day_of_week;


-- Q9: Top 10 customers by lifetime GMV
WITH customer_stats AS (
    SELECT
        f.customer_id,
        COUNT(f.transaction_id) AS orders,
        ROUND(SUM(f.amount), 2) AS total_spent,
        ROUND(AVG(f.amount), 2) AS avg_order_value,
        MIN(d.full_date)        AS first_order,
        MAX(d.full_date)        AS last_order
    FROM fact_transactions f
    JOIN dim_date d ON f.date_key = d.date_key
    WHERE f.status = 'completed'
    GROUP BY f.customer_id
)
SELECT
    customer_id,
    orders,
    total_spent,
    avg_order_value,
    first_order,
    last_order,
    ROUND(PERCENT_RANK() OVER (ORDER BY total_spent) * 100, 1) AS spend_percentile
FROM customer_stats
ORDER BY total_spent DESC
LIMIT 10;


-- Q10: Refund and failure rates by channel
-- Uniform rates across channels suggest the issue is product/fulfilment-wide
-- rather than channel-specific — useful framing for leadership.
WITH channel_status AS (
    SELECT
        c.channel_name,
        f.status,
        COUNT(*) AS cnt
    FROM fact_transactions f
    JOIN dim_channel c ON f.channel_key = c.channel_key
    GROUP BY c.channel_name, f.status
),
pivoted AS (
    SELECT
        channel_name,
        SUM(CASE WHEN status = 'completed' THEN cnt ELSE 0 END) AS completed,
        SUM(CASE WHEN status = 'refunded'  THEN cnt ELSE 0 END) AS refunded,
        SUM(CASE WHEN status = 'failed'    THEN cnt ELSE 0 END) AS failed,
        SUM(cnt) AS total
    FROM channel_status
    GROUP BY channel_name
)
SELECT
    channel_name,
    completed,
    refunded,
    failed,
    total,
    ROUND(refunded * 100.0 / total, 2) AS refund_rate_pct,
    ROUND(failed   * 100.0 / total, 2) AS failure_rate_pct
FROM pivoted
ORDER BY refund_rate_pct DESC;