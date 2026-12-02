import os
import numpy as np
import pandas as pd
import requests
import streamlit as st
import yfinance as yf
from datetime import datetime, timedelta


class FinnhubClient:
    def __init__(self):
        default_key = os.environ.get("FINNHUB_API_KEY", "")
        if not default_key:
            try:
                default_key = st.secrets.get("FINNHUB_API_KEY", "")
            except Exception:
                default_key = ""
        self.api_key = st.session_state.get("finnhub_api_key", default_key)
        self.base_url = "https://finnhub.io/api/v1"
        
    def is_configured(self):
        return bool(self.api_key)

    def set_api_key(self, key):
        self.api_key = key
        st.session_state["finnhub_api_key"] = key

    def get_company_profile(self, ticker):
        url = f"{self.base_url}/stock/profile2"
        params = {"symbol": ticker.upper(), "token": self.api_key}
        try:
            response = requests.get(url, params=params, timeout=10)
            if response.status_code == 200:
                return response.json()
            elif response.status_code == 429:
                return {"error": "Rate limit exceeded. Try again in a minute."}
            return {"error": f"API error {response.status_code}"}
        except requests.exceptions.RequestException as e:
            return {"error": f"Connection failed: {str(e)}"}

    def get_financial_metrics(self, ticker):
        url = f"{self.base_url}/stock/metric"
        params = {"symbol": ticker.upper(), "metric": "all", "token": self.api_key}
        try:
            response = requests.get(url, params=params, timeout=10)
            if response.status_code == 200:
                return response.json().get("metric", {})
            return {}
        except requests.exceptions.RequestException:
            return {}

    def search_symbol(self, query):
        url = f"{self.base_url}/search"
        params = {"q": query, "token": self.api_key}
        try:
            response = requests.get(url, params=params, timeout=10)
            if response.status_code == 200:
                return response.json().get("result", [])
            return []
        except requests.exceptions.RequestException:
            return []

    def get_company_news(self, ticker, days=7):
        """Fetches recent company news from Finnhub."""
        url = f"{self.base_url}/company-news"
        to_date = datetime.now().strftime("%Y-%m-%d")
        from_date = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
        params = {
            "symbol": ticker.upper(),
            "from": from_date,
            "to": to_date,
            "token": self.api_key,
        }
        try:
            response = requests.get(url, params=params, timeout=10)
            if response.status_code == 200:
                return response.json()
            return []
        except requests.exceptions.RequestException:
            return []


@st.cache_data(ttl=3600, show_spinner=False)
def get_quant_metrics(ticker: str, risk_free_rate: float = 0.045, period: str = "1y"):
    """
    Fetches historical daily OHLCV via yfinance and computes:
    - Annualized Return & Volatility (252 trading days)
    - Annualized Sharpe Ratio
    - 50-Day & 200-Day Simple Moving Averages + Crossover Signal
    """
    try:
        hist = yf.Ticker(ticker.upper()).history(period=period)
        if hist.empty or len(hist) < 30:
            return None

        df = hist[["Close"]].copy()
        df["Returns"] = df["Close"].pct_change()
        df["SMA_50"] = df["Close"].rolling(window=50).mean()
        df["SMA_200"] = df["Close"].rolling(window=200).mean()

        valid_returns = df["Returns"].dropna()
        ann_return = float(valid_returns.mean() * 252)
        ann_vol = float(valid_returns.std(ddof=1) * np.sqrt(252))
        sharpe = (ann_return - risk_free_rate) / ann_vol if ann_vol > 0 else 0.0

        last_close = float(df["Close"].iloc[-1])
        sma_50 = float(df["SMA_50"].iloc[-1]) if pd.notna(df["SMA_50"].iloc[-1]) else None
        sma_200 = float(df["SMA_200"].iloc[-1]) if pd.notna(df["SMA_200"].iloc[-1]) else None

        if sma_50 is not None and sma_200 is not None:
            if sma_50 > sma_200 and last_close > sma_50:
                signal = "Strong Bullish (Golden Cross)"
            elif sma_50 > sma_200:
                signal = "Bullish (Golden Cross)"
            elif sma_50 < sma_200 and last_close < sma_50:
                signal = "Strong Bearish (Death Cross)"
            else:
                signal = "Bearish (Death Cross)"
        elif sma_50 is not None:
            signal = "Bullish (>50 SMA)" if last_close > sma_50 else "Bearish (<50 SMA)"
        else:
            signal = "Insufficient History"

        return {
            "ticker": ticker.upper(),
            "last_close": last_close,
            "ann_return": ann_return,
            "ann_volatility": ann_vol,
            "sharpe_ratio": sharpe,
            "sma_50": sma_50,
            "sma_200": sma_200,
            "ma_signal": signal,
            "history": df,
        }
    except Exception:
        return None


@st.cache_data(ttl=3600, show_spinner=False)
def run_automated_screener(tickers: tuple, api_key: str, risk_free_rate: float = 0.045):
    """
    Combines Finnhub fundamental metrics with yfinance risk/signal metrics
    across all unique tickers in the pipeline.
    """
    rows = []
    base_url = "https://finnhub.io/api/v1/stock/metric"

    for ticker in tickers:
        pe_ttm, de_ratio, roe_ttm = None, None, None
        if api_key:
            try:
                resp = requests.get(
                    base_url,
                    params={"symbol": ticker, "metric": "all", "token": api_key},
                    timeout=10,
                )
                if resp.status_code == 200:
                    m = resp.json().get("metric", {})
                    pe_ttm = m.get("peTTM")
                    de_ratio = (
                        m.get("totalDebt/totalEquityQuarterly")
                        or m.get("totalDebt/totalEquityAnnual")
                        or m.get("longTermDebt/equityQuarterly")
                    )
                    roe_ttm = m.get("roeTTM")
            except requests.exceptions.RequestException:
                pass

        quant = get_quant_metrics(ticker, risk_free_rate=risk_free_rate)
        rows.append(
            {
                "Ticker": ticker,
                "Price ($)": round(quant["last_close"], 2) if quant else None,
                "P/E (TTM)": round(pe_ttm, 2) if isinstance(pe_ttm, (int, float)) else None,
                "Debt/Equity (%)": round(de_ratio, 2) if isinstance(de_ratio, (int, float)) else None,
                "ROE (%)": round(roe_ttm, 2) if isinstance(roe_ttm, (int, float)) else None,
                "Ann. Return (%)": round(quant["ann_return"] * 100, 2) if quant else None,
                "Ann. Volatility (%)": round(quant["ann_volatility"] * 100, 2) if quant else None,
                "Sharpe Ratio": round(quant["sharpe_ratio"], 2) if quant else None,
                "MA Signal": quant["ma_signal"] if quant else "Unavailable",
            }
        )

    return pd.DataFrame(rows)


def compute_inverse_volatility_weights(screened_df: pd.DataFrame) -> pd.DataFrame:
    """Computes normalized inverse-volatility portfolio weights for screened equities."""
    alloc_df = screened_df.dropna(subset=["Ann. Volatility (%)"]).copy()
    alloc_df = alloc_df[alloc_df["Ann. Volatility (%)"] > 0]
    if alloc_df.empty:
        return pd.DataFrame()

    inv_vol = 1.0 / alloc_df["Ann. Volatility (%)"]
    alloc_df["Target Weight (%)"] = (inv_vol / inv_vol.sum() * 100).round(2)
    return alloc_df[["Ticker", "Sharpe Ratio", "Ann. Volatility (%)", "MA Signal", "Target Weight (%)"]].sort_values(
        by="Target Weight (%)", ascending=False
    )
