"""
毎日定時（例：平日16:30）にバックグラウンドで全自動スキャン・画像生成・自動投稿・通知を実行するスクリプト。
- 祝日など市場休場日でデータ基準日が変わっていない場合は重複投稿を自動スキップ
- 週1回 Threads 長期トークンを自動リフレッシュして60日期限切れを防止
- 実行履歴を data/auto_log.txt に記録
"""
from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from app import DATA_DIR, OUTPUT_DIR, execute_full_scan, load_env_dict, save_env_dict
from shorts_generator import generate_shorts_video
from sns_manager import (
    get_api_status,
    post_to_threads,
    post_to_x,
    refresh_threads_token,
    send_discord_notification,
)
from youtube_uploader import upload_video_to_youtube

AUTO_STATE_PATH = DATA_DIR / "auto_state.json"
AUTO_LOG_PATH = DATA_DIR / "auto_log.txt"


def log_line(msg: str) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] {msg}"
    print(line)
    AUTO_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with AUTO_LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def load_auto_state() -> dict[str, Any]:
    if AUTO_STATE_PATH.exists():
        try:
            return json.loads(AUTO_STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def save_auto_state(state: dict[str, Any]) -> None:
    AUTO_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    AUTO_STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def maybe_refresh_threads_token(env: dict[str, str], state: dict[str, Any]) -> dict[str, str]:
    """前回リフレッシュから7日以上経っていればThreads長期トークンを自動延長する。"""
    # GitHub Actions等のクラウド実行時はSecretsを直接書き換えられないためスキップ
    if os.environ.get("GITHUB_ACTIONS", "").lower() == "true":
        return env

    token = env.get("THREADS_ACCESS_TOKEN", "").strip()
    if not token:
        return env

    last_ref_str = state.get("last_threads_refresh")
    need_refresh = True
    if last_ref_str:
        try:
            last_dt = datetime.fromisoformat(last_ref_str)
            if datetime.now() - last_dt < timedelta(days=7):
                need_refresh = False
        except Exception:
            need_refresh = True

    if not need_refresh:
        return env

    res = refresh_threads_token(token)
    if res.get("ok") and res.get("access_token"):
        save_env_dict({"THREADS_ACCESS_TOKEN": res["access_token"]})
        state["last_threads_refresh"] = datetime.now().isoformat()
        save_auto_state(state)
        env["THREADS_ACCESS_TOKEN"] = res["access_token"]
        log_line("Threadsトークンを自動延長（60日リフレッシュ）しました。")
    else:
        log_line(f"Threadsトークン自動延長スキップ/注意: {res.get('error')}")
    return env


def main() -> None:
    parser = argparse.ArgumentParser(description="JP Swing Pilot 毎日自動スキャン＆自動投稿")
    parser.add_argument("--budget", type=int, default=50000, help="投資予算（円）")
    parser.add_argument("--auto-post", action="store_true", help="API設定済みのThreads/Xへ自動投稿も実行する")
    parser.add_argument("--force", action="store_true", help="同じ基準日でも重複チェックを無視して投稿する")
    args = parser.parse_args()

    state = load_auto_state()
    log_line(f"自動スキャン開始（予算: {args.budget:,}円 / 自動投稿: {'ON' if args.auto_post else 'OFF'}）")

    try:
        result = execute_full_scan(budget=args.budget)
    except Exception as e:
        log_line(f"スキャン失敗: {e}")
        return

    stocks = result.get("stocks", [])
    scan_date = result.get("scan_date", "")
    log_line(f"スキャン完了: {len(stocks)}銘柄（基準日: {scan_date}）")

    if not stocks:
        log_line("銘柄データが取得できなかったため終了します。")
        return

    for i, s in enumerate(stocks[:3], 1):
        log_line(
            f"  #{i} {s['name']}({s['code']}) {s['score']}pt [{s['signal_type']}] "
            f"{s['price']}円 ({s['order_method']} {s['rec_shares']}株 / 約{s['est_cost']:,}円)"
        )

    # 公開Webサイト（docs/index.html）を最新日本株データで自動更新
    try:
        from site_generator import build_public_site
        build_public_site()
        log_line("公開Webサイト(docs/index.html)を最新データで更新しました。")
    except Exception as e:
        log_line(f"Webサイト更新スキップ: {e}")

    env = load_env_dict()
    env = maybe_refresh_threads_token(env, state)
    status = get_api_status(env)
    summary_img = OUTPUT_DIR / result["summary_image"] if result.get("summary_image") else None

    # 重複チェック（祝日等で前回投稿日と同じ市場データだった場合はスキップ）
    last_posted_date = state.get("last_posted_scan_date", "")
    is_duplicate = (scan_date == last_posted_date) and not args.force

    if status["discord_ready"] and not is_duplicate:
        d_res = send_discord_notification(stocks, args.budget, summary_img, env)
        log_line(f"Discord通知: {'成功' if d_res.get('ok') else d_res.get('error')}")

    if args.auto_post:
        if is_duplicate:
            log_line(f"基準日 {scan_date} は既に投稿済みのため、重複投稿をスキップしました（休場日ガード）。")
            return

        drafts = result.get("drafts", {})
        posted_any = False

        if status["threads_ready"] and drafts.get("threads_text"):
            t_res = post_to_threads(drafts["threads_text"], env=env)
            if t_res.get("ok"):
                log_line(f"Threads自動投稿成功！ (ID: {t_res.get('id')})")
                posted_any = True
            else:
                log_line(f"Threads自動投稿エラー: {t_res.get('error')}")

        if status["x_ready"] and drafts.get("x_text"):
            x_res = post_to_x(drafts["x_text"], image_path=summary_img, env=env)
            if x_res.get("ok"):
                log_line(f"X自動投稿成功！ ({x_res.get('url')})")
                posted_any = True
            else:
                log_line(f"X自動投稿エラー: {x_res.get('error')}")

        if status["youtube_ready"] and len(stocks) >= 3:
            log_line("YouTube Shorts（BGM付き縦型動画）を自動生成中...")
            sh_res = generate_shorts_video(result, output_dir=OUTPUT_DIR, voice_gender="female", with_bgm=True)
            if sh_res.get("ok"):
                log_line(f"動画生成完了: {sh_res['video_file']} ({sh_res['duration_sec']}秒) -> YouTubeへアップロード中...")
                yt_res = upload_video_to_youtube(
                    video_path=OUTPUT_DIR / sh_res["video_file"],
                    title=sh_res["title"],
                    description=sh_res["description"],
                    env=env,
                )
                if yt_res.get("ok"):
                    log_line(f"YouTube自動アップロード成功！ ({yt_res.get('url')} / 公開状態: {yt_res.get('privacy_status')})")
                    posted_any = True
                else:
                    log_line(f"YouTubeアップロードエラー: {yt_res.get('error')}")
            else:
                log_line(f"YouTube動画生成エラー: {sh_res.get('error')}")

        if posted_any:
            state["last_posted_scan_date"] = scan_date
            state["last_posted_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            save_auto_state(state)
        elif not status["threads_ready"] and not status["x_ready"] and not status["youtube_ready"]:
            log_line("自動投稿対象のSNS APIが未設定のため投稿をスキップしました。")


if __name__ == "__main__":
    main()
