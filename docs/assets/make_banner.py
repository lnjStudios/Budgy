"""Draw the README banner (banner-light.svg, banner-dark.svg) in Budgy's soft-UI look.

Text is turned into outlines from the app's own font (Outfit; the rupee sign from Ubuntu Sans,
which Outfit lacks), so the banner looks the same wherever it is shown. Colours and shadows are
the ones in budgy/static/app.css.

    uv run --with fonttools --with brotli python docs/assets/make_banner.py
"""

from functools import lru_cache
from pathlib import Path

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.pens.transformPen import TransformPen
from fontTools.ttLib import TTFont
from fontTools.varLib.instancer import instantiateVariableFont

HERE = Path(__file__).parent
ROOT = HERE.parent.parent
OUTFIT = ROOT / "budgy/static/fonts/outfit.woff2"
RUPEE_FONT = Path("/usr/share/fonts/truetype/ubuntu/UbuntuSans[wdth,wght].ttf")

THEMES = {
    "light": dict(bg="#e9edf2", hi="#ffffff", lo="#c5cdd9", text="#1f2933", text2="#4d5866", text3="#667181",
                  accent="#0e8f80", accent_text="#0a6d62", line="#d3dae4",
                  s=["#2a78d6", "#eb6834", "#1baf7a", "#eda100", "#e87ba4", "#008300", "#6250d6"]),
    "dark": dict(bg="#22262e", hi="#2d323c", lo="#16191e", text="#eef1f5", text2="#bcc5d0", text3="#94a0ae",
                 accent="#35c3b0", accent_text="#5fd8c7", line="#343a45",
                 s=["#3987e5", "#d95926", "#199e70", "#c98500", "#d55181", "#008300", "#9085e9"]),
}
W, H = 1280, 420


@lru_cache(None)
def font(path, weight):
    f = TTFont(path)
    if "fvar" in f:
        f = instantiateVariableFont(f, {"wght": weight}, inplace=False)
    return f


def text(s, x, y, size, weight=400, fill="#000", anchor="start", spacing=0.0):
    """`s` as one outlined path, baseline at y. Returns (svg, width)."""
    parts, cursor = [], 0.0
    for ch in s:
        f = font(OUTFIT, weight)
        if ord(ch) not in f.getBestCmap():
            f = font(RUPEE_FONT, weight)
        upm = f["head"].unitsPerEm
        name = f.getBestCmap()[ord(ch)]
        scale = size / upm
        parts.append((f, name, cursor, scale))
        cursor += f["hmtx"][name][0] * scale + spacing * size
    width = cursor - spacing * size
    start = x - width if anchor == "end" else x - width / 2 if anchor == "middle" else x
    commands = []
    for f, name, at, scale in parts:
        glyphs = f.getGlyphSet()
        pen = SVGPathPen(glyphs, ntos=lambda v: f"{v:.1f}".rstrip("0").rstrip("."))
        glyphs[name].draw(TransformPen(pen, (scale, 0, 0, -scale, start + at, y)))
        commands.append(pen.getCommands())
    return f'<path fill="{fill}" d="{"".join(commands)}"/>', width


def filters(t):
    soft = lambda name, d, blur: f"""
<filter id="{name}" x="-40%" y="-40%" width="180%" height="180%">
  <feGaussianBlur in="SourceAlpha" stdDeviation="{blur}" result="b"/>
  <feOffset in="b" dx="{d}" dy="{d}" result="o1"/><feFlood flood-color="{t['lo']}"/><feComposite in2="o1" operator="in" result="dark"/>
  <feOffset in="b" dx="-{d}" dy="-{d}" result="o2"/><feFlood flood-color="{t['hi']}"/><feComposite in2="o2" operator="in" result="light"/>
  <feMerge><feMergeNode in="dark"/><feMergeNode in="light"/><feMergeNode in="SourceGraphic"/></feMerge>
</filter>"""
    inset = f"""
<filter id="inset" x="-10%" y="-40%" width="120%" height="180%">
  <feComponentTransfer in="SourceAlpha" result="inv"><feFuncA type="table" tableValues="1 0"/></feComponentTransfer>
  <feGaussianBlur in="inv" stdDeviation="3" result="b"/>
  <feOffset in="b" dx="3" dy="3" result="o1"/><feFlood flood-color="{t['lo']}"/><feComposite in2="o1" operator="in"/>
  <feComposite in2="SourceAlpha" operator="in" result="dark"/>
  <feOffset in="b" dx="-3" dy="-3" result="o2"/><feFlood flood-color="{t['hi']}"/><feComposite in2="o2" operator="in"/>
  <feComposite in2="SourceAlpha" operator="in" result="light"/>
  <feMerge><feMergeNode in="SourceGraphic"/><feMergeNode in="dark"/><feMergeNode in="light"/></feMerge>
</filter>"""
    return "<defs>" + soft("raised", 7, 8) + soft("raised-sm", 4, 4.5) + inset + "</defs>"


