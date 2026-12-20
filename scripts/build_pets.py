"""Render the companion set: one layered, 3D-shaded SVG per species in content/pets.yaml -> app/static/pets/<id>.svg.

Look: chibi proportions (big head, small body), soft volumetric shading (highlight + core shadow + rim light),
glossy eyes with two specular points, blurred contact shadow. Each species is a combination of feature modules
(ears, muzzle/beak, markings, tail, extras) over the same rig, so every pet shares the same animated layers:
  .p-shadow .p-body .p-tail .p-head .p-eyes .p-eyes-closed .p-mouth-neutral .p-mouth-smile .p-mouth-worry .p-cheek
A new species is a pets.yaml entry (choosing modules and colours), then `make pets`. No code change.
"""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent


def shade(hex_: str, f: float) -> str:
    h = hex_.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    if f < 0:
        r, g, b = (int(c * (1 + f)) for c in (r, g, b))
    else:
        r, g, b = (int(c + (255 - c) * f) for c in (r, g, b))
    return f"#{r:02x}{g:02x}{b:02x}"


def defs(i: str, c: dict) -> str:
    body, belly = c["body"], c["belly"]
    return f"""<defs>
<radialGradient id="{i}-vol" cx="35%" cy="28%" r="80%"><stop offset="0" stop-color="{shade(body, .45)}"/><stop offset=".55" stop-color="{body}"/><stop offset="1" stop-color="{shade(body, -.32)}"/></radialGradient>
<radialGradient id="{i}-bel" cx="45%" cy="30%" r="75%"><stop offset="0" stop-color="{shade(belly, .5)}"/><stop offset=".7" stop-color="{belly}"/><stop offset="1" stop-color="{shade(belly, -.15)}"/></radialGradient>
<radialGradient id="{i}-acc" cx="40%" cy="30%" r="80%"><stop offset="0" stop-color="{shade(c['accent'], .35)}"/><stop offset="1" stop-color="{shade(c['accent'], -.2)}"/></radialGradient>
<radialGradient id="{i}-dk" cx="40%" cy="30%" r="80%"><stop offset="0" stop-color="{shade(c['dark'], .25)}"/><stop offset="1" stop-color="{c['dark']}"/></radialGradient>
<radialGradient id="{i}-eye" cx="40%" cy="35%" r="70%"><stop offset="0" stop-color="{shade(c['eye'], .35)}"/><stop offset=".6" stop-color="{c['eye']}"/><stop offset="1" stop-color="#120d0b"/></radialGradient>
<linearGradient id="{i}-rim" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="#fff" stop-opacity=".55"/><stop offset=".4" stop-color="#fff" stop-opacity="0"/></linearGradient>
<filter id="{i}-blur" x="-50%" y="-50%" width="200%" height="200%"><feGaussianBlur stdDeviation="3"/></filter>
<filter id="{i}-soft" x="-20%" y="-20%" width="140%" height="140%"><feGaussianBlur stdDeviation="1.2"/></filter>
</defs>"""


