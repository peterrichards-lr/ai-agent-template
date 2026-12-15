"""Tests for scripts/add_docs_site.py: adding the docs site to a project bootstrapped without it (#236)."""

import subprocess
import sys
from pathlib import Path

import pytest
import yaml

SCRIPTS_DIR = Path(__file__).parent.parent / 'scripts'
sys.path.insert(0, str(SCRIPTS_DIR))

from add_docs_site import TEMPLATE_ROOT, add_docs_site, main, scaffold_files  # noqa: E402
from bootstrap_template import DOCS_SITE_OPT_IN_MARKER  # noqa: E402


def _git(project, *args):
    subprocess.run(['git', *args], cwd=str(project), check=True, capture_output=True,
                   env={'GIT_AUTHOR_NAME': 't', 'GIT_AUTHOR_EMAIL': 't@example.com',
                        'GIT_COMMITTER_NAME': 't', 'GIT_COMMITTER_EMAIL': 't@example.com',
                        'PATH': '/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin'})


def _project(tmp_path, files=None):
    """A committed project bootstrapped without the site: no scaffold, some docs of its own."""
    project = tmp_path / 'project'
    for relpath, text in (files or {'docs/how-to/index.md': '# How-to\n'}).items():
        (project / relpath).parent.mkdir(parents=True, exist_ok=True)
        (project / relpath).write_text(text, encoding='utf-8')
    _git(project if project.exists() else tmp_path, 'init', '-q', str(project))
    _git(project, 'add', '-A')
    _git(project, 'commit', '-qm', 'project')
    return project


def _tree(project):
    return sorted(p.relative_to(project).as_posix() for p in project.rglob('*')
                  if p.is_file() and '.git' not in p.relative_to(project).parts)


def test_the_site_is_copied_and_enabled(tmp_path):
    project = _project(tmp_path)
    assert add_docs_site(TEMPLATE_ROOT, project, 'demo', repo_owner='acme') == 0

    for relpath in scaffold_files(TEMPLATE_ROOT):
        assert (project / relpath).exists(), f"{relpath} was not copied"
    config = (project / 'mkdocs.yml').read_text(encoding='utf-8')
    assert 'site_name: demo' in config
    assert 'site_url: https://acme.github.io/demo/' in config
    workflow = yaml.safe_load((project / '.github/workflows/docs.yml').read_text(encoding='utf-8'))
    triggers = workflow.get('on', workflow.get(True))
    assert 'push' in triggers, "the Pages push trigger must be armed, as --docs-site does"


def test_a_file_the_project_already_has_is_kept(tmp_path, capsys):
    mine = '# My own renderer check\n'
    project = _project(tmp_path, {'scripts/check_docs_rendered.py': mine})
    assert add_docs_site(TEMPLATE_ROOT, project, 'demo') == 0
    assert (project / 'scripts/check_docs_rendered.py').read_text(encoding='utf-8') == mine
    assert "Kept the project's own scripts/check_docs_rendered.py" in capsys.readouterr().out


def test_a_profile_is_applied_and_its_about_page_replacement_is_announced(tmp_path, capsys):
    project = _project(tmp_path, {'docs/about.md': '# Ours\n'})
    assert add_docs_site(TEMPLATE_ROOT, project, 'demo', repo_owner='acme', docs_profile='liferay') == 0
    out = capsys.readouterr().out
    assert (project / 'docs/assets/stylesheets/liferay-blue.css').exists()
    assert "profile replaces docs/about.md" in out and 'git diff docs/about.md' in out


def test_nav_pages_the_project_lacks_are_named(tmp_path, capsys):
    project = _project(tmp_path)
    assert add_docs_site(TEMPLATE_ROOT, project, 'demo') == 0
    out = capsys.readouterr().out
    assert 'docs/tutorials/index.md' in out, "a page `mkdocs build --strict` will refuse must be named"
    assert 'docs/how-to/index.md' not in out, "a page the project has is not missing"


def test_a_dry_run_changes_nothing(tmp_path, capsys):
    project = _project(tmp_path)
    before = _tree(project)
    assert add_docs_site(TEMPLATE_ROOT, project, 'demo', docs_profile='liferay', dry_run=True) == 0
    assert _tree(project) == before
    out = capsys.readouterr().out
    assert '[dry-run] would copy mkdocs.yml' in out and "apply the 'liferay' docs profile" in out


@pytest.mark.parametrize('existing', ['mkdocs.yml', '.github/workflows/docs.yml'])
def test_a_project_that_already_has_the_site_is_refused(tmp_path, existing):
    project = _project(tmp_path, {existing: 'site_name: theirs\n'})
    before = _tree(project)
    assert add_docs_site(TEMPLATE_ROOT, project, 'demo') == 1
    assert _tree(project) == before


def test_the_template_itself_is_refused(tmp_path):
    assert add_docs_site(TEMPLATE_ROOT, TEMPLATE_ROOT, 'demo') == 1


def test_a_dirty_project_is_refused_before_anything_is_copied(tmp_path):
    project = _project(tmp_path)
    (project / 'docs/how-to/index.md').write_text('# Edited, not committed\n', encoding='utf-8')
    before = _tree(project)
    with pytest.raises(SystemExit) as refused:
        add_docs_site(TEMPLATE_ROOT, project, 'demo')
    assert refused.value.code == 1
    assert _tree(project) == before


def test_the_cli_requires_a_target_and_a_name():
    with pytest.raises(SystemExit) as usage:
        main(['--name', 'demo'])
    assert usage.value.code == 2


def test_the_shipped_scaffold_still_carries_the_opt_in_marker():
    """enable_docs_site arms the trigger by this marker; a copy without it could never deploy."""
    assert DOCS_SITE_OPT_IN_MARKER in (TEMPLATE_ROOT / '.github/workflows/docs.yml').read_text(encoding='utf-8')
