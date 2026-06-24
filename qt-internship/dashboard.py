"""
Streamlit analytics dashboard backed by the DuckDB warehouse.

Run with:  streamlit run dashboard.py
Requires:  qt_holding.duckdb in the same directory (run etl_pipeline.py first).

Layout:
  - Sidebar: year and channel filters
  - KPI row: GMV, transactions, AOV, unique customers, revenue per customer
  - Weekly trend: GMV area chart + WoW growth bars on a dual axis
  - Channel & category mix: donut + horizontal bar
  - Day-of-week pattern: bar chart with weekend highlight + insight callout
  - Operational health: status donut, refund rates, payment method split
  - Data quality: pipeline yield + quarantine breakdown
"""

import duckdb
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st

st.set_page_config(
    page_title="QT Holding — Transaction Analytics",
    page_icon="📊",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Palette: deep navy base, electric teal accent, warm amber highlight
# Chosen to feel like a fintech product, not a generic BI demo
NAVY    = "#0D1B2A"
TEAL    = "#00C8B4"
AMBER   = "#F4A417"
SLATE   = "#3D5A80"
MUTED   = "#8DA3B0"
WHITE   = "#F0F4F8"
RED     = "#E63946"
GREEN   = "#2DC653"

CHANNEL_COLORS  = {"Web": TEAL, "Mobile App": SLATE, "Partner Marketplace": AMBER}
PRODUCT_COLORS  = [TEAL, SLATE, AMBER, "#6B4C9A", "#2DC653"]
DOW_COLORS      = [SLATE]*5 + [TEAL, AMBER]   # weekdays muted, weekend highlighted
STATUS_COLORS   = {"completed": GREEN, "refunded": AMBER, "failed": RED}

st.markdown("""
<style>
  /* Base */
  [data-testid="stAppViewContainer"] { background: #0D1B2A; }
  [data-testid="stSidebar"]          { background: #0D1B2A; border-right: 1px solid #1E3A4A; }
  .block-container { padding-top: 1.5rem; padding-bottom: 2rem; }

  /* KPI cards */
  .kpi-card {
    background: #102235;
    border: 1px solid #1E3A4A;
    border-radius: 10px;
    padding: 1.25rem 1.5rem;
    text-align: center;
  }
  .kpi-label  { color: #8DA3B0; font-size: 0.72rem; letter-spacing: 0.12em;
                text-transform: uppercase; margin-bottom: 0.35rem; }
  .kpi-value  { color: #F0F4F8; font-size: 1.85rem; font-weight: 700; line-height: 1; }
  .kpi-delta  { color: #00C8B4; font-size: 0.8rem; margin-top: 0.3rem; }
  .kpi-delta-neg { color: #E63946; font-size: 0.8rem; margin-top: 0.3rem; }

  /* Section headers */
  .section-header {
    color: #8DA3B0;
    font-size: 0.68rem;
    letter-spacing: 0.15em;
    text-transform: uppercase;
    border-bottom: 1px solid #1E3A4A;
    padding-bottom: 0.5rem;
    margin-bottom: 1rem;
    margin-top: 1.5rem;
  }

  /* Insight callout */
  .insight-box {
    background: linear-gradient(135deg, #0D2A1E 0%, #0D2234 100%);
    border-left: 3px solid #00C8B4;
    border-radius: 0 8px 8px 0;
    padding: 1rem 1.25rem;
    margin-bottom: 1rem;
  }
  .insight-title { color: #00C8B4; font-weight: 600; font-size: 0.9rem;
                   letter-spacing: 0.05em; margin-bottom: 0.4rem; }
  .insight-body  { color: #C5D5DE; font-size: 0.85rem; line-height: 1.6; }

  /* Streamlit element overrides */
  h1, h2, h3 { color: #F0F4F8 !important; }
  p, label    { color: #C5D5DE !important; }
  [data-testid="stMetricValue"] { color: #F0F4F8 !important; }
  .stSelectbox label { color: #8DA3B0 !important; }
  [data-testid="stMarkdownContainer"] p { color: #C5D5DE; }
</style>
""", unsafe_allow_html=True)

@st.cache_resource
def get_connection():
    import os
    db = os.path.join(os.path.dirname(os.path.abspath(__file__)), "qt_holding.duckdb")
    return duckdb.connect(db, read_only=True)

@st.cache_data(ttl=300)
def q(sql: str) -> pd.DataFrame:
    return get_connection().execute(sql).fetchdf()

with st.sidebar:
    st.markdown("### 📊 QT Holding")
    st.markdown("<p style='color:#8DA3B0;font-size:0.8rem;'>Transaction Analytics</p>",
                unsafe_allow_html=True)
    st.divider()

    # Year filter
    years = q("SELECT DISTINCT year FROM dim_date ORDER BY year")["year"].tolist()
    year_options = ["All years"] + [str(y) for y in years]
    selected_year = st.selectbox("Year", year_options)

    # Channel filter
    channels = ["All channels"] + q(
        "SELECT channel_name FROM dim_channel ORDER BY channel_name"
    )["channel_name"].tolist()
    selected_channel = st.selectbox("Channel", channels)

    st.divider()
    st.markdown(
        "<p style='color:#8DA3B0;font-size:0.75rem;'>Completed transactions only<br>"
        "for all GMV metrics.</p>", unsafe_allow_html=True
    )

    # ETL run info
    run = q("SELECT run_started_at, rows_loaded, rows_quarantined FROM etl_run_log LIMIT 1")
    if not run.empty:
        st.markdown(
            f"<p style='color:#8DA3B0;font-size:0.72rem;margin-top:1rem;'>"
            f"Last ETL: {str(run['run_started_at'].iloc[0])[:16]}<br>"
            f"Loaded: {run['rows_loaded'].iloc[0]:,} rows<br>"
            f"Quarantined: {run['rows_quarantined'].iloc[0]:,} rows</p>",
            unsafe_allow_html=True
        )

year_filter = (
    f"AND d.year = {int(selected_year)}" if selected_year != "All years" else ""
)
ch_name = selected_channel if selected_channel != "All channels" else None
channel_filter = (
    f"AND c.channel_name = '{ch_name}'" if ch_name else ""
)

BASE_WHERE = f"""
    f.status = 'completed'
    {year_filter}
    {channel_filter}
"""

# HEADER
st.markdown(
    "<h1 style='font-size:1.6rem;margin-bottom:0;'>Transaction Analytics</h1>",
    unsafe_allow_html=True
)
st.markdown(
    f"<p style='color:#8DA3B0;font-size:0.82rem;margin-top:0.2rem;'>"
    f"{'All years' if selected_year=='All years' else selected_year}  ·  "
    f"{'All channels' if selected_channel=='All channels' else selected_channel}  ·  "
    f"Completed transactions only</p>",
    unsafe_allow_html=True
)

# KPI CARDS
kpi_df = q(f"""
    SELECT
        COUNT(*)                                            AS txns,
        ROUND(SUM(f.amount), 2)                            AS gmv,
        ROUND(AVG(f.amount), 2)                            AS aov,
        COUNT(DISTINCT f.customer_id)                      AS customers,
        ROUND(SUM(f.amount)/COUNT(DISTINCT f.customer_id), 2) AS rev_per_cust
    FROM fact_transactions f
    JOIN dim_date d ON f.date_key = d.date_key
    JOIN dim_channel c ON f.channel_key = c.channel_key
    WHERE {BASE_WHERE}
""")

c1, c2, c3, c4, c5 = st.columns(5)
kpis = [
    ("Total GMV",         f"${kpi_df['gmv'].iloc[0]:,.0f}",          "Completed transactions"),
    ("Transactions",      f"{kpi_df['txns'].iloc[0]:,.0f}",           "Completed orders"),
    ("Avg Order Value",   f"${kpi_df['aov'].iloc[0]:,.2f}",           "Per completed transaction"),
    ("Unique Customers",  f"{kpi_df['customers'].iloc[0]:,.0f}",      "Distinct buyer IDs"),
    ("Rev / Customer",    f"${kpi_df['rev_per_cust'].iloc[0]:,.2f}",  "Lifetime spend"),
]
for col, (label, value, sub) in zip([c1, c2, c3, c4, c5], kpis):
    with col:
        st.markdown(f"""
        <div class="kpi-card">
          <div class="kpi-label">{label}</div>
          <div class="kpi-value">{value}</div>
          <div class="kpi-delta">{sub}</div>
        </div>""", unsafe_allow_html=True)

# WEEKLY GMV TREND
st.markdown("<div class='section-header'>Weekly GMV Trend</div>", unsafe_allow_html=True)

weekly_df = q(f"""
    WITH weekly AS (
        SELECT
            d.year, d.week_of_year,
            CONCAT(d.year, '-W', LPAD(CAST(d.week_of_year AS VARCHAR), 2, '0')) AS iso_week,
            MIN(d.full_date)            AS week_start,
            COUNT(f.transaction_id)     AS transactions,
            ROUND(SUM(f.amount), 2)     AS gmv,
            ROUND(AVG(f.amount), 2)     AS aov
        FROM fact_transactions f
        JOIN dim_date d ON f.date_key = d.date_key
        JOIN dim_channel c ON f.channel_key = c.channel_key
        WHERE {BASE_WHERE}
        GROUP BY d.year, d.week_of_year
    )
    SELECT *,
        LAG(gmv) OVER (ORDER BY year, week_of_year) AS prev_gmv,
        ROUND((gmv - LAG(gmv) OVER (ORDER BY year, week_of_year))
              / NULLIF(LAG(gmv) OVER (ORDER BY year, week_of_year), 0) * 100, 1) AS wow_pct
    FROM weekly
    ORDER BY year, week_of_year
""")

fig_trend = make_subplots(specs=[[{"secondary_y": True}]])
fig_trend.add_trace(go.Scatter(
    x=weekly_df["week_start"], y=weekly_df["gmv"],
    name="Weekly GMV", line=dict(color=TEAL, width=2),
    fill="tozeroy", fillcolor="rgba(0,200,180,0.08)",
    hovertemplate="<b>%{x|%b %d, %Y}</b><br>GMV: $%{y:,.0f}<extra></extra>"
), secondary_y=False)
fig_trend.add_trace(go.Bar(
    x=weekly_df["week_start"], y=weekly_df["wow_pct"],
    name="WoW Growth %", marker_color=[
        GREEN if v >= 0 else RED for v in weekly_df["wow_pct"].fillna(0)
    ],
    opacity=0.55,
    hovertemplate="WoW: %{y:.1f}%<extra></extra>"
), secondary_y=True)
fig_trend.update_layout(
    paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
    font=dict(color=WHITE, size=11),
    legend=dict(orientation="h", yanchor="bottom", y=1.02, bgcolor="rgba(0,0,0,0)"),
    margin=dict(l=0, r=0, t=10, b=0),
    height=260,
    hovermode="x unified",
)
fig_trend.update_xaxes(showgrid=False, color=MUTED)
fig_trend.update_yaxes(showgrid=True, gridcolor="#1E3A4A", color=MUTED,
                        tickprefix="$", secondary_y=False)
fig_trend.update_yaxes(showgrid=False, color=MUTED, ticksuffix="%", secondary_y=True)
st.plotly_chart(fig_trend, use_container_width=True)

# CHANNEL + PRODUCT MIX  (side by side)
st.markdown("<div class='section-header'>Channel &amp; Category Mix</div>",
            unsafe_allow_html=True)
col_ch, col_prod = st.columns(2)

# Channel mix
channel_df = q(f"""
    SELECT c.channel_name,
        COUNT(f.transaction_id) AS transactions,
        ROUND(SUM(f.amount), 2) AS gmv,
        ROUND(AVG(f.amount), 2) AS aov
    FROM fact_transactions f
    JOIN dim_date d    ON f.date_key    = d.date_key
    JOIN dim_channel c ON f.channel_key = c.channel_key
    WHERE {BASE_WHERE}
    GROUP BY c.channel_name ORDER BY gmv DESC
""")
with col_ch:
    fig_ch = px.pie(
        channel_df, values="gmv", names="channel_name",
        hole=0.55,
        color="channel_name",
        color_discrete_map=CHANNEL_COLORS,
        custom_data=["transactions", "aov"],
    )
    fig_ch.update_traces(
        textinfo="percent+label",
        textfont_color=WHITE,
        hovertemplate=(
            "<b>%{label}</b><br>"
            "GMV: $%{value:,.0f}<br>"
            "Share: %{percent}<br>"
            "Transactions: %{customdata[0]:,.0f}<br>"
            "AOV: $%{customdata[1]:,.2f}<extra></extra>"
        )
    )
    fig_ch.update_layout(
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color=WHITE), showlegend=False,
        margin=dict(l=0, r=0, t=0, b=0), height=240,
        annotations=[dict(text="GMV<br>by Channel", x=0.5, y=0.5,
                          font_size=12, font_color=MUTED, showarrow=False)]
    )
    st.plotly_chart(fig_ch, use_container_width=True)