# ------------------------------------------------------------------ ears ---
def ears(kind: str, i: str, c: dict) -> str:
    v, a, d = f"url(#{i}-vol)", f"url(#{i}-acc)", f"url(#{i}-dk)"
    if kind == "cat":
        return (f'<path d="M40 58 L44 18 Q46 14 50 17 L74 40 Z" fill="{v}"/><path d="M120 58 L116 18 Q114 14 110 17 L86 40 Z" fill="{v}"/>'
                f'<path d="M47 48 L48 26 L64 41 Z" fill="{a}"/><path d="M113 48 L112 26 L96 41 Z" fill="{a}"/>')
    if kind == "fox":
        return (f'<path d="M36 62 L38 10 Q40 6 45 9 L76 40 Z" fill="{v}"/><path d="M124 62 L122 10 Q120 6 115 9 L84 40 Z" fill="{v}"/>'
                f'<path d="M38 22 L40 10 L50 18 Z" fill="{d}"/><path d="M122 22 L120 10 L110 18 Z" fill="{d}"/>'
                f'<path d="M45 50 L46 24 L66 42 Z" fill="{c["belly"]}"/><path d="M115 50 L114 24 L94 42 Z" fill="{c["belly"]}"/>')
    if kind == "flop":
        return (f'<path d="M44 44 Q22 40 20 70 Q20 96 34 98 Q44 96 46 70 Z" fill="{d}"/>'
                f'<path d="M116 44 Q138 40 140 70 Q140 96 126 98 Q116 96 114 70 Z" fill="{d}"/>')
    if kind == "long":
        return (f'<ellipse cx="60" cy="22" rx="11" ry="32" transform="rotate(-10 60 22)" fill="{v}"/><ellipse cx="100" cy="22" rx="11" ry="32" transform="rotate(10 100 22)" fill="{v}"/>'
                f'<ellipse cx="60" cy="24" rx="5.5" ry="24" transform="rotate(-10 60 24)" fill="{a}"/><ellipse cx="100" cy="24" rx="5.5" ry="24" transform="rotate(10 100 24)" fill="{a}"/>')
    if kind == "round":
        return (f'<circle cx="44" cy="38" r="15" fill="{v}"/><circle cx="116" cy="38" r="15" fill="{v}"/>'
                f'<circle cx="45" cy="39" r="8" fill="{a}"/><circle cx="115" cy="39" r="8" fill="{a}"/>')
    if kind == "round_dark":
        return f'<circle cx="44" cy="38" r="15" fill="{d}"/><circle cx="116" cy="38" r="15" fill="{d}"/>'
    if kind == "big_round":
        return (f'<circle cx="36" cy="44" r="22" fill="{v}"/><circle cx="124" cy="44" r="22" fill="{v}"/>'
                f'<circle cx="38" cy="46" r="13" fill="{a}"/><circle cx="122" cy="46" r="13" fill="{a}"/>')
    if kind == "fluffy":
        return (f'<circle cx="34" cy="48" r="22" fill="{v}"/><circle cx="126" cy="48" r="22" fill="{v}"/>'
                f'<circle cx="36" cy="50" r="13" fill="{c["belly"]}"/><circle cx="124" cy="50" r="13" fill="{c["belly"]}"/>')
    if kind == "small_round":
        return (f'<circle cx="50" cy="36" r="10" fill="{v}"/><circle cx="110" cy="36" r="10" fill="{v}"/>'
                f'<circle cx="50" cy="37" r="5" fill="{a}"/><circle cx="110" cy="37" r="5" fill="{a}"/>')
    if kind == "pig":
        return (f'<path d="M42 46 L46 20 L70 38 Z" fill="{v}"/><path d="M118 46 L114 20 L90 38 Z" fill="{v}"/>'
                f'<path d="M48 40 L50 26 L64 37 Z" fill="{a}"/><path d="M112 40 L110 26 L96 37 Z" fill="{a}"/>')
    if kind == "cow":
        return (f'<ellipse cx="30" cy="56" rx="16" ry="8" transform="rotate(-20 30 56)" fill="{v}"/><ellipse cx="130" cy="56" rx="16" ry="8" transform="rotate(20 130 56)" fill="{v}"/>'
                f'<path d="M54 34 Q48 18 56 14" stroke="#efe6d2" stroke-width="7" stroke-linecap="round" fill="none"/><path d="M106 34 Q112 18 104 14" stroke="#efe6d2" stroke-width="7" stroke-linecap="round" fill="none"/>')
    if kind == "deer":
        return (f'<path d="M58 34 L50 8 M52 16 L42 10 M54 22 L46 22" stroke="#9b6b42" stroke-width="5" stroke-linecap="round" fill="none"/>'
                f'<path d="M102 34 L110 8 M108 16 L118 10 M106 22 L114 22" stroke="#9b6b42" stroke-width="5" stroke-linecap="round" fill="none"/>'
                f'<ellipse cx="30" cy="54" rx="15" ry="8" transform="rotate(-25 30 54)" fill="{v}"/><ellipse cx="130" cy="54" rx="15" ry="8" transform="rotate(25 130 54)" fill="{v}"/>')
    if kind == "unicorn":
        return (f'<path d="M46 46 L48 20 L68 38 Z" fill="{v}"/><path d="M114 46 L112 20 L92 38 Z" fill="{v}"/>'
                f'<path d="M80 2 L72 34 L88 34 Z" fill="#ffd56b"/><path d="M75 22 L85 18 M74 28 L86 24" stroke="#e9b23c" stroke-width="2"/>'
                f'<path d="M44 40 Q60 10 92 28 Q74 22 60 40 Z" fill="{c["accent"]}"/>')
    if kind == "dragon":
        return (f'<path d="M52 36 Q40 14 52 6 Q50 20 62 32 Z" fill="#ffe2a6"/><path d="M108 36 Q120 14 108 6 Q110 20 98 32 Z" fill="#ffe2a6"/>'
                f'<path d="M32 60 L18 50 L34 52 Z" fill="{c["accent"]}"/><path d="M128 60 L142 50 L126 52 Z" fill="{c["accent"]}"/>')
    if kind == "tuft":
        return (f'<path d="M40 50 L34 18 L62 38 Z" fill="{d}"/><path d="M120 50 L126 18 L98 38 Z" fill="{d}"/>')
    if kind == "gills":
        g = ""
        for side, sx in ((-1, 34), (1, 126)):
            for k, ang in enumerate((-30, 0, 30)):
                cy = 56 + k * 14
                g += f'<ellipse cx="{sx}" cy="{cy}" rx="15" ry="6" transform="rotate({ang * -side} {sx} {cy})" fill="{a}"/>'
        return g
    if kind == "crest":
        return f'<path d="M74 30 Q66 4 80 2 Q78 14 86 6 Q90 18 84 30 Z" fill="{a}"/>'
    if kind == "chick":
        return f'<path d="M78 28 Q72 12 80 10 Q82 18 86 12 Q90 22 82 30 Z" fill="{v}"/>'
    if kind == "frog":
        return (f'<circle cx="56" cy="36" r="18" fill="{v}"/><circle cx="104" cy="36" r="18" fill="{v}"/>')
    if kind == "elephant":
        return (f'<ellipse cx="28" cy="72" rx="26" ry="32" fill="{v}"/><ellipse cx="132" cy="72" rx="26" ry="32" fill="{v}"/>'
                f'<ellipse cx="30" cy="72" rx="16" ry="22" fill="{a}"/><ellipse cx="130" cy="72" rx="16" ry="22" fill="{a}"/>')
    if kind == "sheep":
        return (f'<ellipse cx="32" cy="62" rx="15" ry="8" transform="rotate(-20 32 62)" fill="{d}"/><ellipse cx="128" cy="62" rx="15" ry="8" transform="rotate(20 128 62)" fill="{d}"/>')
    if kind == "bot":
        return (f'<path d="M80 30V14" stroke="{c["dark"]}" stroke-width="4" stroke-linecap="round"/>'
                f'<circle class="p-antenna" cx="80" cy="11" r="7" fill="{a}"/><circle cx="78" cy="9" r="2.4" fill="#fff" opacity=".8"/>'
                f'<rect x="20" y="58" width="14" height="30" rx="6" fill="{a}"/><rect x="126" y="58" width="14" height="30" rx="6" fill="{a}"/>')
    if kind == "muse":
        return (star(80, 8, 9, "#fff3b0", "p-sparkle") + star(30, 34, 5, "#ffffff", "p-sparkle")
                + star(134, 44, 6, "#fff3b0", "p-sparkle") + star(140, 112, 4, "#ffffff", "p-sparkle")
                + '<circle cx="22" cy="96" r="3" fill="#fff" opacity=".7"/>')
    if kind == "lion":
        mane = "".join(f'<circle cx="{80 + 50 * __import__("math").cos(t / 12 * 6.283):.1f}" cy="{72 + 48 * __import__("math").sin(t / 12 * 6.283):.1f}" r="16" fill="url(#{i}-dk)"/>' for t in range(12))
        return mane + f'<circle cx="50" cy="36" r="10" fill="{v}"/><circle cx="110" cy="36" r="10" fill="{v}"/>'
    return ""


