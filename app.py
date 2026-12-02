import re
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

import database as db
from analytics import (
    FinnhubClient,
    compute_inverse_volatility_weights,
    get_quant_metrics,
    run_automated_screener,
)
from nlp_engine import analyze_sentiment

# Initialize database and Finnhub client
db.init_db()
finnhub = FinnhubClient()

st.set_page_config(page_title="Investment Decision Support System", page_icon="📈", layout="wide")

# --- Header & API Management ---
st.title("📈 Investment Decision Support System")
st.markdown("Automated Fundamental Screening, Risk-Adjusted Quant Analytics & FinBERT Sentiment Engine")

if not finnhub.is_configured():
    with st.expander("🔑 Configure Finnhub API Key", expanded=True):
        user_key = st.text_input("Enter Finnhub API Token:", type="password")
        if user_key:
            finnhub.set_api_key(user_key)
            st.success("API key applied for this session!")
            st.rerun()

# --- Callback Function for Deletion ---
def handle_delete(deal_id):
    db.delete_deal(deal_id)
    st.toast("Deal successfully removed from pipeline!", icon="🗑️")

# --- Initialize Session State ---
if "autofill_name" not in st.session_state:
    st.session_state.autofill_name = ""
if "autofill_sector" not in st.session_state:
    st.session_state.autofill_sector = "Technology"
if "autofill_mcap" not in st.session_state:
    st.session_state.autofill_mcap = 0.0

# ==========================================
# SIDEBAR: DEAL ORIGINATION
# ==========================================
st.sidebar.header("Originate Deal")

with st.sidebar.expander("❓ Don't know the Ticker? Search here"):
    search_query = st.text_input("Company Name", key="company_lookup")
    if st.button("Lookup Symbol"):
        if search_query and finnhub.is_configured():
            with st.spinner("Searching..."):
                results = finnhub.search_symbol(search_query)
                if results:
                    stocks = [r for r in results if r.get("type") == "Common Stock"]
                    display_results = stocks[:5] if stocks else results[:5]
                    for res in display_results:
                        st.markdown(f"**{res['symbol']}** — {res['description']}")
                else:
                    st.info("No matching public stocks found.")

ticker_input = st.sidebar.text_input("Ticker Symbol (e.g., AAPL)", key="sidebar_ticker").upper()

if st.sidebar.button("🔍 Autofill via Finnhub"):
    if ticker_input and finnhub.is_configured():
        with st.spinner("Fetching company details..."):
            profile = finnhub.get_company_profile(ticker_input)
            if profile and "error" not in profile:
                st.session_state.autofill_name = profile.get("name", "")
                st.session_state.autofill_sector = profile.get("finnhubIndustry", "Other")
                st.session_state.autofill_mcap = float(profile.get("marketCapitalization", 0.0))
                st.sidebar.success("Data fetched!")
            else:
                st.sidebar.error("Could not find data.")

st.sidebar.markdown("---")
target_name = st.sidebar.text_input("Target Entity Name", value=st.session_state.autofill_name)
sector_options = ["Technology", "Healthcare", "Financials", "Industrials", "Consumer Discretionary", "Other"]
default_sector_idx = (
    sector_options.index(st.session_state.autofill_sector)
    if st.session_state.autofill_sector in sector_options
    else 5
)

sector = st.sidebar.selectbox("Sector", sector_options, index=default_sector_idx)
market_cap = st.sidebar.number_input("Est. Market Cap ($M)", min_value=0.0, step=10.0, value=st.session_state.autofill_mcap)
thesis = st.sidebar.text_area("Investment Thesis")
status = st.sidebar.selectbox("Pipeline Status", ["Sourced", "Initial Screening", "Due Diligence", "Term Sheet", "Closed", "Passed"])

if st.sidebar.button("💾 Add to Ledger", type="primary", use_container_width=True):
    if ticker_input and target_name:
        db.add_deal(ticker_input, target_name, sector, market_cap, thesis, status)
        st.session_state.autofill_name = ""
        st.session_state.autofill_mcap = 0.0
        st.rerun()