# Product category mix
product_df = q(f"""
    SELECT p.product_category,
        COUNT(f.transaction_id) AS transactions,
        ROUND(SUM(f.amount), 2) AS gmv,
        ROUND(AVG(f.amount), 2) AS aov
    FROM fact_transactions f
    JOIN dim_date d    ON f.date_key    = d.date_key
    JOIN dim_product p ON f.product_key = p.product_key
    JOIN dim_channel c ON f.channel_key = c.channel_key
    WHERE {BASE_WHERE}
    GROUP BY p.product_category ORDER BY gmv DESC
""")
with col_prod:
    fig_prod = px.bar(
        product_df, x="gmv", y="product_category",
        orientation="h", color="product_category",
        color_discrete_sequence=PRODUCT_COLORS,
        custom_data=["transactions", "aov"],
        text=product_df["gmv"].apply(lambda v: f"${v/1e6:.1f}M"),
    )
    fig_prod.update_traces(
        textposition="inside", textfont_color=WHITE,
        hovertemplate=(
            "<b>%{y}</b><br>"
            "GMV: $%{x:,.0f}<br>"
            "Transactions: %{customdata[0]:,.0f}<br>"
            "AOV: $%{customdata[1]:,.2f}<extra></extra>"
        )
    )
    fig_prod.update_layout(
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color=WHITE), showlegend=False,
        margin=dict(l=0, r=0, t=0, b=0), height=240,
        xaxis=dict(showgrid=True, gridcolor="#1E3A4A", color=MUTED, tickprefix="$"),
        yaxis=dict(showgrid=False, color=MUTED, title=None,
                   categoryorder="total ascending"),
    )
    st.plotly_chart(fig_prod, use_container_width=True)

