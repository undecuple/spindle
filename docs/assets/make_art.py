#!/usr/bin/env python3
"""Generate Spindle's banner and social-preview art as SVG (standard library only; deterministic).

    python3 docs/assets/make_art.py docs/assets
    rsvg-convert docs/assets/banner.svg -o docs/assets/banner.png
    rsvg-convert docs/assets/social-preview.svg -o docs/assets/social-preview.png

The motif is original and abstract: a grooved disc on a spindle, with a low-poly mesh unwinding from its rim.
"""
import math
import os
import random
import sys

BG_TOP, BG_BOTTOM = "#0a0f1c", "#151d33"
TEAL, AMBER, ROSE = "#46d3c8", "#f2a93b", "#e8607a"
INK, MUTED = "#eef2fa", "#9aa6c0"
FONT = "Inter, 'Helvetica Neue', 'DejaVu Sans', Arial, sans-serif"


def disc(cx, cy, r):
    out = [f'<g>',
           f'<circle cx="{cx}" cy="{cy}" r="{r * 1.18:.1f}" fill="url(#glow)"/>',
           f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="url(#discfill)" stroke="url(#rim)" stroke-width="3"/>']
    rng = random.Random(7)
    k = r * 0.34
    while k < r * 0.96:
        opacity = 0.10 + 0.22 * rng.random()
        out.append(f'<circle cx="{cx}" cy="{cy}" r="{k:.1f}" fill="none" stroke="{INK}" '
                   f'stroke-opacity="{opacity:.2f}" stroke-width="{0.6 + rng.random():.2f}"/>')
        k += 2.2 + 3.5 * rng.random()
    # A sweep of light across the grooves.
    out.append(f'<path d="M{cx},{cy} L{cx + r * math.cos(-0.9):.1f},{cy + r * math.sin(-0.9):.1f} '
               f'A{r},{r} 0 0 1 {cx + r * math.cos(-0.35):.1f},{cy + r * math.sin(-0.35):.1f} Z" '
               f'fill="url(#sweep)" opacity="0.55"/>')
    out.append(f'<circle cx="{cx}" cy="{cy}" r="{r * 0.3:.1f}" fill="{BG_TOP}" stroke="{TEAL}" stroke-opacity="0.6" stroke-width="2"/>')
    out.append(f'<circle cx="{cx}" cy="{cy}" r="{r * 0.09:.1f}" fill="{AMBER}"/>')
    # The spindle: a vertical axis through the hub.
    out.append(f'<rect x="{cx - 2}" y="{cy - r * 1.3:.1f}" width="4" height="{r * 2.6:.1f}" rx="2" fill="url(#axis)"/>')
    out.append('</g>')
    return "\n".join(out)


def ribbon(cx, cy, r, length, rows, seed=3, height=1.0):
    """Triangles leaving the disc rim and assembling into a mesh band to the right."""
    rng = random.Random(seed)
    cols = 16
    points = []
    for i in range(cols + 1):
        t = i / cols
        row = []
        for j in range(rows + 1):
            s = (j / rows - 0.5) * height
            angle = -0.55 + 0.9 * (j / rows)
            start = (cx + r * math.cos(angle), cy + r * math.sin(angle))
            end = (cx + r + length * (0.25 + 0.75 * t), cy + s * r * 1.6 * (0.55 + 0.45 * t) + r * 0.12 * math.sin(t * 5))
            ease = t * t * (3 - 2 * t)
            jitter = (1 - t) * 10
            x = start[0] + (end[0] - start[0]) * ease + rng.uniform(-jitter, jitter)
            y = start[1] + (end[1] - start[1]) * ease + rng.uniform(-jitter, jitter)
            row.append((x, y))
        points.append(row)
    out = ["<g>"]
    for i in range(cols):
        t = i / cols
        for j in range(rows):
            a, b, c, d = points[i][j], points[i + 1][j], points[i + 1][j + 1], points[i][j + 1]
            for tri in ((a, b, c), (a, c, d)):
                shade = rng.random()
                colour = TEAL if shade < 0.55 else (AMBER if shade < 0.85 else ROSE)
                fill = 0.04 + 0.5 * t * t * rng.random()
                path = " ".join(f"{x:.1f},{y:.1f}" for x, y in tri)
                out.append(f'<polygon points="{path}" fill="{colour}" fill-opacity="{fill:.2f}" '
                           f'stroke="{INK}" stroke-opacity="{0.10 + 0.35 * t:.2f}" stroke-width="0.8"/>')
    out.append("</g>")
    return "\n".join(out)


def defs():
    return f"""<defs>
<linearGradient id="bg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{BG_TOP}"/><stop offset="1" stop-color="{BG_BOTTOM}"/></linearGradient>
<radialGradient id="glow"><stop offset="0.55" stop-color="{TEAL}" stop-opacity="0.18"/><stop offset="1" stop-color="{TEAL}" stop-opacity="0"/></radialGradient>
<radialGradient id="discfill"><stop offset="0.3" stop-color="#1b2540"/><stop offset="1" stop-color="#0e1426"/></radialGradient>
<linearGradient id="rim" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{TEAL}"/><stop offset="1" stop-color="{AMBER}"/></linearGradient>
<linearGradient id="sweep" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="{INK}" stop-opacity="0"/><stop offset="1" stop-color="{INK}" stop-opacity="0.35"/></linearGradient>
<linearGradient id="axis" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{AMBER}" stop-opacity="0"/><stop offset="0.5" stop-color="{AMBER}"/><stop offset="1" stop-color="{AMBER}" stop-opacity="0"/></linearGradient>
<linearGradient id="word" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="{INK}"/><stop offset="1" stop-color="#cfe9ff"/></linearGradient>
</defs>"""


def svg(width, height, body):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" viewBox="0 0 {width} {height}">\n'
            f'{defs()}\n<rect width="{width}" height="{height}" fill="url(#bg)"/>\n{body}\n</svg>\n')


