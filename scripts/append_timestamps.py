#!/usr/bin/env python3
"""
append_timestamps.py - Markdown Documentation Timestamp Injector

Scans the repository for Markdown (.md) files and ensures each file concludes
with a standardized Last Updated / Last Reviewed footer block.
"""

import sys
import re
from pathlib import Path
from datetime import datetime

# Allow importing sibling script helpers regardless of invocation working directory
sys.path.insert(0, str(Path(__file__).parent.resolve()))
from check_docs_review import (strip_code_fences, FOOTER_REGEX, EXTRA_DOC_FILES,
                               is_changelog_fragment, is_in_nested_checkout)

IGNORE_DIRS = {
    '.git', 'node_modules', '.venv', 'venv', 'env', '.smoke_venv',
    'coverage', 'target', 'build', 'dist', 'bin', '.gemini', '.agent_scratch', '.pytest_cache'
}

FOOTER_PATTERN = FOOTER_REGEX

def should_ignore(path: Path, root_dir: Path = None) -> bool:
    for part in path.parts:
        if part in IGNORE_DIRS:
            return True
    if root_dir is not None and is_in_nested_checkout(path, root_dir):
        return True
    return is_changelog_fragment(path)

def append_timestamps(root_dir: Path = None):
    if root_dir is None:
        root_dir = Path(__file__).parent.parent.resolve()

    today_str = datetime.today().strftime('%Y-%m-%d')
    footer_text = f"\n\n<!-- markdownlint-disable MD049 -->\n---\n*Last Updated: {today_str}* | *Last Reviewed: {today_str}*\n"

    print(f"Scanning for Markdown files in {root_dir}...")

    count = 0
    updated_count = 0

    extra_files = [root_dir / f for f in EXTRA_DOC_FILES if (root_dir / f).exists()]
    for doc_path in list(root_dir.rglob('*.md')) + extra_files:
        if should_ignore(doc_path, root_dir):
            continue

        count += 1
        content = doc_path.read_text(encoding='utf-8')
        content_outside_code = strip_code_fences(content)

        if not FOOTER_REGEX.search(content_outside_code):
            print(f"Appending timestamp footer to {doc_path.relative_to(root_dir)}")
            content = content.rstrip()
            doc_path.write_text(content + footer_text, encoding='utf-8')
            updated_count += 1

    print(f"Done. Scanned {count} files. Injected footers into {updated_count} files.")

if __name__ == '__main__':
    target_dir = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else None
    append_timestamps(target_dir)
