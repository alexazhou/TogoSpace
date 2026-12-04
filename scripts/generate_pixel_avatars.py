#!/usr/bin/env python3
"""Modular 24x24 pixel-art SVG avatar generator using an OKLCH-calibrated palette.

Generates crisp, transparent-background 24x24 pixel SVGs with:
- Deep slate-ink outlines (#232738) instead of pure #000000
- Hue-shifted shading for skin, hair, and outfits
- Deterministic hash-based assembly from agent names or sequential batch output
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Tuple


GRID_SIZE = 24
INK_OUTLINE = "#232738"
EYE_WHITE = "#F8FAFC"

SKIN_PALETTES: List[Dict[str, str]] = [
    {"S": "#F7D7C4", "s": "#DFB3A3"},  # Fair
    {"S": "#F2C9A8", "s": "#D4A185"},  # Warm
    {"S": "#DFAC86", "s": "#BC856B"},  # Tan
]

HAIR_PALETTES: List[Dict[str, str]] = [
    {"H": "#3B4252", "h": "#2A3040", "L": "#525C70"},  # Charcoal Navy
    {"H": "#5C4B51", "h": "#453643", "L": "#756168"},  # Espresso
    {"H": "#8C5A4B", "h": "#6B403B", "L": "#A87262"},  # Chestnut
    {"H": "#D4A359", "h": "#A6754B", "L": "#E5BE7D"},  # Honey Blonde
    {"H": "#9E5A63", "h": "#784152", "L": "#B8737C"},  # Dusty Rose
    {"H": "#8E9AAB", "h": "#687487", "L": "#B0BAC9"},  # Silver Slate
]

OUTFIT_PALETTES: List[Dict[str, str]] = [
    {"C": "#4E79A7", "c": "#3B5B84", "T": "#DCE6F4"},  # Cobalt Slate
    {"C": "#5B8C75", "c": "#426B59", "T": "#DCEAE1"},  # Sage
    {"C": "#C4745A", "c": "#9A5344", "T": "#F2E6D9"},  # Terracotta
    {"C": "#7A6899", "c": "#5B4B78", "T": "#E7E2F3"},  # Muted Plum
    {"C": "#C89B4E", "c": "#9E7338", "T": "#F3E6D8"},  # Ochre
    {"C": "#64748B", "c": "#475569", "T": "#E2E8F0"},  # Pewter
]

ACCENT_COLORS: List[str] = [
    "#D46A6A",  # Muted Coral
    "#4E79A7",  # Slate Blue
    "#5B8C75",  # Sage
    "#C89B4E",  # Ochre
    "#7A6899",  # Plum
]


def fnv1a_32(value: str) -> int:
    h = 2166136261
    for ch in value:
        h ^= ord(ch)
        h = (h * 16777619) & 0xFFFFFFFF
    return h


def make_blank_grid() -> List[List[str]]:
    return [["." for _ in range(GRID_SIZE)] for _ in range(GRID_SIZE)]


def paint_rect(grid: List[List[str]], x0: int, y0: int, w: int, h: int, token: str) -> None:
    for y in range(y0, y0 + h):
        for x in range(x0, x0 + w):
            if 0 <= x < GRID_SIZE and 0 <= y < GRID_SIZE:
                grid[y][x] = token


def paint_pixels(grid: List[List[str]], coords: List[Tuple[int, int]], token: str) -> None:
    for x, y in coords:
        if 0 <= x < GRID_SIZE and 0 <= y < GRID_SIZE:
            grid[y][x] = token


def draw_base_head_and_neck(grid: List[List[str]]) -> None:
    # Head outline
    paint_rect(grid, 7, 4, 10, 1, "O")
    paint_rect(grid, 6, 5, 12, 9, "O")
    paint_rect(grid, 7, 14, 10, 1, "O")
    paint_rect(grid, 8, 15, 8, 1, "O")

    # Face fill
    paint_rect(grid, 7, 5, 10, 9, "S")
    paint_rect(grid, 8, 14, 8, 1, "S")

    # Subtle chin & cheek shadow
    paint_rect(grid, 8, 14, 8, 1, "s")
    paint_pixels(grid, [(7, 13), (16, 13)], "s")

    # Ears
    paint_pixels(grid, [(6, 10), (6, 11), (17, 10), (17, 11)], "s")

    # Eyes (2px tall crisp eyes)
    paint_pixels(grid, [(9, 10), (9, 11), (14, 10), (14, 11)], "O")

    # Neck
    paint_rect(grid, 9, 15, 6, 2, "O")
    paint_rect(grid, 10, 15, 4, 2, "s")


def draw_outfit(grid: List[List[str]], style: str) -> None:
    # Base torso silhouette (y=17..21)
    paint_rect(grid, 6, 17, 12, 5, "O")
    paint_rect(grid, 5, 18, 14, 3, "O")
    paint_rect(grid, 7, 17, 10, 4, "C")
    paint_rect(grid, 6, 18, 12, 3, "C")

    # Side shading on sleeves
    paint_rect(grid, 6, 18, 2, 3, "c")
    paint_rect(grid, 16, 18, 2, 3, "c")

    if style == "crew":
        # Crew neck trim
        paint_rect(grid, 10, 17, 4, 1, "T")
    elif style == "collar":
        # Shirt collar + tie/placket
        paint_pixels(grid, [(9, 17), (10, 17), (13, 17), (14, 17)], "T")
        paint_rect(grid, 11, 17, 2, 4, "T")
        paint_pixels(grid, [(11, 18), (12, 18), (11, 19), (12, 19)], "A")
    elif style == "hoodie":
        # Hoodie drawstrings
        paint_pixels(grid, [(10, 17), (10, 18), (10, 19), (13, 17), (13, 18), (13, 19)], "T")
        paint_rect(grid, 9, 20, 6, 1, "c")
    elif style == "jacket":
        # Open jacket over light inner tee
        paint_rect(grid, 10, 17, 4, 4, "T")
        paint_pixels(grid, [(9, 17), (9, 18), (14, 17), (14, 18)], "c")


def draw_hair(grid: List[List[str]], style: str) -> None:
    if style == "short_part":
        paint_rect(grid, 7, 3, 10, 1, "O")
        paint_rect(grid, 6, 4, 12, 3, "O")
        paint_rect(grid, 7, 4, 10, 3, "H")
        paint_rect(grid, 8, 4, 5, 1, "L")
        paint_pixels(grid, [(7, 7), (8, 7), (9, 7), (15, 7), (16, 7)], "H")
        paint_rect(grid, 7, 6, 1, 3, "h")
        paint_rect(grid, 16, 6, 1, 3, "h")
    elif style == "spiky":
        paint_pixels(grid, [(8, 2), (11, 2), (14, 2)], "O")
        paint_rect(grid, 7, 3, 10, 1, "O")
        paint_rect(grid, 6, 4, 12, 3, "O")
        paint_rect(grid, 7, 4, 10, 3, "H")
        paint_pixels(grid, [(8, 3), (11, 3), (14, 3)], "H")
        paint_pixels(grid, [(9, 4), (12, 4)], "L")
        paint_pixels(grid, [(7, 7), (10, 7), (13, 7), (16, 7)], "H")
        paint_rect(grid, 7, 6, 1, 3, "h")
        paint_rect(grid, 16, 6, 1, 3, "h")
    elif style == "bob":
        paint_rect(grid, 7, 3, 10, 1, "O")
        paint_rect(grid, 5, 4, 14, 10, "O")
        paint_rect(grid, 7, 4, 10, 3, "H")
        paint_rect(grid, 8, 4, 8, 1, "L")
        paint_rect(grid, 6, 6, 1, 8, "H")
        paint_rect(grid, 17, 6, 1, 8, "H")
        paint_pixels(grid, [(6, 12), (6, 13), (17, 12), (17, 13)], "h")
        # Restore face inside bob
        paint_rect(grid, 7, 7, 10, 7, "S")
        paint_rect(grid, 8, 14, 8, 1, "s")
        paint_pixels(grid, [(9, 10), (9, 11), (14, 10), (14, 11)], "O")
        paint_pixels(grid, [(7, 7), (8, 7), (15, 7), (16, 7)], "H")
    elif style == "curly":
        paint_rect(grid, 6, 3, 12, 2, "O")
        paint_rect(grid, 5, 4, 14, 4, "O")
        paint_rect(grid, 6, 4, 12, 3, "H")
        paint_pixels(grid, [(8, 4), (10, 4), (13, 4), (15, 4)], "L")
        paint_pixels(grid, [(6, 7), (8, 7), (11, 7), (14, 7), (17, 7)], "h")
        paint_rect(grid, 6, 7, 1, 3, "h")
        paint_rect(grid, 17, 7, 1, 3, "h")
    elif style == "buzz":
        paint_rect(grid, 7, 4, 10, 2, "H")
        paint_rect(grid, 8, 4, 8, 1, "L")
        paint_pixels(grid, [(7, 6), (16, 6)], "h")


def draw_accessory(grid: List[List[str]], acc: str) -> None:
    if acc == "glasses_round":
        # Frames around eyes
        paint_pixels(
            grid,
            [
                (8, 9), (9, 9), (10, 9), (13, 9), (14, 9), (15, 9),
                (8, 10), (10, 10), (11, 10), (12, 10), (13, 10), (15, 10),
                (8, 11), (10, 11), (13, 11), (15, 11),
                (8, 12), (9, 12), (10, 12), (13, 12), (14, 12), (15, 12),
            ],
            "O",
        )
    elif acc == "glasses_accent":
        paint_pixels(
            grid,
            [
                (8, 9), (9, 9), (10, 9), (13, 9), (14, 9), (15, 9),
                (8, 10), (10, 10), (11, 10), (12, 10), (13, 10), (15, 10),
                (8, 11), (10, 11), (13, 11), (15, 11),
                (8, 12), (9, 12), (10, 12), (13, 12), (14, 12), (15, 12),
            ],
            "A",
        )
    elif acc == "headphones":
        # Headband + earcups
        paint_rect(grid, 7, 2, 10, 1, "O")
        paint_rect(grid, 8, 3, 8, 1, "A")
        paint_rect(grid, 5, 4, 2, 5, "O")
        paint_rect(grid, 17, 4, 2, 5, "O")
        paint_rect(grid, 4, 8, 3, 5, "O")
        paint_rect(grid, 17, 8, 3, 5, "O")
        paint_rect(grid, 5, 9, 2, 3, "A")
        paint_rect(grid, 17, 9, 2, 3, "A")
    elif acc == "cap":
        paint_rect(grid, 7, 3, 10, 1, "O")
        paint_rect(grid, 6, 4, 12, 3, "O")
        paint_rect(grid, 7, 4, 10, 2, "A")
        paint_rect(grid, 7, 6, 12, 1, "O")
        paint_rect(grid, 8, 6, 10, 1, "c")
    elif acc == "beanie":
        paint_rect(grid, 8, 2, 8, 1, "O")
        paint_rect(grid, 7, 3, 10, 1, "O")
        paint_rect(grid, 6, 4, 12, 3, "O")
        paint_rect(grid, 7, 4, 10, 2, "A")
        paint_rect(grid, 7, 6, 10, 1, "T")


def draw_robot_avatar(grid: List[List[str]]) -> None:
    # Antenna
    paint_pixels(grid, [(11, 2), (12, 2), (11, 3), (12, 3)], "O")
    paint_pixels(grid, [(11, 2), (12, 2)], "A")
    # Head box
    paint_rect(grid, 6, 4, 12, 11, "O")
    paint_rect(grid, 7, 5, 10, 9, "C")
    paint_rect(grid, 7, 5, 10, 1, "T")
    # Visor screen
    paint_rect(grid, 8, 7, 8, 5, "O")
    # Glowing eyes inside visor
    paint_pixels(grid, [(9, 9), (9, 10), (14, 9), (14, 10)], "T")
    # Neck + body
    paint_rect(grid, 10, 15, 4, 2, "O")
    paint_rect(grid, 11, 15, 2, 2, "c")
    paint_rect(grid, 6, 17, 12, 5, "O")
    paint_rect(grid, 7, 18, 10, 3, "C")
    paint_rect(grid, 10, 19, 4, 1, "A")


@dataclass
class AvatarSpec:
    name: str
    is_robot: bool
    hair_style: str
    outfit_style: str
    accessory: str
    colors: Dict[str, str]


def build_avatar_spec(name: str) -> AvatarSpec:
    h = fnv1a_32(name)
    is_robot = name.upper() in {"OPERATOR", "SYSTEM"} or (h % 23 == 0)

    skin = SKIN_PALETTES[(h >> 3) % len(SKIN_PALETTES)]
    hair = HAIR_PALETTES[(h >> 7) % len(HAIR_PALETTES)]
    outfit = OUTFIT_PALETTES[(h >> 11) % len(OUTFIT_PALETTES)]
    accent = ACCENT_COLORS[(h >> 15) % len(ACCENT_COLORS)]

    hair_styles = ["short_part", "spiky", "bob", "curly", "buzz"]
    outfit_styles = ["crew", "collar", "hoodie", "jacket"]
    accessories = ["none", "none", "glasses_round", "glasses_accent", "headphones", "cap", "beanie"]

    colors = {"O": INK_OUTLINE, "W": EYE_WHITE, "A": accent}
    colors.update(skin)
    colors.update(hair)
    colors.update(outfit)

    return AvatarSpec(
        name=name,
        is_robot=is_robot,
        hair_style=hair_styles[(h >> 17) % len(hair_styles)],
        outfit_style=outfit_styles[(h >> 20) % len(outfit_styles)],
        accessory=accessories[(h >> 23) % len(accessories)],
        colors=colors,
    )


def render_svg(spec: AvatarSpec) -> str:
    grid = make_blank_grid()
    if spec.is_robot:
        draw_robot_avatar(grid)
    else:
        draw_base_head_and_neck(grid)
        draw_outfit(grid, spec.outfit_style)
        draw_hair(grid, spec.hair_style)
        draw_accessory(grid, spec.accessory)

    rects: List[str] = []
    for y in range(GRID_SIZE):
        x = 0
        while x < GRID_SIZE:
            token = grid[y][x]
            if token == ".":
                x += 1
                continue
            run_len = 1
            while x + run_len < GRID_SIZE and grid[y][x + run_len] == token:
                run_len += 1
            color = spec.colors.get(token, INK_OUTLINE)
            rects.append(f'<rect x="{x}" y="{y}" width="{run_len}" height="1" fill="{color}"/>')
            x += run_len

    body = "\n  ".join(rects)
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {GRID_SIZE} {GRID_SIZE}" '
        f'shape-rendering="crispEdges">\n  {body}\n</svg>\n'
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate modular 24x24 pixel-art SVG avatars.")
    parser.add_argument("--out-dir", type=Path, required=True, help="Directory to write SVG files.")
    parser.add_argument("--count", type=int, default=24, help="Number of numbered avatars to generate.")
    args = parser.parse_args()

    args.out_dir.mkdir(parents=True, exist_ok=True)
    sample_names = [
        "mock_dev", "mock_test", "sys_architect", "togo2_dev", "togo2_test",
        "xiao_jie", "xiao_mei", "xiao_ming", "小程", "小马哥", "李哥", "阿张", "OPERATOR",
    ]

    for idx in range(1, args.count + 1):
        seed_name = sample_names[idx - 1] if idx <= len(sample_names) else f"agent_{idx:03d}"
        spec = build_avatar_spec(seed_name)
        svg_text = render_svg(spec)
        (args.out_dir / f"{idx:03d}.svg").write_text(svg_text, encoding="utf-8")

    print(f"Generated {args.count} pixel-art SVGs in {args.out_dir}")


if __name__ == "__main__":
    main()
