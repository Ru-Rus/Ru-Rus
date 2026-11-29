#!/usr/bin/env python3
"""Generate a high-contrast, dark-themed Most Used Languages SVG card from 100% raw GitHub Linguist bytes across all owned repositories (public + private)."""

from __future__ import annotations

import html
import json
import math
import os
import subprocess
import urllib.request
from pathlib import Path

USERNAME = os.environ.get("GITHUB_USERNAME", "Ru-Rus")
OUTPUT_PATH = Path(os.environ.get("OUTPUT_PATH", "assets/most-used-languages.svg"))
TOP_N = 6
# Only exclude pure markup/stylesheet languages; count 100% of raw code bytes across all owned non-fork repos
EXCLUDED_LANGUAGES = {"html", "css"}

# High-luminance, maximally distinct palette tailored for #0D1117 dark surfaces
DISTINCT_LANGUAGE_COLORS: dict[str, str] = {
    "Kotlin": "#F97316",       # Vivid Kotlin Orange
    "TypeScript": "#38BDF8",   # Electric Sky Blue
    "Python": "#10B981",       # Vibrant Emerald Green
    "C#": "#A855F7",           # Electric .NET Violet
    "JavaScript": "#FACC15",   # Bright Canary Yellow
    "C++": "#F43F5E",          # Vibrant Coral Crimson
    "Dockerfile": "#22D3EE",   # Bright Neon Cyan
    "PLpgSQL": "#FB7185",      # Bright Rose Pink
    "TSQL": "#FB7185",         # Bright Rose Pink
    "SQL": "#FB7185",          # Bright Rose Pink
    "PowerShell": "#60A5FA",   # Bright Steel Blue
    "Dart": "#06B6D4",         # Vivid Cyan-Teal
    "Flutter": "#06B6D4",      # Vivid Cyan-Teal
    "Go": "#2DD4BF",           # Mint Turquoise
    "Rust": "#FB923C",         # Warm Amber
    "Java": "#EF4444",         # Vivid Red
    "C": "#818CF8",            # Soft Indigo
    "Shell": "#84CC16",        # Electric Lime
}

FALLBACK_PALETTE = [
    "#22D3EE",
    "#E879F9",
    "#84CC16",
    "#FB923C",
    "#2DD4BF",
    "#F472B6",
]

# Authenticated viewer query: returns ALL owned non-fork repositories (both PUBLIC and PRIVATE)
VIEWER_REPOS_QUERY = """
query($cursor: String) {
  viewer {
    login
    repositories(ownerAffiliations: OWNER, isFork: false, first: 100, after: $cursor) {
      pageInfo {
        hasNextPage
        endCursor
      }
      nodes {
        name
        isPrivate
        languages(first: 50, orderBy: {field: SIZE, direction: DESC}) {
          edges {
            size
            node {
              name
            }
          }
        }
      }
    }
  }
}
"""

