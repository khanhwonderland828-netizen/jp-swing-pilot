"""
毎朝7時（米国市場クローズ直後）用：米国株・ドル円・ビットコイン自動分析
＆ BGM付き30秒YouTube Shorts縦型動画生成 ＆ Threads / YouTube 自動投稿エンジン
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import subprocess
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any

import imageio_ffmpeg
import requests
from PIL import Image, ImageDraw

from app import DATA_DIR, OUTPUT_DIR, load_env_dict
from shorts_generator import (
    HEIGHT,
    VOICES,
    WIDTH,
    _create_base_canvas,
    _draw_subtitle_box,
    _draw_wrapped_text,
    _generate_subtle_bgm_wav,
    _get_audio_duration,
    _load_font,
    _synthesize_tts,
)
from sns_manager import get_api_status, post_to_threads, post_to_x
from youtube_uploader import upload_video_to_youtube

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
}

MORNING_CACHE_PATH = DATA_DIR / "latest_morning.json"
MORNING_STATE_PATH = DATA_DIR / "morning_state.json"
MORNING_LOG_PATH = DATA_DIR / "morning_log.txt"

MARKET_SYMBOLS = [
    # 主要指数・為替・仮想通貨
    {"symbol": "^GSPC", "name": "S&P500", "group": "macro", "unit": "pt", "decimals": 1},
    {"symbol": "^IXIC", "name": "NASDAQ", "group": "macro", "unit": "pt", "decimals": 1},
    {"symbol": "^DJI", "name": "NYダウ", "group": "macro", "unit": "ドル", "decimals": 0},
    {"symbol": "JPY=X", "name": "ドル円", "group": "fx", "unit": "円", "decimals": 2},
    {"symbol": "BTC-USD", "name": "ビットコイン", "group": "crypto", "unit": "ドル", "decimals": 0},
    {"symbol": "ETH-USD", "name": "イーサリアム", "group": "crypto", "unit": "ドル", "decimals": 0},
    # 注目米国テック株
    {"symbol": "NVDA", "name": "NVIDIA", "group": "tech", "unit": "ドル", "decimals": 2},
    {"symbol": "TSLA", "name": "テスラ", "group": "tech", "unit": "ドル", "decimals": 2},
    {"symbol": "AAPL", "name": "Apple", "group": "tech", "unit": "ドル", "decimals": 2},
    {"symbol": "MSFT", "name": "Microsoft", "group": "tech", "unit": "ドル", "decimals": 2},
    {"symbol": "AMZN", "name": "Amazon", "group": "tech", "unit": "ドル", "decimals": 2},
    {"symbol": "META", "name": "Meta", "group": "tech", "unit": "ドル", "decimals": 2},
]


def log_line(msg: str) -> None:
    ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    line = f"[{ts}] [MORNING] {msg}"
    print(line)
    MORNING_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
    with MORNING_LOG_PATH.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def fetch_quote(item: dict[str, Any]) -> dict[str, Any] | None:
    """Yahoo Finance Chart API から最新値・前日比を取得する。"""
    sym = item["symbol"]
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{sym}"
    try:
        resp = requests.get(url, params={"range": "5d", "interval": "1d"}, headers=HEADERS, timeout=12)
        if resp.status_code != 200:
            return None
        res_list = resp.json().get("chart", {}).get("result")
        if not res_list:
            return None
        result = res_list[0]
        closes = [c for c in (result.get("indicators", {}).get("quote", [{}])[0].get("close") or []) if c is not None]
        timestamps = result.get("timestamp") or []
        if len(closes) < 2:
            return None
        price = float(closes[-1])
        prev = float(closes[-2])
        chg_pct = (price - prev) / prev * 100.0 if prev > 0 else 0.0
        dec = item.get("decimals", 2)
        last_date = datetime.fromtimestamp(timestamps[-1]).strftime("%Y-%m-%d") if timestamps else datetime.now().strftime("%Y-%m-%d")
        return {
            "symbol": sym,
            "name": item["name"],
            "group": item["group"],
            "unit": item["unit"],
            "decimals": dec,
            "price": round(price, dec),
            "change_pct": round(chg_pct, 2),
            "date": last_date,
        }
    except Exception:
        return None


def scan_morning_market() -> dict[str, Any]:
    """米国株・ドル円・BTCを並列取得して市況サマリーを作成する。"""
    items: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(fetch_quote, it): it for it in MARKET_SYMBOLS}
        for f in as_completed(futs):
            res = f.result()
            if res:
                items[res["symbol"]] = res

    macros = [items[s["symbol"]] for s in MARKET_SYMBOLS if s["group"] in ("macro", "fx", "crypto") and s["symbol"] in items]
    techs = [items[s["symbol"]] for s in MARKET_SYMBOLS if s["group"] == "tech" and s["symbol"] in items]
    techs_sorted = sorted(techs, key=lambda x: abs(x["change_pct"]), reverse=True)

    sp = items.get("^GSPC", {}).get("change_pct", 0.0)
    nq = items.get("^IXIC", {}).get("change_pct", 0.0)
    avg_us = (sp + nq) / 2.0
    if avg_us >= 0.8:
        mood = "リスクオン（全面高ムード）"
        mood_short = "強気の上昇相場"
    elif avg_us >= 0.15:
        mood = "堅調（じわり上昇）"
        mood_short = "底堅い展開"
    elif avg_us <= -0.8:
        mood = "リスクオフ（調整・警戒ムード）"
        mood_short = "軟調な下落相場"
    elif avg_us <= -0.15:
        mood = "やや軟調（様子見）"
        mood_short = "やや弱含み"
    else:
        mood = "方向感まちまち（小動き）"
        mood_short = "小動きの展開"

    market_date = items.get("^GSPC", {}).get("date") or datetime.now().strftime("%Y-%m-%d")
    today_jp = datetime.now().strftime("%Y-%m-%d")

    payload = {
        "scanned_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "today_jp": today_jp,
        "market_date": market_date,
        "mood": mood,
        "mood_short": mood_short,
        "macros": macros,
        "techs": techs_sorted,
        "by_symbol": items,
    }
    MORNING_CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
    MORNING_CACHE_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def _fmt_price(item: dict[str, Any]) -> str:
    dec = item.get("decimals", 2)
    val = item["price"]
    if dec == 0:
        return f"{int(round(val)):,}{item['unit']}"
    return f"{val:,.{dec}f}{item['unit']}"


def generate_morning_threads_text(data: dict[str, Any]) -> str:
    """毎朝7時のThreads用テキスト（500字以内）を生成する。"""
    today_jp = data["today_jp"]
    m = data["by_symbol"]
    lines = [
        f"☀️ {today_jp} 朝7時の市況速報｜米国株・ドル円・BTC",
        f"昨晩のムード：{data['mood']}",
        "",
    ]
    for sym in ("^GSPC", "^IXIC", "JPY=X", "BTC-USD"):
        if sym in m:
            it = m[sym]
            sign = "+" if it["change_pct"] >= 0 else ""
            lines.append(f"・{it['name']}：{_fmt_price(it)}（{sign}{it['change_pct']}%）")

    top_tech = data["techs"][:3]
    if top_tech:
        lines.append("")
        lines.append("🔥 昨晩大きく動いた注目米国株")
        for it in top_tech:
            sign = "+" if it["change_pct"] >= 0 else ""
            lines.append(f"・{it['name']}：{_fmt_price(it)}（{sign}{it['change_pct']}%）")

    lines.extend(
        [
            "",
            "今日の日本株の寄り付きチェックにどうぞ！",
            "※自動集計ログ・投資判断はご自身で",
            "#米国株 #ドル円 #ビットコイン #新NISA #投資自動化",
        ]
    )
    txt = "\n".join(lines)
    return txt[:495]


def _render_morning_intro(data: dict[str, Any], subtitle: str, out_path: Path) -> None:
    img, draw = _create_base_canvas()
    draw.rounded_rectangle([(90, 310), (WIDTH - 90, 402)], radius=46, fill="#0284c7")
    _draw_wrapped_text(
        draw,
        f"{data['today_jp']} 朝7時のマーケット速報",
        _load_font(36, bold=True),
        860,
        WIDTH // 2,
        334,
        "#ffffff",
        align_center=True,
    )
    _draw_wrapped_text(
        draw,
        "30秒でわかる！",
        _load_font(86, bold=True),
        960,
        WIDTH // 2,
        490,
        "#fbbf24",
        align_center=True,
    )
    _draw_wrapped_text(
        draw,
        "米国株・ドル円\nビットコイン",
        _load_font(102, bold=True),
        960,
        WIDTH // 2,
        625,
        "#ffffff",
        line_spacing=26,
        align_center=True,
    )
    draw.rounded_rectangle([(90, 980), (WIDTH - 90, 1210)], radius=28, fill="#131e36", outline="#38bdf8", width=3)
    _draw_wrapped_text(
        draw,
        f"昨晩の相場ムード\n{data['mood']}",
        _load_font(46, bold=True),
        840,
        WIDTH // 2,
        1030,
        "#7dd3fc",
        line_spacing=20,
        align_center=True,
    )
    _draw_subtitle_box(draw, subtitle)
    img.save(out_path)


def _render_morning_cards_slide(
    heading: str,
    cards: list[dict[str, Any]],
    subtitle: str,
    out_path: Path,
) -> None:
    img, draw = _create_base_canvas()
    _draw_wrapped_text(draw, heading, _load_font(62, bold=True), 960, WIDTH // 2, 165, "#ffffff", align_center=True)

    y = 310
    card_h = 245 if len(cards) <= 4 else 195
    gap = 28
    for it in cards[:4]:
        sign = "+" if it["change_pct"] >= 0 else ""
        chg_col = "#34d399" if it["change_pct"] >= 0 else "#fb7185"
        draw.rounded_rectangle(
            [(60, y), (WIDTH - 60, y + card_h)],
            radius=26,
            fill="#131e36",
            outline=chg_col,
            width=3,
        )
        draw.text((100, y + 32), it["name"], font=_load_font(54, bold=True), fill="#ffffff")
        draw.text((100, y + 118), _fmt_price(it), font=_load_font(52, bold=True), fill="#7dd3fc")
        _draw_wrapped_text(
            draw,
            f"{sign}{it['change_pct']}%",
            _load_font(64, bold=True),
            340,
            WIDTH - 230,
            y + 78,
            chg_col,
            align_center=True,
        )
        y += card_h + gap

    _draw_subtitle_box(draw, subtitle)
    img.save(out_path)


def _render_morning_outro(data: dict[str, Any], subtitle: str, out_path: Path) -> None:
    img, draw = _create_base_canvas()
    _draw_wrapped_text(draw, "今日の日本株に備えよう！", _load_font(64, bold=True), 960, WIDTH // 2, 240, "#fbbf24", align_center=True)

    draw.rounded_rectangle([(80, 420), (WIDTH - 80, 920)], radius=30, fill="#131e36", outline="#38bdf8", width=3)
    _draw_wrapped_text(
        draw,
        "📅 毎日2回 フル自動配信中！\n\n☀️ 朝7:00：米国株・ドル円・BTC速報\n📈 夕方16:30：5万円日本株スイングTOP3",
        _load_font(42, bold=True),
        860,
        WIDTH // 2,
        500,
        "#f8fafc",
        line_spacing=22,
        align_center=True,
    )

    draw.rounded_rectangle([(80, 1020), (WIDTH - 80, 1260)], radius=28, fill="#0284c7")
    _draw_wrapped_text(
        draw,
        "チャンネル登録＆高評価で\n毎朝の相場チェックを時短しよう！",
        _load_font(46, bold=True),
        880,
        WIDTH // 2,
        1075,
        "#ffffff",
        line_spacing=18,
        align_center=True,
    )
    _draw_wrapped_text(
        draw,
        "※自動集計ログであり投資助言ではありません。投資判断はご自身でお願いします。",
        _load_font(26, bold=False),
        940,
        WIDTH // 2,
        1330,
        "#94a3b8",
        align_center=True,
    )
    _draw_subtitle_box(draw, subtitle)
    img.save(out_path)


def generate_morning_shorts_video(data: dict[str, Any], output_dir: Path, voice_gender: str = "female") -> dict[str, Any]:
    """毎朝7時用のBGM付き縦型YouTube Shorts（約30秒）を生成する。"""
    m = data["by_symbol"]
    if not m:
        return {"ok": False, "error": "市況データが取得できませんでした。"}

    date_tag = data["today_jp"].replace("-", "")
    out_mp4 = output_dir / f"morning_shorts_{date_tag}.mp4"
    output_dir.mkdir(parents=True, exist_ok=True)
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    voice_name = VOICES.get(voice_gender, VOICES["female"])

    parts = data["today_jp"].split("-")
    date_speech = f"{int(parts[1])}月{int(parts[2])}日"

    sp = m.get("^GSPC")
    nq = m.get("^IXIC")
    fx = m.get("JPY=X")
    btc = m.get("BTC-USD")
    macro_cards = [x for x in (sp, nq, fx, btc) if x]
    tech_cards = data["techs"][:4]

    def _chg_speech(item: dict[str, Any] | None) -> str:
        if not item:
            return ""
        sign = "プラス" if item["change_pct"] >= 0 else "マイナス"
        return f"{item['name']}は{sign}{abs(item['change_pct'])}パーセント。"

    macro_speech = "".join(_chg_speech(x) for x in macro_cards[:3])
    if btc:
        sign_b = "プラス" if btc["change_pct"] >= 0 else "マイナス"
        macro_speech += f"ビットコインは{sign_b}{abs(btc['change_pct'])}パーセントです。"

    top_t = tech_cards[0] if tech_cards else None
    tech_speech = (
        f"注目米国株では、{top_t['name']}が{'プラス' if top_t['change_pct'] >= 0 else 'マイナス'}{abs(top_t['change_pct'])}パーセントと大きく動きました。"
        if top_t
        else "主要テック株も方向感を探る展開でした。"
    )
    if len(tech_cards) >= 2:
        t2 = tech_cards[1]
        tech_speech += f"{t2['name']}は{'プラス' if t2['change_pct'] >= 0 else 'マイナス'}{abs(t2['change_pct'])}パーセントです。"

    scenes = [
        {
            "kind": "intro",
            "speech": f"おはようございます！{date_speech}、朝7時の米国株、ドル円、ビットコイン速報です！昨晩は{data['mood_short']}でした。",
            "subtitle": f"{date_speech} 朝7時の市況速報！\n昨晩は「{data['mood_short']}」",
        },
        {
            "kind": "macro",
            "heading": "米国指数・ドル円・BTC",
            "cards": macro_cards,
            "speech": macro_speech,
            "subtitle": f"S&P500 {sp['change_pct']:+.2f}% / ドル円 {fx['price']:.2f}円\nBTC {btc['change_pct']:+.2f}%"
            if (sp and fx and btc)
            else "主要指数・為替・仮想通貨まとめ",
        },
        {
            "kind": "tech",
            "heading": "🔥 動いた注目米国株",
            "cards": tech_cards,
            "speech": tech_speech,
            "subtitle": f"注目：{top_t['name']} {top_t['change_pct']:+.2f}%！\n米国ハイテク株の動きをチェック"
            if top_t
            else "注目米国テック株の動き",
        },
        {
            "kind": "outro",
            "speech": "夕方4時半には5万円日本株スイングトップ3も配信します！チャンネル登録して毎日チェックしてね！",
            "subtitle": "夕方16:30は日本株スイングTOP3配信！\nチャンネル登録で毎日チェック",
        },
    ]

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        seg_files: list[Path] = []
        total_dur = 0.0

        for idx, sc in enumerate(scenes):
            img_path = tmp_dir / f"m_slide_{idx}.png"
            mp3_path = tmp_dir / f"m_voice_{idx}.mp3"
            seg_mp4 = tmp_dir / f"m_seg_{idx}.mp4"

            if sc["kind"] == "intro":
                _render_morning_intro(data, sc["subtitle"], img_path)
            elif sc["kind"] in ("macro", "tech"):
                _render_morning_cards_slide(sc["heading"], sc["cards"], sc["subtitle"], img_path)
            else:
                _render_morning_outro(data, sc["subtitle"], img_path)

            asyncio.run(_synthesize_tts(sc["speech"], voice=voice_name, out_mp3=mp3_path, rate="+14%"))
            dur = _get_audio_duration(ffmpeg_exe, mp3_path) + 0.35
            total_dur += dur

            cmd_seg = [
                ffmpeg_exe, "-y", "-loop", "1", "-i", str(img_path), "-i", str(mp3_path),
                "-c:v", "libx264", "-tune", "stillimage", "-r", "30", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "192k", "-t", f"{dur:.2f}", "-shortest", str(seg_mp4),
            ]
            p = subprocess.run(cmd_seg, capture_output=True, text=True, encoding="utf-8", errors="ignore")
            if p.returncode != 0:
                return {"ok": False, "error": f"朝動画セグメント生成エラー: {p.stderr[-300:]}"}
            seg_files.append(seg_mp4)

        concat_txt = tmp_dir / "concat.txt"
        concat_txt.write_text("\n".join(f"file '{f.as_posix()}'" for f in seg_files), encoding="utf-8")
        raw_mp4 = tmp_dir / "raw.mp4"
        subprocess.run(
            [ffmpeg_exe, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_txt), "-c", "copy", str(raw_mp4)],
            capture_output=True,
            check=True,
        )

        custom_bgm = output_dir.parent / "assets" / "bgm.mp3"
        bgm_source = custom_bgm if custom_bgm.exists() else _generate_subtle_bgm_wav(total_dur, tmp_dir / "bgm.wav")
        subprocess.run(
            [
                ffmpeg_exe, "-y", "-i", str(raw_mp4), "-stream_loop", "-1", "-i", str(bgm_source),
                "-filter_complex",
                "[0:a]volume=1.0[vo];[1:a]volume=0.16[bg];[vo][bg]amix=inputs=2:duration=first:dropout_transition=2[aout]",
                "-map", "0:v:0", "-map", "[aout]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                "-shortest", str(out_mp4),
            ],
            capture_output=True,
            check=True,
        )

    title = f"【朝7時速報】{data['today_jp']} 米国株・ドル円・ビットコイン30秒まとめ #Shorts"
    desc = generate_morning_threads_text(data) + "\n#Shorts #米国株 #SP500 #ドル円 #ビットコイン #新NISA"
    return {
        "ok": True,
        "video_file": out_mp4.name,
        "video_path": str(out_mp4),
        "duration_sec": round(total_dur, 1),
        "title": title[:100],
        "description": desc,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="毎朝7時 米国株・ドル円・BTC 自動速報＆投稿")
    parser.add_argument("--auto-post", action="store_true", help="Threads＆YouTubeへ自動投稿を実行する")
    parser.add_argument("--force", action="store_true", help="同日重複ガードを無視して実行する")
    args = parser.parse_args()

    state: dict[str, Any] = {}
    if MORNING_STATE_PATH.exists():
        try:
            state = json.loads(MORNING_STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            state = {}

    log_line("米国株・ドル円・BTC 自動スキャン開始...")
    data = scan_morning_market()
    market_date = data["market_date"]
    log_line(f"取得完了（米国市場基準日: {market_date} / ムード: {data['mood']}）")

    # 公開Webサイトも最新朝市況で更新
    try:
        from site_generator import build_public_site
        build_public_site()
        log_line("公開Webサイト(docs/index.html)を朝市況で更新しました。")
    except Exception as e:
        log_line(f"Webサイト更新スキップ: {e}")

    if not args.auto_post:
        return

    if state.get("last_posted_market_date") == market_date and not args.force:
        log_line(f"米国基準日 {market_date} は投稿済みのためスキップしました（休場日ガード）。")
        return

    env = load_env_dict()
    status = get_api_status(env)
    posted_any = False

    if status["threads_ready"]:
        th_text = generate_morning_threads_text(data)
        t_res = post_to_threads(th_text, env=env)
        if t_res.get("ok"):
            log_line(f"朝Threads自動投稿成功！ (ID: {t_res.get('id')})")
            posted_any = True
        else:
            log_line(f"朝Threads投稿エラー: {t_res.get('error')}")

    if status["youtube_ready"]:
        sh_res = generate_morning_shorts_video(data, output_dir=OUTPUT_DIR, voice_gender="female")
        if sh_res.get("ok"):
            log_line(f"朝ショート動画生成完了 ({sh_res['duration_sec']}秒) -> YouTubeアップロード中...")
            yt_res = upload_video_to_youtube(
                video_path=OUTPUT_DIR / sh_res["video_file"],
                title=sh_res["title"],
                description=sh_res["description"],
                env=env,
                tags=["Shorts", "米国株", "SP500", "NASDAQ", "ドル円", "ビットコイン", "新NISA"],
            )
            if yt_res.get("ok"):
                log_line(f"朝YouTube自動アップロード成功！ ({yt_res.get('url')} / {yt_res.get('privacy_status')})")
                posted_any = True
            else:
                log_line(f"朝YouTubeアップロードエラー: {yt_res.get('error')}")
        else:
            log_line(f"朝動画生成エラー: {sh_res.get('error')}")

    if posted_any:
        state["last_posted_market_date"] = market_date
        state["last_posted_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        MORNING_STATE_PATH.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
