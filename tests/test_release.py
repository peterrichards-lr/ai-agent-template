"""
test_release.py - Release Automation Contract

Covers scripts/release.py and .github/workflows/release.yml: the tooling that turns
.agents/skills/release-management/SKILL.md from prose into a gate.

Deliberately a dedicated module rather than an addition to
tests/test_template_scripts.py: release automation is its own surface -- version
arithmetic, Conventional Commit parsing, the issue-closure audit, changelog
rendering and the publish workflow -- and it evolves with the release policy rather
than with the template bootstrap scripts. pytest auto-discovers tests/test_*.py.

The highest-value assertions here are the ones covering the issue-closure audit
(SKILL.md rule 3) and the refusal to write or tag when it fails. That is the rule a
human is most likely to skip, so it is the rule most worth pinning mechanically.
"""

import subprocess
import sys
from pathlib import Path

import pytest
import yaml

ROOT_DIR = Path(__file__).parent.parent
SCRIPTS_DIR = ROOT_DIR / 'scripts'
WORKFLOWS_DIR = ROOT_DIR / '.github' / 'workflows'
RELEASE_WORKFLOW = WORKFLOWS_DIR / 'release.yml'
RELEASE_SKILL = ROOT_DIR / '.agents' / 'skills' / 'release-management' / 'SKILL.md'

sys.path.insert(0, str(SCRIPTS_DIR))

from release import (  # noqa: E402
    EXIT_AUDIT_FAILED,
    EXIT_OK,
    EXIT_REFUSED,
    CommitEntry,
    Fragment,
    ReleaseError,
    apply_changelog_release,
    audit_issue_closures,
    bump_version,
    classify_bump,
    collect_referenced_issues,
    curated_breaking_signals,
    expand_curated_coverage,
    extract_changelog_section,
    format_version_tag,
    main,
    parse_commit,
    parse_version_tag,
    read_fragments,
    render_changelog_entries,
    undeclared_breaking_changes,
)

MINIMAL_CHANGELOG = """# Changelog

All notable changes to this project are documented in this file.

## [Unreleased]

### Added

- A curated entry a human wrote by hand (#46).

### Fixed

- _Nothing yet._

[Unreleased]: https://github.com/acme/widget/compare/main...HEAD
"""


def make_commit(subject: str, body: str = '', sha: str = 'abc1234') -> CommitEntry:
    return parse_commit(sha, subject, body)


# ---------------------------------------------------------------------------
# Semantic version arithmetic
# ---------------------------------------------------------------------------

def test_parse_version_tag_accepts_the_repository_tag_format():
    assert parse_version_tag('v1.4.0') == (1, 4, 0)
    # `git describe` output is the only producer, but tolerate a missing 'v'.
    assert parse_version_tag('1.4.0') == (1, 4, 0)
    assert format_version_tag((1, 5, 0)) == 'v1.5.0'


def test_parse_version_tag_rejects_anything_that_is_not_semver():
    for bad in ('v1.4', 'release-1.4.0', 'v1.4.0-rc1', '', 'vX.Y.Z'):
        with pytest.raises(ReleaseError):
            parse_version_tag(bad)


def test_bump_version_applies_semver_reset_rules():
    assert bump_version('v1.4.0', 'patch') == 'v1.4.1'
    assert bump_version('v1.4.0', 'minor') == 'v1.5.0'
    assert bump_version('v1.4.3', 'minor') == 'v1.5.0'
    assert bump_version('v1.4.3', 'major') == 'v2.0.0'


def test_bump_version_rejects_an_unknown_level():
    with pytest.raises(ReleaseError):
        bump_version('v1.4.0', 'epic')


# ---------------------------------------------------------------------------
# Conventional Commit parsing
# ---------------------------------------------------------------------------

def test_parse_commit_extracts_type_scope_and_pull_request_number():
    entry = make_commit('feat(template-sync): ship the drift checker (#95)')

    assert entry.is_conventional
    assert entry.type == 'feat'
    assert entry.scope == 'template-sync'
    assert entry.breaking is False
    assert entry.pull_request == 95
    assert entry.description == 'ship the drift checker'


def test_parse_commit_strips_a_closing_reference_out_of_the_subject():
    """#76's real subject carries '(Closes #52)' before the PR number."""
    entry = make_commit(
        'feat(ci): add PR scope-sprawl CI gate and coding-standards guardrail '
        '(Closes #52) (#76)'
    )

    assert entry.pull_request == 76
    assert entry.issues == (52,)
    assert entry.description == 'add PR scope-sprawl CI gate and coding-standards guardrail'


def test_parse_commit_collects_closing_references_from_the_body():
    entry = make_commit(
        'feat(bootstrap): add verification and dry-run (#89)',
        'Some prose.\n\nCloses #29\nCloses #40\nCloses #29\n',
    )

    assert entry.issues == (29, 40)


def test_parse_commit_marks_non_conventional_subjects():
    """Dependabot merge commits are in the real v1.4.0..HEAD range."""
    entry = make_commit('Merge pull request #25 from acme/dependabot/pip/pytest-9.1.1')

    assert entry.is_conventional is False
    assert entry.type == ''


def test_parse_commit_detects_both_breaking_change_markers():
    assert make_commit('feat(api)!: drop the -y flag').breaking is True
    assert make_commit(
        'refactor(api): rework the flags',
        'BREAKING CHANGE: -y is gone.\n',
    ).breaking is True


# ---------------------------------------------------------------------------
# Bump classification -- propose, never assume
# ---------------------------------------------------------------------------

