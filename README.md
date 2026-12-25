# .github

Default [community health files](https://docs.github.com/en/communities/setting-up-your-project-for-healthy-contributions/creating-a-default-community-health-file)
and fleet-wide repository settings for all `rae004` repositories.

## Fleet settings as code

GitHub has no account-level defaults for repo settings, so this repo holds
them. It is the single source of truth for every repo in `repos.txt`.

| Where | What |
|---|---|
| `repo-defaults/` | The baseline for all repos, as GitHub REST API bodies |
| `repos.txt` | The repos it applies to |
| `scripts/fleet_settings.py` | Compares (`diff`) or pushes (`apply`) the baseline, repo by repo |
| `.github/repo-settings.json` in each repo | Only what differs for that repo |

```
python3 scripts/fleet_settings.py diff     # show drift; exit 1 if any
python3 scripts/fleet_settings.py apply    # push to GitHub (needs repo admin)
python3 -m unittest discover tests
```

`apply` is only ever run by hand. Nothing changes on GitHub when a PR merges.

Dropped connections, rate limits and GitHub server errors are retried up to
five times with exponential backoff and jitter, so one network blip does not
abort a run across every repo. Both commands are safe to run again at any
time.

### What the baseline enforces

- Changes reach the default branch only through a PR (0 approvals).
- Squash or rebase only; linear history; no force-push or deletion.
- A squash commit always takes its message from the PR title.
- Required checks must pass, and the branch must be up to date first.
- No bypass: the rules bind admins too.
- Actions must be pinned to a commit SHA.
- Secret scanning, push protection and Dependabot security updates on.
- Wiki off; branches deleted on merge; auto-merge and "Update branch" on.

`visibility` is deliberately not managed, so an apply can never make a
private repo public.

### Per-repo differences

A repo lists its own differences in `.github/repo-settings.json`. All keys
are optional; any other key is an error.

```json
{
  "required_status_checks": ["lint", "test"],
  "pull_request": { "require_extra_approval_for_unattributed_changes": false },
  "labels": [{ "name": "local-agent", "color": "0075ca", "description": "Hand to local agent" }]
}
```

| Key | Meaning |
|---|---|
| `required_status_checks` | CI job names that must pass. Use the job's `name:`, or its id if it has none |
| `pull_request` | Changes to individual parameters of the baseline's pull-request rule |
| `labels` | Issue labels to keep in place; other labels are left alone |

A repo with no file gets the baseline with no required checks.

Safety guard: a repo that has an old in-repo `.github/repo/` folder and no
`.github/repo-settings.json` is skipped, so the baseline cannot strip its
required checks.

### Common tasks

- **Change a setting for every repo:** edit `repo-defaults/`, merge, run `apply`.
- **Add a required CI job:** add the job and its name in
  `.github/repo-settings.json` in the same PR, merge, run `apply`.
- **Rename or remove a required CI job:** two steps, because a PR cannot
  pass a required check whose job no longer exists under that name.
  1. Remove the old name from `.github/repo-settings.json`, merge, run `apply`.
  2. Rename the job and add the new name to the file, merge, run `apply`.
- **Add a repo:** see "Onboarding a repo" below.

### Onboarding a repo

Four steps, in this order. `rae004/rae-globe-ui` was onboarded this way and
is a working example of every file named here.

1. **Add it to the fleet.** Add `owner/name` to `repos.txt` in a PR here,
   merge, and run `apply`. The repo now has the baseline settings and the
   `Protect Main` ruleset, with no required checks yet.
2. **Open one PR in the repo** with everything below, and merge it. Because
   step 1 came first, this PR already goes through the branch rules, and it
   is not blocked by required checks that do not exist until it lands.

   | File | Contents |
   |---|---|
   | `.github/repo-settings.json` | The names of its CI jobs plus `title / Conventional title` under `required_status_checks`, and every label its `dependabot.yml` names under `labels` |
   | `.github/workflows/release.yml`, `pr-title.yml`, `codeql.yml` | The three callers shown under "Releases", "PR title check" and "Code scanning", pinned to this repo's latest release |
   | `.github/workflows/ci.yml` | Its own lint and test jobs, with every action pinned to a commit |
   | `.github/dependabot.yml` | Its ecosystems plus `github-actions`, with the commit-message prefixes under "Dependabot titles" |
   | `package.json` / `pyproject.toml` | Version `0.0.0`; the version lives in git tags |

3. **Run `apply` again.** This reads the new `.github/repo-settings.json`,
   makes its checks required, and creates its labels.
4. **Check it.** `diff` reports "Fleet matches.", and CI, CodeQL and Release
   have succeeded on the repo's `main`. The first release is then `v0.1.0` if
   the merged PR is titled `feat`, or `v0.0.1` if it is titled `fix` or
   `perf`.

### Rulesets

Each repo has exactly one ruleset, `Protect Main`. A lone ruleset under
another name is renamed in place. Any additional ruleset is reported as
drift with the command to delete it; the script never deletes one.

### Weekly drift audit

`.github/workflows/drift-audit.yml` runs `diff` every Monday and opens (or
comments on) a `fleet-drift` issue here when anything drifted. It can also
be started by hand from the Actions tab.

**Limit:** the audit's token is read-only, and GitHub hides eight
`repository.json` settings from read-only tokens: the three merge methods,
auto-merge, "Update branch", delete-branch-on-merge and the two squash
commit-message settings. The audit lists them as `unverified`. A local
`python3 scripts/fleet_settings.py diff`, run with your own login, checks
all of them.

### Tokens

Three secrets are set on this repo. All three expire and are renewed by
hand.

| Secret | What it is | Used by |
|---|---|---|
| `FLEET_ADMIN_TOKEN` | Fine-grained personal access token, **Administration: read** on all repositories | The weekly drift audit. Once expired, the audit reports errors or `skipped` instead of real results |
| `FLEET_SWEEP_TOKEN` | Fine-grained personal access token on all repositories: **Contents**, **Pull requests**, **Issues** and **Workflows** read and write; **Actions** and **Commit statuses** read | The [dependency sweep](#dependency-sweep): merging, commenting, labelling, pushing fixes |
| `CLAUDE_CODE_OAUTH_TOKEN` | A Claude subscription token from `claude setup-token`, valid one year | The dependency sweep's reviews, which count against that subscription's usage |

Releases and title checks need no token of their own; they run on each
repo's built-in `GITHUB_TOKEN`.

Both personal access tokens have repository access set to all repositories,
so a newly onboarded repo is covered with no change. If that is ever
narrowed to selected repositories, each new repo must be added, or the audit
reports that repo as `skipped` and the sweep fails to list its PRs.

## Checks on this repo

Everything here is shared, so a mistake merged to `main` reaches every repo
as it moves to the next release. Each PR to this repo must pass two required checks:

| Check | What it runs |
|---|---|
| `Lint and test` (`.github/workflows/ci.yml`) | The unit tests, `ruff check`, `ruff format --check` and `actionlint` on the workflows |
| `title / Conventional title` | The same title check every other repo uses |

To run the same checks locally (versions are pinned at the top of `ci.yml`):

```
python3 -m unittest discover tests
uvx ruff@0.17.6 check . && uvx ruff@0.17.6 format --check .
actionlint
```

`tests/test_baseline.py` loads the real files in `repo-defaults/` and
`repos.txt`, so a typo in the baseline fails on the PR instead of part-way
through an `apply`. It also holds the values chosen on purpose: `visibility`
is never managed, nobody bypasses the ruleset, and Actions must be pinned to
a commit. Changing one of those means changing that test too.

`.github/workflows/self-codeql.yml` scans this repo's scripts and workflows
with the shared CodeQL workflow, and `.github/dependabot.yml` keeps the
actions pinned in the shared workflows current.

This repo also releases through its own release workflow
(`.github/workflows/self-release.yml`). Each merge here is therefore a run of
the shared workflow before another repo uses it, and each release is a tag to
go back to if a change breaks releases elsewhere.

## Releases

`.github/workflows/release.yml` is the one release workflow for every repo.
Each PR is squash-merged, so a push to the default branch is one commit; the
workflow tags that commit and publishes a GitHub Release for it. There is no
release PR and no release commit:

```
feat: awesome feature 1   (tag: v0.1.0)
fix: oops                 (tag: v0.1.1)
chore(deps): bump x       (no tag)
```

| Commit type | Release |
|---|---|
| `type!:` or a `BREAKING CHANGE:` footer | major (minor while the repo is on 0.x) |
| `feat` | minor |
| `fix`, `perf` | patch |
| anything else (`chore`, `docs`, `ci`, ...) | none |

- The PR title becomes the squash commit message, so it decides the version.
- Following the SemVer spec, 0.x is initial development: a breaking change
  there bumps the minor. 1.0.0 is only ever cut by hand, with
  `gh release create v1.0.0 --generate-notes`; the workflow carries on from it.
- The biggest change since the last tag wins, so a skipped or failed run is
  picked up by the next one.
- The version lives in git tags only. No file in the repo is bumped, and
  release notes are on the repo's Releases page.
- The rules are `scripts/next_version.py`, tested by
  `tests/test_next_version.py`; the workflow runs those tests before every
  release.
- No file in a repo carries the version. `package.json` and `pyproject.toml`
  are set to `0.0.0`.

A repo opts in with a small caller and chains its own deploy on the `tag`
output:

```yaml
on:
  push:
    branches: [main]

jobs:
  release:
    permissions:
      contents: write
    uses: rae004/.github/.github/workflows/release.yml@<commit> # vX.Y.Z

  deploy:
    needs: release
    if: needs.release.outputs.tag != ''
    # the repo's own deploy, given needs.release.outputs.tag
```

### How repos reference the shared workflows

Every call to a shared workflow is pinned to the commit of a release of this
repo, with the version in a comment:

```yaml
uses: rae004/.github/.github/workflows/release.yml@5bc9b7d39611874852d144fc0bb668eb989bb4e8 # v0.1.0
```

- A change here reaches a repo only when that repo's pin is moved to a
  release that contains it. A bad merge here cannot break every repo at once.
- A change to a shared workflow, or to an action pinned inside one, must
  therefore be titled `feat` or `fix`. A `chore`, `ci` or `docs` title cuts
  no release, so no repo would ever pick the change up.
- To move a repo to a newer release, change the commit and the comment in
  its callers. Each repo's Dependabot config covers `github-actions`, which
  is meant to raise that PR.
- The pin covers the rules as well as the workflow file. The release and
  title workflows fetch `scripts/` from the same commit of this repo that
  they were called at, so a repo on v0.2.1 runs v0.2.1's rules whatever is
  on `main`.
- This repo calls its own shared workflows by local path
  (`./.github/workflows/...`), so it always runs what was just merged.

### PR title check

Because the title decides the version, `.github/workflows/pr-title.yml`
checks that every PR title is a Conventional Commit: `type: subject` or
`type(scope): subject`, with one of `feat`, `fix`, `perf`, `refactor`,
`docs`, `chore`, `test`, `ci`, `build`, `style`, `revert`. It uses the same
rules file as the release workflow and prints what merging would release.

A repo opts in with a caller, and lists the check as required in its
`.github/repo-settings.json`:

```yaml
on:
  pull_request:
    types: [opened, edited, synchronize, reopened]

jobs:
  title:
    uses: rae004/.github/.github/workflows/pr-title.yml@<commit> # vX.Y.Z
```

```json
{ "required_status_checks": ["title / Conventional title"] }
```

### Dependabot titles

Dependabot PRs follow the same rule through each repo's own
`.github/dependabot.yml` (GitHub has no shared one): runtime dependency bumps
are titled `fix(deps)` and cut a patch release, dev-only bumps are
`chore(deps-dev)`, and GitHub Actions bumps are `chore(deps)`.

## Code scanning

`.github/workflows/codeql.yml` is the one CodeQL workflow for every repo. It
sets what is the same everywhere:

- Workflow files are always scanned, on top of the repo's own languages.
- The query set is `security-and-quality`, CodeQL's widest built-in set.
- The CodeQL version, through the actions pinned in the workflow.
- Database migration folders (`**/migrations/versions`,
  `**/alembic/versions`) are not scanned. The migration tool reads the
  variables those files declare, which CodeQL would report as unused.
- The two import-cycle rules (`py/cyclic-import`,
  `py/unsafe-cyclic-import`) are off. Database models with two-way
  relationships import each other by design, and CodeQL reports it however
  the import is written.

A repo passes only the languages its code is written in:

```yaml
on:
  push:
    branches: [main]
  pull_request:
  schedule:
    - cron: "0 9 * * 1"

permissions:
  contents: read

jobs:
  analyze:
    permissions:
      security-events: write
      contents: read
      actions: read
    uses: rae004/.github/.github/workflows/codeql.yml@<commit> # vX.Y.Z
    with:
      languages: '["python", "javascript-typescript"]'
```

Do not list `actions`; it is always added. There is no per-repo CodeQL
config: a path or rule that is noise in one repo is noise in the others, so
it is excluded here (see "Handling alerts"). Results are under each repo's
Security tab.

### Handling alerts

The aim is zero open alerts in every repo, so that a new one always means
something. Each alert gets one of three outcomes:

| Outcome | When | How |
|---|---|---|
| Fix it | The fix is cheap and leaves the code better anyway | A normal PR |
| Dismiss it, with a reason | It is a false alarm and a fix would make the code worse just to satisfy the tool | Dismiss the alert on GitHub as "False positive", "Used in tests" or "Won't fix", with a one-line note saying why |
| Exclude it centrally | A whole category is noise in every repo | Change the shared workflow here, once; never repo by repo |

Do not leave alerts open and ignored: a pile of them hides the one that
matters.

## Dependency sweep

`.github/workflows/dep-sweep.yml` works through every open Dependabot PR in
`repos.txt`, every 15 minutes. No repo carries a workflow for it. The rules
are in `scripts/dep_sweep.py`, and each run's summary lists every PR with
what was done and why.

Most PRs need no judgement and are handled by the script alone:

| A PR that is | Gets |
|---|---|
| A patch or minor bump, required checks green, up to date | Squash-merged |
| Behind `main`, or in conflict | `@dependabot rebase`, and auto-merge so it merges itself once green |
| Still running checks | Left for the next sweep |
| Failing its checks, or a major bump | A review by Claude (below) |
| Labelled `deps-hold` or `deps-reviewing` | Left alone until the label is removed |
| Carrying a commit Dependabot did not write | Left for a person to merge |

A run does not stop after one pass. While a repo has a PR on its way in, the
run looks at that PR every 30 seconds. A PR is on its way in while it is
open, its checks have not failed, and something is still due to happen by
itself: auto-merge is on, its checks are running, or GitHub has not yet
worked out whether it can merge. When that is no longer true the repo gets
its next pass. The run ends when no repo is waiting on anything. Two limits
keep it from running on: a PR that is still being waited on after 15
minutes is listed as stalled and no longer waited for, and after 45 minutes
a run starts nothing new. A dry run is always a single pass.

Dependabot sometimes does not act on a rebase request. A request with no
answer after 15 minutes stops holding its repo: the run, and every later
one, moves on to that repo's next PR. The unanswered PR keeps auto-merge on,
so it still merges if Dependabot rebases it later, and it is asked again
after 24 hours.

Details that decide the edge cases:

- Only a repo's `required_status_checks` count. A failing optional check
  does not hold a merge.
- "Major" is stricter than semver: a minor step below 1.0 and a minor step
  of a Docker tag (`python:3.12` to `3.15`) are both treated as major.
- Each repo moves one PR at a time. Every merge puts the other PRs behind,
  so rebasing them all at once would only re-run CI for nothing.
- A PR with failing checks waits while another PR in its repo is merging.
  A failure they all share (a new advisory failing the audit job) is often
  fixed by one of them, and the rest are judged again after their rebase.
- Dependabot applies each repo's `cooldown` before it opens a PR, so the
  sweep does not check release dates again.

### Reviews by Claude

At most three PRs per sweep go to Claude, through the
[Claude Code GitHub Action](https://code.claude.com/docs/en/github-actions).
Claude reads the PR, its diff, the failed CI logs and the repo's code, and
returns one of:

| Verdict | What the sweep does |
|---|---|
| `merge` | Turns on auto-merge and comments why. Refused unless the required checks are green |
| `fix` | Pushes Claude's change to the PR branch and comments what changed. The sweep never merges that PR afterwards: you do, once CI is green |
| `flag` | Adds `deps-hold` and comments why the bump should not be taken |

Claude gets one attempt per PR. A PR is labelled `deps-reviewing` as it is
handed over, and the label comes off when the verdict has been carried out.
If the review or the step after it fails, the label stays and the PR is not
sent again, so a broken run cannot repeat and use tokens on every sweep;
remove the label to retry. Whatever Claude decides, the PR then waits for
either GitHub's auto-merge or you, so a sweep never loops on the same PR.
When Dependabot replaces a flagged PR with a newer version, the new PR has
no label and is looked at afresh.

What Claude reads is third-party text: release notes, logs and the bumped
code can all contain instructions aimed at it. So:

- Claude has file tools only: no shell, no network and no GitHub token. It
  cannot run the dependency it is reviewing.
- The write token is used on a second machine that runs only this repo's
  script, which checks the verdict before acting: an unknown verdict
  becomes a flag, a change under `.github/` is refused, and `@mentions` in
  Claude's text are disarmed so it cannot give Dependabot commands.
- If a review fails, for instance because the subscription's usage limit
  is reached, the PR keeps its `deps-reviewing` label and nothing else
  about it changes.

Because Claude cannot run commands, it cannot regenerate a lockfile. A bump
that needs one is flagged.

To see what a sweep would do without changing anything, start the workflow
from the Actions tab with **dry_run** ticked, or run it locally with your
own login:

```
DRY_RUN=true python3 scripts/dep_sweep.py triage
```

## Issue templates

- **Local agent task** (`.github/ISSUE_TEMPLATE/local-agent-task.md`) — pre-fills the
  YAML-frontmatter body that [rae-local-agent](https://github.com/rae004/rae-local-agent)'s
  issue poller parses, and applies the `local-agent` trigger label. It appears
  on every repo that has no issue templates of its own. Filing it only does
  something on repos the poller watches (listed in the machine-local
  `repos.yaml`) — those also carry the four `agent-*` labels, synced by
  `rae-local-agent`'s `scripts/polled_repo_labels.py`. On any other repo the
  label doesn't exist and the issue just sits there, unadopted.
