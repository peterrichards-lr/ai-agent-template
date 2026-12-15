#!/usr/bin/env python3
"""
bootstrap_template.py - AI Agent Quickstart Project Initializer

Configures the template repository for a new project, setting project name,
language ecosystem profiles, initial .agent-state.md scratchpad, and documentation footers.
Fills the Makefile's language profile block in so `make test` runs the chosen stack's
command, points AGENTS.md rule 5 at that verb, checks system dependencies, installs Git
hooks, and executes pre-commit quality checks.
Fails loudly if any required subprocess execution fails, if a regex substitution
matches nothing, or if scripts/doctor.py finds a surviving placeholder at the end.
Pass --dry-run to print every planned mutation without applying any of them.

There is deliberately no -y/--non-interactive flag: nothing here prompts, and the flag
used to double as an undocumented trigger for --clean-template's deletions. See #90.
"""

import sys
import os
import re
import json
import shutil
import subprocess
import argparse
from pathlib import Path
from datetime import datetime

# Allow importing sibling script helpers regardless of invocation working directory
sys.path.insert(0, str(Path(__file__).parent.resolve()))
from check_docs_review import FOOTER_REGEX
from doctor import ADOPTER_MODE, run_doctor_and_report
from check_template_drift import (
    PATH_MAPPING_LINE_REGEX,
    PATH_MAPPING_NONE_LINE,
    TEMPLATE_REFERENCE_RELPATH,
    TEMPLATE_REFERENCE_SEED_RELPATH,
    UNKNOWN_STAMP_VALUE,
    TemplateReferenceError,
    apply_reference_stamp,
    parse_template_reference,
    resolve_local_template_stamp,
)

SUPPORTED_LANGUAGES = ['generic', 'go', 'python', 'rust', 'java', 'node', 'cpp', 'liferay']

# Semgrep registry rulesets for the optional SAST layer in
# .github/workflows/security-scan.yml. The baseline is language agnostic and ships
# with the template; configure_semgrep_rulesets() appends the pack for the selected
# stack. Browse packs at https://semgrep.dev/explore
SEMGREP_BASELINE_RULESETS = ['p/ci', 'p/secrets']
SEMGREP_LANGUAGE_RULESETS = {
    'generic': [],
    'go': ['p/golang'],
    'python': ['p/python'],
    'rust': ['p/rust'],
    'java': ['p/java'],
    'node': ['p/javascript', 'p/typescript'],
    'cpp': ['p/c'],
    'liferay': ['p/java', 'p/javascript'],
}
SECURITY_SCAN_WORKFLOW_RELPATH = Path('.github') / 'workflows' / 'security-scan.yml'

# The optional MkDocs Material documentation site (see #58). It ships dormant:
# .github/workflows/docs.yml carries no automatic trigger until --docs-site
# uncomments the push block between DOCS_SITE_OPT_IN_MARKER lines, and without
# --docs-site the whole scaffold is deleted by --clean-template. Everything a
# project without a published site would otherwise carry for nothing -- a Pages
# workflow, mkdocs-material in a requirements file -- lives in these three paths.
DOCS_SITE_WORKFLOW_RELPATH = Path('.github') / 'workflows' / 'docs.yml'
DOCS_SITE_CONFIG_RELPATH = Path('mkdocs.yml')
DOCS_SITE_REQUIREMENTS_RELPATH = Path('requirements-docs.txt')
# The shared docs files (ai-agent-template#135): byte-identical in every project with a
# site, governed by check_template_drift.py, and meaningless without one. See
# .agents/skills/docs-site-standard/SKILL.md.
DOCS_SITE_SHARED_RELPATHS = (
    Path('.agents') / 'templates' / 'docs-profiles',
    Path('overrides'),
    Path('scripts') / 'mkdocs_github_alerts.py',
    Path('scripts') / 'check_docs_rendered.py',
    Path('docs') / 'about.md',
)
DOCS_SITE_SCAFFOLD_RELPATHS = (
    DOCS_SITE_WORKFLOW_RELPATH,
    DOCS_SITE_CONFIG_RELPATH,
    DOCS_SITE_REQUIREMENTS_RELPATH,
) + DOCS_SITE_SHARED_RELPATHS
DOCS_SITE_OPT_IN_MARKER = 'OPT-IN PUSH TRIGGER'
# The supported route for adding the site after bootstrap removed its scaffold (#215).
DOCS_SITE_HOWTO_RELPATH = Path('docs') / 'how-to' / 'publish-the-documentation-site.md'

# Opt-in families on top of the generic site (`--docs-profile`). Each profile directory holds
# `palette.yml` and `site.yml`, which replace the mkdocs.yml blocks of the same name between
# DOCS PROFILE markers; an optional `about.md`, which replaces docs/about.md; and stylesheets,
# copied to docs/assets/stylesheets/ and recorded as path mappings in .agents/TEMPLATE_REF.md
# so the drift checker compares them against the canonical copy here.
DOCS_PROFILE_DIR_RELPATH = Path('.agents') / 'templates' / 'docs-profiles'
DOCS_PROFILES = ('liferay',)
DOCS_PROFILE_BLOCKS = ('palette', 'site')
DOCS_PROFILE_STYLESHEET_DIR_RELPATH = Path('docs') / 'assets' / 'stylesheets'

# Community health and editor baseline files shipped as adopter-customisable stubs.
# .editorconfig carries no placeholders but is listed here so this stays the single
# canonical inventory of these files for tests and downstream tooling.
COMMUNITY_HEALTH_FILES = [
    'CODE_OF_CONDUCT.md',
    'CHANGELOG.md',
    'SECURITY.md',
    '.editorconfig',
    '.github/CODEOWNERS',
    '.github/ISSUE_TEMPLATE/config.yml',
]

# Placeholders substituted at bootstrap time, mirroring how README/SEO metadata are seeded.
OWNER_PLACEHOLDER = '<GITHUB_OWNER_PLACEHOLDER>'
# Seeds the contact address in both CODE_OF_CONDUCT.md and SECURITY.md. One required
# --conduct-email covers both because a newly bootstrapped project has one maintainer
# inbox; an adopter who later separates the two roles edits SECURITY.md directly.
CONDUCT_EMAIL_PLACEHOLDER = '<CONDUCT_EMAIL_PLACEHOLDER>'
# Substituted out of .agents/templates/template-ref.md by ensure_template_reference().
# The upstream URL recorded in that seed contains the string 'ai-agent-template', so the
# project name is applied through this token rather than the blanket rename used elsewhere.
PROJECT_NAME_PLACEHOLDER = '<PROJECT_NAME_PLACEHOLDER>'
# Tracked seed for the gitignored .agent-state.md scratchpad, and the placeholder
# project name substituted out of it (and out of AGENTS.md) during bootstrap.
AGENT_STATE_SEED_RELPATH = Path('.agents') / 'templates' / 'agent-state.md'
TEMPLATE_PROJECT_NAME = 'ai-agent-template'

# Python-only scaffolding the template ships for its own benefit. --clean-template
# removes the self-test suite unconditionally (it tests the bootstrapper that has
# just finished running) and the Python source/dependency scaffolding for every
# language except Python. See #55.
TEMPLATE_SELF_TEST_RELPATH = Path('tests')
# Runs tests/test_docs_*.py with requirements-docs.txt installed, so it goes with tests/.
TEMPLATE_SELF_TEST_WORKFLOW_RELPATH = Path('.github') / 'workflows' / 'docs-site-tests.yml'
PYTHON_PACKAGE_MARKER_RELPATH = Path('src') / '__init__.py'
PYTHON_REQUIREMENTS_RELPATH = Path('requirements-python.txt')

# The template's own release history accumulates in CHANGELOG.md, so --clean-template
# resets it rather than handing it over. This is not cosmetic: scripts/release.py reads
# this file to draft notes and --extract-notes publishes a section verbatim, so an
# inherited version section collides with the adopter's first release. See #105.
CHANGELOG_RELPATH = Path('CHANGELOG.md')
# Pending changelog fragments are the template's unreleased history too, so --clean-template
# drops them with the changelog; the directory's README.md stays to explain the convention.
CHANGELOG_FRAGMENTS_RELPATH = Path('changelog.d')
CHANGELOG_FRAGMENTS_KEEP = frozenset({'README.md', '.gitkeep'})

# The pre-commit hook that runs the placeholder verification. The template checks
# itself in template mode; the adopter's repository is checked strictly.
PRE_COMMIT_CONFIG_RELPATH = Path('.pre-commit-config.yaml')
DOCTOR_TEMPLATE_MODE_ENTRY = 'scripts/doctor.py --mode template'
DOCTOR_ADOPTER_MODE_ENTRY = 'scripts/doctor.py'

# The task runner (#46). Every stack answers to the same eight verbs -- setup, lint,
# test, docs, check, verify, push, help -- and only the block between these markers varies by
# language. Everything else in the Makefile is language agnostic and is never rewritten.
MAKEFILE_RELPATH = Path('Makefile')
MAKEFILE_PROFILE_BEGIN_MARKER = '# >>> BOOTSTRAP LANGUAGE PROFILE >>>'
MAKEFILE_PROFILE_END_MARKER = '# <<< BOOTSTRAP LANGUAGE PROFILE <<<'

# Per-language CI workflow profiles (#42). Before these existed, `--lang go` left behind
# a workflow that installed Python and ran this template's own pytest suite, so a Go
# repository had CI that never compiled a line of Go -- and reported green while doing it.
# configure_ci_workflow() installs the profile matching --lang over ci.yml.
#
# The library lives beside the other tracked bootstrap seeds in .agents/templates/ rather
# than in .github/workflows/, because anything in the workflows directory is a workflow
# GitHub will try to run. Dependabot's github-actions ecosystem only scans
# .github/workflows, so the library never gets a Dependabot bump of its own: the
# workflows are the source of truth for pins, scripts/sync_ci_profile_pins.py copies
# them into the library, and PROFILE_ACTIONS_WORKFLOW_RELPATH pins the actions only
# the profiles use so that Dependabot watches them too (#208).
CI_PROFILE_DIR_RELPATH = Path('.agents') / 'templates' / 'ci'
CI_WORKFLOW_RELPATH = Path('.github') / 'workflows' / 'ci.yml'
PROFILE_ACTIONS_WORKFLOW_RELPATH = Path('.github') / 'workflows' / 'profile-actions.yml'
# Copies Dependabot's action bumps into the profiles on its own pull requests (#237).
PROFILE_PINS_SYNC_WORKFLOW_RELPATH = Path('.github') / 'workflows' / 'profile-pins-sync.yml'
# Workflows that exist only for the profile library, so they go with it.
PROFILE_ONLY_WORKFLOW_RELPATHS = (PROFILE_ACTIONS_WORKFLOW_RELPATH, PROFILE_PINS_SYNC_WORKFLOW_RELPATH)

