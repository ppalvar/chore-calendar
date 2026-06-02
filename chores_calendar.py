"""
chores_calendar.py
------------------
Generates printable PNG chore-rotation calendars.
The rotation is a single unbroken sequence across the whole year so
no person ever double-works or gets skipped at a month boundary.

Usage:
    python chores_calendar.py                        # interactive prompt
    python chores_calendar.py -y 2025                # full year, all 12 PNGs
    python chores_calendar.py -y 2025 -m 8           # one month
    python chores_calendar.py -y 2025 -m 8 -o out/   # custom output dir
    python chores_calendar.py -y 2025 --all          # explicit full-year flag
"""

import argparse
import calendar
import json
import math
import os
import sys
from datetime import date
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:
    sys.exit("Pillow is required.  Run:  pip install Pillow")

# ─────────────────────────────────────────────────────────────────────────────
# Layout / palette constants
# ─────────────────────────────────────────────────────────────────────────────

WEEKDAYS = [
    "Lunes",
    "Martes",
    "Miercoles",
    "Jueves",
    "Viernes",
    "Sabado",
    "Domingo",
]
WEEKDAY_SHORT = ["Lun", "Mar", "Mie", "Jue", "Vie", "Sab", "Dom"]

PAGE_W = 2480  # A4 portrait @ 300 dpi
PAGE_H = 3508
MARGIN = 120

BG_COLOR = (252, 252, 248)
HEADER_BG = (45, 45, 60)
HEADER_FG = (255, 255, 255)
WEEKDAY_BG = (80, 80, 100)
WEEKDAY_FG = (240, 240, 240)
CELL_BG = (255, 255, 255)
CELL_BORDER = (200, 200, 210)
CELL_DAY_NUM_FG = (120, 120, 140)
CLEANING_CELL_BG = (255, 248, 220)
CLEANING_ACCENT = (210, 140, 30)
TODAY_BORDER = (220, 60, 60)
RULE_BG = (245, 245, 255)
RULE_FG = (60, 60, 80)
FOOTER_FG = (160, 160, 180)

PERSON_COLORS = [
    (70, 130, 180),
    (60, 179, 113),
    (205, 92, 92),
    (147, 112, 219),
    (255, 165, 0),
    (0, 139, 139),
    (188, 143, 143),
    (100, 149, 237),
]


# ─────────────────────────────────────────────────────────────────────────────
# Settings
# ─────────────────────────────────────────────────────────────────────────────


def load_settings(path: str = "settings.json") -> dict:
    p = Path(path)
    if not p.exists():
        sys.exit(f"settings.json not found at: {p.resolve()}")
    with p.open(encoding="utf-8") as f:
        data = json.load(f)

    for key in ("persons", "cleaning_day"):
        if key not in data:
            sys.exit(f"settings.json missing required key: '{key}'")

    if len(data["persons"]) < 2:
        sys.exit("Need at least 2 persons.")

    day_map = {d: d for d in WEEKDAYS}
    day_map.update({d[:3].capitalize(): d for d in WEEKDAYS})
    cd = data["cleaning_day"].strip().capitalize()
    if cd not in day_map:
        sys.exit(f"Invalid cleaning_day '{cd}'. Use a full weekday name.")
    data["cleaning_day"] = day_map[cd]
    data["cleaning_day_index"] = WEEKDAYS.index(data["cleaning_day"])

    data.setdefault("never_separate_chores", [])
    data.setdefault("never_separate_cleaning", [])
    data.setdefault("human_rules", [])

    persons_set = set(data["persons"])
    for pair in data["never_separate_chores"] + data["never_separate_cleaning"]:
        for name in pair:
            if name not in persons_set:
                sys.exit(f"'{name}' in rules not found in persons list.")

    return data


# ─────────────────────────────────────────────────────────────────────────────
# Rotation builder
# ─────────────────────────────────────────────────────────────────────────────


def _build_rotation(persons: list, sep_pairs: list) -> list:
    """
    Ordered rotation list.  never_separate_chores pairs sit adjacent so
    their responsible days are never far apart.
    """
    pair_map = {}
    for pair in sep_pairs:
        pl = list(pair)
        if len(pl) == 2:
            pair_map[pl[0]] = pl[1]
            pair_map[pl[1]] = pl[0]

    placed, rotation = set(), []
    for person in persons:
        if person in placed:
            continue
        rotation.append(person)
        placed.add(person)
        partner = pair_map.get(person)
        if partner and partner not in placed:
            rotation.append(partner)
            placed.add(partner)
    return rotation


