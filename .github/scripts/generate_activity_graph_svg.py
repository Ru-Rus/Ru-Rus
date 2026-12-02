#!/usr/bin/env python3
"""Generate the Contribution Velocity SVG graph (`assets/contribution-velocity.svg`)."""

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

# ==============================================================================
# 📅 EASY DATE RANGE CONFIGURATION — Edit START_DATE and END_DATE here anytime!
# ==============================================================================
# How to update the graph for a new month or custom range:
#   1. Edit START_DATE and END_DATE below using "YYYY-MM-DD" format.
#      Examples:
#        December 2026 -> START_DATE = "2026-12-01", END_DATE = "2026-12-31"
#        January 2027  -> START_DATE = "2027-01-01", END_DATE = "2027-01-31"
#        November 2026 -> START_DATE = "2026-11-01", END_DATE = "2026-11-30"
#   2. Commit & push this file — GitHub Actions will automatically regenerate
#      `assets/contribution-velocity.svg` within seconds!
#
# Tip: If you ever want the graph to switch months automatically without editing,
#      set USE_CUSTOM_DATE_RANGE = False.
# ==============================================================================
USE_CUSTOM_DATE_RANGE = True
START_DATE = "2026-12-01"   # <-- Change start date here (YYYY-MM-DD)
END_DATE = "2026-12-31"     # <-- Change end date here   (YYYY-MM-DD)
# ==============================================================================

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


def fetch_contributions_range(username: str, first_day: dt.date, last_day: dt.date) -> dict[str, int]:
    """Fetch daily contribution counts covering [first_day, last_day]."""
    all_counts: dict[str, int] = {}
    cursor = first_day - dt.timedelta(days=1)
    target_end = last_day + dt.timedelta(days=1)

    pat_token = (os.environ.get("GH_STATS_TOKEN") or "").strip()
    action_token = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()

    while cursor <= target_end:
        chunk_end = min(target_end, cursor + dt.timedelta(days=350))
        from_iso = f"{cursor.isoformat()}T00:00:00Z"
        to_iso = f"{chunk_end.isoformat()}T23:59:59Z"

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

        for week in weeks:
            for day in week.get("contributionDays", []):
                all_counts[day["date"]] = int(day["contributionCount"])

        cursor = chunk_end + dt.timedelta(days=1)

    return all_counts


def monotone_cubic_path(points: list[tuple[float, float]]) -> str:
    """Build a smooth monotone cubic Bezier SVG path without overshooting."""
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


def format_range_header(start_date: dt.date, end_date: dt.date) -> tuple[str, str]:
    """Build clean header title and footer caption for single-month or custom date ranges."""
    same_month = (
        start_date.year == end_date.year
        and start_date.month == end_date.month
        and start_date.day == 1
        and end_date.day == calendar.monthrange(start_date.year, start_date.month)[1]
    )
    if same_month:
        month_full = start_date.strftime("%B %Y")
        m_abbr = start_date.strftime("%b")
        return f"{month_full} — Contribution Velocity", f"{month_full} Timeline ({m_abbr} 1 – {m_abbr} {end_date.day})"

    if start_date.year == end_date.year:
        span = f"{start_date.strftime('%b %-d')} – {end_date.strftime('%b %-d, %Y')}"
    else:
        span = f"{start_date.strftime('%b %-d, %Y')} – {end_date.strftime('%b %-d, %Y')}"
    return f"Contribution Velocity ({span})", f"Timeline ({span})"