# The two check-run contexts every profile reports. Both are required status checks in
# .github/rulesets/protect-main-branch.json, and neither may be renamed without editing
# that file too: a ruleset context matching no job name never reports, and the pull
# request then waits for it forever.
#
# BUILD_AND_TEST_JOB_NAME is declared by two jobs on purpose -- the real one and its
# skip twin -- so exactly one of them reports it on any given run. An adopter whose
# project cannot build yet removes that one context before importing the ruleset; see
# docs/BRANCH_PROTECTION.md for the trade-off.
QUALITY_GATE_JOB_NAME = 'Code & Documentation Quality Verification'
BUILD_AND_TEST_JOB_NAME = 'Build & Test'

# AGENTS.md rule 5 names the command that gates "work complete". It is the task runner
# verb for every stack now: the ecosystem's actual command lives in the Makefile block
# below and is stated exactly once, rather than restated in the agent rules, in
# CONTRIBUTING.md and in docs/TEMPLATE_GUIDE.md where the three copies drift apart.
PRIMARY_TEST_COMMAND = '`make test`'

# Never a bare `go test`/`go test ./...`: it compiles an unsigned test binary into the
# OS default temp directory and executes it, which trips behavior-based endpoint
# security for any package opening a real network listener. GOTMPDIR -- not -o --
# decides where that binary first appears on disk, which is why it is exported here
# with := and asserted by edr-guard before anything is built.
GO_MAKEFILE_PROFILE = """# --- go -----------------------------------------------------------------------
# EDR-safe test execution directory. /private/tmp on macOS because that is the literal
# path an allowlist matches on (/tmp is a symlink to the same directory, but the two are
# not interchangeable to a matcher), /tmp elsewhere, %TEMP% on Windows.
ifeq ($(OS),Windows_NT)
TEST_DIR ?= $(subst \\,/,$(TEMP))
else
TEST_DIR ?= $(shell [ -d /private/tmp ] && echo /private/tmp || echo /tmp)
endif

# := rather than ?=, deliberately, and this is the whole point of the recipes below.
#
# The Go toolchain links every executable inside GOTMPDIR and only then moves it to the
# -o path, so GOTMPDIR -- not -o -- decides where an unsigned binary first appears on
# disk, which is what an EDR allowlist keys on. With ?=, any inherited GOTMPDIR (a shell
# profile, direnv, an IDE terminal) silently wins and the build leaves the allowlist
# while reporting nothing. TEST_DIR stays overridable on purpose; GOTMPDIR follows it.
export GOTMPDIR := $(TEST_DIR)

TEST_BINARY := $(TEST_DIR)/$(notdir $(CURDIR)).test$(shell go env GOEXE)
GO_PKG ?= ./...
GO_TEST_FLAGS ?=
# Flags that must be set when the binary is built -- notably -race -- belong here:
#   make test GO_TEST_BUILD_FLAGS=-race
GO_TEST_BUILD_FLAGS ?=

.PHONY: setup-lang lint-lang test-lang edr-guard

setup-lang:
\tgo mod download

lint-lang:
\tgo vet $(GO_PKG)

# Asserts that the toolchain will really link inside the allowlisted directory rather
# than assuming it. The macOS default is resolved by an existence test, so a missing
# /private/tmp would otherwise fall through to /tmp and compile outside the allowlist
# while reporting success -- "looks configured, is not working".
edr-guard:
\t@mkdir -p $(TEST_DIR)
\t@if [ "$$(go env GOTMPDIR)" != "$(TEST_DIR)" ]; then \\
\t\techo "EDR GUARD FAILED: go will link in [$$(go env GOTMPDIR)], not [$(TEST_DIR)]."; \\
\t\techo "Every executable is written inside that directory before it is moved to -o,"; \\
\t\techo "so building now would drop an unsigned binary outside the EDR allowlist."; \\
\t\texit 1; \\
\tfi

# Builds each package's test binary into TEST_DIR and runs it directly. A package with
# no _test.go never reaches `go test -c`, so its compile errors would be invisible --
# hence the explicit build of every package first.
test-lang: edr-guard
\tgo build $(GO_PKG)
\t@for pkg in $$(go list -f '{{if .TestGoFiles}}{{.ImportPath}}{{end}}' $(GO_PKG)); do \\
\t\trm -f $(TEST_BINARY); \\
\t\tgo test -c $(GO_TEST_BUILD_FLAGS) -o $(TEST_BINARY) $$pkg || exit 1; \\
\t\tif [ ! -f $(TEST_BINARY) ]; then \\
\t\t\techo "FAILED: $$pkg has test files but no binary was produced at $(TEST_BINARY)."; \\
\t\t\texit 1; \\
\t\tfi; \\
\t\t(cd "$$(go list -f '{{.Dir}}' $$pkg)" && $(TEST_BINARY) $(GO_TEST_FLAGS)) || exit 1; \\
\tdone
\t@rm -f $(TEST_BINARY)
"""

PYTHON_MAKEFILE_PROFILE = """# --- python -------------------------------------------------------------------
PYTEST ?= $(PYTHON) -m pytest
PYTEST_ARGS ?= -v --tb=short

.PHONY: setup-lang lint-lang test-lang

setup-lang:
\t@if [ -f requirements-python.txt ]; then $(PYTHON) -m pip install -r requirements-python.txt; fi

lint-lang:
\t@echo "No extra Python linters configured. Add ruff / mypy to .pre-commit-config.yaml."

test-lang:
\t$(PYTEST) $(PYTEST_ARGS)
"""

RUST_MAKEFILE_PROFILE = """# --- rust ---------------------------------------------------------------------
CARGO ?= cargo

.PHONY: setup-lang lint-lang test-lang

setup-lang:
\t$(CARGO) fetch

lint-lang:
\t$(CARGO) fmt --check
\t$(CARGO) clippy -- -D warnings

test-lang:
\t$(CARGO) test --quiet
"""

JAVA_MAKEFILE_PROFILE = """# --- java ---------------------------------------------------------------------
MAVEN ?= mvn

.PHONY: setup-lang lint-lang test-lang

setup-lang:
\t$(MAVEN) -B dependency:go-offline

lint-lang:
\t@echo "No extra Java linters configured. Add checkstyle or SpotBugs to .pre-commit-config.yaml."

test-lang:
\t$(MAVEN) test -B
"""

NODE_MAKEFILE_PROFILE = """# --- node ---------------------------------------------------------------------
NPM ?= npm

.PHONY: setup-lang lint-lang test-lang

setup-lang:
\t$(NPM) ci

lint-lang:
\t$(NPM) run lint --if-present

test-lang:
\t$(NPM) test -- --ci
"""

CPP_MAKEFILE_PROFILE = """# --- cpp ----------------------------------------------------------------------
CMAKE_BUILD_DIR ?= build

.PHONY: setup-lang lint-lang test-lang

setup-lang:
\tcmake -S . -B $(CMAKE_BUILD_DIR)

lint-lang:
\t@echo "No extra C++ linters configured. Add clang-format / clang-tidy to .pre-commit-config.yaml."

test-lang:
\tctest --test-dir $(CMAKE_BUILD_DIR) --output-on-failure
"""

LIFERAY_MAKEFILE_PROFILE = """# --- liferay ------------------------------------------------------------------
GRADLEW ?= ./gradlew

.PHONY: setup-lang lint-lang test-lang

setup-lang:
\t$(GRADLEW) --no-daemon dependencies

lint-lang:
\t@echo "No extra Liferay linters configured. Add eslint / checkstyle to .pre-commit-config.yaml."

test-lang:
\t$(GRADLEW) test --no-daemon
"""

# `make test` exits non-zero rather than doing nothing. A generic profile that exited 0
# would report a green test run on a project that has never run a test, which is the
# exact "declared complete on no evidence" failure unit-testing/SKILL.md rule 3 exists
# to stop. Fill the block in, or re-run bootstrap with a real --lang.
GENERIC_MAKEFILE_PROFILE = """# --- generic ------------------------------------------------------------------
.PHONY: setup-lang lint-lang test-lang

setup-lang:
\t@echo "No language profile configured. Edit the Makefile block, or re-run bootstrap with --lang <stack>."

lint-lang:
\t@echo "No language linters configured for --lang generic."

test-lang:
\t@echo "ERROR: no test command is configured for --lang generic."
\t@echo "Fill in the language profile block in the Makefile, or re-run bootstrap with --lang <stack>."
\t@exit 1
"""

MAKEFILE_LANGUAGE_PROFILES = {
    'generic': GENERIC_MAKEFILE_PROFILE,
    'go': GO_MAKEFILE_PROFILE,
    'python': PYTHON_MAKEFILE_PROFILE,
    'rust': RUST_MAKEFILE_PROFILE,
    'java': JAVA_MAKEFILE_PROFILE,
    'node': NODE_MAKEFILE_PROFILE,
    'cpp': CPP_MAKEFILE_PROFILE,
    'liferay': LIFERAY_MAKEFILE_PROFILE,
}

# `make test` is the sanctioned Go test path now, so the deny no longer has to leave a
# hole for `go test -c`. Deny beats allow and "`go test*` except -c" is inexpressible in
# the permission patterns, which is why the narrow pair this replaces could not cover
# `go test -v ./...`, `go test -race ./...` or `go test ./pkg/...`. See #2 and #46.
GO_TEST_DENY_PATTERNS = ['Bash(go test*)']

def announce_planned_write(rel_path, summary: str):
    """Print the mutation a dry run would have made instead of making it."""
    print(f"  [dry-run] would update {rel_path}: {summary}")

def check_system_dependencies(strict: bool = False):
    """Verify presence of essential tools: python >= 3.11, git, gh, pre-commit."""
    print("🔍 Checking system dependencies...")

    py_version = sys.version_info
    if py_version < (3, 11):
        print(f"❌ Error: Python 3.11+ is required. Found Python {py_version.major}.{py_version.minor}", file=sys.stderr)
        sys.exit(1)
    print(f"  ✓ Python {py_version.major}.{py_version.minor}.{py_version.micro}")

    git_bin = shutil.which('git')
    if not git_bin:
        print("❌ Error: Git is not installed or not in PATH.", file=sys.stderr)
        sys.exit(1)
    print(f"  ✓ Git found: {git_bin}")

    gh_bin = shutil.which('gh')
    if gh_bin:
        print(f"  ✓ GitHub CLI (gh) found: {gh_bin}")
    else:
        print("  ⚠️ Warning: GitHub CLI (gh) not found. Issue sync features require gh CLI.")

    precommit_bin = shutil.which('pre-commit')
    if precommit_bin:
        print(f"  ✓ pre-commit found: {precommit_bin}")
    else:
        print("  ⚠️ Warning: pre-commit tool not found in PATH.")
        print("     To install: pip install -r requirements-dev.txt")
        if strict:
            print("❌ Error: pre-commit is required in strict mode.", file=sys.stderr)
            sys.exit(1)

