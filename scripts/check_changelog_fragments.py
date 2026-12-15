#!/usr/bin/env python3
"""
check_changelog_fragments.py - Refuse a changelog fragment the release could not use

Changelog entries live in changelog.d/, one file per change, named <id>.<category>.md: the
issue number (or a short lower-case slug when there is none) and a Keep a Changelog
category in lower case. Separate files mean branches developed in parallel never edit the
same lines of CHANGELOG.md, which is where they used to conflict.

scripts/release.py gathers the fragments into the version section and deletes them, and
stops on a fragment it cannot place. This hook applies the same rule when the fragment is
committed, so a misnamed or empty one is caught on the branch that adds it, not at release
time. It reuses release.py's reader, so the two can never disagree.

Exit codes:
  0  every fragment can be used (or there are none)
  1  at least one cannot; each is named with what is wrong
"""

import argparse
import sys
from pathlib import Path
from typing import Optional, Sequence

sys.path.insert(0, str(Path(__file__).parent.resolve()))

from release import ReleaseError, read_fragments  # noqa: E402


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description='Check the changelog fragments in changelog.d/.')
    parser.add_argument('--root', default=None,
                        help='Repository root (default: the repository containing this script)')
    args = parser.parse_args(argv)
    root_dir = Path(args.root).resolve() if args.root else Path(__file__).parent.parent.resolve()

    try:
        fragments = read_fragments(root_dir)
    except ReleaseError as error:
        print(f"❌ {error}", file=sys.stderr)
        return 1

    print(f"✓ {len(fragments)} changelog fragment(s) can be used.")
    return 0


if __name__ == '__main__':
    sys.exit(main())
