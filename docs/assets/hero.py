#!/usr/bin/env python3
"""Writes docs/assets/hero.svg: the README's animated hero.

An 18 second loop of Liner Notes in a browser window. Discover opens on
Spacewar! (1962): two ships circle the star on a round PDP-1 screen. Below,
the "Long liner notes" shelf; the cursor picks Tennis for Two (1958), whose
page fills in: the ball bounces on its oscilloscope, the Wikipedia lead
appears line by line with its revision and licence, and the credits from
Wikidata land in the side panel. A search for "comet" opens Comet Garden, a
made-up Game Boy homebrew, with its screenshots and cartridge header. Send
to device, Knulli handheld: the bar fills, the device panel shows it on the
handheld, and a toast says the games list was reloaded.

Spacewar! and Tennis for Two are real; their lead text is from English
Wikipedia (CC BY-SA 4.0, revision named on screen). Comet Garden, Lantern
Moth, Orbit Relay and everything about them is made up.

Pure CSS animation inside the SVG, so GitHub plays it in an <img>. With
reduced motion it is a still of the Tennis for Two page.

    python3 docs/assets/hero.py
"""

import random
import textwrap
from pathlib import Path

W, H = 1200, 700
T = 18.0  # loop seconds

BG, BG2, PANEL, PANEL2 = "#0b0d12", "#10131a", "#151925", "#1b2030"
LINE, LINE2 = "#262c3c", "#323a4e"
TEXT, DIM, FAINT = "#ece7dc", "#a1a6b3", "#6c7385"
ACCENT, ACCENT_INK, TEAL, GOOD = "#f2a65a", "#1b1206", "#7cc4c0", "#8fc98b"
GB = ("#0f380f", "#306230", "#8bac0f", "#9bbc0f")  # the four greens
INK = (GB[3], GB[2], GB[1], GB[0])  # pictures drawn on the lit screen: 3 is darkest
SANS = "Inter, Segoe UI, system-ui, Helvetica Neue, Arial, sans-serif"
SERIF = "Iowan Old Style, Palatino Linotype, Palatino, Book Antiqua, Georgia, serif"
MONO = "JetBrains Mono, DejaVu Sans Mono, Menlo, Consolas, monospace"

LEAD = (
    "Tennis for Two (also known as Computer Tennis) is a 1958 sports video game designed by "
    "the American physicist William Higinbotham at the Brookhaven National Laboratory. One of "
    "the first games developed in the early history of video games, it simulates a game of "
    "tennis. Higinbotham designed the game for display at the Brookhaven National Laboratory's "
    "annual public exhibition after learning that the government research institution's Donner "
    "Model 30 analog computer could simulate trajectories with wind resistance."
)
REVISION = 1369467010

out: list[str] = []
css: list[str] = []
_names = iter(range(1, 10_000))


def esc(s: str) -> str:
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


def add(s: str) -> None:
    out.append(s)


def text(x, y, s, size=14, fill=TEXT, weight=400, anchor="start", family=SANS, extra=""):
    add(f'<text x="{x}" y="{y}" font-family="{family}" font-size="{size}" fill="{fill}" '
        f'font-weight="{weight}" text-anchor="{anchor}" {extra}>{esc(s)}</text>')


def rect(x, y, w, h, fill, rx=0, extra=""):
    add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" {extra}/>')


def pct(t: float) -> str:
    return f"{max(0.0, min(100.0, t / T * 100)):.3f}%"


def anim(points, base="", timing="linear", extra=""):
    """A class whose keyframes are (seconds, declarations) pairs; returns its name.

    `base` is the still (reduced motion) state; the animation overrides it.
    """
    name = f"a{next(_names)}"
    frames = " ".join(f"{pct(t)} {{ {decl} }}" for t, decl in points)
    css.append(f"@keyframes {name} {{ {frames} }}")
    css.append(f".{name} {{ {base} animation: {name} {T}s {timing} infinite; {extra} }}")
    return name


def shown(spans, still=False, fade=0.3):
    """Opacity 1 inside each (on, off) span, fading in and out over `fade` seconds."""
    pts = []
    for on, off in spans:
        if on <= 0:
            pts += [(0, "opacity: 1")]
        else:
            pts += [(on - fade, "opacity: 0"), (on, "opacity: 1")]
        if off >= T:
            pts += [(T, "opacity: 1")]
        else:
            pts += [(off, "opacity: 1"), (off + fade, "opacity: 0")]
    if pts[0][0] > 0:
        pts.insert(0, (0, "opacity: 0"))
    if pts[-1][0] < T:
        pts.append((T, "opacity: 0"))
    return anim(pts, base=f"opacity: {1 if still else 0};")


def group(cls: str, inner_open=True, extra=""):
    add(f'<g class="{cls}" {extra}>')


def end():
    add("</g>")


# ------------------------------------------------------------------ pictures