def test_classify_bump_maps_conventional_types_to_semver_levels():
    assert classify_bump([make_commit('fix(ci): repair the gate (#67)')])[0] == 'patch'
    assert classify_bump([make_commit('feat(ci): add a gate (#67)')])[0] == 'minor'
    assert classify_bump([make_commit('feat(ci)!: replace the gate (#67)')])[0] == 'major'


def test_classify_bump_takes_the_highest_level_in_the_range():
    commits = [
        make_commit('docs: fix a typo (#64)'),
        make_commit('fix(ci): repair the gate (#67)'),
        make_commit('feat(ci): add a gate (#68)'),
    ]

    level, reason = classify_bump(commits)

    assert level == 'minor'
    assert 'feat' in reason


def test_classify_bump_defaults_to_patch_for_a_range_with_no_feat_or_breaking():
    commits = [make_commit('docs: retitle a section (#64)'),
               make_commit('Merge pull request #25 from acme/dependabot')]

    assert classify_bump(commits)[0] == 'patch'


def test_classify_bump_refuses_an_empty_range():
    with pytest.raises(ReleaseError):
        classify_bump([])


# ---------------------------------------------------------------------------
# The issue-closure audit (SKILL.md rule 3)
# ---------------------------------------------------------------------------

def test_collect_referenced_issues_deduplicates_across_commits():
    commits = [
        make_commit('feat(a): one (#89)', 'Closes #29\nCloses #40\n'),
        make_commit('feat(b): two (#90)', 'Closes #29\n'),
        make_commit('fix(c): three (#91)', 'Fixes #12\n'),
    ]

    assert collect_referenced_issues(commits) == (12, 29, 40)


def test_audit_issue_closures_passes_when_every_referenced_issue_is_closed():
    audit = audit_issue_closures((29, 40), lambda number: 'CLOSED')

    assert audit.ok is True
    assert audit.open_issues == ()
    assert audit.unverified == ()


def test_audit_issue_closures_refuses_when_a_referenced_issue_is_still_open():
    """A squash-merge that dropped a 'Closes #N' must stop the release."""
    audit = audit_issue_closures((29, 40), lambda number: 'OPEN' if number == 40 else 'CLOSED')

    assert audit.ok is False
    assert audit.open_issues == (40,)


def test_audit_issue_closures_refuses_when_an_issue_state_cannot_be_verified():
    """Verify, don't assume: an unreachable gh is a refusal, not a pass."""
    audit = audit_issue_closures((29,), lambda number: None)

    assert audit.ok is False
    assert audit.unverified == (29,)


def test_audit_issue_closures_records_an_explicit_skip_as_not_verified():
    audit = audit_issue_closures((29,), lambda number: 'CLOSED', skipped=True)

    assert audit.skipped is True
    assert audit.ok is True
    assert audit.closed == ()


# ---------------------------------------------------------------------------
# Changelog rendering
# ---------------------------------------------------------------------------

def test_render_changelog_entries_groups_by_keep_a_changelog_category():
    commits = [
        make_commit('feat(docs): add the site (#93)'),
        make_commit('fix(bootstrap): require --name (#92)'),
        make_commit('docs: retitle a section (#64)'),
    ]

    rendered = render_changelog_entries(commits)

    assert '### Added' in rendered
    assert '### Fixed' in rendered
    assert '### Changed' in rendered
    assert rendered.index('### Added') < rendered.index('### Changed') < rendered.index('### Fixed')
    assert '- **docs**: add the site (#93)' in rendered
    assert '- **bootstrap**: require --name (#92)' in rendered


def test_render_changelog_entries_links_the_issue_alongside_the_pull_request():
    rendered = render_changelog_entries(
        [make_commit('feat(ci): add a gate (#76)', 'Closes #52\n')])

    assert '(#76, #52)' in rendered


def test_render_changelog_entries_marks_breaking_changes():
    rendered = render_changelog_entries([make_commit('feat(api)!: drop the -y flag (#90)')])

    assert '**Breaking**' in rendered


def test_render_changelog_entries_omits_non_conventional_commits():
    rendered = render_changelog_entries([
        make_commit('feat(a): keep me (#1)'),
        make_commit('Merge pull request #25 from acme/dependabot'),
    ])

    assert 'Merge pull request' not in rendered


def test_apply_changelog_release_promotes_unreleased_into_a_version_section():
    updated = apply_changelog_release(
        MINIMAL_CHANGELOG,
        version='v1.5.0',
        release_date='2026-09-05',
        commits=[make_commit('feat(docs): add the site (#93)')],
    )

    assert '## [1.5.0] - 2026-09-05' in updated
    # The curated entry moves down into the released section, not into a second copy.
    assert updated.count('A curated entry a human wrote by hand (#46).') == 1
    assert updated.index('## [Unreleased]') < updated.index('## [1.5.0]')
    assert updated.index('## [1.5.0]') < updated.index('A curated entry a human wrote by hand')
    assert '- **docs**: add the site (#93)' in updated


def test_apply_changelog_release_emits_one_heading_per_category():
    """Curated and generated entries in the same category share one `### Added`.

    Regression: the first real run against v1.4.0..HEAD rendered the curated block and
    the generated block back to back, producing two `### Added` headings inside one
    release section. MD024 is disabled in .markdownlint-cli2.jsonc, so no linter saw it.
    """
    updated = apply_changelog_release(
        MINIMAL_CHANGELOG,
        version='v1.5.0',
        release_date='2026-09-05',
        commits=[make_commit('feat(docs): add the site (#93)'),
                 make_commit('fix(bootstrap): require --name (#92)')],
    )

    section = updated.split('## [1.5.0]')[1]
    assert section.count('### Added') == 1
    assert section.count('### Fixed') == 1
    # The curated entry and the generated one sit under the same heading.
    assert section.index('A curated entry') < section.index('add the site (#93)')
    assert '### Fixed' not in section[:section.index('add the site (#93)')]