# ─────────────────────────────────────────────────────────────────────────────
# Year-wide schedule  (the key fix)
# ─────────────────────────────────────────────────────────────────────────────


def build_year_schedule(year: int, settings: dict) -> dict:
    """
    Assign a responsible person to every calendar day of `year` in a single
    unbroken round-robin pass (Jan 1 → Dec 31).

    Starting offset = year % len(rotation)
    This is deterministic: re-running for the same year always gives the same
    calendar, and different years start at different points so the rotation
    stays fair across years too.

    Returns:
        { date: {"responsible": str,
                 "cleaners": list[str] | None,
                 "cleaning_excused_partners": list[str]} }
    """
    persons = settings["persons"]
    cleaning_day_idx = settings["cleaning_day_index"]
    sep_chores_pairs = [set(p) for p in settings["never_separate_chores"]]
    sep_clean_pairs = [set(p) for p in settings["never_separate_cleaning"]]

    rotation = _build_rotation(persons, sep_chores_pairs)
    n = len(rotation)

    # Deterministic start: different each year, reproducible for the same year
    start_offset = year % n

    schedule = {}
    day_counter = 0  # counts every day from Jan 1 of this year

    for month in range(1, 13):
        num_days = calendar.monthrange(year, month)[1]
        for d in range(1, num_days + 1):
            current_date = date(year, month, d)
            responsible = rotation[(start_offset + day_counter) % n]
            day_counter += 1

            info = {
                "responsible": responsible,
                "cleaners": None,
                "cleaning_excused_partners": [],
            }

            # ── Cleaning day logic ──
            if current_date.weekday() == cleaning_day_idx:
                excused = {responsible}
                partner_excused = set()

                for pair in sep_clean_pairs:
                    if responsible in pair:
                        for member in pair:
                            if member != responsible:
                                partner_excused.add(member)
                                excused.add(member)

                info["cleaners"] = [p for p in persons if p not in excused]
                info["cleaning_excused_partners"] = list(partner_excused)

            schedule[current_date] = info

    return schedule


def slice_month(year_schedule: dict, year: int, month: int) -> dict:
    """Return only the entries that belong to the requested month."""
    return {
        d: v for d, v in year_schedule.items() if d.year == year and d.month == month
    }


# ─────────────────────────────────────────────────────────────────────────────
# Fairness reports
# ─────────────────────────────────────────────────────────────────────────────


def _tally(schedule: dict, persons: list) -> tuple[dict, dict]:
    resp = {p: 0 for p in persons}
    cleans = {p: 0 for p in persons}
    for info in schedule.values():
        resp[info["responsible"]] += 1
        for c in info["cleaners"] or []:
            cleans[c] += 1
    return resp, cleans


def print_month_fairness(schedule: dict, persons: list, month: int, year: int):
    resp, cleans = _tally(schedule, persons)
    print(f"\n{'─' * 54}")
    print(f"  Fairness — {calendar.month_name[month]} {year}")
    print(f"{'─' * 54}")
    print(f"  {'Person':<15} {'Responsible':>12}  {'Cleaning days':>14}")
    print(f"  {'─' * 14} {'─' * 12}  {'─' * 14}")
    for p in persons:
        print(f"  {p:<15} {resp[p]:>12}  {cleans[p]:>14}")
    print(f"{'─' * 54}")


def print_year_fairness(year_schedule: dict, persons: list, year: int):
    resp, cleans = _tally(year_schedule, persons)
    total_days = sum(resp.values())
    print(f"\n{'═' * 54}")
    print(f"  YEAR FAIRNESS REPORT — {year}  ({total_days} days total)")
    print(f"{'═' * 54}")
    print(f"  {'Person':<15} {'Responsible':>12}  {'Cleaning days':>14}")
    print(f"  {'─' * 14} {'─' * 12}  {'─' * 14}")
    for p in persons:
        print(f"  {p:<15} {resp[p]:>12}  {cleans[p]:>14}")
    ideal = total_days / len(persons)
    max_r = max(resp.values())
    min_r = min(resp.values())
    print(f"\n  Ideal responsible days/person : {ideal:.1f}")
    print(
        f"  Max spread                   : {max_r - min_r} day(s)  ✓"
        if max_r - min_r <= 1
        else f"  Max spread                   : {max_r - min_r} days  ⚠"
    )
    print(f"{'═' * 54}\n")