def uncommitted_tracked_changes(root_dir: Path):
    """Tracked paths with uncommitted changes, or None when root_dir is not a git work tree.

    None means "git cannot vouch for this tree", which is not the same as "clean": the
    caller must treat the two differently.
    """
    inside = subprocess.run(['git', '-C', str(root_dir), 'rev-parse', '--is-inside-work-tree'],
                            capture_output=True, text=True, check=False)
    if inside.returncode != 0 or inside.stdout.strip() != 'true':
        return None
    status = subprocess.run(
        ['git', '-C', str(root_dir), 'status', '--porcelain', '--untracked-files=no'],
        capture_output=True, text=True, check=True)
    return [line[3:] for line in status.stdout.splitlines() if line.strip()]


def ensure_bootstrap_is_reversible(root_dir: Path, allow_dirty: bool = False, dry_run: bool = False):
    """Make git the backup for every file bootstrap rewrites or deletes.

    Bootstrap overwrites and removes tracked files (the Makefile profile, ci.yml, the
    README and CHANGELOG under --clean-template). On a committed tree all of that is one
    `git restore .` away from undone; on a tree with uncommitted edits those edits would
    be lost for good. So a dirty tree is refused unless --allow-dirty says the loss is
    accepted, and a tree git cannot see at all is warned about rather than assumed clean.
    """
    changed = uncommitted_tracked_changes(root_dir)
    if changed is None:
        print("  ⚠️ Warning: not a git work tree, so bootstrap's changes cannot be undone with git.\n"
              "     To make them reversible first: git init && git add -A && git commit -m 'Template'")
        return
    if not changed:
        print("  ✓ Working tree is committed; undo bootstrap with `git restore .`"
              " (then `git status` lists any files it created)")
        return
    listing = '\n'.join(f"       {path}" for path in changed[:10])
    more = f"\n       ... and {len(changed) - 10} more" if len(changed) > 10 else ''
    if dry_run or allow_dirty:
        print(f"  ⚠️ Warning: {len(changed)} tracked file(s) have uncommitted changes that a real run "
              f"could overwrite:\n{listing}{more}")
        return
    print(f"❌ Error: {len(changed)} tracked file(s) have uncommitted changes:\n{listing}{more}\n"
          "   Bootstrap rewrites and deletes tracked files, and git is its backup. Commit or stash\n"
          "   first, or pass --allow-dirty to accept that these edits may be overwritten.",
          file=sys.stderr)
    sys.exit(1)


def configure_task_runner(root_dir: Path, language: str, dry_run: bool = False) -> bool:
    """Rewrite the Makefile's language profile block for the selected stack.

    Only the marked block is replaced; the setup/lint/test/docs/verify/push/help
    vocabulary around it is language agnostic and must survive untouched.

    Aborts when the Makefile is present but the markers are not. AGENTS.md rule 5 now
    names `make test` as the command that gates "work complete", so a Makefile carrying
    another stack's recipes is exactly as bad as a live placeholder -- and unlike a
    missing Makefile it looks correct. A missing Makefile is only a warning: adopters
    are free to delete a file the bootstrapper does not depend on.
    """
    makefile_path = root_dir / MAKEFILE_RELPATH

    if not makefile_path.exists():
        print(
            f"  ⚠️ Warning: {MAKEFILE_RELPATH.as_posix()} not found, so `make test` -- the command\n"
            "     AGENTS.md rule 5 names -- will not exist. Restore it from the template.",
            file=sys.stderr
        )
        return False

    profile = MAKEFILE_LANGUAGE_PROFILES[language]
    content = makefile_path.read_text(encoding='utf-8')
    begin = content.find(MAKEFILE_PROFILE_BEGIN_MARKER)
    end = content.find(MAKEFILE_PROFILE_END_MARKER)

    if begin == -1 or end == -1 or end < begin:
        print(
            f"❌ Error: Could not locate the language profile markers in {MAKEFILE_RELPATH.as_posix()}.\n"
            f"   Expected {MAKEFILE_PROFILE_BEGIN_MARKER!r} and {MAKEFILE_PROFILE_END_MARKER!r}.\n"
            "   Without them bootstrap cannot fit the Makefile to --lang, and `make test` would run\n"
            "   another ecosystem's command while looking correct. Restore the markers, then re-run.",
            file=sys.stderr
        )
        sys.exit(1)

    rewritten = (
        content[:begin]
        + MAKEFILE_PROFILE_BEGIN_MARKER + '\n'
        + profile.strip('\n') + '\n'
        + content[end:]
    )

    if dry_run:
        announce_planned_write(MAKEFILE_RELPATH.as_posix(), f"install the {language} task runner profile")
        return True

    makefile_path.write_text(rewritten, encoding='utf-8')
    print(f"  ✓ Installed the {language} task runner profile in {MAKEFILE_RELPATH.as_posix()}")
    return True

def configure_ci_workflow(root_dir: Path, language: str, dry_run: bool = False) -> bool:
    """Install the CI workflow profile for the selected stack over ci.yml.

    Aborts when the library is present but the selected language's profile is not.
    Skipping would leave the previous stack's workflow in place, and a workflow that
    installs Python and runs pytest in a Go repository is worse than no CI at all: it
    reports a green required status check having compiled and tested nothing, so the
    failure is invisible precisely where CI is supposed to be the evidence.

    A missing library is only a warning. That is the state of an already-bootstrapped
    project whose --clean-template run removed it, and re-running bootstrap there must
    not clobber a ci.yml the adopter has since made their own.

    Returns True when the profile was (or, in a dry run, would be) installed.
    """
    profile_dir = root_dir / CI_PROFILE_DIR_RELPATH

    if not profile_dir.is_dir():
        print(
            f"  ⚠️ Skipping CI workflow selection: {CI_PROFILE_DIR_RELPATH.as_posix()} not found.\n"
            f"     {CI_WORKFLOW_RELPATH.as_posix()} is left as it is. This is expected in a project\n"
            "     that has already been bootstrapped with --clean-template."
        )
        return False

    profile_path = profile_dir / f'{language}.yml'
    if not profile_path.is_file():
        print(
            f"❌ Error: No CI workflow profile for --lang {language} at {profile_path.relative_to(root_dir).as_posix()}.\n"
            f"   Bootstrap will not leave another stack's workflow in {CI_WORKFLOW_RELPATH.as_posix()}: it would\n"
            "   report a green required status check while building and testing nothing.\n"
            f"   Add the profile (see the others in {CI_PROFILE_DIR_RELPATH.as_posix()}), then re-run bootstrap.",
            file=sys.stderr
        )
        sys.exit(1)

    if dry_run:
        announce_planned_write(
            CI_WORKFLOW_RELPATH.as_posix(), f"install the {language} CI workflow profile")
        return True

    workflow_path = root_dir / CI_WORKFLOW_RELPATH
    workflow_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(profile_path, workflow_path)
    print(f"  ✓ Installed the {language} CI workflow profile in {CI_WORKFLOW_RELPATH.as_posix()}")
    return True


def clean_ci_profile_library(root_dir: Path, dry_run: bool = False) -> list:
    """Remove the CI profile library once the selected profile has been installed.

    The other profiles are template scaffolding by the same argument that removes the
    self-test suite in #55: they describe stacks this project is not written in. The
    installed .github/workflows/ci.yml is untouched -- it is the project's workflow now.

    The workflows that exist only for the library go with them: profile-actions, so
    Dependabot updates the library's pins (#208) -- left behind it would raise Dependabot
    pull requests for setup actions this project never runs -- and profile-pins-sync, which
    copies those bumps into a library that is no longer there (#237).

    Returns the sorted relative POSIX paths that were (or would be) removed.
    """
    removed = []
    profile_dir = root_dir / CI_PROFILE_DIR_RELPATH
    if profile_dir.exists():
        if dry_run:
            announce_planned_write(
                CI_PROFILE_DIR_RELPATH.as_posix(), "remove the unused CI workflow profiles")
        else:
            shutil.rmtree(profile_dir)
            print(f"  ✓ Removed the unused CI workflow profiles ({CI_PROFILE_DIR_RELPATH.as_posix()})")
        removed.append(CI_PROFILE_DIR_RELPATH.as_posix())

    for relpath in PROFILE_ONLY_WORKFLOW_RELPATHS:
        workflow = root_dir / relpath
        if not workflow.exists():
            continue
        if dry_run:
            announce_planned_write(relpath.as_posix(), "remove a workflow only the CI profiles use")
        else:
            workflow.unlink()
            print(f"  ✓ Removed a workflow only the CI profiles use ({relpath.as_posix()})")
        removed.append(relpath.as_posix())

    return sorted(removed)


def configure_language_profile(root_dir: Path, language: str, dry_run: bool = False):
    """Point AGENTS.md at the task runner and fit the Makefile to the selected stack.

    Aborts when the AGENTS.md target line cannot be located: leaving
    <TEST_COMMAND_PLACEHOLDER> live hands every agent a placeholder where the command
    that gates "work complete" should be, and a warning on stderr is not loud enough
    for that.
    """
    print(f"🛠️ Configuring language profile for: {language}...")

    agents_path = root_dir / 'AGENTS.md'
    if not agents_path.exists():
        print("❌ Error: AGENTS.md not found; cannot set the primary unit testing command.", file=sys.stderr)
        sys.exit(1)

    content = agents_path.read_text(encoding='utf-8')
    target_line = f"Primary Unit Testing Command: {PRIMARY_TEST_COMMAND}"

    content, n = re.subn(r'Primary Unit Testing Command:\s*`?[^`\n]+`?', target_line, content)
    if n == 0:
        print(
            "❌ Error: Could not locate the 'Primary Unit Testing Command:' line in AGENTS.md.\n"
            "   Bootstrap cannot leave <TEST_COMMAND_PLACEHOLDER> live: unit-testing/SKILL.md makes\n"
            "   running that command the gate on declaring work complete. Restore the line from the\n"
            "   template's AGENTS.md, then re-run bootstrap.",
            file=sys.stderr
        )
        sys.exit(1)

    if dry_run:
        announce_planned_write('AGENTS.md', f"primary test command -> {PRIMARY_TEST_COMMAND}")
    else:
        agents_path.write_text(content, encoding='utf-8')
        print(f"  ✓ Mutated AGENTS.md with primary test command: {PRIMARY_TEST_COMMAND}")

    configure_task_runner(root_dir, language, dry_run=dry_run)
    # Unconditional, not gated on --clean-template. `--lang go` promises a Go project;
    # a Go project whose CI runs pytest is the defect this exists to remove, and it is
    # exactly as wrong in a repository that kept the template meta docs.
    configure_ci_workflow(root_dir, language, dry_run=dry_run)

