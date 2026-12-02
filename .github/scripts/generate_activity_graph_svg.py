#!/usr/bin/env python3
"""Generate Current-Month Contribution Velocity SVG, Per-Month History SVGs, YTD Overview SVG,
Segmented `[ ◀ ] [ Month ▾ ] [ ▶ ]` Filter Controls, and Interactive GitHub Filter Views (`activity/*.md`).
"""

from __future__ import annotations

import calendar
import datetime as dt
import html
import json
import math
import os
import re
import shutil
import subprocess
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

USERNAME = os.environ.get("GITHUB_USERNAME", "Ru-Rus")
TIMEZONE_NAME = os.environ.get("PROFILE_TIMEZONE", "Asia/Manila")
OUTPUT_PATH = Path(os.environ.get("OUTPUT_PATH", "assets/contribution-velocity.svg"))
HISTORY_DIR = Path(os.environ.get("HISTORY_DIR", "assets/history"))
NAV_DIR = Path(os.environ.get("NAV_DIR", "assets/nav"))
ACTIVITY_DIR = Path(os.environ.get("ACTIVITY_DIR", "activity"))
README_PATH = Path(os.environ.get("README_PATH", "README.md"))

FILTER_START_MARKER = "<!-- VELOCITY_FILTER_START -->"
FILTER_END_MARKER = "<!-- VELOCITY_FILTER_END -->"

VIEWER_CONTRIB_QUERY = """
query($from: DateTime!, $to: DateTime!) {
  viewer {
    contributionsCollection(from: $from, to: $to) {
      contributionCalendar {
        weeks {
          contributionDays {
            date
            contributionCount
          }
        }
      }
    }
  }
}
"""

USER_CONTRIB_QUERY = """
query($login: String!, $from: DateTime!, $to: DateTime!) {
  user(login: $login) {
    contributionsCollection(from: $from, to: $to) {
      contributionCalendar {
        weeks {
          contributionDays {
            date
            contributionCount
          }
        }
      }
    }
  }
}
"""


def _graphql_post(token: str, query: str, variables: dict) -> dict:
    payload = json.dumps({"query": query, "variables": variables}).encode("utf-8")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": f"{USERNAME}-profile-velocity-generator",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    if "errors" in body:
        raise RuntimeError(f"GraphQL error: {body['errors']}")
    return body["data"]


