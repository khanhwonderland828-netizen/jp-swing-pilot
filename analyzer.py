"""
日本株データ取得・スイングシグナル分析・5万円注文プラン算出・簡易バックテストエンジン
"""
from __future__ import annotations

import json
import math
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import requests

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
}


def fetch_stock_history(code: str, range_str: str = "6mo") -> pd.DataFrame | None:
    """Yahoo Finance Chart API から東証銘柄の日足データを取得する（無料・Excel不要）。"""
    symbol = f"{code}.T"
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
    params = {"range": range_str, "interval": "1d", "includePrePost": "false"}

    try:
        resp = requests.get(url, params=params, headers=HEADERS, timeout=12)
        if resp.status_code != 200:
            return None
        data = resp.json()
        result_list = data.get("chart", {}).get("result")
        if not result_list:
            return None

        result = result_list[0]
        timestamps = result.get("timestamp", [])
        quote = result.get("indicators", {}).get("quote", [{}])[0]
        if not timestamps or not quote:
            return None

        df = pd.DataFrame(
            {
                "Date": pd.to_datetime(timestamps, unit="s", utc=True).tz_convert("Asia/Tokyo").normalize(),
                "Open": quote.get("open", []),
                "High": quote.get("high", []),
                "Low": quote.get("low", []),
                "Close": quote.get("close", []),
                "Volume": quote.get("volume", []),
            }
        )
        df = df.dropna(subset=["Open", "High", "Low", "Close"]).copy()
        df["Volume"] = df["Volume"].fillna(0)
        # 同じ日付の重複があれば最新を採用
        df = df.drop_duplicates(subset=["Date"], keep="last").sort_values("Date").reset_index(drop=True)
        if len(df) < 35:
            return None
        return df
    except Exception:
        return None