def head_shape(kind: str, i: str) -> str:
    v = f"url(#{i}-vol)"
    if kind == "wide":
        return f'<ellipse cx="80" cy="72" rx="50" ry="40" fill="{v}"/>'
    if kind == "wool":
        bumps = "".join(f'<circle cx="{x}" cy="{y}" r="14" fill="#fbf7ef"/>' for x, y in
                        ((46, 50), (62, 38), (80, 34), (98, 38), (114, 50), (124, 68), (36, 68)))
        return bumps + f'<ellipse cx="80" cy="76" rx="36" ry="34" fill="{v}"/>'
    if kind == "bot":
        return (f'<rect x="32" y="28" width="96" height="86" rx="30" fill="{v}"/>'
                f'<rect x="42" y="46" width="76" height="60" rx="22" fill="url(#{i}-dk)"/>'
                f'<rect x="46" y="49" width="40" height="10" rx="5" fill="#fff" opacity=".10"/>')
    if kind == "muse":
        return (f'<path d="M80 10C98 34 128 46 128 78C128 106 106 120 80 120C54 120 32 106 32 78C32 46 62 34 80 10Z" fill="url(#{i}-aur)"/>'
                f'<path d="M80 10C98 34 128 46 128 78C128 106 106 120 80 120C54 120 32 106 32 78C32 46 62 34 80 10Z" fill="url(#{i}-vol)" opacity=".38"/>')
    return f'<ellipse cx="80" cy="70" rx="46" ry="42" fill="{v}"/>'


