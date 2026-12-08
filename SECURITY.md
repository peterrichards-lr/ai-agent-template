# Security Policy & Secret Hygiene Guidelines

`ai-agent-template` is designed for secure AI Agent-assisted software development. This policy outlines vulnerability disclosure procedures, secret scanning quality gates, and automated security practices.

---

## Supported Versions

Only the latest `main` branch and tagged release versions receive security updates and active dependency scanning.

| Version / Branch | Supported | Notes |
| :--- | :--- | :--- |
| `main` | YES | Active development branch |
| Tagged Releases (`v1.x`) | YES | Supported release versions |
| Legacy Branches | NO | Upgrade to latest release |

---

## Reporting a Vulnerability

If you discover a security vulnerability, hardcoded secret, or security flaw in this project:

1. **Do NOT open a public GitHub issue.**
2. Send a private report detailing the vulnerability, impact, and reproduction steps to
   <CONDUCT_EMAIL_PLACEHOLDER>, or open a private advisory via GitHub Private Vulnerability
   Reporting (enable it once under *Settings > Code security > Private vulnerability reporting*).
3. The security team will acknowledge receipt within **48 hours** and provide periodic updates on remediation progress.

---

## Secret Scanning & Prevention Gates

This repository enforces multi-layered pre-commit secret scanning to prevent accidental exposure of API keys, tokens, or credentials:

1. **Local Pre-commit Hook**: Configured with `detect-secrets` and `gitleaks` in `.pre-commit-config.yaml`.
2. **`gh` CLI Authentication**: Requires Fine-Grained Personal Access Tokens (PATs) passed strictly via environment variables (`GH_TOKEN`), never hardcoded in files.
3. **Automated Dependency Audit**: Dependencies are monitored via `.github/dependabot.yml` and pre-commit version hooks.

---

## Static Analysis & Dependency Review

Secret scanning only proves no credential was committed; it says nothing about the code itself. [`.github/workflows/security-scan.yml`](./.github/workflows/security-scan.yml) adds two scanners on every push and pull request:

| Job | Tool | What it catches |
| :--- | :--- | :--- |
| `Semgrep SAST (non-blocking)` | Semgrep OSS (`p/ci`, `p/secrets`, plus the language pack chosen by `scripts/bootstrap_template.py`) | Insecure code patterns, and this project's own rules from [`.semgrep.yaml`](./.semgrep.yaml) |
| `Dependency Review (non-blocking)` | [`actions/dependency-review-action`](https://github.com/actions/dependency-review-action) | Newly introduced dependencies with known vulnerabilities |

Both jobs are **non-blocking by design**: they set `continue-on-error: true` and are deliberately absent from the required status checks in [`.github/rulesets/protect-main-branch.json`](./.github/rulesets/protect-main-branch.json). A newly bootstrapped project must not fail CI on day one because of a finding in a third-party transitive dependency. Once findings are triaged to zero, promote a job by removing its `continue-on-error` and adding its name to the ruleset in the same change.

Semgrep, not CodeQL, is the shipped default: it runs entirely inside the job (so it reports findings in a private repository without GitHub Advanced Security), covers every stack the template bootstraps, and is the only one of the two that supports the project-specific rules in `.semgrep.yaml`. CodeQL remains complementary for public or GHAS-enabled repositories -- enable it via *Settings > Code security > CodeQL analysis > Default setup*, or uncomment the job stub at the foot of the workflow.

Uploading Semgrep results to the **Security** tab, and dependency review itself, both require a public repository or GitHub Advanced Security. Without it the findings are still printed in the workflow job log.

---

## Action Pinning & Update Cooldown

Every `uses:` in [`.github/workflows/`](./.github/workflows) is pinned to a **full 40-character commit SHA**, with the release it corresponds to in a trailing comment:

```yaml
- name: Checkout repository
  uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
```

**Why.** A tag such as `@v7` is mutable: whoever controls the action's repository -- or an attacker who compromises a maintainer account -- can repoint it at different code without publishing anything new. Every workflow that references it then executes that code, with this repository's `GITHUB_TOKEN` and any secrets the job can read, on the next run. This is not hypothetical; it is precisely how the `tj-actions/changed-files` and `reviewdog` compromises reached thousands of repositories. A commit SHA is immutable, so the code that ran yesterday is the code that runs today. Semgrep enforces the rule from the outside via `github-actions-mutable-action-tag`, and the template ships a workflow-pinning test that enforces it from the inside, so wherever that test is kept a regression to a mutable tag fails the test suite rather than merely adding a scanner finding.

**Pinning does not freeze you.** This is the obvious objection, and it is wrong: Dependabot understands SHA pins natively. Its `github-actions` ecosystem updater bumps the SHA *and* rewrites the trailing version comment in the same PR, so the automated weekly bumps in [`.github/dependabot.yml`](./.github/dependabot.yml) continue to work exactly as they did with mutable tags -- the only difference is that each bump is now a reviewable diff instead of a silent substitution.

**Cooldown.** Both ecosystems in `.github/dependabot.yml` declare a `cooldown:` of `default-days: 7`, and `pip` adds `semver-major-days: 14`; Dependabot does not support the `semver-*` keys for `github-actions`, and rejects the whole file if they appear there. Supply-chain compromises are usually detected and the malicious release yanked within hours to days, so a cooldown ensures this repository is never the canary. Security updates raised from a published advisory are *not* delayed by `cooldown:` and still arrive immediately.

**Grouping.** Both ecosystems group their minor and patch updates (`groups:` with `update-types: ["minor", "patch"]`), so a normal week brings one GitHub Actions pull request and one pip pull request rather than one per dependency. The `main` ruleset requires a branch to be up to date before it merges, so every separately merged pull request left the others behind, each needing an update and a fresh CI run in turn. Major updates are not grouped: each arrives as its own pull request, so a breaking release gets its own review and cannot hold up the routine bumps. Grouping changes how updates are batched, not which versions are allowed: `cooldown:` and `ignore:` still apply to every dependency in a group.

### Updating a pin by hand

Resolve the SHA from the upstream repository rather than copying one from a blog post or another workflow:

```bash
# Resolve a tag to the commit it points at
gh api repos/actions/checkout/commits/v7 --jq '.sha'

# Confirm which release that commit is, for the trailing comment
gh api 'repos/actions/checkout/tags?per_page=100' \
  --jq '.[] | select(.commit.sha=="<sha>") | .name'
```

Then update both the SHA and the `# vX.Y.Z` comment together. The commented-out CodeQL job stub at the foot of `security-scan.yml` is pinned too, so uncommenting it does not reintroduce a mutable tag.

---

## Security Best Practices for AI Agents

All AI assistants pairing in this repository MUST follow the security rules in [`AGENTS.md`](./AGENTS.md) and [`.agents/skills/coding-standards/SKILL.md`](./.agents/skills/coding-standards/SKILL.md):

- **No Hardcoded Credentials**: Pass secrets via environment variables or secret managers.
- **Least-Privilege Scopes**: Fine-grained PATs must use minimal repository permissions (`Contents`, `Issues`, `Pull Requests`).
- **Dependencies Verification**: Validate third-party libraries and avoid untrusted dependencies.

<!-- markdownlint-disable MD049 -->
---
*Last Updated: 2026-09-06* | *Last Reviewed: 2026-09-06*
