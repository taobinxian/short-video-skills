"""自包含杂志风 HTML、Chromium 打印及版式质检。"""

from __future__ import annotations

import shutil
import subprocess
from html import escape
from pathlib import Path

from .models import HOOKS, PROMPT_LABELS, TEMPLATES, ProductBrief, StrategyReport, image_data_uri
from .rubric_gate import RubricResult, public_brief


CSS = """
:root{color-scheme:light;--paper:#f6efe2;--ink:#251f19;--muted:#5e5348;--rule:#d8c7b2;
--rust:#8a3827;--cream:#fffbf3;--serif:"Noto Serif CJK SC","Songti SC","STSong",serif;
--sans:"PingFang SC","Noto Sans CJK SC","Microsoft YaHei",sans-serif}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;background:var(--paper);color:var(--ink);font:16px/1.65 var(--sans)}
h1,h2,h3,p,figure{margin:0}
button,a{font:inherit}
button{cursor:pointer}
button:focus-visible,a:focus-visible,div[tabindex]:focus-visible{outline:2px solid var(--rust);outline-offset:3px}
.page{width:min(1240px,calc(100% - 112px));margin:auto;padding:34px 0 18px}
.mast{display:flex;justify-content:space-between;align-items:center;border-top:3px solid var(--ink);
border-bottom:1px solid var(--rule);padding:10px 0;margin-bottom:28px;font-size:.79rem;font-weight:650;gap:12px}
.mast nav{display:flex;flex-wrap:wrap;gap:9px 17px}
.mast a{color:var(--muted);text-decoration:none}
.mast a:hover{text-decoration:underline}
.hero{display:grid;grid-template-columns:minmax(0,1.5fr) minmax(0,1fr);min-height:340px;
background:#ede0ca;border:1px solid var(--rule);overflow:hidden}
.hero.no-image{grid-template-columns:1fr}
.hero-copy{padding:35px 38px}
.marker{font-size:.77rem;font-weight:750;letter-spacing:.12em;color:var(--rust)}
h1{margin:10px 0 17px;font:800 clamp(2.3rem,4.65vw,4.4rem)/1.15 var(--serif);overflow-wrap:anywhere}
.hero dl{margin:0;display:grid;grid-template-columns:auto 1fr;gap:5px 13px}
.hero dt{font-size:.79rem;color:var(--muted);align-self:center}
.hero dd{margin:0;font-weight:700}
.hero figure{position:relative;min-height:100%}
.hero img{position:absolute;width:100%;height:100%;object-fit:cover;object-position:50% 63%}
figcaption{font-size:.73rem}
.hero figcaption{position:absolute;bottom:14px;right:14px;padding:2px 8px;background:var(--cream)}
.actions{display:flex;align-items:center;flex-wrap:wrap;gap:9px;margin-top:21px}
.chip,.control{display:inline-block;padding:5px 11px;font-size:.79rem;font-weight:700}
.chip{background:#fdf7ec;color:var(--rust);border:1px solid #c38e76}
.control{background:transparent;color:var(--ink);border:1px solid #a48d74}
.control.primary{background:var(--ink);border-color:var(--ink);color:var(--cream)}
.control:hover{box-shadow:inset 0 0 0 1px currentColor}
.quality{margin-top:10px;border-bottom:1px solid var(--rule);padding:8px 0 12px;font-size:.82rem;color:var(--muted)}
.quality summary{cursor:pointer;font-weight:650}
.quality ul{margin:7px 0 0;padding-left:20px}
section{margin-top:43px;scroll-margin-top:15px}
.section-head{display:flex;align-items:baseline;gap:14px;padding:0 0 8px;border-bottom:1px solid var(--ink);margin-bottom:15px}
.section-head b{font:italic 750 1.4rem var(--serif);color:var(--rust)}
h2{font:800 clamp(1.7rem,3vw,2.55rem)/1.2 var(--serif)}
h3{font:760 1.28rem/1.35 var(--serif);margin:0 0 7px}
.impact,.people,.scene-grid,.prompt-grid{display:grid;gap:12px}
.impact{grid-template-columns:repeat(6,minmax(0,1fr))}
.impact>.tile{grid-column:span 2}
.impact>.tile:nth-child(n+4){grid-column:span 3}
.people,.prompt-grid{grid-template-columns:repeat(2,minmax(0,1fr))}
.scene-grid{grid-template-columns:repeat(3,minmax(0,1fr))}
.tile{padding:16px 16px 17px;border:1px solid var(--rule);overflow-wrap:anywhere;min-width:0}
.impact .tile:nth-child(1){background:#f0dccb}.impact .tile:nth-child(2){background:#e8e6d2}
.impact .tile:nth-child(3){background:#f0ded9}.impact .tile:nth-child(4){background:#e3e7df}
.impact .tile:nth-child(5){background:#eee0b9}
.people .tile,.scene-grid .tile,.prompt-grid .tile{background:var(--cream)}
.people .tile:first-child{border-top:3px solid var(--rust)}
.tile .marker{margin-bottom:6px}
.meta{color:var(--muted);font-size:.87rem;margin-bottom:6px}
.note{margin-top:12px;padding:9px 12px;background:#eddfc0;border-left:3px solid #9b672a;font-size:.87rem}
.scene-grid figure{margin:-16px -16px 12px}
.scene-grid img{width:100%;height:150px;object-fit:cover;display:block}
.scene-grid figcaption{padding:4px 10px;border-bottom:1px solid var(--rule);color:var(--muted)}
.scene-grid p+p{margin-top:7px}
.buy-row{display:grid;grid-template-columns:minmax(0,1fr) 36px minmax(0,1.35fr);align-items:center;
padding:13px 14px;border-bottom:1px solid var(--rule);gap:10px}
.buy-row:nth-of-type(even){background:#f0e5d4}
.buy-row p{overflow-wrap:anywhere}
.buy-row .arrow{font-size:1.4rem;color:var(--rust);text-align:center}
.buy-row q{display:block;font-size:.87rem;color:var(--muted);margin-top:2px}
.matrix-scroll{overflow:auto;border:1px solid var(--rule)}
.matrix{width:100%;min-width:1060px;table-layout:fixed;border-collapse:collapse;font-size:.779rem;line-height:1.35}
.matrix th,.matrix td{padding:0;border:1px solid var(--rule);overflow-wrap:anywhere;vertical-align:top}
.matrix thead th{padding:9px 4px;background:#efe1cb;text-align:left}
.matrix thead th:first-child{width:104px}
.matrix tbody th{padding:8px;background:#f1e6d5;text-align:left}
.matrix tr.lead th{background:#e8cdbb;color:#622a1c}
.matrix tr.lead td{background:#fff5e8}
.matrix td button{display:block;width:100%;height:100%;min-height:74px;padding:7px 6px;
color:var(--ink);text-align:left;background:transparent;border:0;line-height:1.38}
.matrix td button:hover,.matrix td button[aria-pressed=true]{box-shadow:inset 0 0 0 2px var(--rust)}
.status{display:block;margin-bottom:3px;color:var(--muted);font-size:.71rem}
.status.ready{font-weight:750;color:var(--rust)}.status.wait{color:#684a16}
.detail{padding:9px 12px;background:var(--cream);border:1px solid var(--rule);border-top:0;display:block}
.script{margin-top:15px;border-top:3px solid var(--ink);padding-top:11px}
.script-head{display:flex;gap:10px;justify-content:space-between;align-items:center;flex-wrap:wrap;margin-bottom:5px}
.script h3{font-size:1.6rem;margin:0}
.script .meta strong{color:var(--rust)}
.timeline{width:100%;border-collapse:collapse;margin:11px 0 17px;font-size:.89rem}
.timeline th,.timeline td{text-align:left;vertical-align:top;padding:6px 7px;border-bottom:1px solid var(--rule)}
.timeline thead th{background:#eddfca}
.timeline tbody th{white-space:nowrap;color:var(--rust)}
.prompt-grid .tile{padding:10px 12px;font-size:.87rem}
.prompt-grid .marker{margin-bottom:3px}
.prompt-grid p{white-space:pre-line}
.prompt-grid .wide{grid-column:1/-1}
.prompt-grid .storyboard{display:none}
footer{color:var(--muted);font-size:.8rem;border-top:1px solid var(--rule);margin:34px 0 0;padding:12px 0}
.copy-source{display:none}
.toast{position:fixed;bottom:20px;left:50%;transform:translateX(-50%);padding:10px 16px;background:var(--ink);
color:var(--cream);pointer-events:none;z-index:5}
.toast:empty{display:none}
@media(max-width:920px){
 .page{width:calc(100% - 44px)}
 .hero-copy{padding:26px}.scene-grid{grid-template-columns:repeat(2,minmax(0,1fr))}
}
@media screen and (max-width:580px){
 .page{width:calc(100% - 28px);padding-top:14px}.mast{align-items:flex-start;flex-direction:column;margin-bottom:13px}
 .mast nav{gap:4px 10px}.hero{grid-template-columns:1fr;min-height:auto}.hero-copy{padding:17px}
 .hero figure{min-height:165px}.hero img{object-position:50% 62%}.hero dl{gap:4px 7px}
 section{margin-top:26px}.impact>.tile:nth-child(n){grid-column:span 3}
 .impact>.tile:last-child{grid-column:1/-1}
 .scene-grid,.people,.prompt-grid{grid-template-columns:1fr}.buy-row{grid-template-columns:1fr;padding:10px;gap:0}
 .buy-row .arrow{text-align:left;line-height:1;transform:rotate(90deg);transform-origin:9px 50%}
 .timeline{table-layout:fixed;font-size:.8rem}.timeline th:first-child{width:58px}
}
@page{
 size:A4;margin:12mm 12mm 13mm;
 @bottom-left{content:"短视频策略报告";color:#5e5348;font-size:8pt;font-family:sans-serif}
 @bottom-right{content:counter(page);color:#5e5348;font-size:8pt;font-family:sans-serif}
}
@media print{
 html{background:var(--paper)}body{background:var(--paper);font-size:10pt;line-height:1.5;print-color-adjust:exact}
 .page{width:auto;margin:0;padding:0}
 .mast{margin-bottom:4mm;padding:1.5mm 0}.mast nav,.control,.detail,.toast,.quality,footer{display:none}
 [data-report-page]+[data-report-page]{break-before:page}
 .hero{min-height:56mm;grid-template-columns:1.45fr 1fr}.hero.no-image{grid-template-columns:1fr}
 .hero-copy{padding:5mm}.hero h1{font-size:27pt;margin:2mm 0 3mm}.hero figcaption{font-size:8pt}
 .actions{margin-top:3mm}
 section{margin-top:6mm}.page-lead{margin-top:0}.section-head{margin-bottom:3mm;padding-bottom:1.5mm}
 h2{font-size:20pt}h3{font-size:12pt}
 .people,.prompt-grid{grid-template-columns:repeat(2,minmax(0,1fr))}
 .scene-grid{grid-template-columns:repeat(3,minmax(0,1fr))}
 .impact,.people,.scene-grid,.prompt-grid{gap:2mm}.tile{padding:3mm}
 .scene-grid figure{margin:-3mm -3mm 2mm}.scene-grid img{height:33mm}
 .buy-row{grid-template-columns:minmax(0,1fr) 9mm minmax(0,1.35fr);padding:3mm 2mm;gap:2mm;break-inside:avoid}
 .buy-row .arrow{transform:none;text-align:center}.matrix-scroll{overflow:visible}
 .matrix{width:100%;min-width:0;font-size:8pt}.matrix thead th:first-child{width:18mm}
 .matrix thead th,.matrix tbody th,.matrix td button{padding:1.2mm .8mm}.matrix td button{min-height:0}
 .matrix td button[aria-pressed=true]{box-shadow:none}.matrix .status{font-size:7pt}
 .matrix tr,.timeline tr,.tile,.script-head{break-inside:avoid}
 .script{margin-top:0}.script h3{font-size:16pt}.timeline{font-size:9pt;margin:2mm 0 3mm}
 .prompt-grid .tile{font-size:9pt;padding:2mm}.prompt-grid .wide{grid-column:1/-1}
 .prompt-grid .storyboard{display:block}
}
"""