def configure_semgrep_rulesets(root_dir: Path, language: str, dry_run: bool = False) -> bool:
    """Select the Semgrep registry rulesets for the chosen stack in security-scan.yml.

    Rewrites the single SEMGREP_RULESETS env line so the optional SAST workflow scans
    with the language pack that matches the project instead of the generic baseline.
    Returns False (without failing the bootstrap) when the optional security layer has
    been deleted or the knob cannot be found, since neither is fatal to a new project.
    """
    workflow_path = root_dir / SECURITY_SCAN_WORKFLOW_RELPATH

    if not workflow_path.exists():
        print(f"  ⚠️ Skipping Semgrep ruleset selection: {SECURITY_SCAN_WORKFLOW_RELPATH} not found.")
        return False

    rulesets = SEMGREP_BASELINE_RULESETS + SEMGREP_LANGUAGE_RULESETS.get(language, [])
    replacement = f'SEMGREP_RULESETS: "{" ".join(rulesets)}"'

    content = workflow_path.read_text(encoding='utf-8')
    content, n = re.subn(r'SEMGREP_RULESETS:\s*"[^"]*"', replacement, content)
    if n == 0:
        print(f"  ⚠️ Warning: Could not locate the SEMGREP_RULESETS knob in {SECURITY_SCAN_WORKFLOW_RELPATH}.", file=sys.stderr)
        return False

    if dry_run:
        announce_planned_write(SECURITY_SCAN_WORKFLOW_RELPATH.as_posix(), replacement)
        return True

    workflow_path.write_text(content, encoding='utf-8')
    print(f"  ✓ Selected Semgrep rulesets for {language}: {' '.join(rulesets)}")
    return True

def uncomment_marked_block(content: str, marker: str) -> tuple:
    """Uncomment the lines between the two `marker` lines, dropping the markers.

    The template ships opt-in YAML commented out rather than absent so a reader can
    see exactly what enabling it does, and so `actionlint` and `check-yaml` still
    parse the file. Returns (content, number of lines uncommented); a zero count
    means the marked block was not found.
    """
    lines = content.splitlines(keepends=True)
    bounds = [index for index, line in enumerate(lines) if marker in line]
    if len(bounds) != 2:
        return content, 0

    start, end = bounds
    body = [re.sub(r'^(\s*)#[ ]?', r'\1', line) for line in lines[start + 1:end]]
    return ''.join(lines[:start] + body + lines[end + 1:]), len(body)


def enable_docs_site(root_dir: Path, project_name: str, repo_owner: str = None,
                     dry_run: bool = False) -> bool:
    """Activate the opt-in MkDocs site: seed mkdocs.yml and arm the Pages workflow.

    Aborts when a shipped file is present but its knob has gone missing. The adopter
    asked for a documentation site by name; silently handing them a workflow that
    never fires would be a worse outcome than a failed bootstrap.
    """
    print("📚 Enabling the optional documentation site...")

    workflow_path = root_dir / DOCS_SITE_WORKFLOW_RELPATH
    config_path = root_dir / DOCS_SITE_CONFIG_RELPATH

    missing = [rel.as_posix() for rel in (DOCS_SITE_WORKFLOW_RELPATH, DOCS_SITE_CONFIG_RELPATH)
               if not (root_dir / rel).exists()]
    if missing:
        # Usually a project bootstrapped earlier with --clean-template and no --docs-site,
        # which deleted the scaffold. Name the supported way back rather than just stopping.
        print(f"  ⚠️ Skipping --docs-site: {', '.join(missing)} not found. To add the site to a "
              f"project that was bootstrapped without it, run scripts/add_docs_site.py from a "
              f"template checkout, as {DOCS_SITE_HOWTO_RELPATH.as_posix()} describes.",
              file=sys.stderr)
        return False

    workflow, uncommented = uncomment_marked_block(
        workflow_path.read_text(encoding='utf-8'), DOCS_SITE_OPT_IN_MARKER)
    if uncommented == 0:
        print(f"❌ Error: Could not find the '{DOCS_SITE_OPT_IN_MARKER}' block in "
              f"{DOCS_SITE_WORKFLOW_RELPATH.as_posix()}; the site would never deploy.",
              file=sys.stderr)
        sys.exit(1)

    config = config_path.read_text(encoding='utf-8')
    config, named = re.subn(r'^site_name:.*$', lambda _: f'site_name: {project_name}',
                            config, count=1, flags=re.MULTILINE)
    if named == 0:
        print(f"❌ Error: Could not find the site_name knob in "
              f"{DOCS_SITE_CONFIG_RELPATH.as_posix()}.", file=sys.stderr)
        sys.exit(1)

    # site_url/repo_url ship commented out: a canonical URL pointing at the template's
    # own Pages site is worse than no canonical URL at all. Seed them only when the
    # owner is known.
    if repo_owner:
        pages_url = f'https://{repo_owner}.github.io/{project_name}/'
        repo_url = f'https://github.com/{repo_owner}/{project_name}'
        config, _ = re.subn(r'^#\s*site_url:.*$', lambda _: f'site_url: {pages_url}',
                            config, count=1, flags=re.MULTILINE)
        config, _ = re.subn(r'^#\s*repo_url:.*$', lambda _: f'repo_url: {repo_url}',
                            config, count=1, flags=re.MULTILINE)

    if dry_run:
        announce_planned_write(DOCS_SITE_WORKFLOW_RELPATH.as_posix(),
                               "activate the GitHub Pages push trigger")
        announce_planned_write(DOCS_SITE_CONFIG_RELPATH.as_posix(),
                               f"seed site_name/site_url/repo_url for '{project_name}'")
        return True

    workflow_path.write_text(workflow, encoding='utf-8')
    config_path.write_text(config, encoding='utf-8')
    print(f"  ✓ Armed the GitHub Pages push trigger in {DOCS_SITE_WORKFLOW_RELPATH.as_posix()}")
    print(f"  ✓ Seeded {DOCS_SITE_CONFIG_RELPATH.as_posix()} for '{project_name}'")
    print("  ℹ️ Set Settings > Pages > Source to 'GitHub Actions' before the first deploy.")
    return True


def configure_docs_site(root_dir: Path, project_name: str, docs_profile: str = None,
                        repo_owner: str = None, dry_run: bool = False) -> list:
    """Enable the docs site and, when asked, apply a profile on top; return the path mappings.

    A profile is applied to the site's mkdocs.yml, so when the site is skipped (its files are
    gone) the profile is skipped with it, with a warning, instead of crashing on the missing
    file (#215).
    """
    if not enable_docs_site(root_dir, project_name, repo_owner=repo_owner, dry_run=dry_run):
        if docs_profile:
            print(f"  ⚠️ Skipping --docs-profile {docs_profile}: it applies to the documentation "
                  f"site, which was skipped.", file=sys.stderr)
        return []
    if not docs_profile:
        return []
    return apply_docs_profile(root_dir, docs_profile, project_name, repo_owner=repo_owner,
                              dry_run=dry_run)


def replace_marked_yaml_block(content: str, name: str, body: str):
    """Replace the lines between `# >>> DOCS PROFILE: <name>` and `# <<< DOCS PROFILE: <name>`.

    The markers stay, so the block can be found again. Returns (content, replaced).
    """
    pattern = re.compile(
        r'(^[ \t]*# >>> DOCS PROFILE: ' + re.escape(name) + r'\b[^\n]*\n)(.*?)'
        r'(^[ \t]*# <<< DOCS PROFILE: ' + re.escape(name) + r'\b)',
        re.MULTILINE | re.DOTALL)
    if not body.endswith('\n'):
        body += '\n'
    return pattern.subn(lambda m: m.group(1) + body + m.group(3), content, count=1)


def apply_docs_profile(root_dir: Path, profile: str, project_name: str, repo_owner: str = None,
                       dry_run: bool = False) -> list:
    """Apply an opt-in docs profile on top of the generic site; return the path mappings.

    Aborts, like enable_docs_site, when a shipped piece is missing: the adopter asked for the
    profile by name, and half of one -- the palette without its stylesheet -- is a site that
    builds and looks wrong.
    """
    print(f"🎨 Applying the '{profile}' docs profile...")
    profile_dir = root_dir / DOCS_PROFILE_DIR_RELPATH / profile
    config_path = root_dir / DOCS_SITE_CONFIG_RELPATH

    def substitute(text: str) -> str:
        text = text.replace(PROJECT_NAME_PLACEHOLDER, project_name)
        return text.replace(OWNER_PLACEHOLDER, repo_owner) if repo_owner else text

    config = config_path.read_text(encoding='utf-8')
    for block in DOCS_PROFILE_BLOCKS:
        fragment = profile_dir / f'{block}.yml'
        if not fragment.exists():
            print(f"❌ Error: {fragment.relative_to(root_dir).as_posix()} not found.", file=sys.stderr)
            sys.exit(1)
        config, replaced = replace_marked_yaml_block(
            config, block, substitute(fragment.read_text(encoding='utf-8')))
        if replaced == 0:
            print(f"❌ Error: Could not find the 'DOCS PROFILE: {block}' block in "
                  f"{DOCS_SITE_CONFIG_RELPATH.as_posix()}.", file=sys.stderr)
            sys.exit(1)

    mappings = []
    copies = []
    for stylesheet in sorted(profile_dir.glob('*.css')):
        local = DOCS_PROFILE_STYLESHEET_DIR_RELPATH / stylesheet.name
        upstream = stylesheet.relative_to(root_dir).as_posix()
        copies.append((stylesheet, root_dir / local, None))
        mappings.append((local.as_posix(), upstream))
    about = profile_dir / 'about.md'
    if about.exists():
        copies.append((about, root_dir / 'docs' / 'about.md', substitute))

    if dry_run:
        announce_planned_write(DOCS_SITE_CONFIG_RELPATH.as_posix(),
                               f"replace the DOCS PROFILE blocks with the '{profile}' profile")
        for source, target, _ in copies:
            announce_planned_write(target.relative_to(root_dir).as_posix(),
                                   f"copy from {source.relative_to(root_dir).as_posix()}")
        return mappings

    config_path.write_text(config, encoding='utf-8')
    print(f"  ✓ Applied the '{profile}' palette and site blocks to {DOCS_SITE_CONFIG_RELPATH.as_posix()}")
    for source, target, transform in copies:
        target.parent.mkdir(parents=True, exist_ok=True)
        if transform:
            target.write_text(transform(source.read_text(encoding='utf-8')), encoding='utf-8')
        else:
            shutil.copyfile(source, target)   # byte for byte: the drift check compares bytes
        print(f"  ✓ Copied {target.relative_to(root_dir).as_posix()}")
    print("  ℹ️ Set extra.docs_standard.project_name in mkdocs.yml to the project's full name, then\n"
          "     delete each waive under extra.docs_standard.waive in the change that meets its\n"
          "     check: the profile requires all four (.agents/skills/docs-site-standard/SKILL.md,\n"
          "     rules 5 and 6).")
    return mappings