# ─────────────────────────────────────────────────────────────────────────────
# Font helper
# ─────────────────────────────────────────────────────────────────────────────


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "C:/Windows/Fonts/arialbd.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "C:/Windows/Fonts/arial.ttf",
            "/System/Library/Fonts/Helvetica.ttc",
        ]
    )
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                pass
    return ImageFont.load_default()


# ─────────────────────────────────────────────────────────────────────────────
# PNG renderer
# ─────────────────────────────────────────────────────────────────────────────


def render_calendar(
    month_schedule: dict,
    settings: dict,
    year: int,
    month: int,
    output_path: str,
    prev_last: str | None = None,  # responsible person on last day of prev month
    next_first: str | None = None,  # responsible person on first day of next month
):
    persons = settings["persons"]
    human_rules = settings["human_rules"]
    cleaning_day = settings["cleaning_day"]

    person_color = {
        p: PERSON_COLORS[i % len(PERSON_COLORS)] for i, p in enumerate(persons)
    }

    month_name = calendar.month_name[month]
    num_days = calendar.monthrange(year, month)[1]
    first_weekday = calendar.monthrange(year, month)[0]  # 0 = Monday

    cols = 7
    rows = math.ceil((first_weekday + num_days) / 7)

    header_h = 200
    weekday_row_h = 70
    rules_padding = 60
    font_rule = _load_font(36)
    rule_line_h = 50
    rules_h = (
        rule_line_h * (len(human_rules) + 1) + rules_padding * 2 if human_rules else 0
    )

    # Extra ribbon height for cross-month continuity hint
    ribbon_h = 60
    grid_top = MARGIN + header_h + weekday_row_h
    avail_h = PAGE_H - grid_top - MARGIN - rules_h - ribbon_h - 60
    cell_h = max(180, avail_h // rows)
    grid_h = cell_h * rows
    img_w = PAGE_W
    img_h = grid_top + grid_h + ribbon_h + rules_h + MARGIN + 20

    cell_w = (img_w - 2 * MARGIN) // cols

    img = Image.new("RGB", (img_w, img_h), BG_COLOR)
    draw = ImageDraw.Draw(img)

    font_title = _load_font(90, bold=True)
    font_weekday = _load_font(44, bold=True)
    font_day_num = _load_font(52, bold=True)
    font_name = _load_font(42, bold=True)
    font_small = _load_font(32)
    font_tiny = _load_font(28)
    font_ribbon = _load_font(30)
    font_footer = _load_font(30)

    today = date.today()

    # ── Header ──────────────────────────────────────────────────────────────
    draw.rectangle([0, 0, img_w, MARGIN + header_h], fill=HEADER_BG)

    title_text = f"{month_name.upper()}  {year}"
    bb = draw.textbbox((0, 0), title_text, font=font_title)
    draw.text(
        (
            (img_w - (bb[2] - bb[0])) // 2,
            MARGIN // 2 + (header_h - (bb[3] - bb[1])) // 2 - 20,
        ),
        title_text,
        font=font_title,
        fill=HEADER_FG,
    )

    sub = f"Día de limpieza cada {cleaning_day}"
    bb2 = draw.textbbox((0, 0), sub, font=font_small)
    draw.text(
        ((img_w - (bb2[2] - bb2[0])) // 2, MARGIN // 2 + header_h - 50),
        sub,
        font=font_small,
        fill=(180, 210, 255),
    )

    # ── Weekday header row ───────────────────────────────────────────────────
    wd_top = MARGIN + header_h
    for col, short in enumerate(WEEKDAY_SHORT):
        x0 = MARGIN + col * cell_w
        x1 = x0 + cell_w
        bg = CLEANING_ACCENT if WEEKDAYS.index(cleaning_day) == col else WEEKDAY_BG
        draw.rectangle([x0, wd_top, x1, wd_top + weekday_row_h], fill=bg)
        bb = draw.textbbox((0, 0), short, font=font_weekday)
        draw.text(
            (
                x0 + (cell_w - (bb[2] - bb[0])) // 2,
                wd_top + (weekday_row_h - (bb[3] - bb[1])) // 2,
            ),
            short,
            font=font_weekday,
            fill=WEEKDAY_FG,
        )

    # ── Empty leading cells ──────────────────────────────────────────────────
    for idx in range(first_weekday):
        _draw_empty_cell(draw, idx, cols, grid_top, cell_w, cell_h)

    # ── Day cells ───────────────────────────────────────────────────────────
    for d in range(1, num_days + 1):
        cell_idx = first_weekday + d - 1
        row = cell_idx // cols
        col = cell_idx % cols
        x0 = MARGIN + col * cell_w
        y0 = grid_top + row * cell_h
        x1, y1 = x0 + cell_w, y0 + cell_h
        current = date(year, month, d)
        info = month_schedule[current]
        responsible = info["responsible"]
        cleaners = info["cleaners"]
        is_today = current == today

        # Cell fill
        draw.rectangle(
            [x0, y0, x1, y1],
            fill=CLEANING_CELL_BG if cleaners else CELL_BG,
            outline=CELL_BORDER,
            width=2,
        )
        if is_today:
            draw.rectangle(
                [x0 + 2, y0 + 2, x1 - 2, y1 - 2], outline=TODAY_BORDER, width=5
            )

        # Day number
        draw.text((x0 + 16, y0 + 10), str(d), font=font_day_num, fill=CELL_DAY_NUM_FG)

        # Person pill
        color = person_color[responsible]
        bb = draw.textbbox((0, 0), responsible, font=font_name)
        pw = bb[2] - bb[0] + 28
        ph = bb[3] - bb[1] + 14
        px = x0 + (cell_w - pw) // 2
        py = y0 + cell_h // 2 - ph - 6
        r = ph // 2
        draw.rectangle([px + r, py, px + pw - r, py + ph], fill=color)
        draw.ellipse([px, py, px + 2 * r, py + ph], fill=color)
        draw.ellipse([px + pw - 2 * r, py, px + pw, py + ph], fill=color)
        luma = 0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2]
        pill_fg = (255, 255, 255) if luma < 160 else (30, 30, 30)
        draw.text(
            (px + (pw - (bb[2] - bb[0])) // 2, py + (ph - (bb[3] - bb[1])) // 2 - 1),
            responsible,
            font=font_name,
            fill=pill_fg,
        )

        # Cleaning group
        if cleaners:
            label = "Limpia:"
            lb = draw.textbbox((0, 0), label, font=font_tiny)

            ly = py + ph + 14

            draw.text(
                (x0 + (cell_w - (lb[2] - lb[0])) // 2, ly),
                label,
                font=font_tiny,
                fill=CLEANING_ACCENT,
            )

            ly += (lb[3] - lb[1]) + 6

            ct = " · ".join(cleaners)

            padding = 10
            max_width = cell_w - padding * 2

            lines = _wrap_text(
                draw,
                ct,
                font_small,
                max_width,
            )

            for line in lines:
                bbox = draw.textbbox((0, 0), line, font=font_small)
                line_width = bbox[2] - bbox[0]
                line_height = bbox[3] - bbox[1]

                draw.text(
                    (
                        x0 + (cell_w - line_width) // 2,
                        ly,
                    ),
                    line,
                    font=font_small,
                    fill=(80, 60, 20),
                )

                ly += line_height + 4

            excused = info.get("cleaning_excused_partners", [])
            if excused:
                et = f"({' & '.join(excused + [responsible])} excused)"
                eb = draw.textbbox((0, 0), et, font=font_tiny)
                draw.text(
                    (
                        x0 + (cell_w - (eb[2] - eb[0])) // 2,
                        ly + (bbox[3] - bbox[1]) + 4,
                    ),
                    et,
                    font=font_tiny,
                    fill=(150, 100, 30),
                )

    # ── Trailing empty cells ─────────────────────────────────────────────────
    total_cells = rows * cols
    for idx in range(first_weekday + num_days, total_cells):
        _draw_empty_cell(draw, idx, cols, grid_top, cell_w, cell_h)

    # ── Cross-month continuity ribbon ────────────────────────────────────────
    ribbon_y = grid_top + grid_h + 10
    draw.rectangle(
        [MARGIN, ribbon_y, img_w - MARGIN, ribbon_y + ribbon_h - 4],
        fill=(235, 240, 255),
        outline=(180, 190, 220),
        width=1,
    )
    parts = []
    if prev_last:
        parts.append(
            f"<-  {prev_last} fue ultim@ en {calendar.month_abbr[month - 1 if month > 1 else 12]}"
        )
    if next_first:
        parts.append(
            f"{calendar.month_abbr[month + 1 if month < 12 else 1]} empieza con {next_first}  ->"
        )
    ribbon_text = "   |   ".join(parts) if parts else ""
    if ribbon_text:
        rb = draw.textbbox((0, 0), ribbon_text, font=font_ribbon)
        draw.text(
            (
                (img_w - (rb[2] - rb[0])) // 2,
                ribbon_y + (ribbon_h - (rb[3] - rb[1])) // 2 - 2,
            ),
            ribbon_text,
            font=font_ribbon,
            fill=(80, 90, 140),
        )

    # ── Legend ───────────────────────────────────────────────────────────────
    legend_y = ribbon_y + ribbon_h + 8
    lx = MARGIN
    draw.text((lx, legend_y), "Responsible:", font=font_small, fill=RULE_FG)
    lx += 220
    for person in persons:
        color = person_color[person]
        draw.rectangle([lx, legend_y + 4, lx + 28, legend_y + 32], fill=color)
        draw.text((lx + 36, legend_y), person, font=font_small, fill=RULE_FG)
        bb = draw.textbbox((0, 0), person, font=font_small)
        lx += 36 + (bb[2] - bb[0]) + 28

    # ── House rules ──────────────────────────────────────────────────────────
    if human_rules:
        rules_y = legend_y + 55
        rule_box_h = rule_line_h * (len(human_rules) + 1) + rules_padding
        draw.rectangle(
            [MARGIN, rules_y, img_w - MARGIN, rules_y + rule_box_h],
            fill=RULE_BG,
            outline=(200, 200, 220),
            width=2,
        )
        draw.text(
            (MARGIN + 24, rules_y + 18),
            "Reglas de la casa",
            font=_load_font(42, bold=True),
            fill=RULE_FG,
        )
        for i, rule in enumerate(human_rules):
            draw.text(
                (MARGIN + 24, rules_y + 18 + (i + 1) * rule_line_h),
                rule,
                font=font_rule,
                fill=RULE_FG,
            )

    # ── Footer ───────────────────────────────────────────────────────────────
    footer = f"Generated by chores_calendar.py  •  {today.isoformat()}"
    fb = draw.textbbox((0, 0), footer, font=font_footer)
    draw.text(
        ((img_w - (fb[2] - fb[0])) // 2, img_h - MARGIN // 2 - (fb[3] - fb[1])),
        footer,
        font=font_footer,
        fill=FOOTER_FG,
    )

    img.save(output_path, dpi=(300, 300))


def _draw_empty_cell(draw, idx, cols, grid_top, cell_w, cell_h):
    row = idx // cols
    col = idx % cols
    x0 = MARGIN + col * cell_w
    y0 = grid_top + row * cell_h
    draw.rectangle(
        [x0, y0, x0 + cell_w, y0 + cell_h],
        fill=(240, 240, 245),
        outline=CELL_BORDER,
        width=1,
    )


# ─────────────────────────────────────────────────────────────────────────────
# Helpers for cross-month boundary info
# ─────────────────────────────────────────────────────────────────────────────


def _responsible_on(year_schedule: dict, year: int, month: int, day: int) -> str | None:
    try:
        return year_schedule[date(year, month, day)]["responsible"]
    except KeyError:
        return None


def _last_day(year: int, month: int) -> int:
    return calendar.monthrange(year, month)[1]


def _wrap_text(draw, text, font, max_width):
    words = text.split(" ")
    lines = []
    current = words[0]

    for word in words[1:]:
        test = f"{current} {word}"

        bbox = draw.textbbox((0, 0), test, font=font)
        width = bbox[2] - bbox[0]

        if width <= max_width:
            current = test
        else:
            lines.append(current)
            current = word

    lines.append(current)
    return lines


# ─────────────────────────────────────────────────────────────────────────────
# CLI
# ─────────────────────────────────────────────────────────────────────────────


def parse_args():
    p = argparse.ArgumentParser(description="Generate printable PNG chore calendars.")
    p.add_argument(
        "--year", "-y", type=int, help="Four-digit year (default: current year)."
    )
    p.add_argument(
        "--month",
        "-m",
        type=int,
        choices=range(1, 13),
        metavar="1-12",
        help="Export only this month. Omit (or use --all) for all 12.",
    )
    p.add_argument(
        "--all",
        "-a",
        action="store_true",
        help="Export all 12 months (default when --month is omitted).",
    )
    p.add_argument(
        "--settings",
        "-s",
        default="settings.json",
        help="Path to settings.json (default: settings.json).",
    )
    p.add_argument(
        "--output",
        "-o",
        default=None,
        help="Output directory for PNGs (default: chores_YYYY/).",
    )
    return p.parse_args()


def prompt_interactive(default_year: int) -> tuple[int, int | None]:
    """Returns (year, month_or_None).  None means export all months."""
    print("\n  ── Chores Calendar Generator ──")

    raw_y = input(f"  Year [{default_year}]: ").strip()
    year = default_year
    if raw_y:
        try:
            y = int(raw_y)
            if 1900 <= y <= 2200:
                year = y
            else:
                print(f"  Out of range, using {default_year}.")
        except ValueError:
            print(f"  Invalid, using {default_year}.")

    print("  Export: (A) All 12 months  or  enter a month number 1-12")
    raw_m = input("  Choice [A]: ").strip().upper()
    if raw_m in ("", "A"):
        return year, None
    try:
        m = int(raw_m)
        if 1 <= m <= 12:
            return year, m
    except ValueError:
        pass
    print("  Unrecognised — exporting all months.")
    return year, None


def main():
    args = parse_args()
    today = date.today()

    # ── Resolve year / month ─────────────────────────────────────────────────
    if args.year is None and args.month is None and not args.all:
        year, month = prompt_interactive(today.year)
    else:
        year = args.year or today.year
        month = args.month  # None = all

    export_all = month is None

    # ── Load settings ────────────────────────────────────────────────────────
    settings = load_settings(args.settings)
    persons = settings["persons"]

    # ── Build the full-year schedule in ONE pass ─────────────────────────────
    print(f"\n  Building year-wide rotation for {year} …")
    year_schedule = build_year_schedule(year, settings)

    # ── Determine output directory ───────────────────────────────────────────
    if args.output:
        out_dir = Path(args.output)
    elif export_all:
        out_dir = Path(f"chores_{year}")
    else:
        out_dir = Path(".")
    out_dir.mkdir(parents=True, exist_ok=True)

    # ── Decide which months to render ────────────────────────────────────────
    months_to_render = list(range(1, 13)) if export_all else [month]

    for m in months_to_render:
        month_schedule = slice_month(year_schedule, year, m)
        print_month_fairness(month_schedule, persons, m, year)

        # Cross-month boundary persons
        if m > 1:
            prev_last_person = _responsible_on(
                year_schedule, year, m - 1, _last_day(year, m - 1)
            )
        else:
            prev_last_person = None  # January has no previous month in this year

        if m < 12:
            next_first_person = _responsible_on(year_schedule, year, m + 1, 1)
        else:
            next_first_person = None  # December has no next month in this year

        fname = out_dir / f"chores_{year}_{m:02d}.png"
        render_calendar(
            month_schedule,
            settings,
            year,
            m,
            str(fname),
            prev_last=prev_last_person,
            next_first=next_first_person,
        )
        print(f"  ✓  {calendar.month_name[m]} {year}  →  {fname}")

    # ── Year-wide fairness report (only when exporting all 12 months) ────────
    if export_all:
        print_year_fairness(year_schedule, persons, year)

    print("\n  Done.\n")


if __name__ == "__main__":
    main()