JS = """
const toast = document.querySelector('.toast');
let dismiss;
async function copyText(text) {
  try {
    if (!navigator.clipboard) throw new Error('clipboard unavailable');
    await navigator.clipboard.writeText(text);
  } catch {
    const field = document.createElement('textarea');
    field.value = text;
    field.style.cssText = 'position:fixed;top:0;left:0;opacity:0';
    document.body.append(field);
    field.select();
    const copied = document.execCommand('copy');
    field.remove();
    if (!copied) throw new Error('clipboard unavailable');
  }
}
document.querySelectorAll('[data-copy]').forEach(button => button.addEventListener('click', async () => {
  clearTimeout(dismiss);
  try {
    await copyText(document.getElementById(button.dataset.copy).textContent);
    toast.textContent = '已复制';
  } catch {
    toast.textContent = '浏览器未开放剪贴板，请手动选取文字。';
  }
  dismiss = setTimeout(() => { toast.textContent = ''; }, 3000);
}));
const detail = document.getElementById('matrix-detail');
document.querySelectorAll('[data-combination]').forEach(button => button.addEventListener('click', () => {
  document.querySelector('[aria-pressed="true"]')?.setAttribute('aria-pressed', 'false');
  button.setAttribute('aria-pressed', 'true');
  detail.textContent = button.dataset.combination;
}));
"""


