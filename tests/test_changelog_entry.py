"""Tests for scripts/check_changelog_entry.py, the PR gate requiring a changelog entry (#222)."""

import subprocess
import sys
from pathlib import Path

import pytest
import yaml

SCRIPTS_DIR = Path(__file__).parent.parent / 'scripts'
sys.path.insert(0, str(SCRIPTS_DIR))

from check_changelog_entry import NO_CHANGELOG_LABEL, parse_changes, validate  # noqa: E402

PR_CHECKS_WORKFLOW = SCRIPTS_DIR.parent / '.github' / 'workflows' / 'pr-checks.yml'


@pytest.mark.parametrize('changes', [
    [('added', 'changelog.d/222.added.md'), ('modified', 'scripts/release.py')],
    [('added', 'changelog.d/docs-site.fixed.md')],
    [('modified', 'changelog.d/12.changed.md')],
    [('renamed', 'changelog.d/12.fixed.md')],
    # A hand-written [Unreleased] entry, and the release PR, which writes the version section.
    [('modified', 'CHANGELOG.md'), ('removed', 'changelog.d/12.fixed.md')],
])
def test_a_pr_with_an_entry_passes(changes):
    passed, _ = validate(changes, [])
    assert passed


@pytest.mark.parametrize('changes', [
    [('modified', 'scripts/release.py')],
    [],
    # Deleting someone else's entry is not adding one.
    [('removed', 'changelog.d/12.fixed.md'), ('modified', 'scripts/release.py')],
    # The release would refuse these names, so they are no entry either.
    [('added', 'changelog.d/12.feature.md')],
    [('added', 'changelog.d/Fix.fixed.md')],
    [('added', 'changelog.d/README.md')],
    [('added', 'docs/changelog.d/12.fixed.md')],
    [('added', 'changelog.d/sub/12.fixed.md')],
])
def test_a_pr_without_an_entry_fails_and_says_how_to_fix_it(changes):
    passed, message = validate(changes, ['enhancement'])
    assert not passed
    assert 'changelog.d/<id>.<category>.md' in message
    assert NO_CHANGELOG_LABEL in message


def test_the_label_waives_the_entry():
    passed, message = validate([('modified', '.github/workflows/ci.yml')], ['No-Changelog '])
    assert passed and NO_CHANGELOG_LABEL in message


def test_changes_parse_from_the_gh_api_shape():
    assert parse_changes(['added\tchangelog.d/1.added.md\n', '\n', 'removed\tCHANGELOG.md']) == [
        ('added', 'changelog.d/1.added.md'), ('removed', 'CHANGELOG.md')]


def test_the_cli_exit_codes(tmp_path):
    changes = tmp_path / 'changes.tsv'
    script = [sys.executable, str(SCRIPTS_DIR / 'check_changelog_entry.py'), '--changes-file', str(changes)]

    changes.write_text('modified\tscripts/release.py\n', encoding='utf-8')
    refused = subprocess.run(script, capture_output=True, text=True, check=False)
    assert refused.returncode == 1 and 'no changelog entry' in refused.stderr

    waived = subprocess.run(script + ['--labels', 'bug\nno-changelog'], capture_output=True, text=True, check=False)
    assert waived.returncode == 0

    changes.write_text('added\tchangelog.d/9.fixed.md\n', encoding='utf-8')
    assert subprocess.run(script, capture_output=True, text=True, check=False).returncode == 0


def test_the_gate_is_a_step_of_the_required_pr_checks_job():
    """A job of its own would cost another billed minute per PR event (#220)."""
    workflow = yaml.safe_load(PR_CHECKS_WORKFLOW.read_text(encoding='utf-8'))
    steps = workflow['jobs']['pr-checks']['steps']
    gate = next((step for step in steps if 'check_changelog_entry.py' in step.get('run', '')), None)
    assert gate is not None, "pr-checks.yml must run check_changelog_entry.py"
    assert gate.get('if') == '${{ !cancelled() }}', "the gate must report even when an earlier step failed"
    assert '--paginate' in gate['run'], "a PR with more than 30 files must not drop its fragment"