def _fetch_chunk(username: str, first_day: dt.date, last_day: dt.date) -> dict[str, int]:
    from_iso = f"{first_day.isoformat()}T00:00:00Z"
    to_iso = f"{last_day.isoformat()}T23:59:59Z"

    pat_token = (os.environ.get("GH_STATS_TOKEN") or "").strip()
    action_token = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()

    if pat_token:
        data = _graphql_post(pat_token, VIEWER_CONTRIB_QUERY, {"from": from_iso, "to": to_iso})
        weeks = data["viewer"]["contributionsCollection"]["contributionCalendar"]["weeks"]
    elif action_token:
        data = _graphql_post(
            action_token,
            USER_CONTRIB_QUERY,
            {"login": username, "from": from_iso, "to": to_iso},
        )
        weeks = data["user"]["contributionsCollection"]["contributionCalendar"]["weeks"]
    else:
        res = subprocess.run(
            [
                "gh",
                "api",
                "graphql",
                "-F",
                f"login={username}",
                "-F",
                f"from={from_iso}",
                "-F",
                f"to={to_iso}",
                "-f",
                f"query={USER_CONTRIB_QUERY}",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        weeks = json.loads(res.stdout)["data"]["user"]["contributionsCollection"]["contributionCalendar"]["weeks"]

    counts: dict[str, int] = {}
    for week in weeks:
        for day in week.get("contributionDays", []):
            counts[day["date"]] = int(day["contributionCount"])
    return counts


def fetch_contributions_range(username: str, first_day: dt.date, last_day: dt.date) -> dict[str, int]:
    """Fetch daily contribution counts across arbitrary date spans (chunking <= 360 days per GraphQL limit)."""
    all_counts: dict[str, int] = {}
    cursor = first_day - dt.timedelta(days=1)
    target_end = last_day + dt.timedelta(days=1)
    while cursor <= target_end:
        chunk_end = min(target_end, cursor + dt.timedelta(days=350))
        all_counts.update(_fetch_chunk(username, cursor, chunk_end))
        cursor = chunk_end + dt.timedelta(days=1)
    return all_counts


def monotone_cubic_path(points: list[tuple[float, float]]) -> str:
    n = len(points)
    if n == 0:
        return ""
    if n == 1:
        x, y = points[0]
        return f"M {x:.2f} {y:.2f}"
    if n == 2:
        (x0, y0), (x1, y1) = points
        cx = (x0 + x1) / 2.0
        return f"M {x0:.2f} {y0:.2f} C {cx:.2f} {y0:.2f}, {cx:.2f} {y1:.2f}, {x1:.2f} {y1:.2f}"

    xs = [p[0] for p in points]
    ys = [p[1] for p in points]

    dxs = [xs[i + 1] - xs[i] for i in range(n - 1)]
    dys = [ys[i + 1] - ys[i] for i in range(n - 1)]
    ms = [dys[i] / dxs[i] if dxs[i] != 0 else 0.0 for i in range(n - 1)]

    tangents = [0.0] * n
    tangents[0] = ms[0]
    tangents[-1] = ms[-1]
    for i in range(1, n - 1):
        if ms[i - 1] * ms[i] <= 0:
            tangents[i] = 0.0
        else:
            dx_prev = dxs[i - 1]
            dx_next = dxs[i]
            common = dx_prev + dx_next
            tangents[i] = 3.0 * common / ((common + dx_next) / ms[i - 1] + (common + dx_prev) / ms[i])

    cmds = [f"M {xs[0]:.2f} {ys[0]:.2f}"]
    for i in range(n - 1):
        dx = dxs[i] / 3.0
        c1x = xs[i] + dx
        c1y = ys[i] + tangents[i] * dx
        c2x = xs[i + 1] - dx
        c2y = ys[i + 1] - tangents[i + 1] * dx
        cmds.append(f"C {c1x:.2f} {c1y:.2f}, {c2x:.2f} {c2y:.2f}, {xs[i + 1]:.2f} {ys[i + 1]:.2f}")
    return " ".join(cmds)


def compute_y_scale(max_val: int) -> tuple[int, int]:
    if max_val <= 6:
        return 8, 2
    if max_val <= 10:
        return 12, 3
    if max_val <= 16:
        return 16, 4
    if max_val <= 20:
        return 24, 6
    step = max(5, math.ceil(max_val / 4 / 5) * 5)
    return step * 4, step


def render_month_svg(
    year: int,
    month: int,
    daily_counts: dict[str, int],
    *,
    is_current_month: bool,
    elapsed_days: int,
) -> tuple[str, int]:
    days_in_month = calendar.monthrange(year, month)[1]
    ref_date = dt.date(year, month, 1)
    month_full = ref_date.strftime("%B %Y")
    month_abbr = ref_date.strftime("%b")

    width = 1200
    height = 320
    plot_left = 82.0
    plot_right = 1152.0
    plot_top = 78.0
    plot_bottom = 250.0
    plot_w = plot_right - plot_left
    plot_h = plot_bottom - plot_top

    plotted_days = min(elapsed_days, days_in_month) if is_current_month else days_in_month
    month_dates = [dt.date(year, month, d) for d in range(1, days_in_month + 1)]
    plotted_values = [daily_counts.get(month_dates[d - 1].isoformat(), 0) for d in range(1, plotted_days + 1)]

    month_total = sum(plotted_values)
    active_day_count = sum(1 for v in plotted_values if v > 0)
    peak_val = max(plotted_values) if plotted_values else 0
    y_max, y_step = compute_y_scale(peak_val)

    def x_for_day(day_num: int) -> float:
        if days_in_month <= 1:
            return plot_left
        return plot_left + ((day_num - 1) / (days_in_month - 1)) * plot_w

    def y_for_val(val: float) -> float:
        clamped = max(0.0, min(float(y_max), val))
        return plot_bottom - (clamped / y_max) * plot_h

    y_grid_svg = []
    for tick in range(0, y_max + 1, y_step):
        yy = y_for_val(tick)
        dash = "" if tick == 0 else ' stroke-dasharray="4 4"'
        stroke = "#30363D" if tick == 0 else "#1E293B"
        y_grid_svg.append(
            f'  <line x1="{plot_left:.1f}" y1="{yy:.2f}" x2="{plot_right:.1f}" y2="{yy:.2f}" stroke="{stroke}" stroke-width="1"{dash} />'
        )
        y_grid_svg.append(
            f'  <text x="{plot_left - 14:.1f}" y="{yy + 4.5:.2f}" text-anchor="end" class="axis-label">{tick}</text>'
        )

    x_grid_svg = []
    for d in range(1, days_in_month + 1):
        xx = x_for_day(d)
        is_today = is_current_month and (d == plotted_days)
        is_past = (not is_current_month) or (d < plotted_days)

        if is_today:
            x_grid_svg.append(
                f'  <line x1="{xx:.2f}" y1="{plot_top - 6:.1f}" x2="{xx:.2f}" y2="{plot_bottom:.1f}" stroke="#38BDF8" stroke-width="1.25" stroke-dasharray="4 4" stroke-opacity="0.55" />'
            )
            x_grid_svg.append(
                f'  <rect x="{xx - 24:.2f}" y="{plot_bottom + 9:.1f}" width="48" height="20" rx="6" fill="#0F2942" stroke="#38BDF8" stroke-width="1" stroke-opacity="0.7" />'
            )
            x_grid_svg.append(
                f'  <text x="{xx:.2f}" y="{plot_bottom + 23:.1f}" text-anchor="middle" class="today-tick">{month_abbr} {d}</text>'
            )
        else:
            line_opacity = "0.5" if is_past else "0.28"
            x_grid_svg.append(
                f'  <line x1="{xx:.2f}" y1="{plot_top:.1f}" x2="{xx:.2f}" y2="{plot_bottom:.1f}" stroke="#1E293B" stroke-width="1" stroke-dasharray="2 4" stroke-opacity="{line_opacity}" />'
            )
            if d == 1 and not (is_current_month and plotted_days == 2):
                lbl = f"{month_abbr} 1"
            elif d == days_in_month and not (is_current_month and plotted_days == days_in_month - 1):
                lbl = f"{month_abbr} {d}"
            else:
                lbl = str(d)
            cls = "axis-label-past" if is_past else "axis-label-future"
            x_grid_svg.append(
                f'  <text x="{xx:.2f}" y="{plot_bottom + 23:.1f}" text-anchor="middle" class="{cls}">{lbl}</text>'
            )

    active_points = [(x_for_day(d), y_for_val(plotted_values[d - 1])) for d in range(1, plotted_days + 1)]

    curve_svg = []
    if len(active_points) == 1:
        x0, y0 = active_points[0]
        curve_svg.append(
            f'  <rect x="{x0:.2f}" y="{y0:.2f}" width="18.0" height="{max(0.0, plot_bottom - y0):.2f}" rx="4" fill="url(#areaGrad)" />'
        )
    elif len(active_points) >= 2:
        line_path = monotone_cubic_path(active_points)
        first_x, _ = active_points[0]
        last_x, _ = active_points[-1]
        area_path = f"{line_path} L {last_x:.2f} {plot_bottom:.2f} L {first_x:.2f} {plot_bottom:.2f} Z"
        curve_svg.append(f'  <path d="{area_path}" fill="url(#areaGrad)" class="fade-in" />')
        curve_svg.append(
            f'  <path d="{line_path}" fill="none" stroke="#3B82F6" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round" class="fade-in" />'
        )

    points_svg = []
    n_pts = len(plotted_values)
    for idx, (px, py) in enumerate(active_points):
        val = plotted_values[idx]
        day_num = idx + 1
        is_today = is_current_month and (day_num == plotted_days)

        if is_today:
            points_svg.append(
                f'  <circle cx="{px:.2f}" cy="{py:.2f}" r="9" fill="#10B981" fill-opacity="0.22" />'
            )
            points_svg.append(
                f'  <circle cx="{px:.2f}" cy="{py:.2f}" r="5.5" fill="#10B981" stroke="#0D1117" stroke-width="2" />'
            )
        else:
            points_svg.append(
                f'  <circle cx="{px:.2f}" cy="{py:.2f}" r="4.5" fill="#10B981" stroke="#0D1117" stroke-width="1.75" />'
            )

        prev_v = plotted_values[idx - 1] if idx > 0 else -1
        next_v = plotted_values[idx + 1] if idx < n_pts - 1 else -1
        is_local_crest = val >= 3 and val >= prev_v and val > next_v
        is_peak = val > 0 and val == peak_val
        if (val > 0 and n_pts <= 12) or is_today or is_peak or is_local_crest:
            label_y = max(plot_top - 8.0, py - 11.5)
            points_svg.append(
                f'  <text x="{px:.2f}" y="{label_y:.2f}" text-anchor="middle" class="val-label">{val}</text>'
            )

    contrib_word = "Contribution" if month_total == 1 else "Contributions"
    if is_current_month:
        summary_text = f"{month_total} {contrib_word} in {month_abbr}  •  Peak: {peak_val}/day  •  Through {month_abbr} {plotted_days}"
    else:
        day_word = "Active Day" if active_day_count == 1 else "Active Days"
        summary_text = f"{month_total} {contrib_word} in {month_abbr}  •  Peak: {peak_val}/day  •  {active_day_count} {day_word}"

    y_grid_block = "\n".join(y_grid_svg)
    x_grid_block = "\n".join(x_grid_svg)
    curve_block = "\n".join(curve_svg)
    points_block = "\n".join(points_svg)

    svg = f"""<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" fill="none" xmlns="http://www.w3.org/2000/svg" role="img" aria-labelledby="titleId descId">
  <title id="titleId">{html.escape(month_full)} — Contribution Velocity</title>
  <desc id="descId">Daily GitHub contributions for {html.escape(USERNAME)} across {html.escape(month_full)} ({month_abbr} 1 to {month_abbr} {days_in_month}).</desc>
  <defs>
    <linearGradient id="areaGrad" x1="0" y1="{plot_top}" x2="0" y2="{plot_bottom}" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#3B82F6" stop-opacity="0.36" />
      <stop offset="100%" stop-color="#3B82F6" stop-opacity="0.02" />
    </linearGradient>
  </defs>
  <style>
    .card-title {{
      font: 600 20px 'Segoe UI', Ubuntu, -apple-system, BlinkMacSystemFont, 'Helvetica Neue', sans-serif;
      fill: #60A5FA;
    }}
    .card-meta {{
      font: 500 13.5px 'Segoe UI', Ubuntu, -apple-system, BlinkMacSystemFont, 'Helvetica Neue', sans-serif;
      fill: #94A3B8;
    }}
    .axis-title {{
      font: 600 13px 'Segoe UI', Ubuntu, -apple-system, BlinkMacSystemFont, 'Helvetica Neue', sans-serif;
      fill: #64748B;
      letter-spacing: 0.4px;
    }}
    .axis-label, .axis-label-past {{
      font: 500 12.5px 'Segoe UI', Ubuntu, -apple-system, BlinkMacSystemFont, 'Helvetica Neue', sans-serif;
      fill: #94A3B8;
    }}
    .axis-label-future {{
      font: 500 12px 'Segoe UI', Ubuntu, -apple-system, BlinkMacSystemFont, 'Helvetica Neue', sans-serif;
      fill: #475569;
    }}
    .today-tick {{
      font: 700 12px 'Segoe UI', Ubuntu, -apple-system, BlinkMacSystemFont, 'Helvetica Neue', sans-serif;
      fill: #38BDF8;
    }}
    .val-label {{
      font: 700 12px 'Segoe UI', Ubuntu, -apple-system, BlinkMacSystemFont, 'Helvetica Neue', sans-serif;
      fill: #F8FAFC;
    }}
    .fade-in {{
      opacity: 0;
      animation: appear 0.55s ease-out forwards;
    }}
    @keyframes appear {{
      from {{ opacity: 0; }}
      to {{ opacity: 1; }}
    }}
  </style>

  <rect x="0.5" y="0.5" rx="14" ry="14" width="{width - 1}" height="{height - 1}" fill="#0D1117" stroke="#30363D" stroke-width="1.4" />

  <text x="{plot_left}" y="38" class="card-title">{html.escape(month_full)} — Contribution Velocity</text>
  <text x="{plot_right}" y="38" text-anchor="end" class="card-meta">{html.escape(summary_text)}</text>

  <text transform="translate(28, {(plot_top + plot_bottom) / 2:.1f}) rotate(-90)" text-anchor="middle" class="axis-title">Contributions</text>

{y_grid_block}
{x_grid_block}

{curve_block}
{points_block}

  <text x="{(plot_left + plot_right) / 2:.1f}" y="302" text-anchor="middle" class="axis-title">{html.escape(month_full)} Timeline ({month_abbr} 1 – {month_abbr} {days_in_month})</text>
</svg>
"""
    return svg, month_total


def render_ytd_overview_svg(year: int, current_month: int, month_totals: list[tuple[int, int]]) -> str:
    """Render a Year-to-Date monthly bar comparison chart (Jan .. Current Month)."""
    width = 1200
    height = 310
    plot_left = 82.0
    plot_right = 1152.0
    plot_top = 78.0
    plot_bottom = 248.0
    plot_w = plot_right - plot_left
    plot_h = plot_bottom - plot_top

    max_val = max((tot for _, tot in month_totals), default=0)
    y_max, y_step = compute_y_scale(max_val)
    ytd_sum = sum(tot for _, tot in month_totals)
    best_m, best_tot = max(month_totals, key=lambda x: x[1]) if month_totals else (1, 0)
    best_name = dt.date(year, best_m, 1).strftime("%b")
    end_abbr = dt.date(year, current_month, 1).strftime("%b")

    def y_for_val(val: float) -> float:
        return plot_bottom - (min(float(y_max), max(0.0, val)) / y_max) * plot_h

    y_grid_svg = []
    for tick in range(0, y_max + 1, y_step):
        yy = y_for_val(tick)
        dash = "" if tick == 0 else ' stroke-dasharray="4 4"'
        stroke = "#30363D" if tick == 0 else "#1E293B"
        y_grid_svg.append(
            f'  <line x1="{plot_left:.1f}" y1="{yy:.2f}" x2="{plot_right:.1f}" y2="{yy:.2f}" stroke="{stroke}" stroke-width="1"{dash} />'
        )
        y_grid_svg.append(
            f'  <text x="{plot_left - 14:.1f}" y="{yy + 4.5:.2f}" text-anchor="end" class="axis-label">{tick}</text>'
        )

    slot_w = plot_w / 12.0
    bar_w = min(46.0, slot_w * 0.56)
    bars_svg = []

    totals_by_m = dict(month_totals)
    for m in range(1, 13):
        cx = plot_left + (m - 0.5) * slot_w
        m_abbr = dt.date(year, m, 1).strftime("%b")
        is_future_month = m > current_month
        is_curr = m == current_month
        val = totals_by_m.get(m, 0)

        if is_future_month:
            bars_svg.append(
                f'  <text x="{cx:.2f}" y="{plot_bottom + 24:.1f}" text-anchor="middle" class="axis-label-future">{m_abbr}</text>'
            )
            continue

        by = y_for_val(val)
        bh = max(3.0 if val > 0 else 0.0, plot_bottom - by)
        bx = cx - bar_w / 2.0
        grad_id = "barActiveGrad" if is_curr else "barMonthGrad"

        if bh > 0:
            bars_svg.append(
                f'  <rect x="{bx:.2f}" y="{plot_bottom - bh:.2f}" width="{bar_w:.2f}" height="{bh:.2f}" rx="6" fill="url(#{grad_id})" />'
            )
        else:
            bars_svg.append(
                f'  <rect x="{bx:.2f}" y="{plot_bottom - 2:.2f}" width="{bar_w:.2f}" height="2" rx="1" fill="#1E293B" />'
            )

        bars_svg.append(
            f'  <text x="{cx:.2f}" y="{plot_bottom - bh - 9:.2f}" text-anchor="middle" class="val-label">{val}</text>'
        )

        if is_curr:
            bars_svg.append(
                f'  <rect x="{cx - 24:.2f}" y="{plot_bottom + 9:.1f}" width="48" height="20" rx="6" fill="#0F2942" stroke="#38BDF8" stroke-width="1" stroke-opacity="0.7" />'
            )
            bars_svg.append(
                f'  <text x="{cx:.2f}" y="{plot_bottom + 23:.1f}" text-anchor="middle" class="today-tick">{m_abbr}</text>'
            )
        else:
            bars_svg.append(
                f'  <text x="{cx:.2f}" y="{plot_bottom + 23:.1f}" text-anchor="middle" class="axis-label">{m_abbr}</text>'
            )

    summary_text = f"{ytd_sum} Contributions (Jan – {end_abbr} {year})  •  Top Month: {best_name} ({best_tot})"
    y_block = "\n".join(y_grid_svg)
    b_block = "\n".join(bars_svg)

    return f"""<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" fill="none" xmlns="http://www.w3.org/2000/svg" role="img">
  <title>{year} Monthly Overview (Jan – {end_abbr})</title>
  <defs>
    <linearGradient id="barMonthGrad" x1="0" y1="{plot_top}" x2="0" y2="{plot_bottom}" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#3B82F6" stop-opacity="0.95" />
      <stop offset="100%" stop-color="#1D4ED8" stop-opacity="0.55" />
    </linearGradient>
    <linearGradient id="barActiveGrad" x1="0" y1="{plot_top}" x2="0" y2="{plot_bottom}" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="#10B981" stop-opacity="0.95" />
      <stop offset="100%" stop-color="#059669" stop-opacity="0.55" />
    </linearGradient>
  </defs>
  <style>
    .card-title {{ font: 600 20px 'Segoe UI', Ubuntu, -apple-system, sans-serif; fill: #60A5FA; }}
    .card-meta {{ font: 500 13.5px 'Segoe UI', Ubuntu, -apple-system, sans-serif; fill: #94A3B8; }}
    .axis-title {{ font: 600 13px 'Segoe UI', Ubuntu, -apple-system, sans-serif; fill: #64748B; }}
    .axis-label {{ font: 600 12.5px 'Segoe UI', Ubuntu, -apple-system, sans-serif; fill: #94A3B8; }}
    .axis-label-future {{ font: 500 12px 'Segoe UI', Ubuntu, -apple-system, sans-serif; fill: #334155; }}
    .today-tick {{ font: 700 12px 'Segoe UI', Ubuntu, -apple-system, sans-serif; fill: #38BDF8; }}
    .val-label {{ font: 700 12px 'Segoe UI', Ubuntu, -apple-system, sans-serif; fill: #F8FAFC; }}
  </style>
  <rect x="0.5" y="0.5" rx="14" ry="14" width="{width - 1}" height="{height - 1}" fill="#0D1117" stroke="#30363D" stroke-width="1.4" />
  <text x="{plot_left}" y="38" class="card-title">{year} Monthly Overview — Jan to {end_abbr} {year}</text>
  <text x="{plot_right}" y="38" text-anchor="end" class="card-meta">{html.escape(summary_text)}</text>
  <text transform="translate(28, {(plot_top + plot_bottom) / 2:.1f}) rotate(-90)" text-anchor="middle" class="axis-title">Contributions</text>
{y_block}
{b_block}
  <text x="{(plot_left + plot_right) / 2:.1f}" y="294" text-anchor="middle" class="axis-title">{year} Calendar Months (Jan – {end_abbr} Active)</text>
</svg>
"""


def render_nav_prev_svg(label: str, enabled: bool) -> str:
    w, h = 156, 36
    chevron_color = "#60A5FA" if enabled else "#334155"
    text_color = "#E2E8F0" if enabled else "#475569"
    bg = "#0D1117"
    return f"""<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}" fill="none" xmlns="http://www.w3.org/2000/svg">
  <path d="M 9 0.5 H {w - 0.5} V {h - 0.5} H 9 A 8.5 8.5 0 0 1 0.5 {h - 9} V 9 A 8.5 8.5 0 0 1 9 0.5 Z" fill="{bg}" stroke="#30363D" stroke-width="1" />
  <path d="M 22 13 L 16 18 L 22 23" stroke="{chevron_color}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" />
  <text x="86" y="22.5" text-anchor="middle" font-family="'Segoe UI', Ubuntu, -apple-system, sans-serif" font-weight="600" font-size="12.5" fill="{text_color}">{html.escape(label)}</text>
</svg>
"""


def render_nav_mid_svg(primary: str, secondary: str, is_all_open: bool = False) -> str:
    w, h = 336, 36
    bg = "#172554" if is_all_open else "#0F1D32"
    border = "#3B82F6" if is_all_open else "#30363D"
    p_color = "#F8FAFC" if is_all_open else "#60A5FA"
    s_color = "#93C5FD" if is_all_open else "#94A3B8"
    caret = "▴" if is_all_open else "▾"
    return f"""<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}" fill="none" xmlns="http://www.w3.org/2000/svg">
  <rect x="0.5" y="0.5" width="{w - 1}" height="{h - 1}" fill="{bg}" stroke="{border}" stroke-width="1" />
  <rect x="16" y="11" width="13" height="13" rx="2.5" stroke="{p_color}" stroke-width="1.6" />
  <line x1="16" y1="15" x2="29" y2="15" stroke="{p_color}" stroke-width="1.4" />
  <text x="178" y="22.5" text-anchor="middle" font-family="'Segoe UI', Ubuntu, -apple-system, sans-serif" font-size="12.5">
    <tspan font-weight="700" fill="{p_color}">{html.escape(primary)}</tspan>
    <tspan font-weight="500" fill="{s_color}">  •  {html.escape(secondary)} {caret}</tspan>
  </text>
</svg>
"""


def render_nav_next_svg(label: str, enabled: bool) -> str:
    w, h = 156, 36
    chevron_color = "#60A5FA" if enabled else "#334155"
    text_color = "#E2E8F0" if enabled else "#475569"
    bg = "#0D1117"
    return f"""<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}" fill="none" xmlns="http://www.w3.org/2000/svg">
  <path d="M 0.5 0.5 H {w - 9} A 8.5 8.5 0 0 1 {w - 0.5} 9 V {h - 9} A 8.5 8.5 0 0 1 {w - 9} {h - 0.5} H 0.5 Z" fill="{bg}" stroke="#30363D" stroke-width="1" />
  <text x="70" y="22.5" text-anchor="middle" font-family="'Segoe UI', Ubuntu, -apple-system, sans-serif" font-weight="600" font-size="12.5" fill="{text_color}">{html.escape(label)}</text>
  <path d="M {w - 22} 13 L {w - 16} 18 L {w - 22} 23" stroke="{chevron_color}" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" />
</svg>
"""


def render_month_chip_svg(label: str, active: bool, has_activity: bool, width: int = 58) -> str:
    h = 28
    bg = "#2563EB" if active else "#0D1117"
    border = "#60A5FA" if active else "#30363D"
    fg = "#FFFFFF" if active else ("#E2E8F0" if has_activity else "#64748B")
    dot = ""
    if has_activity and not active:
        dot = f'<circle cx="11" cy="14" r="2.6" fill="#10B981" />'
        tx = (width + 8) / 2.0
    else:
        tx = width / 2.0
    return f"""<svg width="{width}" height="{h}" viewBox="0 0 {width} {h}" fill="none" xmlns="http://www.w3.org/2000/svg">
  <rect x="0.5" y="0.5" rx="7" ry="7" width="{width - 1}" height="{h - 1}" fill="{bg}" stroke="{border}" stroke-width="1" />
  {dot}
  <text x="{tx:.1f}" y="18" text-anchor="middle" font-family="'Segoe UI', Ubuntu, -apple-system, sans-serif" font-weight="{'700' if active else '600'}" font-size="11.5" fill="{fg}">{html.escape(label)}</text>
</svg>
"""


def build_Timeline_months(today: dt.date) -> list[tuple[int, int]]:
    """Build ordered list of (year, month) from earliest to today.

    Includes Jan..Current Month of today.year, and if in early months of a new year (Jan-Mar),
    also retains trailing months from the prior year so `◀` always steps smoothly into last year.
    """
    months = [(today.year, m) for m in range(1, today.month + 1)]
    if today.year > 2026 and len(months) < 6:
        needed = 6 - len(months)
        prior = [(today.year - 1, m) for m in range(13 - needed, 13) if (today.year - 1, m) >= (2026, 1)]
        months = prior + months
    return months


def update_readme_filter_block(
    today: dt.date,
    prev_ym: tuple[int, int] | None,
    ytd_months: list[tuple[int, int]],
) -> None:
    if not README_PATH.exists():
        return
    content = README_PATH.read_text(encoding="utf-8")
    if FILTER_START_MARKER not in content or FILTER_END_MARKER not in content:
        return

    cur_label = today.strftime("%B %Y")
    cur_ym = (today.year, today.month)
    end_abbr = today.strftime("%b")
    prev_href = (
        f"./activity/{prev_ym[0]:04d}-{prev_ym[1]:02d}.md#contribution-velocity"
        if prev_ym
        else "#contribution-velocity"
    )
    prev_alt = (
        f"Previous Month: {dt.date(prev_ym[0], prev_ym[1], 1).strftime('%B %Y')}"
        if prev_ym
        else "Start of Timeline"
    )

    chip_parts = [
        '<a href="./activity/all-months.md#contribution-velocity"><img src="./assets/nav/chip-all.svg" height="28" alt="All Months" /></a>'
    ]
    for y, m in ytd_months:
        key = f"{y:04d}-{m:02d}"
        m_abbr = dt.date(y, m, 1).strftime("%b %Y")
        is_cur = (y, m) == cur_ym
        href = "#contribution-velocity" if is_cur else f"./activity/{key}.md#contribution-velocity"
        chip_img = f"chip-{key}-active.svg" if is_cur else f"chip-{key}.svg"
        chip_parts.append(
            f'<a href="{href}"><img src="./assets/nav/{chip_img}" height="28" alt="{m_abbr}" /></a>'
        )
    main_chips_html = " ".join(chip_parts)

    replacement = f"""{FILTER_START_MARKER}
<a id="contribution-velocity"></a>
<p align="center">
  <a href="{prev_href}"><img src="./assets/nav/main-prev.svg" height="36" alt="{prev_alt}" /></a><a href="./activity/all-months.md#contribution-velocity"><img src="./assets/nav/main-mid.svg" height="36" alt="Filter All Months (Jan - {end_abbr} {today.year})" /></a><a href="#contribution-velocity"><img src="./assets/nav/main-next.svg" height="36" alt="Latest Month ({cur_label})" /></a>
</p>
<p align="center">
  {main_chips_html}
</p>
<p align="center">
  <a href="./activity/all-months.md#contribution-velocity">
    <img src="./assets/contribution-velocity.svg" width="99.5%" alt="{cur_label} Contribution Velocity Graph" />
  </a>
</p>
{FILTER_END_MARKER}"""

    pattern = re.compile(
        re.escape(FILTER_START_MARKER) + r".*?" + re.escape(FILTER_END_MARKER),
        flags=re.DOTALL,
    )
    updated = pattern.sub(replacement, content, count=1)
    if updated != content:
        README_PATH.write_text(updated, encoding="utf-8")
        print(f"Updated interactive velocity filter block in {README_PATH}")


def main() -> None:
    tz = ZoneInfo(TIMEZONE_NAME)
    today = dt.datetime.now(tz).date()
    cur_ym = (today.year, today.month)
    end_abbr = today.strftime("%b")

    timeline_months = build_Timeline_months(today)
    ytd_months = [(today.year, m) for m in range(1, today.month + 1)]

    first_day = dt.date(timeline_months[0][0], timeline_months[0][1], 1)
    last_day = dt.date(today.year, today.month, calendar.monthrange(today.year, today.month)[1])

    counts = fetch_contributions_range(USERNAME, first_day, last_day)

    # Clean & prepare output directories
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    if NAV_DIR.exists():
        shutil.rmtree(NAV_DIR)
    NAV_DIR.mkdir(parents=True, exist_ok=True)
    if ACTIVITY_DIR.exists():
        shutil.rmtree(ACTIVITY_DIR)
    ACTIVITY_DIR.mkdir(parents=True, exist_ok=True)

    # 1. Render monthly SVGs for every month in timeline_months
    month_totals_map: dict[tuple[int, int], int] = {}
    for ym in timeline_months:
        y, m = ym
        is_cur = ym == cur_ym
        svg, total = render_month_svg(
            y,
            m,
            counts,
            is_current_month=is_cur,
            elapsed_days=today.day if is_cur else calendar.monthrange(y, m)[1],
        )
        month_totals_map[ym] = total
        if is_cur:
            OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
            OUTPUT_PATH.write_text(svg, encoding="utf-8")
        else:
            (HISTORY_DIR / f"{y:04d}-{m:02d}.svg").write_text(svg, encoding="utf-8")

    # 2. Render YTD Overview SVG (Jan .. Current Month of today.year)
    ytd_totals = [(m, month_totals_map[(today.year, m)]) for _, m in ytd_months]
    ytd_svg = render_ytd_overview_svg(today.year, today.month, ytd_totals)
    (HISTORY_DIR / "ytd-overview.svg").write_text(ytd_svg, encoding="utf-8")

    # 3. Generate reusable month filter chip SVGs for Jan .. Current Month
    (NAV_DIR / "chip-all.svg").write_text(
        render_month_chip_svg(f"All (Jan–{end_abbr})", active=False, has_activity=True, width=96),
        encoding="utf-8",
    )
    (NAV_DIR / "chip-all-active.svg").write_text(
        render_month_chip_svg(f"All (Jan–{end_abbr})", active=True, has_activity=True, width=96),
        encoding="utf-8",
    )
    for y, m in ytd_months:
        key = f"{y:04d}-{m:02d}"
        m_abbr = dt.date(y, m, 1).strftime("%b")
        has_act = month_totals_map[(y, m)] > 0
        (NAV_DIR / f"chip-{key}.svg").write_text(
            render_month_chip_svg(m_abbr, active=False, has_activity=has_act, width=54),
            encoding="utf-8",
        )
        (NAV_DIR / f"chip-{key}-active.svg").write_text(
            render_month_chip_svg(m_abbr, active=True, has_activity=has_act, width=54),
            encoding="utf-8",
        )

    def build_chips_row(active_target: str) -> str:
        """Build HTML row of clickable month filter chips inside `activity/*.md`."""
        parts = []
        all_img = "chip-all-active.svg" if active_target == "all" else "chip-all.svg"
        parts.append(
            f'<a href="./all-months.md#contribution-velocity"><img src="../assets/nav/{all_img}" height="28" alt="All Months" /></a>'
        )
        for y, m in ytd_months:
            key = f"{y:04d}-{m:02d}"
            m_abbr = dt.date(y, m, 1).strftime("%b %Y")
            is_cur = (y, m) == cur_ym
            href = (
                "../README.md#contribution-velocity"
                if is_cur
                else f"./{key}.md#contribution-velocity"
            )
            chip_img = f"chip-{key}-active.svg" if active_target == key else f"chip-{key}.svg"
            parts.append(
                f'<a href="{href}"><img src="../assets/nav/{chip_img}" height="28" alt="{m_abbr}" /></a>'
            )
        return " ".join(parts)

    # 4. Build Main README segmented nav SVGs (for current month)
    prev_of_cur = timeline_months[-2] if len(timeline_months) >= 2 else None
    (NAV_DIR / "main-prev.svg").write_text(
        render_nav_prev_svg(
            dt.date(prev_of_cur[0], prev_of_cur[1], 1).strftime("%b %Y") if prev_of_cur else "Start",
            enabled=prev_of_cur is not None,
        ),
        encoding="utf-8",
    )
    (NAV_DIR / "main-mid.svg").write_text(
        render_nav_mid_svg(today.strftime("%B %Y"), f"All (Jan–{end_abbr})", is_all_open=False),
        encoding="utf-8",
    )
    (NAV_DIR / "main-next.svg").write_text(
        render_nav_next_svg("Latest", enabled=False),
        encoding="utf-8",
    )

    # 5. Generate individual month view pages (`activity/YYYY-MM.md`) for past months
    for idx, ym in enumerate(timeline_months[:-1]):
        y, m = ym
        key = f"{y:04d}-{m:02d}"
        m_full = dt.date(y, m, 1).strftime("%B %Y")

        prev_ym = timeline_months[idx - 1] if idx > 0 else None
        next_ym = timeline_months[idx + 1]

        prev_svg_name = f"{key}-prev.svg"
        mid_svg_name = f"{key}-mid.svg"
        next_svg_name = f"{key}-next.svg"

        (NAV_DIR / prev_svg_name).write_text(
            render_nav_prev_svg(
                dt.date(prev_ym[0], prev_ym[1], 1).strftime("%b %Y") if prev_ym else "Start",
                enabled=prev_ym is not None,
            ),
            encoding="utf-8",
        )
        (NAV_DIR / mid_svg_name).write_text(
            render_nav_mid_svg(m_full, f"All (Jan–{end_abbr})", is_all_open=False),
            encoding="utf-8",
        )
        (NAV_DIR / next_svg_name).write_text(
            render_nav_next_svg(
                dt.date(next_ym[0], next_ym[1], 1).strftime("%b %Y"),
                enabled=True,
            ),
            encoding="utf-8",
        )

        prev_href = (
            f"./{prev_ym[0]:04d}-{prev_ym[1]:02d}.md#contribution-velocity"
            if prev_ym
            else "#contribution-velocity"
        )
        next_href = (
            "../README.md#contribution-velocity"
            if next_ym == cur_ym
            else f"./{next_ym[0]:04d}-{next_ym[1]:02d}.md#contribution-velocity"
        )
        chips_html = build_chips_row(key)

        md_page = f"""<div align="center">

<a id="contribution-velocity"></a>

### :bar_chart: Contribution Velocity — {m_full}

<p align="center">
  <a href="{prev_href}"><img src="../assets/nav/{prev_svg_name}" height="36" alt="Previous Month" /></a><a href="./all-months.md#contribution-velocity"><img src="../assets/nav/{mid_svg_name}" height="36" alt="Show All Months (Jan - {end_abbr} {today.year})" /></a><a href="{next_href}"><img src="../assets/nav/{next_svg_name}" height="36" alt="Next Month" /></a>
</p>

<p align="center">
  {chips_html}
</p>

<p align="center">
  <img src="../assets/history/{key}.svg" width="99.5%" alt="{m_full} Contribution Velocity" />
</p>

<p align="center">
  <sub><a href="../README.md#contribution-velocity">← Return to Current Month ({today.strftime('%B %Y')}) on Profile</a></sub>
</p>

</div>
"""
        (ACTIVITY_DIR / f"{key}.md").write_text(md_page, encoding="utf-8")

    # 6. Generate All-Months Filter Overview Page (`activity/all-months.md`)
    (NAV_DIR / "all-prev.svg").write_text(
        render_nav_prev_svg(
            dt.date(prev_of_cur[0], prev_of_cur[1], 1).strftime("%b %Y") if prev_of_cur else "Start",
            enabled=prev_of_cur is not None,
        ),
        encoding="utf-8",
    )
    (NAV_DIR / "all-mid.svg").write_text(
        render_nav_mid_svg(f"All Months (Jan–{end_abbr} {today.year})", f"Close to {end_abbr}", is_all_open=True),
        encoding="utf-8",
    )
    (NAV_DIR / "all-next.svg").write_text(
        render_nav_next_svg(today.strftime("%b %Y"), enabled=True),
        encoding="utf-8",
    )

    all_prev_href = (
        f"./{prev_of_cur[0]:04d}-{prev_of_cur[1]:02d}.md#contribution-velocity"
        if prev_of_cur
        else "../README.md#contribution-velocity"
    )
    all_chips_html = build_chips_row("all")

    stacked_cards = []
    for y, m in reversed(ytd_months):
        m_full = dt.date(y, m, 1).strftime("%B %Y")
        if (y, m) == cur_ym:
            svg_rel = "../assets/contribution-velocity.svg"
            link_rel = "../README.md#contribution-velocity"
        else:
            key = f"{y:04d}-{m:02d}"
            svg_rel = f"../assets/history/{key}.svg"
            link_rel = f"./{key}.md#contribution-velocity"
        stacked_cards.append(
            f'<p align="center">\n  <a href="{link_rel}">\n    <img src="{svg_rel}" width="99.5%" alt="{m_full} Contribution Velocity" />\n  </a>\n</p>'
        )
    stacked_block = "\n\n".join(stacked_cards)

    all_md = f"""<div align="center">

<a id="contribution-velocity"></a>

### :bar_chart: {today.year} Contribution Velocity — All Months (Jan – {end_abbr})

<p align="center">
  <a href="{all_prev_href}"><img src="../assets/nav/all-prev.svg" height="36" alt="Previous Month" /></a><a href="../README.md#contribution-velocity"><img src="../assets/nav/all-mid.svg" height="36" alt="Back to Current Month ({today.strftime('%B %Y')})" /></a><a href="../README.md#contribution-velocity"><img src="../assets/nav/all-next.svg" height="36" alt="Current Month ({today.strftime('%B %Y')})" /></a>
</p>

<p align="center">
  {all_chips_html}
</p>

<p align="center">
  <img src="../assets/history/ytd-overview.svg" width="99.5%" alt="{today.year} Monthly Overview (Jan - {end_abbr})" />
</p>

---

#### Monthly Breakdown ({end_abbr} {today.year} → Jan {today.year})

{stacked_block}

<p align="center">
  <sub><a href="../README.md#contribution-velocity">← Return to @Ru-Rus Profile README</a></sub>
</p>

</div>
"""
    (ACTIVITY_DIR / "all-months.md").write_text(all_md, encoding="utf-8")

    # 7. Sync README.md filter bar + graph
    update_readme_filter_block(today, prev_of_cur, ytd_months)
    print(
        f"Generated interactive filter bar + {len(timeline_months)} monthly views + YTD overview "
        f"(Jan–{end_abbr} {today.year}: {sum(t for _, t in ytd_totals)} contributions)."
    )


if __name__ == "__main__":
    main()