def _heading(number: str, title: str) -> str:
    return f'<header class="section-head"><b>{number}</b><h2>{title}</h2></header>'


def _photos(brief: ProductBrief, count: int) -> list[str]:
    photos = []
    for asset in brief.product_images[:count]:
        try:
            photos.append(image_data_uri(Path(asset)))
        except (OSError, ValueError):
            photos.append("")
    return photos


def _figure(uri: str, label: str) -> str:
    return f'<figure><img src="{uri}" alt="{label}"><figcaption>{label}</figcaption></figure>' if uri else ""


def _matrix(report: StrategyReport) -> str:
    combinations = {(item.template, item.hook): item for item in report.content_matrix}
    rows = []
    for index, template in enumerate(TEMPLATES):
        cells = []
        for hook in HOOKS:
            item = combinations[template, hook]
            title = escape(f"{template} · {hook} · {item.status}。{item.opening_line} {item.direction}", quote=True)
            status = {"推荐": "ready", "可测试": "", "素材待补": "wait"}[item.status]
            cells.append(f'<td><button type="button" aria-pressed="false" data-combination="{title}">'
                         f'<span class="status {status}">{item.status}</span>{escape(item.opening_line)}</button></td>')
        priority = combinations[template, HOOKS[0]].priority
        css = ' class="lead"' if index < 2 else ""
        rows.append(f'<tr{css}><th scope="row">{template}<span class="status">{priority}</span></th>{"".join(cells)}</tr>')
    header = "".join(f'<th scope="col">{hook}</th>' for hook in HOOKS)
    return (f'<div class="matrix-scroll" role="region" aria-label="内容组合矩阵" tabindex="0"><table class="matrix">'
            f'<thead><tr><th scope="col">母版 / 开头</th>{header}</tr></thead><tbody>{"".join(rows)}</tbody></table></div>'
            '<output class="detail" id="matrix-detail" aria-live="polite">选择任一组合查看拍摄方向。</output>')


