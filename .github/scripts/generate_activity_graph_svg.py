#!/usr/bin/env python3
"""Generate a dynamic Current-Month Contribution Velocity SVG graph for GitHub Profile README.

Automatically adapts to the current calendar month/year (e.g., December 2026: Dec 1 - Dec 31),
plots daily contributions from Day 1 through Today, and leaves upcoming days of the month clean
instead of flat-lining at zero.
"""

from __future__ import annotations

import calendar
import datetime as dt
import html
import json
import math
import os
import subprocess
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

USERNAME = os.environ.get("GITHUB_USERNAME", "Ru-Rus")
TIMEZONE_NAME = os.environ.get("PROFILE_TIMEZONE", "Asia/Manila")
OUTPUT_PATH = Path(os.environ.get("OUTPUT_PATH", "assets/contribution-velocity.svg"))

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


def fetch_month_contributions(username: str, first_day: dt.date, last_day: dt.date) -> dict[str, int]:
    """Fetch daily contribution counts covering [first_day, last_day]."""
    # Query 1 day wider on both sides in UTC so timezone offsets never clip boundary dates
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
        return 20, 5
    step = max(5, math.ceil(max_val / 4 / 5) * 5)
    return step * 4, step


def render_svg(today: dt.date, daily_counts: dict[str, int]) -> str:
    year, month = today.year, today.month
    days_in_month = calendar.monthrange(year, month)[1]
    month_full = today.strftime("%B %Y")         # e.g., "December 2026"
    month_abbr = today.strftime("%b")             # e.g., "Dec"

    width = 1200
    height = 320
    plot_left = 82.0
    plot_right = 1152.0
    plot_top = 78.0
    plot_bottom = 250.0
    plot_w = plot_right - plot_left
    plot_h = plot_bottom - plot_top

    elapsed_days = today.day
    month_dates = [dt.date(year, month, d) for d in range(1, days_in_month + 1)]
    elapsed_values = [daily_counts.get(month_dates[d - 1].isoformat(), 0) for d in range(1, elapsed_days + 1)]

    month_total = sum(elapsed_values)
    peak_val = max(elapsed_values) if elapsed_values else 0
    y_max, y_step = compute_y_scale(peak_val)

    def x_for_day(day_num: int) -> float:
        if days_in_month <= 1:
            return plot_left
        return plot_left + ((day_num - 1) / (days_in_month - 1)) * plot_w

    def y_for_val(val: float) -> float:
        clamped = max(0.0, min(float(y_max), val))
        return plot_bottom - (clamped / y_max) * plot_h

    # Horizontal Y gridlines & labels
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

    # Vertical X gridlines & day labels across full current month (1 .. days_in_month)
    x_grid_svg = []
    for d in range(1, days_in_month + 1):
        xx = x_for_day(d)
        is_today = d == elapsed_days
        is_past = d < elapsed_days

        if is_today:
            # Highlight Today's vertical marker across the chart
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
            line_opacity = "0.55" if is_past else "0.28"
            x_grid_svg.append(
                f'  <line x1="{xx:.2f}" y1="{plot_top:.1f}" x2="{xx:.2f}" y2="{plot_bottom:.1f}" stroke="#1E293B" stroke-width="1" stroke-dasharray="2 4" stroke-opacity="{line_opacity}" />'
            )
            if d == 1 and elapsed_days != 2:
                lbl = f"{month_abbr} 1"
            elif d == days_in_month and elapsed_days != days_in_month - 1:
                lbl = f"{month_abbr} {d}"
            else:
                lbl = str(d)
            cls = "axis-label-past" if is_past else "axis-label-future"
            x_grid_svg.append(
                f'  <text x="{xx:.2f}" y="{plot_bottom + 23:.1f}" text-anchor="middle" class="{cls}">{lbl}</text>'
            )

    # Active points for elapsed days only (Day 1 .. Today) — NO fake zeros in future days!
    active_points = [(x_for_day(d), y_for_val(elapsed_values[d - 1])) for d in range(1, elapsed_days + 1)]

    curve_svg = []
    if len(active_points) == 1:
        x0, y0 = active_points[0]
        bar_w = 18.0
        curve_svg.append(
            f'  <rect x="{x0:.2f}" y="{y0:.2f}" width="{bar_w:.1f}" height="{max(0.0, plot_bottom - y0):.2f}" rx="4" fill="url(#areaGrad)" />'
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

    # Data points & value callouts
    points_svg = []
    for idx, (px, py) in enumerate(active_points):
        val = elapsed_values[idx]
        day_num = idx + 1
        is_today = day_num == elapsed_days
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

        # Show crisp integer badge above non-zero points when <= 16 days elapsed, or on Today & Peak day all month
        is_peak = val > 0 and val == peak_val
        if (val > 0 and elapsed_days <= 16) or is_today or is_peak:
            label_y = max(plot_top - 8.0, py - 12.0)
            points_svg.append(
                f'  <text x="{px:.2f}" y="{label_y:.2f}" text-anchor="middle" class="val-label">{val}</text>'
            )

    contrib_word = "Contribution" if month_total == 1 else "Contributions"
    summary_text = f"{month_total} {contrib_word} in {month_abbr}  •  Peak: {peak_val}/day  •  Through {month_abbr} {elapsed_days}"

    y_grid_block = "\n".join(y_grid_svg)
    x_grid_block = "\n".join(x_grid_svg)
    curve_block = "\n".join(curve_svg)
    points_block = "\n".join(points_svg)

    return f"""<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" fill="none" xmlns="http://www.w3.org/2000/svg" role="img" aria-labelledby="titleId descId">
  <title id="titleId">{html.escape(month_full)} — Contribution Velocity</title>
  <desc id="descId">Daily GitHub contributions for {html.escape(USERNAME)} across {html.escape(month_full)} ({month_abbr} 1 to {month_abbr} {days_in_month}), updated automatically.</desc>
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

  <!-- Active Month-to-Date Curve & Area -->
{curve_block}
{points_block}

  <!-- X-Axis Caption -->
  <text x="{(plot_left + plot_right) / 2:.1f}" y="302" text-anchor="middle" class="axis-title">{html.escape(month_full)} Timeline ({month_abbr} 1 – {month_abbr} {days_in_month})</text>
</svg>
"""


def main() -> None:
    tz = ZoneInfo(TIMEZONE_NAME)
    today = dt.datetime.now(tz).date()
    days_in_month = calendar.monthrange(today.year, today.month)[1]
    first_day = dt.date(today.year, today.month, 1)
    last_day = dt.date(today.year, today.month, days_in_month)

    counts = fetch_month_contributions(USERNAME, first_day, last_day)
    svg = render_svg(today, counts)
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(svg, encoding="utf-8")

    elapsed_vals = [counts.get(dt.date(today.year, today.month, d).isoformat(), 0) for d in range(1, today.day + 1)]
    print(
        f"Wrote {OUTPUT_PATH} for {today.strftime('%B %Y')} (through {today.isoformat()} in {TIMEZONE_NAME}): "
        f"month_total={sum(elapsed_vals)}, daily={elapsed_vals}"
    )


if __name__ == "__main__":
    main()