# ==========================================
# MAIN DASHBOARD: EXECUTIVE TABS
# ==========================================
deals_df = db.get_all_deals()

if not deals_df.empty:
    deals_df["Visual ID"] = range(1, len(deals_df) + 1)

    tab1, tab2, tab3, tab4 = st.tabs(
        [
            "📋 Active Ledger",
            "🧠 AI & Quant Analyst",
            "🎯 Quant Screener & Allocation",
            "📊 Executive Summary",
        ]
    )

    # --- TAB 1: ACTIVE LEDGER ---
    with tab1:
        st.subheader("Master Deal Ledger")
        st.dataframe(
            deals_df,
            column_config={
                "id": None,
                "Visual ID": "ID",
                "market_cap": st.column_config.NumberColumn("Market Cap ($M)", format="$%d"),
                "entry_date": st.column_config.DateColumn("Origination Date"),
            },
            use_container_width=True,
            hide_index=True,
            column_order=["Visual ID", "ticker", "target_name", "sector", "market_cap", "thesis", "status", "entry_date"],
        )

    # --- TAB 2: AI & QUANT ANALYST ---
    with tab2:
        manage_col, analyze_col = st.columns([1, 2])

        with manage_col:
            st.subheader("Target Selection")
            deal_options = deals_df.apply(
                lambda row: f"{row['Visual ID']}: [{row['id']}] - {row['ticker']} ({row['target_name']})",
                axis=1,
            ).tolist()

            selected_deal_str = st.selectbox("Select Target for Analysis or Deletion", deal_options)
            rf_rate_single = st.number_input("Risk-Free Rate (%)", min_value=0.0, max_value=15.0, value=4.5, step=0.25) / 100.0

            db_id_match = re.search(r"\[(\d+)\]", selected_deal_str)
            if db_id_match:
                selected_id = int(db_id_match.group(1))
                selected_ticker = selected_deal_str.split("] - ")[1].split(" ")[0]

                st.markdown("---")
                st.button(
                    "Delete Deal from Pipeline",
                    type="primary",
                    key=f"delete_btn_{selected_id}",
                    on_click=handle_delete,
                    args=(selected_id,),
                )

        with analyze_col:
            if db_id_match:
                st.subheader(f"💡 Live Fundamental & Quant Screening — {selected_ticker}")

                # 1. Finnhub Fundamentals
                if finnhub.is_configured():
                    with st.spinner(f"Fetching fundamentals for {selected_ticker}..."):
                        profile = finnhub.get_company_profile(selected_ticker)
                        metrics = finnhub.get_financial_metrics(selected_ticker)

                    if profile and "error" not in profile:
                        st.markdown(f"#### {profile.get('name', selected_ticker)} ({profile.get('finnhubIndustry', 'N/A')})")
                        m1, m2, m3 = st.columns(3)
                        m1.metric("Live Market Cap", f"${profile.get('marketCapitalization', 0):,.1f}M")
                        pe_ttm = metrics.get("peTTM", "N/A")
                        m2.metric("P/E Ratio (TTM)", f"{pe_ttm:.2f}x" if isinstance(pe_ttm, (int, float)) else "N/A")
                        debt_equity = (metrics.get("totalDebt/totalEquityQuarterly") or metrics.get("totalDebt/totalEquityAnnual")
                                       or metrics.get("longTermDebt/equityQuarterly"))
                        m3.metric("Debt / Equity", f"{debt_equity:.2f}x" if isinstance(debt_equity, (int, float)) else "N/A")

                # 2. yfinance Risk-Adjusted Metrics & Moving Averages
                st.markdown("---")
                st.markdown("##### 📐 Risk-Adjusted Return & Moving-Average Signals (1Y Daily)")
                with st.spinner(f"Computing quant metrics for {selected_ticker}..."):
                    quant = get_quant_metrics(selected_ticker, risk_free_rate=rf_rate_single)

                if quant:
                    q1, q2, q3, q4 = st.columns(4)
                    q1.metric("Sharpe Ratio", f"{quant['sharpe_ratio']:.2f}")
                    q2.metric("Ann. Volatility", f"{quant['ann_volatility'] * 100:.1f}%")
                    q3.metric("Ann. Return", f"{quant['ann_return'] * 100:.1f}%")
                    q4.metric("MA Signal", quant["ma_signal"].split(" (")[0])

                    hist_df = quant["history"]
                    fig_ma = go.Figure()
                    fig_ma.add_trace(go.Scatter(x=hist_df.index, y=hist_df["Close"], name="Close Price", line=dict(color="#1f77b4", width=2)))
                    fig_ma.add_trace(go.Scatter(x=hist_df.index, y=hist_df["SMA_50"], name="50-Day SMA", line=dict(color="#ff7f0e", width=1.5, dash="dot")))
                    fig_ma.add_trace(go.Scatter(x=hist_df.index, y=hist_df["SMA_200"], name="200-Day SMA", line=dict(color="#2ca02c", width=1.5, dash="dash")))
                    fig_ma.update_layout(
                        title=f"{selected_ticker} Price vs. 50/200-Day Moving Averages ({quant['ma_signal']})",
                        xaxis_title="Date",
                        yaxis_title="Price ($)",
                        height=350,
                        margin=dict(t=40, b=20, l=20, r=20),
                        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
                    )
                    st.plotly_chart(fig_ma, use_container_width=True)
                else:
                    st.warning("Insufficient historical price data available from Yahoo Finance for this ticker.")

                # 3. FinBERT Sentiment
                if finnhub.is_configured():
                    st.markdown("---")
                    st.markdown("##### 🧠 AI Market Sentiment Analysis (FinBERT)")
                    with st.spinner("Evaluating NLP sentiment model..."):
                        recent_news = finnhub.get_company_news(selected_ticker, days=7)
                        if recent_news:
                            headlines = [article.get("headline") for article in recent_news if article.get("headline")]
                            if headlines:
                                sentiment = analyze_sentiment(headlines)
                                s1, s2, s3 = st.columns(3)
                                stance_color = "green" if sentiment["Overall"] == "Bullish" else "red" if sentiment["Overall"] == "Bearish" else "gray"
                                s1.markdown(
                                    f"**Consensus:** <span style='color:{stance_color}; font-weight:bold;'>{sentiment['Overall']}</span>",
                                    unsafe_allow_html=True,
                                )
                                s2.metric("Bullish Signal", f"{sentiment['Bullish']:.1f}%")
                                s3.metric("Bearish Signal", f"{sentiment['Bearish']:.1f}%")

                                with st.expander(f"View Data Sources ({sentiment['Total_Analyzed']} Articles)"):
                                    for article in recent_news[:5]:
                                        st.markdown(f"- **{article.get('headline')}** *(Source: {article.get('source')})*")
                            else:
                                st.info("No actionable headlines found in recent news data.")
                        else:
                            st.info("No recent news found for this entity.")

    # --- TAB 3: QUANT SCREENER & PORTFOLIO ALLOCATION ---
    with tab3:
        st.subheader("🎯 Automated Fundamental & Risk-Adjusted Screener")
        st.markdown("Screen all pipeline equities across valuation, leverage, Sharpe ratio, volatility, and trend signals to generate inverse-volatility allocation weights.")

        unique_tickers = tuple(sorted(deals_df["ticker"].dropna().unique().tolist()))

        f1, f2, f3, f4, f5 = st.columns(5)
        rf_screen = f1.number_input("Risk-Free Rate (%)", min_value=0.0, max_value=15.0, value=4.5, step=0.25, key="rf_screen") / 100.0
        max_pe = f2.number_input("Max P/E (0 = No Limit)", min_value=0.0, value=0.0, step=5.0)
        min_sharpe = f3.number_input("Min Sharpe Ratio", min_value=-5.0, max_value=5.0, value=-5.0, step=0.25)
        max_vol = f4.number_input("Max Volatility (%)", min_value=10.0, max_value=200.0, value=150.0, step=5.0)
        signal_filter = f5.selectbox("MA Signal Filter", ["All", "Bullish Only", "Bearish Only"])

        with st.spinner("Running automated fundamental & quant screen across pipeline..."):
            screener_df = run_automated_screener(unique_tickers, finnhub.api_key, risk_free_rate=rf_screen)

        if not screener_df.empty:
            filtered_df = screener_df.copy()
            if max_pe > 0:
                filtered_df = filtered_df[filtered_df["P/E (TTM)"].notna() & (filtered_df["P/E (TTM)"] <= max_pe)]
            filtered_df = filtered_df[filtered_df["Sharpe Ratio"].isna() | (filtered_df["Sharpe Ratio"] >= min_sharpe)]
            filtered_df = filtered_df[filtered_df["Ann. Volatility (%)"].isna() | (filtered_df["Ann. Volatility (%)"] <= max_vol)]
            if signal_filter == "Bullish Only":
                filtered_df = filtered_df[filtered_df["MA Signal"].str.contains("Bullish", na=False)]
            elif signal_filter == "Bearish Only":
                filtered_df = filtered_df[filtered_df["MA Signal"].str.contains("Bearish", na=False)]

            st.markdown(f"**Screened Universe:** {len(filtered_df)} of {len(screener_df)} equities passed criteria")
            st.dataframe(filtered_df, use_container_width=True, hide_index=True)

            st.markdown("---")
            st.subheader("⚖️ Disciplined Portfolio Allocation (Inverse-Volatility Weighting)")
            alloc_df = compute_inverse_volatility_weights(filtered_df)

            if not alloc_df.empty:
                a_col1, a_col2 = st.columns([1.2, 1])
                with a_col1:
                    st.dataframe(alloc_df, use_container_width=True, hide_index=True)
                with a_col2:
                    fig_alloc = px.pie(
                        alloc_df,
                        names="Ticker",
                        values="Target Weight (%)",
                        title="Target Risk-Adjusted Allocation",
                        hole=0.4,
                    )
                    fig_alloc.update_layout(margin=dict(t=40, b=0, l=0, r=0))
                    st.plotly_chart(fig_alloc, use_container_width=True)
            else:
                st.info("No equities with valid volatility data passed the current filters.")

    # --- TAB 4: EXECUTIVE SUMMARY ---
    with tab4:
        st.subheader("Portfolio Overview")

        kpi1, kpi2, kpi3 = st.columns(3)
        total_value = deals_df["market_cap"].sum()
        avg_value = deals_df["market_cap"].mean()

        def format_valuation(mcap_in_millions):
            if mcap_in_millions >= 1_000_000:
                return f"${mcap_in_millions / 1_000_000:,.2f}T"
            elif mcap_in_millions >= 1_000:
                return f"${mcap_in_millions / 1_000:,.2f}B"
            else:
                return f"${mcap_in_millions:,.1f}M"

        kpi1.metric("Active Deals Sourced", len(deals_df))
        kpi2.metric("Total Pipeline Value", format_valuation(total_value))
        kpi3.metric("Avg. Target Market Cap", format_valuation(avg_value))

        st.markdown("---")

        chart_col1, chart_col2 = st.columns(2)
        with chart_col1:
            fig_sector = px.pie(deals_df, names="sector", title="Pipeline Exposure by Sector", hole=0.4)
            fig_sector.update_layout(margin=dict(t=40, b=0, l=0, r=0))
            st.plotly_chart(fig_sector, use_container_width=True)

        with chart_col2:
            status_counts = deals_df["status"].value_counts().reset_index()
            status_counts.columns = ["Status", "Count"]
            fig_status = px.bar(status_counts, x="Status", y="Count", title="Deals by Funnel Stage", color="Status")
            fig_status.update_layout(showlegend=False, margin=dict(t=40, b=0, l=0, r=0))
            st.plotly_chart(fig_status, use_container_width=True)

else:
    st.info("Your pipeline is currently empty. Use the sidebar to originate a new deal.")