def _quality(score: RubricResult) -> str:
    checks = "".join(f'<li>{escape(a.name)} {a.score} → {b.score} / {b.weight}</li>'
                     for a, b in zip(score.round1.dimensions, score.round2.dimensions, strict=True))
    repairs = "".join(f"<li>{escape(item)}</li>" for item in score.repair_log)
    return f'<details class="quality"><summary>评分明细与改写记录</summary><ul>{checks}{repairs}</ul></details>'


def _text_report(brief, report, score):
    points = report.selling_points_5d
    lines = [brief.product_name, f"评分 {score.round1_score} → {score.round2_score}/100",
             "01  五维卖点", points.function, points.effect, points.emotion, points.trust, points.differentiation,
             "02  目标人群"]
    for person in (report.audience.primary, report.audience.secondary):
        lines.append(" · ".join((person.name, person.age, person.city, person.identity, *person.pain_points)))
    lines.extend(report.audience.mismatch_warnings)
    lines.extend(["03  使用场景", *(" · ".join((s.name, s.situation, s.action, s.evidence)) for s in report.scenes)])
    lines.extend(["04  卖点到买点", *(f"{b.sell_point} → {b.buy_point}「{b.consumer_voice}」" for b in report.sell_to_buy)])
    lines.extend(["05  内容矩阵", *(f"{m.template} · {m.hook}｜{m.priority}｜{m.status}｜{m.opening_line} {m.direction}"
                                    for m in report.content_matrix), "06  分秒脚本与提示词"])
    for script in report.scripts:
        lines.extend([script.title, f"{script.audience} · {script.scene} · {script.buy_point}",
                      f"0–3 秒产品居中：{'通过' if script.product_in_center_0_3s else '待修复'}",
                      script.prompt.to_prompt_text()])
    lines.extend(["评分明细", *(f"{d.name} {d.score}/{d.weight}" for d in score.round2.dimensions), *score.repair_log])
    return "\n\n".join(lines)


