from __future__ import annotations

import contextlib
import datetime as dt
import html
import io
import json
import os
import sqlite3
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path
from unittest import mock

import refresh_wrapped
from opencode_wrapped import __version__


def epoch_ms(value: dt.datetime) -> int:
    return int(value.astimezone().timestamp() * 1000)


def create_test_database(path: Path, include_messages: bool = True) -> None:
    connection = sqlite3.connect(path)
    try:
        connection.execute(
            """
            CREATE TABLE session_v2 (
              id TEXT PRIMARY KEY,
              parent_id TEXT,
              time_created INTEGER NOT NULL,
              tokens_input INTEGER NOT NULL DEFAULT 0,
              tokens_output INTEGER NOT NULL DEFAULT 0,
              tokens_reasoning INTEGER NOT NULL DEFAULT 0,
              tokens_cache_read INTEGER NOT NULL DEFAULT 0,
              tokens_cache_write INTEGER NOT NULL DEFAULT 0,
              cost REAL NOT NULL DEFAULT 0
            )
            """
        )
        if include_messages:
            connection.execute(
                """
                CREATE TABLE session_message (
                  id TEXT PRIMARY KEY,
                  session_id TEXT NOT NULL,
                  type TEXT NOT NULL,
                  time_created INTEGER NOT NULL,
                  data TEXT NOT NULL
                )
                """
            )
        connection.commit()
    finally:
        connection.close()


def insert_message(
    connection: sqlite3.Connection,
    session_id: str,
    message_type: str,
    created: dt.datetime,
    tokens: dict[str, int] | None = None,
    cost: float = 0.0,
) -> None:
    data: dict[str, object] = {"cost": cost}
    if tokens is not None:
        data["tokens"] = {
            "input": tokens.get("input", 0),
            "output": tokens.get("output", 0),
            "reasoning": tokens.get("reasoning", 0),
            "cache": {
                "read": tokens.get("cache_read", 0),
                "write": tokens.get("cache_write", 0),
            },
        }
    connection.execute(
        "INSERT INTO session_message VALUES (?, ?, ?, ?, ?)",
        (
            f"{session_id}-{message_type}-{created.isoformat()}",
            session_id,
            message_type,
            epoch_ms(created),
            json.dumps(data),
        ),
    )


def sample_stats() -> dict[str, object]:
    return {
        "name": "Ada Lovelace",
        "accent": "#4ea8de",
        "metric3": "sessions",
        "range": {"start": "2026-01-01", "end": "2026-02-01"},
        "tokens": {"total_all": 12_300_000, "total_uncached": 3_200_000},
        "sessions": {"top_level": 4, "subagents": 1, "total": 5},
        "prompts": 42,
        "messages": 88,
        "active_days": 2,
        "longest_streak": 2,
        "peak_day": {"date": "2026-02-01", "tokens": 8_000_000},
        "actual_cost_usd": 3.08,
        "estimated_api_value_usd": 42.13,
        "estimated_saved_usd": 39.05,
        "heatmap_levels": {"2026-01-02": 1, "2026-02-01": 3},
        "daily": {},
        "pricing": {
            "model": "Premium API benchmark",
            "input_per_m": 3.5,
            "output_per_m": 17.5,
            "cache_read_per_m": 0.35,
        },
    }


class YearParsingTests(unittest.TestCase):
    def test_single_year(self) -> None:
        self.assertEqual(refresh_wrapped.parse_years("2026"), [2026])

    def test_comma_separated_years(self) -> None:
        self.assertEqual(refresh_wrapped.parse_years("2024, 2026"), [2024, 2026])

    def test_inclusive_ranges(self) -> None:
        self.assertEqual(refresh_wrapped.parse_years("2024-2026"), [2024, 2025, 2026])
        self.assertEqual(refresh_wrapped.parse_years("2024:2026"), [2024, 2025, 2026])

    def test_invalid_range_is_clear(self) -> None:
        with self.assertRaisesRegex(Exception, "start year must not be after"):
            refresh_wrapped.parse_years("2026-2024")


class CliTests(unittest.TestCase):
    def test_version_uses_package_version(self) -> None:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            with self.assertRaises(SystemExit) as raised:
                refresh_wrapped.build_parser().parse_args(["--version"])
        self.assertEqual(raised.exception.code, 0)
        self.assertIn(__version__, output.getvalue())

    def test_non_interactive_fails_without_prompting(self) -> None:
        with mock.patch.object(refresh_wrapped, "db_candidates", return_value=[]):
            with mock.patch("builtins.input", side_effect=AssertionError("must not prompt")):
                with self.assertRaisesRegex(refresh_wrapped.WrappedError, "non-interactive"):
                    refresh_wrapped.resolve_db_path(None, non_interactive=True)

    def test_non_interactive_name_uses_detected_default(self) -> None:
        with mock.patch.object(refresh_wrapped, "detect_default_name", return_value="Tester"):
            self.assertEqual(
                refresh_wrapped.resolve_name(None, non_interactive=True),
                "Tester",
            )