def record_path_mappings(root_dir: Path, mappings: list, dry_run: bool = False) -> bool:
    """Add `local <- upstream` lines to the Path mapping section of .agents/TEMPLATE_REF.md.

    Idempotent: a mapping already recorded is not added twice, and the hand-maintained rest of
    the file is untouched.
    """
    if not mappings:
        return True
    reference_path = root_dir / TEMPLATE_REFERENCE_RELPATH
    lines = [f"- `{local}` ← `{upstream}`" for local, upstream in mappings]
    if dry_run:
        announce_planned_write(TEMPLATE_REFERENCE_RELPATH.as_posix(),
                               "record path mapping(s): " + '; '.join(lines))
        return True
    if not reference_path.exists():
        print(f"  ⚠️ Warning: {TEMPLATE_REFERENCE_RELPATH.as_posix()} not found; record these "
              "path mappings in it by hand:\n     " + '\n     '.join(lines), file=sys.stderr)
        return False
    content = reference_path.read_text(encoding='utf-8')
    section = re.search(r'^## Path mapping[ \t]*\n', content, re.MULTILINE)
    if not section:
        print(f"  ⚠️ Warning: no '## Path mapping' section in {TEMPLATE_REFERENCE_RELPATH.as_posix()};"
              " add one (see the seed) with:\n     " + '\n     '.join(lines), file=sys.stderr)
        return False
    new = [line for line in lines if line not in content]
    if not new:
        return True
    # Within the section only, and as list items where the list is: in place of the seed's
    # placeholder line, after the last recorded mapping, or else at the end of the prose. Any
    # other placement leaves a blank-line pair or a list split from its own section, and the
    # adopter's markdownlint fails the file bootstrap just wrote.
    end = re.search(r'^(?:## |---[ \t]*$)', content[section.end():], re.MULTILINE)
    stop = section.end() + (end.start() if end else len(content) - section.end())
    body, block = content[section.end():stop], '\n'.join(new)
    existing = list(PATH_MAPPING_LINE_REGEX.finditer(body))
    if PATH_MAPPING_NONE_LINE in body:
        body = body.replace(PATH_MAPPING_NONE_LINE, block, 1)
    elif existing:
        body = body[:existing[-1].end()] + '\n' + block + body[existing[-1].end():]
    else:
        body = body.rstrip('\n') + '\n\n' + block + '\n\n'
    content = content[:section.end()] + body + content[stop:]
    reference_path.write_text(content, encoding='utf-8')
    print(f"  ✓ Recorded {len(new)} path mapping(s) in {TEMPLATE_REFERENCE_RELPATH.as_posix()}")
    return True


def clean_docs_site_scaffold(root_dir: Path, docs_site: bool, dry_run: bool = False) -> list:
    """Remove the optional documentation site unless the adopter opted into it.

    The Diátaxis directories under docs/ are deliberately NOT removed: organising
    documentation into tutorials/how-to/reference/explanation is worth doing whether
    or not the result is ever rendered into a site.

    Returns the sorted relative POSIX paths that were (or, in a dry run, would be) removed.
    """
    if docs_site:
        return []

    removed = []
    for rel_path in DOCS_SITE_SCAFFOLD_RELPATHS:
        target = root_dir / rel_path
        if not target.exists():
            continue

        removed.append(rel_path.as_posix())
        if dry_run:
            announce_planned_write(rel_path.as_posix(), "remove the opt-in documentation site")
            continue

        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
        print(f"  ✓ Removed the opt-in documentation site ({rel_path.as_posix()})")

    return sorted(removed)


def clean_python_scaffolding(root_dir: Path, language: str, dry_run: bool = False) -> list:
    """Remove the Python-only scaffolding the template ships for its own benefit.

    The self-test suite tests the bootstrapper that has just finished running, so it is
    dead weight in every adopter's repository, and so is the workflow that runs its docs-site
    modules. src/__init__.py and requirements-python.txt
    are Python artefacts and are kept only for --lang python. See #55.

    Returns the sorted relative POSIX paths that were (or, in a dry run, would be) removed.
    """
    removable = [TEMPLATE_SELF_TEST_RELPATH, TEMPLATE_SELF_TEST_WORKFLOW_RELPATH]
    if language != 'python':
        removable.extend([PYTHON_PACKAGE_MARKER_RELPATH, PYTHON_REQUIREMENTS_RELPATH])

    removed = []
    for rel_path in removable:
        target = root_dir / rel_path
        if not target.exists():
            continue

        removed.append(rel_path.as_posix())
        if dry_run:
            announce_planned_write(rel_path.as_posix(), "remove template Python scaffolding")
            continue

        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
        print(f"  ✓ Removed template Python scaffolding ({rel_path.as_posix()})")

    return sorted(removed)

def render_adopter_changelog(project_name: str, repo_owner: str = None) -> str:
    """Render an empty Keep a Changelog stub for the adopter's own repository.

    The shape is the one scripts/release.py expects: a `## [Unreleased]` heading it can
    insert below, an empty body it will not mistake for curated entries, and a
    `[Unreleased]: <base>/compare/<from>...HEAD` definition it rewrites to point at the
    first tag. No version sections and no commented-out example release -- a `[1.0.0]`
    link definition inside an HTML comment would suppress the real one release.py adds.

    `repo_owner` is optional so a direct caller that omits it leaves the placeholder in
    place for substitute_community_health_placeholders(), and the final doctor run fails
    on it rather than shipping a broken link.
    """
    today_str = datetime.today().strftime('%Y-%m-%d')
    repository_url = f"https://github.com/{repo_owner or OWNER_PLACEHOLDER}/{project_name}"

    return f"""# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

> [!IMPORTANT]
> Record each change as a fragment in [`changelog.d/`](changelog.d/README.md), one file per
> change, so parallel branches never conflict here; `scripts/release.py` gathers them into a
> new version heading when you release. Entries written under `[Unreleased]` work too. See
> [`.agents/skills/release-management/SKILL.md`](.agents/skills/release-management/SKILL.md)
> for the versioning, release-note, and issue-closure audit rules AI agents must follow.
>
> Categories, in Keep a Changelog order: `Added`, `Changed`, `Deprecated`, `Removed`,
> `Fixed`, `Security`. Delete the categories you do not use in a given release.

## [Unreleased]

_Nothing yet._

[Unreleased]: {repository_url}/compare/main...HEAD

<!-- markdownlint-disable MD049 -->
---
*Last Updated: {today_str}* | *Last Reviewed: {today_str}*
"""

def reset_changelog_to_adopter_stub(root_dir: Path, project_name: str,
                                    repo_owner: str = None, dry_run: bool = False) -> bool:
    """Replace the template's inherited release history with an empty adopter stub (#105).

    Returns True when the changelog was rewritten.
    """
    changelog_path = root_dir / CHANGELOG_RELPATH
    if not changelog_path.exists():
        print(f"  ⚠️ {CHANGELOG_RELPATH.as_posix()} not found; nothing to reset")
        return False

    if dry_run:
        announce_planned_write(
            CHANGELOG_RELPATH.as_posix(),
            f"reset to an empty changelog stub for '{project_name}'")
        return False

    changelog_path.write_text(
        render_adopter_changelog(project_name, repo_owner), encoding='utf-8')
    print(f"  ✓ Reset {CHANGELOG_RELPATH.as_posix()} to an empty stub for '{project_name}'")

    fragments_dir = root_dir / CHANGELOG_FRAGMENTS_RELPATH
    if fragments_dir.is_dir():
        for fragment in sorted(fragments_dir.iterdir()):
            if fragment.name not in CHANGELOG_FRAGMENTS_KEEP and fragment.is_file():
                fragment.unlink()
                print(f"  ✓ Removed the template's changelog fragment "
                      f"({(CHANGELOG_FRAGMENTS_RELPATH / fragment.name).as_posix()})")
    return True

def clean_template_meta_docs(root_dir: Path, project_name: str, language: str,
                             dry_run: bool = False, docs_site: bool = False,
                             repo_owner: str = None):
    """Remove template-only meta docs and generate a clean project README."""
    print("🧹 Cleaning template-specific meta documentation...")

    template_guide = root_dir / 'docs' / 'TEMPLATE_GUIDE.md'
    if template_guide.exists():
        if dry_run:
            announce_planned_write('docs/TEMPLATE_GUIDE.md', "remove template meta-doc")
        else:
            template_guide.unlink()
            print("  ✓ Removed template meta-doc (docs/TEMPLATE_GUIDE.md)")

    clean_python_scaffolding(root_dir, language, dry_run=dry_run)
    clean_docs_site_scaffold(root_dir, docs_site, dry_run=dry_run)
    clean_ci_profile_library(root_dir, dry_run=dry_run)
    reset_changelog_to_adopter_stub(root_dir, project_name, repo_owner=repo_owner,
                                    dry_run=dry_run)

    today_str = datetime.today().strftime('%Y-%m-%d')
    clean_readme_content = f"""# {project_name}

Core application built with **{language.capitalize()}** using AI Agent-Assisted Development.

---

## Overview

[Provide a high-level summary of {project_name}, its architecture, and business value.]

---

## Getting Started

### Prerequisites
- Language runtime for **{language.capitalize()}**
- Python 3.11+ (for pre-commit hooks and documentation helpers)
- Git & GitHub CLI (`gh`)

### Quick Setup

```bash
# Install development quality gate dependencies
pip install -r requirements-dev.txt

# Install Git pre-commit hooks
pre-commit install

# Run pre-commit quality checks locally
pre-commit run --all-files
```

---

## AI Agent Pair Programming Workflow

This repository uses **Agent Skills** located in `.agents/skills/` and persistent state tracking in `.agent-state.md`:

- **Master Routing Index**: Refer to [`AGENTS.md`](AGENTS.md) for available agent skills and rules of engagement.
- **Provider Discovery**: Discovery files (`GEMINI.md`, `CLAUDE.md`, `.cursorrules`, `.windsurfrules`, `.github/copilot-instructions.md`) redirect to `AGENTS.md`.
- **Session State**: Update [`.agent-state.md`](.agent-state.md) before starting major milestones or architectural changes.
- **Documentation Verification**: Run `python3 scripts/append_timestamps.py` and `python3 scripts/check_docs_review.py` after implementing features.

---

## License

This project is licensed under the [MIT License](LICENSE).

<!-- markdownlint-disable MD049 -->
---
*Last Updated: {today_str}* | *Last Reviewed: {today_str}*
"""
    readme_path = root_dir / 'README.md'
    if dry_run:
        announce_planned_write('README.md', f"replace with a clean project README for '{project_name}'")
        return

    readme_path.write_text(clean_readme_content, encoding='utf-8')
    print(f"  ✓ Generated clean project README.md for '{project_name}'")

