"""
X (旧Twitter) ＆ Threads 向け投稿文の自動生成と、公式APIによる承認ボタン1発投稿モジュール
"""
from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

import requests
from requests_oauthlib import OAuth1


def generate_sns_drafts(stocks: list[dict[str, Any]], budget: int, scan_date: str) -> dict[str, str]:
    """
    投資助言業に抵触しない「客観データ集計・検証ログ」トーンで
    X用（140字以内）とThreads用（500字以内）の2パターンを自動生成する。
    """
    if not stocks:
        return {"x_text": "", "threads_text": ""}

    top3 = stocks[:3]

    # --- X用（日本語140文字以内に収まる簡潔・データ重視フォーマット） ---
    lines_x = [f"【{scan_date} 日本株スイング自動スキャン】", f"予算{budget // 10000}万円圏内の注目TOP3"]
    for idx, s in enumerate(top3, 1):
        sign = "+" if s["change_pct"] >= 0 else ""
        lines_x.append(f"{idx}.{s['name']}({s['code']}) {s['score']}pt {sign}{s['change_pct']}% [{s['signal_type']}]")
    lines_x.append("※自作ツールによるテクニカル検証ログ #日本株 #スイングトレード")
    x_text = "\n".join(lines_x)

    # 万が一140文字を超えたらトリミング
    if len(x_text) > 140:
        lines_x_short = [f"【{scan_date} 日本株自動分析】"]
        for idx, s in enumerate(top3, 1):
            lines_x_short.append(f"{idx}.{s['name']}({s['code']}) {s['score']}pt [{s['signal_type']}]")
        lines_x_short.append("※テクニカル検証ログ #日本株 #スイング")
        x_text = "\n".join(lines_x_short)[:140]

    # --- Threads用（初心者〜中級者に読まれやすい丁寧な解説トーン・500文字以内に綺麗に収める） ---
    lines_th = [
        f"📊 {scan_date}｜5万円・日本株スイング自動分析ログ",
        "",
        "自作Pythonで移動平均線・MACD・RSI・出来高を自動集計した注目TOP3👇",
        "",
    ]
    for idx, s in enumerate(top3, 1):
        sign = "+" if s["change_pct"] >= 0 else ""
        method_short = "単元100株" if s.get("can_buy_unit") else "かぶミニ"
        lines_th.append(
            f"{idx}位 {s['name']}({s['code']}) {s['score']}点 [{s['signal_type']}]\n"
            f"株価:{s['price']:,.1f}円({sign}{s['change_pct']}%) / {method_short}{s['rec_shares']}株(約{s['est_cost']:,}円)\n"
            f"利確目安+{s['target_pct']}% / 損切{s['stop_pct']}%"
        )

    lines_th.append("")
    lines_th.append(
        "※売買推奨ではなく5万円検証ログです。投資判断はご自身で！\n"
        "#日本株 #スイングトレード #かぶミニ #投資自動化"
    )
    threads_text = "\n".join(lines_th)
    if len(threads_text) > 495:
        threads_text = threads_text[:492] + "..."

    return {
        "x_text": x_text,
        "threads_text": threads_text,
    }


def get_api_status(env: dict[str, str]) -> dict[str, bool]:
    """X / Threads APIキーが設定済みかどうかを返す。"""
    x_ready = all(
        bool(env.get(k, "").strip())
        for k in ("X_API_KEY", "X_API_SECRET", "X_ACCESS_TOKEN", "X_ACCESS_TOKEN_SECRET")
    )
    threads_ready = all(
        bool(env.get(k, "").strip())
        for k in ("THREADS_USER_ID", "THREADS_ACCESS_TOKEN")
    )
    discord_ready = bool(env.get("DISCORD_WEBHOOK_URL", "").strip())
    youtube_ready = all(
        bool(env.get(k, "").strip())
        for k in ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN")
    )
    return {
        "x_ready": x_ready,
        "threads_ready": threads_ready,
        "discord_ready": discord_ready,
        "youtube_ready": youtube_ready,
    }