# DAY-OF-WEEK ANALYSIS + INSIGHT CALLOUT
st.markdown("<div class='section-header'>Day-of-Week Pattern</div>",
            unsafe_allow_html=True)
col_dow, col_insight = st.columns([3, 2])

dow_df = q(f"""
    WITH dow AS (
        SELECT
            d.day_of_week, d.day_name, d.is_weekend,
            COUNT(f.transaction_id) AS transactions,
            ROUND(SUM(f.amount), 2) AS gmv,
            ROUND(AVG(f.amount), 2) AS aov
        FROM fact_transactions f
        JOIN dim_date d    ON f.date_key    = d.date_key
        JOIN dim_channel c ON f.channel_key = c.channel_key
        WHERE {BASE_WHERE}
        GROUP BY d.day_of_week, d.day_name, d.is_weekend
    )
    SELECT *,
        ROUND((gmv - AVG(gmv) OVER()) / AVG(gmv) OVER() * 100, 1) AS pct_vs_avg
    FROM dow ORDER BY day_of_week
""")

with col_dow:
    bar_colors = [TEAL if row["is_weekend"] else SLATE
                  for _, row in dow_df.iterrows()]
    fig_dow = go.Figure(go.Bar(
        x=dow_df["day_name"], y=dow_df["gmv"],
        marker_color=bar_colors,
        text=dow_df["pct_vs_avg"].apply(
            lambda v: f"{'+' if v >= 0 else ''}{v:.0f}% vs avg"
        ),
        textposition="outside", textfont=dict(color=MUTED, size=10),
        hovertemplate=(
            "<b>%{x}</b><br>"
            "GMV: $%{y:,.0f}<br>"
            "vs avg day: %{text}<extra></extra>"
        )
    ))
    fig_dow.add_hline(
        y=dow_df["gmv"].mean(), line_dash="dot",
        line_color=AMBER, line_width=1,
        annotation_text="avg day",
        annotation_font_color=AMBER,
        annotation_position="top right",
    )
    fig_dow.update_layout(
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color=WHITE, size=11),
        margin=dict(l=0, r=0, t=30, b=0), height=280,
        xaxis=dict(showgrid=False, color=MUTED),
        yaxis=dict(showgrid=True, gridcolor="#1E3A4A", color=MUTED, tickprefix="$"),
    )
    st.plotly_chart(fig_dow, use_container_width=True)

