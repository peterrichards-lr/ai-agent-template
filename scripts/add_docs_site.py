#!/usr/bin/env python3
"""
add_docs_site.py - Add the documentation site to a project bootstrapped without it

`bootstrap_template.py --clean-template` without `--docs-site` deletes the docs-site scaffold
(mkdocs.yml, the Pages workflow, requirements-docs.txt and the shared docs files), and running
bootstrap again on a finished project is not an option: it would rewrite files the project has
since made its own (the Makefile profile, AGENTS.md, the community health files). This script
does only the docs-site part (ai-agent-template#236):

  1. copies each missing scaffold file from this template checkout into the project, never
     overwriting a file that is already there;
  2. enables the site exactly as `--docs-site` does: seeds site_name/site_url/repo_url and arms
     the GitHub Pages push trigger;
  3. with --docs-profile, applies the profile and records its path mappings in the project's
     .agents/TEMPLATE_REF.md, as `--docs-profile` does.

Run it from a checkout of the template, pointing at the project:

  python3 <template>/scripts/add_docs_site.py --target ../my-project --name my-project \\
      --repo-owner my-org [--docs-profile liferay] [--dry-run]

Like bootstrap, it refuses a project whose tracked files have uncommitted changes, so git can
undo it, unless --allow-dirty is passed. It refuses a project that already has the site.

Exit codes:
  0  the site was added (or, with --dry-run, would be)
  1  refused: the project already has a site, the tree is dirty, or the source is incomplete
  2  usage error
"""

import argparse
import re
import shutil
import sys
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

sys.path.insert(0, str(Path(__file__).parent.resolve()))

from bootstrap_template import (  # noqa: E402
    DOCS_PROFILE_DIR_RELPATH,
    DOCS_PROFILES,
    DOCS_SITE_CONFIG_RELPATH,
    DOCS_SITE_SCAFFOLD_RELPATHS,
    DOCS_SITE_WORKFLOW_RELPATH,
    configure_docs_site,
    ensure_bootstrap_is_reversible,
    record_path_mappings,
)

TEMPLATE_ROOT = Path(__file__).parent.parent.resolve()
DOCS_DIR = Path('docs')
ABOUT_PAGE_RELPATH = DOCS_DIR / 'about.md'
# A nav entry's page: `- Title: path.md` or a bare `- path.md`, relative to docs/.
NAV_PAGE_REGEX = re.compile(r'^\s*-\s+(?:[^:\n]+:\s+)?([^\s:]+\.md)\s*$', re.MULTILINE)


def missing_nav_pages(target_root: Path) -> List[str]:
    """Pages mkdocs.yml's nav names that the project does not have.

    `mkdocs build --strict` fails on each one. The nav is the template's, and a project may
    have deleted or never had some of those pages; say which, rather than leave it to the
    first build.
    """
    config = (target_root / DOCS_SITE_CONFIG_RELPATH).read_text(encoding='utf-8')
    nav = config.split('\nnav:', 1)[1] if '\nnav:' in config else ''
    nav = re.split(r'^\S', nav, maxsplit=1, flags=re.MULTILINE)[0]
    return [page for page in NAV_PAGE_REGEX.findall(nav)
            if page != 'index.md' and not (target_root / DOCS_DIR / page).exists()]


def profile_replaces_about_page(source_root: Path, target_root: Path,
                                docs_profile: Optional[str]) -> bool:
    """The profile ships its own about page and the project already has one."""
    return bool(docs_profile
                and (source_root / DOCS_PROFILE_DIR_RELPATH / docs_profile / 'about.md').exists()
                and (target_root / ABOUT_PAGE_RELPATH).exists())


def scaffold_files(source_root: Path) -> List[Path]:
    """Every file of the docs-site scaffold in the template, relative to its root."""
    files: List[Path] = []
    for relpath in DOCS_SITE_SCAFFOLD_RELPATHS:
        source = source_root / relpath
        if source.is_dir():
            files.extend(sorted(path.relative_to(source_root) for path in source.rglob('*')
                                if path.is_file() and '__pycache__' not in path.parts))
        elif source.is_file():
            files.append(relpath)
        else:
            raise FileNotFoundError(relpath.as_posix())
    return files


def plan_copy(source_root: Path, target_root: Path) -> Tuple[List[Path], List[Path]]:
    """(files to copy, files the project already has and keeps)."""
    to_copy, kept = [], []
    for relpath in scaffold_files(source_root):
        (kept if (target_root / relpath).exists() else to_copy).append(relpath)
    return to_copy, kept