def star(x: float, y: float, r: float, fill: str, cls: str = "") -> str:
    k = r * .28
    return (f'<path class="{cls}" d="M{x} {y - r}Q{x + k} {y - k} {x + r} {y}Q{x + k} {y + k} {x} {y + r}Q{x - k} {y + k} {x - r} {y}'
            f'Q{x - k} {y - k} {x} {y - r}Z" fill="{fill}"/>')


# --------------------------------------------------------------- markings ---
def markings(kind: str, i: str, c: dict) -> str:
    d, b = f"url(#{i}-dk)", f"url(#{i}-bel)"
    if kind == "panda":
        return (f'<ellipse cx="62" cy="74" rx="12" ry="14" transform="rotate(25 62 74)" fill="{d}"/>'
                f'<ellipse cx="98" cy="74" rx="12" ry="14" transform="rotate(-25 98 74)" fill="{d}"/>')
    if kind == "raccoon":
        return f'<path d="M40 70 Q60 58 80 72 Q100 58 120 70 Q112 86 98 84 Q86 80 80 84 Q74 80 62 84 Q48 86 40 70 Z" fill="{d}"/>'
    if kind == "tiger":
        return "".join(f'<path d="{p}" fill="{d}"/>' for p in (
            "M80 30 L76 46 L84 46 Z", "M66 33 L66 46 L72 44 Z", "M94 33 L94 46 L88 44 Z",
            "M36 66 L52 70 L36 74 Z", "M124 66 L108 70 L124 74 Z", "M38 82 L50 82 L38 88 Z", "M122 82 L110 82 L122 88 Z"))
    if kind == "fox_cheeks":
        return f'<path d="M34 76 Q56 70 80 96 Q104 70 126 76 Q118 104 80 110 Q42 104 34 76 Z" fill="{b}"/>'
    if kind == "penguin":
        return f'<path d="M44 74 Q50 46 80 58 Q110 46 116 74 Q116 106 80 110 Q44 106 44 74 Z" fill="{b}"/>'
    if kind == "owl":
        return (f'<circle cx="62" cy="72" r="17" fill="{b}"/><circle cx="98" cy="72" r="17" fill="{b}"/>')
    if kind == "tabby":
        st = shade(c["body"], -.28)
        return "".join(f'<path d="{d}" stroke="{st}" stroke-width="3.5" stroke-linecap="round" fill="none"/>' for d in
                       ("M80 32V44", "M68 35L71 45", "M92 35L89 45", "M36 74H46", "M36 82L45 80", "M124 74H114", "M124 82L115 80"))
    if kind == "calico":
        return (f'<path d="M48 40 Q64 30 70 46 Q58 54 46 50 Z" fill="#e29a4f"/><path d="M108 44 Q118 40 120 56 Q110 58 104 52 Z" fill="{d}"/>')
    if kind == "spots":
        return (f'<ellipse cx="104" cy="48" rx="10" ry="8" fill="{d}"/><ellipse cx="52" cy="92" rx="6" ry="5" fill="{d}"/>')
    if kind == "monkey":
        return f'<path d="M48 76 Q48 50 66 54 Q80 60 94 54 Q112 50 112 76 Q112 104 80 106 Q48 104 48 76 Z" fill="{b}"/>'
    if kind == "red_panda":
        return (f'<ellipse cx="80" cy="92" rx="22" ry="14" fill="{b}"/><ellipse cx="60" cy="58" rx="8" ry="5" fill="{b}"/>'
                f'<ellipse cx="100" cy="58" rx="8" ry="5" fill="{b}"/>'
                f'<path d="M56 80 Q62 96 60 104" stroke="{shade(c["body"], -.35)}" stroke-width="5" fill="none" stroke-linecap="round"/>'
                f'<path d="M104 80 Q98 96 100 104" stroke="{shade(c["body"], -.35)}" stroke-width="5" fill="none" stroke-linecap="round"/>')
    if kind == "sloth":
        return (f'<ellipse cx="80" cy="78" rx="34" ry="26" fill="{b}"/>'
                f'<ellipse cx="62" cy="74" rx="12" ry="8" transform="rotate(-20 62 74)" fill="{d}"/><ellipse cx="98" cy="74" rx="12" ry="8" transform="rotate(20 98 74)" fill="{d}"/>')
    if kind == "hedgehog":
        sp = "".join(f'<path d="M{80 + 52 * __import__("math").cos(a):.1f} {70 + 48 * __import__("math").sin(a):.1f} L{80 + 38 * __import__("math").cos(a - .18):.1f} {70 + 36 * __import__("math").sin(a - .18):.1f} L{80 + 38 * __import__("math").cos(a + .18):.1f} {70 + 36 * __import__("math").sin(a + .18):.1f} Z" fill="url(#{i}-dk)"/>'
                     for a in [3.3 + k * .32 for k in range(10)])
        return sp
    if kind == "turtle":
        return ""
    return ""