with col_insight:
    # Safe lookups — filters may exclude certain days
    sat_rows = dow_df[dow_df["day_name"] == "Saturday"]
    tue_rows = dow_df[dow_df["day_name"] == "Tuesday"]
    total_gmv = dow_df["gmv"].sum()
    wknd_gmv  = dow_df[dow_df["is_weekend"]]["gmv"].sum()

    if not sat_rows.empty and total_gmv > 0:
        sat = sat_rows.iloc[0]
        tue = tue_rows.iloc[0] if not tue_rows.empty else None
        wknd_share = wknd_gmv / total_gmv * 100

        tue_html = (
            f"Tuesday is the weakest day at "
            f"<strong style='color:#E63946;'>{tue['pct_vs_avg']:.0f}% vs avg</strong>."
            if tue is not None else ""
        )

        st.markdown(f"""
        <div class="insight-box">
          <div class="insight-title">⚡ The Saturday Effect</div>
          <div class="insight-body">
            Saturday is the single highest-revenue day, generating
            <strong style='color:#00C8B4;'>${sat['gmv']/1e6:.1f}M GMV</strong>
            — <strong style='color:#00C8B4;'>+{sat['pct_vs_avg']:.0f}%</strong>
            above the average day.<br><br>
            Together, Saturday and Sunday account for
            <strong style='color:#F4A417;'>{wknd_share:.0f}%</strong>
            of weekly GMV despite being only 2 of 7 days.<br><br>
            {tue_html}
          </div>
        </div>
        <div class="insight-box" style="margin-top:0.75rem;">
          <div class="insight-title">🔧 Operational Implication</div>
          <div class="insight-body">
            Inventory replenishment, infra auto-scaling, and marketing
            pushes should be timed to peak on <strong style='color:#F4A417;'>Friday</strong>
            to capture the Saturday surge. Mid-week capacity can safely
            be scaled down.
          </div>
        </div>
        """, unsafe_allow_html=True)
    else:
        st.markdown("""
        <div class="insight-box">
          <div class="insight-title">No data</div>
          <div class="insight-body">No completed transactions match the current filters.</div>
        </div>
        """, unsafe_allow_html=True)

