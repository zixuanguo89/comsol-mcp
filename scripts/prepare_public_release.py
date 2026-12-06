"""Build a clean public-release tree from the working repository.

The development tree contains internal research material (extracted COMSOL
documentation, model-library scans), local artifacts and machine-specific paths.
This script copies only the publishable files into ``dist/public-release`` and
sanitises machine-specific absolute paths, so the result can be committed to a
public Git repository without leaking private paths or redistributing COMSOL
documentation.

Usage::

    python scripts/prepare_public_release.py [--out dist/public-release] [--check]

The script exits non-zero if, after sanitising, any private path fragment remains.
"""

from __future__ import annotations

import argparse
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

#: Top-level entries copied into the public tree.
INCLUDE = [
    "README.md",
    "LICENSE",
    "NOTICE",
    "CONTRIBUTING.md",
    "pyproject.toml",
    "install.ps1",
    ".gitignore",
    ".gitattributes",
    ".github",
    "src",
    "tests",
    "scripts",
    "config",
    "docs",
]

#: Paths that must not be published (directory names anywhere, or exact relative paths).
EXCLUDE_DIR_NAMES = {"research", "comsol_workspace", ".dev", ".git", "__pycache__",
                     ".pytest_cache", ".venv", "build", "dist", "node_modules",
                     ".mypy_cache", ".ruff_cache"}
EXCLUDE_REL_PREFIXES = ("docs/progress",)
EXCLUDE_FILES = {"docs/DEVELOPMENT.md"}  # internal multi-agent development contract
EXCLUDE_SUFFIXES = {".pyc", ".pyo", ".mph", ".log", ".avi", ".webm", ".mp4", ".gif"}
EXCLUDE_NAMES = {".DS_Store", "Thumbs.db"}

TEXT_SUFFIXES = {".md", ".py", ".json", ".toml", ".ps1", ".yml", ".yaml", ".txt",
                 ".cmd", ".bat", ".cff", ".cfg", ".ini", ".html", ".js", ".ts", ".sh"}

# A Windows path separator, escaped or plain: "\" or "\\".
_SEP = r"(\\{1,2})"

#: Regex-based path sanitisation, applied in order (most specific first).
#: Group conventions: 1 = drive, 2 = separator between drive and the next segment.
REPLACEMENTS: list[tuple[re.Pattern[str], str]] = [
    # ...\AppData\Roaming\Python\Python3xx\site-packages\imageio_ffmpeg\...\ffmpeg*.exe -> <ffmpeg>
    (re.compile(
        r"[A-Za-z]:" + _SEP + r"Users" + _SEP + r'[^\\"\s]+' + _SEP + r"AppData" + _SEP +
        r"Roaming" + _SEP + r"Python" + _SEP + r"Python3\d+" + _SEP + r"site-packages" + _SEP +
        r"imageio_ffmpeg" + _SEP + r"binaries" + _SEP + r'[^\\"\s]+\.exe'),
     "<ffmpeg>"),
    # ...\Desktop\Comsol MCP -> C:\path\to\comsol-mcp (escaped and plain forms)
    (re.compile(
        r"[A-Za-z]:" + _SEP + r"Users" + _SEP + r'[^\\"\s]+' + _SEP + r"Desktop" + _SEP +
        r"Comsol MCP"),
     lambda m: m.group(1) + m.group(2) + "path" + m.group(2) + "to" + m.group(2) + "comsol-mcp"),
    # C:\Program Files\Python3xx\python.exe -> python
    (re.compile(r"[A-Za-z]:" + _SEP + r"Program Files" + _SEP + r"Python3\d+" + _SEP + r"python\.exe"),
     "python"),
    # Remaining user-profile paths -> C:\Users\<you> (keeps following segments)
    (re.compile(r"([A-Za-z]:)" + _SEP + r"Users" + _SEP + r'(?!<you>)[^\\"\s]+'),
     lambda m: m.group(1) + m.group(2) + "Users" + m.group(2) + "<you>"),
    # "& <cmd>" shell prefix produced by path replacement
    (re.compile(r"&\s+python\b"), "python"),
]

#: Patterns that must not survive sanitisation.
FORBIDDEN_PATTERNS = [
    re.compile(r'[A-Za-z]:\\{1,2}Users\\{1,2}(?!<you>)[^\\"\s]+'),
    re.compile(r"Python3\d+\\{1,2}python\.exe"),
    re.compile(r"\\\\Users\\\\[A-Za-z0-9._-]+\\\\Desktop"),
]


def rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def excluded(path: Path) -> bool:
    relstr = rel(path)
    parts = set(relstr.split("/"))
    if parts & EXCLUDE_DIR_NAMES:
        return True
    if relstr in EXCLUDE_FILES:
        return True
    for prefix in EXCLUDE_REL_PREFIXES:
        if relstr == prefix or relstr.startswith(prefix + "/"):
            return True
    if path.suffix.lower() in EXCLUDE_SUFFIXES:
        return True
    if path.name in EXCLUDE_NAMES:
        return True
    return False


def sanitize(text: str) -> str:
    for pattern, replacement in REPLACEMENTS:
        text = pattern.sub(replacement, text)
    return text


def copy_file(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    if source.suffix.lower() in TEXT_SUFFIXES:
        try:
            text = source.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            shutil.copy2(source, target)
            return
        target.write_text(sanitize(text), encoding="utf-8")
    else:
        shutil.copy2(source, target)


def copy_tree(src: Path, out: Path, copy_file_fn) -> None:  # type: ignore[no-untyped-def]
    for item in sorted(src.rglob("*")):
        if item.is_dir() or excluded(item):
            continue
        copy_file_fn(item, out / item.relative_to(ROOT))


def check_markdown_links(out: Path, files: list[Path]) -> list[str]:
    """Report relative markdown links that point to files missing from the public tree."""
    problems: list[str] = []
    names = {p.relative_to(out).as_posix() for p in files}
    for path in files:
        if path.suffix.lower() != ".md":
            continue
        relpath = path.relative_to(out).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")
        for match in re.finditer(r"\]\(([^)\s]+)\)", text):
            target = match.group(1).split("#")[0].strip()
            if not target or "://" in target or target.startswith("#") or target.startswith("mailto:"):
                continue
            if target.startswith("../../"):
                continue
            try:
                reltarget = (path.parent / target).resolve().relative_to(out).as_posix()
            except ValueError:
                continue
            if reltarget.endswith("/"):
                continue
            if reltarget not in names and not (out / reltarget).exists():
                problems.append(f"broken link in {relpath}: {target}")
    return problems[:30]


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default=str(ROOT / "dist" / "public-release"))
    parser.add_argument("--check", action="store_true",
                        help="only verify the existing output tree")
    args = parser.parse_args()
    out = Path(args.out).resolve()

    if not args.check:
        # Preserve the published git repository (.git) across rebuilds so each
        # release update is a normal commit on top of the previous one.
        git_dir = out / ".git"
        stash = out.parent / (out.name + ".git-stash")
        if git_dir.exists():
            if stash.exists():
                shutil.rmtree(stash)
            git_dir.rename(stash)
        if out.exists():
            shutil.rmtree(out)
        out.mkdir(parents=True, exist_ok=True)
        if stash.exists():
            stash.rename(out / ".git")
        for name in INCLUDE:
            source = ROOT / name
            if not source.exists():
                print(f"warning: missing {name}", file=sys.stderr)
                continue
            if source.is_dir():
                copy_tree(source, out, copy_file)
            else:
                copy_file(source, out / name)
        print(f"public tree written to {out}")

    # ---- validation ---------------------------------------------------
    problems: list[str] = []
    files = [p for p in out.rglob("*") if p.is_file()]
    total = sum(p.stat().st_size for p in files)
    for path in files:
        relstr = path.relative_to(out).as_posix()
        if relstr.startswith("research/") or "/research/" in "/" + relstr:
            problems.append(f"research file leaked: {relstr}")
        if relstr.startswith("docs/progress/") or relstr == "docs/DEVELOPMENT.md":
            problems.append(f"internal doc leaked: {relstr}")
        if path.suffix.lower() in TEXT_SUFFIXES:
            try:
                text = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for pattern in FORBIDDEN_PATTERNS:
                match = pattern.search(text)
                if match:
                    line = next((ln for ln in text.splitlines() if match.group(0) in ln), "")
                    problems.append(f"private path in {relstr}: {line.strip()[:160]}")
                    break
    required = ["README.md", "LICENSE", "CONTRIBUTING.md", "pyproject.toml",
                "src/comsol_mcp/server.py", "docs/TOOL_REFERENCE.md",
                "docs/TEST_REPORT.md", "config/README.md", ".github/workflows/ci.yml"]
    for name in required:
        if not (out / name).exists():
            problems.append(f"missing required file: {name}")
    problems.extend(check_markdown_links(out, files))

    print(f"files: {len(files)}  size: {total/1e6:.2f} MB")
    if problems:
        print("\nPROBLEMS:")
        for item in problems[:40]:
            print(" -", item)
        return 1
    print("PUBLIC RELEASE TREE: OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
