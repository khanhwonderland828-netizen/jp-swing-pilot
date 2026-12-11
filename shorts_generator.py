"""
YouTube Shorts / TikTok / Reels 向け 縦型（1080x1920）30秒ショート動画 自動生成エンジン
- 無料の自然な日本語AI音声（edge-tts）
- Pillowで高視認性の縦型スライド＋個別スイングチャート合成
- imageio-ffmpeg 同梱の ffmpeg で音声長に完全同期した MP4 を生成（OS依存ゼロ）
"""
from __future__ import annotations

import asyncio
import math
import re
import subprocess
import tempfile
import wave
from pathlib import Path
from typing import Any

import edge_tts
import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageFont

WIDTH = 1080
HEIGHT = 1920

VOICES = {
    "female": "ja-JP-NanamiNeural",
    "male": "ja-JP-KeitaNeural",
}


def _find_jp_font(bold: bool = True) -> str | None:
    """Windows / Linux 環境で日本語対応フォントを自動検索する。"""
    candidates = (
        [
            r"C:\Windows\Fonts\meiryob.ttc",
            r"C:\Windows\Fonts\YuGothB.ttc",
            r"C:\Windows\Fonts\msgothic.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJKjp-Bold.otf",
            "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
        ]
        if bold
        else [
            r"C:\Windows\Fonts\meiryo.ttc",
            r"C:\Windows\Fonts\YuGothM.ttc",
            r"C:\Windows\Fonts\msgothic.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/opentype/noto/NotoSansCJKjp-Regular.otf",
            "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        ]
    )
    for path in candidates:
        if Path(path).exists():
            return path
    return None


def _load_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    font_path = _find_jp_font(bold=bold)
    if font_path:
        try:
            return ImageFont.truetype(font_path, size=size)
        except Exception:
            pass
    return ImageFont.load_default()


def _draw_wrapped_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
    max_width: int,
    x: int,
    y: int,
    fill: str,
    line_spacing: int = 12,
    align_center: bool = False,
) -> int:
    """日本語テキストを指定幅で自動折り返し描画し、最終Y座標を返す。"""
    lines: list[str] = []
    for raw_line in text.split("\n"):
        buf = ""
        for ch in raw_line:
            test = buf + ch
            bbox = draw.textbbox((0, 0), test, font=font)
            if (bbox[2] - bbox[0]) > max_width and buf:
                lines.append(buf)
                buf = ch
            else:
                buf = test
        if buf:
            lines.append(buf)

    cur_y = y
    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=font)
        w = bbox[2] - bbox[0]
        h = bbox[3] - bbox[1]
        draw_x = x - w // 2 if align_center else x
        draw.text((draw_x, cur_y), line, font=font, fill=fill)
        cur_y += h + line_spacing
    return cur_y


def _create_base_canvas() -> tuple[Image.Image, ImageDraw.ImageDraw]:
    """洗練されたダークグラデーション背景の縦型キャンバス（1080x1920）を生成。"""
    img = Image.new("RGB", (WIDTH, HEIGHT), "#090e1c")
    draw = ImageDraw.Draw(img)
    # 縦グラデーション
    for y in range(HEIGHT):
        t = y / HEIGHT
        r = int(9 + (20 - 9) * t)
        g = int(14 + (32 - 14) * t)
        b = int(28 + (60 - 28) * t)
        draw.line([(0, y), (WIDTH, y)], fill=(r, g, b))
    # 上部アクセントバー
    draw.rectangle([(0, 0), (WIDTH, 18)], fill="#38bdf8")
    # ブランド透かし
    f_brand = _load_font(30, bold=True)
    draw.text((60, 52), "5万円株ラボ  |  Python日本株スイング自動分析", font=f_brand, fill="#7dd3fc")
    return img, draw


def _draw_subtitle_box(draw: ImageDraw.ImageDraw, subtitle: str) -> None:
    """画面下部（YouTube Shorts UIと被りにくい高さ）に大きな字幕ボックスを描画。"""
    box_top = 1470
    box_bottom = 1710
    draw.rounded_rectangle(
        [(48, box_top), (WIDTH - 48, box_bottom)],
        radius=26,
        fill="#050914",
        outline="#38bdf8",
        width=3,
    )
    f_sub = _load_font(42, bold=True)
    _draw_wrapped_text(
        draw,
        subtitle,
        font=f_sub,
        max_width=WIDTH - 150,
        x=WIDTH // 2,
        y=box_top + 36,
        fill="#ffffff",
        line_spacing=16,
        align_center=True,
    )