# OPERATIONAL METRICS ROW  (Status + Refund rates + Payment)
st.markdown("<div class='section-header'>Operational Health</div>",
            unsafe_allow_html=True)
col_s, col_r, col_p = st.columns(3)

# Status donut — all transactions (not just completed) under current filters
status_df = q(f"""
    SELECT f.status, COUNT(*) AS cnt,
        ROUND(COUNT(*)*100.0/SUM(COUNT(*)) OVER(),2) AS pct
    FROM fact_transactions f
    JOIN dim_date d    ON f.date_key    = d.date_key
    JOIN dim_channel c ON f.channel_key = c.channel_key
    WHERE true
      {year_filter}
      {channel_filter}
    GROUP BY f.status
""")

with col_s:
    st.markdown("<p style='color:#8DA3B0;font-size:0.78rem;text-align:center;"
                "letter-spacing:0.1em;text-transform:uppercase;'>Order Status</p>",
                unsafe_allow_html=True)
    fig_s = px.pie(
        status_df, values="cnt", names="status", hole=0.6,
        color="status",
        color_discrete_map=STATUS_COLORS,
    )
    fig_s.update_traces(
        textinfo="percent", textfont_color=WHITE,
        hovertemplate="<b>%{label}</b><br>%{value:,.0f} orders (%{percent})<extra></extra>"
    )
    fig_s.update_layout(
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color=WHITE), margin=dict(l=0, r=0, t=0, b=0), height=200,
        legend=dict(orientation="h", yanchor="top", y=-0.05,
                    font=dict(size=10), bgcolor="rgba(0,0,0,0)"),
        annotations=[dict(text="Status", x=0.5, y=0.5,
                          font_size=11, font_color=MUTED, showarrow=False)]
    )
    st.plotly_chart(fig_s, use_container_width=True)

