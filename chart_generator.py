"""
SNS映えする高解像度スイングチャート画像＆TOP3サマリーカード画像の自動生成
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Any

_MPL_CACHE = Path(__file__).resolve().parent / "data" / "mpl_cache"
_MPL_CACHE.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("MPLCONFIGDIR", str(_MPL_CACHE))

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import matplotlib.dates as mdates
import matplotlib.patches as patches
from matplotlib import font_manager
import pandas as pd


def configure_japanese_font() -> str:
    """Windows環境で文字化けしない日本語フォントを自動選択する。"""
    candidates = ["Meiryo", "Yu Gothic", "MS Gothic", "Noto Sans CJK JP", "IPAGothic"]
    available = {f.name for f in font_manager.fontManager.ttflist}
    for name in candidates:
        if name in available:
            plt.rcParams["font.family"] = name
            plt.rcParams["axes.unicode_minus"] = False
            return name
    plt.rcParams["axes.unicode_minus"] = False
    return "sans-serif"


def generate_stock_chart(stock: dict[str, Any], df: pd.DataFrame, out_path: Path) -> Path:
    """個別銘柄の直近60営業日スイングチャート（SMA + 利確/損切り線 + 出来高 + RSI）を生成する。"""
    configure_japanese_font()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    d = df.tail(65).copy().reset_index(drop=True)
    x = range(len(d))

    bg_color = "#0d1117"
    panel_bg = "#161b22"
    grid_color = "#262c36"
    text_color = "#e6edf3"
    muted_color = "#8b949e"

    fig = plt.figure(figsize=(10, 6.2), dpi=150, facecolor=bg_color)
    gs = fig.add_gridspec(3, 1, height_ratios=[3.2, 1.0, 1.1], hspace=0.12)

    ax1 = fig.add_subplot(gs[0])
    ax2 = fig.add_subplot(gs[1], sharex=ax1)
    ax3 = fig.add_subplot(gs[2], sharex=ax1)

    for ax in (ax1, ax2, ax3):
        ax.set_facecolor(panel_bg)
        ax.grid(True, color=grid_color, linestyle="--", linewidth=0.6, alpha=0.8)
        ax.tick_params(colors=muted_color, labelsize=8.5)
        for spine in ax.spines.values():
            spine.set_color("#30363d")

    # --- 価格＆移動平均線 ---
    ax1.plot(x, d["Close"], color="#58a6ff", linewidth=2.2, label="終値", zorder=4)
    ax1.fill_between(x, d["Close"], d["Close"].min() * 0.98, color="#58a6ff", alpha=0.08)
    ax1.plot(x, d["SMA5"], color="#f2cc60", linewidth=1.3, label="SMA5", zorder=3)
    ax1.plot(x, d["SMA25"], color="#bc8cff", linewidth=1.4, label="SMA25", zorder=3)
    if d["SMA75"].notna().sum() > 5:
        ax1.plot(x, d["SMA75"], color="#8b949e", linewidth=1.1, linestyle=":", label="SMA75", zorder=2)

    # 利確・損切りライン
    ax1.axhline(stock["target_price"], color="#3fb950", linestyle="--", linewidth=1.3, label=f"利確目安 {stock['target_price']:,.1f}円 (+{stock['target_pct']}%)")
    ax1.axhline(stock["stop_price"], color="#f85149", linestyle="--", linewidth=1.3, label=f"損切り目安 {stock['stop_price']:,.1f}円 ({stock['stop_pct']}%)")

    # 最新値ポイント強調
    ax1.scatter([len(d) - 1], [d["Close"].iloc[-1]], color="#ffffff", s=45, zorder=5)

    sign = "+" if stock["change_pct"] >= 0 else ""
    title_text = (
        f"[{stock['code']}] {stock['name']}   現在値: {stock['price']:,.1f}円 ({sign}{stock['change_pct']}%)   "
        f"スコア: {stock['score']}点 [{stock['signal_type']}]"
    )
    ax1.set_title(title_text, color=text_color, fontsize=12, fontweight="bold", loc="left", pad=10)
    ax1.legend(
        loc="upper left",
        facecolor="#0d1117",
        edgecolor="#30363d",
        labelcolor=text_color,
        fontsize=8,
        ncol=3,
    )
    ax1.set_ylabel("株価 (円)", color=muted_color, fontsize=9)
    plt.setp(ax1.get_xticklabels(), visible=False)

    # --- 出来高 ---
    bar_colors = [
        "#3fb950" if d["Close"].iloc[i] >= d["Open"].iloc[i] else "#f85149"
        for i in range(len(d))
    ]
    ax2.bar(x, d["Volume"], color=bar_colors, alpha=0.75, width=0.7)
    ax2.plot(x, d["VOL_MA20"], color="#f2cc60", linewidth=1.0, alpha=0.9)
    ax2.set_ylabel("出来高", color=muted_color, fontsize=8.5)
    plt.setp(ax2.get_xticklabels(), visible=False)

    # --- RSI(14) ---
    ax3.plot(x, d["RSI14"], color="#d2a8ff", linewidth=1.6)
    ax3.axhline(70, color="#f85149", linestyle=":", linewidth=0.9, alpha=0.8)
    ax3.axhline(30, color="#3fb950", linestyle=":", linewidth=0.9, alpha=0.8)
    ax3.fill_between(x, 30, 70, color="#30363d", alpha=0.2)
    ax3.set_ylim(10, 90)
    ax3.set_ylabel("RSI(14)", color=muted_color, fontsize=8.5)

    # X軸の日付ラベル（最後のラベルが直前と重ならないよう調整）
    tick_step = max(1, len(d) // 7)
    tick_positions = list(range(0, len(d), tick_step))
    last_idx = len(d) - 1
    if last_idx not in tick_positions:
        if tick_positions and (last_idx - tick_positions[-1]) < max(3, tick_step // 2):
            tick_positions[-1] = last_idx
        else:
            tick_positions.append(last_idx)
    tick_labels = [d["Date"].iloc[pos].strftime("%m/%d") for pos in tick_positions]
    ax3.set_xticks(tick_positions)
    ax3.set_xticklabels(tick_labels, color=muted_color, fontsize=8.5)

    # フッター（免責・予算プラン）
    footer = (
        f"5万円プラン: {stock['order_method']} {stock['rec_shares']}株 (約{stock['est_cost']:,}円)  |  "
        f"データ基準日: {stock['date']}  |  ※テクニカル自動集計・投資判断はご自身で"
    )
    fig.text(0.015, 0.012, footer, color=muted_color, fontsize=8)

    fig.subplots_adjust(left=0.09, right=0.97, top=0.91, bottom=0.09)
    fig.savefig(out_path, facecolor=bg_color, dpi=150)
    plt.close(fig)
    return out_path


def generate_sns_summary_card(stocks: list[dict[str, Any]], budget: int, scan_date: str, out_path: Path) -> Path:
    """
    X / Threads 投稿用の「5万円スイング注目TOP3 サマリーカード画像（16:9）」を生成する。
    """
    configure_japanese_font()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    top3 = stocks[:3]
    bg_color = "#0b1020"
    card_bg = "#141c33"
    border_color = "#283558"
    accent = "#38bdf8"
    green = "#34d399"
    red = "#fb7185"
    gold = "#fbbf24"
    text_main = "#f8fafc"
    text_sub = "#94a3b8"

    fig, ax = plt.subplots(figsize=(12, 6.75), dpi=150, facecolor=bg_color)
    ax.set_facecolor(bg_color)
    ax.set_xlim(0, 100)
    ax.set_ylim(0, 100)
    ax.axis("off")

    # ヘッダー装飾バー
    ax.add_patch(patches.Rectangle((0, 96), 100, 4, facecolor=accent, edgecolor="none"))

    # タイトル
    ax.text(4, 88, f"5万円から始める日本株スイング 自動スキャン速報", color=text_main, fontsize=20, fontweight="bold")
    ax.text(
        4,
        82.2,
        f"基準日: {scan_date}  |  予算設定: {budget:,}円（単元株 / 楽天かぶミニ対応）  |  テクニカル注目TOP3",
        color=text_sub,
        fontsize=11,
    )

    # TOP3 カード描画
    y_positions = [57, 33, 9]
    rank_colors = [gold, "#cbd5e1", "#f59e0b"]

    for idx, stock in enumerate(top3):
        y = y_positions[idx]
        # カード背景
        card = patches.FancyBboxPatch(
            (4, y),
            92,
            20,
            boxstyle="round,pad=0.6,rounding_size=1.8",
            facecolor=card_bg,
            edgecolor=border_color,
            linewidth=1.4,
        )
        ax.add_patch(card)

        # 順位バッジ
        badge = patches.FancyBboxPatch(
            (6, y + 12.2),
            6.5,
            5.5,
            boxstyle="round,pad=0.2,rounding_size=1.0",
            facecolor=rank_colors[idx],
            edgecolor="none",
        )
        ax.add_patch(badge)
        ax.text(9.25, y + 14.95, f"#{idx + 1}", color="#0b1020", fontsize=12, fontweight="bold", ha="center", va="center")

        # 銘柄名・コード
        ax.text(14.5, y + 14.2, f"{stock['name']} ({stock['code']})", color=text_main, fontsize=15, fontweight="bold")
        ax.text(
            14.5,
            y + 9.2,
            f"シグナル: {stock['signal_type']}  |  {stock['order_method']} {stock['rec_shares']}株 (約{stock['est_cost']:,}円)",
            color=accent,
            fontsize=10.5,
            fontweight="bold",
        )

        # 根拠1行
        reason_line = " / ".join(stock["reasons"][:2])
        if len(reason_line) > 52:
            reason_line = reason_line[:51] + "…"
        ax.text(6, y + 3.2, f"根拠: {reason_line}", color=text_sub, fontsize=9.8)

        # 右側：現在値・スコア・利確/損切り目安
        sign = "+" if stock["change_pct"] >= 0 else ""
        chg_color = green if stock["change_pct"] >= 0 else red
        ax.text(74, y + 14.2, f"{stock['price']:,.1f}円", color=text_main, fontsize=15, fontweight="bold", ha="right")
        ax.text(74, y + 9.2, f"前日比 {sign}{stock['change_pct']}%  RSI {stock['rsi14']}", color=chg_color, fontsize=9.8, ha="right")

        # スコア円風ボックス
        score_box = patches.FancyBboxPatch(
            (78, y + 10.5),
            15.5,
            7.2,
            boxstyle="round,pad=0.2,rounding_size=1.2",
            facecolor="#1e293b",
            edgecolor=green if stock["score"] >= 70 else accent,
            linewidth=1.4,
        )
        ax.add_patch(score_box)
        ax.text(85.75, y + 14.1, f"{stock['score']} pt", color=text_main, fontsize=13.5, fontweight="bold", ha="center", va="center")

        ax.text(
            93.5,
            y + 3.2,
            f"利確目安 +{stock['target_pct']}% / 損切り {stock['stop_pct']}%",
            color=text_sub,
            fontsize=9.3,
            ha="right",
        )

    # フッター
    ax.text(
        4,
        3.2,
        "※本画像はPythonによる客観的テクニカル指標の自動集計ログです。特定銘柄の売買推奨ではありません。投資判断はご自身の責任でお願いします。",
        color=text_sub,
        fontsize=8.5,
    )

    plt.subplots_adjust(left=0, right=1, top=1, bottom=0)
    fig.savefig(out_path, facecolor=bg_color, dpi=150)
    plt.close(fig)
    return out_path
