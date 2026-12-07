"""Generate JetOS README art as SVG: an original, anime-styled energy blade over a starfield, plus a wordmark.
No Star Wars marks, characters or canonical saber designs: the hilt, crystal and letterforms are drawn here.

Usage: python3 assets/make_art.py [OUT_DIR] [COLOR]
Writes jetos-banner.svg (the README header) and jetos-emblem.svg (a square icon), amber by default (picked
2026-12-07). The other colors in COLORS are the ones the owner chose between.
"""
import math
import os
import random
import sys

OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.dirname(os.path.abspath(__file__))
COLOR = sys.argv[2] if len(sys.argv) > 2 else "amber"
os.makedirs(OUT, exist_ok=True)
INK = "#0a0a18"  # anime outline

COLORS = {
    "amber": {"glow": "#ff9d1e", "mid": "#ffc04d", "crystal": "#ffb22e", "accent": "#ff5d8f"},
    "teal": {"glow": "#18e0d0", "mid": "#7dfff2", "crystal": "#2ff5e2", "accent": "#b58cff"},
    "violet": {"glow": "#b45cff", "mid": "#dcb2ff", "crystal": "#c47bff", "accent": "#43e6ff"},
}

# Letterforms: angular, built from thick strokes on a 60 x 80 cell (y down). Each letter: (advance, [polylines]).
# A closed shape repeats its first point.
LETTERS = {
    "J": (60, [[(16, 0), (58, 0)], [(46, 0), (46, 64), (32, 80), (12, 80), (0, 66)]]),
    "e": (58, [[(4, 54), (52, 54), (52, 36), (40, 24), (14, 24), (2, 36), (2, 68), (14, 80), (50, 80)]]),
    "t": (46, [[(18, 4), (18, 68), (30, 80), (44, 80)], [(2, 28), (42, 28)]]),
    "O": (66, [[(14, 0), (50, 0), (64, 14), (64, 66), (50, 80), (14, 80), (0, 66), (0, 14), (14, 0)]]),
    "S": (62, [[(58, 0), (14, 0), (2, 12), (2, 28), (14, 40), (48, 40), (60, 52), (60, 68), (48, 80), (0, 80)]]),
}


def letters_path(word, x0, y0, scale, gap=18):
    parts, x = [], x0
    for ch in word:
        adv, lines = LETTERS[ch]
        for line in lines:
            pts = " ".join(f"{x + px * scale:.1f},{y0 + py * scale:.1f}" for px, py in line)
            parts.append(f"M{pts.replace(' ', ' L')}")
        x += (adv + gap) * scale
    return " ".join(parts), x - gap * scale


def sparkle(cx, cy, r, color="#ffffff", opacity=1.0):
    """A four-point anime sparkle."""
    k = r * 0.18
    d = (f"M{cx},{cy - r} Q{cx + k},{cy - k} {cx + r},{cy} Q{cx + k},{cy + k} {cx},{cy + r} "
         f"Q{cx - k},{cy + k} {cx - r},{cy} Q{cx - k},{cy - k} {cx},{cy - r} Z")
    return f'<path d="{d}" fill="{color}" opacity="{opacity}"/>'


def defs(c):
    return f"""
  <defs>
    <linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#060918"/><stop offset="0.55" stop-color="#14103a"/>
      <stop offset="1" stop-color="#2b0f4a"/>
    </linearGradient>
    <radialGradient id="nebA"><stop offset="0" stop-color="{c['accent']}" stop-opacity="0.55"/>
      <stop offset="1" stop-color="{c['accent']}" stop-opacity="0"/></radialGradient>
    <radialGradient id="nebB"><stop offset="0" stop-color="{c['glow']}" stop-opacity="0.35"/>
      <stop offset="1" stop-color="{c['glow']}" stop-opacity="0"/></radialGradient>
    <linearGradient id="metal" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#eef1fa"/><stop offset="0.5" stop-color="#c3c9dc"/>
      <stop offset="0.5" stop-color="#8d94ad"/><stop offset="1" stop-color="#6b7290"/>
    </linearGradient>
    <linearGradient id="grip" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#3a3f58"/><stop offset="0.5" stop-color="#262a3e"/>
      <stop offset="0.5" stop-color="#171a29"/><stop offset="1" stop-color="#11131f"/>
    </linearGradient>
    <linearGradient id="word" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0" stop-color="#ffffff"/><stop offset="1" stop-color="{c['mid']}"/>
    </linearGradient>
    <filter id="soft" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="16"/></filter>
    <filter id="glow" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="5"/></filter>
    <filter id="haze" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="40"/></filter>
  </defs>"""