# Refund rate by channel bar
refund_df = q(f"""
    WITH cs AS (
        SELECT c.channel_name, f.status, COUNT(*) AS cnt
        FROM fact_transactions f
        JOIN dim_date d    ON f.date_key    = d.date_key
        JOIN dim_channel c ON f.channel_key = c.channel_key
        WHERE true {year_filter}
        GROUP BY c.channel_name, f.status
    )
    SELECT channel_name,
        ROUND(SUM(CASE WHEN status='refunded' THEN cnt ELSE 0 END)*100.0/SUM(cnt),2) AS refund_pct,
        ROUND(SUM(CASE WHEN status='failed'   THEN cnt ELSE 0 END)*100.0/SUM(cnt),2) AS fail_pct
    FROM cs GROUP BY channel_name ORDER BY refund_pct DESC
""")
with col_r:
    st.markdown("<p style='color:#8DA3B0;font-size:0.78rem;text-align:center;"
                "letter-spacing:0.1em;text-transform:uppercase;'>Refund &amp; Failure Rates</p>",
                unsafe_allow_html=True)
    fig_r = go.Figure()
    fig_r.add_trace(go.Bar(
        x=refund_df["channel_name"], y=refund_df["refund_pct"],
        name="Refund %", marker_color=AMBER,
        hovertemplate="<b>%{x}</b><br>Refund rate: %{y:.2f}%<extra></extra>"
    ))
    fig_r.add_trace(go.Bar(
        x=refund_df["channel_name"], y=refund_df["fail_pct"],
        name="Failure %", marker_color=RED, opacity=0.7,
        hovertemplate="<b>%{x}</b><br>Failure rate: %{y:.2f}%<extra></extra>"
    ))
    fig_r.update_layout(
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color=WHITE, size=10), barmode="group",
        margin=dict(l=0, r=0, t=0, b=0), height=200,
        xaxis=dict(showgrid=False, color=MUTED, tickfont=dict(size=9)),
        yaxis=dict(showgrid=True, gridcolor="#1E3A4A", color=MUTED, ticksuffix="%"),
        legend=dict(orientation="h", yanchor="top", y=-0.1,
                    font=dict(size=10), bgcolor="rgba(0,0,0,0)"),
    )
    st.plotly_chart(fig_r, use_container_width=True)