def post_to_x(text: str, image_path: Path | None, env: dict[str, str]) -> dict[str, Any]:
    """X公式API（OAuth 1.0a）でテキスト＋画像を投稿する。"""
    status = get_api_status(env)
    if not status["x_ready"]:
        return {"ok": False, "error": "X APIキーが未設定です（設定タブから入力してください）。"}

    auth = OAuth1(
        env["X_API_KEY"].strip(),
        env["X_API_SECRET"].strip(),
        env["X_ACCESS_TOKEN"].strip(),
        env["X_ACCESS_TOKEN_SECRET"].strip(),
    )

    media_id = None
    if image_path and image_path.exists():
        try:
            with image_path.open("rb") as f:
                upload_resp = requests.post(
                    "https://upload.twitter.com/1.1/media/upload.json",
                    auth=auth,
                    files={"media": f},
                    timeout=20,
                )
            if upload_resp.status_code in (200, 201):
                media_id = upload_resp.json().get("media_id_string")
        except Exception:
            media_id = None

    payload: dict[str, Any] = {"text": text}
    if media_id:
        payload["media"] = {"media_ids": [media_id]}

    try:
        resp = requests.post(
            "https://api.twitter.com/2/tweets",
            auth=auth,
            json=payload,
            timeout=20,
        )
        data = resp.json()
        if resp.status_code in (200, 201):
            tweet_id = data.get("data", {}).get("id", "")
            return {
                "ok": True,
                "id": tweet_id,
                "url": f"https://x.com/i/web/status/{tweet_id}" if tweet_id else "",
                "with_image": bool(media_id),
            }
        return {"ok": False, "error": f"X APIエラー ({resp.status_code}): {data}"}
    except Exception as e:
        return {"ok": False, "error": f"X投稿通信エラー: {e}"}


def post_to_threads(text: str, env: dict[str, str], public_image_url: str = "") -> dict[str, Any]:
    """Meta公式 Threads API で投稿する（テキスト、または公開画像URL指定時は画像付き）。"""
    status = get_api_status(env)
    if not status["threads_ready"]:
        return {"ok": False, "error": "Threads APIキーが未設定です（設定タブから入力してください）。"}

    user_id = env["THREADS_USER_ID"].strip()
    token = env["THREADS_ACCESS_TOKEN"].strip()
    base = f"https://graph.threads.net/v1.0/{user_id}"

    try:
        # 1. メディアコンテナ作成
        create_params: dict[str, str] = {
            "text": text,
            "access_token": token,
        }
        if public_image_url.strip():
            create_params["media_type"] = "IMAGE"
            create_params["image_url"] = public_image_url.strip()
        else:
            create_params["media_type"] = "TEXT"

        r1 = requests.post(f"{base}/threads", data=create_params, timeout=20)
        d1 = r1.json()
        if r1.status_code != 200 or "id" not in d1:
            return {"ok": False, "error": f"Threadsコンテナ作成エラー ({r1.status_code}): {d1}"}

        creation_id = d1["id"]

        # 2. 公開（Publish）：Meta側でコンテナ準備が整うまで待機＆最大4回自動リトライ
        wait_schedule = [4, 5, 8, 10]
        last_status = 0
        last_data: Any = {}
        for wait_sec in wait_schedule:
            time.sleep(wait_sec)
            r2 = requests.post(
                f"{base}/threads_publish",
                data={"creation_id": creation_id, "access_token": token},
                timeout=20,
            )
            d2 = r2.json()
            if r2.status_code == 200 and "id" in d2:
                return {"ok": True, "id": d2["id"]}
            last_status = r2.status_code
            last_data = d2
            # Media Not Found / 処理中エラー以外は即終了
            err_code = d2.get("error", {}).get("code")
            if err_code not in (24, 2, 1):
                break
        return {"ok": False, "error": f"Threads公開エラー ({last_status}): {last_data}"}
    except Exception as e:
        return {"ok": False, "error": f"Threads投稿通信エラー: {e}"}


