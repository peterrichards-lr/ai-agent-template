# Makefile - One Task Runner Vocabulary for Agents and Humans
#
# Every language stack this template supports answers to the same eight verbs, so an
# agent never has to work out which ecosystem's commands this project uses:
#
#   make setup  make lint  make test  make docs  make check  make verify  make push  make help
#
# `make verify` is exactly what .github/workflows/ci.yml runs. "Did I break CI?" is
# therefore one local command rather than a careful reading of the workflow file, and
# the two cannot drift apart because CI invokes this target rather than restating it.
#
# The block between the BOOTSTRAP LANGUAGE PROFILE markers is rewritten by
# `scripts/bootstrap_template.py --lang <stack>`. Everything outside the markers is
# language agnostic and is never touched by the bootstrapper. Once bootstrap has run,
# the block is yours to edit: it is your project's profile, not generated code.
#
# Requires GNU Make, which is not present on a default Windows install. See the
# "Windows" note in README.md -- Make is the accepted lowest common denominator here.

SHELL := /bin/sh
.DEFAULT_GOAL := help

# Which Python the targets run (ai-agent-template#234), in order of precedence:
#   1. `make ... PYTHON=/path/to/python`, used as given;
#   2. an active virtualenv ($VIRTUAL_ENV), through `python3` on PATH;
#   3. this project's .venv, when it exists;
#   4. when `python3` is externally managed (PEP 668: Homebrew, Debian and Ubuntu system
#      Pythons refuse `pip install`), a new .venv that `make setup` creates;
#   5. otherwise `python3` as it is -- which is what CI's setup-python provides.
VENV ?= .venv
SYSTEM_PYTHON ?= python3
ifeq ($(origin PYTHON), undefined)
  ifneq ($(VIRTUAL_ENV),)
    PYTHON := $(SYSTEM_PYTHON)
  else ifneq ($(wildcard $(VENV)/bin/python $(VENV)/Scripts/python.exe),)
    PYTHON := $(firstword $(wildcard $(VENV)/bin/python $(VENV)/Scripts/python.exe))
  else
    PYTHON_IS_MANAGED := $(shell $(SYSTEM_PYTHON) -c "import os, sys, sysconfig; sys.exit(0 if sys.prefix == sys.base_prefix and os.path.exists(os.path.join(sysconfig.get_path('stdlib'), 'EXTERNALLY-MANAGED')) else 1)" >/dev/null 2>&1 && echo yes)
    ifeq ($(PYTHON_IS_MANAGED),yes)
      PYTHON := $(VENV)/bin/python
      CREATE_VENV := $(VENV)/bin/python
    else
      PYTHON := $(SYSTEM_PYTHON)
    endif
  endif
endif

# pre-commit is a Python package whose console script is not always on PATH -- pip
# --user installs, a venv that is active for python but not for the shell, a CI image
# with a different bin directory. Falling back to the module invocation means `make
# lint` runs the gate instead of failing with "No such file or directory", which
# reads like a broken Makefile rather than a PATH problem. Override with
# `make lint PRE_COMMIT=/path/to/pre-commit`.
ifeq ($(origin PRE_COMMIT), undefined)
PRE_COMMIT := $(shell command -v pre-commit >/dev/null 2>&1 && echo pre-commit || echo "$(PYTHON) -m pre_commit")
endif

# Matches the check_docs_review.py thresholds used by the pre-commit hook and CI, so
# `make docs` cannot pass locally and fail in the pipeline.
DOCS_MAX_AGE_DAYS ?= 180

# `make check` hooks only the files changed relative to the merge base with this ref.
BASE_REF ?= origin/main

# Commit subject for `make push`. A make variable rather than a positional argument,
# so a forgotten message can never be filled in by the next flag on the line.
MESSAGE ?=
PUSH_ARGS ?=

.PHONY: help setup lint test docs check verify push setup-tooling lint-tooling skill-index check-changed

help:
	@echo "Task runner. 'make verify' is exactly what CI runs."
	@echo ""
	@echo "  make setup   - install dev dependencies and the pre-commit git hooks"
	@echo "  make lint    - pre-commit run --all-files, plus this stack's linters"
	@echo "  make test    - this stack's non-interactive test command"
	@echo "  make docs    - regenerate the skill index, refresh and verify doc footers"
	@echo "  make check   - fast inner loop: hooks on changed files, then test"
	@echo "  make verify  - lint + test + docs; the full local quality gate"
	@echo "  make push    - guarded commit-and-push (scripts/agent_push.py)"
	@echo "  make help    - this message"
	@echo ""
	@echo "Examples:"
	@echo "  make push MESSAGE=\"feat(scope): what changed\""
	@echo "  make check BASE_REF=origin/develop"
	@echo "  make verify DOCS_MAX_AGE_DAYS=365"

setup: setup-tooling setup-lang

ifdef CREATE_VENV
$(CREATE_VENV):
	@echo "$(SYSTEM_PYTHON) is externally managed (PEP 668); creating $(VENV) for this project."
	$(SYSTEM_PYTHON) -m venv $(VENV)
endif

setup-tooling: $(CREATE_VENV)
	$(PYTHON) -m pip install -r requirements-dev.txt
	$(PRE_COMMIT) install

lint: lint-tooling lint-lang

lint-tooling:
	$(PRE_COMMIT) run --all-files

test: test-lang

# AGENTS.md's skill routing table is generated from SKILL.md frontmatter. `make docs`
# regenerates it; the pre-commit hook (and so CI) runs it with --check and fails when stale.
skill-index:
	$(PYTHON) scripts/generate_skill_index.py

docs: skill-index
	$(PYTHON) scripts/append_timestamps.py
	$(PYTHON) scripts/check_docs_review.py --max-review-days $(DOCS_MAX_AGE_DAYS) --max-update-days $(DOCS_MAX_AGE_DAYS)

verify: lint test docs

# The agent's edit-test loop: pre-commit over the changed files only, then the stack's
# tests. A subset of `make verify`, never a substitute -- run verify before a pull request.
check: check-changed test

check-changed:
	@$(PYTHON) scripts/check_changed.py --base "$(BASE_REF)" --pre-commit "$(PRE_COMMIT)"

# Guarded commit-and-push. The guards live in scripts/agent_push.py so they are
# unit-testable and work on a Windows checkout: it refuses a no-op push, refuses to
# commit while tracked files are still unstaged, rejects a flag-shaped commit message,
# and runs the pre-commit gate rather than bypassing it.
# --message=$(MESSAGE), not --message $(MESSAGE): with the separate form, a MESSAGE of
# "-m" reaches argparse as its own token and is read as another option, so the failure is
# a usage error about -m rather than the guard's explanation. The = form keeps the value
# attached whatever it looks like, so validate_commit_message() gets to reject it.
push:
	@$(PYTHON) scripts/agent_push.py --message="$(MESSAGE)" $(PUSH_ARGS)

# >>> BOOTSTRAP LANGUAGE PROFILE >>>
# --- python -------------------------------------------------------------------
PYTEST ?= $(PYTHON) -m pytest
PYTEST_ARGS ?= -v --tb=short

.PHONY: setup-lang lint-lang test-lang

setup-lang:
	@if [ -f requirements-python.txt ]; then $(PYTHON) -m pip install -r requirements-python.txt; fi

lint-lang:
	@echo "No extra Python linters configured. Add ruff / mypy to .pre-commit-config.yaml."

test-lang:
	$(PYTEST) $(PYTEST_ARGS)
# <<< BOOTSTRAP LANGUAGE PROFILE <<<
