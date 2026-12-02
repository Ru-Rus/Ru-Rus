#!/usr/bin/env python3
"""Generate Current-Month Contribution Velocity SVG + Auto-Managed Per-Month History Archive.

- Renders `assets/contribution-velocity.svg` for the active calendar month (month-to-date, no future 0 drop).
- Renders `assets/history/YYYY-MM.svg` for completed previous months (e.g., November 2026, October 2026).
- Automatically updates the collapsible `<details>` archive drawer in `README.md` whenever months roll over.
"""

from __future__ import annotations

import calendar
import datetime as dt
import html
import json
import math
import os
import re
import subprocess
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

USERNAME = os.environ.get("GITHUB_USERNAME", "Ru-Rus")
TIMEZONE_NAME = os.environ.get("PROFILE_TIMEZONE", "Asia/Manila")
OUTPUT_PATH = Path(os.environ.get("OUTPUT_PATH", "assets/contribution-velocity.svg"))
HISTORY_DIR = Path(os.environ.get("HISTORY_DIR", "assets/history"))
README_PATH = Path(os.environ.get("README_PATH", "README.md"))

MAX_ARCHIVE_MONTHS = 6
EARLIEST_ARCHIVE_YM = (2026, 10)  # Start archive from October 2026 onward

ARCHIVE_START_MARKER = "<!-- MONTHLY_ARCHIVE_START -->"
ARCHIVE_END_MARKER = "<!-- MONTHLY_ARCHIVE_END -->"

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


def fetch_contributions_range(username: str, first_day: dt.date, last_day: dt.date) -> dict[str, int]:
    """Fetch daily contribution counts covering [first_day, last_day] (max 1 year per GitHub GraphQL rules)."""
    from_iso = f"{(first_day - dt.timedelta(days=1)).isoformat()}T00:00:00Z"
    to_iso = f"{(last_day + dt.timedelta(days=1)).isoformat()}T23:59:59Z"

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


def monotone_cubic_path(points: list[tuple[float, float]]) -> str:
    """Build a smooth monotone cubic Bezier SVG path that never overshoots below 0 or above peaks."""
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
    """Return (y_max, y_step) using clean integer ticks."""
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
    """Render a monthly contribution velocity SVG and return (svg_markup, month_total)."""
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

        # Label non-zero points when <= 12 days plotted, OR local maxima/crests on full months so peaks stand out cleanly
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

  <!-- Header -->
  <text x="{plot_left}" y="38" class="card-title">{html.escape(month_full)} — Contribution Velocity</text>
  <text x="{plot_right}" y="38" text-anchor="end" class="card-meta">{html.escape(summary_text)}</text>

  <!-- Y-Axis Rotated Title -->
  <text transform="translate(28, {(plot_top + plot_bottom) / 2:.1f}) rotate(-90)" text-anchor="middle" class="axis-title">Contributions</text>

  <!-- Gridlines & Ticks -->
{y_grid_block}
{x_grid_block}

  <!-- Curve & Points -->
{curve_block}
{points_block}

  <!-- X-Axis Caption -->
  <text x="{(plot_left + plot_right) / 2:.1f}" y="302" text-anchor="middle" class="axis-title">{html.escape(month_full)} Timeline ({month_abbr} 1 – {month_abbr} {days_in_month})</text>
</svg>
"""
    return svg, month_total


def get_completed_archive_months(today: dt.date) -> list[tuple[int, int]]:
    """Return completed (year, month) pairs newest-first, up to MAX_ARCHIVE_MONTHS back to EARLIEST_ARCHIVE_YM."""
    months: list[tuple[int, int]] = []
    y, m = today.year, today.month
    for _ in range(MAX_ARCHIVE_MONTHS):
        m -= 1
        if m == 0:
            m = 12
            y -= 1
        if (y, m) < EARLIEST_ARCHIVE_YM:
            break
        months.append((y, m))
    return months


def update_readme_archive_section(archived_entries: list[dict]) -> None:
    """Update README.md between MONTHLY_ARCHIVE_START and MONTHLY_ARCHIVE_END markers."""
    if not README_PATH.exists():
        return
    content = README_PATH.read_text(encoding="utf-8")
    if ARCHIVE_START_MARKER not in content or ARCHIVE_END_MARKER not in content:
        return

    if not archived_entries:
        replacement = f"{ARCHIVE_START_MARKER}\n{ARCHIVE_END_MARKER}"
    else:
        pills = " • ".join(f"{e['label']} ({e['total']})" for e in archived_entries)
        cards = "\n".join(
            f'  <p align="center">\n    <a href="https://github.com/{USERNAME}">\n      <img src="./{e["rel_path"]}" width="99.5%" alt="{e["label"]} Contribution Velocity" />\n    </a>\n  </p>'
            for e in archived_entries
        )
        replacement = f"""{ARCHIVE_START_MARKER}
<details>
  <summary><b>📅 View Previous Monthly Velocity Graphs</b> — <sub>{pills}</sub></summary>
  <br>
{cards}
</details>
{ARCHIVE_END_MARKER}"""

    pattern = re.compile(
        re.escape(ARCHIVE_START_MARKER) + r".*?" + re.escape(ARCHIVE_END_MARKER),
        flags=re.DOTALL,
    )
    updated = pattern.sub(replacement, content, count=1)
    if updated != content:
        README_PATH.write_text(updated, encoding="utf-8")
        print(f"Updated monthly archive section in {README_PATH}")


def main() -> None:
    tz = ZoneInfo(TIMEZONE_NAME)
    today = dt.datetime.now(tz).date()

    archive_months = get_completed_archive_months(today)
    earliest_ym = archive_months[-1] if archive_months else (today.year, today.month)
    range_start = dt.date(earliest_ym[0], earliest_ym[1], 1)
    current_last_day = dt.date(today.year, today.month, calendar.monthrange(today.year, today.month)[1])

    counts = fetch_contributions_range(USERNAME, range_start, current_last_day)

    # 1. Render current month SVG
    current_svg, current_total = render_month_svg(
        today.year,
        today.month,
        counts,
        is_current_month=True,
        elapsed_days=today.day,
    )
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(current_svg, encoding="utf-8")
    print(f"Wrote current month {OUTPUT_PATH} ({today.strftime('%B %Y')}: {current_total} contributions)")

    # 2. Render completed archive month SVGs (newest-first)
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    archived_entries: list[dict] = []
    for y, m in archive_months:
        hist_svg, hist_total = render_month_svg(
            y,
            m,
            counts,
            is_current_month=False,
            elapsed_days=calendar.monthrange(y, m)[1],
        )
        filename = f"{y:04d}-{m:02d}.svg"
        hist_path = HISTORY_DIR / filename
        hist_path.write_text(hist_svg, encoding="utf-8")
        label = dt.date(y, m, 1).strftime("%B %Y")
        archived_entries.append(
            {
                "label": label,
                "total": hist_total,
                "rel_path": f"assets/history/{filename}",
            }
        )
        print(f"Wrote archive month {hist_path} ({label}: {hist_total} contributions)")

    # 3. Sync collapsible archive drawer in README.md
    update_readme_archive_section(archived_entries)


if __name__ == "__main__":
    main()
