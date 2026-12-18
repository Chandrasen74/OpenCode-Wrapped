# OpenCode Wrapped

Spotify-Wrapped-style yearly card from your local OpenCode database.

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![No dependencies](https://img.shields.io/badge/No%20dependencies-stdlib%20only-2E7D32?style=flat-square)](https://docs.python.org/3/library/intro.html)
[![Platforms](https://img.shields.io/badge/Windows%20%7C%20macOS%20%7C%20Linux-0078D4?style=flat-square)](https://docs.python.org/3/)
[![License: MIT](https://img.shields.io/badge/License-MIT-8A2BE2?style=flat-square)](LICENSE)

## Demo

![OpenCode Wrapped example card](assets/demo.svg)

*Example card with fictional data.*

## Contents

- [What this project does](#what-this-project-does)
- [Features](#features)
- [Install](#install)
- [Quick start](#quick-start)
- [Command-line options](#command-line-options)
- [Output formats](#output-formats)
- [Multiple years](#multiple-years)
- [Configuration file](#configuration-file)
- [Data and browser detection](#data-and-browser-detection)
- [Outputs](#outputs)
- [Testing](#testing)
- [Publish to a GitHub profile](#publish-to-a-github-profile)
- [Privacy](#privacy)
- [Troubleshooting](#troubleshooting)
- [Repository structure](#repository-structure)
- [License](#license)

## What this project does

OpenCode Wrapped turns the activity already stored in your local OpenCode database into a polished, shareable yearly card. It reads your sessions and messages, calculates token and activity statistics, and renders a dark-themed card with a daily heatmap and summary metrics.

Everything runs on your machine. The generator does not need an API key, does not call OpenCode services, and does not modify the OpenCode database.

## Features

- Installable package with an `opencode-wrapped` console command
- Module execution through `python -m opencode_wrapped`
- Direct script execution through `python refresh_wrapped.py`
- Cross-platform OpenCode database discovery for Windows, macOS, and Linux
- Browser discovery for Chrome, Chromium, Edge, and Firefox
- JPG, PNG, SVG, and HTML output formats
- Self-contained SVG output that does not require a browser
- Single-year, comma-separated-year, and inclusive-range generation
- Optional JSON configuration with command-line overrides
- Interactive name prompt or fully non-interactive operation
- Configurable accent color and third metric
- Natural possessive names, including `James'` and `Ada's`
- A daily activity heatmap with month labels and a visible activity date range
- Atomic writes for JSON, HTML, SVG, PNG, and the final JPG
- A standalone HTML card with inline CSS and no external references

## Install

OpenCode Wrapped supports Python 3.10 and newer. Runtime dependencies are limited to the Python standard library.

### From a local clone

```bash
git clone https://github.com/Chandrasen74/OpenCode-Wrapped.git
cd OpenCode-Wrapped
python -m pip install -e .
```

### Directly from GitHub

```bash
python -m pip install "git+https://github.com/Chandrasen74/OpenCode-Wrapped.git"
```

### Without installation

The original script remains directly runnable:

```bash
python refresh_wrapped.py
```

## Quick start

Show the installed version:

```bash
opencode-wrapped --version
python -m opencode_wrapped --version
```

Generate the default JPG card:

```bash
opencode-wrapped
```

The script asks `Name for the card [<default>]:`. Press Enter to accept the detected default, or type a display name. If the database was not found automatically, it asks for the database path next.

For scheduled jobs and other unattended runs, fail instead of waiting for input:

```bash
opencode-wrapped --non-interactive --name "Your Name"
```

Write all outputs to a specific directory:

```bash
opencode-wrapped --output-dir ~/wrapped --format svg
```

## Command-line options

| Option | Default | Description |
| --- | --- | --- |
| `--version` | Not applicable | Print the package version and exit. |
| `--name NAME` | Interactive prompt with an auto-detected default | Display name used in the card title. |
| `--db PATH` | Auto-detected, then prompted if needed | Path to `opencode.db`. Explicitly overrides automatic detection. |
| `--accent HEX` | `#8fd147` | Accent color in `#rgb` or `#rrggbb` format. |
| `--year YEARS` | All available activity | One year, comma-separated years, or an inclusive range such as `2024-2026`. |
| `--metric3 CHOICE` | `cost` | Third metric card: `cost`, `sessions`, `prompts`, or `messages`. |
| `--output-dir PATH` | Next to `refresh_wrapped.py` | Directory for generated files. It is created if necessary. |
| `--format FORMAT` | `jpg` | Output format: `jpg`, `png`, `svg`, or `html`. |
| `--config PATH` | Searched automatically | Path to a JSON configuration file. |
| `--no-image` | `false` | Skip browser-rendered JPG or PNG output. JSON and HTML are still written. |
| `--non-interactive` | `false` | Fail instead of prompting for a missing name or database path. |
| `--open` | `false` | Open the generated image, SVG, or HTML when finished. |
| `-h, --help` | Not applicable | Show command-line help and exit. |

Command-line values always override values loaded from a configuration file.

The first two metric cards are always `Longest streak` and `Peak day`. The `--metric3` option controls the third card.

## Output formats

Every run writes `wrapped-stats.json` and `opencode-wrapped.html`. The `--format` option controls the additional visual output:

| Format | Additional output | Browser required | Notes |
| --- | --- | --- | --- |
| `jpg` | `opencode-wrapped.jpg` | Yes | Existing 1680 x 2040 JPG output. If no JPG converter is installed, the run warns and writes PNG instead. |
| `png` | `opencode-wrapped.png` | Yes | Verified 1680 x 2040 PNG output. |
| `svg` | `opencode-wrapped.svg` | No | Self-contained vector card with the same title, year, name, metrics, and accent data. |
| `html` | None | No | Writes only the standard JSON and HTML outputs. |

`--no-image` skips JPG and PNG browser rendering. It does not suppress SVG generation.

## Multiple years

`--year` accepts a single year, comma-separated years, or an inclusive range:

```bash
opencode-wrapped --year 2024
opencode-wrapped --year 2024,2025,2026
opencode-wrapped --year 2024-2026
opencode-wrapped --year 2024:2026
```

Each requested year produces its own card. When more than one year is requested, output filenames include the year:

```text
wrapped-stats-2024.json
opencode-wrapped-2024.html
opencode-wrapped-2024.svg
wrapped-stats-2025.json
opencode-wrapped-2025.html
opencode-wrapped-2025.svg
```

A single-year run keeps the original filenames for backward compatibility. If a requested year has no assistant activity, the run reports that year clearly.

Year-filtered totals use message timestamps. This keeps sessions that cross New Year consistent with the heatmap rather than assigning the entire session to its creation year.

## Configuration file

The generator looks for `opencode-wrapped.json` in this order:

1. The current working directory
2. `~/.config/opencode-wrapped/opencode-wrapped.json`

Use `--config PATH` to load a specific file instead.

Example:

```json
{
  "name": "Ada Lovelace",
  "accent": "#4ea8de",
  "year": "2024-2026",
  "metric3": "sessions",
  "output-dir": "~/wrapped",
  "format": "svg",
  "pricing": {
    "input_per_m": 3.5,
    "output_per_m": 17.5,
    "cache_read_per_m": 0.35
  }
}
```

Supported keys are:

- `name`
- `db`
- `accent`
- `year`
- `metric3`
- `output-dir`
- `format`
- `pricing`

The pricing values are optional and must be non-negative numbers. They control the estimated API value shown on the card; recorded provider cost remains separate.

If no configuration file exists, the command uses the same defaults and output behavior as before.

## Data and browser detection

### OpenCode database

The generator checks these platform-aware locations:

- `OPENCODE_DB` and `OPENCODE_DB_PATH`
- Windows `%LOCALAPPDATA%` and `%APPDATA%` application-data paths
- `~/.opencode/opencode.db`
- macOS `~/Library/Application Support/opencode/opencode.db`
- Linux `$XDG_DATA_HOME/opencode/opencode.db`
- `~/.local/share/opencode/opencode.db`

The standard OpenCode suffix `opencode/opencode.db` is reused across platform data roots. An explicit `--db` path always takes precedence.

The database is opened read-only. If the source is locked, the generator copies it to a temporary database with SQLite's `backup()` API before querying. The schema is checked for `session_v2` and `session_message`, and missing tables are reported clearly.

### Browser

Browser detection checks:

- Standard Windows Chrome and Edge installation paths
- `%LOCALAPPDATA%` Chrome and Edge paths
- macOS `/Applications` and `~/Applications` application bundles
- `chrome`, `chromium`, `google-chrome`, `microsoft-edge`, and `firefox` on `PATH`, including common platform-specific names

When no browser is found, JSON and HTML are still written and the warning lists the locations and commands that were tried.

### JPG conversion

- Windows: PowerShell with `System.Drawing`
- macOS: `sips`
- Linux and other systems: ImageMagick (`magick` or `convert`) or FFmpeg

If a browser is available but no JPG converter is found, the default JPG run prints a warning and writes a PNG instead. Use `--format png` or `--format svg` to select those formats explicitly.

## Outputs

| File | Purpose |
| --- | --- |
| `wrapped-stats.json` | Machine-readable statistics, metadata, pricing, and daily activity. |
| `opencode-wrapped.html` | Standalone 560 x 680 card source with inline CSS and no external dependencies. |
| `opencode-wrapped.jpg` | Shareable 1680 x 2040 image, written when JPG rendering is enabled and available. |
| `opencode-wrapped.png` | Shareable 1680 x 2040 image, written for PNG output or as the JPG fallback. |
| `opencode-wrapped.svg` | Self-contained vector card, written for SVG output. |

Files are overwritten on each successful run. JSON, HTML, SVG, PNG, and JPG writes are atomic. The final JPG replaces the previous image only after screenshot and conversion verification.

## Testing

The test suite uses only `unittest` and does not require a real database or browser:

```bash
python -m unittest discover -v
```

The tests cover year parsing, database discovery and schema validation, cross-year timestamp behavior, browser detection, config parsing and precedence, SVG rendering, output directories, and multi-year generation.

See [CONTRIBUTING.md](CONTRIBUTING.md) for the full development workflow.

## Publish to a GitHub profile

### 1. Create the special profile repository

Create a public repository with the exact same name as your GitHub username:

```text
<username>/<username>
```

GitHub renders the root `README.md` of that repository on your profile page.

### 2. Add the image to your profile README

Add this Markdown to the profile repository's `README.md`. The URL points to `assets/opencode-wrapped.jpg` in your profile repository and includes descriptive alternative text:

```markdown
![My OpenCode Wrapped card](https://raw.githubusercontent.com/<username>/<username>/main/assets/opencode-wrapped.jpg)
```

### 3. Generate the card locally

Run the generator from the OpenCode-Wrapped repository:

```bash
opencode-wrapped
```

The image is written next to `refresh_wrapped.py` unless `--output-dir` is used. Copy it into the profile repository's `assets/` directory.

### 4. Copy, commit, and push

Clone your profile repository, then run the included helper:

```powershell
gh repo clone <username>/<username> YOUR_CLONE_PATH
.\examples\sync-to-profile.ps1 -Username "YOUR_USERNAME" -ClonePath "YOUR_CLONE_PATH"
```

The helper validates the clone's origin remote, requires a clean working tree, updates the current branch with `git pull --rebase`, copies only `opencode-wrapped.jpg`, stages only `assets/opencode-wrapped.jpg`, commits with your existing local Git identity, and pushes the current branch. It never force-pushes and never embeds credentials in the script.

Set your own Git identity before the first run. Authenticate with GitHub CLI or SSH, and prefer those methods over storing a PAT in a file.

### 5. Schedule the refresh locally with Task Scheduler

The helper can regenerate the card before copying it by using `-Generate` and `-CardName`:

```powershell
.\examples\sync-to-profile.ps1 -Username "YOUR_USERNAME" -ClonePath "YOUR_CLONE_PATH" -Generate -CardName "YOUR_USERNAME"
```

For example, create a daily task that runs at 09:00 from PowerShell:

```powershell
schtasks.exe /Create /TN 'OpenCode Wrapped Daily' /SC DAILY /ST 09:00 /TR 'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "YOUR_OPENCODE_WRAPPED_REPO\examples\sync-to-profile.ps1" -Username "YOUR_USERNAME" -ClonePath "YOUR_CLONE_PATH" -Generate -CardName "YOUR_USERNAME"'
```

Replace both path placeholders with your actual clone locations. If a path contains spaces, keep the quoted values shown above. You can also create the same task with the Windows Task Scheduler UI.

GitHub Actions cannot regenerate this card because the OpenCode database exists only on your local machine. The runner would need a copy of that database, which would expose private activity and defeat the local-only design.

## Privacy

The generator makes no network calls and reads only the local OpenCode database. The generated JSON, HTML, JPG, PNG, and SVG contain your display name and usage statistics. Do not commit those outputs publicly unless you intend to share that information. The repository's `.gitignore` excludes the generated files to help prevent accidental commits.

Only the image that you intentionally copy into your public profile repository should be published there.

## Troubleshooting

| Problem | What to do |
| --- | --- |
| `Database not found` | Pass the database explicitly with `--db`, or provide the path when prompted. Use `--non-interactive` to fail instead of waiting. |
| `missing required table(s)` | The selected SQLite file is not a current OpenCode database or uses an incompatible schema. Confirm the path. |
| `No local activity found` | Confirm that OpenCode has recorded sessions and assistant messages. The generator needs activity in `session_v2` and `session_message`. |
| No browser is found | Install Chrome, Chromium, Edge, or Firefox, or use `--format svg` or `--format html`. The warning lists all detection locations. |
| No JPG converter is found | Install ImageMagick or FFmpeg, or use `--format png` or `--format svg`. The JPG run automatically falls back to PNG. |
| `--year` has no activity | Choose a year with recorded activity or omit `--year` to include all available activity. |
| The JPG is locked by a viewer | Close the image viewer or any application holding `opencode-wrapped.jpg`, then run the generator again. |

## Repository structure

```text
OpenCode-Wrapped/
|-- .github/workflows/ci.yml
|-- .gitignore
|-- CHANGELOG.md
|-- CONTRIBUTING.md
|-- LICENSE
|-- README.md
|-- pyproject.toml
|-- refresh_wrapped.py
|-- opencode_wrapped/
|   |-- __init__.py
|   `-- __main__.py
|-- tests/
|   |-- __init__.py
|   `-- test_opencode_wrapped.py
|-- assets/
|   `-- demo.svg
`-- examples/
    `-- sync-to-profile.ps1
```

| Path | Purpose |
| --- | --- |
| `refresh_wrapped.py` | Local database reader, statistics engine, HTML/SVG renderer, and image generator. |
| `opencode_wrapped/` | Importable package, version source, console entry point, and module entry point. |
| `tests/` | Standard-library unit and integration tests. |
| `assets/demo.svg` | Text-based preview using fictional data. |
| `examples/sync-to-profile.ps1` | Optional helper for copying the card into a profile repository and publishing it. |
| `pyproject.toml` | Package metadata and dependency-free build configuration. |
| `.gitignore` | Excludes generated outputs and temporary files. |
| `LICENSE` | MIT license terms. |

## License

Released under the MIT License. See [LICENSE](LICENSE).