def render_range_svg(start_date: dt.date, end_date: dt.date, today: dt.date, daily_counts: dict[str, int]) -> str:
    total_days = (end_date - start_date).days + 1
    all_dates = [start_date + dt.timedelta(days=i) for i in range(total_days)]

    # Only plot up through Today so upcoming future dates in the active month never flat-line at 0
    plotted_dates = [d for d in all_dates if d <= today]
    plotted_values = [daily_counts.get(d.isoformat(), 0) for d in plotted_dates]

    period_total = sum(plotted_values)
    active_day_count = sum(1 for v in plotted_values if v > 0)
    peak_val = max(plotted_values) if plotted_values else 0
    y_max, y_step = compute_y_scale(peak_val)

    width = 1200
    height = 320
    plot_left = 82.0
    plot_right = 1152.0
    plot_top = 78.0
    plot_bottom = 250.0
    plot_w = plot_right - plot_left
    plot_h = plot_bottom - plot_top

    def x_for_idx(idx: int) -> float:
        if total_days <= 1:
            return plot_left
        return plot_left + (idx / (total_days - 1)) * plot_w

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

    # Choose clean X-axis tick interval if someone sets a wide multi-month range (e.g. > 35 days)
    tick_stride = 1 if total_days <= 35 else max(2, math.ceil(total_days / 24))
    today_in_range = start_date <= today <= end_date and today < end_date
    today_idx = (today - start_date).days if today_in_range else -1

    x_grid_svg = []
    for idx, d in enumerate(all_dates):
        xx = x_for_idx(idx)
        is_today_marker = idx == today_idx
        is_past = d <= today

        if is_today_marker:
            lbl_today = d.strftime("%b %-d")
            x_grid_svg.append(
                f'  <line x1="{xx:.2f}" y1="{plot_top - 6:.1f}" x2="{xx:.2f}" y2="{plot_bottom:.1f}" stroke="#38BDF8" stroke-width="1.25" stroke-dasharray="4 4" stroke-opacity="0.55" />'
            )
            x_grid_svg.append(
                f'  <rect x="{xx - 24:.2f}" y="{plot_bottom + 9:.1f}" width="48" height="20" rx="6" fill="#0F2942" stroke="#38BDF8" stroke-width="1" stroke-opacity="0.7" />'
            )
            x_grid_svg.append(
                f'  <text x="{xx:.2f}" y="{plot_bottom + 23:.1f}" text-anchor="middle" class="today-tick">{lbl_today}</text>'
            )
            continue

        line_opacity = "0.5" if is_past else "0.28"
        if idx % tick_stride == 0 or idx == total_days - 1:
            x_grid_svg.append(
                f'  <line x1="{xx:.2f}" y1="{plot_top:.1f}" x2="{xx:.2f}" y2="{plot_bottom:.1f}" stroke="#1E293B" stroke-width="1" stroke-dasharray="2 4" stroke-opacity="{line_opacity}" />'
            )
            is_first = idx == 0
            is_last = idx == total_days - 1
            if is_first and today_idx != 1:
                lbl = d.strftime("%b %-d")
            elif is_last and today_idx != total_days - 2:
                lbl = d.strftime("%b %-d")
            elif d.day == 1 and total_days > 31:
                lbl = d.strftime("%b 1")
            else:
                lbl = str(d.day)
            cls = "axis-label-past" if is_past else "axis-label-future"
            x_grid_svg.append(
                f'  <text x="{xx:.2f}" y="{plot_bottom + 23:.1f}" text-anchor="middle" class="{cls}">{lbl}</text>'
            )

    active_points = [(x_for_idx(i), y_for_val(plotted_values[i])) for i in range(len(plotted_values))]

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
        is_today = idx == today_idx

        if is_today:
            points_svg.append(f'  <circle cx="{px:.2f}" cy="{py:.2f}" r="9" fill="#10B981" fill-opacity="0.22" />')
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

    title_text, caption_text = format_range_header(start_date, end_date)
    contrib_word = "Contribution" if period_total == 1 else "Contributions"
    if today_in_range:
        summary_text = f"{period_total} {contrib_word}  •  Peak: {peak_val}/day  •  Through {today.strftime('%b %-d')}"
    else:
        day_word = "Active Day" if active_day_count == 1 else "Active Days"
        summary_text = f"{period_total} {contrib_word}  •  Peak: {peak_val}/day  •  {active_day_count} {day_word}"

    y_grid_block = "\n".join(y_grid_svg)
    x_grid_block = "\n".join(x_grid_svg)
    curve_block = "\n".join(curve_svg)
    points_block = "\n".join(points_svg)

    return f"""<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" fill="none" xmlns="http://www.w3.org/2000/svg" role="img" aria-labelledby="titleId descId">
  <title id="titleId">{html.escape(title_text)}</title>
  <desc id="descId">Daily GitHub contributions for {html.escape(USERNAME)} ({html.escape(caption_text)}).</desc>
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

  <text x="{plot_left}" y="38" class="card-title">{html.escape(title_text)}</text>
  <text x="{plot_right}" y="38" text-anchor="end" class="card-meta">{html.escape(summary_text)}</text>

  <text transform="translate(28, {(plot_top + plot_bottom) / 2:.1f}) rotate(-90)" text-anchor="middle" class="axis-title">Contributions</text>

{y_grid_block}
{x_grid_block}

{curve_block}
{points_block}

  <text x="{(plot_left + plot_right) / 2:.1f}" y="302" text-anchor="middle" class="axis-title">{html.escape(caption_text)}</text>
</svg>
"""


def resolve_date_range(today: dt.date) -> tuple[dt.date, dt.date]:
    if USE_CUSTOM_DATE_RANGE:
        start = dt.date.fromisoformat(START_DATE)
        end = dt.date.fromisoformat(END_DATE)
        if end < start:
            raise ValueError(f"END_DATE ({END_DATE}) must be on or after START_DATE ({START_DATE})")
        return start, end

    days_in_month = calendar.monthrange(today.year, today.month)[1]
    return dt.date(today.year, today.month, 1), dt.date(today.year, today.month, days_in_month)


def main() -> None:
    tz = ZoneInfo(TIMEZONE_NAME)
    today = dt.datetime.now(tz).date()
    start_date, end_date = resolve_date_range(today)

    counts = fetch_contributions_range(USERNAME, start_date, end_date)
    svg = render_range_svg(start_date, end_date, today, counts)

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(svg, encoding="utf-8")
    print(f"Wrote {OUTPUT_PATH} for range {start_date.isoformat()} .. {end_date.isoformat()}")


if __name__ == "__main__":
    main()