def starfield(rng, w, h, n):
    out = []
    for _ in range(n):
        x, y = rng.uniform(0, w), rng.uniform(0, h)
        r = rng.choice([0.6, 0.8, 1.0, 1.2, 1.6])
        out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="#ffffff" opacity="{rng.uniform(0.35, 1):.2f}"/>')
    return "\n    ".join(out)


def speed_lines(rng, cx, cy, n, reach, color="#ffffff"):
    """Anime focus lines: thin wedges radiating from (cx, cy)."""
    out = []
    for _ in range(n):
        a = rng.uniform(0, 2 * math.pi)
        width = rng.uniform(0.004, 0.018)
        r0 = rng.uniform(90, 170)
        p0 = (cx + r0 * math.cos(a), cy + r0 * math.sin(a))
        p1 = (cx + reach * math.cos(a - width), cy + reach * math.sin(a - width))
        p2 = (cx + reach * math.cos(a + width), cy + reach * math.sin(a + width))
        out.append(f'<polygon points="{p0[0]:.1f},{p0[1]:.1f} {p1[0]:.1f},{p1[1]:.1f} {p2[0]:.1f},{p2[1]:.1f}" '
                   f'fill="{color}" opacity="{rng.uniform(0.04, 0.13):.2f}"/>')
    return "\n    ".join(out)


def saber(c, length):
    """A horizontal saber in local coordinates: hilt from x=0 to 150, blade to `length`. Cel-shaded hilt."""
    ridges = "".join(f'<rect x="{x}" y="-13" width="4" height="26" fill="#5c6280"/>' for x in range(26, 90, 9))
    blade_end = length
    return f"""
    <rect x="140" y="-34" width="{blade_end - 140 + 20}" height="68" rx="34" fill="{c['glow']}" opacity="0.55"
          filter="url(#soft)"/>
    <rect x="146" y="-18" width="{blade_end - 146 + 6}" height="36" rx="18" fill="{c['glow']}" opacity="0.95"
          filter="url(#glow)"/>
    <rect x="150" y="-11" width="{blade_end - 150}" height="22" rx="11" fill="{c['mid']}"/>
    <rect x="150" y="-6.5" width="{blade_end - 154}" height="13" rx="6.5" fill="#ffffff"/>
    <rect x="172" y="-4" width="{blade_end - 210}" height="2" fill="#ffffff" opacity="0.95"/>
    <g stroke="{INK}" stroke-width="3" stroke-linejoin="round">
      <rect x="0" y="-17" width="20" height="34" rx="5" fill="url(#metal)"/>
      <rect x="18" y="-13" width="76" height="26" fill="url(#grip)"/>
      <path d="M94,-16 L120,-16 L120,16 L94,16 Z" fill="url(#metal)"/>
      <path d="M120,-14 L138,-21 L152,-21 L152,21 L138,21 L120,14 Z" fill="url(#metal)"/>
      <rect x="58" y="-21" width="16" height="8" rx="2" fill="{c['accent']}"/>
    </g>
    <g>{ridges}</g>
    <path d="M100,0 L107,-9 L114,0 L107,9 Z" fill="{c['crystal']}" stroke="{INK}" stroke-width="2"/>
    <path d="M102,0 L107,-6 L109,-1 Z" fill="#ffffff" opacity="0.9"/>
    <circle cx="107" cy="0" r="14" fill="{c['crystal']}" opacity="0.35" filter="url(#glow)"/>
    <line x1="22" y1="-9" x2="148" y2="-9" stroke="#ffffff" stroke-width="2" opacity="0.35"/>
    {sparkle(156, 0, 26)}
    {sparkle(156, 0, 12, c['mid'])}"""