def test_apply_changelog_release_does_not_duplicate_a_curated_entry():
    """A commit already described by hand under [Unreleased] is not restated."""
    updated = apply_changelog_release(
        MINIMAL_CHANGELOG,
        version='v1.5.0',
        release_date='2026-09-05',
        commits=[make_commit('feat(runner): add the Makefile task runner (#46)')],
    )

    assert 'add the Makefile task runner' not in updated
    assert updated.count('(#46)') == 1


def test_expand_curated_coverage_adds_the_pull_requests_that_closed_curated_issues():
    """A curated bullet cites the issue; the squash commit carries only the PR number.

    Regression (#99): the first real run drafted 24 `### Added` bullets -- 7 curated and
    18 generated -- because `- ... (#47)` and `feat(release): ... (#96)` share no number,
    even though PR #96 is what closed issue #47.
    """
    closing_pull_requests = {46: [94], 47: [96]}

    expanded = expand_curated_coverage(
        [46, 47, 93], lambda number: closing_pull_requests.get(number, []))

    assert set(expanded) == {46, 47, 93, 94, 96}


def test_expand_curated_coverage_keeps_the_curated_numbers_when_the_lookup_fails():
    """Offline, or on an old `gh`: expansion degrades to today's number-only matching."""
    assert set(expand_curated_coverage([46, 47], lambda number: None)) == {46, 47}


def test_apply_changelog_release_suppresses_the_commit_that_closed_a_curated_issue():
    """The curated bullet cites #46; PR #94 closed it, so #94 is not restated."""
    updated = apply_changelog_release(
        MINIMAL_CHANGELOG,
        version='v1.5.0',
        release_date='2026-09-05',
        commits=[make_commit('feat(runner): add the Makefile task runner (#94)'),
                 make_commit('feat(docs): add the site (#93)')],
        expand_coverage=lambda numbers: list(numbers) + ([94] if 46 in numbers else []),
    )

    assert 'add the Makefile task runner' not in updated
    # A commit with no curated coverage keeps its generated entry.
    assert 'add the site (#93)' in updated


def test_curated_breaking_signals_names_the_entries_that_read_as_breaking():
    """Two signals: any `### Removed` entry, and any bullet opening "Breaking:"."""
    changelog = MINIMAL_CHANGELOG.replace(
        '### Fixed',
        '### Changed\n\n'
        '- **Breaking**: `--name` is now required (#92).\n'
        '\n'
        '### Removed\n\n'
        '- `bootstrap_template.py` no longer accepts `-y` (#90).\n'
        '  Passing it is now an argparse usage error (#90).\n'
        '\n'
        '### Fixed',
    )

    signals = curated_breaking_signals(changelog)

    assert [category for category, _ in signals] == ['Changed', 'Removed']
    assert 'is now required' in signals[0][1]
    assert 'no longer accepts' in signals[1][1]
    # The wrapped continuation line is part of that one bullet, not a third signal.
    assert len(signals) == 2


def test_curated_breaking_signals_flow_a_wrapped_bullet_into_one_readable_summary():
    """The quoted entry is what the operator judges, so it must not stop mid-sentence.

    The real `### Removed` bullet wraps after ``-y` /`, and quoting only that first line
    read as though the changelog entry itself were malformed. The bullet is flowed into
    one line and trimmed on a word boundary with an ellipsis instead.
    """
    changelog = MINIMAL_CHANGELOG.replace(
        '### Fixed',
        '### Removed\n\n'
        '- **Breaking**: `bootstrap_template.py` no longer accepts `-y` /\n'
        '  `--non-interactive`. The script has never called `input()`, so the flag\n'
        '  suppressed nothing; it was quietly a second trigger for template cleanup,\n'
        '  so `-y` deleted `docs/TEMPLATE_GUIDE.md` without being asked (#90).\n'
        '\n'
        '### Fixed',
    )

    (_, summary), = curated_breaking_signals(changelog)

    # The wrapped continuation is flowed in, so the break is stated in full.
    assert summary.startswith(
        '**Breaking**: `bootstrap_template.py` no longer accepts `-y` / '
        '`--non-interactive`.')
    assert '\n' not in summary
    assert summary.endswith(' ...'), 'a trimmed entry must say so'

    # Trimmed on a word boundary: the kept text is a whole-word prefix of the entry.
    flowed = ('**Breaking**: `bootstrap_template.py` no longer accepts `-y` / '
              '`--non-interactive`. The script has never called `input()`, so the flag '
              'suppressed nothing; it was quietly a second trigger for template cleanup, '
              'so `-y` deleted `docs/TEMPLATE_GUIDE.md` without being asked (#90).')
    kept = summary[:-len(' ...')]
    assert flowed.startswith(kept)
    assert flowed[len(kept)] == ' ', 'the trim must not cut a word in half'


def test_curated_breaking_signals_quote_a_short_entry_whole():
    """Nothing to trim, nothing trimmed -- no ellipsis on an entry that already fits."""
    changelog = MINIMAL_CHANGELOG.replace(
        '### Fixed', '### Removed\n\n- **Breaking**: dropped `-y` (#90).\n\n### Fixed')

    (_, summary), = curated_breaking_signals(changelog)

    assert summary == '**Breaking**: dropped `-y` (#90).'


