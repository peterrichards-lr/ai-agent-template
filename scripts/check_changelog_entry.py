#!/usr/bin/env python3
"""
check_changelog_entry.py - Require a changelog entry on every pull request

Each change records its release-notes entry as a fragment, changelog.d/<id>.<category>.md
(see changelog.d/README.md). Without a gate, a change could merge with no entry and nobody
would notice until the release notes were written. A pull request passes when it:

  - adds or changes a fragment whose name the release can use, or
  - changes CHANGELOG.md itself (a hand-written [Unreleased] entry, or the release PR, which
    writes the version section and deletes the fragments), or
  - carries the 'no-changelog' label: a change with nothing for a reader of the release notes,
    such as a CI tweak, a typo fix or a Dependabot bump (whose entry release.py generates
    from the commit anyway).

Input is the pull request's changed files as `<status>\\t<path>` lines, the shape
`gh api repos/<owner>/<repo>/pulls/<n>/files --jq '.[] | "\\(.status)\\t\\(.filename)"'` prints.
A removed fragment does not count: deleting someone else's entry is not adding one.

Exit codes:
  0  the pull request has an entry, or the label waives it
  1  it has neither
"""

import argparse
import re
import sys
from pathlib import Path, PurePosixPath
from typing import Iterable, List, Tuple

sys.path.insert(0, str(Path(__file__).parent.resolve()))

from release import CHANGELOG_FRAGMENTS_RELPATH, CHANGELOG_RELPATH, FRAGMENT_NAME_REGEX  # noqa: E402

NO_CHANGELOG_LABEL = 'no-changelog'


def parse_changes(lines: Iterable[str]) -> List[Tuple[str, str]]:
    """`<status>\\t<path>` lines as (status, path) pairs; blank lines are skipped."""
    changes = []
    for line in lines:
        line = line.rstrip('\n')
        if not line.strip():
            continue
        status, _, path = line.partition('\t')
        changes.append((status.strip(), path.strip()))
    return changes


def is_fragment(path: str) -> bool:
    """A file the release would gather: changelog.d/<id>.<category>.md."""
    posix = PurePosixPath(path)
    return (posix.parent == PurePosixPath(CHANGELOG_FRAGMENTS_RELPATH.as_posix())
            and bool(FRAGMENT_NAME_REGEX.match(posix.name)))


def has_changelog_entry(changes: Iterable[Tuple[str, str]]) -> bool:
    for status, path in changes:
        if status == 'removed':
            continue
        if is_fragment(path) or path == CHANGELOG_RELPATH.as_posix():
            return True
    return False


def validate(changes: Iterable[Tuple[str, str]], labels: Iterable[str]) -> Tuple[bool, str]:
    if NO_CHANGELOG_LABEL in {label.strip().lower() for label in labels}:
        return True, f"Changelog entry check waived by the '{NO_CHANGELOG_LABEL}' label."
    if has_changelog_entry(changes):
        return True, "The pull request adds a changelog entry."
    return False, (
        "The pull request adds no changelog entry.\n"
        "  Add a fragment, changelog.d/<id>.<category>.md: <id> is the issue this PR closes, and\n"
        "  <category> is added, changed, deprecated, removed, fixed or security. See\n"
        "  changelog.d/README.md.\n"
        f"  If nothing here is worth a line in the release notes, add the '{NO_CHANGELOG_LABEL}'\n"
        "  label instead.")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='Require a changelog entry on a pull request.')
    parser.add_argument('--changes-file', required=True,
                        help='File of `<status>\\t<path>` lines, one per changed file')
    parser.add_argument('--labels', default='', help='Newline- or comma-separated PR labels')
    args = parser.parse_args(argv)

    with open(args.changes_file, encoding='utf-8') as handle:
        changes = parse_changes(handle)
    labels = [label for label in re.split(r'[,\n]', args.labels) if label.strip()]

    passed, message = validate(changes, labels)
    if passed:
        print(f"✓ {message}")
        return 0
    print(f"✗ {message}", file=sys.stderr)
    return 1


if __name__ == '__main__':
    sys.exit(main())
