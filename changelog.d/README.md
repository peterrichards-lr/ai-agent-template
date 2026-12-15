# Changelog fragments

Each change records its changelog entry here, in a file of its own, instead of editing the
`[Unreleased]` section of `CHANGELOG.md`. Branches developed in parallel then never edit the
same lines, so they stop conflicting there.

## Writing a fragment

Name the file `<id>.<category>.md`:

- `<id>` is the issue the change closes, such as `212`, or a short lower-case slug, such as
  `docs-site`, when there is none. A fragment named after an issue covers it in the release
  notes, as a hand-written entry citing `(#212)` does.
- `<category>` is a [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) category in lower
  case: `added`, `changed`, `deprecated`, `removed`, `fixed` or `security`.

Write the entry as you would under `[Unreleased]`: what changed and why it matters, not the
commit subject. One bullet is usual; plain text becomes a bullet. Start a breaking change with
`**Breaking**:`, or file it as `removed`, so `scripts/release.py` warns when no commit declared it.

```markdown
- `scripts/release.py` names the open issue when the audit fails, instead of only saying that
  it failed, so the release can be fixed without searching (#212).
```

## Required on every pull request

The "Verify PR adds a changelog entry" step of the `PR checks` job fails a pull request that
adds no fragment the release can use and does not edit `CHANGELOG.md`. If the change has
nothing for a reader of the release notes -- a CI tweak, a typo, a Dependabot bump, whose entry
the release writes from its commit -- add the `no-changelog` label instead. Bootstrap creates
the label, and Dependabot applies it to its own pull requests.

## What happens at release

`python3 scripts/release.py` gathers the fragments into the new version section, after any
hand-written `[Unreleased]` entries, and deletes them; commit `CHANGELOG.md` and `changelog.d/`
together. `--dry-run` shows the notes and changes nothing, and `--tag` refuses while a fragment
is still waiting. A misnamed or empty fragment stops the release with the file named; the
`changelog-fragments` pre-commit hook catches it earlier, when it is committed.

<!-- markdownlint-disable MD049 -->
---
*Last Updated: 2026-12-15* | *Last Reviewed: 2026-12-15*