def test_curated_breaking_signals_ignores_prose_that_merely_says_breaking():
    """Otherwise this file's own note *about* the warning would trigger the warning.

    The marker is a bullet that opens `Breaking:` -- the convention CHANGELOG.md uses --
    not the word appearing anywhere in a paragraph describing something else.
    """
    changelog = MINIMAL_CHANGELOG.replace(
        '- A curated entry a human wrote by hand (#46).',
        '- `release.py` now warns about an undeclared breaking change (#99).')

    assert curated_breaking_signals(changelog) == ()


def test_curated_breaking_signals_ignores_a_section_that_signals_nothing():
    assert curated_breaking_signals(MINIMAL_CHANGELOG) == ()


def test_undeclared_breaking_changes_stays_quiet_when_a_commit_declares_one():
    changelog = MINIMAL_CHANGELOG.replace(
        '### Fixed', '### Removed\n\n- **Breaking**: dropped `-y` (#90).\n\n### Fixed')

    declared = [make_commit('feat(bootstrap)!: drop -y (#92)')]
    undeclared = [make_commit('feat(bootstrap): drop -y (#92)')]

    assert undeclared_breaking_changes(declared, changelog) == ()
    assert len(undeclared_breaking_changes(undeclared, changelog)) == 1


def test_apply_changelog_release_resets_unreleased_and_rewrites_the_link_definitions():
    updated = apply_changelog_release(
        MINIMAL_CHANGELOG,
        version='v1.5.0',
        release_date='2026-09-05',
        commits=[make_commit('feat(docs): add the site (#93)')],
    )

    unreleased_body = updated.split('## [Unreleased]')[1].split('## [1.5.0]')[0]
    assert '_Nothing yet._' in unreleased_body
    assert '(#93)' not in unreleased_body

    assert '[Unreleased]: https://github.com/acme/widget/compare/v1.5.0...HEAD' in updated
    assert '[1.5.0]: https://github.com/acme/widget/releases/tag/v1.5.0' in updated


def test_apply_changelog_release_leaves_a_blank_line_before_the_trailing_block():
    """Regression: the real CHANGELOG.md ends with a commented example block.

    The first real run against v1.4.0..HEAD glued `<!--` straight onto the last
    bullet, where a Markdown parser can read the comment as a continuation of that
    list item. MD032 is disabled in .markdownlint-cli2.jsonc, so no linter saw it.
    """
    changelog_with_trailing_block = MINIMAL_CHANGELOG.replace(
        '[Unreleased]: ',
        '<!--\nExample of a released version:\n\n## [1.0.0] - 2026-01-31\n-->\n\n[Unreleased]: ',
    )

    updated = apply_changelog_release(
        changelog_with_trailing_block,
        version='v1.5.0',
        release_date='2026-09-05',
        commits=[make_commit('feat(docs): add the site (#93)')],
    )

    assert '(#93)\n\n<!--' in updated, (
        "The generated section must end with a blank line before the trailing block"
    )


def test_apply_changelog_release_refuses_a_changelog_with_no_unreleased_heading():
    with pytest.raises(ReleaseError):
        apply_changelog_release(
            '# Changelog\n\nNothing here.\n',
            version='v1.5.0',
            release_date='2026-09-05',
            commits=[make_commit('feat(docs): add the site (#93)')],
        )


def test_extract_changelog_section_returns_only_that_versions_body():
    changelog = (
        '# Changelog\n\n'
        '## [Unreleased]\n\n_Nothing yet._\n\n'
        '## [1.5.0] - 2026-09-05\n\n### Added\n\n- New thing (#93).\n\n'
        '## [1.4.0] - 2026-08-01\n\n### Added\n\n- Older thing (#1).\n'
    )

    section = extract_changelog_section(changelog, 'v1.5.0')

    assert '- New thing (#93).' in section
    assert 'Older thing' not in section
    assert 'Unreleased' not in section


def test_extract_changelog_section_raises_for_a_version_that_was_never_written():
    with pytest.raises(ReleaseError):
        extract_changelog_section('# Changelog\n\n## [Unreleased]\n\n_Nothing yet._\n', 'v9.9.9')


# ---------------------------------------------------------------------------
# End-to-end against a real git repository
# ---------------------------------------------------------------------------

def git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ['git', '-C', str(repo)] + list(args),
        capture_output=True, text=True, check=True, timeout=60,
    )
    return result.stdout.strip()


@pytest.fixture()
def release_repo(tmp_path: Path) -> Path:
    """A throwaway repository with one tag and two Conventional Commits after it."""
    repo = tmp_path / 'repo'
    repo.mkdir()
    git(repo, 'init', '--quiet', '--initial-branch', 'main')
    git(repo, 'config', 'user.email', 'test@example.invalid')
    git(repo, 'config', 'user.name', 'Test')
    git(repo, 'config', 'commit.gpgsign', 'false')

    (repo / 'CHANGELOG.md').write_text(MINIMAL_CHANGELOG, encoding='utf-8')
    git(repo, 'add', 'CHANGELOG.md')
    git(repo, 'commit', '--quiet', '-m', 'chore: seed the changelog')
    git(repo, 'tag', '-a', 'v1.4.0', '-m', 'v1.4.0')

    (repo / 'feature.txt').write_text('one\n', encoding='utf-8')
    git(repo, 'add', 'feature.txt')
    git(repo, 'commit', '--quiet', '-m', 'feat(docs): add the site (#93)\n\nCloses #40\n')

    (repo / 'fix.txt').write_text('two\n', encoding='utf-8')
    git(repo, 'add', 'fix.txt')
    git(repo, 'commit', '--quiet', '-m', 'fix(bootstrap): require --name (#92)')

    return repo