def compute_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """スイングトレード用の主要テクニカル指標を計算する。"""
    d = df.copy()
    close = d["Close"]
    high = d["High"]
    low = d["Low"]
    vol = d["Volume"]

    # 移動平均線
    d["SMA5"] = close.rolling(5).mean()
    d["SMA25"] = close.rolling(25).mean()
    d["SMA75"] = close.rolling(75).mean()

    # RSI(14)
    delta = close.diff()
    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)
    avg_gain = gain.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    avg_loss = loss.ewm(alpha=1 / 14, min_periods=14, adjust=False).mean()
    rs = avg_gain / avg_loss.replace(0, np.nan)
    d["RSI14"] = 100 - (100 / (1 + rs))
    d["RSI14"] = d["RSI14"].fillna(50.0)

    # MACD (12, 26, 9)
    ema12 = close.ewm(span=12, adjust=False).mean()
    ema26 = close.ewm(span=26, adjust=False).mean()
    d["MACD"] = ema12 - ema26
    d["MACD_SIGNAL"] = d["MACD"].ewm(span=9, adjust=False).mean()
    d["MACD_HIST"] = d["MACD"] - d["MACD_SIGNAL"]

    # ボリンジャーバンド (20, 2σ)
    d["BB_MID"] = close.rolling(20).mean()
    bb_std = close.rolling(20).std()
    d["BB_UPPER"] = d["BB_MID"] + 2 * bb_std
    d["BB_LOWER"] = d["BB_MID"] - 2 * bb_std

    # 出来高移動平均 & 出来高比率
    d["VOL_MA20"] = vol.rolling(20).mean()
    d["VOL_RATIO"] = vol / d["VOL_MA20"].replace(0, np.nan)
    d["VOL_RATIO"] = d["VOL_RATIO"].fillna(1.0)

    # ATR(14)
    prev_close = close.shift(1)
    tr = pd.concat(
        [
            (high - low),
            (high - prev_close).abs(),
            (low - prev_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    d["ATR14"] = tr.rolling(14).mean()

    # 過去20日高値・安値
    d["HIGH20"] = high.rolling(20).max()
    d["LOW20"] = low.rolling(20).min()

    return d


def run_simple_backtest(d: pd.DataFrame, hold_days: int = 7, stop_pct: float = 0.04, target_pct: float = 0.08) -> dict[str, Any]:
    """
    直近データで「押し目/モメンタム買いシグナル → 損切り-4% / 利確+8% / 最大7営業日保有」
    の簡易バックテストを実行し、過去傾向の参考値を返す。
    """
    trades = []
    i = 26
    n = len(d)
    while i < n - 2:
        row = d.iloc[i]
        prev = d.iloc[i - 1]
        # 買いエントリー条件（スイング好転パターン）
        cond_trend = pd.notna(row["SMA25"]) and row["Close"] >= row["SMA25"] * 0.985
        cond_turn = (
            (row["MACD_HIST"] > prev["MACD_HIST"] and row["MACD_HIST"] > -abs(row["Close"] * 0.005))
            and (35 <= row["RSI14"] <= 65)
            and (row["Close"] > prev["Close"])
        )
        if cond_trend and cond_turn:
            entry = float(d.iloc[i + 1]["Open"])
            if entry <= 0 or math.isnan(entry):
                i += 1
                continue
            stop_price = entry * (1 - stop_pct)
            target_price = entry * (1 + target_pct)
            exit_price = entry
            exit_idx = min(i + 1 + hold_days, n - 1)
            for j in range(i + 1, min(i + 1 + hold_days + 1, n)):
                lo = float(d.iloc[j]["Low"])
                hi = float(d.iloc[j]["High"])
                if lo <= stop_price:
                    exit_price = stop_price
                    exit_idx = j
                    break
                if hi >= target_price:
                    exit_price = target_price
                    exit_idx = j
                    break
                exit_price = float(d.iloc[j]["Close"])
                exit_idx = j
            ret_pct = (exit_price - entry) / entry * 100.0
            trades.append(ret_pct)
            i = exit_idx + 1
        else:
            i += 1

    if not trades:
        return {"trade_count": 0, "win_rate": 0.0, "total_return_pct": 0.0, "avg_return_pct": 0.0}

    wins = sum(1 for r in trades if r > 0)
    total_ret = sum(trades)
    return {
        "trade_count": len(trades),
        "win_rate": round(wins / len(trades) * 100, 1),
        "total_return_pct": round(total_ret, 1),
        "avg_return_pct": round(total_ret / len(trades), 2),
    }


def round_jpx_tick(price: float) -> float:
    """日本の東証の代表的な呼値に概算丸めする（見やすさ用）。"""
    if price < 1000:
        return round(price, 1)
    elif price < 3000:
        return round(price)
    elif price < 5000:
        return round(price / 5) * 5
    elif price < 30000:
        return round(price / 10) * 10
    else:
        return round(price / 50) * 50


def analyze_single_stock(item: dict[str, Any], budget: int = 50000) -> tuple[dict[str, Any], pd.DataFrame] | None:
    """1銘柄のスイング分析と5万円注文プランを生成する。"""
    code = item["code"]
    df = fetch_stock_history(code, range_str="6mo")
    if df is None or len(df) < 35:
        return None

    d = compute_indicators(df)
    latest = d.iloc[-1]
    prev = d.iloc[-2]
    prev5 = d.iloc[-6] if len(d) >= 6 else d.iloc[0]

    price = float(latest["Close"])
    prev_close = float(prev["Close"])
    change_pct = (price - prev_close) / prev_close * 100.0 if prev_close > 0 else 0.0
    week_change_pct = (price - float(prev5["Close"])) / float(prev5["Close"]) * 100.0 if float(prev5["Close"]) > 0 else 0.0

    sma5 = float(latest["SMA5"]) if pd.notna(latest["SMA5"]) else price
    sma25 = float(latest["SMA25"]) if pd.notna(latest["SMA25"]) else price
    sma75 = float(latest["SMA75"]) if pd.notna(latest["SMA75"]) else sma25
    rsi14 = float(latest["RSI14"])
    prev_rsi14 = float(prev["RSI14"])
    macd_hist = float(latest["MACD_HIST"])
    prev_macd_hist = float(prev["MACD_HIST"])
    vol_ratio = float(latest["VOL_RATIO"])
    atr14 = float(latest["ATR14"]) if pd.notna(latest["ATR14"]) and latest["ATR14"] > 0 else price * 0.025
    high20 = float(latest["HIGH20"]) if pd.notna(latest["HIGH20"]) else price

    # 予算5万円で買えるか判定
    unit_cost = price * 100
    can_buy_unit = unit_cost <= budget
    can_buy_kabumini = bool(item.get("kabumini", True)) and price <= budget
    if not can_buy_unit and not can_buy_kabumini:
        return None

    # --- スイングスコアリング（0〜100点） ---
    score = 45
    reasons: list[str] = []
    signal_type = "様子見"
    signal_badge = "watch"

    # 1. トレンド構造
    if price > sma5 > sma25:
        score += 14
        reasons.append("短期上昇トレンド（株価 > 5日線 > 25日線）")
    elif price > sma25:
        score += 7
        reasons.append("25日移動平均線の上で推移")
    elif price < sma25 * 0.94:
        score -= 8

    # 5日線と25日線のゴールデンクロス直後
    prev_sma5 = float(prev["SMA5"]) if pd.notna(prev["SMA5"]) else price
    prev_sma25 = float(prev["SMA25"]) if pd.notna(prev["SMA25"]) else price
    if prev_sma5 <= prev_sma25 and sma5 > sma25:
        score += 12
        reasons.append("5日線・25日線のゴールデンクロス発生")

    # 2. MACDモメンタム好転
    if macd_hist > 0 and prev_macd_hist <= 0:
        score += 14
        reasons.append("MACDがプラス転換（買いモメンタム発生）")
    elif macd_hist > prev_macd_hist:
        score += 7
        reasons.append("MACDヒストグラム改善中")
    else:
        score -= 5

    # 3. RSI位置（スイングに理想的な過熱しすぎない反発帯）
    if 40 <= rsi14 <= 62 and rsi14 > prev_rsi14:
        score += 10
        reasons.append(f"RSI({rsi14:.1f})が過熱感なく上向き推移")
    elif 30 <= rsi14 < 40 and rsi14 > prev_rsi14:
        score += 11
        reasons.append(f"売られすぎ水準(RSI {rsi14:.1f})からの反発兆候")
    elif rsi14 >= 72:
        score -= 14
        reasons.append(f"RSI({rsi14:.1f})が高めで短期過熱に注意")

    # 4. 出来高伴う動き
    if vol_ratio >= 1.5 and change_pct > 0:
        score += 10
        reasons.append(f"出来高急増（20日平均の{vol_ratio:.1f}倍）を伴う上昇")
    elif vol_ratio >= 1.2 and change_pct > 0:
        score += 4

    # 5. 直近20日高値ブレイク接近
    if price >= high20 * 0.985 and change_pct > 0 and rsi14 < 72:
        score += 8
        reasons.append("直近20日高値圏をブレイク・上抜けトライ")

    # 6. 75日線サポート
    if price > sma75:
        score += 4

    score = max(0, min(100, int(round(score))))

    # シグナル分類
    if rsi14 >= 72:
        signal_type = "過熱警戒"
        signal_badge = "hot"
    elif price >= high20 * 0.985 and vol_ratio >= 1.3 and score >= 70:
        signal_type = "ブレイクアウト"
        signal_badge = "breakout"
    elif (30 <= rsi14 <= 52 and macd_hist > prev_macd_hist) and score >= 65:
        signal_type = "押し目反発"
        signal_badge = "dip"
    elif score >= 68:
        signal_type = "上昇トレンド"
        signal_badge = "trend"
    else:
        signal_type = "様子見"
        signal_badge = "watch"

    if not reasons:
        reasons.append("明確なトレンド転換待ち（監視継続）")

    # --- 損切り・利確ライン算出（ATRベース＋リスクリワード約1:2） ---
    raw_stop_dist = max(atr14 * 1.6, price * 0.035)
    raw_stop_dist = min(raw_stop_dist, price * 0.075)  # 損切り幅は最大でも7.5%以内に制限
    stop_price = round_jpx_tick(max(1.0, price - raw_stop_dist))
    stop_pct = (stop_price - price) / price * 100.0

    target_dist = raw_stop_dist * 2.0
    target_price = round_jpx_tick(price + target_dist)
    target_pct = (target_price - price) / price * 100.0

    # --- 予算5万円での推奨注文プラン（2銘柄分散 or 単元株） ---
    if can_buy_unit:
        order_method = "現物（単元株 100株）"
        rec_shares = 100
        # 余裕があれば最大単元数も計算
        max_units = max(1, int(budget // (price * 100)))
        if max_units >= 2 and price * 100 <= budget * 0.5:
            rec_shares = 100  # 分散のため基本100株推奨
    else:
        order_method = "楽天かぶミニ（1株〜）"
        # 5万円を2銘柄に分散する想定（1銘柄あたり最大25,000円目安、1株がそれ以上なら予算内で買える株数）
        per_stock_budget = budget * 0.5 if price <= budget * 0.5 else budget
        rec_shares = max(1, int(per_stock_budget // price))

    est_cost = int(round(price * rec_shares))
    est_profit = int(round((target_price - price) * rec_shares))
    est_loss = int(round((stop_price - price) * rec_shares))  # マイナス値

    # 簡易バックテスト
    bt = run_simple_backtest(
        d,
        hold_days=7,
        stop_pct=abs(stop_pct) / 100.0,
        target_pct=abs(target_pct) / 100.0,
    )

    last_date_str = latest["Date"].strftime("%Y-%m-%d")

    info = {
        "code": code,
        "name": item["name"],
        "sector": item.get("sector", ""),
        "date": last_date_str,
        "price": round(price, 1),
        "change_pct": round(change_pct, 2),
        "week_change_pct": round(week_change_pct, 2),
        "sma5": round(sma5, 1),
        "sma25": round(sma25, 1),
        "sma75": round(sma75, 1),
        "rsi14": round(rsi14, 1),
        "vol_ratio": round(vol_ratio, 2),
        "score": score,
        "signal_type": signal_type,
        "signal_badge": signal_badge,
        "reasons": reasons[:4],
        "can_buy_unit": can_buy_unit,
        "order_method": order_method,
        "rec_shares": rec_shares,
        "est_cost": est_cost,
        "entry_price": round_jpx_tick(price),
        "target_price": target_price,
        "target_pct": round(target_pct, 1),
        "stop_price": stop_price,
        "stop_pct": round(stop_pct, 1),
        "est_profit": est_profit,
        "est_loss": est_loss,
        "backtest": bt,
        # 楽天証券の銘柄情報ページ / Yahoo!ファイナンス詳細リンク
        "rakuten_url": f"https://www.rakuten-sec.co.jp/web/market/search/quote.html?ric={code}.T",
        "yahoo_url": f"https://finance.yahoo.co.jp/quote/{code}.T",
    }
    return info, d


def scan_market(watchlist: list[dict[str, Any]], budget: int = 50000, max_workers: int = 8) -> dict[str, Any]:
    """監視リスト全銘柄を並列スキャンしてスコア順に並べる。"""
    results: list[dict[str, Any]] = []
    dataframes: dict[str, pd.DataFrame] = {}

    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        futures = {executor.submit(analyze_single_stock, item, budget): item for item in watchlist}
        for future in as_completed(futures):
            try:
                res = future.result()
                if res is not None:
                    info, df = res
                    results.append(info)
                    dataframes[info["code"]] = df
            except Exception:
                continue

    # スコア降順、同点なら出来高比率降順
    results.sort(key=lambda x: (x["score"], x["vol_ratio"]), reverse=True)

    return {
        "scanned_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "budget": budget,
        "total_scanned": len(results),
        "stocks": results,
        "dataframes": dataframes,
    }


def save_scan_cache(scan_result: dict[str, Any], cache_path: Path) -> None:
    """UI表示・再読み込み用に分析結果（DataFrame以外）をJSON保存する。"""
    payload = {k: v for k, v in scan_result.items() if k != "dataframes"}
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def load_scan_cache(cache_path: Path) -> dict[str, Any] | None:
    if not cache_path.exists():
        return None
    try:
        return json.loads(cache_path.read_text(encoding="utf-8"))
    except Exception:
        return None