# ---------------------------------------------------------------- muzzles ---
def muzzle(kind: str, i: str, c: dict) -> str:
    b, a, d = f"url(#{i}-bel)", f"url(#{i}-acc)", c["dark"]
    if kind in ("cat", "small"):
        wh = "" if kind == "small" else ('<g stroke="#5a4a44" stroke-width="1.2" stroke-linecap="round" opacity=".55">'
                                          '<path d="M52 92 L30 88"/><path d="M52 96 L30 98"/><path d="M108 92 L130 88"/><path d="M108 96 L130 98"/></g>')
        return wh + f'<ellipse cx="80" cy="92" rx="14" ry="10" fill="{b}"/><path d="M75 86 Q80 83 85 86 Q82 91 80 91 Q78 91 75 86 Z" fill="{a}"/>'
    if kind == "dog":
        return f'<ellipse cx="80" cy="94" rx="20" ry="15" fill="{b}"/><ellipse cx="80" cy="86" rx="7.5" ry="5.5" fill="url(#{i}-dk)"/><ellipse cx="78" cy="84.5" rx="2.5" ry="1.4" fill="#fff" opacity=".6"/>'
    if kind == "bear":
        return f'<ellipse cx="80" cy="92" rx="17" ry="13" fill="{b}"/><ellipse cx="80" cy="86" rx="6" ry="4.5" fill="url(#{i}-dk)"/>'
    if kind == "koala":
        return f'<ellipse cx="80" cy="86" rx="10" ry="13" fill="url(#{i}-dk)"/><ellipse cx="77" cy="81" rx="3" ry="2" fill="#fff" opacity=".45"/>'
    if kind == "pig":
        return (f'<ellipse cx="80" cy="92" rx="14" ry="10" fill="{a}"/><ellipse cx="75" cy="92" rx="2.6" ry="3.6" fill="{shade(c["accent"], -.45)}"/>'
                f'<ellipse cx="85" cy="92" rx="2.6" ry="3.6" fill="{shade(c["accent"], -.45)}"/>')
    if kind == "cow":
        return (f'<ellipse cx="80" cy="96" rx="24" ry="15" fill="{a}"/><ellipse cx="72" cy="96" rx="3" ry="4" fill="{shade(c["accent"], -.45)}"/>'
                f'<ellipse cx="88" cy="96" rx="3" ry="4" fill="{shade(c["accent"], -.45)}"/>')
    if kind == "beak":
        return f'<path d="M70 86 Q80 80 90 86 Q86 98 80 100 Q74 98 70 86 Z" fill="{a}"/><path d="M72 88 Q80 84 88 88" stroke="#fff" stroke-opacity=".5" stroke-width="1.5" fill="none"/>'
    if kind == "hook":
        return f'<path d="M70 82 Q80 74 90 82 Q90 96 80 102 Q82 92 76 90 Q72 88 70 82 Z" fill="{a}"/>'
    if kind == "duck":
        return f'<ellipse cx="80" cy="92" rx="18" ry="8" fill="{a}"/><path d="M64 92 Q80 98 96 92" stroke="{shade(c["accent"], -.3)}" stroke-width="1.5" fill="none"/>'
    if kind == "trunk":
        return f'<path d="M72 84 Q70 104 76 118 Q80 124 86 120 Q82 104 88 84 Z" fill="url(#{i}-vol)"/>'
    if kind == "dragon":
        return f'<ellipse cx="80" cy="92" rx="20" ry="13" fill="{b}"/><ellipse cx="73" cy="88" rx="2" ry="1.4" fill="{d}"/><ellipse cx="87" cy="88" rx="2" ry="1.4" fill="{d}"/>'
    if kind == "monkey":
        return f'<ellipse cx="74" cy="86" rx="1.8" ry="2.4" fill="{d}"/><ellipse cx="86" cy="86" rx="1.8" ry="2.4" fill="{d}"/>'
    if kind == "frog":
        return ""
    if kind == "turtle":
        return f'<ellipse cx="74" cy="86" rx="1.6" ry="1.2" fill="{d}"/><ellipse cx="86" cy="86" rx="1.6" ry="1.2" fill="{d}"/>'
    return ""