def stars(cx, cy, r, n, seed, size=1.1):
    rnd = random.Random(seed)
    for _ in range(n):
        while True:
            x, y = rnd.uniform(-r, r), rnd.uniform(-r, r)
            if x * x + y * y < (r - 4) ** 2:
                break
        add(f'<circle cx="{cx + x:.1f}" cy="{cy + y:.1f}" r="{rnd.uniform(.4, size):.2f}" '
            f'fill="#cfe9e6" opacity="{rnd.uniform(.35, .9):.2f}"/>')


def spacewar(cx, cy, r, live=True):
    """A round PDP-1 Type 30 screen: stars, the central star, the needle and the wedge."""
    add(f'<circle cx="{cx}" cy="{cy}" r="{r + 7}" fill="#1a1f24" stroke="#2a3138" stroke-width="2"/>')
    add(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="#04080a"/>')
    stars(cx, cy, r, int(r * 0.55), seed=r)
    pulse = anim([(t, f"transform: scale({1.25 if i % 2 else 0.8})") for i, t in
                  enumerate([x * 0.75 for x in range(25)])],
                 base="", extra="transform-box: fill-box; transform-origin: center;") if live else ""
    s = r * 0.09
    add(f'<g class="{pulse}"><path d="M{cx - s} {cy}h{2 * s}M{cx} {cy - s}v{2 * s}'
        f'M{cx - s * .7} {cy - s * .7}l{s * 1.4} {s * 1.4}M{cx + s * .7} {cy - s * .7}l{-s * 1.4} {s * 1.4}" '
        f'stroke="#e9fffb" stroke-width="{max(1, r / 60):.1f}" stroke-linecap="round"/></g>')
    spin = anim([(0, "transform: rotate(0deg)"), (T, "transform: rotate(-720deg)")],
                extra=f"transform-origin: {cx}px {cy}px;") if live else ""
    k = r / 100
    add(f'<g class="{spin}">')
    # the needle, heading along its orbit
    nx, ny = cx + 58 * k, cy - 18 * k
    add(f'<path d="M{nx} {ny - 13 * k}l{3 * k} {22 * k}h{-6 * k}z" fill="#dffaf6" '
        f'transform="rotate(-20 {nx} {ny})"/>')
    add(f'<circle cx="{nx - 26 * k}" cy="{ny - 30 * k}" r="{1.6 * k:.2f}" fill="#dffaf6"/>')
    # the wedge, across the star
    wx, wy = cx - 62 * k, cy + 30 * k
    add(f'<path d="M{wx} {wy + 12 * k}l{-8 * k} {-20 * k}l{16 * k} 0z" fill="#dffaf6" '
        f'transform="rotate(160 {wx} {wy})"/>')
    end()
    add(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="url(#glass)"/>')


def oscilloscope(cx, cy, r, live=True):
    """Tennis for Two's screen: a court seen from the side, a net, a ball."""
    add(f'<circle cx="{cx}" cy="{cy}" r="{r + 8}" fill="#1b2220" stroke="#2c3733" stroke-width="2"/>')
    add(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="#031109"/>')
    grid = "".join(f"M{cx - r} {cy + d}h{2 * r}M{cx + d} {cy - r}v{2 * r}" for d in range(-r, r + 1, r // 4))
    add(f'<path d="{grid}" stroke="#0f2a1c" stroke-width="1" clip-path="url(#scope{r})"/>')
    add(f'<clipPath id="scope{r}"><circle cx="{cx}" cy="{cy}" r="{r}"/></clipPath>')
    floor = cy + r * 0.38
    add(f'<path d="M{cx - r * .8} {floor}H{cx + r * .8}M{cx} {floor}v{-r * .2}" stroke="#7dffb0" '
        f'stroke-width="{max(1.5, r / 30):.1f}" stroke-linecap="round" filter="url(#phosphor)"/>')
    if not live:
        pts = [(cx - r * .55 + i * r * .11, floor - r * .5 * (1 - ((i - 5) / 5) ** 2) - 4) for i in range(11)]
        add("".join(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{max(1.2, r / 50):.1f}" fill="#7dffb0" '
                    f'opacity="{0.2 + i * 0.07:.2f}"/>' for i, (x, y) in enumerate(pts)))
        return
    # The ball: over the net, a bounce, and back, every 3 seconds.
    def path(direction):
        pts = []
        for i in range(13):
            t = i / 12
            if t <= 0.72:
                u = t / 0.72
                x = -0.62 + 1.1 * u
                y = 0.42 * (1 - u) + 0.55 * u * (1 - u) * 2.3
            else:
                u = (t - 0.72) / 0.28
                x = 0.48 + 0.18 * u
                y = 0.3 * u * (1 - u) * 2.2
            pts.append((x * direction * r, -y * r))
        return pts
    cycle = 3.0
    frames = []
    seq = path(1) + path(-1)
    for n in range(int(T / cycle)):
        for i, (x, y) in enumerate(seq):
            frames.append((n * cycle + i / len(seq) * cycle, f"transform: translate({x:.1f}px, {y:.1f}px)"))
    frames.append((T, f"transform: translate({seq[0][0]:.1f}px, {seq[0][1]:.1f}px)"))
    ball = anim(frames, base=f"transform: translate({-r * .1:.1f}px, {-r * .5:.1f}px);")
    add(f'<g class="{ball}"><circle cx="{cx}" cy="{floor - 3}" r="{max(2, r / 28):.1f}" '
        f'fill="#c8ffd9" filter="url(#phosphor)"/></g>')
    add(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="url(#glass)"/>')


def pixels(x, y, px, rows, palette):
    """Draws a picture from rows of digits (0 to 3) as square pixels."""
    for j, row in enumerate(rows):
        for i, c in enumerate(row):
            if c != ".":
                rect(x + i * px, y + j * px, px, px, palette[int(c)])


COMET = [
    "......................",
    "...............3......",
    ".............333......",
    "...........33333......",
    "..2.....22333332......",
    ".......22233322.......",
    "......2222322.....2...",
    ".....22.222...........",
    "....2...2.............",
    "......................",
    "...3.......3......3...",
    "..323.....323....323..",
    "...3...3...3...3..3...",
    "...1..323..1..323.1...",
    "...1...3...1...3..1...",
    "1111111111111111111111",
    "1010101010101010101010",
]


def gb_screen(x, y, w, h, kind):
    rect(x, y, w, h, GB[3], rx=4)
    px = w / 32
    if kind == "garden":
        pixels(x + px * 5, y + px * 2, px, COMET, INK)
    elif kind == "puzzle":
        for j in range(5):
            for i in range(6):
                c = GB[(i * 7 + j * 3) % 3]
                rect(x + px * (4 + i * 4), y + px * (2 + j * 4), px * 3.4, px * 3.4, c, rx=px * .6)
        rect(x + px * 3, y + px * 23, px * 26, px * 3, GB[1], rx=px)
        rect(x + px * 3, y + px * 23, px * 15, px * 3, GB[0], rx=px)
    else:
        pixels(x + px * 5, y + px * 2, px * .8, COMET[:9], INK)
        text(x + w / 2, y + h * .62, "COMET GARDEN", size=px * 2.6, fill=GB[0], weight=800,
             anchor="middle", family=MONO)
        text(x + w / 2, y + h * .82, "PRESS START", size=px * 1.8, fill=GB[1], weight=700,
             anchor="middle", family=MONO)


def poster(x, y, w, h, kind):
    cid = f"pc{int(x)}x{int(y)}"
    add(f'<clipPath id="{cid}"><rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10"/></clipPath>')
    add(f'<g clip-path="url(#{cid})">')
    if kind == "spacewar":
        rect(x, y, w, h, "#071013")
        spacewar(x + w / 2, y + h / 2, min(w, h) * .38, live=False)
    elif kind == "tennis":
        rect(x, y, w, h, "#06160d")
        oscilloscope(x + w / 2, y + h / 2, int(min(w, h) * .38), live=False)
    elif kind == "comet":
        rect(x, y, w, h, GB[0])
        gb_screen(x + w * .1, y + h * .08, w * .8, h * .84, "title")
    elif kind == "moth":
        add(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="url(#moth)"/>')
        cx, cy = x + w * .5, y + h * .5
        add(f'<circle cx="{cx}" cy="{cy + 8}" r="{h * .28:.0f}" fill="#f6c46b" opacity=".18"/>')
        add(f'<path d="M{cx} {cy - 4}c-26 -30 -50 -8 -36 14c-14 10 4 28 36 0c32 28 50 10 36 0'
            f'c14 -22 -10 -44 -36 -14z" fill="#e8d6b4" opacity=".9"/>')
        add(f'<path d="M{cx} {cy - 10}v28" stroke="#3a2a4a" stroke-width="3" stroke-linecap="round"/>')
    else:
        rect(x, y, w, h, "#0b1630")
        stars(x + w / 2, y + h / 2, h, 30, seed=7)
        add(f'<circle cx="{x + w * .45}" cy="{y + h * .58}" r="{h * .22:.0f}" fill="#4f7fd8"/>')
        add(f'<ellipse cx="{x + w * .45}" cy="{y + h * .58}" rx="{h * .38:.0f}" ry="{h * .08:.0f}" '
            f'fill="none" stroke="#b6cdf7" stroke-width="2.5" transform="rotate(-14 {x + w * .45} {y + h * .58})"/>')
        rect(x + w * .74, y + h * .2, 14, 8, "#e9eef9", rx=1)
    end()


# ------------------------------------------------------------------ the page

WX, WY, WW, WH = 24, 20, 1152, 660
RAIL = 210
MX = WX + RAIL + 24  # main column left
MR = WX + WW - 24  # main column right


def chip(x, y, label, fill=PANEL2, color=DIM, stroke=LINE2, size=12.5):
    w = len(label) * size * 0.6 + 24
    rect(x, y, w, 26, fill, rx=13, extra=f'stroke="{stroke}"')
    text(x + w / 2, y + 17.5, label, size=size, fill=color, anchor="middle")
    return w


def button(x, y, label, primary=False, w=None):
    w = w or len(label) * 7.4 + 30
    if primary:
        rect(x, y, w, 34, ACCENT, rx=9)
        text(x + w / 2, y + 22, label, size=13.5, fill=ACCENT_INK, weight=700, anchor="middle")
    else:
        rect(x, y, w, 34, PANEL2, rx=9, extra=f'stroke="{LINE2}"')
        text(x + w / 2, y + 22, label, size=13.5, fill=TEXT, weight=600, anchor="middle")
    return w


def chrome():
    add(f'<rect x="{WX}" y="{WY}" width="{WW}" height="{WH}" rx="14" fill="{BG}" stroke="{LINE}"/>')
    add(f'<path d="M{WX} {WY + 36}V{WY + 14}a14 14 0 0 1 14 -14H{WX + WW - 14}a14 14 0 0 1 14 14V{WY + 36}z" fill="{BG2}"/>')
    for i, c in enumerate(("#e5797b", "#f2c35a", "#8fc98b")):
        add(f'<circle cx="{WX + 22 + i * 20}" cy="{WY + 18}" r="6" fill="{c}" opacity=".85"/>')
    rect(W / 2 - 150, WY + 7, 300, 22, PANEL, rx=11)
    text(W / 2, WY + 22, "localhost:8460", size=12, fill=FAINT, anchor="middle", family=MONO)
    add(f'<path d="M{WX} {WY + 36.5}H{WX + WW}" stroke="{LINE}"/>')
    # the rail
    rx, ry = WX, WY + 37
    add(f'<path d="M{rx} {ry}H{rx + RAIL}V{WY + WH}H{rx + 14}a14 14 0 0 1 -14 -14z" fill="{BG2}"/>')
    add(f'<path d="M{rx + RAIL} {ry}V{WY + WH}" stroke="{LINE}"/>')
    add(f'<g transform="translate({rx + 20} {ry + 18}) scale(.25)">{MARK}</g>')
    text(rx + 60, ry + 40, "Liner Notes", size=17, weight=700, family=SERIF)
    items = ["Discover", "Systems", "Timeline", "Devices", "Settings"]
    icons = [
        "M0 0h6v6h-6zM9 0h6v6h-6zM0 9h6v6h-6zM9 9h6v6h-6z",
        "M0 3h15v10h-15zM4 0h7",
        "M0 8h15M3 4v8M7.5 2v12M12 5v6",
        "M2 0h11v15h-11zM5 12h5",
        "M7.5 4a3.5 3.5 0 1 1 0 7a3.5 3.5 0 1 1 0-7M7.5 0v2.5M7.5 12.5v2.5M0 7.5h2.5M12.5 7.5h2.5",
    ]
    for i, (label, d) in enumerate(zip(items, icons)):
        y = ry + 78 + i * 40
        if i == 0:
            rect(rx + 12, y - 6, RAIL - 24, 34, ACCENT_SOFT, rx=8)
        color = ACCENT if i == 0 else DIM
        add(f'<path d="{d}" transform="translate({rx + 26} {y + 3})" fill="none" stroke="{color}" '
            f'stroke-width="1.6" stroke-linejoin="round"/>')
        text(rx + 54, y + 16, label, size=14, fill=TEXT if i == 0 else DIM, weight=600 if i == 0 else 500)
    # the history job, done
    y = WY + WH - 74
    rect(rx + 12, y, RAIL - 24, 56, PANEL, rx=10, extra=f'stroke="{LINE}"')
    add(f'<circle cx="{rx + 28}" cy="{y + 20}" r="4" fill="{GOOD}"/>')
    text(rx + 40, y + 24, "History is up to date", size=12.5, fill=TEXT, weight=600)
    text(rx + 28, y + 42, "one request a second", size=11.5, fill=FAINT)


ACCENT_SOFT = "rgba(242,166,90,.14)"
MARK = Path(__file__).with_name("mark.svg").read_text().split(">", 1)[1].rsplit("</svg>", 1)[0]


def search_box(typed_cls, placeholder_cls):
    x, y, w = MX, WY + 52, 420
    rect(x, y, w, 36, PANEL, rx=10, extra=f'stroke="{LINE2}"')
    add(f'<circle cx="{x + 20}" cy="{y + 17}" r="6" fill="none" stroke="{FAINT}" stroke-width="1.6"/>'
        f'<path d="M{x + 24.5} {y + 21.5}l5 5" stroke="{FAINT}" stroke-width="1.6" stroke-linecap="round"/>')
    add(f'<g class="{placeholder_cls}">')
    text(x + 40, y + 23, "Search the shelves", size=14, fill=FAINT)
    end()
    add(f'<g class="{typed_cls}">')
    text(x + 40, y + 23, "comet", size=14, fill=TEXT, extra='clip-path="url(#typing)"')
    end()


def scene_discover():
    top = WY + 104
    x, w, h = MX, MR - MX, 250
    add(f'<rect x="{x}" y="{top}" width="{w}" height="{h}" rx="14" fill="url(#heroglow)" stroke="{LINE}"/>')
    stars(x + w * .3, top + h / 2, 120, 26, seed=3, size=.9)
    text(x + 32, top + 52, "RELEASED IN 1962  ·  PDP-1", size=12, fill=ACCENT, weight=700,
         extra='letter-spacing="1.6"')
    text(x + 30, top + 112, "Spacewar!", size=56, weight=700, family=SERIF)
    text(x + 32, top + 144, "Steve Russell, Martin Graetz and Wayne Wiitanen  ·  MIT", size=15, fill=DIM)
    text(x + 32, top + 178, "Two ships duel around a star on a DEC PDP-1, one of the", size=17,
         family=SERIF, fill=TEXT)
    text(x + 32, top + 202, "first games ever played on a computer screen.", size=17, family=SERIF, fill=TEXT)
    cw = chip(x + 32, top + 214, "Read the liner notes", fill=ACCENT, color=ACCENT_INK, stroke=ACCENT)
    chip(x + 44 + cw, top + 214, "3 screenshots")
    spacewar(x + w - 150, top + h / 2, 100)
    for i in range(4):
        add(f'<circle cx="{x + w / 2 - 27 + i * 18}" cy="{top + h + 16}" r="3.5" '
            f'fill="{ACCENT if i == 0 else LINE2}"/>')

    y = top + h + 58
    text(MX, y, "Long liner notes", size=19, weight=700, family=SERIF)
    text(MR, y, "See all", size=13, fill=DIM, anchor="end")
    cards = [
        ("spacewar", "Spacewar!", "1962 · PDP-1", True),
        ("tennis", "Tennis for Two", "1958 · Oscilloscope", True),
        ("comet", "Comet Garden", "2019 · Game Boy", False),
        ("moth", "Lantern Moth", "2021 · Game Boy Color", False),
        ("orbit", "Orbit Relay", "2018 · NES", False),
    ]
    cw, gap = 160, (MR - MX - 5 * 160) / 4
    for i, (kind, title, sub, notes) in enumerate(cards):
        cx = MX + i * (cw + gap)
        cy = y + 16
        poster(cx, cy, cw, 112, kind)
        if notes:
            rect(cx + 8, cy + 8, 50, 18, ACCENT, rx=5)
            text(cx + 33, cy + 21, "NOTES", size=10, fill=ACCENT_INK, weight=800, anchor="middle",
                 extra='letter-spacing="1"')
        if kind == "tennis":
            hover = anim([(0, "opacity: 0"), (3.3, "opacity: 0"), (3.5, "opacity: 1"), (4.4, "opacity: 1"),
                          (4.7, "opacity: 0"), (T, "opacity: 0")], base="opacity: 0;")
            add(f'<rect class="{hover}" x="{cx - 3}" y="{cy - 3}" width="{cw + 6}" height="118" rx="12" '
                f'fill="none" stroke="{ACCENT}" stroke-width="2.5"/>')
        text(cx + 2, cy + 134, title, size=14.5, weight=650)
        text(cx + 2, cy + 153, sub, size=12.5, fill=FAINT)
    return MX + 1 * (cw + gap) + cw / 2, y + 16 + 56


def game_header(title, meta, chips, tone):
    top = WY + 37
    add(f'<rect x="{WX + RAIL + 1}" y="{top}" width="{WW - RAIL - 1}" height="280" fill="url(#{tone})"/>')
    add(f'<rect x="{WX + RAIL + 1}" y="{top}" width="{WW - RAIL - 1}" height="280" fill="url(#fadeout)"/>')
    text(MR, WY + 76, "‹  Back to Discover", size=13, fill=DIM, anchor="end")
    text(MX + 196, WY + 168, title, size=46, weight=700, family=SERIF)
    text(MX + 198, WY + 198, meta, size=14.5, fill=DIM)
    x = MX + 198
    for c in chips:
        x += chip(x, WY + 212, c) + 8


def scene_tennis(reveal_cls, rows_cls):
    game_header("Tennis for Two", "1958  ·  Analog computer and oscilloscope  ·  Brookhaven National Laboratory",
                ["Sports", "Two players", "United States"], "tennistone")
    rect(MX, WY + 96, 172, 172, "#06160d", rx=12, extra=f'stroke="{LINE2}"')
    oscilloscope(MX + 86, WY + 182, 68)
    x = MX + 198
    for label in ("Wikipedia ↗", "Wikidata ↗", "MobyGames ↗"):
        x += button(x, WY + 250, label) + 10
    # the article
    y0 = WY + 320
    text(MX, y0, "LINER NOTES", size=12, fill=ACCENT, weight=800, extra='letter-spacing="2"')
    lines = textwrap.wrap(LEAD, 78)
    add(f'<clipPath id="lead"><rect class="{reveal_cls}" x="{MX - 4}" y="{y0 + 10}" width="600" '
        f'height="{len(lines) * 26 + 10}"/></clipPath>')
    add('<g clip-path="url(#lead)">')
    for i, line in enumerate(lines):
        text(MX, y0 + 36 + i * 26, line, size=16.5, family=SERIF, fill=TEXT)
    end()
    ay = y0 + 36 + len(lines) * 26 + 10
    text(MX, ay, f"From Wikipedia's “Tennis for Two”, revision {REVISION}, CC BY-SA 4.0",
         size=12, fill=FAINT)
    # credits and facts
    px, pw = MX + 600, MR - MX - 600
    rect(px, y0 - 18, pw, 300, PANEL, rx=12, extra=f'stroke="{LINE}"')
    text(px + 20, y0 + 12, "Credits and facts", size=15, weight=700, family=SERIF)
    facts = [
        ("Designed by", "William Higinbotham"),
        ("Built with", "Robert V. Dvorak"),
        ("Developer", "Brookhaven National Laboratory"),
        ("First shown", "18 October 1958"),
        ("Genre", "sports video game"),
        ("Hardware", "Donner Model 30"),
    ]
    for i, (k, v) in enumerate(facts):
        y = y0 + 44 + i * 38
        add(f'<g class="{rows_cls[i]}">')
        text(px + 20, y, k.upper(), size=10.5, fill=FAINT, weight=700, extra='letter-spacing="1.2"')
        text(px + 20, y + 18, v, size=14, fill=TEXT, weight=550)
        end()


def scene_comet(menu_cls, bar_cls, sending_cls, done_cls, nodev_cls, ondev_cls):
    game_header("Comet Garden", "2019  ·  Game Boy  ·  Lantern Works", ["Puzzle", "One player", "Homebrew"],
                "gbtone")
    poster(MX, WY + 96, 172, 172, "comet")
    bx = MX + 198
    sw = button(bx, WY + 250, "Send to device  ▾", primary=True, w=170)
    button(bx + sw + 10, WY + 250, "Wrong game?")
    # screenshots
    y = WY + 306
    for i, kind in enumerate(("garden", "puzzle", "title")):
        gb_screen(MX + i * 190, y, 176, 158, kind)
    # cartridge
    cy = y + 186
    text(MX, cy, "CARTRIDGE", size=12, fill=ACCENT, weight=800, extra='letter-spacing="2"')
    rows = [("Header title", "COMETGARDEN"), ("Mapper", "MBC1 + RAM + battery"),
            ("ROM", "64 KiB  ·  header checksum OK"), ("CRC32", "5be1f00d")]
    for i, (k, v) in enumerate(rows):
        text(MX, cy + 28 + i * 22, k, size=13, fill=FAINT)
        text(MX + 130, cy + 28 + i * 22, v, size=13, fill=TEXT, family=MONO)
    # devices panel
    px, pw = MX + 600, MR - MX - 600
    rect(px, y, pw, 150, PANEL, rx=12, extra=f'stroke="{LINE}"')
    text(px + 20, y + 30, "On devices", size=15, weight=700, family=SERIF)
    add(f'<g class="{nodev_cls}">')
    text(px + 20, y + 62, "Not on a device yet.", size=13.5, fill=DIM)
    end()
    add(f'<g class="{ondev_cls}">')
    add(f'<circle cx="{px + 26}" cy="{y + 58}" r="4.5" fill="{GOOD}"/>')
    text(px + 40, y + 63, "Knulli handheld", size=14, weight=650)
    text(px + 40, y + 83, "/userdata/roms/gb", size=12, fill=FAINT, family=MONO)
    text(px + 40, y + 103, "sent just now", size=12, fill=FAINT)
    end()
    rect(px, y + 166, pw, 150, PANEL, rx=12, extra=f'stroke="{LINE}"')
    text(px + 20, y + 196, "History", size=15, weight=700, family=SERIF)
    text(px + 20, y + 224, "No Wikipedia article yet.", size=13.5, fill=DIM)
    text(px + 20, y + 246, "Pin one from Wikidata, or", size=13.5, fill=DIM)
    text(px + 20, y + 268, "keep it as a local legend.", size=13.5, fill=DIM)
    # sending progress, under the buttons
    add(f'<g class="{sending_cls}">')
    text(bx + 330, WY + 262, "Sending to Knulli handheld", size=13, fill=DIM)
    rect(bx + 330, WY + 272, 180, 6, LINE2, rx=3)
    add(f'<rect class="{bar_cls}" x="{bx + 330}" y="{WY + 272}" width="180" height="6" rx="3" fill="{ACCENT}"/>')
    end()
    add(f'<g class="{done_cls}">')
    add(f'<circle cx="{bx + 336}" cy="{WY + 267}" r="4.5" fill="{GOOD}"/>')
    text(bx + 348, WY + 272, "On Knulli handheld", size=13.5, fill=GOOD, weight=650)
    end()
    # the menu
    add(f'<g class="{menu_cls}">')
    mx, my = bx, WY + 290
    rect(mx, my, 250, 92, PANEL2, rx=10, extra=f'stroke="{LINE2}" filter="url(#shadow)"')
    rect(mx + 6, my + 6, 238, 46, "rgba(242,166,90,.12)", rx=7)
    add(f'<circle cx="{mx + 22}" cy="{my + 22}" r="4" fill="{GOOD}"/>')
    text(mx + 34, my + 26, "Knulli handheld", size=14, weight=650)
    text(mx + 34, my + 43, "online  ·  roms/gb", size=12, fill=FAINT)
    text(mx + 18, my + 76, "Add a device…", size=13.5, fill=DIM)
    end()
    return (bx + 85, WY + 267), (mx + 120, my + 30)


def toast(cls):
    x, y, w = MR - 340, WY + WH - 78, 340
    add(f'<g class="{cls}">')
    rect(x, y, w, 60, PANEL2, rx=10, extra=f'stroke="{LINE2}" filter="url(#shadow)"')
    add(f'<circle cx="{x + 22}" cy="{y + 23}" r="4.5" fill="{GOOD}"/>')
    text(x + 36, y + 28, "Comet Garden is on Knulli handheld", size=13.5, weight=650)
    text(x + 36, y + 47, "and its games list was reloaded", size=12, fill=FAINT)
    end()


def cursor(path, clicks):
    frames = [(t, f"transform: translate({x}px, {y}px)") for t, x, y in path]
    move = anim(frames, base="opacity: 0;", timing="ease-in-out",
                extra="")
    add(f'<g class="{move}">')
    add('<path d="M0 0v19l5-4.6 3.4 7.6 3.3-1.5-3.3-7.4h6.6z" fill="#fff" stroke="#111" '
        'stroke-width="1.3" stroke-linejoin="round"/>')
    end()
    css.append(f".{move} {{ animation-name: {move}, {move}v; }}")
    css.append(f"@keyframes {move}v {{ from, to {{ opacity: 1; }} }}")
    for t, x, y in clicks:
        ring = anim([(0, "opacity: 0; transform: scale(.3)"), (t, "opacity: 0; transform: scale(.3)"),
                     (t + .05, "opacity: .9; transform: scale(.4)"), (t + .5, "opacity: 0; transform: scale(1.6)"),
                     (T, "opacity: 0; transform: scale(1.6)")], base="opacity: 0;",
                    extra="transform-box: fill-box; transform-origin: center;")
        add(f'<circle class="{ring}" cx="{x}" cy="{y}" r="16" fill="none" stroke="{ACCENT}" stroke-width="2.5"/>')


def build() -> str:
    # timeline, in seconds
    s1 = shown([(0, 4.5), (17.7, T)], still=False)
    s2 = shown([(4.8, 10.6)], still=True)
    s3 = shown([(10.9, 17.3)])
    reveal = anim([(0, "transform: scaleY(0)"), (5.3, "transform: scaleY(0)"), (8.3, "transform: scaleY(1)"),
                   (T, "transform: scaleY(1)")], base="", extra="transform-box: fill-box; transform-origin: top;")
    rows = [anim([(0, "opacity: 0"), (5.4 + i * .25, "opacity: 0"), (5.7 + i * .25, "opacity: 1"),
                  (T, "opacity: 1")], base="opacity: 1;") for i in range(6)]
    typed = shown([(9.7, 10.75)], fade=.05)
    placeholder = anim([(0, "opacity: 1"), (9.6, "opacity: 1"), (9.65, "opacity: 0"), (10.75, "opacity: 0"),
                        (10.8, "opacity: 1"), (T, "opacity: 1")], base="opacity: 1;")
    css.append(f"@keyframes typekf {{ {' '.join(f'{pct(9.7 + i * .1)} {{ transform: scaleX({i / 5:.2f}) }}' for i in range(6))} "
               f"0% {{ transform: scaleX(0) }} 100% {{ transform: scaleX(1) }} }}")
    css.append(f".typing {{ animation: typekf {T}s steps(1, end) infinite; transform-box: fill-box; transform-origin: left; }}")
    result = shown([(10.1, 10.75)], fade=.1)
    menu = shown([(12.15, 12.95)], fade=.1)
    sending = shown([(13.0, 15.2)], fade=.1)
    bar = anim([(0, "transform: scaleX(0)"), (13.05, "transform: scaleX(0)"), (15.1, "transform: scaleX(1)"),
                (T, "transform: scaleX(1)")], extra="transform-box: fill-box; transform-origin: left;")
    done = shown([(15.3, T)], fade=.2)
    nodev = anim([(0, "opacity: 1"), (15.2, "opacity: 1"), (15.4, "opacity: 0"), (T, "opacity: 0")],
                 base="opacity: 1;")
    ondev = shown([(15.4, T)], fade=.2)
    note = shown([(15.4, 17.2)], fade=.25)

    add(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" width="{W}" height="{H}" '
        f'role="img" aria-label="Liner Notes: game history, screenshots and a send to a Knulli handheld">')
    add("<defs>"
        f'<linearGradient id="heroglow" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#141a28"/>'
        f'<stop offset=".6" stop-color="#101622"/><stop offset="1" stop-color="#2a1d12"/></linearGradient>'
        f'<linearGradient id="tennistone" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#0c2418"/>'
        f'<stop offset="1" stop-color="#101a1f"/></linearGradient>'
        f'<linearGradient id="gbtone" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="#1c3311"/>'
        f'<stop offset="1" stop-color="#141c18"/></linearGradient>'
        f'<linearGradient id="fadeout" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{BG}" stop-opacity="0"/>'
        f'<stop offset="1" stop-color="{BG}"/></linearGradient>'
        f'<linearGradient id="moth" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#2b1d3d"/>'
        f'<stop offset="1" stop-color="#55304a"/></linearGradient>'
        '<radialGradient id="glass" cx=".35" cy=".3" r=".9"><stop offset="0" stop-color="#fff" stop-opacity=".09"/>'
        '<stop offset=".5" stop-color="#fff" stop-opacity="0"/><stop offset="1" stop-color="#000" stop-opacity=".35"/></radialGradient>'
        '<filter id="phosphor" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="1.6" result="b"/>'
        '<feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge></filter>'
        '<filter id="shadow" x="-20%" y="-20%" width="140%" height="160%"><feDropShadow dx="0" dy="8" stdDeviation="10" '
        'flood-color="#000" flood-opacity=".5"/></filter>'
        f'<clipPath id="typing"><rect class="typing" x="{MX + 38}" y="{WY + 56}" width="60" height="28"/></clipPath>'
        "</defs>")
    add(f'<rect width="{W}" height="{H}" fill="#07080b"/>')
    chrome()
    add(f'<clipPath id="main"><rect x="{WX + RAIL + 1}" y="{WY + 37}" width="{WW - RAIL - 1}" height="{WH - 37}" rx="0"/></clipPath>')
    add('<g clip-path="url(#main)">')
    group(s1)
    tennis_card = scene_discover()
    end()
    group(s2)
    scene_tennis(reveal, rows)
    end()
    group(s3)
    send_at, item_at = scene_comet(menu, bar, sending, done, nodev, ondev)
    end()
    end()
    search_box(typed, placeholder)
    add(f'<g class="{result}">')
    rect(MX, WY + 94, 420, 50, PANEL2, rx=10, extra=f'stroke="{LINE2}" filter="url(#shadow)"')
    rect(MX + 8, WY + 101, 36, 36, GB[2], rx=4)
    text(MX + 56, WY + 116, "Comet Garden", size=14, weight=650)
    text(MX + 56, WY + 134, "Game Boy  ·  2019", size=12, fill=FAINT)
    end()
    toast(note)

    tx, ty = tennis_card
    search = (MX + 120, WY + 70)
    hit = (MX + 120, WY + 118)
    cursor(
        [(0, 760, 640), (1.2, 760, 640), (3.4, tx, ty), (4.7, tx, ty), (7.0, MX + 300, WY + 420),
         (8.8, MX + 320, WY + 300), (9.5, *search), (10.2, *search), (10.4, *hit), (10.9, *hit),
         (11.9, *send_at), (12.3, *send_at), (12.6, *item_at), (13.2, *item_at), (14.6, MX + 640, WY + 430),
         (17.0, MX + 640, WY + 430), (T, 760, 640)],
        [(4.0, tx, ty), (9.55, *search), (10.5, *hit), (12.05, *send_at), (12.8, *item_at)],
    )
    add("<style>" + "\n".join(css) + "\n@media (prefers-reduced-motion: reduce) { "
        "* { animation: none !important; } }</style>")
    add("</svg>")
    return "\n".join(out)


if __name__ == "__main__":
    dest = Path(__file__).with_name("hero.svg")
    dest.write_text(build() + "\n")
    print(f"wrote {dest} ({dest.stat().st_size // 1024} KiB)")
