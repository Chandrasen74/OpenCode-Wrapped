#!/usr/bin/env python3
"""Generate a standalone OpenCode Wrapped card from a local OpenCode database.

The script reads local OpenCode data, writes JSON and HTML next to this file,
and optionally renders an image or SVG. Everything is local-only and uses only
the Python standard library.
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
from typing import Any, Optional, Sequence

from opencode_wrapped import __version__


HERE = Path(__file__).resolve().parent
STATS_PATH = HERE / "wrapped-stats.json"
HTML_PATH = HERE / "opencode-wrapped.html"
JPG_PATH = HERE / "opencode-wrapped.jpg"
PNG_PATH = HERE / "opencode-wrapped.png"
SVG_PATH = HERE / "opencode-wrapped.svg"

CARD_W = 560
CARD_H = 680
SCALE = 3
CONTENT_W = 472
DEFAULT_ACCENT = "#8fd147"
PROGRESS_INTERVAL_SECONDS = 30
CONFIG_FILENAME = "opencode-wrapped.json"
CONFIG_DIR_NAME = "opencode-wrapped"
OUTPUT_FORMATS = ("jpg", "png", "svg", "html")

BROWSERS = [
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    Path("/Applications/Chromium.app/Contents/MacOS/Chromium"),
    Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
    Path("/Applications/Firefox.app/Contents/MacOS/firefox"),
]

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


class JpgConversionUnavailable(WrappedError):
    """Raised when no local PNG-to-JPG converter is available."""


def parse_year(value: str) -> int:
    try:
        year = int(value)
    except (TypeError, ValueError) as exc:
        raise argparse.ArgumentTypeError("year must be an integer in YYYY format") from exc
    if not 1 <= year <= 9999:
        raise argparse.ArgumentTypeError("year must be between 1 and 9999")
    return year


def parse_years(value: str) -> list[int]:
    """Parse one year, comma-separated years, or an inclusive year range."""
    text = str(value).strip()
    if not text:
        raise argparse.ArgumentTypeError("year cannot be empty")

    years: list[int] = []
    for part in (item.strip() for item in text.split(",")):
        if not part:
            raise argparse.ArgumentTypeError("year list contains an empty item")

        separator = "-" if "-" in part else ":" if ":" in part else None
        if separator is None:
            years.append(parse_year(part))
            continue

        bounds = part.split(separator)
        if len(bounds) != 2:
            raise argparse.ArgumentTypeError(
                f"invalid year range '{part}'; use START-END or START:END"
            )
        start = parse_year(bounds[0].strip())
        end = parse_year(bounds[1].strip())
        if start > end:
            raise argparse.ArgumentTypeError(
                f"invalid year range '{part}'; the start year must not be after the end year"
            )
        years.extend(range(start, end + 1))

    unique: list[int] = []
    for year in years:
        if year not in unique:
            unique.append(year)
    return unique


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


def resolve_name(argument: str | None, non_interactive: bool = False) -> str:
    if argument is not None and normalize_name(argument):
        return normalize_name(argument)

    default_name = detect_default_name()
    if non_interactive:
        return default_name
    try:
        entered = normalize_name(input(f"Name for the card [{default_name}]: "))
    except EOFError:
        entered = ""
    return entered or default_name


def _database_paths_under(root: Path) -> list[Path]:
    return [
        root / "opencode" / "opencode.db",
        root / "OpenCode" / "opencode.db",
        root / "opencode" / "storage" / "opencode.db",
    ]


def db_candidates() -> list[Path]:
    """Return database candidates for Windows, macOS, and Linux.

    Explicit environment variables win. Windows application-data paths retain
    their previous relative order, followed by macOS Application Support and
    Linux/XDG locations.
    """
    candidates: list[Path] = []

    for env_name in ("OPENCODE_DB", "OPENCODE_DB_PATH"):
        configured = os.environ.get(env_name, "").strip()
        if configured:
            candidates.append(Path(os.path.expandvars(configured)).expanduser())

    local_app_data = os.environ.get("LOCALAPPDATA", "").strip()
    app_data = os.environ.get("APPDATA", "").strip()
    for root_text in (local_app_data, app_data):
        if root_text:
            candidates.extend(_database_paths_under(Path(root_text)))

    home = Path.home()
    candidates.extend(
        [
            home / ".opencode" / "opencode.db",
            home / "AppData" / "Local" / "opencode" / "opencode.db",
            home / "AppData" / "Roaming" / "opencode" / "opencode.db",
        ]
    )

    candidates.extend(
        _database_paths_under(home / "Library" / "Application Support")
    )

    xdg_data_home = os.environ.get("XDG_DATA_HOME", "").strip()
    if xdg_data_home:
        candidates.extend(_database_paths_under(Path(xdg_data_home)))
    candidates.extend(_database_paths_under(home / ".local" / "share"))

    unique: list[Path] = []
    seen: set[str] = set()
    for candidate in candidates:
        key = os.path.normcase(os.path.abspath(os.path.expandvars(str(candidate))))
        if key not in seen:
            seen.add(key)
            unique.append(candidate)
    return unique


def resolve_db_path(argument: str | None, non_interactive: bool = False) -> Path:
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

    if non_interactive:
        raise WrappedError(
            "No OpenCode database was found and --non-interactive was supplied. "
            "Use --db to provide the path to opencode.db."
        )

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


def config_candidates(
    explicit_path: str | Path | None = None,
    cwd: str | Path | None = None,
    home: str | Path | None = None,
) -> list[Path]:
    if explicit_path is not None:
        return [Path(os.path.expandvars(str(explicit_path))).expanduser()]

    current_dir = Path(cwd) if cwd is not None else Path.cwd()
    home_dir = Path(home) if home is not None else Path.home()
    return [
        current_dir / CONFIG_FILENAME,
        home_dir / ".config" / CONFIG_DIR_NAME / CONFIG_FILENAME,
    ]


def _config_error(message: str) -> WrappedError:
    return WrappedError(f"Invalid configuration: {message}")


def validate_config(data: dict[str, Any]) -> dict[str, Any]:
    allowed = {"name", "db", "accent", "year", "metric3", "output-dir", "format", "pricing"}
    unknown = sorted(set(data) - allowed)
    if unknown:
        raise _config_error(
            "unknown key(s): " + ", ".join(unknown) + "; supported keys are " + ", ".join(sorted(allowed))
        )

    normalized: dict[str, Any] = {}
    for key in ("name", "db", "output-dir"):
        if key in data:
            value = data[key]
            if not isinstance(value, str) or not value.strip():
                raise _config_error(f"'{key}' must be a non-empty string")
            normalized[key] = value.strip()

    if "accent" in data:
        try:
            normalized["accent"] = parse_accent(str(data["accent"]))
        except argparse.ArgumentTypeError as exc:
            raise _config_error(str(exc)) from exc

    if "year" in data:
        try:
            normalized["year"] = parse_years(data["year"])
        except argparse.ArgumentTypeError as exc:
            raise _config_error(str(exc)) from exc

    if "metric3" in data:
        value = str(data["metric3"])
        if value not in METRIC3_LABELS:
            raise _config_error(
                f"'metric3' must be one of {', '.join(sorted(METRIC3_LABELS))}"
            )
        normalized["metric3"] = value

    if "format" in data:
        value = str(data["format"]).lower()
        if value not in OUTPUT_FORMATS:
            raise _config_error(f"'format' must be one of {', '.join(OUTPUT_FORMATS)}")
        normalized["format"] = value

    if "pricing" in data:
        pricing = data["pricing"]
        if not isinstance(pricing, dict):
            raise _config_error("'pricing' must be an object")
        allowed_pricing = {"input_per_m", "output_per_m", "cache_read_per_m"}
        unknown_pricing = sorted(set(pricing) - allowed_pricing)
        if unknown_pricing:
            raise _config_error(
                "unknown pricing key(s): " + ", ".join(unknown_pricing)
            )
        normalized_pricing = dict(PRICING)
        for key in allowed_pricing:
            if key not in pricing:
                continue
            value = pricing[key]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
                raise _config_error(f"'pricing.{key}' must be a non-negative number")
            normalized_pricing[key] = float(value)
        normalized["pricing"] = normalized_pricing

    return normalized


def load_config(
    explicit_path: str | Path | None = None,
    cwd: str | Path | None = None,
    home: str | Path | None = None,
) -> dict[str, Any]:
    """Load the first JSON config found, preferring the working directory."""
    candidates = config_candidates(explicit_path, cwd=cwd, home=home)
    for candidate in candidates:
        if not candidate.exists():
            if explicit_path is not None:
                raise WrappedError(f"Configuration file not found: {candidate}")
            continue
        if not candidate.is_file():
            raise WrappedError(f"Configuration path is not a file: {candidate}")
        try:
            data = json.loads(candidate.read_text(encoding="utf-8"))
        except OSError as exc:
            raise WrappedError(f"Could not read configuration file {candidate}: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise WrappedError(
                f"Configuration file {candidate} is not valid JSON: {exc.msg}"
            ) from exc
        if not isinstance(data, dict):
            raise _config_error(f"{candidate} must contain a JSON object")
        return validate_config(data)
    return {}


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


def validate_db_schema(connection: sqlite3.Connection) -> None:
    required = {"session_v2", "session_message"}
    rows = connection.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
    ).fetchall()
    found = {str(row[0]) for row in rows}
    missing = sorted(required - found)
    if missing:
        found_text = ", ".join(sorted(found)) if found else "none"
        raise WrappedError(
            "The OpenCode database is missing required table(s): "
            + ", ".join(missing)
            + f". Found tables: {found_text}."
        )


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
    pricing_override: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cursor = con.cursor()
    validate_db_schema(con)
    date_expr = local_date_expression()
    pricing = dict(PRICING if pricing_override is None else pricing_override)

    filter_start: dt.date | None = None
    filter_end: dt.date | None = None
    if requested_year is not None:
        filter_start, filter_end = year_bounds(con, requested_year)

    message_where = ""
    filter_params: tuple[int, int] = ()
    if filter_start is not None and filter_end is not None:
        filter_params = local_day_epoch_bounds(filter_start, filter_end)
        message_where = "WHERE time_created >= ? AND time_created < ?"

    if requested_year is None:
        token_row = cursor.execute(
            """
            SELECT
              COALESCE(SUM(tokens_input), 0),
              COALESCE(SUM(tokens_output), 0),
              COALESCE(SUM(tokens_reasoning), 0),
              COALESCE(SUM(tokens_cache_read), 0),
              COALESCE(SUM(tokens_cache_write), 0),
              COALESCE(SUM(cost), 0)
            FROM session_v2
            """
        ).fetchone()
        input_t, output_t, reasoning_t, cache_r, cache_w, actual_cost = token_row
        session_row = cursor.execute(
            """
            SELECT
              COALESCE(SUM(CASE WHEN parent_id IS NULL THEN 1 ELSE 0 END), 0),
              COALESCE(SUM(CASE WHEN parent_id IS NOT NULL THEN 1 ELSE 0 END), 0)
            FROM session_v2
            """
        ).fetchone()
    else:
        # Year cards use message timestamps for every metric. A session that
        # crosses New Year is therefore counted in the year containing its
        # messages instead of the year in which the session was created.
        token_row = cursor.execute(
            """
            SELECT
              COALESCE(SUM(CASE WHEN token.key = 'input' THEN token.value ELSE 0 END), 0),
              COALESCE(SUM(CASE WHEN token.key = 'output' THEN token.value ELSE 0 END), 0),
              COALESCE(SUM(CASE WHEN token.key = 'reasoning' THEN token.value ELSE 0 END), 0),
              COALESCE(SUM(CASE
                WHEN token.key = 'cache' THEN json_extract(token.value, '$.read')
                ELSE 0
              END), 0),
              COALESCE(SUM(CASE
                WHEN token.key = 'cache' THEN json_extract(token.value, '$.write')
                ELSE 0
              END), 0)
            FROM session_message
            LEFT JOIN json_each(json_extract(session_message.data, '$.tokens')) AS token
            WHERE session_message.type = 'assistant'
              AND session_message.time_created >= ?
              AND session_message.time_created < ?
            """,
            filter_params,
        ).fetchone()
        input_t, output_t, reasoning_t, cache_r, cache_w = token_row
        cost_row = cursor.execute(
            """
            SELECT COALESCE(SUM(json_extract(session_message.data, '$.cost')), 0)
            FROM session_message
            WHERE session_message.type = 'assistant'
              AND session_message.time_created >= ?
              AND session_message.time_created < ?
            """,
            filter_params,
        ).fetchone()
        actual_cost = cost_row[0] if cost_row else 0
        session_row = cursor.execute(
            """
            SELECT
              COUNT(DISTINCT CASE WHEN session.parent_id IS NULL THEN message.session_id END),
              COUNT(DISTINCT CASE WHEN session.parent_id IS NOT NULL THEN message.session_id END)
            FROM session_message AS message
            JOIN session_v2 AS session ON session.id = message.session_id
            WHERE message.time_created >= ? AND message.time_created < ?
            """,
            filter_params,
        ).fetchone()

    input_t = int(input_t or 0)
    output_t = int(output_t or 0)
    reasoning_t = int(reasoning_t or 0)
    cache_r = int(cache_r or 0)
    cache_w = int(cache_w or 0)
    total_all = input_t + output_t + reasoning_t + cache_r + cache_w
    total_uncached = input_t + output_t + reasoning_t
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
          {date_expr} AS activity_day,
          COALESCE(SUM(CASE WHEN token.key = 'input' THEN token.value ELSE 0 END), 0),
          COALESCE(SUM(CASE WHEN token.key = 'output' THEN token.value ELSE 0 END), 0),
          COALESCE(SUM(CASE WHEN token.key = 'reasoning' THEN token.value ELSE 0 END), 0),
          COALESCE(SUM(CASE
            WHEN token.key = 'cache' THEN json_extract(token.value, '$.read')
            ELSE 0
          END), 0),
          COALESCE(SUM(CASE
            WHEN token.key = 'cache' THEN json_extract(token.value, '$.write')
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
    for day, i, o, r, c, cache_write in daily_rows:
        if not day:
            continue
        i, o, r = int(i or 0), int(o or 0), int(r or 0)
        c, cache_write = int(c or 0), int(cache_write or 0)
        daily[day] = {
            "input": i,
            "output": o,
            "reasoning": r,
            "cache": c,
            "cache_write": cache_write,
            "total": i + o + r + c + cache_write,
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


def render_svg(stats: dict[str, Any]) -> str:
    """Render a self-contained SVG card without requiring a browser."""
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
    title = f"OpenCode Wrapped {year_label}: {title_name} Year"

    accent_rgb = ",".join(str(channel) for channel in hex_to_rgb(accent))
    level1 = mix_colors("#1c201b", accent, 0.28)
    level2 = mix_colors("#1c201b", accent, 0.55)
    level_colors = {0: "#1c201b", 1: level1, 2: level2, 3: accent}

    month_labels: list[str] = []
    for label in layout["month_labels"]:
        x = 44 + (int(label["column"]) - 1) * (layout["cell"] + layout["gap"])
        month_labels.append(
            f'<text x="{x:.3f}" y="332" fill="#646964" font-size="8">{html.escape(str(label["label"]))}</text>'
        )

    levels = stats["heatmap_levels"]
    cells: list[str] = []
    current = heatmap_start
    while current <= end:
        iso_day = current.isoformat()
        offset = (current - heatmap_start).days
        column = (offset + layout["weekday_offset"]) // 7 + 1
        row = current.weekday() + 1
        x = 44 + (column - 1) * (layout["cell"] + layout["gap"])
        y = 338 + (row - 1) * (layout["cell"] + layout["gap"])
        level = int(levels.get(iso_day, 0))
        cells.append(
            f'<rect x="{x:.3f}" y="{y:.3f}" width="{layout["cell"]:.3f}" '
            f'height="{layout["cell"]:.3f}" rx="2" fill="{level_colors[level]}"/>'
        )
        current += dt.timedelta(days=1)

    pricing = stats["pricing"]
    pricing_text = (
        f"Est. API value at premium benchmark (${pricing['input_per_m']:.2f}/"
        f"${pricing['output_per_m']:.2f}/${pricing['cache_read_per_m']:.2f} per M)"
    )

    escaped_title = html.escape(title)
    escaped_name = html.escape(title_name)
    escaped_range = html.escape(range_label)
    escaped_metric_value = html.escape(metric3_value)
    escaped_metric_label = html.escape(metric3_label)

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="560" height="680" viewBox="0 0 560 680" role="img" aria-labelledby="title desc">
  <title id="title">{escaped_title}</title>
  <desc id="desc">{escaped_title}. {active_days} active days, {fmt_tokens(int(stats['tokens']['total_all']))} tokens.</desc>
  <defs>
    <radialGradient id="top-glow" cx="100%" cy="0%" r="55%">
      <stop offset="0%" stop-color="{accent}" stop-opacity="0.12"/>
      <stop offset="100%" stop-color="{accent}" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="bottom-glow" cx="0%" cy="100%" r="55%">
      <stop offset="0%" stop-color="{accent}" stop-opacity="0.07"/>
      <stop offset="100%" stop-color="{accent}" stop-opacity="0"/>
    </radialGradient>
  </defs>
  <rect width="560" height="680" fill="#0c0d0c"/>
  <rect width="560" height="680" fill="url(#top-glow)"/>
  <rect width="560" height="680" fill="url(#bottom-glow)"/>
  <line x1="0" y1="0.5" x2="560" y2="0.5" stroke="#e8e9e8" stroke-opacity="0.12"/>
  <g font-family="Segoe UI, Arial, sans-serif">
    <circle cx="47" cy="50" r="2.5" fill="{accent}"/>
    <text x="58" y="54" fill="#7d827d" font-size="10.5" font-weight="500" letter-spacing="1.7">OPENCODE WRAPPED · {html.escape(year_label)}</text>
    <text x="44" y="101" fill="#e6e8e4" font-size="31" font-weight="500" letter-spacing="-0.8">{escaped_name}</text>
    <text x="44" y="134" fill="#e6e8e4" font-size="31" font-weight="500" letter-spacing="-0.8">year in OpenCode</text>
    <text x="38" y="238" fill="#f0f2ee" font-size="122" font-weight="300" letter-spacing="-6.7">{html.escape(total_display)}</text>
    <text x="44" y="273" fill="#b9beb9" font-size="34" font-weight="400">tokens</text>
    <text x="44" y="313" fill="#767b76" font-size="10" font-weight="500" letter-spacing="1.4">ACTIVITY</text>
    <text x="303" y="313" fill="#626761" font-size="9.5">{escaped_range}</text>
    <text x="516" y="313" fill="#8a8f8c" font-size="9.5" text-anchor="end">{active_days} ACTIVE DAYS</text>
    <g>{''.join(month_labels)}</g>
    <g>{''.join(cells)}</g>
    <g transform="translate(393 412)">
      <text x="0" y="7" fill="#6a6f6a" font-size="9">less</text>
      <rect x="25" y="1" width="7" height="7" rx="2" fill="#1c201b"/>
      <rect x="36" y="1" width="7" height="7" rx="2" fill="{level1}"/>
      <rect x="47" y="1" width="7" height="7" rx="2" fill="{level2}"/>
      <rect x="58" y="1" width="7" height="7" rx="2" fill="{accent}"/>
      <text x="73" y="7" fill="#6a6f6a" font-size="9">more</text>
    </g>
    <line x1="44" y1="445" x2="516" y2="445" stroke="#e8e9e8" stroke-opacity="0.08"/>
    <g>
      <text x="44" y="492" fill="#eef0ec" font-size="36" font-weight="400" letter-spacing="-1.2">{streak} days</text>
      <text x="44" y="513" fill="#8a8f8c" font-size="13.5">Longest streak</text>
      <line x1="200" y1="470" x2="200" y2="518" stroke="#e8e9e8" stroke-opacity="0.07"/>
      <text x="217" y="492" fill="#eef0ec" font-size="36" font-weight="400" letter-spacing="-1.2">{html.escape(peak_display)}</text>
      <text x="217" y="513" fill="#8a8f8c" font-size="13.5">Peak day</text>
      <line x1="365" y1="470" x2="365" y2="518" stroke="#e8e9e8" stroke-opacity="0.07"/>
      <text x="382" y="492" fill="#eef0ec" font-size="36" font-weight="400" letter-spacing="-1.2">{escaped_metric_value}</text>
      <text x="382" y="513" fill="#8a8f8c" font-size="13.5">{escaped_metric_label}</text>
    </g>
    <text x="44" y="548" fill="#777c77" font-size="9.5" font-weight="500">{stats['sessions']['total']:,} sessions · {stats['prompts']:,} prompts · {active_days:,} active days</text>
    <text x="44" y="570" fill="#5c615c" font-size="8.5">{html.escape(pricing_text)} · Local data only</text>
    <text x="44" y="594" fill="#4f544f" font-size="8.5">Generated locally from OpenCode data</text>
  </g>
</svg>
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


def assert_standalone_svg(document: str) -> None:
    forbidden = [
        (r"https?://(?!www\.w3\.org/2000/svg)", "external URL"),
        (r"\b(?:src|href)\s*=", "external source or link attribute"),
        (r"<image\b", "external image element"),
        (r"<script\b", "script element"),
    ]
    for pattern, description in forbidden:
        if re.search(pattern, document, flags=re.IGNORECASE):
            raise WrappedError(f"Generated SVG contains a forbidden {description}")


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
    """Return installed Chrome, Chromium, Edge, or Firefox executables."""
    candidates: list[Path] = list(BROWSERS)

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

    home = Path.home()
    candidates.extend(
        [
            home / "Applications" / "Google Chrome.app" / "Contents" / "MacOS" / "Google Chrome",
            home / "Applications" / "Chromium.app" / "Contents" / "MacOS" / "Chromium",
            home / "Applications" / "Microsoft Edge.app" / "Contents" / "MacOS" / "Microsoft Edge",
            home / "Applications" / "Firefox.app" / "Contents" / "MacOS" / "firefox",
        ]
    )

    browser_commands = (
        "chrome.exe",
        "chrome",
        "msedge.exe",
        "msedge",
        "chromium.exe",
        "chromium",
        "chromium-browser",
        "google-chrome",
        "google-chrome-stable",
        "microsoft-edge",
        "microsoft-edge-stable",
        "firefox.exe",
        "firefox",
    )
    for command in browser_commands:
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


def browser_search_summary() -> str:
    return (
        "Windows: Program Files and Program Files (x86) Chrome/Edge paths, "
        "%LOCALAPPDATA% Chrome/Edge paths, and chrome.exe/msedge.exe/firefox.exe on PATH\n"
        "  macOS: /Applications and ~/Applications Chrome, Chromium, Edge, and Firefox "
        "application bundles\n"
        "  Linux/PATH: google-chrome, google-chrome-stable, chromium, chromium-browser, "
        "microsoft-edge, microsoft-edge-stable, and firefox\n"
        "  Cross-platform PATH: chrome, chrome.exe, msedge, msedge.exe, chromium, "
        "chromium.exe, and firefox.exe"
    )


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


def _inject_css_before_head_end(source: str, css: str) -> str:
    """Insert CSS into the last style block before the closing head tag."""
    head_match = re.search(r"</head\s*>", source, flags=re.IGNORECASE)
    if head_match is None:
        raise WrappedError("Generated HTML does not contain a closing </head> tag")

    style_matches = list(
        re.finditer(r"</style\s*>", source[: head_match.start()], flags=re.IGNORECASE)
    )
    if not style_matches:
        raise WrappedError(
            "Generated HTML does not contain a closing </style> tag before </head>"
        )

    style_end = style_matches[-1]
    return (
        source[: style_end.start()]
        + f"    {css}\n  "
        + source[style_end.start() :]
    )


def screenshot(browser: Path, html_path: Path, png_path: Path) -> None:
    uri = html_path.resolve().as_uri()
    is_firefox = "firefox" in browser.name.lower()
    with tempfile.TemporaryDirectory(prefix="opencode-wrapped-shot-") as temp_dir:
        temp_path = Path(temp_dir)
        profile_dir = temp_path / "profile"
        profile_dir.mkdir()
        if is_firefox:
            source = html_path.read_text(encoding="utf-8")
            scale_css = (
                f"html, body {{ width: {CARD_W * SCALE}px; height: {CARD_H * SCALE}px; }}"
                f".card {{ transform: scale({SCALE}); transform-origin: top left; }}"
            )
            browser_html = temp_path / "opencode-wrapped-firefox.html"
            browser_html.write_text(
                _inject_css_before_head_end(source, scale_css),
                encoding="utf-8",
            )
            browser_uri = browser_html.resolve().as_uri()
            command = [
                str(browser),
                "--headless",
                "--screenshot",
                str(png_path),
                "--window-size",
                f"{CARD_W * SCALE},{CARD_H * SCALE}",
                f"--profile={profile_dir}",
                browser_uri,
            ]
        else:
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


def _convert_with_powershell(
    powershell: str,
    png_path: Path,
    jpg_path: Path,
) -> None:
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


def _convert_with_command(command: list[str], label: str) -> None:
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
        raise WrappedError(f"{label} image conversion timed out after 120 seconds") from exc
    except OSError as exc:
        raise WrappedError(f"Could not start {label} for image conversion: {exc}") from exc
    if result.returncode != 0:
        details = (result.stderr or result.stdout or "No converter error output").strip()
        raise WrappedError(f"PNG to JPG conversion failed with {label}: {details}")


def jpg_conversion_available() -> bool:
    if os.name == "nt" and (shutil.which("powershell.exe") or shutil.which("pwsh")):
        return True
    if sys.platform == "darwin" and shutil.which("sips"):
        return True
    return bool(
        shutil.which("magick")
        or shutil.which("convert")
        or shutil.which("ffmpeg")
    )


def convert_png_to_jpg(png_path: Path, jpg_path: Path) -> None:
    powershell = shutil.which("powershell.exe") or shutil.which("pwsh")
    if os.name == "nt" and powershell:
        _convert_with_powershell(powershell, png_path, jpg_path)
    else:
        sips = shutil.which("sips")
        magick = shutil.which("magick")
        convert = shutil.which("convert")
        ffmpeg = shutil.which("ffmpeg")
        if sips and sys.platform == "darwin":
            _convert_with_command(
                [sips, "-s", "format", "jpeg", str(png_path), "--out", str(jpg_path)],
                "sips",
            )
        elif magick:
            _convert_with_command([magick, str(png_path), str(jpg_path)], "ImageMagick")
        elif convert:
            _convert_with_command([convert, str(png_path), str(jpg_path)], "ImageMagick")
        elif ffmpeg:
            _convert_with_command(
                [ffmpeg, "-y", "-loglevel", "error", "-i", str(png_path), str(jpg_path)],
                "FFmpeg",
            )
        else:
            raise JpgConversionUnavailable(
                "No PNG-to-JPG converter was found. Install ImageMagick or FFmpeg, "
                "or use --format png/svg."
            )

    if not jpg_path.exists() or jpg_path.stat().st_size < 1000:
        raise WrappedError("The image converter completed but did not create a valid JPG")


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


def render_png(browser: Path, html_path: Path, png_path: Path) -> tuple[int, int]:
    """Render to a sibling temporary file and atomically replace the PNG."""
    png_path.parent.mkdir(parents=True, exist_ok=True)
    temp_handle = tempfile.NamedTemporaryFile(
        dir=png_path.parent,
        prefix=f".{png_path.name}.",
        suffix=".tmp.png",
        delete=False,
    )
    temp_png = Path(temp_handle.name)
    temp_handle.close()
    temp_png.unlink(missing_ok=True)
    try:
        screenshot(browser, html_path, temp_png)
        dimensions = verify_png(temp_png)
        os.replace(temp_png, png_path)
        return dimensions
    finally:
        temp_png.unlink(missing_ok=True)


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
    parser.add_argument(
        "--version",
        action="version",
        version=__version__,
        help="Show the installed version and exit",
    )
    parser.add_argument("--name", help="Display name for the card")
    parser.add_argument("--db", help="Path to opencode.db")
    parser.add_argument(
        "--accent",
        type=parse_accent,
        help=f"Accent color in hex format (default: {DEFAULT_ACCENT})",
    )
    parser.add_argument(
        "--year",
        type=parse_years,
        metavar="YEARS",
        help=(
            "Limit statistics to one year, comma-separated years, or an inclusive range "
            "such as 2024-2026 (default: all available activity)"
        ),
    )
    parser.add_argument(
        "--metric3",
        choices=sorted(METRIC3_LABELS),
        help="Third metric card: cost, sessions, prompts, or messages (default: cost)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        help="Directory for generated files (default: next to the script)",
    )
    parser.add_argument(
        "--format",
        choices=OUTPUT_FORMATS,
        help="Visual output format: jpg, png, svg, or html (default: jpg)",
    )
    parser.add_argument(
        "--config",
        type=Path,
        help="Path to a JSON config file (default: search opencode-wrapped.json)",
    )
    parser.add_argument(
        "--no-image",
        action="store_true",
        help="Write JSON and HTML only, without browser-rendered JPG/PNG output",
    )
    parser.add_argument(
        "--non-interactive",
        action="store_true",
        help="Fail instead of prompting for a missing name or database path",
    )
    parser.add_argument(
        "--open",
        dest="open_result",
        action="store_true",
        help="Open the generated image, SVG, or HTML when finished",
    )
    return parser


def resolve_settings(
    args: argparse.Namespace,
    config: dict[str, Any],
) -> dict[str, Any]:
    """Merge JSON config with command-line values. CLI values take precedence."""
    accent_value = args.accent if args.accent is not None else config.get("accent", DEFAULT_ACCENT)
    metric3_value = args.metric3 if args.metric3 is not None else config.get("metric3", "cost")
    format_value = args.format if args.format is not None else config.get("format", "jpg")
    output_dir_value = (
        args.output_dir if args.output_dir is not None else config.get("output-dir", HERE)
    )
    years_value = args.year if args.year is not None else config.get("year")

    return {
        "name": args.name if args.name is not None else config.get("name"),
        "db": args.db if args.db is not None else config.get("db"),
        "accent": parse_accent(str(accent_value)),
        "metric3": str(metric3_value),
        "years": list(years_value) if years_value is not None else None,
        "output_dir": Path(os.path.expandvars(str(output_dir_value))).expanduser(),
        "format": str(format_value).lower(),
        "pricing": dict(config.get("pricing", PRICING)),
    }


def output_paths(
    output_dir: Path,
    year: int | None = None,
    multiple_years: bool = False,
) -> dict[str, Path]:
    suffix = f"-{year}" if multiple_years and year is not None else ""
    return {
        "stats": output_dir / f"wrapped-stats{suffix}.json",
        "html": output_dir / f"opencode-wrapped{suffix}.html",
        "jpg": output_dir / f"opencode-wrapped{suffix}.jpg",
        "png": output_dir / f"opencode-wrapped{suffix}.png",
        "svg": output_dir / f"opencode-wrapped{suffix}.svg",
    }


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


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    config = load_config(args.config)
    settings = resolve_settings(args, config)
    name = resolve_name(settings["name"], non_interactive=args.non_interactive)
    db_path = resolve_db_path(settings["db"], non_interactive=args.non_interactive)

    output_dir = Path(settings["output_dir"])
    output_dir.mkdir(parents=True, exist_ok=True)
    requested_years: list[int | None] = (
        list(settings["years"]) if settings["years"] is not None else [None]
    )
    multiple_years = len(requested_years) > 1
    output_format = str(settings["format"])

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
    open_target: Path | None = None
    try:
        connection, temp_db = open_db(db_path)
        for requested_year in requested_years:
            stats = query_stats(
                connection,
                name=name,
                accent=settings["accent"],
                metric3=settings["metric3"],
                requested_year=requested_year,
                pricing_override=settings["pricing"],
            )
            paths = output_paths(output_dir, requested_year, multiple_years)

            document = render_html(stats)
            assert_standalone_html(document)
            write_atomic(
                paths["stats"],
                json.dumps(stats, indent=2, ensure_ascii=False) + "\n",
            )
            write_atomic(paths["html"], document)
            saved_paths = [paths["stats"], paths["html"]]

            if output_format == "svg":
                svg_document = render_svg(stats)
                assert_standalone_svg(svg_document)
                write_atomic(paths["svg"], svg_document)
                saved_paths.append(paths["svg"])
                if open_target is None:
                    open_target = paths["svg"]

            if output_format in {"jpg", "png"} and not args.no_image:
                browser = find_browser()
                if browser is None:
                    print(
                        "Warning: no Chrome, Chromium, Edge, or Firefox browser was found. "
                        "JSON and HTML were written, but image rendering was skipped.\n"
                        "Locations tried:\n  " + browser_search_summary(),
                        file=sys.stderr,
                    )
                elif output_format == "jpg" and not jpg_conversion_available():
                    print(
                        "Warning: no PNG-to-JPG converter was found. Writing PNG instead. "
                        "Install ImageMagick or FFmpeg, or use --format png/svg.",
                        file=sys.stderr,
                    )
                    dimensions = render_png(browser, paths["html"], paths["png"])
                    saved_paths.append(paths["png"])
                    if open_target is None:
                        open_target = paths["png"]
                    print(
                        f"Wrote {paths['png'].name} ({dimensions[0]}x{dimensions[1]}, "
                        f"{paths['png'].stat().st_size:,} bytes)."
                    )
                elif output_format == "jpg":
                    dimensions = render_jpg(browser, paths["html"], paths["jpg"])
                    saved_paths.append(paths["jpg"])
                    if open_target is None:
                        open_target = paths["jpg"]
                    print(
                        f"Wrote {paths['jpg'].name} ({dimensions[0]}x{dimensions[1]}, "
                        f"{paths['jpg'].stat().st_size:,} bytes)."
                    )
                else:
                    dimensions = render_png(browser, paths["html"], paths["png"])
                    saved_paths.append(paths["png"])
                    if open_target is None:
                        open_target = paths["png"]
                    print(
                        f"Wrote {paths['png'].name} ({dimensions[0]}x{dimensions[1]}, "
                        f"{paths['png'].stat().st_size:,} bytes)."
                    )
            elif output_format in {"jpg", "png"} and args.no_image:
                print("Image rendering skipped because --no-image was supplied.")

            if open_target is None:
                open_target = paths["html"]
            print_summary(stats, saved_paths)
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

    if args.open_result and open_target is not None:
        open_result(open_target)
    return 0


def cli(argv: Optional[Sequence[str]] = None) -> int:
    try:
        return main(argv)
    except KeyboardInterrupt:
        print("\nCancelled.", file=sys.stderr)
        return 130
    except (WrappedError, sqlite3.Error, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(cli())