def render_report(brief: ProductBrief, report: StrategyReport, score: RubricResult, out_dir: Path) -> list[Path]:
    brief = public_brief(brief)
    photos = _photos(brief, len(report.scenes))
    hero = _figure(photos[0], "产品参考图") if photos else ""
    points = report.selling_points_5d
    cards = "".join(f'<article class="tile"><h3>{label}</h3><p>{escape(value)}</p></article>'
                    for label, value in zip(("功能", "效果", "情绪", "信任", "差异化"),
                                            points.to_dict().values(), strict=True))
    people = []
    for label, person in [("主攻人群", report.audience.primary), ("次级人群", report.audience.secondary)]:
        meta = " · ".join(escape(value) for value in (person.age, person.city, person.identity))
        people.append(f'<article class="tile"><p class="marker">{label}</p><h3>{escape(person.name)}</h3>'
                      f'<p class="meta">{meta}</p><p>{escape("；".join(person.pain_points))}</p></article>')
    notes = "".join(f"<p>{escape(value)}</p>" for value in report.audience.mismatch_warnings)
    scenes = []
    for index, scene in enumerate(report.scenes):
        illustration = _figure(photos[index], "简报参考图") if index < len(photos) else ""
        scenes.append(f'<article class="tile">{illustration}<h3>{escape(scene.name)}</h3>'
                      f'<p>{escape(scene.situation)}</p><p>{escape(scene.action)}</p>'
                      f'<p class="meta">证据画面 · {escape(scene.evidence)}</p></article>')
    buys = "".join(f'<article class="buy-row"><p>{escape(buy.sell_point)}</p><span class="arrow" aria-hidden="true">→</span>'
                   f'<div><strong>{escape(buy.buy_point)}</strong><q>{escape(buy.consumer_voice)}</q></div></article>'
                   for buy in report.sell_to_buy)
    core = report.selling_points_5d.differentiation.split("。", 1)[0]
    nav = "".join(f'<a href="#section-{i:02d}">{i:02d} {label}</a>' for i, label in enumerate(
        ("卖点", "人群", "场景", "买点", "矩阵", "脚本"), 1))
    pages = [
        f'''<div data-report-page>
<header class="mast"><strong>产品内容策划</strong><nav aria-label="报告目录">{nav}</nav></header>
<div class="hero{' no-image' if not hero else ''}">
<div class="hero-copy"><p class="marker">短视频策略报告</p><h1>{escape(brief.product_name)}</h1>
<dl><dt>主攻人群</dt><dd>{escape(report.audience.primary.name)}</dd><dt>核心买点</dt><dd>{escape(core)}</dd></dl>
<div class="actions"><span class="chip">Rubric {score.round1_score} → {score.round2_score} / 100</span>
<button type="button" class="control primary" data-copy="full-copy">复制全文</button>
<button type="button" class="control" onclick="window.print()">打印 / 存 PDF</button></div>
</div>{hero}</div>
{_quality(score)}
<section id="section-01">{_heading("01", "五维卖点")}<div class="impact">{cards}</div></section>
<section id="section-02">{_heading("02", "谁会买")}<div class="people">{"".join(people)}</div>
<div class="note"><strong>题材防错配</strong>{notes}</div></section></div>''',
        f'''<div data-report-page>
<section id="section-03" class="page-lead">{_heading("03", "使用场景")}<div class="scene-grid">{"".join(scenes)}</div></section>
<section id="section-04">{_heading("04", "从卖点到买点")}{buys}</section></div>''',
        f'''<div data-report-page><section id="section-05" class="page-lead">{_heading("05", "母版与黄金三秒")}
{_matrix(report)}</section></div>''',
    ]
    for index, script in enumerate(report.scripts, 1):
        title = _heading("06", "分秒脚本与生成提示词") if index == 1 else ""
        section_id = ' id="section-06"' if index == 1 else ""
        rows = "".join(f'<tr><th scope="row">{beat.timecode}</th><td>{escape(beat.dialogue)}</td>'
                       f'<td>{escape(beat.visual_action)}</td></tr>' for beat in script.beats)
        modules = []
        for number, (key, label) in enumerate(PROMPT_LABELS, 1):
            css = " wide" if number in (5, 7) else ""
            css += " storyboard" if number == 5 else ""
            modules.append(f'<article class="tile{css}"><h4 class="marker">{number:02d} {label}</h4>'
                           f'<p>{escape(getattr(script.prompt, key))}</p></article>')
        center = "产品居中" if script.product_in_center_0_3s else "居中待修复"
        pages.append(f'''<div data-report-page><section{section_id} class="page-lead">{title}
<article class="script"><div class="script-head"><h3>{index:02d} {escape(script.title)}</h3>
<button type="button" class="control" data-copy="prompt-{index}">复制提示词</button></div>
<p class="meta"><strong>{escape(script.template)} · {script.duration_seconds} 秒 · {escape(script.hook)} · 0–3s {center}</strong></p>
<p class="meta">{escape(script.audience)} / {escape(script.scene)} / {escape(script.buy_point)}</p>
<table class="timeline"><thead><tr><th scope="col">时间</th><th scope="col">口播</th><th scope="col">画面动作</th></tr></thead>
<tbody>{rows}</tbody></table><div class="prompt-grid">{"".join(modules)}</div>
<div class="copy-source" id="prompt-{index}">{escape(script.prompt.to_prompt_text())}</div>
</article></section></div>''')
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "strategy_report.html"
    path.write_text(f'''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{escape(brief.product_name)} · 策略报告</title>
<style>h4{{margin:0}}{CSS}</style></head><body><main class="page">{"".join(pages)}</main>
<div class="copy-source" id="full-copy">{escape(_text_report(brief, report, score))}</div>
<div class="toast" role="status"></div><script>{JS}</script></body></html>''', encoding="utf-8")
    return [path]