def substitute_community_health_placeholders(
    root_dir: Path,
    project_name: str,
    repo_owner: str = None,
    conduct_email: str = None,
    dry_run: bool = False
) -> list:
    """Seed community health stubs with the project name, GitHub owner and conduct contact.

    Mirrors how the project name is seeded into AGENTS.md/.agent-state.md. --repo-owner and
    --conduct-email are required on the command line, so a placeholder surviving here means a
    direct caller omitted a value; it is left in place and reported, and bootstrap's final
    doctor run then fails on it rather than shipping it.

    Returns the sorted relative paths of files still containing an unresolved placeholder.
    """
    print("🤝 Seeding community health files...")

    replacements = [(TEMPLATE_PROJECT_NAME, project_name)]
    if repo_owner:
        replacements.append((OWNER_PLACEHOLDER, repo_owner))
    if conduct_email:
        # Wrap in autolink angle brackets if not already present to satisfy markdownlint MD034 (no-bare-urls).
        formatted_email = f"<{conduct_email.strip('<> ')}>"
        replacements.append((CONDUCT_EMAIL_PLACEHOLDER, formatted_email))

    unresolved = []
    for rel_path in COMMUNITY_HEALTH_FILES:
        target = root_dir / rel_path
        if not target.exists():
            continue

        original = target.read_text(encoding='utf-8')
        content = original
        for placeholder, value in replacements:
            content = content.replace(placeholder, value)

        if content != original:
            if dry_run:
                announce_planned_write(rel_path, "substitute community health placeholders")
            else:
                target.write_text(content, encoding='utf-8')
                print(f"  ✓ Customized {rel_path}")

        if OWNER_PLACEHOLDER in content or CONDUCT_EMAIL_PLACEHOLDER in content:
            unresolved.append(rel_path)

    if unresolved:
        print(
            "  ⚠️ Warning: unresolved placeholders remain in: " + ", ".join(sorted(unresolved)) + "\n"
            "     Re-run with --repo-owner and/or --conduct-email, or edit the files by hand.",
            file=sys.stderr
        )

    return sorted(unresolved)

def get_default_topics(language: str) -> list:
    """Return default GitHub SEO topics based on language stack."""
    base_topics = ['ai-agent', 'developer-tools']
    if language and language != 'generic':
        base_topics.append(language.lower())
    else:
        base_topics.append('template-repository')
    return base_topics

def configure_repository_seo(repo_desc: str = None, repo_topics: list = None, language: str = 'generic',
                             root_dir: Path = None, dry_run: bool = False):
    """Configure GitHub repository description and SEO topics via gh CLI if available.

    `gh repo edit` resolves its target from the working directory's git remote, so the
    call is pinned to root_dir. Without that, bootstrapping a project from a different
    working directory silently rewrites the topics of whichever repository the shell
    happens to be sitting in -- an irreversible mutation of the wrong remote.

    The same call turns on "Automatically delete head branches": GitHub does not copy
    repository settings from a template, so without it merged branches pile up on the
    remote until someone deletes them by hand (#218).
    """
    gh_bin = shutil.which('gh')
    if not gh_bin:
        print("  ⚠️ Skipping GitHub SEO configuration: gh CLI not found in PATH.")
        return

    topics = repo_topics if repo_topics else get_default_topics(language)
    topics_csv = ",".join([t.strip() for t in topics if t.strip()])

    print(f"🏷️ Configuring GitHub Repository SEO (Topics: {topics_csv})...")
    cmd = [gh_bin, 'repo', 'edit', '--add-topic', topics_csv, '--delete-branch-on-merge']
    if repo_desc:
        cmd.extend(['--description', repo_desc])

    if dry_run:
        print(f"  [dry-run] would run (in {root_dir}): {' '.join(cmd)}")
        return

    res = subprocess.run(cmd, cwd=root_dir, check=False, capture_output=True, text=True)
    if res.returncode == 0:
        print(f"  ✓ Updated GitHub repository topics ({topics_csv})")
        if repo_desc:
            print(f"  ✓ Updated GitHub repository description")
        print("  ✓ Turned on automatic deletion of merged head branches")
    else:
        print(f"  ⚠️ Warning: Could not update GitHub repo via gh CLI (Code {res.returncode}): {res.stderr.strip()}")

# Labels the shipped automation names but GitHub does not create (#209). The three gate
# labels are the escape hatches the failing checks tell a maintainer to apply
# (check_closing_refs.py, check_pr_scope.py, check_changelog_entry.py); the rest are the `labels:` in
# .github/dependabot.yml, which Dependabot silently drops when they do not exist --
# including no-issue-needed, without which every Dependabot PR fails the issue check.
REPOSITORY_LABELS = {
    'no-issue-needed': ('cfd3d7', 'Bypasses the Issue Link Check CI gate for genuinely trivial PRs'),
    'bypass-sprawl': ('cfd3d7', 'Bypasses the PR scope sprawl guardrail for bug fixes that must touch more than 10 files'),
    'no-changelog': ('cfd3d7', 'Waives the changelog entry check for a change with nothing for the release notes'),
    'dependencies': ('0366d6', 'Pull requests that update a dependency file'),
    'github_actions': ('000000', 'Pull requests that update GitHub Actions code'),
    'python': ('2b67c6', 'Pull requests that update Python code'),
}

def configure_repository_labels(root_dir: Path = None, dry_run: bool = False) -> list:
    """Create the labels the CI gates and Dependabot rely on, if they are missing.

    Pinned to root_dir for the same reason as configure_repository_seo: `gh` resolves
    the repository from the working directory's remote. Existing labels are left as
    they are (never recoloured or redescribed), and any failure is a warning, not an
    abort: a missing label degrades a gate's escape hatch, it does not break the build.

    Returns the names that were (or would be) created.
    """
    gh_bin = shutil.which('gh')
    if not gh_bin:
        print("  ⚠️ Skipping GitHub label setup: gh CLI not found in PATH.")
        return []

    print("🏷️ Configuring GitHub repository labels...")
    if dry_run:
        names = sorted(REPOSITORY_LABELS)
        print(f"  [dry-run] would create any of these labels that are missing (in {root_dir}): "
              f"{', '.join(names)}")
        return names

    listed = subprocess.run([gh_bin, 'label', 'list', '--limit', '500', '--json', 'name',
                             '--jq', '.[].name'],
                            cwd=root_dir, check=False, capture_output=True, text=True)
    if listed.returncode != 0:
        print(f"  ⚠️ Warning: Could not list GitHub labels via gh CLI "
              f"(Code {listed.returncode}): {listed.stderr.strip()}")
        return []

    existing = set(listed.stdout.split('\n'))
    created = []
    for name, (color, description) in sorted(REPOSITORY_LABELS.items()):
        if name in existing:
            continue
        res = subprocess.run([gh_bin, 'label', 'create', name, '--color', color,
                              '--description', description],
                             cwd=root_dir, check=False, capture_output=True, text=True)
        if res.returncode == 0:
            created.append(name)
        else:
            print(f"  ⚠️ Warning: Could not create label '{name}' "
                  f"(Code {res.returncode}): {res.stderr.strip()}")

    if created:
        print(f"  ✓ Created GitHub labels: {', '.join(created)}")
    else:
        print("  ✓ GitHub labels already present")
    return created

def ensure_claude_skills_symlink(root_dir: Path, dry_run: bool = False) -> bool:
    """Ensure .claude/skills relative symlink exists and points to ../.agents/skills."""
    claude_dir = root_dir / '.claude'
    claude_skills = claude_dir / 'skills'
    target_rel = '../.agents/skills'

    if dry_run:
        if claude_skills.is_dir() and claude_skills.is_symlink():
            print("  [dry-run] .claude/skills symlink already correct; no change")
        else:
            announce_planned_write('.claude/skills', f"create symlink -> {target_rel}")
        return True

    claude_dir.mkdir(exist_ok=True)

    if claude_skills.is_symlink():
        current_target = os.readlink(claude_skills).replace('\\', '/')
        if current_target == target_rel:
            print("  ✓ Verified .claude/skills symlink -> ../.agents/skills")
            return True
        claude_skills.unlink()

    if claude_skills.exists() and not claude_skills.is_symlink():
        print(
            "  ⚠️ Warning: .claude/skills exists but is not a symlink.\n"
            "     On Windows, ensure Git has core.symlinks enabled: git config core.symlinks true\n"
            "     or enable Windows Developer Mode.",
            file=sys.stderr
        )
        return False

    try:
        os.symlink(target_rel, claude_skills, target_is_directory=True)
        print("  ✓ Created .claude/skills symlink -> ../.agents/skills")
        return True
    except OSError as e:
        print(
            f"  ⚠️ Warning: Could not create .claude/skills symlink: {e}\n"
            "     On Windows, symlinks require 'git config core.symlinks true' or Windows Developer Mode.",
            file=sys.stderr
        )
        return False

def refresh_timestamp_footer(content: str, today_str: str) -> str:
    """Rewrite an existing Last Updated / Last Reviewed footer to today's date.

    The seed's footer is frozen at the date the seed was last edited, and
    append_timestamps.py only injects missing footers -- it never refreshes one. Left
    alone, a project bootstrapped more than 180 days after the seed was bumped is born
    violating the documentation review policy, and bootstrap's own pre-commit step then
    fails on a file bootstrap wrote seconds earlier. See #80.

    Content with no footer is returned unchanged, for append_timestamps.py to inject one.
    """
    refreshed_footer = f"*Last Updated: {today_str}* | *Last Reviewed: {today_str}*"
    return FOOTER_REGEX.sub(refreshed_footer, content)

