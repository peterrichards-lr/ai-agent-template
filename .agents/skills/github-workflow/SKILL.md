---
name: github-workflow
description: >-
  Standardizes GitHub CLI usage, mandatory issue linking (Closes #<issue>), the PR review feedback loop, repository SEO, and CI run triage.
  Load when managing issues, opening PRs, responding to review comments, or handling CI failures.
---

# Skill: GitHub Workflow & Issue Synchronization

---

## Directives & Rules of Engagement

### 1. Primary Tool Usage (`gh` CLI)
All GitHub interactions MUST use the GitHub CLI (`gh`). Custom Python scripts using raw REST APIs or external libraries for GitHub API access are forbidden.

### 2. Issue Synchronization & Task Linking
- Every Pull Request MUST close a parent GitHub issue. In the PR body, include `Closes #<issue-number>` strictly inside the `## Linked Issue` section.
- Multiple closing references are permitted within `## Linked Issue` (e.g. `Closes #30\nCloses #43`).
- **Positional Anchoring & Negation Trap**: Closing keywords (`closes`, `fixes`, `resolves`) followed by `#<number>` are forbidden in the PR title and outside the `## Linked Issue` section. GitHub's parser ignores English negations (e.g. `does not close #123`, `not fixing #123`), which causes premature, silent issue closure on merge. For non-closing references, use phrases without closing keywords: `part of #123`, `see #123`, `related to #123`, `addresses #123`, or plain `#123`.
- Before creating a PR, verify branch status against main (`git fetch origin main && git log HEAD..origin/main --oneline`).
- Once an implementation plan for that issue is approved (see `reflection-and-planning/SKILL.md` Rule 3), post a concise summary of it as a comment on the issue before starting implementation -- keeps a readable record of what was planned independent of the agent's chat session.

**This is CI-enforced, not just documented here.** The "Verify PR references an issue" step
of the PR Checks workflow (`.github/workflows/pr-checks.yml`) executes `scripts/check_closing_refs.py`,
failing any PR with stray closing keywords or lacking a valid closing reference in `## Linked Issue`
(unless the PR carries the `no-issue-needed` label -- an intentional escape hatch for genuinely
trivial changes). The same job's "Verify PR adds a changelog entry" step requires a
`changelog.d/` fragment (see `release-management/SKILL.md`), waived by the `no-changelog` label.
Prose-only versions of this rule don't reliably get followed -- a sibling
project documented the exact same requirement and then had it skipped on the
next 5 PRs regardless, including by the agent that had just written the
rule. File the issue *before* running `gh pr create`; a CI failure after the
fact just means going back to create one anyway. Once this check has proven
out, add it to the repo's required status checks in branch protection
settings -- that step can't be done from a workflow file alone.

### 3. PR Review & CI Feedback Loop

Opening the PR is the middle of the task, not the end of it. Retrieving the feedback on an open PR takes **two calls, not one** -- they return different data, and neither is a substitute for the other:

```bash
# Review summaries, conversation comments, and CI status.
gh pr view <number> --json reviews,comments,statusCheckRollup

# Inline review threads -- the comments anchored to a file and line.
gh api 'repos/{owner}/{repo}/pulls/<number>/comments'
```

> [!IMPORTANT]
> **Do not "simplify" this back to a single command.** `gh pr view` has
> no field for inline review comments. Its `comments` field is the PR conversation
> timeline and `reviews` is review *summaries* (author, state, top-level body); the
> complete set of review-related `--json` fields is `comments`, `latestReviews`,
> `reviewDecision`, `reviewRequests`, `reviews`, and not one of them carries a `path`
> or a `line`. The `gh api` call is the only source of the `path`, `line` and `body`
> that the "map each comment to the specific file and line" instruction below operates
> on. An agent running just the first command sees a review summary, finds nothing
> anchored to a file, and reports the loop closed while inline comments sit unanswered.
> Pass `<number>` explicitly in both: bare `gh pr view` resolves the PR from the currently checked-out branch, which is not where you are when reviewing someone else's PR.

- **Retrieve feedback directly.** Never ask the user to paste review comments, check names, or CI logs into the chat. The agent has the same `gh` access the human does; asking them to relay it wastes their turn and loses the file/line context. `statusCheckRollup` in the first query is the CI status, so this pair covers both "what did the reviewer say" and "is the build green" -- reach for `gh run list` only to resolve a failing check into a run id.
- **Close the loop on every comment.** Map each comment to the specific file and line it concerns (`path` and `line` from the `gh api` response), state the plan for addressing it, apply the fix, then re-run both queries above and report back which comments were addressed and how. **A review comment left neither actioned nor answered is an open thread, not a resolved one** -- it becomes something the PR author has to chase.
- **Answering counts; silence does not.** Disagreeing with a comment, deferring it to a follow-up issue, or explaining why it does not apply are all legitimate closures -- provided the reasoning is posted on the PR (`gh pr comment`), not just narrated in chat. Only a comment nobody replied to and nobody actioned is unresolved.
- **CI failure analysis and triage.** When `statusCheckRollup` reports a failing check, pull the failed logs first (`gh run view <run-id> --log-failed`) before doing anything else.
  - **Transient infrastructure flake** (runner fault, network error, registry/download timeout, API rate limit, cancelled job): re-run only the failed jobs with `gh run rerun <run-id> --failed`.
  - **Caused by the change**: fix the root cause locally, verify with `make verify`, and push a verified commit; re-running only reproduces the failure.
  - **Never delete a failed run.** Historical failed runs are vital diagnostic evidence cited in issues and PRs; keeping build history intact allows tracking recurrence and flake rates.
  - **Every check failed within seconds, with no steps run: read the annotations before the code.** That pattern is GitHub refusing to start the job, not the change failing: a spent Actions allowance or spending limit ("recent account payments have failed or your spending limit needs to be increased"), or an Actions outage. `gh run view <run-id>` prints the run's annotations; `gh api repos/<owner>/<repo>/check-runs/<check-run-id>/annotations` gives one check's. Do not push "fixes" or re-run repeatedly -- neither can succeed, and every PR will show the same red. Report the block to the human, who owns billing, and say which checks are affected.
- **Actions minutes are a budget on private repositories.** The Free plan includes about 2,000 minutes a month for private repositories, and every job is billed by the **whole minute**, rounded up: a six-second job costs a full minute, on every PR event. When this budget runs out, every check fails as above and anything gated on CI -- merges, deploys, a security fix -- stops. So:
  - Add a small PR gate as a **step** of the existing `PR checks` job in `.github/workflows/pr-checks.yml`, with `if: ${{ !cancelled() }}` so it still reports when an earlier step fails -- not as a new workflow or job.
  - Give non-required scans a `paths-ignore` for changes they cannot be affected by, as `.github/workflows/security-scan.yml` does for documentation, plus a schedule so untouched code is still covered.
  - Measure before cutting: per-job durations from `gh run list` / `gh run view --json jobs` show where the minutes go.

**Interaction with `human-in-the-loop/SKILL.md`**: pushing fixes in response to review is routine and needs no approval gate -- it is cheap and reversible, exactly like opening the PR was. Resolving a reviewer's thread on their behalf is not routine: marking a conversation resolved is the reviewer's own signal that they are satisfied with the answer. Push the fix, reply on the thread, and leave it to the reviewer to close.

### 4. Technical Debt Issue Creation
Tech debt you notice but don't fix as part of the current task must still be tracked -- untracked debt is debt that never gets paid down.

The rule is **one canonical tracker per repo, defaulting to GitHub Issues**: debt lives as a GitHub issue labeled `tech-debt`, and nothing maintains a second registry alongside it (`GEMINI.md` points back here rather than keeping its own list, for exactly this reason). The invariant that earns its keep is *one* place to look, not *which* place -- a repo that genuinely plans in an external tracker follows rule 7 rather than quietly running two lists.

The 10 catalogued categories, mirroring the required `Category` dropdown in `.github/ISSUE_TEMPLATE/tech_debt.yml`, which owns this list: Code Smells, Duplication, Over-complexity, Fragile Coupling, Missing Safety Guards, Missing Tests, Security Hygiene, Deprecated Patterns, Config Drift, Documentation Debt.

Change the dropdown first and this sentence second -- the template's issue-template test fails if they drift apart. Everywhere else links here rather than restating the categories.

Apply this without derailing the task you're actually doing:
- **Don't halt mid-task.** Keep working; log tech debt at a natural checkpoint (before opening your PR is fine) rather than interrupting the current edit the moment you spot something.
- **Dedup first.** Before filing, check for an existing open issue covering the same thing: `gh issue list --label "tech-debt" --search "<keyword>"`. If one exists, comment or `+1` on it instead of creating a duplicate.
- **Batch related findings into one issue.** If a single pass surfaces several instances of the same category (e.g. three duplicated helper functions), file one issue describing the pattern with all instances listed, not one issue per instance.
- **Bar for filing.** File it if it's a real, specific problem you can point at -- not a vague "this area could be cleaner." If you can't say what a future agent should do with it, it's not ready to file yet.

**Filing it: the forms do not enforce themselves over the API.** The issue forms in `.github/ISSUE_TEMPLATE/` validate required fields in GitHub's web UI only; the REST API -- and therefore `gh` -- applies no validation at all. `gh issue create --template` is an interactive prompt, and it is rejected in both non-interactive shapes an agent can reach (verified against `gh` 2.96.0):

```text
$ gh issue create --template tech_debt.yml --title "..." --body "..."
`--template` is not supported when using `--body` or `--body-file`

$ gh issue create --template tech_debt.yml --title "..."     # no TTY
must provide `--title` and `--body` when not running interactively
```

So an agent MUST reproduce the form's shape itself, using the labels from `tech_debt.yml` as the body headings -- an unstructured `--body "[Details, File Path, Proposed Fix]"` blob is what this rule exists to prevent:

```bash
gh issue create --title "Tech Debt: <short title>" --label "tech-debt" --body-file - <<'EOF'
### Category

Duplication

### Location

- `scripts/example.py:42-88`

### Debt Description

<what is wrong and why it is a problem>

### Proposed Remediation

<how a future agent should fix it>
EOF
```

`Category` (verbatim, one of the 10 catalogued values), `Location` and `Debt Description` are the form's required fields; `Proposed Remediation` is optional in the form but nearly always worth filling in. A human at a terminal should prefer the real form, which GitHub does validate: `gh issue create --web --template tech_debt.yml`.

### 5. Fine-Grained PAT & Authentication Setup

To authenticate `gh` CLI commands non-interactively without storing plaintext secrets in repository files:

#### Required Fine-Grained PAT Scopes (Least Privilege)
Create a Fine-Grained Personal Access Token (PAT) scoped strictly to target repositories with the following permissions:
- **`Actions: Read and write`**: Required for listing runs (`gh run list`), viewing logs (`gh run view`), and re-running failed jobs (`gh run rerun`).
- **`Workflows: Read and write`**: Required if the agent modifies or pushes changes to workflow YAML files under `.github/workflows/*.yml`.
- **`Issues: Read and write`**: Required for creating/syncing issues (`gh issue create`) and tech-debt logging.
- **`Pull requests: Read and write`**: Required for opening PRs and linking issue closures (`Closes #<issue>`).
- **`Contents: Read and write`**: Required for branching, committing, and pushing code.

#### Organization Owner Approval Gotcha
For organization-owned repositories, Fine-Grained PATs require explicit **Organization Owner approval** in Organization Settings before access is granted. Token requests will return 403 Forbidden errors until approved.

#### Secure Secret Storage Guidance
Expose the token via `export GH_TOKEN="github_pat_..."` inside non-tracked shell profiles (`~/.zshrc`, `~/.bashrc`), password managers, or CI environment secrets. **NEVER** commit tokens into `.env`, `Makefile`, or tracked codebase files.

#### Expiration & Token Rotation
Expired tokens trigger `401 Unauthorized` errors on `gh` commands. Set calendar reminders to rotate 30/90-day tokens proactively.

### 6. Repository SEO Optimization (Description & Topics Mandate)

To ensure high visibility, search discoverability, and SEO positioning on GitHub:
- Every repository generated from or using this template MUST have a concise, keyword-rich **Repository Description** and appropriate **Topics (Tags)** set.
- Minimum required topic tags: `ai-agent`, `developer-tools`, and the primary language/stack identifier (e.g., `python`, `go`, `rust`, etc.).
- Set or update repository SEO metadata using the `gh` CLI:

  ```bash
  gh repo edit --description "<concise keyword-rich summary>" --add-topic "ai-agent,developer-tools,<language>"
  ```

### 7. External Trackers (The Escape Hatch to Rule 4)

Rule 4's default holds for most repositories. Some genuinely cannot take it: work is planned in a tracker the team does not own or cannot move off -- Jira, Azure Boards, Linear, YouTrack, Shortcut, an upstream vendor's Bugzilla. Three of this template's sibling repositories hit exactly this and each invented a private answer. This is that answer, generalised. The provider is an implementation detail; nothing below is specific to one.

**One canonical tracker still, plus a mirror.** The repo keeps *one* tracker of record and adds a **one-directional mirror** of the external items it cares about. The mirror is not a sync: nothing writes repo state back into the external tracker automatically, because the two systems have different owners and a two-way sync fails silently in whichever direction nobody is watching.

**Which tracker is authoritative for what.** Split by subject, not by convenience -- an item with two owners has none:

| Question | Authoritative source |
| :--- | :--- |
| Does the upstream/planned item exist, and what is its status? | The external tracker |
| What changed in *this* repository, in which PR, in which release? | The repo's canonical tracker (GitHub Issues) |
| What workaround does this codebase carry, and why? | The mirror record, reviewed with the code |

**Shape of the mirror.** Prefer a normal GitHub issue carrying a label named for the tracker (`gh issue create --label jira`), with the external key in the title: the mirror then *is* the canonical tracker, so there is still one place to look, and `gh issue list --label jira` is the whole audit. Use version-controlled Markdown records (e.g. `tracker/open/PROJ-123-short-description.md`) only when the record must be reviewed alongside the code that works around it -- it buys review, and costs a second place to look.

**Referencing external IDs in commits and PRs.** External keys carry no `#`, so GitHub's parser ignores them entirely and rule 2's positional anchoring does not apply:

- **Commits**: put the key in a trailer in the commit body -- `Refs: PROJ-123` -- never in the Conventional Commit subject's type or scope, which is reserved for the change's own classification.
- **PR body**: reference the key in the description, outside `## Linked Issue`, and write `Refs:` or `Relates to`, never a closing keyword. `Closes PROJ-123` closes nothing anywhere and reads as though it did.
- **`## Linked Issue`**: GitHub issue references only. This is the section GitHub's own parser consumes.

**Keeping the two from drifting.** Drift comes from the same fact recorded twice, so record it once:

- The external key is the **only** join key, and it appears in exactly one authoritative field per mirror record (the issue title, or the filename). Never duplicate the external item's prose into a third location -- link to it.
- Before the external ticket exists, open the mirror record with a **placeholder key** (`PROJ-XXXXX`) rather than inventing one, then rename it in place the moment the real key is assigned.
- **Audit on a schedule, and close in one direction**: when the external item is resolved, close the mirror. A mirror record that outlives its external item is the drift, and it is the only kind an audit can catch cheaply.

**The `Closes #N` link gate: GitHub Issues remains mandatory, by design.** `.github/workflows/pr-checks.yml` and `scripts/check_closing_refs.py` understand `Closes #<number>` and GitHub issue URLs, and nothing else. That is deliberate rather than an oversight: the gate exists so that merging a PR *actually closes* the tracked item, and only GitHub's own parser can do that. A configurable ID pattern would let `Closes PROJ-123` satisfy the check while closing nothing -- a gate that validates a string instead of enforcing the outcome it was built for, which is worse than no gate. So a repo whose planning lives elsewhere still opens a GitHub issue per change; make it the mirror record and the cost is a title and a label, not a duplicate backlog. For changes genuinely too trivial for any issue, the existing `no-issue-needed` label is the escape hatch -- there is no need for a second one.

<!-- markdownlint-disable MD049 -->
---
*Last Updated: 2026-12-15* | *Last Reviewed: 2026-09-22*