def run_release(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / 'release.py'), '--root', str(repo)] + list(args),
        capture_output=True, text=True, timeout=120,
    )


def test_dry_run_proposes_the_next_version_and_writes_nothing(release_repo: Path):
    changelog = release_repo / 'CHANGELOG.md'
    before = changelog.read_text(encoding='utf-8')

    result = run_release(release_repo, '--dry-run', '--skip-issue-audit')

    assert result.returncode == EXIT_OK, result.stdout + result.stderr
    assert 'v1.4.0' in result.stdout
    assert 'v1.5.0' in result.stdout
    assert changelog.read_text(encoding='utf-8') == before, "--dry-run must touch nothing"
    assert git(release_repo, 'tag', '-l') == 'v1.4.0', "--dry-run must not create a tag"


def test_dry_run_honours_an_explicit_bump_override(release_repo: Path):
    result = run_release(release_repo, '--dry-run', '--skip-issue-audit', '--bump', 'major')

    assert result.returncode == EXIT_OK, result.stdout + result.stderr
    assert 'v2.0.0' in result.stdout


def test_dry_run_warns_when_the_curated_notes_contradict_the_proposed_bump(
        release_repo: Path):
    """Regression (#99): a release with two CLI breaks was proposed as `minor`.

    No commit in the range used `!:` or a `BREAKING CHANGE:` footer, so the classifier
    was right about its inputs -- and the contradiction was sitting in the `### Removed`
    section of the file the script already parses.
    """
    changelog = release_repo / 'CHANGELOG.md'
    changelog.write_text(
        MINIMAL_CHANGELOG.replace(
            '### Fixed',
            '### Removed\n\n'
            '- **Breaking**: `bootstrap_template.py` no longer accepts `-y` (#90).\n\n'
            '### Fixed'),
        encoding='utf-8')

    result = run_release(release_repo, '--dry-run', '--skip-issue-audit')

    assert result.returncode == EXIT_OK, result.stdout + result.stderr
    # Warn, don't guess: the proposal is unchanged and --bump major stays the override.
    assert 'v1.5.0' in result.stdout
    assert 'undeclared breaking change' in result.stdout.lower()
    assert '--bump major' in result.stdout
    assert 'no longer accepts' in result.stdout, "the offending entry must be named"
    # Counted, not merely present: a substring check passes on duplicated output, and a
    # warning printed twice for one entry reads as two findings -- contradicting the
    # "1 change(s)" its own first line reports.
    assert result.stdout.count('Undeclared breaking change') == 1


def test_dry_run_reports_one_warning_per_breaking_entry(release_repo: Path):
    """Two curated entries, one warning block, two named entries -- never a block each."""
    changelog = release_repo / 'CHANGELOG.md'
    changelog.write_text(
        MINIMAL_CHANGELOG.replace(
            '### Fixed',
            '### Removed\n\n'
            '- **Breaking**: `bootstrap_template.py` no longer accepts `-y` (#90).\n'
            '- **Breaking**: `--name` is now required (#92).\n\n'
            '### Fixed'),
        encoding='utf-8')

    result = run_release(release_repo, '--dry-run', '--skip-issue-audit')

    assert result.returncode == EXIT_OK, result.stdout + result.stderr
    assert result.stdout.count('Undeclared breaking change') == 1
    assert 'describes 2 change(s)' in result.stdout
    assert result.stdout.count('   - [Removed]') == 2


def test_dry_run_wraps_a_quoted_breaking_entry_to_the_width_of_its_own_warning(
        release_repo: Path):
    """Quoting more of the entry must not put a 180-column line in the report."""
    changelog = release_repo / 'CHANGELOG.md'
    changelog.write_text(
        MINIMAL_CHANGELOG.replace(
            '### Fixed',
            '### Removed\n\n'
            '- **Breaking**: `bootstrap_template.py` no longer accepts `-y` /\n'
            '  `--non-interactive`. The script has never called `input()`, so the flag\n'
            '  suppressed nothing; it was quietly a second trigger for template cleanup,\n'
            '  so `-y` deleted `docs/TEMPLATE_GUIDE.md` without being asked (#90).\n\n'
            '### Fixed'),
        encoding='utf-8')

    result = run_release(release_repo, '--dry-run', '--skip-issue-audit')

    assert result.returncode == EXIT_OK, result.stdout + result.stderr
    warning = result.stdout[result.stdout.index('⚠'):result.stdout.index('Range    :')]
    assert 'Undeclared breaking change' in warning
    # The whole continuation is quoted, wrapped rather than emitted as one long line.
    assert '`--non-interactive`' in warning
    assert max(len(line) for line in warning.splitlines()) <= 100, (
        'the quoted entry must wrap like the rest of the report')


def test_dry_run_does_not_warn_when_the_bump_is_already_major(release_repo: Path):
    """`--bump major` is the documented override; it resolves the mismatch."""
    changelog = release_repo / 'CHANGELOG.md'
    changelog.write_text(
        MINIMAL_CHANGELOG.replace(
            '### Fixed',
            '### Removed\n\n- **Breaking**: dropped `-y` (#90).\n\n### Fixed'),
        encoding='utf-8')

    result = run_release(release_repo, '--dry-run', '--skip-issue-audit', '--bump', 'major')

    assert result.returncode == EXIT_OK, result.stdout + result.stderr
    assert 'v2.0.0' in result.stdout
    assert 'undeclared breaking change' not in result.stdout.lower()