# Public user fallback query: used when only default GITHUB_TOKEN is available (no PAT secret yet)
USER_REPOS_QUERY = """
query($login: String!, $cursor: String) {
  user(login: $login) {
    repositories(ownerAffiliations: OWNER, isFork: false, first: 100, after: $cursor) {
      pageInfo {
        hasNextPage
        endCursor
      }
      nodes {
        name
        isPrivate
        languages(first: 50, orderBy: {field: SIZE, direction: DESC}) {
          edges {
            size
            node {
              name
            }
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
            "User-Agent": f"{USERNAME}-profile-languages-generator",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=25) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    if "errors" in body:
        raise RuntimeError(f"GraphQL error: {body['errors']}")
    return body["data"]


def fetch_all_repositories(username: str) -> tuple[list[dict], bool]:
    """Fetch all owned non-fork repositories with full cursor pagination.

    Returns (repositories, includes_private).
    """
    pat_token = (os.environ.get("GH_STATS_TOKEN") or "").strip()
    action_token = (os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or "").strip()

    # 1. Prefer GH_STATS_TOKEN (Personal Access Token) so BOTH public and private repos are included
    if pat_token:
        repos: list[dict] = []
        cursor: str | None = None
        while True:
            data = _graphql_post(pat_token, VIEWER_REPOS_QUERY, {"cursor": cursor})
            viewer = data["viewer"]
            conn = viewer["repositories"]
            repos.extend(conn["nodes"])
            if not conn["pageInfo"]["hasNextPage"]:
                break
            cursor = conn["pageInfo"]["endCursor"]
        return repos, True

    # 2. Fallback to GITHUB_TOKEN for all public repositories (paginated)
    if action_token:
        repos = []
        cursor = None
        while True:
            data = _graphql_post(action_token, USER_REPOS_QUERY, {"login": username, "cursor": cursor})
            conn = data["user"]["repositories"]
            repos.extend(conn["nodes"])
            if not conn["pageInfo"]["hasNextPage"]:
                break
            cursor = conn["pageInfo"]["endCursor"]
        return repos, False

    # 3. Local CLI fallback (`gh api`)
    repos = []
    cursor = None
    while True:
        cmd = ["gh", "api", "graphql", "-F", f"login={username}", "-f", f"query={USER_REPOS_QUERY}"]
        if cursor:
            cmd.extend(["-F", f"cursor={cursor}"])
        res = subprocess.run(cmd, capture_output=True, text=True, check=True)
        conn = json.loads(res.stdout)["data"]["user"]["repositories"]
        repos.extend(conn["nodes"])
        if not conn["pageInfo"]["hasNextPage"]:
            break
        cursor = conn["pageInfo"]["endCursor"]
    return repos, False


def compute_top_languages(repos: list[dict], top_n: int = TOP_N) -> tuple[list[dict], int]:
    """Sum 100% raw GitHub Linguist code bytes across all owned repositories (public + private)."""
    byte_totals: dict[str, int] = {}

    for repo in repos:
        edges = repo.get("languages", {}).get("edges", [])
        for edge in edges:
            name = edge["node"]["name"]
            if name.lower() in EXCLUDED_LANGUAGES:
                continue
            size = int(edge["size"])
            if size <= 0:
                continue
            byte_totals[name] = byte_totals.get(name, 0) + size

    grand_total_bytes = sum(byte_totals.values()) or 1
    ranked = sorted(byte_totals.items(), key=lambda item: item[1], reverse=True)[:top_n]

    used_colors: set[str] = set()
    fallback_idx = 0
    results: list[dict] = []

    for lang, raw_bytes in ranked:
        color = DISTINCT_LANGUAGE_COLORS.get(lang)
        if not color or color in used_colors:
            while FALLBACK_PALETTE[fallback_idx % len(FALLBACK_PALETTE)] in used_colors:
                fallback_idx += 1
            color = FALLBACK_PALETTE[fallback_idx % len(FALLBACK_PALETTE)]
            fallback_idx += 1
        used_colors.add(color)
        results.append(
            {
                "name": lang,
                "bytes": raw_bytes,
                "percent": (raw_bytes / grand_total_bytes) * 100.0,
                "color": color,
            }
        )

    return results, len(repos)


def render_svg(languages: list[dict], repo_count: int) -> str:
    card_width = 451
    card_height = 165
    pad_x = 25
    bar_width = card_width - (pad_x * 2)  # 401px
    bar_y = 52
    bar_height = 10

    # Normalize segment widths across the displayed top languages while guaranteeing >= 6px visibility
    top_pct_sum = sum(item["percent"] for item in languages) or 100.0
    min_seg_px = 6.0
    raw_widths = [(item["percent"] / top_pct_sum) * bar_width for item in languages]
    deficit = sum(max(0.0, min_seg_px - w) for w in raw_widths)
    adjustable_total = sum(w for w in raw_widths if w > min_seg_px) or 1.0
    seg_widths = [
        min_seg_px if w < min_seg_px else w - deficit * (w / adjustable_total)
        for w in raw_widths
    ]

    segments_svg = []
    cursor_x = 0.0
    for idx, (item, width) in enumerate(zip(languages, seg_widths)):
        segments_svg.append(
            f'      <rect x="{cursor_x:.2f}" y="0" width="{max(width, 1.0):.2f}" height="{bar_height}" fill="{item["color"]}" />'
        )
        if idx < len(languages) - 1:
            sep_x = cursor_x + width - 0.75
            segments_svg.append(
                f'      <rect x="{sep_x:.2f}" y="0" width="1.5" height="{bar_height}" fill="#0D1117" />'
            )
        cursor_x += width

    col_x = [pad_x, 235]
    row_start_y = 84
    row_gap_y = 26
    rows_per_col = math.ceil(len(languages) / 2)

    legend_items_svg = []
    for idx, item in enumerate(languages):
        col = idx // rows_per_col
        row = idx % rows_per_col
        x = col_x[col]
        y = row_start_y + row * row_gap_y
        delay_ms = 200 + idx * 80
        esc_name = html.escape(item["name"])
        pct_str = f'{item["percent"]:.2f}%'

        legend_items_svg.append(
            f"""    <g transform="translate({x}, {y})">
      <g class="stagger" style="animation-delay: {delay_ms}ms">
        <circle cx="6" cy="-4.5" r="5.5" fill="{item["color"]}" />
        <text x="18" y="0" class="lang-name">{esc_name} <tspan class="lang-pct">{pct_str}</tspan></text>
      </g>
    </g>"""
        )

    segments_block = "\n".join(segments_svg)
    legend_block = "\n".join(legend_items_svg)
    repo_label = f"{repo_count} Repos"

    return f"""<svg width="{card_width}" height="{card_height}" viewBox="0 0 {card_width} {card_height}" fill="none" xmlns="http://www.w3.org/2000/svg" role="img" aria-labelledby="titleId descId">
  <title id="titleId">Most Used Languages</title>
  <desc id="descId">Exact GitHub Linguist code byte percentages across {repo_count} owned repositories for {html.escape(USERNAME)}.</desc>
  <style>
    .header {{
      font: 600 18px 'Segoe UI', Ubuntu, -apple-system, BlinkMacSystemFont, 'Helvetica Neue', sans-serif;
      fill: #60A5FA;
    }}
    .sub-badge {{
      font: 500 11.5px 'Segoe UI', Ubuntu, -apple-system, BlinkMacSystemFont, 'Helvetica Neue', sans-serif;
      fill: #64748B;
    }}
    .lang-name {{
      font: 600 12.5px 'Segoe UI', Ubuntu, -apple-system, BlinkMacSystemFont, 'Helvetica Neue', sans-serif;
      fill: #F8FAFC;
    }}
    .lang-pct {{
      font: 500 12px 'Segoe UI', Ubuntu, -apple-system, BlinkMacSystemFont, 'Helvetica Neue', sans-serif;
      fill: #94A3B8;
    }}
    .stagger {{
      opacity: 0;
      animation: fadeIn 0.45s ease-out forwards;
    }}
    .bar-wrap {{
      opacity: 0;
      animation: fadeIn 0.55s ease-out forwards;
    }}
    @keyframes fadeIn {{
      from {{ opacity: 0; }}
      to {{ opacity: 1; }}
    }}
  </style>

  <rect x="0.5" y="0.5" rx="10" ry="10" width="{card_width - 1}" height="{card_height - 1}" fill="#0D1117" stroke="#30363D" stroke-width="1" />

  <text x="{pad_x}" y="34" class="header">Most Used Languages</text>
  <text x="{card_width - pad_x}" y="33" text-anchor="end" class="sub-badge">{repo_label}</text>

  <defs>
    <clipPath id="bar-clip">
      <rect x="0" y="0" width="{bar_width}" height="{bar_height}" rx="5" ry="5" />
    </clipPath>
  </defs>

  <g transform="translate({pad_x}, {bar_y})" class="bar-wrap">
    <rect x="0" y="0" width="{bar_width}" height="{bar_height}" rx="5" ry="5" fill="#1E293B" />
    <g clip-path="url(#bar-clip)">
{segments_block}
    </g>
  </g>

{legend_block}
</svg>
"""


def main() -> None:
    repos, includes_private = fetch_all_repositories(USERNAME)
    languages, repo_count = compute_top_languages(repos, TOP_N)
    if not languages:
        raise RuntimeError(f"No language data found for {USERNAME}")
    svg = render_svg(languages, repo_count)
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(svg, encoding="utf-8")
    scope = "public + private" if includes_private else "public (set GH_STATS_TOKEN secret to include private)"
    summary = ", ".join(f"{item['name']} ({item['percent']:.2f}% / {item['bytes']:,} B)" for item in languages)
    print(f"Scanned {repo_count} {scope} repos -> {OUTPUT_PATH}: {summary}")


if __name__ == "__main__":
    main()