# ------------------------------------------------------------------- tails ---
def tail(kind: str, i: str, c: dict) -> str:
    v, d, b = f"url(#{i}-vol)", f"url(#{i}-dk)", f"url(#{i}-bel)"
    if kind == "curl":
        return f'<path d="M110 128 Q142 126 138 98 Q136 86 128 90" stroke="{c["body"]}" stroke-width="10" stroke-linecap="round" fill="none"/>'
    if kind == "bushy":
        return f'<path d="M106 130 Q150 136 146 96 Q140 110 120 112 Z" fill="{v}"/><path d="M146 96 Q150 110 140 118 Q138 104 146 96 Z" fill="{b}"/>'
    if kind == "puff":
        return f'<circle cx="114" cy="132" r="10" fill="{b}"/>'
    if kind == "wag":
        return f'<path d="M108 126 Q132 118 134 100" stroke="{c["body"]}" stroke-width="9" stroke-linecap="round" fill="none"/>'
    if kind == "ringed":
        return (f'<path d="M108 128 Q150 130 144 92" stroke="{c["body"]}" stroke-width="13" stroke-linecap="round" fill="none"/>'
                f'<path d="M136 122 L146 116 M142 106 L152 104" stroke="{c["dark"]}" stroke-width="5" stroke-linecap="round"/>')
    if kind == "spiky":
        return f'<path d="M106 130 Q140 140 150 116 L138 120 L142 108 L130 116 Q124 124 106 120 Z" fill="{v}"/>'
    if kind == "bot":
        return (f'<path d="M80 30V14" stroke="{c["dark"]}" stroke-width="4" stroke-linecap="round"/>'
                f'<circle class="p-antenna" cx="80" cy="11" r="7" fill="{a}"/><circle cx="78" cy="9" r="2.4" fill="#fff" opacity=".8"/>'
                f'<rect x="20" y="58" width="14" height="30" rx="6" fill="{a}"/><rect x="126" y="58" width="14" height="30" rx="6" fill="{a}"/>')
    if kind == "muse":
        return (star(80, 8, 9, "#fff3b0", "p-sparkle") + star(30, 34, 5, "#ffffff", "p-sparkle")
                + star(134, 44, 6, "#fff3b0", "p-sparkle") + star(140, 112, 4, "#ffffff", "p-sparkle")
                + '<circle cx="22" cy="96" r="3" fill="#fff" opacity=".7"/>')
    if kind == "lion":
        return f'<path d="M108 128 Q138 130 140 110" stroke="{c["body"]}" stroke-width="6" stroke-linecap="round" fill="none"/><circle cx="140" cy="106" r="7" fill="{d}"/>'
    if kind == "feather":
        return f'<path d="M104 128 L140 140 L132 126 L146 126 L114 116 Z" fill="url(#{i}-acc)"/>'
    if kind == "shell":
        return (f'<ellipse cx="80" cy="118" rx="44" ry="30" fill="url(#{i}-dk)"/>'
                f'<path d="M80 92 L66 104 L72 122 L88 122 L94 104 Z M66 104 L44 110 M94 104 L116 110 M72 122 L60 140 M88 122 L100 140" stroke="{shade(c["dark"], .35)}" stroke-width="2.5" fill="none"/>')
    return ""


