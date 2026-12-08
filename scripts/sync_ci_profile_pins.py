#!/usr/bin/env python3
"""
sync_ci_profile_pins.py - Copy action pins from .github/workflows into the CI profiles.

Dependabot's github-actions ecosystem reads `.github/workflows/` and a root
`action.yml`, nothing else, so it never updates `.agents/templates/ci/*.yml`. Every
action bump it raised therefore left the profiles behind: the python profile failed
`test_shipped_ci_workflow_is_the_python_profile`, and the other seven drifted
silently (#196, #208).

The workflows are the single source of truth for pins. For every `uses:` line in a
profile (commented-out stubs included), this script replaces the `@<sha> # vX` with
the pin the workflows carry for the same action path. It never adds or removes steps.

Problems it reports instead of fixing:

- **untracked**: a profile uses an action that no workflow pins, so Dependabot never
  proposes an update for it. Pin it in `.github/workflows/profile-actions.yml`.
- **ambiguous**: the workflows pin one action path at two different commits, so
  there is no single pin to copy. Make the workflows agree first.

Exit codes: 0 in sync (or synced); 1 drift found with `--check`, or untracked actions;
2 ambiguous pins.
"""

import argparse
import re
import sys
from pathlib import Path
from typing import Dict, List, NamedTuple, Tuple

WORKFLOWS_RELPATH = Path('.github') / 'workflows'
PROFILE_DIR_RELPATH = Path('.agents') / 'templates' / 'ci'

# A SHA-pinned `uses:` reference, commented out or not, with its optional `# vX` comment.
PINNED_USES_PATTERN = re.compile(
    r'^(?P<prefix>\s*(?:#\s*)?(?:-\s*)?uses:\s*)'
    r'(?P<action>[\w.\-]+/[\w.\-/]+)@(?P<sha>[0-9a-f]{40})'
    r'(?P<trailer>.*)$'
)
VERSION_COMMENT_PATTERN = re.compile(r'#\s*(?P<version>v\d+(?:\.\d+)*\S*)')


class Pin(NamedTuple):
    sha: str
    version: str

    def render(self) -> str:
        return f"{self.sha} # {self.version}" if self.version else self.sha


class Report(NamedTuple):
    updated: List[str]     # "profile:line: action old -> new"
    untracked: List[str]   # "profile:line: action"
    ambiguous: List[str]   # "action: pin (files), pin (files)"


def _parse(line: str):
    match = PINNED_USES_PATTERN.match(line)
    if not match:
        return None
    version = VERSION_COMMENT_PATTERN.search(match.group('trailer'))
    return match, Pin(match.group('sha'), version.group('version') if version else '')


def _yaml_files(directory: Path) -> List[Path]:
    return sorted(directory.glob('*.yml')) + sorted(directory.glob('*.yaml'))


def workflow_pins(root: Path) -> Tuple[Dict[str, Pin], List[str]]:
    """Return the pin per action path in the workflows, and any ambiguous actions."""
    seen: Dict[str, Dict[Pin, List[str]]] = {}
    for path in _yaml_files(root / WORKFLOWS_RELPATH):
        for line in path.read_text(encoding='utf-8').splitlines():
            parsed = _parse(line)
            if parsed:
                match, pin = parsed
                seen.setdefault(match.group('action'), {}).setdefault(pin, []).append(path.name)

    pins, ambiguous = {}, []
    for action, by_pin in sorted(seen.items()):
        if len(by_pin) == 1:
            pins[action] = next(iter(by_pin))
        else:
            ambiguous.append(f"{action}: " + ", ".join(
                f"{pin.render()} ({', '.join(sorted(set(files)))})" for pin, files in by_pin.items()))
    return pins, ambiguous


def sync(root: Path, write: bool) -> Report:
    pins, ambiguous = workflow_pins(root)
    updated, untracked = [], []
    if ambiguous:
        return Report(updated, untracked, ambiguous)

    for path in _yaml_files(root / PROFILE_DIR_RELPATH):
        lines = path.read_text(encoding='utf-8').splitlines(keepends=True)
        changed = False
        for index, line in enumerate(lines):
            parsed = _parse(line.rstrip('\r\n'))
            if not parsed:
                continue
            match, current = parsed
            action, where = match.group('action'), f"{path.name}:{index + 1}"
            wanted = pins.get(action)
            if wanted is None:
                untracked.append(f"{where}: {action}")
            elif wanted != current:
                updated.append(f"{where}: {action} {current.render()} -> {wanted.render()}")
                ending = line[len(line.rstrip('\r\n')):]
                lines[index] = f"{match.group('prefix')}{action}@{wanted.render()}{ending}"
                changed = True
        if changed and write:
            path.write_text(''.join(lines), encoding='utf-8')
    return Report(updated, untracked, ambiguous)


def run(root: Path, check: bool) -> int:
    if not (root / PROFILE_DIR_RELPATH).is_dir():
        print(f"No CI profiles at {PROFILE_DIR_RELPATH.as_posix()}; nothing to sync.")
        return 0

    report = sync(root, write=not check)
    if report.ambiguous:
        print("✗ The workflows pin the same action at different commits; make them agree first:")
        print("  " + "\n  ".join(report.ambiguous))
        return 2

    if report.updated:
        verb = "Out of date" if check else "Updated"
        print(f"{'✗' if check else '✓'} {verb} in the CI profiles:")
        print("  " + "\n  ".join(report.updated))
        if check:
            print("Run `python3 scripts/sync_ci_profile_pins.py` to copy the pins from "
                  f"{WORKFLOWS_RELPATH.as_posix()}.")
    if report.untracked:
        print("✗ Used by a CI profile but pinned in no workflow, so Dependabot never updates them.\n"
              f"  Pin each in {WORKFLOWS_RELPATH.as_posix()}/profile-actions.yml:")
        print("  " + "\n  ".join(report.untracked))
    if not report.updated and not report.untracked:
        print("✓ CI profile pins match .github/workflows.")

    return 1 if report.untracked or (check and report.updated) else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--check', action='store_true',
                        help="report drift and exit 1 instead of writing")
    parser.add_argument('--root', type=Path, default=Path(__file__).resolve().parent.parent,
                        help="repository root (default: this script's repository)")
    args = parser.parse_args(argv)
    return run(args.root.resolve(), args.check)


if __name__ == '__main__':
    sys.exit(main())