def ensure_agent_state_scratchpad(root_dir: Path, project_name: str, dry_run: bool = False) -> bool:
    """Seed .agent-state.md from the tracked template when absent, then apply the project name.

    In a fresh clone .agent-state.md does not exist (it is gitignored), so this step
    must create it rather than skip. Reports created / customized / failed explicitly.
    """
    agent_state_path = root_dir / '.agent-state.md'
    seed_path = root_dir / AGENT_STATE_SEED_RELPATH

    if not agent_state_path.exists():
        if not seed_path.exists():
            print(
                f"  ⚠️ Warning: Could not create .agent-state.md: missing seed template {AGENT_STATE_SEED_RELPATH.as_posix()}\n"
                "     Restore it from the template repository, then re-run bootstrap.",
                file=sys.stderr
            )
            return False
        if dry_run:
            announce_planned_write(
                '.agent-state.md',
                f"create from {AGENT_STATE_SEED_RELPATH.as_posix()}, set project name and refresh footer"
            )
            return True
        try:
            shutil.copyfile(seed_path, agent_state_path)
            print(f"  ✓ Created .agent-state.md from {AGENT_STATE_SEED_RELPATH.as_posix()}")
        except OSError as e:
            print(f"  ⚠️ Warning: Could not create .agent-state.md: {e}", file=sys.stderr)
            return False

    today_str = datetime.today().strftime('%Y-%m-%d')
    try:
        content = agent_state_path.read_text(encoding='utf-8')
        content = content.replace(TEMPLATE_PROJECT_NAME, project_name)
        content = refresh_timestamp_footer(content, today_str)
        if dry_run:
            announce_planned_write('.agent-state.md', f"set project name and refresh footer to {today_str}")
            return True
        agent_state_path.write_text(content, encoding='utf-8')
    except OSError as e:
        print(f"  ⚠️ Warning: Could not customize .agent-state.md: {e}", file=sys.stderr)
        return False

    print(f"  ✓ Customized .agent-state.md with project name ({project_name}) and footer date ({today_str})")
    return True

def ensure_template_reference(root_dir: Path, project_name: str, dry_run: bool = False) -> bool:
    """Materialise .agents/TEMPLATE_REF.md from its tracked seed and stamp the upstream ref.

    Unlike .agent-state.md the result is a *committed* file: it is the durable record of
    which template revision this project inherited, and the log of where it has since
    deliberately diverged. That log is hand-maintained, so an existing file is never
    overwritten -- re-running bootstrap must not erase it.

    The project name is applied through PROJECT_NAME_PLACEHOLDER rather than the blanket
    `content.replace(TEMPLATE_PROJECT_NAME, ...)` used elsewhere: the upstream URL recorded
    in this file contains the string 'ai-agent-template', and a blanket rename would rewrite
    the one URL the whole mechanism depends on.
    """
    reference_path = root_dir / TEMPLATE_REFERENCE_RELPATH
    seed_path = root_dir / TEMPLATE_REFERENCE_SEED_RELPATH

    if reference_path.exists():
        print(f"  ✓ Kept existing {TEMPLATE_REFERENCE_RELPATH.as_posix()} (hand-maintained drift log)")
        return True

    if not seed_path.exists():
        print(
            f"  ⚠️ Warning: Could not create {TEMPLATE_REFERENCE_RELPATH.as_posix()}: "
            f"missing seed template {TEMPLATE_REFERENCE_SEED_RELPATH.as_posix()}\n"
            "     Restore it from the template repository, then re-run bootstrap.",
            file=sys.stderr
        )
        return False

    today_str = datetime.today().strftime('%Y-%m-%d')
    try:
        content = seed_path.read_text(encoding='utf-8')
    except OSError as e:
        print(f"  ⚠️ Warning: Could not read {TEMPLATE_REFERENCE_SEED_RELPATH.as_posix()}: {e}",
              file=sys.stderr)
        return False

    content = content.replace(PROJECT_NAME_PLACEHOLDER, project_name)

    # Stamp the template revision this project actually started from, when git can prove
    # it. A "Use this template" repository has an unrelated history and git cannot, so the
    # seed's honest `unknown` / `never` baseline survives and the drift checker sets it.
    version, commit, commit_date = resolve_local_template_stamp(root_dir)
    stamped_from_git = UNKNOWN_STAMP_VALUE not in (version, commit, commit_date)
    if stamped_from_git:
        try:
            upstream_ref = parse_template_reference(content).upstream_ref
            content = apply_reference_stamp(
                content, version=version, upstream_ref=upstream_ref,
                commit=commit, commit_date=commit_date, checked_on=today_str)
        except TemplateReferenceError as e:
            print(f"  ⚠️ Warning: Could not stamp the template reference: {e}", file=sys.stderr)
            stamped_from_git = False
    if not stamped_from_git:
        content = refresh_timestamp_footer(content, today_str)

    if dry_run:
        announce_planned_write(
            TEMPLATE_REFERENCE_RELPATH.as_posix(),
            f"create from {TEMPLATE_REFERENCE_SEED_RELPATH.as_posix()}, set project name "
            f"({project_name}) and stamp the upstream ref"
        )
        return True

    try:
        reference_path.parent.mkdir(parents=True, exist_ok=True)
        reference_path.write_text(content, encoding='utf-8')
    except OSError as e:
        print(f"  ⚠️ Warning: Could not create {TEMPLATE_REFERENCE_RELPATH.as_posix()}: {e}",
              file=sys.stderr)
        return False

    if stamped_from_git:
        print(f"  ✓ Created {TEMPLATE_REFERENCE_RELPATH.as_posix()} "
              f"stamped at {version} @ {commit} ({commit_date})")
    else:
        print(f"  ✓ Created {TEMPLATE_REFERENCE_RELPATH.as_posix()} with an unstamped baseline")
        print("     Set the baseline with: python3 scripts/check_template_drift.py --update-stamp")
    return True

def configure_claude_settings(root_dir: Path, language: str, dry_run: bool = False) -> bool:
    """Configure client-side .claude/settings.json permissions per language stack."""
    claude_dir = root_dir / '.claude'
    settings_file = claude_dir / 'settings.json'

    if not settings_file.exists():
        print(f"  ⚠️ Warning: {settings_file} does not exist. Skipping Claude settings configuration.", file=sys.stderr)
        return False

    try:
        data = json.loads(settings_file.read_text(encoding='utf-8'))
    except Exception as e:
        print(f"  ⚠️ Warning: Could not parse {settings_file}: {e}. Preserving existing file without modification.", file=sys.stderr)
        return False

    permissions = data.setdefault("permissions", {})
    deny_list = permissions.setdefault("deny", [])

    if language == 'go':
        added = []
        for gd in GO_TEST_DENY_PATTERNS:
            if gd not in deny_list:
                deny_list.append(gd)
                added.append(gd)
        if added:
            print(f"  ✓ Configured .claude/settings.json with Go EDR test command deny-list ({', '.join(added)})")

    if dry_run:
        announce_planned_write('.claude/settings.json', f"apply {language} permission deny-list")
        return True

    try:
        settings_file.write_text(json.dumps(data, indent=2) + '\n', encoding='utf-8')
        return True
    except Exception as e:
        print(f"  ⚠️ Warning: Could not write {settings_file}: {e}", file=sys.stderr)
        return False

def configure_doctor_precommit_hook(root_dir: Path, dry_run: bool = False) -> bool:
    """Switch the doctor pre-commit hook from template mode to strict adopter mode.

    The template's own config exempts the un-bootstrapped stubs it is supposed to still
    carry. Once bootstrap has substituted them, the adopter's repository must be checked
    strictly so a placeholder reintroduced later is caught. Not fatal when the hook is
    absent: .pre-commit-config.yaml is an adopter-editable file. See #56.
    """
    config_path = root_dir / PRE_COMMIT_CONFIG_RELPATH

    if not config_path.exists():
        print(f"  ⚠️ Skipping doctor hook configuration: {PRE_COMMIT_CONFIG_RELPATH.as_posix()} not found.")
        return False

    content = config_path.read_text(encoding='utf-8')

    if DOCTOR_TEMPLATE_MODE_ENTRY not in content:
        if DOCTOR_ADOPTER_MODE_ENTRY in content:
            print("  ✓ Doctor pre-commit hook already runs in strict adopter mode")
            return True
        print(
            f"  ⚠️ Warning: no doctor hook found in {PRE_COMMIT_CONFIG_RELPATH.as_posix()}; "
            "placeholders reintroduced later will not be caught on commit.",
            file=sys.stderr
        )
        return False

    if dry_run:
        announce_planned_write(
            PRE_COMMIT_CONFIG_RELPATH.as_posix(),
            f"switch doctor hook to '{DOCTOR_ADOPTER_MODE_ENTRY}' (strict adopter mode)"
        )
        return True

    config_path.write_text(
        content.replace(DOCTOR_TEMPLATE_MODE_ENTRY, DOCTOR_ADOPTER_MODE_ENTRY), encoding='utf-8')
    print("  ✓ Switched doctor pre-commit hook to strict adopter mode")
    return True