def limbs(kind: str, i: str, c: dict) -> str:
    v = f"url(#{i}-vol)"
    if kind == "wings":
        return (f'<ellipse cx="46" cy="116" rx="10" ry="18" transform="rotate(20 46 116)" fill="{shade(c["body"], -.15)}"/>'
                f'<ellipse cx="114" cy="116" rx="10" ry="18" transform="rotate(-20 114 116)" fill="{shade(c["body"], -.15)}"/>')
    if kind == "flippers":
        return (f'<ellipse cx="46" cy="118" rx="8" ry="18" transform="rotate(25 46 118)" fill="{c["dark"]}"/>'
                f'<ellipse cx="114" cy="118" rx="8" ry="18" transform="rotate(-25 114 118)" fill="{c["dark"]}"/>')
    return (f'<ellipse cx="60" cy="122" rx="9" ry="11" fill="{v}"/><ellipse cx="100" cy="122" rx="9" ry="11" fill="{v}"/>')


def feet(kind: str, i: str, c: dict) -> str:
    if kind in ("bird",):
        return f'<path d="M62 146 l-6 4 M62 146 l0 6 M62 146 l6 4 M98 146 l-6 4 M98 146 l0 6 M98 146 l6 4" stroke="{c["accent"]}" stroke-width="3" stroke-linecap="round"/>'
    col = c.get("feet") or shade(c["body"], -.12)
    beans = "".join(f'<circle cx="{x}" cy="147.5" r="1.6" fill="{c["accent"]}" opacity=".8"/>' for x in (59, 64, 69, 91, 96, 101))
    return (f'<ellipse cx="64" cy="146" rx="12" ry="6.5" fill="{col}"/><ellipse cx="96" cy="146" rx="12" ry="6.5" fill="{col}"/>' + beans +
            '<ellipse cx="62" cy="144" rx="5" ry="2" fill="#fff" opacity=".25"/><ellipse cx="94" cy="144" rx="5" ry="2" fill="#fff" opacity=".25"/>')


def eyes(i: str, c: dict, style: str) -> str:
    ey = 74 if style != "frog" else 36
    ex = (62, 98) if style != "frog" else (56, 104)
    r = 9.5 if style != "frog" else 9
    out = '<g class="p-eyes">'
    for x in ex:
        if style == "bot":
            out += (f'<ellipse cx="{x}" cy="{ey}" rx="12" ry="13" fill="{c["eye"]}" opacity=".35" filter="url(#{i}-soft)"/>'
                    f'<rect x="{x - 7}" y="{ey - 9}" width="14" height="18" rx="7" fill="{c["eye"]}"/>'
                    f'<rect x="{x - 3}" y="{ey - 6}" width="4" height="6" rx="2" fill="#fff" opacity=".9"/>')
            continue
        out += (f'<ellipse cx="{x}" cy="{ey}" rx="{r}" ry="{r + 1.4}" fill="url(#{i}-eye)"/>'
                f'<ellipse cx="{x}" cy="{ey}" rx="{r - 1.6}" ry="{r - .2}" fill="none" stroke="{shade(c["eye"], .45)}" stroke-width="1.1" opacity=".55"/>'
                f'<circle cx="{x + 3.2}" cy="{ey - 4}" r="3.6" fill="#fff"/><circle cx="{x - 3.2}" cy="{ey + 3.8}" r="1.7" fill="#fff" opacity=".85"/>')
    col = c["eye"] if style == "bot" else "#2a1f1c"
    out += f'</g><g class="p-eyes-closed" display="none" stroke="{col}" stroke-width="2.8" stroke-linecap="round" fill="none">'
    for x in ex:
        out += f'<path d="M{x - 7} {ey + 1} q7 -7 14 0"/>'
    out += "</g>"
    return out


def mouth(style: str, col: str = "#3a2622", fill: str = "#c4505a") -> str:
    y = 104 if style in ("dog", "cow", "pig") else 100 if style not in ("frog",) else 92
    if style in ("beak", "hook", "duck"):
        y = 106
    return (f'<g stroke="{col}" stroke-width="2.2" stroke-linecap="round" fill="none">'
            f'<path class="p-mouth-neutral" d="M74 {y} q3 3 6 0 q3 3 6 0"/>'
            f'<path class="p-mouth-smile" display="none" d="M71 {y - 1} q9 10 18 0" fill="{fill}" fill-opacity=".85"/>'
            f'<path class="p-mouth-worry" display="none" d="M73 {y + 3} q7 -5 14 0"/></g>')


