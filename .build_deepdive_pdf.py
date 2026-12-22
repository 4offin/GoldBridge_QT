"""Build DeepDive_ReverseDCF.pdf in the Goldbridge Cycle 2 template style from the markdown plan."""
import base64, re, sys
from pathlib import Path
import markdown
from pypdf import PdfReader, PdfWriter
from playwright.sync_api import sync_playwright

ROOT = Path("/Users/yadmitriy29/Desktop/GoldBridge_QT")
SCR = Path(__file__).parent
MD = ROOT / "DeepDive_ReverseDCF.md"
OUT = ROOT / "DeepDive_ReverseDCF.pdf"
LOGO = base64.b64encode((SCR / "logo" / "p0_Im24.png").read_bytes()).decode()
TOOL = "Reverse DCF Builder"

CREAM, RUST, GOLD, INK, NAVY, GREY = "#f5f2eb", "#a4471f", "#ceae39", "#202735", "#111d35", "#8a8f99"

src = MD.read_text()
body_md = src.split("## 1 Summary", 1)[1]
body_md = "## 1 Summary" + body_md
# field table and context note (between cover and section 1)
pre = src[src.index("| Field | Value |"):src.index("## 1 Summary")]

HINTS = {
    "1.1 Analyst question": "(one sentence: the question the tool helps answer)",
    "1.2 What the tool does": "(2–4 sentences: what it prepares, from what, for whom)",
    "1.3 What it helps with / value to the Portfolio Team": "(which time-consuming or error-prone step it removes; why it matters)",
    "1.4 CFA report section(s) supported": "(company info, business description, industry &amp; competition, valuation, financial analysis, investment risks, ESG)",
    "1.5 What stays with the analyst": "(the judgments the tool must not make)",
}

# ---------- architecture diagram (template legend: code grey, tool green, human orange, io white) ----------
def box(x, y, w, h, t, kind):
    lines = t.split("|")
    sty = {"code": ("#ececec", "#8c8c8c"), "io": ("#ffffff", "#333333"), "human": ("#fde6c8", "#d98a2b")}[kind]
    if kind == "human":
        s = f'<polygon points="{x+10},{y} {x+w},{y} {x+w-10},{y+h} {x},{y+h}" fill="{sty[0]}" stroke="{sty[1]}"/>'
    else:
        rx = h / 2 if kind == "io" else 2
        s = f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{sty[0]}" stroke="{sty[1]}"/>'
    cy = y + h / 2 - (len(lines) - 1) * 5.5
    for i, l in enumerate(lines):
        s += f'<text x="{x+w/2}" y="{cy + i*11 + 3}" text-anchor="middle">{l}</text>'
    return s

def cyl(x, y, w, h, t):
    e = 6
    s = (f'<path d="M{x},{y+e} L{x},{y+h-e} A{w/2},{e} 0 0 0 {x+w},{y+h-e} L{x+w},{y+e}" fill="#e3f3e3" stroke="#3f9a4c"/>'
         f'<ellipse cx="{x+w/2}" cy="{y+e}" rx="{w/2}" ry="{e}" fill="#eef8ee" stroke="#3f9a4c"/>')
    lines = t.split("|")
    for i, l in enumerate(lines):
        s += f'<text x="{x+w/2}" y="{y+h/2+6 + i*11 - (len(lines)-1)*5}" text-anchor="middle">{l}</text>'
    return s

def arr(x1, y1, x2, y2, dash=False):
    d = ' stroke-dasharray="4,3"' if dash else ""
    return f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="#777" stroke-width="1"{d} marker-end="url(#a)"/>'

svg = ['<svg viewBox="0 0 700 420" xmlns="http://www.w3.org/2000/svg" font-family="Verdana" font-size="8.6" fill="#202735">',
       '<defs><marker id="a" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto">'
       '<path d="M0,0 L10,5 L0,10 z" fill="#777"/></marker></defs>']