def exchange_threads_token(app_secret: str, short_token: str) -> dict[str, Any]:
    """
    Threadsの短期アクセストークンを60日有効の長期トークンへ変換し、
    同時に数値の Threads User ID を自動取得する（PowerShell不要）。
    """
    secret = app_secret.strip()
    token = short_token.strip()
    if not token:
        return {"ok": False, "error": "短期アクセストークンを入力してください。"}

    long_token = token
    expires_in = None

    # App Secret が入力されていれば長期トークン（60日）へ変換を試みる
    # （※ユーザートークンジェネレーター産など既に長期トークンの場合は /me 検証へ自動フォールバック）
    exchange_error = None
    if secret:
        try:
            r1 = requests.get(
                "https://graph.threads.net/access_token",
                params={
                    "grant_type": "th_exchange_token",
                    "client_secret": secret,
                    "access_token": token,
                },
                timeout=20,
            )
            d1 = r1.json()
            if r1.status_code == 200 and d1.get("access_token"):
                long_token = d1["access_token"]
                expires_in = d1.get("expires_in")
            else:
                exchange_error = f"({r1.status_code}): {d1}"
        except Exception as e:
            exchange_error = str(e)

    # 数値の User ID とユーザー名を取得
    try:
        r2 = requests.get(
            "https://graph.threads.net/v1.0/me",
            params={"fields": "id,username", "access_token": long_token},
            timeout=20,
        )
        d2 = r2.json()
        if r2.status_code == 200 and d2.get("id"):
            days = round(int(expires_in) / 86400) if expires_in else 60
            return {
                "ok": True,
                "user_id": str(d2["id"]),
                "username": str(d2.get("username", "")),
                "access_token": long_token,
                "expires_days": days,
            }
        detail = f" / 変換時: {exchange_error}" if exchange_error else ""
        return {"ok": False, "error": f"User ID取得エラー ({r2.status_code}): {d2}{detail}"}
    except Exception as e:
        return {"ok": False, "error": f"User ID取得通信エラー: {e}"}


def refresh_threads_token(access_token: str) -> dict[str, Any]:
    """60日有効のThreads長期トークンを延長（リフレッシュ）する。"""
    token = access_token.strip()
    if not token:
        return {"ok": False, "error": "トークンが空です。"}
    try:
        resp = requests.get(
            "https://graph.threads.net/refresh_access_token",
            params={
                "grant_type": "th_refresh_token",
                "access_token": token,
            },
            timeout=20,
        )
        data = resp.json()
        if resp.status_code == 200 and data.get("access_token"):
            return {
                "ok": True,
                "access_token": data["access_token"],
                "expires_in": data.get("expires_in"),
            }
        return {"ok": False, "error": f"リフレッシュ失敗 ({resp.status_code}): {data}"}
    except Exception as e:
        return {"ok": False, "error": f"リフレッシュ通信エラー: {e}"}


def send_discord_notification(stocks: list[dict[str, Any]], budget: int, image_path: Path | None, env: dict[str, str]) -> dict[str, Any]:
    """Discord Webhook が設定されている場合、毎日の注目銘柄と画像を自動通知する。"""
    webhook_url = env.get("DISCORD_WEBHOOK_URL", "").strip()
    if not webhook_url:
        return {"ok": False, "error": "Discord Webhook URL が未設定です。"}

    top3 = stocks[:3]
    lines = [f"📈 **日本株スイング自動スキャン速報（予算 {budget:,}円）**"]
    for idx, s in enumerate(top3, 1):
        sign = "+" if s["change_pct"] >= 0 else ""
        lines.append(
            f"**{idx}位 {s['name']} ({s['code']})** — {s['score']}点 [{s['signal_type']}]\n"
            f"現在値: {s['price']:,.1f}円 ({sign}{s['change_pct']}%) / {s['order_method']} {s['rec_shares']}株 (約{s['est_cost']:,}円)\n"
            f"利確目安: {s['target_price']:,.1f}円 (+{s['target_pct']}%) / 損切り目安: {s['stop_price']:,.1f}円 ({s['stop_pct']}%)"
        )
    content = "\n\n".join(lines)

    try:
        if image_path and image_path.exists():
            with image_path.open("rb") as f:
                resp = requests.post(
                    webhook_url,
                    data={"content": content},
                    files={"file": (image_path.name, f, "image/png")},
                    timeout=20,
                )
        else:
            resp = requests.post(webhook_url, json={"content": content}, timeout=20)
        if resp.status_code in (200, 204):
            return {"ok": True}
        return {"ok": False, "error": f"Discordエラー ({resp.status_code}): {resp.text}"}
    except Exception as e:
        return {"ok": False, "error": f"Discord送信エラー: {e}"}