def build(s: dict) -> str:
    i = s["id"]
    c = {"body": s["body"], "belly": s["belly"], "accent": s["accent"], "dark": s.get("dark", "#2b2422"),
         "eye": s.get("eye", "#2b1d16"), "feet": s.get("feet")}
    f = s.get("features", {})
    kind = f.get("head", "")
    extra_defs = ""
    if s.get("aurora"):
        a1, a2, a3 = s["aurora"]
        extra_defs = (f'<linearGradient id="{i}-aur" x1="0" y1="0" x2=".6" y2="1"><stop offset="0" stop-color="{a1}"/>'
                      f'<stop offset=".55" stop-color="{a2}"/><stop offset="1" stop-color="{a3}"/></linearGradient>')
    mouth_col = s.get("mouth", "#3a2622")
    head = (f'<g class="p-head">'
            + ears(f.get("ears", ""), i, c) + head_shape(kind, i)
            + (f'<ellipse cx="66" cy="48" rx="22" ry="12" fill="url(#{i}-rim)" transform="rotate(-20 66 48)"/>'
               f'<circle cx="104" cy="44" r="3.2" fill="#fff" opacity=".6"/>' if kind != "bot" else "")
            + markings(f.get("marks", ""), i, c)
            + eyes(i, c, f.get("eyes", kind))
            + f'<g class="p-cheek" filter="url(#{i}-soft)"><ellipse cx="46" cy="92" rx="7.5" ry="4.5" fill="#ff7d93" opacity=".6"/>'
              f'<ellipse cx="114" cy="92" rx="7.5" ry="4.5" fill="#ff7d93" opacity=".6"/></g>'
            + muzzle(f.get("muzzle", "small"), i, c) + mouth(f.get("muzzle", "small"), mouth_col, s.get("smile", "#c4505a"))
            + (f.get("extra_head") or "") + "</g>")
    if kind == "muse":
        body = (f'<g class="p-body"><path d="M58 112C58 136 72 150 94 148C84 142 80 136 84 128C92 134 104 132 108 122C98 124 96 118 102 110Z" fill="url(#{i}-aur)"/>'
                f'<path d="M66 118C68 132 78 140 88 142" stroke="#fff" stroke-opacity=".45" stroke-width="3" fill="none" stroke-linecap="round"/></g>')
        shadow = f'<ellipse class="p-shadow" cx="80" cy="154" rx="26" ry="4.5" fill="#3b2230" opacity=".16" filter="url(#{i}-blur)"/>'
    else:
        chest = (f'<rect x="64" y="114" width="32" height="20" rx="7" fill="url(#{i}-dk)"/>'
                 f'<path class="p-heart" d="M80 130l-6-6a3.6 3.6 0 0 1 6-4 3.6 3.6 0 0 1 6 4z" fill="{c["accent"]}"/>') if kind == "bot" else ""
        body = (f'<g class="p-body">' + feet(f.get("feet", ""), i, c)
                + f'<ellipse cx="80" cy="122" rx="36" ry="28" fill="url(#{i}-vol)"/>'
                + f'<ellipse cx="80" cy="126" rx="21" ry="19" fill="url(#{i}-bel)"/>'
                + f'<ellipse cx="80" cy="102" rx="30" ry="7" fill="{c["dark"]}" opacity=".16" filter="url(#{i}-soft)"/>'
                + chest + limbs(f.get("limbs", ""), i, c) + "</g>")
        shadow = f'<ellipse class="p-shadow" cx="80" cy="152" rx="40" ry="6" fill="#3b2230" opacity=".22" filter="url(#{i}-blur)"/>'
    tl = f.get("tail", "")
    tail_svg = f'<g class="p-tail">{tail(tl, i, c)}</g>'
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 160 160" class="pet-svg" role="img" aria-label="{s["label"]}">'
            + defs(i, c).replace("</defs>", extra_defs + "</defs>")
            + shadow + tail_svg + body + head + "</svg>\n")


def main() -> int:
    spec = yaml.safe_load((ROOT / "content" / "pets.yaml").read_text())["species"]
    out = ROOT / "app" / "static" / "pets"
    out.mkdir(parents=True, exist_ok=True)
    keep = {s["id"] for s in spec}
    for old in out.glob("*.svg"):
        if old.stem not in keep:
            old.unlink()
    for s in spec:
        (out / f"{s['id']}.svg").write_text(build(s))
    print(f"wrote {len(spec)} pets to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