# Payment method bar
pay_df = q(f"""
    SELECT pm.payment_method,
        COUNT(f.transaction_id) AS transactions,
        ROUND(SUM(f.amount), 2) AS gmv
    FROM fact_transactions f
    JOIN dim_date d    ON f.date_key    = d.date_key
    JOIN dim_payment pm ON f.payment_key = pm.payment_key
    JOIN dim_channel c ON f.channel_key = c.channel_key
    WHERE {BASE_WHERE}
    GROUP BY pm.payment_method ORDER BY gmv DESC
""")
with col_p:
    st.markdown("<p style='color:#8DA3B0;font-size:0.78rem;text-align:center;"
                "letter-spacing:0.1em;text-transform:uppercase;'>Payment Methods</p>",
                unsafe_allow_html=True)
    fig_p = px.bar(
        pay_df, x="payment_method", y="gmv",
        color="payment_method",
        color_discrete_sequence=[TEAL, SLATE, AMBER],
        text=pay_df["gmv"].apply(lambda v: f"${v/1e6:.1f}M"),
    )
    fig_p.update_traces(
        textposition="outside", textfont=dict(color=MUTED, size=9),
        hovertemplate="<b>%{x}</b><br>GMV: $%{y:,.0f}<extra></extra>"
    )
    fig_p.update_layout(
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color=WHITE, size=10), showlegend=False,
        margin=dict(l=0, r=0, t=0, b=0), height=200,
        xaxis=dict(showgrid=False, color=MUTED, title=None),
        yaxis=dict(showgrid=True, gridcolor="#1E3A4A", color=MUTED,
                   tickprefix="$", title=None),
    )
    st.plotly_chart(fig_p, use_container_width=True)

# DATA QUALITY SUMMARY
st.markdown("<div class='section-header'>Data Quality — Quarantine Log</div>",
            unsafe_allow_html=True)

quar_df = q("""
    SELECT rejection_reason,
        COUNT(*) AS records,
        ROUND(COUNT(*)*100.0/(SELECT COUNT(*) FROM quarantine_transactions),2) AS pct_of_rejects
    FROM quarantine_transactions
    GROUP BY rejection_reason ORDER BY records DESC
""")

col_q1, col_q2 = st.columns([2, 3])
with col_q1:
    total_q  = q("SELECT COUNT(*) AS n FROM quarantine_transactions").iloc[0,0]
    total_f  = q("SELECT COUNT(*) AS n FROM fact_transactions").iloc[0,0]
    yield_r  = total_f / (total_f + total_q) * 100
    st.markdown(f"""
    <div class="insight-box">
      <div class="insight-title">Pipeline Yield</div>
      <div class="insight-body">
        <strong style='color:#00C8B4;font-size:1.4rem;'>{yield_r:.1f}%</strong>
        of raw records loaded successfully.<br>
        <span style='color:#8DA3B0;'>{total_f:,.0f} loaded · {total_q:,.0f} quarantined</span>
      </div>
    </div>
    """, unsafe_allow_html=True)

with col_q2:
    fig_q = px.bar(
        quar_df, x="records", y="rejection_reason",
        orientation="h", color="records",
        color_continuous_scale=[[0, SLATE], [1, RED]],
        text="records",
    )
    fig_q.update_traces(
        textposition="outside", textfont=dict(color=MUTED, size=10),
        hovertemplate="<b>%{y}</b><br>%{x:,.0f} records (%{customdata[0]:.1f}%)<extra></extra>",
        customdata=quar_df[["pct_of_rejects"]].values,
    )
    fig_q.update_layout(
        paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font=dict(color=WHITE, size=10), showlegend=False, coloraxis_showscale=False,
        margin=dict(l=0, r=0, t=0, b=0), height=220,
        xaxis=dict(showgrid=True, gridcolor="#1E3A4A", color=MUTED),
        yaxis=dict(showgrid=False, color=MUTED, title=None),
    )
    st.plotly_chart(fig_q, use_container_width=True)

st.markdown("""
<hr style='border-color:#1E3A4A;margin-top:2rem;'>
<p style='color:#3D5A80;font-size:0.72rem;text-align:center;'>
  QT Holding · Data & Analytics Intern Challenge · Built with DuckDB + Streamlit + Plotly
</p>
""", unsafe_allow_html=True)