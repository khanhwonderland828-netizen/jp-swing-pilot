"""
JP Swing Pilot — 5万円・日本株スイング自動分析＆SNS承認コックピット（Flaskサーバー）
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import webbrowser
from datetime import datetime
from pathlib import Path
from threading import Timer
from typing import Any

from dotenv import dotenv_values
from flask import Flask, jsonify, render_template, request, send_from_directory

from analyzer import load_scan_cache, save_scan_cache, scan_market
from chart_generator import generate_sns_summary_card, generate_stock_chart
from shorts_generator import generate_shorts_video
from youtube_uploader import build_youtube_auth_url, exchange_youtube_code, upload_video_to_youtube
from sns_manager import (
    exchange_threads_token,
    generate_sns_drafts,
    get_api_status,
    post_to_threads,
    post_to_x,
    send_discord_notification,
)
from watchlist import DEFAULT_WATCHLIST

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
OUTPUT_DIR = BASE_DIR / "output"
ENV_PATH = BASE_DIR / ".env"
WATCHLIST_PATH = DATA_DIR / "watchlist.json"
CACHE_PATH = DATA_DIR / "latest_scan.json"
JOURNAL_PATH = DATA_DIR / "trade_journal.json"

DATA_DIR.mkdir(parents=True, exist_ok=True)
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

app = Flask(__name__, template_folder=str(BASE_DIR / "templates"))


def load_env_dict() -> dict[str, str]:
    values: dict[str, str] = {}
    if ENV_PATH.exists():
        raw = dotenv_values(ENV_PATH)
        for k, v in raw.items():
            if v is not None:
                values[k] = v
    for k in (
        "X_API_KEY",
        "X_API_SECRET",
        "X_ACCESS_TOKEN",
        "X_ACCESS_TOKEN_SECRET",
        "THREADS_USER_ID",
        "THREADS_ACCESS_TOKEN",
        "DISCORD_WEBHOOK_URL",
        "YOUTUBE_CLIENT_ID",
        "YOUTUBE_CLIENT_SECRET",
        "YOUTUBE_REFRESH_TOKEN",
        "YOUTUBE_PRIVACY_STATUS",
    ):
        if k not in values and os.environ.get(k):
            values[k] = os.environ[k]
    return values


def save_env_dict(updates: dict[str, str]) -> None:
    current = load_env_dict()
    for k, v in updates.items():
        current[k] = v.strip()
    lines = [f"{k}={v}" for k, v in current.items()]
    ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")


def load_watchlist() -> list[dict[str, Any]]:
    if WATCHLIST_PATH.exists():
        try:
            data = json.loads(WATCHLIST_PATH.read_text(encoding="utf-8"))
            if isinstance(data, list) and data:
                return data
        except Exception:
            pass
    WATCHLIST_PATH.write_text(json.dumps(DEFAULT_WATCHLIST, ensure_ascii=False, indent=2), encoding="utf-8")
    return list(DEFAULT_WATCHLIST)


def save_watchlist(items: list[dict[str, Any]]) -> None:
    WATCHLIST_PATH.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def load_journal() -> list[dict[str, Any]]:
    if JOURNAL_PATH.exists():
        try:
            return json.loads(JOURNAL_PATH.read_text(encoding="utf-8"))
        except Exception:
            return []
    return []


def save_journal(entries: list[dict[str, Any]]) -> None:
    JOURNAL_PATH.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding="utf-8")


def execute_full_scan(budget: int = 50000) -> dict[str, Any]:
    """全銘柄スキャン → チャート＆サマリー画像生成 → X/Threadsドラフト生成を一括実行。"""
    wl = load_watchlist()
    result = scan_market(wl, budget=budget)
    stocks = result["stocks"]
    dfs = result["dataframes"]

    scan_date = stocks[0]["date"] if stocks else datetime.now().strftime("%Y-%m-%d")
    date_tag = scan_date.replace("-", "")

    summary_filename = f"sns_summary_{date_tag}.png"
    summary_path = OUTPUT_DIR / summary_filename
    if stocks:
        generate_sns_summary_card(stocks, budget=budget, scan_date=scan_date, out_path=summary_path)

    # 上位8銘柄の個別スイングチャート画像を生成
    for stock in stocks[:8]:
        code = stock["code"]
        chart_filename = f"chart_{code}_{date_tag}.png"
        chart_path = OUTPUT_DIR / chart_filename
        if code in dfs:
            generate_stock_chart(stock, dfs[code], out_path=chart_path)
            stock["chart_file"] = chart_filename
        else:
            stock["chart_file"] = ""

    drafts = generate_sns_drafts(stocks, budget=budget, scan_date=scan_date)

    result["scan_date"] = scan_date
    result["summary_image"] = summary_filename if stocks else ""
    result["drafts"] = drafts

    save_scan_cache(result, CACHE_PATH)
    return {k: v for k, v in result.items() if k != "dataframes"}


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/output/<path:filename>")
def serve_output(filename: str):
    return send_from_directory(str(OUTPUT_DIR), filename)


@app.route("/api/state", methods=["GET"])
def api_state():
    cache = load_scan_cache(CACHE_PATH)
    env = load_env_dict()
    return jsonify(
        {
            "scan": cache,
            "api_status": get_api_status(env),
            "watchlist_count": len(load_watchlist()),
            "journal": load_journal(),
            "output_dir": str(OUTPUT_DIR),
        }
    )


@app.route("/api/scan", methods=["POST"])
def api_scan():
    body = request.get_json(silent=True) or {}
    try:
        budget = int(body.get("budget", 50000))
        budget = max(5000, min(10_000_000, budget))
    except Exception:
        budget = 50000

    data = execute_full_scan(budget=budget)
    return jsonify({"ok": True, "scan": data})


@app.route("/api/generate_shorts", methods=["POST"])
def api_generate_shorts():
    """最新スキャン結果から30秒の縦型YouTube Shorts動画（MP4）を自動生成する。"""
    cache = load_scan_cache(CACHE_PATH)
    if not cache or not cache.get("stocks"):
        return jsonify({"ok": False, "error": "先に「今すぐ自動スキャン」を実行してください。"})
    body = request.get_json(silent=True) or {}
    voice = str(body.get("voice", "female"))
    with_bgm = bool(body.get("with_bgm", True))
    res = generate_shorts_video(cache, output_dir=OUTPUT_DIR, voice_gender=voice, with_bgm=with_bgm)
    if res.get("ok"):
        cache["shorts"] = {
            "video_file": res["video_file"],
            "duration_sec": res["duration_sec"],
            "title": res["title"],
            "description": res["description"],
        }
        save_scan_cache(cache, CACHE_PATH)
    return jsonify(res)


@app.route("/api/upload_youtube", methods=["POST"])
def api_upload_youtube():
    """生成済みのShorts動画を1ボタンでYouTubeへアップロードする。"""
    body = request.get_json(silent=True) or {}
    cache = load_scan_cache(CACHE_PATH) or {}
    shorts = cache.get("shorts") or {}
    video_file = str(body.get("video_file") or shorts.get("video_file") or "").strip()
    title = str(body.get("title") or shorts.get("title") or "日本株スイングTOP3 #Shorts").strip()
    description = str(body.get("description") or shorts.get("description") or "").strip()
    if not video_file:
        return jsonify({"ok": False, "error": "先にショート動画を生成してください。"})

    env = load_env_dict()
    res = upload_video_to_youtube(
        video_path=OUTPUT_DIR / video_file,
        title=title,
        description=description,
        env=env,
    )
    return jsonify(res)


@app.route("/api/youtube/auth_url", methods=["POST"])
def api_youtube_auth_url():
    """Client ID / Secretを保存し、Googleログイン認証URLを返す。"""
    body = request.get_json(silent=True) or {}
    client_id = str(body.get("client_id", "")).strip()
    client_secret = str(body.get("client_secret", "")).strip()
    if not client_id or not client_secret:
        return jsonify({"ok": False, "error": "YouTube Client ID と Client Secret を両方入力してください。"})
    save_env_dict({"YOUTUBE_CLIENT_ID": client_id, "YOUTUBE_CLIENT_SECRET": client_secret})
    redirect_uri = f"{request.url_root.rstrip('/')}/api/youtube/callback"
    url = build_youtube_auth_url(client_id, redirect_uri)
    return jsonify({"ok": True, "auth_url": url, "redirect_uri": redirect_uri})


@app.route("/api/youtube/callback", methods=["GET"])
def api_youtube_callback():
    """Google OAuthからのリダイレクトを受け取り、Refresh Tokenを自動取得して保存する。"""
    err = request.args.get("error")
    if err:
        return f"<h2>認証がキャンセルされました: {err}</h2><p>このタブを閉じてコックピットに戻ってください。</p>", 400
    code = request.args.get("code", "")
    if not code:
        return "<h2>認証コードが見つかりません。</h2>", 400

    env = load_env_dict()
    redirect_uri = f"{request.url_root.rstrip('/')}/api/youtube/callback"
    res = exchange_youtube_code(
        code=code,
        client_id=env.get("YOUTUBE_CLIENT_ID", ""),
        client_secret=env.get("YOUTUBE_CLIENT_SECRET", ""),
        redirect_uri=redirect_uri,
    )
    if not res.get("ok"):
        return f"<h2>YouTube連携エラー</h2><pre>{res.get('error')}</pre>", 400

    refresh_token = res["refresh_token"]
    save_env_dict({"YOUTUBE_REFRESH_TOKEN": refresh_token})
    return f"""
    <!DOCTYPE html><html lang="ja"><head><meta charset="UTF-8"><title>YouTube連携完了</title>
    <style>body{{font-family:Meiryo,sans-serif;background:#0b1020;color:#f1f5f9;padding:40px;max-width:720px;margin:auto;}}
    code{{display:block;background:#131b2e;border:1px solid #38bdf8;padding:14px;border-radius:8px;word-break:break-all;color:#7dd3fc;margin:12px 0;}}
    a{{color:#34d399;font-weight:bold;}}</style></head><body>
    <h1>✅ YouTube連携が完了しました！</h1>
    <p>永続的な <strong>YOUTUBE_REFRESH_TOKEN</strong> をローカルの <code>.env</code> に自動保存しました。</p>
    <p>GitHub Actions（完全クラウド）でも使う場合は、下の値を GitHub Secrets の <code>YOUTUBE_REFRESH_TOKEN</code> にコピペしてください：</p>
    <code>{refresh_token}</code>
    <p><a href="/">← コックピット画面に戻る</a></p>
    </body></html>
    """


@app.route("/api/post_sns", methods=["POST"])
def api_post_sns():
    """承認ボタン1発で X / Threads / 両方 に実投稿する。"""
    body = request.get_json(silent=True) or {}
    targets = body.get("targets", ["x", "threads"])
    x_text = body.get("x_text", "").strip()
    threads_text = body.get("threads_text", "").strip()
    image_file = body.get("image_file", "").strip()
    public_image_url = body.get("public_image_url", "").strip()

    env = load_env_dict()
    image_path = (OUTPUT_DIR / image_file) if image_file else None
    if image_path and not image_path.exists():
        image_path = None

    results: dict[str, Any] = {}
    if "x" in targets:
        results["x"] = post_to_x(x_text, image_path=image_path, env=env)
    if "threads" in targets:
        results["threads"] = post_to_threads(threads_text, env=env, public_image_url=public_image_url)

    return jsonify({"ok": True, "results": results})


@app.route("/api/notify_discord", methods=["POST"])
def api_notify_discord():
    cache = load_scan_cache(CACHE_PATH)
    if not cache or not cache.get("stocks"):
        return jsonify({"ok": False, "error": "先にスキャンを実行してください。"})
    env = load_env_dict()
    img_name = cache.get("summary_image", "")
    img_path = (OUTPUT_DIR / img_name) if img_name else None
    res = send_discord_notification(cache["stocks"], cache.get("budget", 50000), img_path, env)
    return jsonify(res)


@app.route("/api/open_output_folder", methods=["POST"])
def api_open_output_folder():
    try:
        if sys.platform == "win32":
            os.startfile(str(OUTPUT_DIR))  # type: ignore[attr-defined]
        else:
            subprocess.Popen(["open", str(OUTPUT_DIR)])
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"ok": False, "error": str(e)})


@app.route("/api/settings", methods=["GET", "POST"])
def api_settings():
    if request.method == "GET":
        env = load_env_dict()
        # 画面表示用にマスクせずローカル専用で返す（127.0.0.1限定アプリ）
        return jsonify(
            {
                "env": {
                    "X_API_KEY": env.get("X_API_KEY", ""),
                    "X_API_SECRET": env.get("X_API_SECRET", ""),
                    "X_ACCESS_TOKEN": env.get("X_ACCESS_TOKEN", ""),
                    "X_ACCESS_TOKEN_SECRET": env.get("X_ACCESS_TOKEN_SECRET", ""),
                    "THREADS_USER_ID": env.get("THREADS_USER_ID", ""),
                    "THREADS_ACCESS_TOKEN": env.get("THREADS_ACCESS_TOKEN", ""),
                    "DISCORD_WEBHOOK_URL": env.get("DISCORD_WEBHOOK_URL", ""),
                    "YOUTUBE_CLIENT_ID": env.get("YOUTUBE_CLIENT_ID", ""),
                    "YOUTUBE_CLIENT_SECRET": env.get("YOUTUBE_CLIENT_SECRET", ""),
                    "YOUTUBE_REFRESH_TOKEN": env.get("YOUTUBE_REFRESH_TOKEN", ""),
                },
                "api_status": get_api_status(env),
                "watchlist": load_watchlist(),
                "project_dir": str(BASE_DIR),
            }
        )

    body = request.get_json(silent=True) or {}
    env_updates = body.get("env")
    if isinstance(env_updates, dict):
        save_env_dict(env_updates)
    env = load_env_dict()
    return jsonify({"ok": True, "api_status": get_api_status(env)})


@app.route("/api/threads/exchange", methods=["POST"])
def api_threads_exchange():
    """App Secretと短期トークンから60日トークン＆数値User IDを自動取得して.envに保存する。"""
    body = request.get_json(silent=True) or {}
    app_secret = str(body.get("app_secret", ""))
    short_token = str(body.get("short_token", ""))
    res = exchange_threads_token(app_secret, short_token)
    if not res.get("ok"):
        return jsonify(res)

    save_env_dict(
        {
            "THREADS_USER_ID": res["user_id"],
            "THREADS_ACCESS_TOKEN": res["access_token"],
        }
    )
    env = load_env_dict()
    return jsonify(
        {
            "ok": True,
            "user_id": res["user_id"],
            "username": res.get("username", ""),
            "access_token": res["access_token"],
            "expires_days": res.get("expires_days"),
            "api_status": get_api_status(env),
        }
    )


TASK_NAME = "JPSwingPilotAutoPost"
AUTO_LOG_PATH = DATA_DIR / "auto_log.txt"
AUTO_STATE_PATH = DATA_DIR / "auto_state.json"


def _build_task_xml(time_hhmm: str, budget: int, auto_post: bool) -> str:
    """平日実行＋PC起動時キャッチアップ（StartWhenAvailable）＋サイレント実行のタスクXMLを生成。"""
    pyw = BASE_DIR / ".venv" / "Scripts" / "pythonw.exe"
    py = BASE_DIR / ".venv" / "Scripts" / "python.exe"
    exe = str(pyw if pyw.exists() else py)
    script = str(BASE_DIR / "daily_auto_scan.py")
    args = f'"{script}" --budget {budget}' + (" --auto-post" if auto_post else "")
    hour, minute = time_hhmm.split(":")
    start_boundary = f"2026-01-01T{hour}:{minute}:00"
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>JP Swing Pilot 平日自動スキャン＆SNS自動投稿</Description>
  </RegistrationInfo>
  <Triggers>
    <CalendarTrigger>
      <StartBoundary>{start_boundary}</StartBoundary>
      <Enabled>true</Enabled>
      <ScheduleByWeek>
        <DaysOfWeek>
          <Monday />
          <Tuesday />
          <Wednesday />
          <Thursday />
          <Friday />
        </DaysOfWeek>
        <WeeksInterval>1</WeeksInterval>
      </ScheduleByWeek>
    </CalendarTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>true</RunOnlyIfNetworkAvailable>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <ExecutionTimeLimit>PT10M</ExecutionTimeLimit>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{exe}</Command>
      <Arguments>{args}</Arguments>
      <WorkingDirectory>{BASE_DIR}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def get_schedule_status() -> dict[str, Any]:
    """Windowsタスクスケジューラの登録状況と最新の自動実行ログを返す。"""
    enabled = False
    raw_info = ""
    if sys.platform == "win32":
        try:
            proc = subprocess.run(
                ["schtasks", "/Query", "/TN", TASK_NAME, "/FO", "LIST"],
                capture_output=True,
                text=True,
                timeout=8,
            )
            if proc.returncode == 0:
                enabled = True
                raw_info = proc.stdout.strip()
        except Exception:
            pass

    state = {}
    if AUTO_STATE_PATH.exists():
        try:
            state = json.loads(AUTO_STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            state = {}

    logs = ""
    if AUTO_LOG_PATH.exists():
        try:
            lines = AUTO_LOG_PATH.read_text(encoding="utf-8").splitlines()
            logs = "\n".join(lines[-20:])
        except Exception:
            logs = ""

    return {
        "enabled": enabled,
        "task_name": TASK_NAME,
        "scheduled_time": state.get("scheduled_time", "16:30"),
        "scheduled_budget": state.get("scheduled_budget", 50000),
        "scheduled_auto_post": state.get("scheduled_auto_post", True),
        "last_posted_scan_date": state.get("last_posted_scan_date", ""),
        "last_posted_at": state.get("last_posted_at", ""),
        "logs": logs,
        "raw_info": raw_info,
    }


@app.route("/api/schedule", methods=["GET", "POST", "DELETE"])
def api_schedule():
    if request.method == "GET":
        return jsonify({"ok": True, "schedule": get_schedule_status()})

    if sys.platform != "win32":
        return jsonify({"ok": False, "error": "この自動スケジュール機能はWindows専用です。"})

    if request.method == "DELETE":
        proc = subprocess.run(
            ["schtasks", "/Delete", "/TN", TASK_NAME, "/F"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        return jsonify({"ok": True, "schedule": get_schedule_status(), "detail": proc.stdout + proc.stderr})

    body = request.get_json(silent=True) or {}
    time_hhmm = str(body.get("time", "16:30")).strip()
    if len(time_hhmm) != 5 or ":" not in time_hhmm:
        time_hhmm = "16:30"
    try:
        budget = int(body.get("budget", 50000))
    except Exception:
        budget = 50000
    auto_post = bool(body.get("auto_post", True))

    xml_content = _build_task_xml(time_hhmm=time_hhmm, budget=budget, auto_post=auto_post)
    xml_path = DATA_DIR / "task_config.xml"
    xml_path.write_text(xml_content, encoding="utf-16")

    proc = subprocess.run(
        ["schtasks", "/Create", "/TN", TASK_NAME, "/XML", str(xml_path), "/F"],
        capture_output=True,
        text=True,
        timeout=12,
    )
    if proc.returncode != 0:
        return jsonify({"ok": False, "error": f"タスク登録エラー: {proc.stderr or proc.stdout}"})

    # 設定を state に保存
    state = {}
    if AUTO_STATE_PATH.exists():
        try:
            state = json.loads(AUTO_STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            state = {}
    state["scheduled_time"] = time_hhmm
    state["scheduled_budget"] = budget
    state["scheduled_auto_post"] = auto_post
    AUTO_STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")

    return jsonify({"ok": True, "schedule": get_schedule_status()})


@app.route("/api/watchlist/add", methods=["POST"])
def api_watchlist_add():
    body = request.get_json(silent=True) or {}
    code = str(body.get("code", "")).strip().upper()
    name = str(body.get("name", "")).strip() or code
    sector = str(body.get("sector", "カスタム")).strip() or "カスタム"
    if not code:
        return jsonify({"ok": False, "error": "銘柄コードを入力してください（例: 7203）"})
    wl = load_watchlist()
    if any(x["code"] == code for x in wl):
        return jsonify({"ok": False, "error": f"{code} はすでに監視リストにあります。"})
    wl.append({"code": code, "name": name, "sector": sector, "kabumini": True})
    save_watchlist(wl)
    return jsonify({"ok": True, "watchlist": wl})


@app.route("/api/watchlist/remove", methods=["POST"])
def api_watchlist_remove():
    body = request.get_json(silent=True) or {}
    code = str(body.get("code", "")).strip().upper()
    wl = [x for x in load_watchlist() if x["code"] != code]
    save_watchlist(wl)
    return jsonify({"ok": True, "watchlist": wl})


@app.route("/api/journal", methods=["GET", "POST"])
def api_journal():
    if request.method == "GET":
        return jsonify({"journal": load_journal()})
    body = request.get_json(silent=True) or {}
    entries = load_journal()
    entry = {
        "id": datetime.now().strftime("%Y%m%d%H%M%S"),
        "date": datetime.now().strftime("%Y-%m-%d"),
        "code": str(body.get("code", "")),
        "name": str(body.get("name", "")),
        "shares": int(body.get("shares", 1)),
        "entry_price": float(body.get("entry_price", 0)),
        "target_price": float(body.get("target_price", 0)),
        "stop_price": float(body.get("stop_price", 0)),
        "status": "保有中",
        "exit_price": None,
        "pnl": None,
        "memo": str(body.get("memo", "")),
    }
    entries.insert(0, entry)
    save_journal(entries)
    return jsonify({"ok": True, "journal": entries})


@app.route("/api/journal/close", methods=["POST"])
def api_journal_close():
    body = request.get_json(silent=True) or {}
    entry_id = str(body.get("id", ""))
    exit_price = float(body.get("exit_price", 0))
    entries = load_journal()
    for e in entries:
        if e["id"] == entry_id:
            e["status"] = "決済済"
            e["exit_price"] = exit_price
            e["pnl"] = int(round((exit_price - float(e["entry_price"])) * int(e["shares"])))
            break
    save_journal(entries)
    return jsonify({"ok": True, "journal": entries})


@app.route("/api/journal/delete", methods=["POST"])
def api_journal_delete():
    body = request.get_json(silent=True) or {}
    entry_id = str(body.get("id", ""))
    entries = [e for e in load_journal() if e["id"] != entry_id]
    save_journal(entries)
    return jsonify({"ok": True, "journal": entries})


def main() -> None:
    port = int(os.environ.get("PORT", "5050"))
    no_browser = "--no-browser" in sys.argv
    if not no_browser:
        Timer(1.2, lambda: webbrowser.open(f"http://127.0.0.1:{port}")).start()
    print(f"JP Swing Pilot 起動中: http://127.0.0.1:{port}")
    app.run(host="127.0.0.1", port=port, debug=False)


if __name__ == "__main__":
    main()
