# Contributing to OpenCode Wrapped

Thanks for helping improve OpenCode Wrapped. Keep changes focused, preserve the local-only privacy model, and avoid adding runtime dependencies without a strong reason.

## Development setup

OpenCode Wrapped supports Python 3.10 and newer and uses only the Python standard library at runtime.

Clone the repository, create a virtual environment, and install the project in editable mode:

```bash
git clone https://github.com/Chandrasen74/OpenCode-Wrapped.git
cd OpenCode-Wrapped
python -m venv .venv
```

Activate the environment:

```powershell
.\.venv\Scripts\Activate.ps1
```

```bash
source .venv/bin/activate
```

Then install the package:

```bash
python -m pip install -e .
```

Run the generator in either of these equivalent ways:

```bash
opencode-wrapped --help
python -m opencode_wrapped --help
python refresh_wrapped.py --help
```

The direct script remains supported for existing local workflows and scheduled tasks.

## Tests

Run the complete standard-library test suite from the repository root:

```bash
python -m unittest discover -v
```

The tests do not need a real OpenCode database or browser. Database behavior uses temporary SQLite fixtures, and browser detection is mocked.

Before opening a pull request, also verify:

```bash
python -m opencode_wrapped --version
python -m opencode_wrapped --help
python -m py_compile refresh_wrapped.py opencode_wrapped\__init__.py opencode_wrapped\__main__.py
git diff --check
```

On Linux and macOS, replace backslash-separated compile paths with forward slashes.

## Code style

- Follow PEP 8 and keep the existing type annotations.
- Prefer small functions with explicit names and clear user-facing errors.
- Use the standard library for runtime and test code unless a dependency is separately approved.
- Keep database access read-only and preserve the `backup()` fallback for locked databases.
- Keep generated files atomic: write to a temporary sibling, verify it, then replace the final file with `os.replace`.
- Keep HTML standalone and run `assert_standalone_html()` before writing it.
- Add or update unit tests for changed parsing, database, rendering, and CLI behavior.
- Update `README.md` and `CHANGELOG.md` when user-visible behavior changes.

## Platform notes

### Windows

```powershell
python -m pip install -e .
python -m unittest discover -v
opencode-wrapped --format jpg
```

Windows uses PowerShell and `System.Drawing` for JPG conversion. Chrome, Chromium, and Edge are detected from standard installation paths and `PATH`.

### macOS

```bash
python3 -m pip install -e .
python3 -m unittest discover -v
python3 -m opencode_wrapped --format jpg
```

The generator checks `/Applications` and `~/Applications` for browsers. `sips` provides native JPG conversion.

### Linux

```bash
python3 -m pip install -e .
python3 -m unittest discover -v
python3 -m opencode_wrapped --format jpg
```

Browser executables are detected through `PATH`. Install ImageMagick or FFmpeg for JPG conversion, or use `--format png` or `--format svg`.

## Pull requests

1. Create a focused branch from `main`.
2. Make the smallest change that solves the issue.
3. Add tests and documentation.
4. Run the complete test suite and the verification commands above.
5. Open a pull request with the behavior change, compatibility impact, and test results.

Do not include generated `wrapped-stats.json`, HTML, JPG, PNG, or SVG files in a pull request unless they are intentional documentation fixtures.