def add_docs_site(source_root: Path, target_root: Path, project_name: str,
                  repo_owner: Optional[str] = None, docs_profile: Optional[str] = None,
                  dry_run: bool = False, allow_dirty: bool = False) -> int:
    if target_root == source_root:
        print("❌ Error: --target is this template checkout. Point it at the project to add the "
              "site to; in the template itself, use bootstrap_template.py --docs-site.",
              file=sys.stderr)
        return 1
    if not target_root.is_dir():
        print(f"❌ Error: {target_root} is not a directory.", file=sys.stderr)
        return 1

    present = [rel.as_posix() for rel in (DOCS_SITE_CONFIG_RELPATH, DOCS_SITE_WORKFLOW_RELPATH)
               if (target_root / rel).exists()]
    if present:
        print(f"❌ Error: {target_root.name} already has a documentation site "
              f"({', '.join(present)}). This script adds one; it does not repair or update one.\n"
              "   To update the shared files, follow the drift check "
              "(scripts/check_template_drift.py --docs-site).", file=sys.stderr)
        return 1

    try:
        to_copy, kept = plan_copy(source_root, target_root)
    except FileNotFoundError as missing:
        print(f"❌ Error: {missing} is missing from the template checkout at {source_root}; "
              "run this script from a complete checkout of the template.", file=sys.stderr)
        return 1

    print(f"📚 Adding the documentation site to {target_root}")
    ensure_bootstrap_is_reversible(target_root, allow_dirty=allow_dirty, dry_run=dry_run)

    for relpath in kept:
        print(f"  ℹ️ Kept the project's own {relpath.as_posix()}")
    if profile_replaces_about_page(source_root, target_root, docs_profile):
        # The one file this script does replace: the profile defines the about page, exactly as
        # `bootstrap_template.py --docs-profile` does. Git holds the project's version.
        print(f"  ⚠️ The '{docs_profile}' profile replaces {ABOUT_PAGE_RELPATH.as_posix()} with its "
              f"own, as --docs-profile always does. Compare with `git diff "
              f"{ABOUT_PAGE_RELPATH.as_posix()}` and carry over anything of yours.")
    for relpath in to_copy:
        if dry_run:
            print(f"  [dry-run] would copy {relpath.as_posix()} from the template")
            continue
        destination = target_root / relpath
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source_root / relpath, destination)
    if not dry_run:
        print(f"  ✓ Copied {len(to_copy)} file(s) from the template")

    if dry_run:
        # The copies above were not made, so the site cannot be configured for real; say what
        # would follow rather than running it against files that are not there.
        print(f"  [dry-run] would then enable the site for '{project_name}' (site_name, "
              "site_url and repo_url; the GitHub Pages push trigger)"
              + (f" and apply the '{docs_profile}' docs profile" if docs_profile else ''))
        return 0

    mappings = configure_docs_site(target_root, project_name, docs_profile,
                                   repo_owner=repo_owner, dry_run=False)
    record_path_mappings(target_root, mappings)
    missing = missing_nav_pages(target_root)
    if missing:
        print("  ⚠️ mkdocs.yml's nav names page(s) this project does not have, which "
              "`mkdocs build --strict` refuses:\n     "
              + '\n     '.join(f"docs/{page}" for page in missing)
              + "\n     Add each page, or remove its nav entry.")
    print("  ✓ Done. Review with `git status` and `git diff`, build with `mkdocs build --strict`,\n"
          "    and record the site in .agents/TEMPLATE_REF.md if this project keeps one.")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description='Add the documentation site to a project bootstrapped without it.')
    parser.add_argument('--target', required=True, help='The project to add the site to')
    parser.add_argument('--name', required=True, help='Project name, seeded as site_name')
    parser.add_argument('--repo-owner', default=None,
                        help='GitHub org/user owning the project; seeds site_url and repo_url')
    parser.add_argument('--docs-profile', choices=DOCS_PROFILES, default=None,
                        help='Apply an opt-in family profile on top of the generic site')
    parser.add_argument('--dry-run', action='store_true', help='Print the plan; change nothing')
    parser.add_argument('--allow-dirty', action='store_true',
                        help='Run even though tracked files have uncommitted changes')
    args = parser.parse_args(argv)

    return add_docs_site(TEMPLATE_ROOT, Path(args.target).resolve(), args.name,
                         repo_owner=args.repo_owner, docs_profile=args.docs_profile,
                         dry_run=args.dry_run, allow_dirty=args.allow_dirty)


if __name__ == '__main__':
    sys.exit(main())