def export_report(html_path: Path) -> list[Path]:
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError:
        raise RuntimeError("报告导出需要 Playwright，请安装 Python 包并运行 python3 -m playwright install chromium。") from None
    output = html_path.parent
    qa = output / "report_qa"
    qa.mkdir(exist_ok=True)
    pdf = output / "strategy_report.pdf"
    first = qa / "report_first_screen.png"
    poppler = shutil.which("pdftoppm")
    try:
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch()
            page = browser.new_page(viewport={"width": 1440, "height": 1100}, device_scale_factor=2)
            page.goto(html_path.resolve().as_uri(), wait_until="load")
            page.evaluate("document.fonts.ready")
            page.screenshot(path=first, animations="disabled")
            page.pdf(path=pdf, prefer_css_page_size=True, print_background=True)
            if not poppler:
                page.emulate_media(media="print")
                page.add_style_tag(content="[data-report-page]{width:210mm;min-height:297mm;padding:12mm;background:#f6efe2}")
                pages = page.locator("[data-report-page]")
                for index in range(pages.count()):
                    pages.nth(index).screenshot(path=qa / f"report_page_{index + 1:02d}.png")
            browser.close()
    except Error:
        raise RuntimeError("Chromium 导出失败，请核对 Playwright 浏览器安装和当前运行权限。") from None
    if poppler:
        process = subprocess.run([poppler, "-r", "160", "-png", str(pdf), str(qa / "pdf")],
                                 capture_output=True, check=False)
        if process.returncode:
            raise RuntimeError("PDF 已生成，Poppler 逐页质检截图导出失败。")
        pages = []
        for source in qa.glob("pdf-*.png"):
            index = int(source.stem.split("-")[-1])
            target = qa / f"report_page_{index:02d}.png"
            source.replace(target)
            pages.append(target)
    else:
        pages = list(qa.glob("report_page_*.png"))
    return [pdf, first, *sorted(pages)]