# row 1
svg += [box(8, 38, 92, 34, "I1–I7:|analyst inputs", "io"),
        box(122, 38, 110, 34, "B1 Code step:|validate, scope", "code"),
        box(254, 38, 120, 34, "B2 Code step:|fundamentals 8Q + FY", "code"),
        box(400, 10, 122, 34, "B3 Code step:|base year, ratios, ROIC", "code"),
        box(400, 66, 122, 34, "B4 Code step:|CAPM WACC", "code"),
        box(552, 38, 140, 34, "H1 Analyst review|and model settings", "human")]
svg += [arr(100, 55, 122, 55), arr(232, 55, 254, 55), arr(374, 50, 400, 30), arr(374, 60, 400, 80),
        arr(522, 27, 558, 46), arr(522, 83, 558, 64)]
svg.append('<path d="M600,38 C600,0 480,0 470,8" fill="none" stroke="#777" stroke-dasharray="4,3" marker-end="url(#a)"/>'
           '<text x="585" y="12" font-size="8" fill="#666">edit inputs / rerun</text>')
# tools group
svg.append('<rect x="112" y="138" width="440" height="98" rx="6" fill="#f2faf2" stroke="#3f9a4c" stroke-dasharray="4,3"/>'
           '<text x="122" y="230" font-size="8" font-weight="bold" fill="#2f7a3a">Shared tools / data (all requests via T0 cache)</text>')
tx = [(124, "T1 SEC|XBRL"), (210, "T2|Damodaran"), (296, "T3 FRED|DGS10"), (382, "T4 Yahoo|price"), (468, "T0 HTTP|cache")]
for x, t in tx:
    svg.append(cyl(x, 148, 74, 54, t))
svg += [arr(155, 148, 175, 72), arr(170, 148, 300, 72), arr(247, 148, 440, 100), arr(333, 148, 455, 100), arr(419, 148, 470, 100)]
# row 3
svg += [box(560, 262, 132, 40, "B5 Code step: solve g*,|grids, implied years", "code"),
        box(398, 262, 128, 40, "B6 Code step:|Excel workbook", "code"),
        box(398, 322, 128, 34, "B7 Code step:|run log", "code"),
        box(230, 264, 136, 36, "H2 Analyst: Excel|baseline, interpretation", "human"),
        box(90, 266, 108, 32, "O1: workbook", "io"),
        box(560, 322, 132, 34, "O2: on-screen result", "io"),
        box(250, 322, 108, 34, "O3: run log", "io")]
svg += [arr(622, 72, 626, 262), arr(560, 282, 526, 282), arr(590, 302, 498, 322), arr(626, 302, 626, 322),
        arr(398, 282, 366, 282), arr(230, 282, 198, 282), arr(398, 339, 358, 339)]
svg.append('<text x="630" y="170" font-size="8" fill="#666">solve only</text><text x="630" y="180" font-size="8" fill="#666">after H1</text>')
# legend
lx, ly = 150, 382
svg += [box(lx, ly, 70, 26, "Code step", "code"), cyl(lx + 90, ly - 4, 70, 34, "Tool / data"),
        box(lx + 180, ly, 80, 26, "Human|check", "human"), box(lx + 280, ly, 76, 26, "Input /|output", "io")]
svg.append("</svg>")
DIAGRAM = "".join(svg)