class DatabaseTests(unittest.TestCase):
    def test_candidates_include_windows_macos_and_linux_paths(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            home = root / "home"
            windows = root / "windows"
            xdg = root / "xdg"
            environment = {
                "LOCALAPPDATA": str(windows),
                "APPDATA": str(windows / "Roaming"),
                "XDG_DATA_HOME": str(xdg),
            }
            with mock.patch.dict(os.environ, environment, clear=True):
                with mock.patch.object(Path, "home", return_value=home):
                    candidates = refresh_wrapped.db_candidates()

        self.assertIn(windows / "opencode" / "opencode.db", candidates)
        self.assertIn(
            home / "Library" / "Application Support" / "opencode" / "opencode.db",
            candidates,
        )
        self.assertIn(xdg / "opencode" / "opencode.db", candidates)
        self.assertIn(home / ".local" / "share" / "opencode" / "opencode.db", candidates)

    def test_explicit_database_overrides_candidates(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            explicit = root / "explicit.db"
            other = root / "other.db"
            explicit.touch()
            other.touch()
            with mock.patch.object(refresh_wrapped, "db_candidates", return_value=[other]):
                resolved = refresh_wrapped.resolve_db_path(str(explicit))
            self.assertEqual(resolved, explicit.resolve())

    def test_missing_required_table_is_reported(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "incomplete.db"
            create_test_database(path, include_messages=False)
            connection = sqlite3.connect(path)
            try:
                with self.assertRaises(refresh_wrapped.WrappedError) as raised:
                    refresh_wrapped.validate_db_schema(connection)
            finally:
                connection.close()
        message = str(raised.exception)
        self.assertIn("session_message", message)
        self.assertIn("Found tables", message)

    def test_all_time_totals_include_cache_write(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "wrapped.db"
            create_test_database(path)
            connection = sqlite3.connect(path)
            try:
                connection.execute(
                    """
                    INSERT INTO session_v2
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "session-1",
                        None,
                        epoch_ms(dt.datetime(2024, 1, 2, 12)),
                        100,
                        20,
                        5,
                        30,
                        7,
                        1.5,
                    ),
                )
                insert_message(
                    connection,
                    "session-1",
                    "user",
                    dt.datetime(2024, 1, 2, 12),
                )
                insert_message(
                    connection,
                    "session-1",
                    "assistant",
                    dt.datetime(2024, 1, 2, 12, 5),
                    {
                        "input": 100,
                        "output": 20,
                        "reasoning": 5,
                        "cache_read": 30,
                        "cache_write": 7,
                    },
                    cost=1.5,
                )
                connection.commit()
                stats = refresh_wrapped.query_stats(
                    connection,
                    name="Test",
                    accent="#8fd147",
                    metric3="cost",
                    requested_year=None,
                )
            finally:
                connection.close()

        self.assertEqual(stats["tokens"]["total_all"], 162)
        self.assertEqual(stats["tokens"]["cache_write"], 7)

    def test_year_totals_use_message_timestamp_and_include_cache_write(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "wrapped.db"
            create_test_database(path)
            connection = sqlite3.connect(path)
            try:
                connection.execute(
                    """
                    INSERT INTO session_v2
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        "session-1",
                        None,
                        epoch_ms(dt.datetime(2023, 12, 31, 23, 30)),
                        9999,
                        9999,
                        9999,
                        9999,
                        9999,
                        99.0,
                    ),
                )
                insert_message(
                    connection,
                    "session-1",
                    "user",
                    dt.datetime(2024, 1, 2, 12),
                )
                insert_message(
                    connection,
                    "session-1",
                    "assistant",
                    dt.datetime(2024, 1, 2, 12, 5),
                    {
                        "input": 100,
                        "output": 20,
                        "reasoning": 5,
                        "cache_read": 30,
                        "cache_write": 7,
                    },
                    cost=1.5,
                )
                connection.commit()
                stats = refresh_wrapped.query_stats(
                    connection,
                    name="Test",
                    accent="#8fd147",
                    metric3="cost",
                    requested_year=2024,
                )
            finally:
                connection.close()

        self.assertEqual(stats["tokens"]["total_all"], 162)
        self.assertEqual(stats["tokens"]["cache_write"], 7)
        self.assertEqual(stats["sessions"]["total"], 1)
        self.assertEqual(stats["actual_cost_usd"], 1.5)


class BrowserTests(unittest.TestCase):
    def test_browser_candidates_use_shutil_which(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            browser = Path(temp_dir) / "firefox"
            browser.touch()
            with mock.patch.object(
                refresh_wrapped.shutil,
                "which",
                side_effect=lambda command: str(browser) if command == "firefox" else None,
            ) as which:
                candidates = refresh_wrapped.browser_candidates()

        self.assertIn(browser, candidates)
        which.assert_any_call("firefox")
        which.assert_any_call("google-chrome")
        which.assert_any_call("chromium")

    def test_firefox_css_is_injected_only_into_last_style_block_before_head(self) -> None:
        source = (
            "<html><head><style>first{}</style>"
            "<style>second{}</style></head><body></body></html>"
        )

        result = refresh_wrapped._inject_css_before_head_end(
            source,
            ".scale-card{}",
        )

        self.assertEqual(result.count(".scale-card{}"), 1)
        self.assertLess(result.index("first{}</style>"), result.index("second{}"))
        self.assertLess(result.index("second{}"), result.index(".scale-card{}"))
        self.assertLess(
            result.index(".scale-card{}"),
            result.index("</style>", result.index("second{}")),
        )

    def test_firefox_uses_headless_screenshot_arguments(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            html_path = root / "card.html"
            png_path = root / "card.png"
            browser = root / "firefox"
            html_path.write_text(
                "<html><head><style>body{}</style></head><body></body></html>",
                encoding="utf-8",
            )

            def fake_run(command: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
                screenshot_index = command.index("--screenshot")
                Path(command[screenshot_index + 1]).write_bytes(b"png" * 500)
                return subprocess.CompletedProcess(command, 0, "", "")

            with mock.patch.object(refresh_wrapped.subprocess, "run", side_effect=fake_run) as run:
                refresh_wrapped.screenshot(browser, html_path, png_path)

            command = run.call_args.args[0]
            self.assertIn("--headless", command)
            self.assertIn("--screenshot", command)
            self.assertIn("1680,2040", command)
            self.assertTrue(png_path.is_file())


class ConfigTests(unittest.TestCase):
    def test_json_config_is_loaded_and_validated(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            config_path = root / refresh_wrapped.CONFIG_FILENAME
            config_path.write_text(
                json.dumps(
                    {
                        "name": "Config User",
                        "accent": "#abc",
                        "year": "2024-2025",
                        "metric3": "prompts",
                        "output-dir": str(root / "out"),
                        "format": "svg",
                    }
                ),
                encoding="utf-8",
            )
            config = refresh_wrapped.load_config(cwd=root, home=root / "home")

        self.assertEqual(config["name"], "Config User")
        self.assertEqual(config["accent"], "#aabbcc")
        self.assertEqual(config["year"], [2024, 2025])
        self.assertEqual(config["metric3"], "prompts")
        self.assertEqual(config["format"], "svg")

    def test_invalid_config_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            config_path = root / refresh_wrapped.CONFIG_FILENAME
            config_path.write_text(
                json.dumps({"format": "pdf", "unknown": True}),
                encoding="utf-8",
            )
            with self.assertRaises(refresh_wrapped.WrappedError) as raised:
                refresh_wrapped.load_config(cwd=root, home=root / "home")
        self.assertIn("unknown key", str(raised.exception))

    def test_working_directory_config_precedes_user_config(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            cwd = root / "cwd"
            home = root / "home"
            cwd.mkdir()
            user_dir = home / ".config" / refresh_wrapped.CONFIG_DIR_NAME
            user_dir.mkdir(parents=True)
            (cwd / refresh_wrapped.CONFIG_FILENAME).write_text(
                json.dumps({"name": "Working Directory"}),
                encoding="utf-8",
            )
            (user_dir / refresh_wrapped.CONFIG_FILENAME).write_text(
                json.dumps({"name": "User Directory"}),
                encoding="utf-8",
            )
            config = refresh_wrapped.load_config(cwd=cwd, home=home)
        self.assertEqual(config["name"], "Working Directory")

    def test_cli_values_override_config(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir) / "cli-output"
            args = refresh_wrapped.build_parser().parse_args(
                [
                    "--name",
                    "CLI User",
                    "--year",
                    "2026",
                    "--output-dir",
                    str(output_dir),
                    "--format",
                    "png",
                ]
            )
            config = {
                "name": "Config User",
                "year": [2024],
                "output-dir": str(Path(temp_dir) / "config-output"),
                "format": "svg",
            }
            settings = refresh_wrapped.resolve_settings(args, config)

        self.assertEqual(settings["name"], "CLI User")
        self.assertEqual(settings["years"], [2026])
        self.assertEqual(settings["output_dir"], output_dir)
        self.assertEqual(settings["format"], "png")


class ImageFallbackTests(unittest.TestCase):
    def test_jpg_without_converter_falls_back_to_png(self) -> None:
        def fake_render_png(browser: Path, html_path: Path, png_path: Path) -> tuple[int, int]:
            png_path.write_bytes(b"png" * 500)
            return (1680, 2040)

        with tempfile.TemporaryDirectory() as temp_dir:
            output_dir = Path(temp_dir) / "out"
            with mock.patch.object(refresh_wrapped, "resolve_db_path", return_value=Path("fake.db")):
                with mock.patch.object(refresh_wrapped, "open_db", return_value=(mock.Mock(), None)):
                    with mock.patch.object(refresh_wrapped, "close_db"):
                        with mock.patch.object(refresh_wrapped, "query_stats", return_value=sample_stats()):
                            with mock.patch.object(refresh_wrapped, "find_browser", return_value=Path("fake-browser")):
                                with mock.patch.object(refresh_wrapped, "jpg_conversion_available", return_value=False):
                                    with mock.patch.object(refresh_wrapped, "render_png", side_effect=fake_render_png):
                                        refresh_wrapped.main(
                                            [
                                                "--name",
                                                "Test",
                                                "--format",
                                                "jpg",
                                                "--output-dir",
                                                str(output_dir),
                                                "--non-interactive",
                                            ]
                                        )
            self.assertTrue((output_dir / "opencode-wrapped.png").is_file())
            self.assertFalse((output_dir / "opencode-wrapped.jpg").exists())


class SvgAndOutputTests(unittest.TestCase):
    def test_svg_contains_title_year_name_and_metric(self) -> None:
        svg = refresh_wrapped.render_svg(sample_stats())
        self.assertIn("<svg", svg)
        self.assertIn("OpenCode Wrapped 2026", svg)
        self.assertIn("2026", svg)
        self.assertIn("Ada Lovelace", svg)
        self.assertIn("Total sessions", svg)
        self.assertIn("#4ea8de", svg)
        self.assertNotIn("http://", svg.replace("http://www.w3.org/2000/svg", ""))
        root = ET.fromstring(svg)
        self.assertTrue(root.tag.endswith("svg"))
        self.assertEqual(root.attrib["width"], "560")
        self.assertEqual(root.attrib["height"], "680")
        self.assertEqual(root.attrib["viewBox"], "0 0 560 680")

    def test_svg_escapes_dangerous_name_characters(self) -> None:
        dangerous_name = 'Ada "Script" <tag>&'
        stats = sample_stats()
        stats["name"] = dangerous_name

        svg = refresh_wrapped.render_svg(stats)

        expected_name = html.escape(
            refresh_wrapped.possessive(dangerous_name),
            quote=True,
        )
        self.assertIn(expected_name, svg)
        self.assertIn("&" + "quot;", svg)
        self.assertIn("&" + "lt;", svg)
        self.assertIn("&" + "gt;", svg)
        self.assertIn("&" + "amp;", svg)
        self.assertIn("&" + "#x27;", svg)
        self.assertNotIn(dangerous_name, svg)
        self.assertNotIn("<tag>", svg)
        self.assertNotIn('"Script"', svg)
        ET.fromstring(svg)

    def test_output_dir_and_multi_year_svg_outputs(self) -> None:
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            database = root / "wrapped.db"
            output_dir = root / "out"
            create_test_database(database)
            connection = sqlite3.connect(database)
            try:
                for year in (2024, 2025):
                    session_id = f"session-{year}"
                    connection.execute(
                        """
                        INSERT INTO session_v2
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            session_id,
                            None,
                            epoch_ms(dt.datetime(year, 2, 1, 12)),
                            100,
                            20,
                            5,
                            30,
                            7,
                            1.0,
                        ),
                    )
                    insert_message(
                        connection,
                        session_id,
                        "assistant",
                        dt.datetime(year, 2, 1, 12, 5),
                        {
                            "input": 100,
                            "output": 20,
                            "reasoning": 5,
                            "cache_read": 30,
                            "cache_write": 7,
                        },
                        cost=1.0,
                    )
                connection.commit()
            finally:
                connection.close()

            refresh_wrapped.main(
                [
                    "--db",
                    str(database),
                    "--name",
                    "Test User",
                    "--year",
                    "2024-2025",
                    "--format",
                    "svg",
                    "--output-dir",
                    str(output_dir),
                    "--non-interactive",
                ]
            )

            self.assertTrue((output_dir / "wrapped-stats-2024.json").is_file())
            self.assertTrue((output_dir / "opencode-wrapped-2024.html").is_file())
            self.assertTrue((output_dir / "opencode-wrapped-2024.svg").is_file())
            self.assertTrue((output_dir / "wrapped-stats-2025.json").is_file())
            self.assertTrue((output_dir / "opencode-wrapped-2025.html").is_file())
            self.assertTrue((output_dir / "opencode-wrapped-2025.svg").is_file())
            svg = (output_dir / "opencode-wrapped-2025.svg").read_text(encoding="utf-8")
            self.assertIn("OpenCode Wrapped 2025", svg)


if __name__ == "__main__":
    unittest.main()