def test_a_failed_issue_audit_refuses_to_write_the_changelog(release_repo: Path, monkeypatch):
    """The range references #40; a stub gh reporting it OPEN must stop the release."""
    fake_bin = release_repo.parent / 'fakebin'
    fake_bin.mkdir()
    gh_stub = fake_bin / 'gh'
    gh_stub.write_text(
        '#!/bin/sh\n'
        'echo \'{"number": 40, "state": "OPEN", "title": "still open"}\'\n',
        encoding='utf-8',
    )
    gh_stub.chmod(0o755)

    changelog = release_repo / 'CHANGELOG.md'
    before = changelog.read_text(encoding='utf-8')

    env_path = f"{fake_bin}:{subprocess.os.environ.get('PATH', '')}"
    result = subprocess.run(
        [sys.executable, str(SCRIPTS_DIR / 'release.py'), '--root', str(release_repo)],
        capture_output=True, text=True, timeout=120,
        env={**subprocess.os.environ, 'PATH': env_path},
    )

    assert result.returncode == EXIT_AUDIT_FAILED, result.stdout + result.stderr
    assert '#40' in result.stdout + result.stderr
    assert changelog.read_text(encoding='utf-8') == before, (
        "A failed issue-closure audit must not leave a half-written changelog"
    )


def test_prepare_writes_the_changelog_but_never_tags(release_repo: Path):
    result = run_release(release_repo, '--skip-issue-audit')

    assert result.returncode == EXIT_OK, result.stdout + result.stderr
    changelog = (release_repo / 'CHANGELOG.md').read_text(encoding='utf-8')
    assert '## [1.5.0]' in changelog
    assert '- **docs**: add the site (#93, #40)' in changelog
    assert git(release_repo, 'tag', '-l') == 'v1.4.0', (
        "Preparing the changelog must not tag: tagging is a separate, confirmed step"
    )


def test_tagging_refuses_without_confirmation_when_no_human_is_present(release_repo: Path):
    run_release(release_repo, '--skip-issue-audit')
    git(release_repo, 'add', 'CHANGELOG.md')
    git(release_repo, 'commit', '--quiet', '-m', 'docs(release): prepare v1.5.0')

    result = run_release(release_repo, '--tag', '--skip-issue-audit')

    assert result.returncode == EXIT_REFUSED, result.stdout + result.stderr
    assert git(release_repo, 'tag', '-l') == 'v1.4.0'


def test_tagging_refuses_while_the_changelog_is_uncommitted(release_repo: Path):
    run_release(release_repo, '--skip-issue-audit')

    result = run_release(release_repo, '--tag', '--yes', '--skip-issue-audit')

    assert result.returncode == EXIT_REFUSED, result.stdout + result.stderr
    assert git(release_repo, 'tag', '-l') == 'v1.4.0'


def test_confirmed_tagging_creates_an_annotated_tag_and_does_not_push(release_repo: Path):
    run_release(release_repo, '--skip-issue-audit')
    git(release_repo, 'add', 'CHANGELOG.md')
    git(release_repo, 'commit', '--quiet', '-m', 'docs(release): prepare v1.5.0')

    result = run_release(release_repo, '--tag', '--yes', '--skip-issue-audit')

    assert result.returncode == EXIT_OK, result.stdout + result.stderr
    assert 'v1.5.0' in git(release_repo, 'tag', '-l').split()
    assert git(release_repo, 'cat-file', '-t', 'v1.5.0') == 'tag', (
        "Version tags must be annotated, not lightweight"
    )
    assert 'git push origin v1.5.0' in result.stdout, (
        "The push is left to a human; the script must print the exact command"
    )
    # The annotation must come from the committed changelog, not from a fresh
    # re-derivation: by this point [Unreleased] has already been emptied, so
    # re-deriving would annotate the tag with a near-empty section.
    annotation = git(release_repo, 'tag', '-l', '--format=%(contents)', 'v1.5.0')
    assert '- **docs**: add the site (#93, #40)' in annotation
    assert 'A curated entry a human wrote by hand (#46).' in annotation


def test_extract_notes_prints_the_section_the_release_workflow_publishes(release_repo: Path):
    run_release(release_repo, '--skip-issue-audit')

    result = run_release(release_repo, '--extract-notes', 'v1.5.0')

    assert result.returncode == EXIT_OK, result.stdout + result.stderr
    assert '- **docs**: add the site (#93, #40)' in result.stdout
    assert 'Unreleased' not in result.stdout


def test_extract_notes_fails_for_a_version_with_no_changelog_section(release_repo: Path):
    result = run_release(release_repo, '--extract-notes', 'v9.9.9')

    assert result.returncode != EXIT_OK
    assert 'v9.9.9' in result.stdout + result.stderr


def test_release_refuses_when_the_range_is_empty(release_repo: Path):
    git(release_repo, 'tag', '-a', 'v1.5.0', '-m', 'v1.5.0')

    result = run_release(release_repo, '--dry-run', '--skip-issue-audit')

    assert result.returncode == EXIT_REFUSED, result.stdout + result.stderr


def test_main_is_importable_and_returns_an_exit_code(release_repo: Path):
    assert main(['--root', str(release_repo), '--dry-run', '--skip-issue-audit']) == EXIT_OK


# ---------------------------------------------------------------------------
# .github/workflows/release.yml
# ---------------------------------------------------------------------------

def load_workflow(path: Path) -> dict:
    """Parse a workflow, tolerating YAML 1.1 coercion of the `on:` key to True."""
    data = yaml.safe_load(path.read_text(encoding='utf-8')) or {}
    if True in data and 'on' not in data:
        data['on'] = data.pop(True)
    return data


