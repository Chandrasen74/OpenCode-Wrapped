# Changelog

All notable changes to OpenCode Wrapped are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project uses semantic versioning.

## [Unreleased]

### Added

- Installable `opencode-wrapped` package with a `opencode-wrapped` console command.
- Module entry point through `python -m opencode_wrapped`.
- `--version`, `--output-dir`, `--format`, `--config`, and `--non-interactive` options.
- Cross-platform OpenCode database discovery for Windows, macOS, and Linux, including XDG data paths.
- Cross-platform browser discovery for Chrome, Chromium, Edge, and Firefox, including macOS application bundles and Linux PATH commands.
- PNG and SVG output formats in addition to the existing JPG and HTML outputs.
- Self-contained SVG rendering that does not require a browser.
- Multi-year generation through comma-separated years and inclusive ranges such as `2024-2026` or `2024:2026`.
- Optional `opencode-wrapped.json` configuration with CLI values taking precedence.
- Configurable API benchmark pricing.
- Standard-library unit tests and a GitHub Actions matrix covering Windows, macOS, and Linux.
- `CHANGELOG.md` and `CONTRIBUTING.md` contributor documentation.

### Changed

- Year-filtered sessions, token totals, and costs now use message timestamps, keeping sessions that cross New Year consistent with the heatmap.
- Cache-write tokens are included in total token counts.
- Missing browser and image-converter diagnostics now list the locations and commands that were tried.
- JPG conversion uses PowerShell and System.Drawing on Windows, `sips` on macOS, and ImageMagick or FFmpeg on other systems, with a PNG fallback when no JPG converter is available.
- The profile sync helper updates its target branch with `git pull --rebase` before publishing.

### Fixed

- Database schema mismatches now report missing required tables clearly instead of leaking a raw SQLite error.
- The demo SVG now shows the same total session count in its metric and summary line.
- Removed unused date-formatting code and reused the shared local-date SQL expression.

### Deferred

- Adaptive heatmap thresholds remain fixed; changing them would alter the card's established visual scale.
- Repository release metadata, including a `v0.1.0` tag and GitHub release, requires a commit and GitHub action outside this change.

## [0.1.0] - 2026-12-18

### Added

- Initial standalone OpenCode Wrapped generator.
- Read-only local SQLite statistics collection.
- Standalone HTML card and daily activity heatmap.
- Headless Chrome or Edge rendering to a verified 1680 x 2040 JPG.
- Interactive name and database-path prompts.
- Windows profile-repository publishing helper.
