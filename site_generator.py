"""
毎日自動更新される公開Webサイト（GitHub Pages: docs/index.html）生成エンジン
- 夕方16:30の日本株47銘柄スイング分析（TOP3チャート＋全銘柄検索テーブル）
- 朝7:00の米国株・ドル円・ビットコイン市況サマリー
- affiliates.json から証券口座・投資本アフィリエイト枠＆AdSense枠を自動埋め込み
"""
from __future__ import annotations

import html
import json
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
OUTPUT_DIR = BASE_DIR / "output"
DOCS_DIR = BASE_DIR / "docs"
DOCS_IMG_DIR = DOCS_DIR / "images"
AFFILIATES_PATH = BASE_DIR / "affiliates.json"


def _load_json(path: Path) -> dict[str, Any]:
    if path.exists():
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def _esc(val: Any) -> str:
    return html.escape(str(val or ""))


def build_public_site() -> Path:
    """最新の日本株スキャン＋朝市況＋アフィリエイト設定から docs/index.html を生成する。"""
    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    DOCS_IMG_DIR.mkdir(parents=True, exist_ok=True)

    jp = _load_json(DATA_DIR / "latest_scan.json")
    morning = _load_json(DATA_DIR / "latest_morning.json")
    aff = _load_json(AFFILIATES_PATH)

    stocks: list[dict[str, Any]] = jp.get("stocks") or []
    scan_date = jp.get("scan_date") or datetime.now().strftime("%Y-%m-%d")
    budget = int(jp.get("budget") or 50000)

    # 画像を docs/images/ にコピー（古い画像は整理）
    summary_rel = ""
    if jp.get("summary_image"):
        src = OUTPUT_DIR / jp["summary_image"]
        if src.exists():
            dst = DOCS_IMG_DIR / "summary_latest.png"
            shutil.copy2(src, dst)
            summary_rel = "images/summary_latest.png"

    top3_chart_rels: dict[str, str] = {}
    for idx, s in enumerate(stocks[:3], 1):
        cfile = s.get("chart_file", "")
        if cfile and (OUTPUT_DIR / cfile).exists():
            dst_name = f"top{idx}_chart.png"
            shutil.copy2(OUTPUT_DIR / cfile, DOCS_IMG_DIR / dst_name)
            top3_chart_rels[s["code"]] = f"images/{dst_name}"

    # --- 朝市況セクション HTML ---
    morning_html = ""
    if morning.get("macros"):
        macro_cards = []
        for it in morning["macros"]:
            sign = "+" if it["change_pct"] >= 0 else ""
            cls = "pos" if it["change_pct"] >= 0 else "neg"
            dec = it.get("decimals", 2)
            p_str = f"{int(round(it['price'])):,}" if dec == 0 else f"{it['price']:,.{dec}f}"
            macro_cards.append(
                f"""<div class="mini-card">
                  <div class="mini-name">{_esc(it['name'])}</div>
                  <div class="mini-price">{p_str}<span class="unit">{_esc(it['unit'])}</span></div>
                  <div class="mini-chg {cls}">{sign}{it['change_pct']}%</div>
                </div>"""
            )
        tech_pills = []
        for it in (morning.get("techs") or [])[:6]:
            sign = "+" if it["change_pct"] >= 0 else ""
            cls = "pos" if it["change_pct"] >= 0 else "neg"
            tech_pills.append(
                f"""<span class="tech-pill">{_esc(it['name'])} <strong class="{cls}">{sign}{it['change_pct']}%</strong></span>"""
            )
        morning_html = f"""
        <section class="panel">
          <div class="panel-head">
            <h2>☀️ 朝7時の米国株・ドル円・ビットコイン速報</h2>
            <span class="muted">更新: {_esc(morning.get('today_jp', ''))} ｜ 昨晩ムード: <strong>{_esc(morning.get('mood', ''))}</strong></span>
          </div>
          <div class="mini-grid">{''.join(macro_cards)}</div>
          <div class="tech-strip">{''.join(tech_pills)}</div>
        </section>
        """

    # --- TOP3 カード HTML ---
    top3_cards = []
    for idx, s in enumerate(stocks[:3], 1):
        sign = "+" if s["change_pct"] >= 0 else ""
        cls = "pos" if s["change_pct"] >= 0 else "neg"
        chart_img = top3_chart_rels.get(s["code"], "")
        chart_tag = f'<img src="{chart_img}" alt="{_esc(s["name"])} チャート" class="chart-img" loading="lazy" />' if chart_img else ""
        reasons_li = "".join(f"<li>{_esc(r)}</li>" for r in (s.get("reasons") or [])[:3])
        top3_cards.append(
            f"""<article class="pick-card">
              <div class="pick-head">
                <div>
                  <span class="rank-badge rank-{idx}">#{idx}</span>
                  <h3>{_esc(s['name'])} <small>({_esc(s['code'])})</small></h3>
                  <span class="sig-pill">{_esc(s['signal_type'])}</span>
                </div>
                <div class="score-big">{s['score']}<span>pt</span></div>
              </div>
              <div class="pick-metrics">
                <div><span>現在値</span><strong>{s['price']:,.1f}円</strong> <em class="{cls}">({sign}{s['change_pct']}%)</em></div>
                <div><span>5万円プラン</span><strong>{_esc(s['order_method'])} {s['rec_shares']}株</strong>（約{s['est_cost']:,}円）</div>
                <div><span>利確目安</span><strong class="pos">{s['target_price']:,.1f}円 (+{s['target_pct']}%)</strong></div>
                <div><span>損切り目安</span><strong class="neg">{s['stop_price']:,.1f}円 ({s['stop_pct']}%)</strong></div>
              </div>
              {chart_tag}
              <ul class="reason-list">{reasons_li}</ul>
            </article>"""
        )

    # --- 全銘柄テーブル行 ---
    table_rows = []
    for idx, s in enumerate(stocks, 1):
        sign = "+" if s["change_pct"] >= 0 else ""
        cls = "pos" if s["change_pct"] >= 0 else "neg"
        unit_flag = "1" if s.get("can_buy_unit") else "0"
        method_short = "単元100株" if s.get("can_buy_unit") else f"かぶミニ{s['rec_shares']}株"
        table_rows.append(
            f"""<tr data-unit="{unit_flag}" data-search="{_esc((s['code'] + ' ' + s['name'] + ' ' + s.get('sector', '')).lower())}">
              <td>{idx}</td>
              <td><strong>{_esc(s['name'])}</strong> <span class="muted">({_esc(s['code'])})</span></td>
              <td class="score-cell">{s['score']}pt</td>
              <td><span class="sig-pill-sm">{_esc(s['signal_type'])}</span></td>
              <td>{s['price']:,.1f}円</td>
              <td class="{cls}">{sign}{s['change_pct']}%</td>
              <td>{s['rsi14']}</td>
              <td>{method_short}（約{s['est_cost']:,}円）</td>
              <td class="pos">+{s['target_pct']}%</td>
              <td class="neg">{s['stop_pct']}%</td>
            </tr>"""
        )

    # --- アフィリエイトカード（証券口座＆おすすめ本） ---
    broker_cards = []
    for b in aff.get("brokers") or []:
        broker_cards.append(
            f"""<div class="aff-card">
              <span class="aff-badge">{_esc(b.get('badge', 'おすすめ'))}</span>
              <h3>{_esc(b.get('name', ''))}</h3>
              <p>{_esc(b.get('desc', ''))}</p>
              <a class="cta-btn" href="{_esc(b.get('url', '#'))}" target="_blank" rel="noopener noreferrer sponsored">{_esc(b.get('cta', '公式サイトを見る'))} →</a>
            </div>"""
        )

    book_cards = []
    for bk in aff.get("books") or []:
        book_cards.append(
            f"""<div class="aff-card">
              <h3>📚 {_esc(bk.get('name', ''))}</h3>
              <p>{_esc(bk.get('desc', ''))}</p>
              <a class="cta-btn cta-sub" href="{_esc(bk.get('url', '#'))}" target="_blank" rel="noopener noreferrer sponsored">{_esc(bk.get('cta', '詳しく見る'))} →</a>
            </div>"""
        )

    adsense_id = str(aff.get("adsense_client_id", "")).strip()
    adsense_head = (
        f'<script async src="https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client={_esc(adsense_id)}" crossorigin="anonymous"></script>'
        if adsense_id
        else "<!-- Google AdSense導入時は affiliates.json の adsense_client_id を設定 -->"
    )

    site_title = _esc(aff.get("site_title", "5万円株ラボ｜日本株スイング自動分析"))
    threads_url = _esc(aff.get("threads_url", "https://www.threads.net/@swing_5man_lab"))
    youtube_url = _esc(aff.get("youtube_url", "https://www.youtube.com/"))
    updated_at = datetime.now().strftime("%Y-%m-%d %H:%M JST")

    summary_banner = (
        f'<div class="summary-wrap"><img src="{summary_rel}" alt="本日の5万円日本株スイングTOP3" class="summary-img" /></div>'
        if summary_rel
        else ""
    )

    html_doc = f"""<!DOCTYPE html>
<html lang="ja">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>{site_title}</title>
  <meta name="description" content="予算5万円から始める日本株スイング注目銘柄と毎朝の米国株・ドル円・ビットコイン市況をPythonで毎日自動集計・公開中。" />
  {adsense_head}
  <style>
    :root {{
      --bg: #080d1a;
      --panel: #111a2e;
      --panel2: #17233d;
      --border: #253457;
      --text: #f1f5f9;
      --muted: #94a3b8;
      --accent: #38bdf8;
      --gold: #fbbf24;
      --green: #34d399;
      --red: #fb7185;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      font-family: "Hiragino Kaku Gothic ProN", "Meiryo", system-ui, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.6;
    }}
    .pr-bar {{
      background: #0d1527;
      border-bottom: 1px solid var(--border);
      text-align: center;
      font-size: 11.5px;
      color: var(--muted);
      padding: 5px 12px;
    }}
    header {{
      background: linear-gradient(135deg, #0c1730 0%, #172a54 100%);
      border-bottom: 1px solid var(--border);
      padding: 28px 20px;
      text-align: center;
    }}
    header h1 {{ margin: 0 0 8px; font-size: clamp(22px, 4vw, 32px); }}
    header p {{ margin: 0 auto 16px; max-width: 720px; color: #cbd5e1; font-size: 14px; }}
    .social-links {{ display: flex; justify-content: center; gap: 10px; flex-wrap: wrap; }}
    .social-btn {{
      display: inline-block;
      padding: 8px 16px;
      border-radius: 999px;
      background: rgba(56, 189, 248, 0.14);
      border: 1px solid rgba(56, 189, 248, 0.45);
      color: #7dd3fc;
      text-decoration: none;
      font-size: 13px;
      font-weight: 700;
    }}
    .social-btn:hover {{ background: rgba(56, 189, 248, 0.25); }}
    main {{ max-width: 1180px; margin: 0 auto; padding: 22px 16px 60px; }}
    .panel {{
      background: var(--panel);
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 20px;
      margin-bottom: 22px;
    }}
    .panel-head {{
      display: flex;
      justify-content: space-between;
      align-items: baseline;
      flex-wrap: wrap;
      gap: 8px;
      margin-bottom: 14px;
    }}
    .panel-head h2 {{ margin: 0; font-size: 19px; }}
    .muted {{ color: var(--muted); font-size: 12.5px; }}
    .pos {{ color: var(--green); font-weight: 700; }}
    .neg {{ color: var(--red); font-weight: 700; }}

    .mini-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(165px, 1fr));
      gap: 10px;
      margin-bottom: 12px;
    }}
    .mini-card {{
      background: var(--panel2);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 12px;
    }}
    .mini-name {{ font-size: 12px; color: var(--muted); }}
    .mini-price {{ font-size: 18px; font-weight: 800; margin: 2px 0; }}
    .mini-price .unit {{ font-size: 11px; color: var(--muted); margin-left: 2px; }}
    .mini-chg {{ font-size: 13px; }}
    .tech-strip {{ display: flex; flex-wrap: wrap; gap: 8px; }}
    .tech-pill {{
      background: #0c1426;
      border: 1px solid var(--border);
      border-radius: 999px;
      padding: 4px 12px;
      font-size: 12.5px;
    }}

    .summary-wrap {{ margin-bottom: 18px; }}
    .summary-img {{ width: 100%; border-radius: 12px; border: 1px solid var(--border); display: block; }}

    .picks-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
      gap: 16px;
    }}
    .pick-card {{
      background: var(--panel2);
      border: 1px solid var(--border);
      border-radius: 14px;
      padding: 16px;
    }}
    .pick-head {{ display: flex; justify-content: space-between; align-items: flex-start; gap: 8px; margin-bottom: 10px; }}
    .pick-head h3 {{ margin: 4px 0; font-size: 18px; }}
    .rank-badge {{
      display: inline-block;
      padding: 2px 9px;
      border-radius: 6px;
      font-weight: 800;
      font-size: 12px;
      color: #080d1a;
      background: var(--gold);
    }}
    .rank-2 {{ background: #cbd5e1; }}
    .rank-3 {{ background: #f59e0b; }}
    .sig-pill {{
      display: inline-block;
      font-size: 11.5px;
      padding: 2px 8px;
      border-radius: 6px;
      background: rgba(56, 189, 248, 0.16);
      color: var(--accent);
      font-weight: 700;
    }}
    .sig-pill-sm {{
      font-size: 11px;
      padding: 2px 7px;
      border-radius: 5px;
      background: rgba(56, 189, 248, 0.14);
      color: var(--accent);
    }}
    .score-big {{ font-size: 26px; font-weight: 900; color: var(--green); }}
    .score-big span {{ font-size: 12px; color: var(--muted); }}
    .pick-metrics {{
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 8px;
      background: #0c1426;
      border-radius: 10px;
      padding: 10px;
      font-size: 12.5px;
      margin-bottom: 12px;
    }}
    .pick-metrics span {{ display: block; font-size: 11px; color: var(--muted); }}
    .chart-img {{ width: 100%; border-radius: 10px; border: 1px solid var(--border); margin-bottom: 10px; display: block; }}
    .reason-list {{ margin: 0; padding-left: 18px; font-size: 12.5px; color: #cbd5e1; }}

    .aff-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(260px, 1fr));
      gap: 14px;
    }}
    .aff-card {{
      background: linear-gradient(180deg, #16223e 0%, #10192e 100%);
      border: 1px solid #2c4170;
      border-radius: 14px;
      padding: 18px;
      display: flex;
      flex-direction: column;
    }}
    .aff-badge {{
      align-self: flex-start;
      background: rgba(251, 191, 36, 0.18);
      color: var(--gold);
      font-size: 11px;
      font-weight: 700;
      padding: 3px 9px;
      border-radius: 999px;
      margin-bottom: 8px;
    }}
    .aff-card h3 {{ margin: 0 0 8px; font-size: 16px; }}
    .aff-card p {{ margin: 0 0 14px; font-size: 13px; color: #cbd5e1; flex: 1; }}
    .cta-btn {{
      display: block;
      text-align: center;
      text-decoration: none;
      background: linear-gradient(135deg, #0ea5e9, #2563eb);
      color: #fff;
      font-weight: 700;
      padding: 11px 14px;
      border-radius: 10px;
      font-size: 13.5px;
    }}
    .cta-btn:hover {{ filter: brightness(1.1); }}
    .cta-sub {{ background: linear-gradient(135deg, #10b981, #059669); }}

    .filter-bar {{ display: flex; gap: 10px; flex-wrap: wrap; margin-bottom: 12px; }}
    .filter-bar input {{
      flex: 1;
      min-width: 200px;
      background: #0b1222;
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 9px 12px;
      color: #fff;
      font-size: 13px;
    }}
    .filter-bar button {{
      background: var(--panel2);
      color: #fff;
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 8px 14px;
      cursor: pointer;
      font-size: 12.5px;
      font-weight: 700;
    }}
    .filter-bar button.active {{ border-color: var(--accent); color: var(--accent); }}
    .table-wrap {{ overflow-x: auto; }}
    table {{ width: 100%; border-collapse: collapse; font-size: 13px; min-width: 760px; }}
    th, td {{ padding: 10px 8px; border-bottom: 1px solid var(--border); text-align: left; }}
    th {{ color: var(--muted); font-size: 12px; }}
    .score-cell {{ font-weight: 800; color: var(--accent); }}

    footer {{
      text-align: center;
      color: var(--muted);
      font-size: 12px;
      padding: 24px 16px 40px;
      border-top: 1px solid var(--border);
      max-width: 960px;
      margin: 0 auto;
    }}
  </style>
</head>
<body>
  <div class="pr-bar">※本ページにはプロモーション（PR・アフィリエイトリンク）が含まれます。</div>
  <header>
    <h1>🚀 5万円株ラボ｜日本株スイング＆市況 自動分析</h1>
    <p>Pythonによる客観的テクニカル指標（移動平均線・MACD・RSI・出来高・ATR）を毎日自動集計。予算{budget:,}円（単元株・楽天かぶミニ対応）の検証ログを公開しています。</p>
    <div class="social-links">
      <a class="social-btn" href="{threads_url}" target="_blank" rel="noopener">🧵 Threads毎日速報 (@swing_5man_lab)</a>
      <a class="social-btn" href="{youtube_url}" target="_blank" rel="noopener">▶️ YouTube Shorts（朝7時＆夕方16:30）</a>
    </div>
  </header>

  <main>
    {morning_html}

    <section class="panel">
      <div class="panel-head">
        <h2>🏆 本日の5万円・日本株スイング注目 TOP3</h2>
        <span class="muted">データ基準日: {_esc(scan_date)} ｜ 最終自動更新: {_esc(updated_at)}</span>
      </div>
      {summary_banner}
      <div class="picks-grid">{''.join(top3_cards)}</div>
    </section>

    <section class="panel">
      <div class="panel-head">
        <h2>🏦 5万円からの少額スイングにおすすめの証券口座（PR）</h2>
        <span class="muted">1株投資（かぶミニ・S株）や自動損切り（逆指値）が使いやすい定番口座</span>
      </div>
      <div class="aff-grid">{''.join(broker_cards)}</div>
    </section>

    <section class="panel">
      <div class="panel-head">
        <h2>📊 全{len(stocks)}銘柄 スイング自動スコアランキング</h2>
        <span class="muted">銘柄名・コードでリアルタイム検索できます</span>
      </div>
      <div class="filter-bar">
        <input id="q" type="text" placeholder="銘柄名・コード・業種で検索（例: 任天堂 / 7203 / 銀行）" oninput="filterTable()" />
        <button id="btnAll" class="active" onclick="setUnitFilter(false)">すべて表示</button>
        <button id="btnUnit" onclick="setUnitFilter(true)">5万円以内の単元株(100株)のみ</button>
      </div>
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>#</th><th>銘柄</th><th>スコア</th><th>シグナル</th><th>現在値</th><th>前日比</th><th>RSI</th><th>予算内目安</th><th>利確目安</th><th>損切り</th>
            </tr>
          </thead>
          <tbody id="rankBody">{''.join(table_rows)}</tbody>
        </table>
      </div>
    </section>

    <section class="panel">
      <div class="panel-head">
        <h2>📚 スイングトレード・投資自動化の学習におすすめ（PR）</h2>
      </div>
      <div class="aff-grid">{''.join(book_cards)}</div>
    </section>
  </main>

  <footer>
    <p><strong>免責事項</strong>：当サイトはPythonプログラムによる客観的なテクニカル指標の自動集計・検証ログを公開するものであり、特定銘柄の売買を推奨・助言するものではありません。株式・暗号資産等の投資判断および最終決定はご自身の責任にてお願いいたします。</p>
    <p>© {datetime.now().year} 5万円株ラボ — Automated by Python &amp; GitHub Actions</p>
  </footer>

  <script>
    let onlyUnit = false;
    function setUnitFilter(flag) {{
      onlyUnit = flag;
      document.getElementById("btnAll").classList.toggle("active", !flag);
      document.getElementById("btnUnit").classList.toggle("active", flag);
      filterTable();
    }}
    function filterTable() {{
      const q = (document.getElementById("q").value || "").trim().toLowerCase();
      document.querySelectorAll("#rankBody tr").forEach(tr => {{
        const matchQ = !q || (tr.dataset.search || "").includes(q);
        const matchU = !onlyUnit || tr.dataset.unit === "1";
        tr.style.display = (matchQ && matchU) ? "" : "none";
      }});
    }}
  </script>
</body>
</html>
"""
    out_file = DOCS_DIR / "index.html"
    out_file.write_text(html_doc, encoding="utf-8")
    return out_file


if __name__ == "__main__":
    p = build_public_site()
    print(f"公開Webサイトを生成しました: {p}")