def test_release_workflow_triggers_only_on_version_tag_pushes():
    assert RELEASE_WORKFLOW.exists(), "Expected .github/workflows/release.yml to exist"

    triggers = load_workflow(RELEASE_WORKFLOW).get('on', {})

    assert set(triggers) == {'push'}, (
        "release.yml must run on tag pushes only; a pull_request trigger would try to "
        "publish a release for every PR"
    )
    assert triggers['push'].get('tags') == ['v*']
    assert 'branches' not in triggers['push']


def test_release_workflow_requests_only_the_permission_it_needs():
    workflow = load_workflow(RELEASE_WORKFLOW)

    assert workflow.get('permissions') == {'contents': 'write'}, (
        "Publishing a release needs contents: write and nothing else"
    )


def test_release_workflow_cancels_superseded_runs_like_other_non_required_workflows():
    concurrency = load_workflow(RELEASE_WORKFLOW).get('concurrency', {})

    assert concurrency.get('cancel-in-progress') is True, (
        "release.yml supplies no required status check, so it follows the "
        "security-scan.yml convention rather than ci.yml's"
    )


def test_release_workflow_is_not_a_required_status_check():
    """It runs after merge, so requiring it would deadlock protect-main-branch.json."""
    import json

    ruleset = json.loads(
        (ROOT_DIR / '.github' / 'rulesets' / 'protect-main-branch.json').read_text(encoding='utf-8'))

    contexts = [
        check.get('context')
        for rule in ruleset.get('rules', [])
        if rule.get('type') == 'required_status_checks'
        for check in rule.get('parameters', {}).get('required_status_checks', [])
    ]
    job_names = [
        job.get('name', job_id)
        for job_id, job in load_workflow(RELEASE_WORKFLOW).get('jobs', {}).items()
    ]

    for name in job_names:
        assert name not in contexts, (
            f"release.yml job '{name}' must not be a required status check: it only "
            "runs on a tag push, so a pull request could never satisfy it"
        )


def test_release_workflow_verifies_the_tag_before_publishing():
    """A tag pushed at an arbitrary commit must not silently publish stale notes."""
    text = RELEASE_WORKFLOW.read_text(encoding='utf-8')

    assert 'github.ref_name' in text
    assert 'scripts/release.py --extract-notes' in text, (
        "The workflow must reuse the tested extractor rather than re-implementing "
        "changelog parsing in shell"
    )
    assert 'gh release create' in text
    assert '--verify-tag' in text, (
        "gh release create --verify-tag refuses to invent a tag that does not exist"
    )


def test_release_workflow_checks_out_full_history():
    """`git describe` and tag verification both need more than a shallow clone."""
    jobs = load_workflow(RELEASE_WORKFLOW).get('jobs', {})
    steps = [step for job in jobs.values() for step in job.get('steps', [])]

    checkout = [s for s in steps if str(s.get('uses', '')).startswith('actions/checkout@')]
    assert checkout, "release.yml must check out the repository"
    assert checkout[0].get('with', {}).get('fetch-depth') == 0


# ---------------------------------------------------------------------------
# Cross-references
# ---------------------------------------------------------------------------

def test_release_management_skill_points_at_the_automation():
    skill = RELEASE_SKILL.read_text(encoding='utf-8')

    assert 'scripts/release.py' in skill, (
        "The skill states the policy; it must name the tool that executes it"
    )
    assert '.github/workflows/release.yml' in skill
    assert '--dry-run' in skill


# ---------------------------------------------------------------------------
# Changelog fragments (changelog.d/)
# ---------------------------------------------------------------------------

def write_fragments(root: Path, files: dict) -> Path:
    directory = root / 'changelog.d'
    directory.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (directory / name).write_text(text, encoding='utf-8')
    return directory


def test_read_fragments_orders_by_issue_then_slug_and_makes_bullets(tmp_path: Path):
    write_fragments(tmp_path, {
        'README.md': 'How to write a fragment.\n',
        '12.fixed.md': 'The audit names the open issue.\nIt used to say only "failed".\n',
        '3.added.md': '- A `--dry-run` flag (#3).\n',
        'docs-site.changed.md': 'The docs site builds on Python 3.11.\n',
    })

    fragments = read_fragments(tmp_path)

    assert [f.fragment_id for f in fragments] == ['3', '12', 'docs-site'], (
        'issue-numbered fragments in number order, then slugs; README.md is not a fragment')
    assert [f.category for f in fragments] == ['Added', 'Fixed', 'Changed']
    assert fragments[0].lines == ('- A `--dry-run` flag (#3).',), 'a bullet is kept as written'
    assert fragments[1].lines == ('- The audit names the open issue.',
                                  '  It used to say only "failed".'), (
        'plain text becomes one bullet, continuation lines indented under it')


def test_read_fragments_names_every_fragment_it_cannot_use(tmp_path: Path):
    """A misnamed fragment would land under the wrong heading or be dropped, then deleted."""
    write_fragments(tmp_path, {
        '12.feature.md': 'Not a Keep a Changelog category.\n',
        'Fix-Typo.fixed.md': 'Upper case in the id.\n',
        '4.fixed.md': '   \n',
        '5.added.md': 'This one is fine.\n',
    })

    with pytest.raises(ReleaseError) as raised:
        read_fragments(tmp_path)

    message = str(raised.value)
    for name in ('12.feature.md', 'Fix-Typo.fixed.md', '4.fixed.md'):
        assert name in message
    assert '5.added.md' not in message
    assert 'empty' in message


def test_read_fragments_without_the_directory_is_empty(tmp_path: Path):
    assert read_fragments(tmp_path) == ()