def logo(x, y, size):
    """budgy/static/logo.svg, drawn at (x, y)."""
    k = size / 64
    return f"""<g transform="translate({x} {y}) scale({k})">
  <rect width="64" height="64" rx="19" fill="#0e8f80"/>
  <path d="M33 11.500c7-.3 12 3 12 8.500 0 2.200-.8 4-2.200 5.200-1.600-2-4-2.700-9.800-2.700z" fill="#ffc53d"/>
  <path d="M16 19.500a10.500 10.500 0 0 1 21 0v5.530A16 16 0 1 1 36 57H20a4 4 0 0 1-4-4z" fill="#fff"/>
  <circle cx="27.500" cy="19" r="3.200" fill="#0b3b36"/>
  <circle cx="36.500" cy="41" r="8" fill="#ffc53d"/>
</g>"""


def card(x, y, w, h, t, r=24, f="raised"):
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" fill="{t["bg"]}" filter="url(#{f})"/>'


def donut(cx, cy, r, width, parts, colors, gap=0.012):
    import math
    out, a = [], -math.pi / 2
    total = sum(parts)
    for p, c in zip(parts, colors):
        sweep = 2 * math.pi * p / total - gap * 2 * math.pi
        x1, y1 = cx + r * math.cos(a), cy + r * math.sin(a)
        x2, y2 = cx + r * math.cos(a + sweep), cy + r * math.sin(a + sweep)
        big = 1 if sweep > math.pi else 0
        out.append(f'<path d="M{x1:.1f} {y1:.1f}A{r} {r} 0 {big} 1 {x2:.1f} {y2:.1f}" fill="none" stroke="{c}" stroke-width="{width}"/>')
        a += 2 * math.pi * p / total
    return "".join(out)


def banner(t):
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
           "<title>Budgy: a household's spending, plan and net worth, self-hosted</title>", filters(t),
           f'<rect width="{W}" height="{H}" rx="28" fill="{t["bg"]}"/>']

    # Left: the mark, the name, what it is, what it does.
    svg.append(card(72, 70, 116, 116, t, r=34))
    svg.append(logo(84, 82, 92))
    svg.append(text("Budgy", 220, 160, 92, 600, t["text"])[0])
    svg.append(text("Spending, plan and net worth for one household,", 74, 238, 25, 400, t["text2"])[0])
    svg.append(text("on your own machine. No cloud, no account.", 74, 272, 25, 400, t["text2"])[0])
    x = 74
    for label in ("Logs itself with AI", "Checked by your bank", "Brokers built in"):
        _, w = text(label, 0, 0, 16, 500)
        svg.append(card(x, 316, w + 36, 40, t, r=20, f="raised-sm"))
        svg.append(text(label, x + 18, 341, 16, 500, t["accent_text"])[0])
        x += w + 36 + 16

    # Right: three tiles from the app.
    svg.append(card(744, 56, 464, 140, t))
    svg.append(text("FREE TO SPEND TODAY", 772, 94, 13, 600, t["text3"], spacing=0.12)[0])
    svg.append(text("₹1,045", 770, 146, 46, 600, t["text"])[0])
    svg.append(f'<rect x="772" y="164" width="408" height="12" rx="6" fill="{t["bg"]}" filter="url(#inset)"/>')
    svg.append(f'<rect x="774" y="166" width="118" height="8" rx="4" fill="{t["accent"]}"/>')
    svg.append(text("₹180 spent today", 1180, 146, 15, 400, t["text2"], anchor="end")[0])

    svg.append(card(744, 222, 220, 150, t))
    svg.append(donut(810, 297, 40, 16, [31, 24, 21, 15, 9], t["s"][:4] + [t["text3"]]))
    svg.append(text("Where it", 868, 287, 15, 500, t["text"])[0])
    svg.append(text("went", 868, 307, 15, 500, t["text"])[0])
    svg.append(text("₹40.9K", 868, 334, 15, 400, t["text2"])[0])

    svg.append(card(988, 222, 220, 150, t))
    svg.append(text("Spent by day", 1012, 256, 15, 500, t["text"])[0])
    days = [(18, 10, 6), (6, 30, 4), (40, 8, 0), (12, 14, 22), (4, 26, 9), (30, 6, 10), (10, 18, 4), (22, 12, 14)]
    for i, stack in enumerate(days):
        x, y = 1014 + i * 22, 348
        for k, v in enumerate(stack):
            if v:
                y -= v
                svg.append(f'<rect x="{x}" y="{y}" width="14" height="{v}" fill="{t["s"][k]}"/>')
    svg.append(f'<path d="M1010 349H1186" stroke="{t["line"]}" stroke-width="1.5"/>')
    svg.append(f'<path d="M1010 306H1186" stroke="{t["text3"]}" stroke-width="1.5" stroke-dasharray="4 4"/>')

    svg.append("</svg>")
    return "\n".join(svg)