# ---------- markdown -> html ----------
def md2html(t):
    t = re.sub(r"```mermaid.*?```", "@@DIAGRAM@@", t, flags=re.S)
    t = t.replace("- [ ] ", "- ☐ ")
    h = markdown.markdown(t, extensions=["tables", "sane_lists"])
    h = h.replace("<p>@@DIAGRAM@@</p>", f'<div class="diagram">{DIAGRAM}</div>'
                  '<p class="caption">Own convention, inspired by Anthropic, <i>Building effective agents</i> (2024). '
                  'No LLM step or agent in v1; B2b (LLM step) is planned for v2 only.</p>')
    h = re.sub(r"⟨([^⟩]*)⟩", r'<span class="ph">⟨\1⟩</span>', h)
    h = re.sub(r"\[(EST|PROTO[^\]]*)\]", r'<span class="tag">[\1]</span>', h)
    h = re.sub(r"<p><strong>(B\d+b? — [^<]+)</strong></p>", r'<h4 class="blk">\1</h4>', h)
    h = re.sub(r"<p><em>Legend:.*?</p>", "", h, flags=re.S)
    for k, v in HINTS.items():
        h = h.replace(f"<h3>{k}</h3>", f'<h3>{k} <span class="hint">{v}</span></h3>')
    # 1.1 analyst question in the gold callout
    h = re.sub(r'(<h3>1\.1 .*?</h3>\s*<p>.*?</p>)', r'<div class="callout">\1</div>', h, count=1, flags=re.S)
    h = re.sub(r"<h2>(\d+) ", r'<h2><span class="num">\1</span>', h)
    h = h.replace("<hr />", "").replace("<li>☐", '<li class="cb">☐')
    h = re.sub(r"<td>(T-[A-Za-z0-9…-]+)</td>", r'<td class="nw">\1</td>', h)
    h = re.sub(r"<td>([A-Z]\d{1,2}[a-z]?)</td>", r'<td class="nw">\1</td>', h)
    return h

pre_html = md2html(pre)
body_html = md2html(body_md)

CSS = f"""
@page {{ size: A4; margin: 24mm 20mm 22mm 20mm; }}
* {{ box-sizing: border-box; }}
body {{ font-family: Verdana, sans-serif; font-size: 8.9pt; line-height: 1.45; color: {INK}; margin: 0; }}
h2 {{ font-size: 15pt; color: {NAVY}; margin: 22pt 0 9pt; page-break-after: avoid; }}
h2 .num {{ margin-right: 8pt; }}
h3 {{ font-size: 10pt; color: {NAVY}; margin: 12pt 0 4pt; page-break-after: avoid; }}
h4.blk {{ font-size: 9.5pt; color: {RUST}; margin: 14pt 0 4pt; page-break-after: avoid; }}
.hint {{ font-weight: normal; font-size: 7.8pt; color: {GREY}; }}
p {{ margin: 0 0 6pt; }}
ul, ol {{ margin: 0 0 6pt; padding-left: 16pt; }}
li {{ margin-bottom: 2pt; }}
li.cb {{ list-style: none; margin-left: -14pt; }}
.callout {{ background: #f6f5f1; border-left: 3px solid {GOLD}; padding: 6pt 12pt 2pt; margin: 8pt 0 10pt; }}
.callout h3 {{ margin-top: 2pt; font-size: 11pt; }}
blockquote {{ border-left: 3px solid #d0d2d6; margin: 8pt 0; padding: 2pt 12pt; color: #555b66; }}
table {{ width: 100%; border-collapse: collapse; margin: 6pt 0 10pt; font-size: 7.7pt; line-height: 1.35;
         border-top: 1.2px solid {INK}; border-bottom: 1.2px solid {INK}; }}
thead th {{ text-align: left; font-weight: bold; color: {NAVY}; border-bottom: 0.8px solid {INK}; padding: 4pt 5pt; vertical-align: bottom; }}
td {{ padding: 3.5pt 5pt; vertical-align: top; border-bottom: 0.5px solid #e3e4e7; }}
tr {{ page-break-inside: avoid; }}
.ph {{ color: {RUST}; }}
.tag {{ color: {GREY}; font-size: 7pt; }}
.nw {{ white-space: nowrap; }}
td code {{ word-break: break-all; }}
code {{ font-family: Menlo, monospace; font-size: 7.6pt; }}
.diagram svg {{ width: 100%; height: auto; }}
.caption {{ text-align: center; font-size: 7.5pt; color: {GREY}; }}
.blank {{ page-break-after: always; height: 10px; }}
"""