def _render_intro_slide(scan_date: str, budget: int, total_scanned: int, subtitle: str, out_path: Path) -> None:
    img, draw = _create_base_canvas()

    # 中央のキャッチバッジ
    draw.rounded_rectangle([(90, 320), (WIDTH - 90, 412)], radius=46, fill="#0284c7")
    f_tag = _load_font(34, bold=True)
    _draw_wrapped_text(draw, f"基準日 {scan_date} ｜ {total_scanned}銘柄を自動スキャン", f_tag, 860, WIDTH // 2, 344, "#ffffff", align_center=True)

    # メインタイトル
    f_big = _load_font(96, bold=True)
    _draw_wrapped_text(draw, f"予算{budget // 10000}万円で狙う", f_big, 960, WIDTH // 2, 510, "#fbbf24", align_center=True)
    f_big2 = _load_font(104, bold=True)
    _draw_wrapped_text(draw, "日本株スイング\n注目 TOP3", f_big2, 960, WIDTH // 2, 650, "#ffffff", line_spacing=28, align_center=True)

    # 条件カード
    draw.rounded_rectangle([(90, 990), (WIDTH - 90, 1290)], radius=28, fill="#131e36", outline="#334155", width=3)
    f_info = _load_font(40, bold=True)
    _draw_wrapped_text(
        draw,
        "・移動平均線 / MACD / RSI / 出来高\n・楽天かぶミニ＆単元株に自動対応\n・利確＆損切り目安まで自動算出",
        f_info,
        840,
        140,
        1045,
        "#e2e8f0",
        line_spacing=24,
    )

    _draw_subtitle_box(draw, subtitle)
    img.save(out_path)


def _render_rank_slide(
    rank: int,
    stock: dict[str, Any],
    chart_path: Path | None,
    subtitle: str,
    out_path: Path,
) -> None:
    img, draw = _create_base_canvas()

    rank_colors = {1: "#fbbf24", 2: "#cbd5e1", 3: "#f59e0b"}
    accent = rank_colors.get(rank, "#38bdf8")

    # 順位バッジ＆シグナル
    draw.rounded_rectangle([(60, 130), (310, 230)], radius=24, fill=accent)
    f_rank = _load_font(56, bold=True)
    _draw_wrapped_text(draw, f"第 {rank} 位", f_rank, 240, 185, 146, "#090e1c", align_center=True)

    draw.rounded_rectangle([(330, 136), (750, 224)], radius=20, fill="#1e293b", outline=accent, width=3)
    f_sig = _load_font(31, bold=True)
    _draw_wrapped_text(draw, f"シグナル: {stock['signal_type']}", f_sig, 400, 540, 160, accent, align_center=True)

    # スコアボックス
    draw.rounded_rectangle([(770, 130), (1020, 230)], radius=24, fill="#0f293a", outline="#34d399", width=3)
    f_score = _load_font(54, bold=True)
    _draw_wrapped_text(draw, f"{stock['score']} pt", f_score, 230, 895, 148, "#34d399", align_center=True)

    # 銘柄名・現在値
    f_name = _load_font(68, bold=True)
    draw.text((60, 265), f"{stock['name']} ({stock['code']})", font=f_name, fill="#ffffff")

    sign = "+" if stock["change_pct"] >= 0 else ""
    chg_color = "#34d399" if stock["change_pct"] >= 0 else "#fb7185"
    f_price = _load_font(50, bold=True)
    draw.text((60, 362), f"現在値 {stock['price']:,.1f}円", font=f_price, fill="#f8fafc")
    draw.text((540, 366), f"前日比 {sign}{stock['change_pct']}%", font=_load_font(44, bold=True), fill=chg_color)

    # チャート画像埋め込み（中央エリア）
    if chart_path and chart_path.exists():
        chart_img = Image.open(chart_path).convert("RGB")
        target_w = WIDTH - 96
        target_h = int(chart_img.height * (target_w / chart_img.width))
        if target_h > 620:
            target_h = 620
            target_w = int(chart_img.width * (target_h / chart_img.height))
        chart_resized = chart_img.resize((target_w, target_h), Image.Resampling.LANCZOS)
        paste_x = (WIDTH - target_w) // 2
        paste_y = 455
        draw.rounded_rectangle(
            [(paste_x - 6, paste_y - 6), (paste_x + target_w + 6, paste_y + target_h + 6)],
            radius=18,
            outline="#334155",
            width=4,
        )
        img.paste(chart_resized, (paste_x, paste_y))

    # 5万円注文プラン＆利確・損切りカード
    card_y = 1110
    draw.rounded_rectangle([(54, card_y), (WIDTH - 54, card_y + 315)], radius=24, fill="#131e36", outline="#2a3a5e", width=3)

    f_lbl = _load_font(30, bold=False)
    f_val = _load_font(40, bold=True)
    draw.text((90, card_y + 24), "5万円予算の目安プラン", font=f_lbl, fill="#94a3b8")
    draw.text(
        (90, card_y + 66),
        f"{stock['order_method']} {stock['rec_shares']}株（約{stock['est_cost']:,}円）",
        font=f_val,
        fill="#38bdf8",
    )

    draw.text((90, card_y + 148), "利確目安", font=f_lbl, fill="#94a3b8")
    draw.text(
        (90, card_y + 188),
        f"{stock['target_price']:,.1f}円 (+{stock['target_pct']}%)",
        font=f_val,
        fill="#34d399",
    )

    draw.text((575, card_y + 148), "損切り目安", font=f_lbl, fill="#94a3b8")
    draw.text(
        (575, card_y + 188),
        f"{stock['stop_price']:,.1f}円 ({stock['stop_pct']}%)",
        font=f_val,
        fill="#fb7185",
    )

    reason_text = stock["reasons"][0] if stock.get("reasons") else "テクニカル指標で上位抽出"
    draw.text((90, card_y + 258), f"注目点: {reason_text[:28]}", font=_load_font(30, bold=True), fill="#e2e8f0")

    _draw_subtitle_box(draw, subtitle)
    img.save(out_path)


def _render_outro_slide(top3: list[dict[str, Any]], scan_date: str, subtitle: str, out_path: Path) -> None:
    img, draw = _create_base_canvas()

    f_title = _load_font(68, bold=True)
    _draw_wrapped_text(draw, f"{scan_date} まとめ TOP3", f_title, 960, WIDTH // 2, 180, "#ffffff", align_center=True)

    y = 330
    colors = ["#fbbf24", "#cbd5e1", "#f59e0b"]
    for idx, s in enumerate(top3):
        draw.rounded_rectangle([(64, y), (WIDTH - 64, y + 210)], radius=24, fill="#131e36", outline=colors[idx], width=3)
        draw.text((100, y + 28), f"#{idx + 1}  {s['name']} ({s['code']})", font=_load_font(48, bold=True), fill="#ffffff")
        sign = "+" if s["change_pct"] >= 0 else ""
        draw.text(
            (100, y + 106),
            f"{s['price']:,.1f}円 ({sign}{s['change_pct']}%)  /  {s['score']}点 [{s['signal_type']}]",
            font=_load_font(36, bold=True),
            fill="#38bdf8",
        )
        y += 245

    # CTAボックス
    draw.rounded_rectangle([(80, 1110), (WIDTH - 80, 1340)], radius=28, fill="#0284c7")
    _draw_wrapped_text(
        draw,
        "平日毎日 自動更新中！\nチャンネル登録 ＆ 高評価で\n明日の注目株もチェック",
        _load_font(46, bold=True),
        880,
        WIDTH // 2,
        1140,
        "#ffffff",
        line_spacing=16,
        align_center=True,
    )

    # 免責
    _draw_wrapped_text(
        draw,
        "※Pythonによる客観的テクニカル検証ログであり、売買推奨ではありません。投資判断はご自身でお願いします。",
        _load_font(26, bold=False),
        940,
        WIDTH // 2,
        1375,
        "#94a3b8",
        align_center=True,
    )

    _draw_subtitle_box(draw, subtitle)
    img.save(out_path)


async def _synthesize_tts(text: str, voice: str, out_mp3: Path, rate: str = "+12%") -> None:
    communicate = edge_tts.Communicate(text=text, voice=voice, rate=rate)
    await communicate.save(str(out_mp3))


def _get_audio_duration(ffmpeg_exe: str, audio_path: Path) -> float:
    """ffmpegの出力から音声の長さ（秒）を取得する。"""
    proc = subprocess.run(
        [ffmpeg_exe, "-i", str(audio_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="ignore",
    )
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", proc.stderr)
    if m:
        h, mn, sec = int(m.group(1)), int(m.group(2)), float(m.group(3))
        return h * 3600 + mn * 60 + sec
    return 5.0


def _generate_subtle_bgm_wav(duration_sec: float, out_wav: Path, sample_rate: int = 24000) -> Path:
    """
    著作権100%フリーの落ち着いたニュース／テック系アンビエントBGM（WAV）を生成する。
    ナレーションの邪魔にならないよう柔らかく控えめに設計。
    """
    n_samples = int(sample_rate * max(1.0, duration_sec + 0.5))
    t = np.linspace(0, duration_sec + 0.5, n_samples, endpoint=False, dtype=np.float32)

    # おしゃれで落ち着いた4コード進行（Fmaj7 -> G6 -> Em7 -> Am7）を2.5秒ごとにループ
    chords = [
        [174.61, 220.00, 261.63, 329.63],  # Fmaj7
        [196.00, 246.94, 293.66, 329.63],  # G6
        [164.81, 196.00, 246.94, 293.66],  # Em7
        [220.00, 261.63, 329.63, 392.00],  # Am7
    ]
    bar_sec = 2.4
    signal = np.zeros(n_samples, dtype=np.float32)

    total_bars = int(math.ceil((duration_sec + 0.5) / bar_sec))
    for bar_idx in range(total_bars):
        start_s = bar_idx * bar_sec
        end_s = min(duration_sec + 0.5, (bar_idx + 1) * bar_sec)
        i0 = int(start_s * sample_rate)
        i1 = int(end_s * sample_rate)
        if i1 <= i0:
            continue
        seg_t = t[i0:i1] - start_s
        # 柔らかいフェードイン・フェードアウトのパッドエンベロープ
        env = np.minimum(seg_t / 0.35, 1.0) * np.minimum((bar_sec - seg_t).clip(min=0) / 0.35, 1.0)
        chord = chords[bar_idx % len(chords)]
        pad = np.zeros_like(seg_t)
        for freq in chord:
            pad += np.sin(2.0 * np.pi * freq * seg_t) * 0.16
            pad += np.sin(2.0 * np.pi * (freq * 2.0) * seg_t) * 0.025  # ほんのり倍音
        # 控えめなアルペジオ・プラック（0.6秒ごと）
        beat_phase = np.mod(seg_t, 0.6)
        pluck_env = np.exp(-beat_phase * 7.5) * 0.08
        note_idx = np.floor(seg_t / 0.6).astype(int) % len(chord)
        pluck_freq = np.array([chord[k] * 2.0 for k in note_idx], dtype=np.float32)
        pluck = np.sin(2.0 * np.pi * pluck_freq * beat_phase) * pluck_env

        signal[i0:i1] += (pad * env + pluck)

    # 全体フェードイン(0.8s) & ラストフェードアウト(1.8s)
    fade_in = np.minimum(t / 0.8, 1.0)
    fade_out = np.minimum(((duration_sec + 0.2) - t).clip(min=0) / 1.8, 1.0)
    signal = signal * fade_in * fade_out

    # 正規化して控えめ音量に
    peak = float(np.max(np.abs(signal))) or 1.0
    signal = (signal / peak) * 0.55
    pcm = (signal * 32767.0).astype(np.int16)

    with wave.open(str(out_wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    return out_wav


def generate_youtube_shorts_metadata(stocks: list[dict[str, Any]], budget: int, scan_date: str) -> dict[str, str]:
    """YouTube Shorts投稿用のタイトル・説明欄・タグを自動生成する。"""
    top3 = stocks[:3]
    top1 = top3[0] if top3 else None
    title = (
        f"【5万円日本株】{scan_date} スイング注目TOP3！1位は{top1['name']}({top1['score']}点) #Shorts"
        if top1
        else f"【5万円日本株】{scan_date} スイング注目TOP3 #Shorts"
    )
    lines = [
        f"📊 {scan_date}｜予算{budget // 10000}万円から始める日本株スイング自動分析TOP3",
        "",
        "自作のPythonツールで東証の主要銘柄を毎日自動スキャンし、移動平均線・MACD・RSI・出来高でスコア化しています。",
        "",
    ]
    for i, s in enumerate(top3, 1):
        sign = "+" if s["change_pct"] >= 0 else ""
        lines.append(
            f"【{i}位】{s['name']} ({s['code']}) — {s['score']}点 [{s['signal_type']}]\n"
            f"現在値: {s['price']:,.1f}円 ({sign}{s['change_pct']}%) / {s['order_method']} {s['rec_shares']}株(約{s['est_cost']:,}円)\n"
            f"利確目安: {s['target_price']:,.1f}円 (+{s['target_pct']}%) / 損切り目安: {s['stop_price']:,.1f}円 ({s['stop_pct']}%)"
        )
    lines.extend(
        [
            "",
            "※本動画はPythonによる客観的なテクニカル指標の検証ログであり、特定銘柄の売買を推奨するものではありません。投資判断はご自身の責任でお願いいたします。",
            "",
            "#Shorts #日本株 #スイングトレード #株式投資 #かぶミニ #楽天証券 #5万円投資",
        ]
    )
    return {
        "title": title[:100],
        "description": "\n".join(lines),
    }


def generate_shorts_video(
    scan_data: dict[str, Any],
    output_dir: Path,
    voice_gender: str = "female",
    with_bgm: bool = True,
) -> dict[str, Any]:
    """スキャン結果から約30秒の縦型YouTube Shorts動画（MP4）を生成する。"""
    stocks = scan_data.get("stocks", [])
    if len(stocks) < 3:
        return {"ok": False, "error": "動画生成には3銘柄以上のスキャン結果が必要です。"}

    top3 = stocks[:3]
    budget = int(scan_data.get("budget", 50000))
    scan_date = str(scan_data.get("scan_date", ""))
    total_scanned = int(scan_data.get("total_scanned", len(stocks)))
    date_tag = scan_date.replace("-", "") or "latest"

    voice_name = VOICES.get(voice_gender, VOICES["female"])
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    out_mp4 = output_dir / f"shorts_{date_tag}.mp4"
    output_dir.mkdir(parents=True, exist_ok=True)

    # シーンごとの台本（3位 → 2位 → 1位の王道カウントダウン構成）
    date_speech = scan_date
    try:
        parts = scan_date.split("-")
        date_speech = f"{int(parts[1])}月{int(parts[2])}日"
    except Exception:
        pass

    s3, s2, s1 = top3[2], top3[1], top3[0]
    scenes = [
        {
            "kind": "intro",
            "speech": f"予算{budget // 10000}万円で狙う！{date_speech}の日本株スイング注目トップ3！第3位から発表します！",
            "subtitle": f"予算{budget // 10000}万円で狙う！\n{date_speech}の日本株スイングTOP3を発表！",
        },
        {
            "kind": "rank",
            "rank": 3,
            "stock": s3,
            "speech": f"第3位、{s3['name']}。現在値{int(round(s3['price']))}円、スコア{s3['score']}点の{s3['signal_type']}。利確目安はプラス{s3['target_pct']}パーセントです。",
            "subtitle": f"第3位：{s3['name']}（{s3['score']}点）\n{s3['signal_type']}・利確目安 +{s3['target_pct']}%",
        },
        {
            "kind": "rank",
            "rank": 2,
            "stock": s2,
            "speech": f"第2位、{s2['name']}。現在値{int(round(s2['price']))}円、スコア{s2['score']}点の{s2['signal_type']}。予算内で{s2['rec_shares']}株が目安です。",
            "subtitle": f"第2位：{s2['name']}（{s2['score']}点）\n{s2['signal_type']}・予算内目安 {s2['rec_shares']}株",
        },
        {
            "kind": "rank",
            "rank": 1,
            "stock": s1,
            "speech": f"そして第1位は、{s1['name']}！現在値{int(round(s1['price']))}円、スコア{s1['score']}点の{s1['signal_type']}です！",
            "subtitle": f"第1位：{s1['name']}！\n現在値 {s1['price']:,.1f}円 / スコア {s1['score']}点",
        },
        {
            "kind": "outro",
            "speech": "以上、本日の注目トップ3でした。投資判断はご自身で。毎日更新するのでチャンネル登録でチェックしてね！",
            "subtitle": "毎日更新中！チャンネル登録＆高評価で\n明日の注目株もチェック！",
        },
    ]

    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        segment_files: list[Path] = []
        total_duration = 0.0

        for idx, sc in enumerate(scenes):
            img_path = tmp_dir / f"slide_{idx}.png"
            mp3_path = tmp_dir / f"voice_{idx}.mp3"
            seg_mp4 = tmp_dir / f"seg_{idx}.mp4"

            # スライド画像生成
            if sc["kind"] == "intro":
                _render_intro_slide(scan_date, budget, total_scanned, sc["subtitle"], img_path)
            elif sc["kind"] == "rank":
                st = sc["stock"]
                c_file = st.get("chart_file", "")
                c_path = (output_dir / c_file) if c_file else None
                _render_rank_slide(sc["rank"], st, c_path, sc["subtitle"], img_path)
            else:
                _render_outro_slide(top3, scan_date, sc["subtitle"], img_path)

            # 日本語AI音声生成
            asyncio.run(_synthesize_tts(sc["speech"], voice=voice_name, out_mp3=mp3_path))
            dur = _get_audio_duration(ffmpeg_exe, mp3_path) + 0.35
            total_duration += dur

            # スライド＋音声を1セグメントMP4に変換
            cmd_seg = [
                ffmpeg_exe,
                "-y",
                "-loop", "1",
                "-i", str(img_path),
                "-i", str(mp3_path),
                "-c:v", "libx264",
                "-tune", "stillimage",
                "-r", "30",
                "-pix_fmt", "yuv420p",
                "-c:a", "aac",
                "-b:a", "192k",
                "-t", f"{dur:.2f}",
                "-shortest",
                str(seg_mp4),
            ]
            p = subprocess.run(cmd_seg, capture_output=True, text=True, encoding="utf-8", errors="ignore")
            if p.returncode != 0:
                return {"ok": False, "error": f"セグメント動画作成エラー: {p.stderr[-300:]}"}
            segment_files.append(seg_mp4)

        # 全セグメントを結合して1本のMP4に
        concat_txt = tmp_dir / "concat.txt"
        concat_txt.write_text(
            "\n".join(f"file '{f.as_posix()}'" for f in segment_files),
            encoding="utf-8",
        )
        raw_mp4 = tmp_dir / "raw_concat.mp4" if with_bgm else out_mp4
        cmd_concat = [
            ffmpeg_exe,
            "-y",
            "-f", "concat",
            "-safe", "0",
            "-i", str(concat_txt),
            "-c", "copy",
            str(raw_mp4),
        ]
        p2 = subprocess.run(cmd_concat, capture_output=True, text=True, encoding="utf-8", errors="ignore")
        if p2.returncode != 0:
            return {"ok": False, "error": f"動画結合エラー: {p2.stderr[-300:]}"}

        # さりげないBGMをミックス（assets/bgm.mp3 があれば優先、なければオリジナルBGM自動生成）
        if with_bgm:
            custom_bgm = output_dir.parent / "assets" / "bgm.mp3"
            bgm_source = custom_bgm if custom_bgm.exists() else _generate_subtle_bgm_wav(total_duration, tmp_dir / "bgm.wav")
            cmd_mix = [
                ffmpeg_exe,
                "-y",
                "-i", str(raw_mp4),
                "-stream_loop", "-1",
                "-i", str(bgm_source),
                "-filter_complex",
                "[0:a]volume=1.0[vo];[1:a]volume=0.16[bg];[vo][bg]amix=inputs=2:duration=first:dropout_transition=2[aout]",
                "-map", "0:v:0",
                "-map", "[aout]",
                "-c:v", "copy",
                "-c:a", "aac",
                "-b:a", "192k",
                "-shortest",
                str(out_mp4),
            ]
            p3 = subprocess.run(cmd_mix, capture_output=True, text=True, encoding="utf-8", errors="ignore")
            if p3.returncode != 0:
                return {"ok": False, "error": f"BGMミックスエラー: {p3.stderr[-300:]}"}

    meta = generate_youtube_shorts_metadata(stocks, budget, scan_date)
    return {
        "ok": True,
        "video_file": out_mp4.name,
        "video_path": str(out_mp4),
        "duration_sec": round(total_duration, 1),
        "title": meta["title"],
        "description": meta["description"],
    }