def banner(name, c):
    w, h = 1280, 400
    rng = random.Random(42)
    word_d, word_end = letters_path("JetOS", 0, 0, 1.45)
    word_w = word_end
    wx, wy = 1210 - word_w, 118
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}" role="img"
     aria-label="JetOS">
  <title>JetOS</title>{defs(c)}
  <clipPath id="frame"><rect width="{w}" height="{h}" rx="28"/></clipPath>
  <g clip-path="url(#frame)">
    <rect width="{w}" height="{h}" fill="url(#bg)"/>
    <ellipse cx="300" cy="120" rx="320" ry="160" fill="url(#nebA)" filter="url(#haze)"/>
    <ellipse cx="980" cy="330" rx="380" ry="150" fill="url(#nebB)" filter="url(#haze)"/>
    {speed_lines(rng, 330, 230, 70, 1500)}
    {starfield(rng, w, h, 150)}
    {sparkle(1150, 58, 9, opacity=0.9)}{sparkle(640, 352, 7, opacity=0.8)}{sparkle(820, 40, 6, opacity=0.7)}
    {sparkle(60, 60, 8, opacity=0.85)}{sparkle(1240, 300, 6, opacity=0.6)}
    <g transform="translate(96,350) rotate(-27) scale(1.2)">{saber(c, 520)}
    </g>
    <g transform="translate({wx:.1f},{wy}) skewX(-11)">
      <path d="{word_d}" transform="translate(7,8)" fill="none" stroke="#2a0d3f" stroke-width="22"
            stroke-linejoin="miter" stroke-linecap="square"/>
      <path d="{word_d}" fill="none" stroke="{c['glow']}" stroke-width="24" stroke-linejoin="miter"
            stroke-linecap="square" opacity="0.55" filter="url(#glow)"/>
      <path d="{word_d}" fill="none" stroke="{INK}" stroke-width="22" stroke-linejoin="miter" stroke-linecap="square"/>
      <path d="{word_d}" fill="none" stroke="url(#word)" stroke-width="15" stroke-linejoin="miter"
            stroke-linecap="square"/>
    </g>
    <text x="1210" y="300" text-anchor="end" fill="#c9cdff" opacity="0.85" letter-spacing="5"
          font-family="Avenir Next, Futura, Helvetica Neue, Arial, sans-serif" font-size="19" font-weight="600"
          >A CLAUDE CODE HARNESS · BUILT DETERMINISTIC FIRST</text>
    <line x1="{1210 - 560}" y1="316" x2="1210" y2="316" stroke="{c['glow']}" stroke-width="2" opacity="0.6"/>
  </g>
</svg>
"""
    open(os.path.join(OUT, "jetos-banner.svg"), "w", encoding="utf-8").write(svg)


def emblem(name, c):
    s = 512
    rng = random.Random(7)
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {s} {s}" width="{s}" height="{s}" role="img"
     aria-label="JetOS">
  <title>JetOS</title>{defs(c)}
  <clipPath id="disc"><circle cx="256" cy="256" r="236"/></clipPath>
  <circle cx="256" cy="256" r="246" fill="{INK}"/>
  <g clip-path="url(#disc)">
    <rect width="{s}" height="{s}" fill="url(#bg)"/>
    <ellipse cx="190" cy="170" rx="200" ry="140" fill="url(#nebA)" filter="url(#haze)"/>
    <ellipse cx="330" cy="360" rx="220" ry="140" fill="url(#nebB)" filter="url(#haze)"/>
    {speed_lines(rng, 256, 256, 60, 600)}
    {starfield(rng, s, s, 90)}
    {sparkle(120, 110, 8, opacity=0.9)}{sparkle(400, 140, 6, opacity=0.8)}{sparkle(380, 420, 7, opacity=0.7)}
    <g transform="translate(122,398) rotate(-45)">{saber(c, 400)}
    </g>
  </g>
  <circle cx="256" cy="256" r="236" fill="none" stroke="{c['glow']}" stroke-width="5" opacity="0.9"/>
  <circle cx="256" cy="256" r="246" fill="none" stroke="{INK}" stroke-width="8"/>
</svg>
"""
    open(os.path.join(OUT, "jetos-emblem.svg"), "w", encoding="utf-8").write(svg)


banner(COLOR, COLORS[COLOR])
emblem(COLOR, COLORS[COLOR])
print("wrote jetos-banner.svg and jetos-emblem.svg in", OUT)