body_doc = f"""<html><head><meta charset="utf-8"><style>{CSS}</style></head><body>
<div class="blank"></div>
{pre_html}
{body_html}
</body></html>"""

cover_doc = f"""<html><head><meta charset="utf-8"><style>
@page {{ size: A4; margin: 0; }}
body {{ margin: 0; background: {CREAM}; font-family: Verdana, sans-serif; }}
.pg {{ width: 210mm; height: 296.5mm; position: relative; background: {CREAM}; }}
.logo {{ position: absolute; left: 22mm; top: 25mm; width: 43mm; }}
.kick {{ position: absolute; left: 22mm; top: 73mm; font-size: 8pt; font-weight: bold; color: {GREY}; letter-spacing: .3pt; }}
.title {{ position: absolute; left: 22mm; top: 88mm; font-family: Georgia, serif; font-size: 34pt; color: {RUST}; }}
.rule {{ position: absolute; left: 22mm; top: 112mm; width: 15mm; border-top: 1px solid {GOLD}; }}
.sub {{ position: absolute; left: 22mm; top: 121mm; width: 160mm; font-size: 11pt; color: {RUST}; line-height: 1.45; }}
.names {{ position: absolute; left: 22mm; top: 140mm; font-size: 10pt; color: {RUST}; }}
.foot {{ position: absolute; left: 22mm; top: 263mm; font-size: 9pt; color: {GREY}; }}
</style></head><body><div class="pg">
<img class="logo" src="data:image/png;base64,{LOGO}">
<div class="kick">CYCLE 2 &nbsp;·&nbsp; DEEP-DIVE PLAN</div>
<div class="title">{TOOL}</div>
<div class="rule"></div>
<div class="sub">Prepares, for one US-listed company, a sourced baseline reverse-DCF model in Excel: the growth the current share price implies, with every input visible and editable.</div>
<div class="names">⟨Name⟩ &nbsp;·&nbsp; ⟨Name⟩</div>
<div class="foot">Goldbridge Investment Club &nbsp;·&nbsp; Quantitative Modelling Team &nbsp;·&nbsp; December 2026</div>
</div></body></html>"""

HEADER = f"""<div style="width:100%; margin:0 20mm; font-family:Verdana; font-size:7pt; color:{GREY};
display:flex; justify-content:space-between; align-items:flex-end; -webkit-print-color-adjust:exact;">
<img src="data:image/png;base64,{LOGO}" style="width:20mm"><span>CYCLE 2 DEEP-DIVE PLAN</span></div>"""
FOOTER = f"""<div style="width:100%; margin:0 20mm; font-family:Verdana; font-size:7pt; color:{GREY};
border-top:0.6px solid {INK}; padding-top:5px; display:flex; justify-content:space-between;">
<span>Goldbridge Investment Club &nbsp;·&nbsp; {TOOL}</span><span class="pageNumber"></span></div>"""

(SCR / "body.html").write_text(body_doc)
with sync_playwright() as p:
    b = p.chromium.launch(channel="chrome")
    pg = b.new_page()
    pg.set_content(cover_doc, wait_until="load")
    pg.pdf(path=str(SCR / "cover.pdf"), format="A4", print_background=True, prefer_css_page_size=True)
    pg.set_content(body_doc, wait_until="load")
    pg.pdf(path=str(SCR / "body.pdf"), format="A4", print_background=True, display_header_footer=True,
           header_template=HEADER, footer_template=FOOTER, prefer_css_page_size=True)
    b.close()

w = PdfWriter()
w.add_page(PdfReader(SCR / "cover.pdf").pages[0])
for page in PdfReader(SCR / "body.pdf").pages[1:]:
    w.add_page(page)
w.add_metadata({"/Title": f"Cycle 2 Deep-Dive Plan — {TOOL}", "/Author": "Goldbridge Investment Club · GB Quant"})
with open(OUT, "wb") as f:
    w.write(f)
print(OUT, len(w.pages), "pages")
