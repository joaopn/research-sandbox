#!/usr/bin/env python3
"""The file work of the clean-up of a project's instructions.

    python3 check.py backup                  copy the instruction file and the
                                             rule files to a new dated folder
    python3 check.py sizes                   lines and characters of each
    python3 check.py lost <backup folder>    the lines of a backup that are in
                                             no instruction, rule or history
                                             file now

`lost` compares whole lines, leading and trailing whitespace aside. It exits
with 0 when no line is lost, 1 when it printed one, 2 on an error.

Nothing is ever deleted or overwritten. A link in place of a file is an
error. Standard library only; runs under any Python 3.9 or later.
"""
import argparse
import datetime
import shutil
import sys
from pathlib import Path


def fail(message):
    print(message, file=sys.stderr)
    sys.exit(2)


def md_files(folder):
    """The `*.md` files under `folder`, sorted; [] when it is absent. A link
    among them is an error: it would be left out of a backup without a word."""
    found = sorted(folder.rglob("*.md"))
    for path in found:
        if path.is_symlink():
            fail(f"{path} is a link; replace it with a regular file")
    return [path for path in found if path.is_file()]


def instruction_file(root):
    path = root / ".claude" / "CLAUDE.md"
    if path.is_symlink() or not path.is_file():
        fail(f"{path} is missing or is not a regular file")
    return path


def rules_folder(root):
    return root / ".claude" / "rules"


def read_lines(path):
    """The lines of `path`, each with its line end."""
    try:
        with open(path, encoding="utf-8") as f:
            return f.readlines()
    except UnicodeDecodeError:
        fail(f"{path} is not UTF-8 text")


def backup(root):
    instructions = instruction_file(root)
    rules = rules_folder(root)
    rule_files = md_files(rules)
    stamp = datetime.datetime.now().strftime("%Y-%m-%d-%H%M%S")
    folder = root / "PLAN" / "INSTRUCTION_SNAPSHOTS" / stamp
    folder.parent.mkdir(parents=True, exist_ok=True)
    try:
        folder.mkdir()
    except FileExistsError:
        fail(f"{folder} already exists; nothing was copied")
    shutil.copyfile(instructions, folder / "CLAUDE.md")
    for path in rule_files:
        copy = folder / "rules" / path.relative_to(rules)
        copy.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, copy)
    print(folder)


def sizes(root):
    total_lines = total_characters = 0
    print(f"{'lines':>8} {'characters':>10}  file")
    for path in [instruction_file(root), *md_files(rules_folder(root))]:
        lines = read_lines(path)
        characters = sum(map(len, lines))
        total_lines += len(lines)
        total_characters += characters
        print(f"{len(lines):>8} {characters:>10}  {path.relative_to(root)}")
    print(f"{total_lines:>8} {total_characters:>10}  total")


def lost(root, folder):
    """Print the lines of the backup `folder` that are nowhere now; return the
    exit status."""
    saved = md_files(folder)
    if not saved:
        fail(f"{folder} does not exist or holds no .md file")
    present = set()
    for path in [instruction_file(root), *md_files(rules_folder(root)),
                 *md_files(root / ".claude" / "history")]:
        present.update(line.strip() for line in read_lines(path))
    status = 0
    for path in saved:
        for number, line in enumerate(read_lines(path), 1):
            if line.strip() and line.strip() not in present:
                print(f"{path.relative_to(folder)}:{number}: {line.rstrip()}")
                status = 1
    return status


def main():
    parser = argparse.ArgumentParser(
        description="Back up, measure and check a project's instruction files.")
    parser.add_argument("--root", type=Path, default=Path("/workspace"),
                        help="the folder that holds .claude/ (default: /workspace)")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("backup", help="copy the files to a new dated folder")
    commands.add_parser("sizes", help="lines and characters of each file")
    commands.add_parser("lost", help="lines of a backup that are in no file now") \
        .add_argument("folder", type=Path, help="the backup's folder")
    args = parser.parse_args()
    try:
        if args.command == "backup":
            backup(args.root)
        elif args.command == "sizes":
            sizes(args.root)
        else:
            sys.exit(lost(args.root, args.folder))
    except OSError as e:
        fail(e)


if __name__ == "__main__":
    main()
