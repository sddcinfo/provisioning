#!/usr/bin/env python3
"""House line-count ceiling check (vendored, stdlib-only, no AI).

VENDORED FILE: do not edit by hand; regenerate from the upstream generator.
Self-contained: it classifies hand-authored code files and fails if any exceeds
the line ceiling, using a stable per-file logical line count.

Hand-authored code only (generated lockfiles, binaries, data, config and docs
are excluded). No allowlist: any code file over the ceiling fails, with no
grandfathering. Run from a repo root (or pass a path); exits non-zero and prints
offenders worst-first when any code file exceeds the ceiling.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

MAX_FILE_LINES = 1000

# Hand-authored code languages this gate applies to. Expanded with a magic
# trailing comma so ruff keeps it stable across consumer line-lengths (88-120);
# an inline literal would reflow differently under each.
CODE_LANGS = {
    "python",
    "go",
    "javascript",
    "typescript",
    "astro",
    "shell",
    "css",
    "html",
}

_LANG_BY_SUFFIX = {
    ".py": "python",
    ".pyi": "python",
    ".go": "go",
    ".js": "javascript",
    ".mjs": "javascript",
    ".ts": "typescript",
    ".tsx": "typescript",
    ".jsx": "javascript",
    ".astro": "astro",
    ".sh": "shell",
    ".bash": "shell",
    ".css": "css",
    ".html": "html",
}

# Binary / generated suffixes that carry no auditable code.
_SKIP_SUFFIXES = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".webp",
    ".svg",
    ".ico",
    ".pdf",
    ".zip",
    ".tar",
    ".gz",
    ".xz",
    ".zst",
    ".wav",
    ".mp3",
    ".pcm",
    ".ogg",
    ".flac",
    ".m4a",
    ".pptx",
    ".docx",
    ".xlsx",
    ".odp",
    ".odt",
    ".pyc",
    ".pyo",
    ".so",
    ".dylib",
    ".dll",
    ".o",
    ".onnx",
    ".safetensors",
    ".bin",
    ".pt",
    ".pth",
    ".gguf",
    ".woff",
    ".woff2",
    ".ttf",
    ".eot",
    ".efi",
    ".lock",
    ".min.js",
    ".min.css",
}

# Generated dependency lockfiles: tracked text, but machine-written.
_SKIP_NAMES = {
    "package-lock.json",
    "pnpm-lock.yaml",
    "yarn.lock",
    "poetry.lock",
    "Cargo.lock",
    "composer.lock",
    "go.sum",
}

# Generated / vendored dirs (normally untracked, but guard anyway).
_SKIP_DIR_PARTS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "__pycache__",
    "dist",
    "build",
    ".wrangler",
    ".repo-audit",
}


def lang_of(rel: str) -> str:
    name = Path(rel).name.lower()
    if name == "dockerfile" or name.endswith(".dockerfile"):
        return "dockerfile"
    return _LANG_BY_SUFFIX.get(Path(rel).suffix.lower(), "other")


def _skip(rel: str) -> bool:
    if set(Path(rel).parts) & _SKIP_DIR_PARTS:
        return True
    if Path(rel).name in _SKIP_NAMES:
        return True
    if Path(rel).suffix.lower() in _SKIP_SUFFIXES:
        return True
    return rel.endswith((".min.js", ".min.css"))


def _tracked_files(root: Path) -> list[str]:
    res = subprocess.run(
        # -z: NUL-separated, unquoted output. Without it git C-style-quotes
        # paths with special chars (spaces, unicode), and a naive splitlines()
        # would yield the quoted form (which does not exist on disk) and the
        # file would be silently skipped.
        ["git", "ls-files", "-z"],
        cwd=str(root),
        capture_output=True,
        text=True,
        check=False,
    )
    if res.returncode != 0:
        # Fail closed: a gate that cannot enumerate files must not pass.
        print(
            f"check_file_ceiling: git ls-files failed in {root}: {res.stderr.strip()}",
            file=sys.stderr,
        )
        raise SystemExit(1)
    return [ln for ln in res.stdout.split("\0") if ln.strip()]


def offenders(root: Path) -> list[tuple[str, int]]:
    """Return ``[(relpath, n_lines), ...]`` for code files over the ceiling, worst-first."""
    out: list[tuple[str, int]] = []
    for rel in sorted(f for f in _tracked_files(root) if not _skip(f)):
        if lang_of(rel) not in CODE_LANGS:
            continue
        # Two separate clauses on purpose: this gate is vendored and may run
        # under whatever python a fresh box has, and ruff rewrites a tuple
        # except (parens on/off) by target-version, which would flip the file
        # in and out of `ruff format --check`. Two clauses are portable to
        # every python 3.x and ruff never touches them.
        try:
            text = (root / rel).read_text(encoding="utf-8")
        except OSError:
            continue
        except UnicodeDecodeError:
            continue
        if not text:
            continue
        # logical line count: splitlines() counts a trailing-newline file
        # correctly (3 for "a\nb\nc\n" and for "a\nb\nc"), unlike
        # count("\n") + 1 which over-counts newline-terminated files by one.
        n_lines = len(text.splitlines())
        if n_lines > MAX_FILE_LINES:
            out.append((rel, n_lines))
    return sorted(out, key=lambda t: (-t[1], t[0]))


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    root = Path(argv[0]).resolve() if argv else Path.cwd()
    over = offenders(root)
    if not over:
        print(f"ceiling: all code files <= {MAX_FILE_LINES} lines")
        return 0
    print(f"ceiling: {len(over)} file(s) over {MAX_FILE_LINES} lines:", file=sys.stderr)
    for rel, n in over:
        print(f"  {n:>6}  {rel}", file=sys.stderr)
    print(
        f"break them into sub-{MAX_FILE_LINES}-line modules (no grandfathering).",
        file=sys.stderr,
    )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