FW, FH = 1280, 400


def arrow(points, t, label=None, at=None):
    """A line through `points` ending in an arrowhead, optionally labelled at `at`."""
    d = "M" + " L".join(f"{x} {y}" for x, y in points)
    (x1, y1), (x2, y2) = points[-2], points[-1]
    if x1 == x2:   # vertical
        s = 1 if y2 > y1 else -1
        head = f"M{x2 - 7} {y2 - 10 * s} L{x2} {y2} L{x2 + 7} {y2 - 10 * s}"
    else:
        s = 1 if x2 > x1 else -1
        head = f"M{x2 - 10 * s} {y2 - 7} L{x2} {y2} L{x2 - 10 * s} {y2 + 7}"
    out = [f'<path d="{d}" fill="none" stroke="{t["text3"]}" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>',
           f'<path d="{head}" fill="none" stroke="{t["text3"]}" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>']
    if label:
        out.append(text(label, *at, 14, 500, t["text3"], anchor="middle")[0])
    return "".join(out)


def step(x, y, w, h, title, sub, t, accent=False):
    out = [card(x, y, w, h, t, r=22)]
    if accent:
        out.append(f'<rect x="{x + 18}" y="{y + 18}" width="6" height="{h - 36}" rx="3" fill="{t["accent"]}"/>')
    tx = x + (38 if accent else 22)
    out.append(text(title, tx, y + h / 2 - 4, 21, 600, t["accent_text"] if accent else t["text"])[0])
    out.append(text(sub, tx, y + h / 2 + 20, 14, 400, t["text2"])[0])
    return "".join(out)


def flow(t):
    """How a spend gets in: whatever you leave behind, read by a model, approved, then checked by the bank."""
    svg = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{FW}" height="{FH}" viewBox="0 0 {FW} {FH}">',
           "<title>How Budgy logs: voice notes, texts, bills and payment popups go to Telegram, an AI model turns them "
           "into entries you approve, your bank statement checks them, and brokers fill in Wealth</title>", filters(t),
           f'<rect width="{FW}" height="{FH}" rx="28" fill="{t["bg"]}"/>']
    # Row 1: what you leave behind -> Telegram -> the model -> you -> the ledger.
    for i, label in enumerate(("Voice note", "One-line text", "Photo of a bill", "Payment popup")):
        y = 40 + i * 52
        svg.append(card(40, y, 196, 38, t, r=19, f="raised-sm"))
        svg.append(text(label, 138, y + 25, 15, 500, t["accent_text"], anchor="middle")[0])
    svg.append(arrow([(252, 135), (290, 135)], t))
    svg.append(step(300, 85, 196, 100, "Telegram", "one chat, any time", t))
    svg.append(arrow([(506, 135), (544, 135)], t))
    svg.append(step(554, 85, 236, 100, "AI model", "Gemini · Groq · local", t, accent=True))
    svg.append(arrow([(800, 135), (838, 135)], t))
    svg.append(step(848, 85, 176, 100, "You approve", "one tap, in Review", t))
    svg.append(arrow([(1034, 135), (1072, 135)], t))
    svg.append(step(1082, 85, 158, 100, "Spend", "your ledger", t))
    # Row 2: the bank checks the ledger; brokers fill in Wealth.
    svg.append(step(848, 268, 200, 92, "Bank statement", "every row matched", t))
    svg.append(arrow([(1058, 314), (1161, 314), (1161, 197)], t, "checks", (1112, 302)))
    svg.append(step(40, 268, 456, 92, "Zerodha · Groww · CAS · Wint", "synced read-only", t))
    svg.append(arrow([(506, 314), (544, 314)], t))
    svg.append(step(554, 268, 236, 92, "Wealth", "net worth, by itself", t))
    svg.append("</svg>")
    return "\n".join(svg)


if __name__ == "__main__":
    for name, theme in THEMES.items():
        (HERE / f"banner-{name}.svg").write_text(banner(theme))
        (HERE / f"flow-{name}.svg").write_text(flow(theme))
        print(f"wrote docs/assets/banner-{name}.svg, flow-{name}.svg")