def fragment(name: str, *lines: str) -> Fragment:
    fragment_id, category, _ = name.split('.')
    return Fragment(Path('changelog.d') / name, fragment_id, category.capitalize(), tuple(lines))


def test_apply_changelog_release_merges_fragments_after_the_curated_entries():
    fragments = (
        fragment('92.fixed.md', '- Bootstrap refuses to run without `--name`, which it needs to name the repository.'),
        fragment('docs-site.added.md', '- A documentation site.'),
    )
    commits = [make_commit('fix(bootstrap): require --name (#92)'),
               make_commit('feat(docs): add the site (#93)', sha='def5678')]

    updated = apply_changelog_release(MINIMAL_CHANGELOG, 'v1.5.0', '2026-12-15', commits,
                                      fragments=fragments)
    section = extract_changelog_section(updated, 'v1.5.0')

    added = section[section.index('### Added'):section.index('### Fixed')]
    assert added.index('A curated entry a human wrote by hand') < added.index('A documentation site'), (
        'fragments follow the hand-written [Unreleased] entries')
    assert 'which it needs to name the repository' in section
    assert 'require --name' not in section, (
        "a fragment named after issue #92 covers the commit stamped (#92), as a curated (#92) does")
    assert section.count('### Fixed') == 1
    assert '_Nothing yet._' in updated[:updated.index('## [1.5.0]')], '[Unreleased] is reset'


def test_curated_breaking_signals_read_fragments_too():
    fragments = (fragment('90.removed.md', '- `bootstrap_template.py` no longer accepts `-y`.'),
                 fragment('91.added.md', '- **Breaking**: `--name` is now required.'))

    signals = curated_breaking_signals(MINIMAL_CHANGELOG, fragments)

    assert sorted(category for category, _ in signals) == ['Added', 'Removed']
    assert undeclared_breaking_changes([make_commit('feat: x (#1)')], MINIMAL_CHANGELOG, fragments)
    assert not undeclared_breaking_changes([make_commit('feat!: x (#1)')], MINIMAL_CHANGELOG, fragments)


def test_writing_the_notes_moves_the_fragments_in_and_deletes_them(release_repo: Path):
    directory = write_fragments(release_repo, {
        'README.md': 'How to write a fragment.\n',
        '92.fixed.md': 'Bootstrap refuses to run without `--name`.\n',
        'site.added.md': '- A documentation site, with search.\n',
    })
    git(release_repo, 'add', 'changelog.d')
    git(release_repo, 'commit', '--quiet', '-m', 'docs: changelog fragments')

    dry = run_release(release_repo, '--dry-run', '--skip-issue-audit')
    assert dry.returncode == EXIT_OK, dry.stdout + dry.stderr
    assert 'A documentation site, with search.' in dry.stdout, 'the draft shows the fragments'
    assert (directory / '92.fixed.md').exists(), '--dry-run must delete nothing'

    result = run_release(release_repo, '--skip-issue-audit', '--release-date', '2026-12-15')

    assert result.returncode == EXIT_OK, result.stdout + result.stderr
    changelog = (release_repo / 'CHANGELOG.md').read_text(encoding='utf-8')
    section = extract_changelog_section(changelog, 'v1.5.0')
    assert 'Bootstrap refuses to run without `--name`.' in section
    assert 'A documentation site, with search.' in section
    assert sorted(p.name for p in directory.iterdir()) == ['README.md'], 'promoted fragments are deleted'
    assert 'git add CHANGELOG.md changelog.d' in result.stdout


def test_tagging_refuses_while_a_fragment_is_not_in_the_notes(release_repo: Path):
    """A fragment merged after the notes were written would be left out of the release."""
    result = run_release(release_repo, '--skip-issue-audit', '--release-date', '2026-12-15')
    assert result.returncode == EXIT_OK, result.stdout + result.stderr
    git(release_repo, 'add', 'CHANGELOG.md')
    git(release_repo, 'commit', '--quiet', '-m', 'docs(release): prepare v1.5.0')
    write_fragments(release_repo, {'94.fixed.md': 'Merged after the notes.\n'})
    git(release_repo, 'add', 'changelog.d')
    git(release_repo, 'commit', '--quiet', '-m', 'docs: a late fragment')

    tagged = run_release(release_repo, '--tag', '--yes', '--skip-issue-audit')

    assert tagged.returncode == EXIT_REFUSED, tagged.stdout + tagged.stderr
    assert '94.fixed.md' in tagged.stderr
    assert git(release_repo, 'tag', '-l') == 'v1.4.0', 'nothing was tagged'


def test_the_fragment_hook_applies_the_release_rule(tmp_path: Path):
    """check_changelog_fragments.py must refuse exactly what release.py would stop on."""
    hook = [sys.executable, str(SCRIPTS_DIR / 'check_changelog_fragments.py'), '--root', str(tmp_path)]

    assert subprocess.run(hook, capture_output=True, text=True, timeout=60).returncode == 0, (
        'no changelog.d/ at all is fine')
    write_fragments(tmp_path, {'README.md': 'Explains.\n', '7.fixed.md': 'Fixed it.\n'})
    ok = subprocess.run(hook, capture_output=True, text=True, timeout=60)
    assert ok.returncode == 0, ok.stdout + ok.stderr
    assert '1 changelog fragment(s)' in ok.stdout

    write_fragments(tmp_path, {'7.bugfix.md': 'Wrong category.\n'})
    bad = subprocess.run(hook, capture_output=True, text=True, timeout=60)
    assert bad.returncode == 1
    assert '7.bugfix.md' in bad.stderr
