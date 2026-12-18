#!/usr/bin/env python3
"""Generate a standalone OpenCode Wrapped card from a local OpenCode database.

The script reads local OpenCode data, writes JSON and HTML next to this file,
and optionally renders a JPG with a local Chrome or Edge installation.
Everything is local-only and uses only the Python standard library.
"""

from __future__ import annotations

import argparse
import datetime as dt
import getpass
import html
import json
import math
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any


HERE = Path(__file__).resolve().parent
STATS_PATH = HERE / "wrapped-stats.json"
HTML_PATH = HERE / "opencode-wrapped.html"
JPG_PATH = HERE / "opencode-wrapped.jpg"

CARD_W = 560
CARD_H = 680
SCALE = 3
CONTENT_W = 472
DEFAULT_ACCENT = "#8fd147"
PROGRESS_INTERVAL_SECONDS = 30

PRICING = {
    "model": "Premium API benchmark",
    "input_per_m": 3.5,
    "output_per_m": 17.5,
    "cache_read_per_m": 0.35,
}

METRIC3_LABELS = {
    "cost": "Saved on API costs",
    "sessions": "Total sessions",
    "prompts": "Total prompts",
    "messages": "Total messages",
}


class WrappedError(RuntimeError):
    """A clear, user-facing generator error."""


def parse_year(value: str) -> int:
    try:
        year = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("year must be an integer in YYYY format") from exc
    if not 1 <= year <= 9999:
        raise argparse.ArgumentTypeError("year must be between 1 and 9999")
    return year


def parse_accent(value: str) -> str:
    value = value.strip()
    if re.fullmatch(r"#[0-9a-fA-F]{3}", value):
        value = "#" + "".join(ch * 2 for ch in value[1:])
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", value):
        raise argparse.ArgumentTypeError("accent must be a hex color such as #8fd147")
    return value.lower()


def normalize_name(value: str) -> str:
    return " ".join(value.split())