def bootstrap(
    project_name: str,
    language: str,
    install_deps: bool = False,
    clean_template: bool = False,
    repo_desc: str = None,
    repo_topics: str = None,
    setup_branch_protection: bool = False,
    repo_owner: str = None,
    conduct_email: str = None,
    dry_run: bool = False,
    docs_site: bool = False,
    docs_profile: str = None,
    allow_dirty: bool = False
):
    root_dir = Path(__file__).parent.parent.resolve()
    print(f"🚀 Initializing AI Agent Project Template in: {root_dir}")
    print(f"   Project Name  : {project_name}")
    print(f"   Language Stack : {language}")
    if dry_run:
        print("   Dry Run: no file, repository or hook will be modified")
    print("-" * 50)

    check_system_dependencies(strict=install_deps)
    ensure_bootstrap_is_reversible(root_dir, allow_dirty=allow_dirty, dry_run=dry_run)
    print("-" * 50)

    # 1. Optionally install dev dependencies if requested
    if install_deps:
        req_files = [root_dir / 'requirements-dev.txt']
        if language == 'python':
            req_files.append(root_dir / PYTHON_REQUIREMENTS_RELPATH)
        present = [str(req_file) for req_file in req_files if req_file.exists()]
        if present and dry_run:
            print(f"  [dry-run] would run: pip install -r {' -r '.join(present)}")
        elif present:
            print(f"📦 Installing development dependencies from {', '.join(present)}...")
            cmd = [sys.executable, '-m', 'pip', 'install']
            for req_path in present:
                cmd.extend(['-r', req_path])
            res = subprocess.run(cmd, check=False)
            if res.returncode != 0:
                print("❌ Error: Failed to install python dependencies.", file=sys.stderr)
                sys.exit(1)

    # 2. Configure Language Profile & Clean Template Meta Docs
    configure_language_profile(root_dir, language, dry_run=dry_run)
    configure_semgrep_rulesets(root_dir, language, dry_run=dry_run)
    docs_profile_mappings = []
    if docs_site:
        docs_profile_mappings = configure_docs_site(
            root_dir, project_name, docs_profile, repo_owner=repo_owner, dry_run=dry_run)
    # --clean-template and nothing else. This used to read `if clean_template or
    # non_interactive`, so `-y` -- the conventional "do not prompt me" flag, on a script
    # that has never prompted -- silently deleted docs/TEMPLATE_GUIDE.md, tests/ and
    # src/__init__.py. Destruction must be asked for by name. See #90.
    if clean_template:
        clean_template_meta_docs(root_dir, project_name, language, dry_run=dry_run,
                                 docs_site=docs_site, repo_owner=repo_owner)

    # 3. Seed/update .agent-state.md and .agents/TEMPLATE_REF.md, and update AGENTS.md
    ensure_agent_state_scratchpad(root_dir, project_name, dry_run=dry_run)
    ensure_template_reference(root_dir, project_name, dry_run=dry_run)
    record_path_mappings(root_dir, docs_profile_mappings, dry_run=dry_run)

    agents_path = root_dir / 'AGENTS.md'
    if agents_path.exists():
        content = agents_path.read_text(encoding='utf-8')
        content = content.replace(PROJECT_NAME_PLACEHOLDER, project_name)
        if repo_desc:
            content = content.replace(
                f"- **Repository**: `{project_name}`",
                f"- **Repository**: `{project_name}` - {repo_desc}"
            )
        if dry_run:
            announce_planned_write('AGENTS.md', f"substitute project name ({project_name})")
        else:
            agents_path.write_text(content, encoding='utf-8')
            print(f"  ✓ Customized AGENTS.md with project name ({project_name})")

    # 4. Ensure .claude/skills auto-discovery symlink and client settings
    ensure_claude_skills_symlink(root_dir, dry_run=dry_run)
    configure_claude_settings(root_dir, language, dry_run=dry_run)

    # 4b. Seed community health stubs (Code of Conduct, changelog, CODEOWNERS, issue chooser)
    substitute_community_health_placeholders(
        root_dir,
        project_name=project_name,
        repo_owner=repo_owner,
        conduct_email=conduct_email,
        dry_run=dry_run
    )

    # 4c. Harden the adopter's placeholder verification hook
    configure_doctor_precommit_hook(root_dir, dry_run=dry_run)

    # 5. Append/Update timestamps
    if dry_run:
        print("  [dry-run] would inject missing documentation timestamp footers")
    else:
        try:
            from append_timestamps import append_timestamps
            append_timestamps(root_dir)
            print("  ✓ Processed documentation timestamp footers")
        except Exception as e:
            print(f"❌ Error running append_timestamps: {e}", file=sys.stderr)
            sys.exit(1)

    # 6. Configure GitHub Repository SEO (Description & Topics)
    parsed_topics = [t.strip() for t in repo_topics.split(',')] if repo_topics else None
    configure_repository_seo(
        repo_desc=repo_desc, repo_topics=parsed_topics, language=language,
        root_dir=root_dir, dry_run=dry_run)
    configure_repository_labels(root_dir=root_dir, dry_run=dry_run)

    # 7. Optionally configure GitHub Branch Protection Ruleset
    if setup_branch_protection and dry_run:
        print("  [dry-run] would apply the GitHub branch protection ruleset via gh CLI")
    elif setup_branch_protection:
        ruleset_file = root_dir / '.github' / 'rulesets' / 'protect-main-branch.json'
        if not ruleset_file.exists():
            print(f"❌ Error: Required branch protection ruleset file not found: {ruleset_file}", file=sys.stderr)
            sys.exit(1)

        try:
            from setup_branch_protection import apply_branch_protection
            if not apply_branch_protection(ruleset_file):
                print(
                    "  ⚠️ Warning: Branch protection ruleset could not be applied automatically (requires admin PAT).\n"
                    f"     Run manually: gh api --method POST 'repos/{{owner}}/{{repo}}/rulesets' --input {ruleset_file}",
                    file=sys.stderr
                )
        except Exception as e:
            print(
                f"  ⚠️ Warning: Could not apply branch protection ruleset: {e}\n"
                f"     Run manually: gh api --method POST 'repos/{{owner}}/{{repo}}/rulesets' --input {ruleset_file}",
                file=sys.stderr
            )

    # 8. Pre-commit setup readiness & local verification check
    pre_commit_config = root_dir / PRE_COMMIT_CONFIG_RELPATH
    if dry_run:
        print("  [dry-run] would install Git pre-commit hooks and run `pre-commit run --all-files`")
    elif pre_commit_config.exists() and shutil.which('pre-commit'):
        print("  ✓ Installing Git pre-commit hooks...")
        res_inst = subprocess.run(['pre-commit', 'install'], cwd=root_dir, check=False)
        if res_inst.returncode != 0:
            print("❌ Error: Failed to install pre-commit hooks.", file=sys.stderr)
            sys.exit(1)

        print("  🧪 Running local pre-commit quality gate checks...")
        res_run = subprocess.run(['pre-commit', 'run', '--all-files'], cwd=root_dir, check=False)
        if res_run.returncode != 0:
            print("❌ Error: Pre-commit quality gate checks failed.", file=sys.stderr)
            print("   Please review and resolve pre-commit errors before completing bootstrap.", file=sys.stderr)
            sys.exit(1)

    # 9. Verify the end state. Every mutation above is a regex or copy that can miss;
    #    without this the script reports success on a repository still carrying live
    #    placeholders. See #56.
    if dry_run:
        print("\n✅ Dry run complete. No files were modified; re-run without --dry-run to apply.")
        return

    print("  🩺 Verifying no template placeholders survived...")
    if not run_doctor_and_report(root_dir, mode=ADOPTER_MODE):
        print(
            "❌ Error: Bootstrap left unresolved template placeholders (listed above).\n"
            "   Supply the missing values (e.g. --repo-owner, --conduct-email) or edit the\n"
            "   cited lines by hand, then re-run bootstrap.",
            file=sys.stderr
        )
        sys.exit(1)

    print("\n✅ Bootstrap completed successfully!")
    print(f"   Next step: Edit .agent-state.md to set your initial milestones, then begin coding!")

def build_arg_parser() -> argparse.ArgumentParser:
    """Build the CLI parser. Exposed separately so tests can validate documented invocations."""
    parser = argparse.ArgumentParser(
        description="Bootstrap an AI Agent-assisted project.",
        epilog=(
            "--name, --repo-owner and --conduct-email are required: each is substituted into "
            "files the agent rules and community health docs depend on, and bootstrap's final "
            "verification (scripts/doctor.py) rejects any placeholder left unresolved. Requiring "
            "them here turns a missing value into a usage error before any file is modified."
        )
    )
    # Required rather than defaulted. A default project name would be written into a dozen
    # files and then rejected by the doctor as an unresolved placeholder -- the substitution
    # and the verification must not disagree about what a real value looks like.
    parser.add_argument('--name', type=str, required=True, help='Project name (required)')
    parser.add_argument('--lang', type=str, default='generic', choices=SUPPORTED_LANGUAGES, help='Target language stack')
    # There is deliberately no -y/--non-interactive flag. This script has never called
    # input(), so there was no interactive mode for it to suppress -- it was quietly a
    # second trigger for --clean-template's deletions. Passing it now is an argparse
    # usage error, raised before any file is touched. See #90.
    parser.add_argument('--install-deps', action='store_true', help='Automatically pip install requirements-dev.txt (plus requirements-python.txt for --lang python)')
    parser.add_argument('--dry-run', action='store_true', help='Preview every planned mutation without modifying files, repository settings or Git hooks')
    parser.add_argument('--allow-dirty', action='store_true', help='Run even though tracked files have uncommitted changes, which bootstrap may overwrite (by default a dirty tree is refused, so git can undo every change)')
    parser.add_argument('--clean-template', action='store_true', help='Clean up template meta docs and generate clean project README')
    parser.add_argument('--repo-desc', type=str, default=None, help='GitHub repository description for SEO')
    parser.add_argument('--repo-topics', type=str, default=None, help='Comma-separated list of GitHub topics for SEO')
    parser.add_argument('--setup-branch-protection', action='store_true', help='Apply GitHub branch protection ruleset via gh CLI')
    # Opt-in, never a default. A project with no documentation site is better served by
    # not carrying mkdocs.yml, a Pages workflow and mkdocs-material at all than by
    # carrying them switched off, so --clean-template deletes the scaffold without this.
    parser.add_argument('--docs-site', action='store_true', help='Enable the optional MkDocs Material documentation site and its GitHub Pages workflow (without this, --clean-template removes mkdocs.yml, .github/workflows/docs.yml and requirements-docs.txt)')
    parser.add_argument('--docs-profile', choices=DOCS_PROFILES, default=None, help='With --docs-site, apply an opt-in family profile on top of the generic site (liferay: the Liferay tools palette, community-project notice and related-tools rows; see .agents/skills/docs-site-standard/SKILL.md)')
    parser.add_argument('--repo-owner', type=str, required=True, help='GitHub org/user owning the repository, seeding CODEOWNERS, CHANGELOG links and the issue chooser (required)')
    parser.add_argument('--conduct-email', type=str, required=True, help='Contact email seeded into CODE_OF_CONDUCT.md enforcement and SECURITY.md vulnerability reporting (required)')

    return parser

def main():
    parser = build_arg_parser()
    args = parser.parse_args()
    # A profile is a layer on the site, not a site of its own. Refused before any file is
    # touched, like every other usage error.
    if args.docs_profile and not args.docs_site:
        parser.error('--docs-profile requires --docs-site')
    bootstrap(
        project_name=args.name,
        language=args.lang,
        install_deps=args.install_deps,
        clean_template=args.clean_template,
        repo_desc=args.repo_desc,
        repo_topics=args.repo_topics,
        setup_branch_protection=args.setup_branch_protection,
        repo_owner=args.repo_owner,
        conduct_email=args.conduct_email,
        dry_run=args.dry_run,
        docs_site=args.docs_site,
        docs_profile=args.docs_profile,
        allow_dirty=args.allow_dirty
    )

if __name__ == '__main__':
    main()