def banner():
    w, h = 1280, 320
    cx, cy, r = 160, 160, 106
    text = (f'<text x="500" y="158" font-family="{FONT}" font-size="100" font-weight="700" fill="url(#word)" '
            f'letter-spacing="-2">Spindle</text>'
            f'<text x="504" y="208" font-family="{FONT}" font-size="22" fill="{MUTED}">'
            f'Your own game data in. Editable scenes and Godot-ready glTF out.</text>'
            f'<rect x="504" y="232" width="72" height="4" rx="2" fill="{AMBER}"/>')
    return svg(w, h, ribbon(cx, cy, r, 150, 6, height=0.9) + disc(cx, cy, r) + text)


def social():
    w, h = 1280, 640
    cx, cy, r = 250, 320, 170
    text = (f'<text x="660" y="300" font-family="{FONT}" font-size="128" font-weight="700" fill="url(#word)" '
            f'letter-spacing="-3">Spindle</text>'
            f'<text x="666" y="362" font-family="{FONT}" font-size="30" fill="{MUTED}">Read your own console game data.</text>'
            f'<text x="666" y="404" font-family="{FONT}" font-size="30" fill="{MUTED}">Edit it in Blender. Export it for Godot.</text>'
            f'<rect x="666" y="440" width="96" height="5" rx="2.5" fill="{AMBER}"/>')
    return svg(w, h, ribbon(cx, cy, r, 175, 8, seed=11, height=0.85) + disc(cx, cy, r) + text)


if __name__ == "__main__":
    out = sys.argv[1] if len(sys.argv) > 1 else "."
    os.makedirs(out, exist_ok=True)
    for name, make in (("banner.svg", banner), ("social-preview.svg", social)):
        with open(os.path.join(out, name), "w", encoding="utf-8") as stream:
            stream.write(make())
        print(os.path.join(out, name))
