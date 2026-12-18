# OpenCode Wrapped

Spotify-Wrapped-style yearly card from your local OpenCode database.

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![No dependencies](https://img.shields.io/badge/No%20dependencies-stdlib%20only-2E7D32?style=flat-square)](https://docs.python.org/3/library/intro.html)
[![Windows](https://img.shields.io/badge/Windows-0078D4?style=flat-square&logo=windows&logoColor=white)](https://learn.microsoft.com/windows/)
[![License: MIT](https://img.shields.io/badge/License-MIT-8A2BE2?style=flat-square)](LICENSE)

## Demo

![OpenCode Wrapped example card](assets/demo.svg)

*Example card with fictional data.*

## What this project does

OpenCode Wrapped turns the activity already stored in your local OpenCode database into a polished, shareable yearly card. It reads your sessions and messages, calculates token and activity statistics, and renders a dark-themed card with a daily heatmap and summary metrics.

Everything runs on your machine. The generator does not need an API key, does not call OpenCode services, and does not modify the OpenCode database.

## How it works

1. Finds the local OpenCode SQLite database, or accepts an explicit path with `--db`.
2. Opens the database read-only and aggregates sessions, prompts, messages, tokens, costs, active days, streaks, and daily activity.
3. Writes `wrapped-stats.json` and a standalone `opencode-wrapped.html` file next to `refresh_wrapped.py`.
4. Uses a local headless Chrome or Edge installation to screenshot the HTML as a temporary PNG.
5. Converts the PNG to JPG through Windows PowerShell and the built-in `System.Drawing` library, verifies the result, and replaces `opencode-wrapped.jpg` atomically.
6. Leaves the JSON, HTML, and JPG beside the script for you to inspect, share, or publish.

`--no-image` skips browser rendering and writes JSON and HTML only. If Chrome or Edge cannot be found, the script still writes the JSON and HTML, reports a warning, and exits successfully without a JPG.

## Features

- Interactive name prompt with an auto-detected default from your global Git name, then your operating-system username, and finally `My`
- Command-line controls for `--name`, `--db`, `--accent`, `--year`, `--metric3`, `--no-image`, and `--open`
- A selectable third metric: estimated API savings, total sessions, total prompts, or total messages
- A daily activity heatmap with month labels and a visible activity date range
- Natural possessive names, including `James'` and `Ada's`
- A footer summary with total sessions, prompts, and active days
- A configurable lime, green, or custom accent color
- Atomic writes for JSON, HTML, and the final JPG
- A standalone HTML card with inline CSS, no external references, and no downloaded fonts
- A shareable 1680 x 2040 JPG produced from a 560 x 680 card at 3x scale

## Language and stack

- **Python 3.10+**: the complete generator, using only the standard library
- **SQLite**: read locally through Python's `sqlite3` module
- **HTML5 and inline CSS**: the standalone card layout
- **Chrome or Edge**: local headless screenshot rendering
- **Windows PowerShell and System.Drawing**: temporary PNG-to-JPG conversion
- **Build tooling**: none; there is no `requirements.txt` or package installation step

## Prerequisites

- Windows 10 or Windows 11
- Python 3.10 or newer
- OpenCode used at least once, so `~/.local/share/opencode/opencode.db` exists
- Google Chrome or Microsoft Edge, only when you want a JPG

The generator also checks `OPENCODE_DB`, `OPENCODE_DB_PATH`, and common Windows application-data locations. If it cannot find the database, it prompts for a path.

## Install and run locally

```bash
git clone https://github.com/Chandrasen74/OpenCode-Wrapped.git
cd OpenCode-Wrapped
python refresh_wrapped.py
```

The script asks `Name for the card [<default>]:`. Press Enter to accept the detected default, or type a display name. If the database was not found automatically, it asks for the database path next.

All outputs are written next to `refresh_wrapped.py`. No Python packages are required.

## Usage and examples

The examples below use PowerShell. Names and figures are fictional.

Generate a card with the detected defaults:

```powershell
python refresh_wrapped.py
```

Set the display name:

```powershell
python refresh_wrapped.py --name "Ada Lovelace"
```

Limit the statistics and heatmap to a year, and show total sessions as the third metric:

```powershell
python refresh_wrapped.py --year 2026 --metric3 sessions
```

Use a custom accent color:

```powershell
python refresh_wrapped.py --accent "#4ea8de"
```

Write JSON and HTML only, without launching a browser:

```powershell
python refresh_wrapped.py --no-image
```

Open the JPG when it was rendered, or the HTML otherwise:

```powershell
python refresh_wrapped.py --open
```

Use an explicit database path:

```powershell
python refresh_wrapped.py --db "$HOME/.local/share/opencode/opencode.db"
```

A fictional terminal summary looks like this:

```text
OpenCode Wrapped summary
  Total tokens: 8,765,432
  Estimated API value: $42.13
  Actual API cost: $3.08
  Estimated saved: $39.05
  Active days: 92
  Longest streak: 18 days
  Peak day: 2026-11-14 (1,284,902 tokens)

Saved files
  wrapped-stats.json
  opencode-wrapped.html
  opencode-wrapped.jpg
```

## Outputs

| File | Purpose |
| --- | --- |
| `wrapped-stats.json` | Machine-readable statistics, metadata, pricing, and daily activity for further analysis |
| `opencode-wrapped.html` | Standalone 560 x 680 card source with inline CSS and no external dependencies |
| `opencode-wrapped.jpg` | Shareable 1680 x 2040 image, written when browser rendering is enabled and Chrome or Edge is available |

The files are overwritten on each successful run. JSON and HTML are written atomically, and the JPG replaces the previous image only after the browser screenshot and conversion have both been verified.

## CLI reference

| Option | Default | Description |
| --- | --- | --- |
| `--name NAME` | Interactive prompt with an auto-detected default | Display name used in the card title. |
| `--db PATH` | Auto-detected, then prompted if needed | Path to `opencode.db`. Environment-variable and common local paths are checked first. |
| `--accent HEX` | `#8fd147` | Accent color in `#rgb` or `#rrggbb` format. |
| `--year YYYY` | All available activity | Limit sessions, prompts, messages, tokens, active days, streaks, and the heatmap to one calendar year. |
| `--metric3 CHOICE` | `cost` | Third metric card: `cost`, `sessions`, `prompts`, or `messages`. |
| `--no-image` | `false` | Skip browser rendering. JSON and HTML are still written. |
| `--open` | `false` | Open the generated JPG, or the HTML when no image was rendered. |
| `-h, --help` | Not applicable | Show the command-line help and exit. |

The first two metric cards are always `Longest streak` and `Peak day`. The `--metric3` option controls the third card.

## Automate it to your GitHub profile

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

```powershell
python refresh_wrapped.py
```

The JPG is written next to `refresh_wrapped.py`. Copy it into the profile repository's `assets/` directory.

### 4. Copy, commit, and push

Clone your profile repository, then run the included helper:

```powershell
gh repo clone <username>/<username> YOUR_CLONE_PATH
.\examples\sync-to-profile.ps1 -Username "YOUR_USERNAME" -ClonePath "YOUR_CLONE_PATH"
```

The helper copies `opencode-wrapped.jpg`, stages only `assets/opencode-wrapped.jpg`, commits with your existing local Git identity, and pushes the current branch. It validates that the clone's `origin` remote is the expected `<username>/<username>` repository before changing anything.

Set your own Git identity before the first run. Authenticate with GitHub CLI or SSH, and prefer those methods over storing a PAT in a file. The helper uses your existing Git or GitHub CLI credentials and never embeds credentials in the script.

### 5. Schedule the refresh locally with Windows Task Scheduler

The helper can regenerate the card before copying it by using `-Generate` and `-CardName`:

```powershell
.\examples\sync-to-profile.ps1 -Username "YOUR_USERNAME" -ClonePath "YOUR_CLONE_PATH" -Generate -CardName "YOUR_USERNAME"
```

For example, create a daily task that runs at 09:00 from PowerShell:

```powershell
schtasks.exe /Create /TN 'OpenCode Wrapped Daily' /SC DAILY /ST 09:00 /TR 'powershell.exe -NoProfile -ExecutionPolicy Bypass -File "YOUR_OPENCODE_WRAPPED_REPO\examples\sync-to-profile.ps1" -Username "YOUR_USERNAME" -ClonePath "YOUR_CLONE_PATH" -Generate -CardName "YOUR_USERNAME"'
```

Replace both path placeholders with your actual clone locations. If a path contains spaces, keep the quoted values shown above. You can also create the same task with the Windows Task Scheduler UI.

GitHub Actions alone cannot regenerate this card because the OpenCode database exists only on your local machine. The runner would need a copy of that database, which would expose private activity and defeat the local-only design.

## Privacy

The generator makes no network calls and reads only the local OpenCode database. The generated JSON, HTML, and JPG contain your display name and usage statistics, however. Do not commit those outputs publicly unless you intend to share that information. The repository's `.gitignore` excludes the generated files to help prevent accidental commits.

Only the image that you intentionally copy into your public profile repository should be published there.

## Troubleshooting

| Problem | What to do |
| --- | --- |
| `Database not found` | Pass the database explicitly with `--db`, for example `--db "$HOME/.local/share/opencode/opencode.db"`, or enter the path when prompted. |
| `No local activity found` | Confirm that OpenCode has recorded sessions and assistant messages. The generator needs activity in the `session_v2` and `session_message` tables. |
| No Chrome or Edge is found | Install Chrome or Edge, or run with `--no-image` to write JSON and HTML only. A missing browser is reported as a warning and does not fail the run. |
| `--year YYYY` has no activity | Choose a year with recorded activity or omit `--year` to include all available activity. |
| The JPG is locked by a viewer | Close the image viewer or any application holding `opencode-wrapped.jpg`, then run the generator again. The final image is replaced atomically after conversion succeeds. |

## Repository structure

```text
OpenCode-Wrapped/
|-- .gitignore
|-- LICENSE
|-- README.md
|-- refresh_wrapped.py
|-- assets/
|   `-- demo.svg
`-- examples/
    `-- sync-to-profile.ps1
```

| Path | Purpose |
| --- | --- |
| `refresh_wrapped.py` | Local database reader, statistics engine, HTML renderer, and JPG generator |
| `assets/demo.svg` | Text-based preview using fictional data |
| `examples/sync-to-profile.ps1` | Optional helper for copying the card into a profile repository and publishing it |
| `.gitignore` | Excludes generated outputs and temporary files |
| `LICENSE` | MIT license terms |

## License

Released under the MIT License. See [LICENSE](LICENSE).