def detect_default_name() -> str:
    git = shutil.which("git")
    if git:
        try:
            result = subprocess.run(
                [git, "config", "--global", "user.name"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
                check=False,
            )
            name = normalize_name(result.stdout)
            if result.returncode == 0 and name:
                return name
        except (OSError, subprocess.SubprocessError):
            pass

    try:
        name = normalize_name(getpass.getuser())
        if name:
            return name
    except (OSError, KeyError):
        pass

    for env_name in ("USERNAME", "USER", "LOGNAME"):
        name = normalize_name(os.environ.get(env_name, ""))
        if name:
            return name
    return "My"


def resolve_name(argument: str | None) -> str:
    if argument is not None and normalize_name(argument):
        return normalize_name(argument)

    default_name = detect_default_name()
    try:
        entered = normalize_name(input(f"Name for the card [{default_name}]: "))
    except EOFError:
        entered = ""
    return entered or default_name


def db_candidates() -> list[Path]:
    candidates: list[Path] = []

    for env_name in ("OPENCODE_DB", "OPENCODE_DB_PATH"):
        configured = os.environ.get(env_name, "").strip()
        if configured:
            candidates.append(Path(os.path.expandvars(configured)).expanduser())

    candidates.append(Path.home() / ".local" / "share" / "opencode" / "opencode.db")

    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    app_data = os.environ.get("APPDATA", "").strip()
    for root_text in (local_app_data, app_data):
        if not root_text:
            continue
        root = Path(root_text)
        candidates.extend(
            [
                root / "opencode" / "opencode.db",
                root / "OpenCode" / "opencode.db",
                root / "opencode" / "storage" / "opencode.db",
            ]
        )

    candidates.extend(
        [
            Path.home() / ".opencode" / "opencode.db",
            Path.home() / "AppData" / "Local" / "opencode" / "opencode.db",
            Path.home() / "AppData" / "Roaming" / "opencode" / "opencode.db",
        ]
    )

    unique: list[Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        key = os.path.normcase(os.path.abspath(os.path.expandvars(str(candidate))))
        if key not in seen:
            seen.add(key)
            unique.append(candidate)
    return unique


def resolve_db_path(argument: str | None) -> Path:
    if argument is not None and argument.strip():
        path = Path(os.path.expandvars(argument)).expanduser()
        if not path.exists():
            raise WrappedError(f"Database not found: {path}")
        if not path.is_file():
            raise WrappedError(f"Database path is not a file: {path}")
        return path.resolve()

    for candidate in db_candidates():
        if candidate.exists() and candidate.is_file():
            return candidate.resolve()

    try:
        entered = input("OpenCode database path: ").strip()
    except EOFError as exc:
        raise WrappedError("No database was found and no path was provided") from exc
    if not entered:
        raise WrappedError("No database was found and no path was provided")

    path = Path(os.path.expandvars(entered)).expanduser()
    if not path.exists():
        raise WrappedError(f"Database not found: {path}")
    if not path.is_file():
        raise WrappedError(f"Database path is not a file: {path}")
    return path.resolve()


def open_db(path: Path) -> tuple[sqlite3.Connection, Path | None]:
    uri = path.resolve().as_uri() + "?mode=ro"
    connection: sqlite3.Connection | None = None
    try:
        connection = sqlite3.connect(uri, uri=True, timeout=10)
        connection.execute("SELECT 1")
        return connection, None
    except sqlite3.Error:
        if connection is not None:
            connection.close()

    temp_handle = tempfile.NamedTemporaryFile(
        prefix="opencode-wrapped-", suffix=".db", delete=False
    )
    temp_path = Path(temp_handle.name)
    temp_handle.close()
    temp_path.unlink(missing_ok=True)

    try:
        source = sqlite3.connect(uri, uri=True, timeout=10)
        destination = sqlite3.connect(str(temp_path), timeout=10)
        try:
            source.backup(destination)
        finally:
            destination.close()
            source.close()
        connection = sqlite3.connect(str(temp_path), timeout=10)
        connection.execute("SELECT 1")
        return connection, temp_path
    except Exception:
        temp_path.unlink(missing_ok=True)
        raise


def close_db(connection: sqlite3.Connection, temp_path: Path | None) -> None:
    try:
        connection.close()
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def local_date_expression(column: str = "time_created") -> str:
    return f"date({column} / 1000, 'unixepoch', 'localtime')"


def local_day_epoch_bounds(start: dt.date, end: dt.date) -> tuple[int, int]:
    """Return UTC epoch milliseconds for an inclusive local date range."""
    local_start = dt.datetime.combine(start, dt.time.min).astimezone()
    local_end = dt.datetime.combine(end + dt.timedelta(days=1), dt.time.min).astimezone()
    return int(local_start.timestamp() * 1000), int(local_end.timestamp() * 1000)


def year_bounds(con: sqlite3.Connection, year: int) -> tuple[dt.date, dt.date]:
    start = dt.date(year, 1, 1)
    calendar_end = dt.date(year, 12, 31)
    today = dt.date.today()
    end_cap = min(calendar_end, today)
    if start > end_cap:
        raise WrappedError(f"No local activity found for year {year}")

    message_expr = local_date_expression()
    session_expr = local_date_expression()
    start_ms, end_ms = local_day_epoch_bounds(start, end_cap)
    row = con.execute(
        f"""
        SELECT MAX(activity_day) FROM (
          SELECT {message_expr} AS activity_day
          FROM session_message
          WHERE time_created >= ? AND time_created < ?
          UNION ALL
          SELECT {session_expr} AS activity_day
          FROM session_v2
          WHERE time_created >= ? AND time_created < ?
        )
        """,
        (start_ms, end_ms, start_ms, end_ms),
    ).fetchone()
    last_data_day = row[0] if row else None
    if not last_data_day:
        raise WrappedError(f"No local activity found for year {year}")

    end = min(end_cap, dt.date.fromisoformat(last_data_day))
    return start, end


def query_stats(
    con: sqlite3.Connection,
    name: str,
    accent: str,
    metric3: str,
    requested_year: int | None,
) -> dict[str, Any]:
    cursor = con.cursor()
    date_expr = local_date_expression()

    filter_start: dt.date | None = None
    filter_end: dt.date | None = None
    if requested_year is not None:
        filter_start, filter_end = year_bounds(con, requested_year)

    session_where = ""
    message_where = ""
    filter_params: tuple[int, int] = ()
    if filter_start is not None and filter_end is not None:
        filter_params = local_day_epoch_bounds(filter_start, filter_end)
        session_where = "WHERE time_created >= ? AND time_created < ?"
        message_where = "WHERE time_created >= ? AND time_created < ?"

    token_row = cursor.execute(
        f"""
        SELECT
          COALESCE(SUM(tokens_input), 0),
          COALESCE(SUM(tokens_output), 0),
          COALESCE(SUM(tokens_reasoning), 0),
          COALESCE(SUM(tokens_cache_read), 0),
          COALESCE(SUM(tokens_cache_write), 0),
          COALESCE(SUM(cost), 0)
        FROM session_v2
        {session_where}
        """,
        filter_params,
    ).fetchone()
    input_t, output_t, reasoning_t, cache_r, cache_w, actual_cost = token_row
    input_t = int(input_t or 0)
    output_t = int(output_t or 0)
    reasoning_t = int(reasoning_t or 0)
    cache_r = int(cache_r or 0)
    cache_w = int(cache_w or 0)
    total_all = input_t + output_t + reasoning_t + cache_r
    total_uncached = input_t + output_t + reasoning_t

    session_row = cursor.execute(
        f"""
        SELECT
          COALESCE(SUM(CASE WHEN parent_id IS NULL THEN 1 ELSE 0 END), 0),
          COALESCE(SUM(CASE WHEN parent_id IS NOT NULL THEN 1 ELSE 0 END), 0)
        FROM session_v2
        {session_where}
        """,
        filter_params,
    ).fetchone()
    top = int(session_row[0] or 0)
    sub = int(session_row[1] or 0)

    message_row = cursor.execute(
        f"""
        SELECT
          COALESCE(SUM(CASE WHEN type = 'user' THEN 1 ELSE 0 END), 0),
          COUNT(*)
        FROM session_message
        {message_where}
        """,
        filter_params,
    ).fetchone()
    prompts = int(message_row[0] or 0)
    messages = int(message_row[1] or 0)

    assistant_where = ["session_message.type = 'assistant'"]
    assistant_params: list[Any] = []
    if filter_start is not None and filter_end is not None:
        assistant_where.append("time_created >= ? AND time_created < ?")
        assistant_params.extend(filter_params)
    assistant_clause = " AND ".join(assistant_where)

    daily_rows = cursor.execute(
        f"""
        SELECT
          date(session_message.time_created / 1000, 'unixepoch', 'localtime') AS activity_day,
          COALESCE(SUM(CASE WHEN token.key = 'input' THEN token.value ELSE 0 END), 0),
          COALESCE(SUM(CASE WHEN token.key = 'output' THEN token.value ELSE 0 END), 0),
          COALESCE(SUM(CASE WHEN token.key = 'reasoning' THEN token.value ELSE 0 END), 0),
          COALESCE(SUM(CASE
            WHEN token.key = 'cache' THEN json_extract(token.value, '$.read')
            ELSE 0
          END), 0)
        FROM session_message
        LEFT JOIN json_each(json_extract(session_message.data, '$.tokens')) AS token
        WHERE {assistant_clause}
        GROUP BY activity_day
        ORDER BY activity_day
        """,
        assistant_params,
    ).fetchall()

    daily: dict[str, dict[str, int]] = {}
    for day, i, o, r, c in daily_rows:
        if not day:
            continue
        i, o, r, c = int(i or 0), int(o or 0), int(r or 0), int(c or 0)
        daily[day] = {
            "input": i,
            "output": o,
            "reasoning": r,
            "cache": c,
            "total": i + o + r + c,
        }

    if not daily:
        if requested_year is not None:
            raise WrappedError(f"No assistant message activity found for year {requested_year}")
        raise WrappedError("No assistant message activity found in the database")

    activity_dates = sorted(daily)
    if requested_year is not None and filter_start is not None and filter_end is not None:
        start = filter_start
        end = filter_end
    else:
        start = dt.date.fromisoformat(activity_dates[0])
        end = dt.date.fromisoformat(activity_dates[-1])

    active_days = len(daily)
    peak_day, peak_obj = max(daily.items(), key=lambda item: (item[1]["total"], item[0]))
    peak_tokens = peak_obj["total"]

    longest = streak = 0
    previous: dt.date | None = None
    for iso_day in activity_dates:
        current = dt.date.fromisoformat(iso_day)
        if previous is not None and (current - previous).days == 1:
            streak += 1
        else:
            streak = 1
        longest = max(longest, streak)
        previous = current

    pricing = PRICING
    estimated_value = (
        input_t / 1e6 * pricing["input_per_m"]
        + (output_t + reasoning_t) / 1e6 * pricing["output_per_m"]
        + cache_r / 1e6 * pricing["cache_read_per_m"]
    )
    estimated_saved = estimated_value - float(actual_cost)
    heatmap_levels = {day: level_for(value["total"]) for day, value in daily.items()}

    return {
        "generated_at": dt.datetime.now().astimezone().isoformat(timespec="seconds"),
        "name": name,
        "accent": accent,
        "metric3": metric3,
        "requested_year": requested_year,
        "range": {
            "start": start.isoformat(),
            "end": end.isoformat(),
            "calendar_days": (end - start).days + 1,
        },
        "sessions": {"top_level": top, "subagents": sub, "total": top + sub},
        "prompts": prompts,
        "messages": messages,
        "tokens": {
            "input": input_t,
            "output": output_t,
            "reasoning": reasoning_t,
            "cache_read": cache_r,
            "cache_write": cache_w,
            "total_all": total_all,
            "total_uncached": total_uncached,
        },
        "actual_cost_usd": round(float(actual_cost), 4),
        "estimated_api_value_usd": round(estimated_value, 2),
        "estimated_saved_usd": round(estimated_saved, 2),
        "active_days": active_days,
        "longest_streak": longest,
        "peak_day": {"date": peak_day, "tokens": int(peak_tokens)},
        "heatmap_levels": heatmap_levels,
        "daily": daily,
        "pricing": pricing,
    }


def level_for(total: int) -> int:
    if total <= 0:
        return 0
    if total < 5_000_000:
        return 1
    if total < 50_000_000:
        return 2
    return 3


def fmt_tokens(value: int) -> str:
    if value >= 1_000_000_000:
        whole, remainder = divmod(value, 1_000_000_000)
        hundredths = remainder // 10_000_000
        text = f"{whole}.{hundredths:02d}".rstrip("0").rstrip(".")
        if len(text.replace(".", "")) > 4:
            tenths = hundredths // 10
            text = f"{whole}.{tenths}".rstrip("0").rstrip(".")
        return text + "B"
    if value >= 1_000_000:
        number = value / 1_000_000
        return f"{number:.1f}".rstrip("0").rstrip(".") + "M"
    if value >= 1_000:
        number = value / 1_000
        return f"{number:.1f}".rstrip("0").rstrip(".") + "K"
    return str(value)


def fmt_count(value: int) -> str:
    if value >= 1_000_000:
        return f"{value / 1_000_000:.1f}".rstrip("0").rstrip(".") + "M"
    if value >= 10_000:
        return f"{value / 1_000:.1f}".rstrip("0").rstrip(".") + "K"
    return f"{value:,}"


def fmt_usd(value: float) -> str:
    rounded = int(round(value))
    if rounded < 0:
        return "-$" + f"{abs(rounded):,}"
    return "$" + f"{rounded:,}"


def fmt_usd_precise(value: float) -> str:
    if value < 0:
        return "-$" + f"{abs(value):,.2f}"
    return "$" + f"{value:,.2f}"


def fmt_month_day(iso_day: str) -> str:
    day = dt.date.fromisoformat(iso_day)
    return f"{day.strftime('%b')} {day.day}"


def fmt_date_range(start: dt.date, end: dt.date) -> str:
    if start.year == end.year:
        return f"{start.strftime('%b')} {start.day} - {end.strftime('%b')} {end.day}, {end.year}"
    return (
        f"{start.strftime('%b')} {start.day}, {start.year} - "
        f"{end.strftime('%b')} {end.day}, {end.year}"
    )


def possessive(name: str) -> str:
    if name == "My":
        return name
    return name + ("'" if name.endswith(("s", "S")) else "'s")


def escape_card_text(value: str) -> str:
    """Escape text while keeping forbidden-reference strings out of raw HTML."""
    text = html.escape(value, quote=True)
    text = re.sub(r"(https?)(://)", r"\1&#58;//", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(src|href)(\s*=)", r"\1&#61;", text, flags=re.IGNORECASE)
    text = re.sub(r"\b(url)(\s*\()", r"\1&#40;", text, flags=re.IGNORECASE)
    text = re.sub(r"@import\b", "&#64;import", text, flags=re.IGNORECASE)
    return text


def hex_to_rgb(value: str) -> tuple[int, int, int]:
    value = value.lstrip("#")
    return int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)


def mix_colors(base: str, overlay: str, amount: float) -> str:
    base_rgb = hex_to_rgb(base)
    overlay_rgb = hex_to_rgb(overlay)
    mixed = [
        round(base_rgb[index] * (1 - amount) + overlay_rgb[index] * amount)
        for index in range(3)
    ]
    return "#" + "".join(f"{channel:02x}" for channel in mixed)


def heatmap_layout(start_iso: str, end_iso: str) -> dict[str, Any]:
    start = dt.date.fromisoformat(start_iso)
    end = dt.date.fromisoformat(end_iso)
    if end < start:
        raise WrappedError(f"Invalid activity range: {start_iso} to {end_iso}")

    weekday_offset = start.weekday()
    span_days = (end - start).days
    cols = (span_days + weekday_offset) // 7 + 1

    cell = 3.0
    gap = 1.0
    width = cols * cell + (cols - 1) * gap
    if cols <= 53:
        found_fit = False
        for candidate_cell in range(7, 2, -1):
            for candidate_gap in (2, 1):
                candidate_width = cols * candidate_cell + (cols - 1) * candidate_gap
                if candidate_width <= CONTENT_W:
                    cell = float(candidate_cell)
                    gap = float(candidate_gap)
                    width = float(candidate_width)
                    found_fit = True
                    break
            if found_fit:
                break
    else:
        gap = 1.0
        cell = (CONTENT_W - (cols - 1) * gap) / cols
        if cell <= 0:
            gap = 0.0
            cell = CONTENT_W / cols
        width = cols * cell + (cols - 1) * gap

    cell = math.floor(cell * 1000) / 1000
    gap = round(gap, 3)
    width = round(cols * cell + (cols - 1) * gap, 3)
    height = round(7 * cell + 6 * gap, 3)

    raw_month_labels: list[dict[str, Any]] = []
    seen_months: set[tuple[int, int]] = set()
    current = start
    while current <= end:
        key = (current.year, current.month)
        if key not in seen_months:
            offset = (current - start).days
            column = (offset + weekday_offset) // 7 + 1
            raw_month_labels.append(
                {"label": current.strftime("%b"), "column": column, "year": current.year}
            )
            seen_months.add(key)
        current += dt.timedelta(days=1)

    label_width = 18 if start.year == end.year else 34
    minimum_column_gap = max(1, math.ceil(label_width / max(cell + gap, 0.001)))
    month_labels: list[dict[str, Any]] = []
    previous_column = -minimum_column_gap
    for month_label in raw_month_labels:
        if month_label["column"] - previous_column < minimum_column_gap:
            continue
        month_labels.append(month_label)
        previous_column = month_label["column"]

    if start.year != end.year:
        labeled_years: set[int] = set()
        for month_label in month_labels:
            year = int(month_label["year"])
            if year not in labeled_years:
                month_label["label"] = f"{month_label['label']} {year}"
                labeled_years.add(year)

    return {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "cols": cols,
        "cell": cell,
        "gap": gap,
        "width": width,
        "height": height,
        "weekday_offset": weekday_offset,
        "month_labels": month_labels,
    }


def metric3_content(metric3: str, stats: dict[str, Any]) -> tuple[str, str]:
    if metric3 == "cost":
        return fmt_usd(float(stats["estimated_saved_usd"])), METRIC3_LABELS["cost"]
    if metric3 == "sessions":
        return fmt_count(int(stats["sessions"]["total"])), METRIC3_LABELS["sessions"]
    if metric3 == "prompts":
        return fmt_count(int(stats["prompts"])), METRIC3_LABELS["prompts"]
    return fmt_count(int(stats["messages"])), METRIC3_LABELS["messages"]


def render_html(stats: dict[str, Any]) -> str:
    name = str(stats["name"])
    accent = str(stats["accent"])
    metric3 = str(stats["metric3"])
    start = dt.date.fromisoformat(stats["range"]["start"])
    end = dt.date.fromisoformat(stats["range"]["end"])
    heatmap_start = dt.date(start.year, 1, 1)
    layout = heatmap_layout(heatmap_start.isoformat(), end.isoformat())

    total_display = fmt_tokens(int(stats["tokens"]["total_all"]))
    peak_display = fmt_tokens(int(stats["peak_day"]["tokens"]))
    active_days = int(stats["active_days"])
    streak = int(stats["longest_streak"])
    metric3_value, metric3_label = metric3_content(metric3, stats)
    range_label = fmt_date_range(start, end)
    year_label = str(end.year) if start.year == end.year else f"{start.year}-{end.year}"
    title_name = possessive(name)
    escaped_name = escape_card_text(title_name)
    escaped_title = escape_card_text(f"OpenCode Wrapped {year_label}: {title_name} Year")
    escaped_range = escape_card_text(range_label)
    header_font_size = 31
    if len(title_name) > 22:
        header_font_size = max(18, min(31, int(31 * 22 / len(title_name))))

    accent_rgb = ",".join(str(channel) for channel in hex_to_rgb(accent))
    level1 = mix_colors("#1c201b", accent, 0.28)
    level2 = mix_colors("#1c201b", accent, 0.55)

    month_label_html = "".join(
        f'<span style="grid-column: {label["column"]}">{html.escape(label["label"])}</span>'
        for label in layout["month_labels"]
    )

    levels = stats["heatmap_levels"]
    cell_html: list[str] = []
    current = heatmap_start
    while current <= end:
        iso_day = current.isoformat()
        offset = (current - heatmap_start).days
        column = (offset + layout["weekday_offset"]) // 7 + 1
        row = current.weekday() + 1
        level = int(levels.get(iso_day, 0))
        class_name = "heatmap-cell" + (f" level-{level}" if level else "")
        cell_html.append(
            f'<span class="{class_name}" style="grid-column: {column}; grid-row: {row}" '
            f'aria-hidden="true"></span>'
        )
        current += dt.timedelta(days=1)
    heatmap_cells = "".join(cell_html)

    heatmap_period = fmt_date_range(heatmap_start, end)
    aria = (
        f"Daily OpenCode activity for {heatmap_period}. Activity dates range from {range_label}. "
        f"There are {active_days} active days. The peak day was {peak_display} tokens "
        f"on {stats['peak_day']['date']}."
    )
    escaped_aria = html.escape(aria, quote=True)
    pricing = stats["pricing"]
    pricing_text = (
        f"Est. API value at premium benchmark (${pricing['input_per_m']:.2f}/"
        f"${pricing['output_per_m']:.2f}/${pricing['cache_read_per_m']:.2f} per M)"
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=560, initial-scale=1">
  <title>{escaped_title}</title>
  <style>
    :root {{
      --bg: #0c0d0c;
      --off-white: #e8e9e8;
      --near-white: #f0f2ee;
      --muted: #8a8f8c;
      --subtle: #5f645f;
      --accent: {accent};
      --accent-rgb: {accent_rgb};
    }}
    * {{ box-sizing: border-box; }}
    html, body {{
      margin: 0;
      width: 560px;
      height: 680px;
      overflow: hidden;
      background: var(--bg);
    }}
    body {{
      font-family: "Segoe UI", system-ui, -apple-system, sans-serif;
      -webkit-font-smoothing: antialiased;
      text-rendering: geometricPrecision;
    }}
    .card {{
      position: relative;
      isolation: isolate;
      width: 560px;
      height: 680px;
      padding: 42px 44px 32px;
      display: flex;
      flex-direction: column;
      overflow: hidden;
      color: var(--off-white);
      background:
        radial-gradient(circle at 100% 0%, rgba(var(--accent-rgb), .08) 0%, rgba(var(--accent-rgb), 0) 38%),
        radial-gradient(circle at 0% 100%, rgba(var(--accent-rgb), .045) 0%, rgba(var(--accent-rgb), 0) 40%),
        var(--bg);
    }}
    .card::before {{
      content: "";
      position: absolute;
      z-index: 2;
      top: 0; left: 0; right: 0;
      height: 1px;
      background: linear-gradient(90deg, rgba(var(--accent-rgb), .05), rgba(232, 233, 232, .12), rgba(var(--accent-rgb), .05));
      pointer-events: none;
    }}
    .eyebrow {{
      display: flex;
      align-items: center;
      gap: 8px;
      margin: 0;
      color: #7d827d;
      font-size: 10.5px;
      font-weight: 500;
      line-height: 13px;
      letter-spacing: .16em;
      text-transform: uppercase;
      white-space: nowrap;
    }}
    .accent-dot {{
      width: 5px; height: 5px; flex: 0 0 5px;
      border-radius: 50%;
      background: var(--accent);
      box-shadow: 0 0 9px rgba(var(--accent-rgb), .58);
    }}
    .header {{
      margin: 18px 0 0;
      color: #e6e8e4;
      font-size: 31px;
      font-weight: 500;
      line-height: 1.08;
      letter-spacing: -.025em;
    }}
    .hero {{
      margin-top: 26px;
      margin-left: -6px;
    }}
    .hero-number {{
      color: var(--near-white);
      font-size: 122px;
      font-weight: 300;
      line-height: .88;
      letter-spacing: -.055em;
      font-variant-numeric: tabular-nums;
    }}
    .hero-label {{
      margin-top: 4px;
      color: #b9beb9;
      font-size: 34px;
      font-weight: 400;
      line-height: 1.1;
      letter-spacing: -.02em;
    }}
    .activity {{ margin-top: 30px; }}
    .activity-label-row {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      padding-bottom: 8px;
      color: #767b76;
      font-size: 10px;
      font-weight: 500;
      line-height: 12px;
      letter-spacing: .14em;
      text-transform: uppercase;
    }}
    .activity-details {{
      display: flex;
      align-items: center;
      gap: 18px;
      color: #626761;
      font-size: 9.5px;
      font-weight: 400;
      line-height: 12px;
      letter-spacing: .01em;
      text-transform: none;
    }}
    .activity-details .active-days {{ color: #8a8f8c; }}
    .month-labels {{
      display: grid;
      grid-template-columns: repeat({layout["cols"]}, {layout["cell"]}px);
      column-gap: {layout["gap"]}px;
      align-items: end;
      width: {layout["width"]}px;
      height: 10px;
      margin-bottom: 4px;
      overflow: visible;
      color: #646964;
      font-size: 8px;
      font-weight: 500;
      line-height: 9px;
      letter-spacing: .01em;
    }}
    .month-labels span {{ white-space: nowrap; }}
    .heatmap {{
      display: grid;
      grid-template-columns: repeat({layout["cols"]}, {layout["cell"]}px);
      grid-template-rows: repeat(7, {layout["cell"]}px);
      gap: {layout["gap"]}px;
      width: {layout["width"]}px;
      height: {layout["height"]}px;
    }}
    .heatmap-cell {{
      border-radius: 2px;
      background: #1c201b;
    }}
    .heatmap-cell.level-1 {{ background: {level1}; }}
    .heatmap-cell.level-2 {{ background: {level2}; }}
    .heatmap-cell.level-3 {{ background: var(--accent); }}
    .legend {{
      display: flex;
      align-items: center;
      justify-content: flex-end;
      gap: 4px;
      width: {layout["width"]}px;
      margin-top: 10px;
      color: #6a6f6a;
      font-size: 9px;
      font-weight: 400;
      line-height: 9px;
    }}
    .legend-swatch {{ width: 7px; height: 7px; border-radius: 2px; }}
    .legend-swatch.level-0 {{ background: #1c201b; }}
    .legend-swatch.level-1 {{ background: {level1}; }}
    .legend-swatch.level-2 {{ background: {level2}; }}
    .legend-swatch.level-3 {{ background: var(--accent); }}
    .bottom {{ margin-top: auto; }}
    .metrics {{
      display: grid;
      grid-template-columns: 1fr 1fr 1fr;
      padding-top: 20px;
      border-top: 1px solid rgba(232, 233, 232, .07);
    }}
    .metric {{ min-width: 0; padding-right: 12px; }}
    .metric + .metric {{
      padding-right: 0;
      padding-left: 15px;
      border-left: 1px solid rgba(232, 233, 232, .06);
    }}
    .metric-number {{
      color: #eef0ec;
      font-size: 36px;
      font-weight: 400;
      line-height: 1.08;
      letter-spacing: -.035em;
      font-variant-numeric: tabular-nums;
      white-space: nowrap;
    }}
    .metric-label {{
      margin-top: 7px;
      color: var(--muted);
      font-size: 13.5px;
      font-weight: 400;
      line-height: 1.2;
      letter-spacing: -.005em;
    }}
    .summary-line {{
      margin: 12px 0 0;
      color: #777c77;
      font-size: 9.5px;
      font-weight: 500;
      line-height: 12px;
      letter-spacing: .015em;
    }}
    .footnote {{
      margin: 8px 0 0;
      color: #5c615c;
      font-size: 8.5px;
      font-weight: 400;
      line-height: 1.4;
      letter-spacing: .01em;
    }}
  </style>
</head>
<body>
  <main class="card" aria-label="{escaped_name} OpenCode Wrapped">
    <p class="eyebrow"><span class="accent-dot" aria-hidden="true"></span>OPENCODE WRAPPED · {year_label}</p>
    <h1 class="header" style="font-size: {header_font_size}px">{escaped_name}<br>year in OpenCode</h1>
    <section class="hero" aria-label="Total tokens used">
      <div class="hero-number">{total_display}</div>
      <div class="hero-label">tokens</div>
    </section>
    <section class="activity">
      <div class="activity-label-row">
        <span>ACTIVITY</span>
        <span class="activity-details">
          <span>{escaped_range}</span>
          <span class="active-days">{active_days} ACTIVE DAYS</span>
        </span>
      </div>
      <div class="month-labels" aria-hidden="true">{month_label_html}</div>
      <div class="heatmap" id="heatmap" role="img" aria-label="{escaped_aria}">{heatmap_cells}</div>
      <div class="legend" aria-hidden="true">
        <span>less</span>
        <span class="legend-swatch level-0"></span>
        <span class="legend-swatch level-1"></span>
        <span class="legend-swatch level-2"></span>
        <span class="legend-swatch level-3"></span>
        <span>more</span>
      </div>
    </section>
    <footer class="bottom">
      <section class="metrics" aria-label="OpenCode Wrapped summary metrics">
        <div class="metric">
          <div class="metric-number">{streak} days</div>
          <div class="metric-label">Longest streak</div>
        </div>
        <div class="metric">
          <div class="metric-number">{peak_display}</div>
          <div class="metric-label">Peak day</div>
        </div>
        <div class="metric">
          <div class="metric-number">{metric3_value}</div>
          <div class="metric-label">{metric3_label}</div>
        </div>
      </section>
      <p class="summary-line">{stats["sessions"]["total"]:,} sessions · {stats["prompts"]:,} prompts · {active_days:,} active days</p>
      <p class="footnote">{pricing_text} · Local data only</p>
    </footer>
  </main>
</body>
</html>
"""


def assert_standalone_html(document: str) -> None:
    forbidden = [
        (r"https?://", "external URL"),
        (r"<link\b", "external link element"),
        (r"@import\b", "external import"),
        (r"\b(?:src|href)\s*=", "external source or link attribute"),
        (r"\burl\s*\(", "external CSS URL"),
    ]
    for pattern, description in forbidden:
        if re.search(pattern, document, flags=re.IGNORECASE):
            raise WrappedError(f"Generated HTML contains a forbidden {description}")


def write_atomic(path: Path, content: str, encoding: str = "utf-8") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding=encoding,
            newline="\n",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temp_path = Path(handle.name)
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
        temp_path = None
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def browser_candidates() -> list[Path]:
    candidates: list[Path] = []
    program_files = [
        os.environ.get("PROGRAMFILES", ""),
        os.environ.get("PROGRAMFILES(X86)", ""),
        os.environ.get("ProgramW6432", ""),
    ]
    for root_text in program_files:
        if not root_text:
            continue
        root = Path(root_text)
        candidates.extend(
            [
                root / "Google" / "Chrome" / "Application" / "chrome.exe",
                root / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            ]
        )

    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    if local_app_data:
        root = Path(local_app_data)
        candidates.extend(
            [
                root / "Google" / "Chrome" / "Application" / "chrome.exe",
                root / "Microsoft" / "Edge" / "Application" / "msedge.exe",
            ]
        )

    for command in ("chrome.exe", "chrome", "msedge.exe", "msedge", "chromium.exe"):
        located = shutil.which(command)
        if located:
            candidates.append(Path(located))

    unique: list[Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        key = os.path.normcase(os.path.abspath(str(candidate)))
        if key in seen:
            continue
        seen.add(key)
        if candidate.is_file():
            unique.append(candidate)
    return unique


def find_browser() -> Path | None:
    candidates = browser_candidates()
    return candidates[0] if candidates else None


def verify_png(png_path: Path) -> tuple[int, int]:
    data = png_path.read_bytes()
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise WrappedError(f"Screenshot did not produce a valid PNG: {png_path}")
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    expected = (CARD_W * SCALE, CARD_H * SCALE)
    if (width, height) != expected:
        raise WrappedError(
            f"Screenshot dimensions are {width}x{height}, expected {expected[0]}x{expected[1]}"
        )
    return width, height


def screenshot(browser: Path, html_path: Path, png_path: Path) -> None:
    uri = html_path.resolve().as_uri()
    with tempfile.TemporaryDirectory(prefix="opencode-wrapped-shot-") as profile_dir:
        command = [
            str(browser),
            "--headless=new",
            "--disable-gpu",
            "--hide-scrollbars",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "--disable-background-networking",
            "--disable-component-update",
            "--disable-default-apps",
            "--disable-sync",
            "--no-service-autorun",
            "--run-all-compositor-stages-before-draw",
            "--virtual-time-budget=1000",
            f"--user-data-dir={profile_dir}",
            f"--window-size={CARD_W},{CARD_H}",
            f"--force-device-scale-factor={SCALE}",
            f"--screenshot={png_path}",
            uri,
        ]
        try:
            result = subprocess.run(
                command,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=120,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise WrappedError("Browser screenshot timed out after 120 seconds") from exc
        except OSError as exc:
            raise WrappedError(f"Could not start browser: {browser}: {exc}") from exc

        if result.returncode != 0:
            details = (result.stderr or result.stdout or "No browser error output").strip()
            raise WrappedError(f"Browser screenshot failed ({result.returncode}): {details}")
        if not png_path.exists() or png_path.stat().st_size < 1000:
            details = (result.stderr or result.stdout or "No browser error output").strip()
            raise WrappedError(f"Browser did not create a valid screenshot: {details}")


def convert_png_to_jpg(png_path: Path, jpg_path: Path) -> None:
    powershell = shutil.which("powershell.exe") or shutil.which("pwsh")
    if not powershell:
        raise WrappedError("PowerShell was not found, so the PNG screenshot cannot be converted to JPG")

    script = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Drawing
$source = $null
$bitmap = $null
$graphics = $null
$encoderParameters = $null
$encoderParameter = $null
try {
  $source = [System.Drawing.Image]::FromFile($env:OPENCODE_WRAPPED_SRC)
  $bitmap = [System.Drawing.Bitmap]::new(
    $source.Width,
    $source.Height,
    [System.Drawing.Imaging.PixelFormat]::Format24bppRgb
  )
  $graphics = [System.Drawing.Graphics]::FromImage($bitmap)
  $graphics.Clear([System.Drawing.Color]::Black)
  $graphics.DrawImage($source, 0, 0, $source.Width, $source.Height)
  $graphics.Dispose()
  $graphics = $null

  $codec = [System.Drawing.Imaging.ImageCodecInfo]::GetImageEncoders() |
    Where-Object { $_.MimeType -eq 'image/jpeg' } |
    Select-Object -First 1
  if ($null -eq $codec) { throw 'The JPEG image encoder is unavailable.' }

  $encoderParameters = [System.Drawing.Imaging.EncoderParameters]::new(1)
  $encoderParameter = [System.Drawing.Imaging.EncoderParameter]::new(
    [System.Drawing.Imaging.Encoder]::Quality,
    [long]95
  )
  $encoderParameters.Param[0] = $encoderParameter
  $bitmap.Save($env:OPENCODE_WRAPPED_DST, $codec, $encoderParameters)
}
finally {
  if ($null -ne $graphics) { $graphics.Dispose() }
  if ($null -ne $bitmap) { $bitmap.Dispose() }
  if ($null -ne $source) { $source.Dispose() }
  if ($null -ne $encoderParameter) { $encoderParameter.Dispose() }
  if ($null -ne $encoderParameters) { $encoderParameters.Dispose() }
}
"""
    environment = os.environ.copy()
    environment["OPENCODE_WRAPPED_SRC"] = str(png_path.resolve())
    environment["OPENCODE_WRAPPED_DST"] = str(jpg_path.resolve())
    try:
        result = subprocess.run(
            [
                powershell,
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-Command",
                script,
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=120,
            env=environment,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise WrappedError("PowerShell image conversion timed out after 120 seconds") from exc
    except OSError as exc:
        raise WrappedError(f"Could not start PowerShell for image conversion: {exc}") from exc

    if result.returncode != 0:
        details = (result.stderr or result.stdout or "No PowerShell error output").strip()
        raise WrappedError(f"PNG to JPG conversion failed: {details}")
    if not jpg_path.exists() or jpg_path.stat().st_size < 1000:
        raise WrappedError("PowerShell completed but did not create a valid JPG")


def verify_jpg(jpg_path: Path, expected: tuple[int, int]) -> None:
    data = jpg_path.read_bytes()
    if len(data) < 4 or data[:3] != b"\xff\xd8\xff":
        raise WrappedError(f"Converted output is not a valid JPG: {jpg_path}")

    sof_markers = {
        0xC0,
        0xC1,
        0xC2,
        0xC3,
        0xC5,
        0xC6,
        0xC7,
        0xC9,
        0xCA,
        0xCB,
        0xCD,
        0xCE,
        0xCF,
    }
    index = 2
    while index + 9 < len(data):
        if data[index] != 0xFF:
            index += 1
            continue
        while index < len(data) and data[index] == 0xFF:
            index += 1
        if index >= len(data):
            break
        marker = data[index]
        index += 1
        if marker in {0x01, 0xD8, 0xD9} or 0xD0 <= marker <= 0xD7:
            continue
        if index + 2 > len(data):
            break
        segment_length = int.from_bytes(data[index : index + 2], "big")
        if segment_length < 2 or index + segment_length > len(data):
            break
        if marker in sof_markers:
            height = int.from_bytes(data[index + 3 : index + 5], "big")
            width = int.from_bytes(data[index + 5 : index + 7], "big")
            if (width, height) != expected:
                raise WrappedError(
                    f"JPG dimensions are {width}x{height}, expected {expected[0]}x{expected[1]}"
                )
            return
        index += segment_length
    raise WrappedError("Could not read JPG dimensions from the converted image")


def render_jpg(browser: Path, html_path: Path, jpg_path: Path) -> tuple[int, int]:
    jpg_path.parent.mkdir(parents=True, exist_ok=True)
    temp_handle = tempfile.NamedTemporaryFile(
        dir=jpg_path.parent,
        prefix=f".{jpg_path.name}.",
        suffix=".tmp.jpg",
        delete=False,
    )
    temp_jpg = Path(temp_handle.name)
    temp_handle.close()
    temp_jpg.unlink(missing_ok=True)

    with tempfile.TemporaryDirectory(prefix="opencode-wrapped-render-") as temp_dir:
        png_path = Path(temp_dir) / "opencode-wrapped.png"
        try:
            screenshot(browser, html_path, png_path)
            dimensions = verify_png(png_path)
            convert_png_to_jpg(png_path, temp_jpg)
            verify_jpg(temp_jpg, dimensions)
            os.replace(temp_jpg, jpg_path)
            return dimensions
        finally:
            png_path.unlink(missing_ok=True)
            temp_jpg.unlink(missing_ok=True)


def open_result(path: Path) -> None:
    try:
        if os.name == "nt" and hasattr(os, "startfile"):
            os.startfile(str(path.resolve()))
            return
        if sys.platform == "darwin":
            subprocess.Popen(["open", str(path.resolve())])
            return
        subprocess.Popen(["xdg-open", str(path.resolve())])
    except OSError as exc:
        print(f"Warning: could not open {path}: {exc}", file=sys.stderr)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate a local, standalone OpenCode Wrapped card."
    )
    parser.add_argument("--name", help="Display name for the card")
    parser.add_argument("--db", help="Path to opencode.db")
    parser.add_argument(
        "--accent",
        type=parse_accent,
        default=DEFAULT_ACCENT,
        help=f"Accent color in hex format (default: {DEFAULT_ACCENT})",
    )
    parser.add_argument(
        "--year", type=parse_year, help="Limit statistics and the heatmap to one calendar year"
    )
    parser.add_argument(
        "--metric3",
        choices=sorted(METRIC3_LABELS),
        default="cost",
        help="Third metric card: cost, sessions, prompts, or messages (default: cost)",
    )
    parser.add_argument(
        "--no-image", action="store_true", help="Write JSON and HTML only, without rendering a JPG"
    )
    parser.add_argument(
        "--open", dest="open_result", action="store_true", help="Open the JPG or HTML when finished"
    )
    return parser


def print_summary(stats: dict[str, Any], saved_paths: list[Path]) -> None:
    print("\nOpenCode Wrapped summary")
    print(f"  Total tokens: {stats['tokens']['total_all']:,}")
    print(f"  Estimated API value: {fmt_usd_precise(float(stats['estimated_api_value_usd']))}")
    print(f"  Actual API cost: {fmt_usd_precise(float(stats['actual_cost_usd']))}")
    print(f"  Estimated saved: {fmt_usd_precise(float(stats['estimated_saved_usd']))}")
    print(f"  Active days: {stats['active_days']:,}")
    print(f"  Longest streak: {stats['longest_streak']:,} days")
    print(
        f"  Peak day: {stats['peak_day']['date']} "
        f"({stats['peak_day']['tokens']:,} tokens)"
    )
    print("\nSaved files")
    for path in saved_paths:
        print(f"  {path}")


def main() -> int:
    args = build_parser().parse_args()
    name = resolve_name(args.name)
    db_path = resolve_db_path(args.db)

    print(
        "Reading local OpenCode activity. Large databases may take several minutes...",
        flush=True,
    )
    query_started = time.monotonic()
    progress_stop = threading.Event()

    def report_progress() -> None:
        while not progress_stop.wait(PROGRESS_INTERVAL_SECONDS):
            elapsed = time.monotonic() - query_started
            print(
                f"  Still reading local activity ({elapsed:.0f} seconds elapsed)...",
                flush=True,
            )

    progress_thread = threading.Thread(target=report_progress, daemon=True)
    progress_thread.start()
    connection: sqlite3.Connection | None = None
    temp_db: Path | None = None
    try:
        connection, temp_db = open_db(db_path)
        stats = query_stats(
            connection,
            name=name,
            accent=args.accent,
            metric3=args.metric3,
            requested_year=args.year,
        )
    finally:
        try:
            if connection is not None:
                close_db(connection, temp_db)
        finally:
            progress_stop.set()
            progress_thread.join(timeout=1)
    print(
        f"Activity query completed in {time.monotonic() - query_started:.1f} seconds.",
        flush=True,
    )

    document = render_html(stats)
    assert_standalone_html(document)
    write_atomic(STATS_PATH, json.dumps(stats, indent=2, ensure_ascii=False) + "\n")
    write_atomic(HTML_PATH, document)

    saved_paths = [STATS_PATH, HTML_PATH]
    image_ready = False
    if args.no_image:
        print("Image rendering skipped because --no-image was supplied.")
    else:
        browser = find_browser()
        if browser is None:
            print(
                "Warning: no Chrome or Edge browser was found. JSON and HTML were written, "
                "but image rendering was skipped.",
                file=sys.stderr,
            )
        else:
            dimensions = render_jpg(browser, HTML_PATH, JPG_PATH)
            saved_paths.append(JPG_PATH)
            image_ready = True
            print(
                f"Wrote {JPG_PATH.name} ({dimensions[0]}x{dimensions[1]}, "
                f"{JPG_PATH.stat().st_size:,} bytes)."
            )

    print_summary(stats, saved_paths)

    if args.open_result:
        open_result(JPG_PATH if image_ready else HTML_PATH)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        raise SystemExit(130)
    except (WrappedError, sqlite3.Error, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1)
