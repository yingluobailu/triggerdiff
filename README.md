# Triggerdiff

**Will editing your GitHub Actions triggers make a required check stop running?**

Replay the same push and pull request scenarios against two versions of `.github/workflows`. Triggerdiff shows which workflows changed their run/skip decision, with the branch or path rule that decided it. It reads local files and Git objects. It needs no GitHub login or runner.

```text
'Docs-only PR' / 'ci.yml': runs -> skipped
  before  activity 'opened' allowed; branch 'main': branches[1] 'main'
  after   all 1 path(s) excluded; 'docs/getting-started.md': paths[2] '!docs/**'
'Nested release branch' / 'ci.yml': runs -> skipped
  before  activity 'synchronize' allowed; branch 'releases/2026/december': branches[2] 'releases/**'
  after   branch 'releases/2026/december': no branches pattern matched
2 changed / 5 decisions
```

## Try it

With Python 3.11 or later, clone the repository and install the package in your usual Python environment. Git is needed only for revision-based snapshots and scenarios.

```sh
git clone https://github.com/yingluobailu/triggerdiff.git
cd triggerdiff
python -m pip install .
triggerdiff --before dir:examples/before --after dir:examples/after --cases examples/cases.toml
```

The example change excludes documentation but re-includes the API contract. It also narrows `releases/**` to `releases/*`. Add `--all` to see why an API contract edit and a version tag retain their previous decisions.

## Use it in a repository

Create `.triggerdiff.toml` at your repository root with the changes your team cares about.

```toml
[[case]]
name = "Docs only"
event = "pull_request"
branch = "main"                    # PR target branch
activity = "synchronize"           # defaults to opened
paths = ["docs/install.md"]        # relative to the root, using forward slashes

[[case]]
name = "Everything in this PR"
event = "pull_request"
branch = "main"
base = "origin/main"
head = "HEAD"

[[case]]
name = "Release"
event = "push"
tag = "v1.2.0"
```

Run `triggerdiff` from the root to compare committed workflows at `HEAD` with local edits, including new and deleted files. Compare two commits with `triggerdiff --before origin/main --after HEAD`. If you keep your scenarios on the receiving branch, use `--cases PATH` to select that local file. Sources can also be directories of workflow files using `dir:PATH`.

A scenario uses either explicit `paths` or a `base`/`head` pair. For a pull request the pair is compared from the merge base to the head. For a push to an existing branch it is compared directly. A local rename is represented by its old and new names. Use an explicit path list when you need to preserve the exact changed paths you observed.

## Add the reusable workflow

Save this in `.github/workflows/trigger-replay.yml` in the repository you want to inspect. The replay job handles regular pull requests and pushes to existing branches.

```yaml
name: Replay workflow triggers
on: [pull_request, push]
permissions:
  contents: read
jobs:
  replay:
    uses: yingluobailu/triggerdiff/.github/workflows/replay.yml@v0.7.0
```

Open the Actions run summary to see which workflow decisions changed and why. Set `with: { show-unchanged: true }` on the job to see all decisions. Set `with: { fail-on-change: true }` to fail the job when a decision changes. Invalid input or indeterminate results fail the job even with default inputs.

To enforce a specific outcome, add `expect` under the job's `with` key. Use one `filename=state` per line.

```yaml
with:
  expect: |
    ci.yml=runs
    retired.yml=absent
```

Apply these assertions only to caller events where the outcomes are required. The job checks the candidate snapshot for this event and fails if any expectation is unmet. For example, `ci.yml=runs` fails even when both snapshots already skip it.

The job reads workflow files and Git history in the caller repository. It installs Triggerdiff from the commit that contains the reusable workflow. This integration uses `job.workflow_repository` and `job.workflow_sha` on GitHub.com. [Reusing workflows](https://docs.github.com/en/actions/how-tos/reuse-automations/reuse-workflows) · [Workflow identity context](https://docs.github.com/en/actions/reference/workflows-and-actions/contexts#example-usage-of-job-context-workflow-identity)

## Replay the current pull request

In a workflow triggered by `pull_request`, check out the PR with `fetch-depth: 0` and install Triggerdiff. On a Bash runner, pass GitHub's event file directly.

```sh
triggerdiff --pr-event "$GITHUB_EVENT_PATH" --all
```

On a PowerShell runner, use `triggerdiff --pr-event $env:GITHUB_EVENT_PATH --all`. The event supplies the PR activity, target branch, and base and head commit hashes. Triggerdiff computes the local diff from the merge base to the PR head and compares the workflow snapshots at those same two commits. Base-only changes and working-tree edits stay out of that comparison.

Use `--before` or `--after` to inspect different workflow snapshots against the same PR and file list. For example, pass `--after HEAD` to inspect the checkout's merge commit while keeping the PR's changed paths. `--pr-event` takes a JSON file with the `pull_request` object and `action` field. A missing commit or merge base returns exit 2 with a Git history diagnostic. Run the command from a separate workflow that triggers on the PRs you intend to inspect. [GitHub event file documentation](https://docs.github.com/en/actions/reference/workflows-and-actions/variables#default-environment-variables)

## Replay a push to an existing branch

In a workflow triggered by a push to an existing branch, check out enough history to read both commits. With Bash, run:

```sh
triggerdiff --push-event "$GITHUB_EVENT_PATH" --all
```

The event's `ref` supplies the branch name and its `before` and `after` hashes select both workflow snapshots. The path list compares the two commits directly, including files removed by a force-push when both commits are available locally. A regular GitHub Actions checkout with `fetch-depth: 0` usually has the previous commit. After a force-push you may also need to fetch the old hash. Use an explicit TOML scenario for tag pushes or branch creation and deletion. Replay uses the local Git diff and can return an indeterminate result for events outside its scope. [GitHub push payload](https://docs.github.com/en/webhooks/webhook-events-and-payloads#push) · [GitHub diff rules](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow#git-diff-comparisons)

## Show decisions on the Actions run page

Add this step after checkout and installation. It appends a Markdown table to the run's job summary and preserves the command's exit code.

```yaml
- name: Summarize trigger changes
  shell: bash
  env:
    PYTHONUTF8: '1'
  run: triggerdiff --pr-event "$GITHUB_EVENT_PATH" --markdown >> "$GITHUB_STEP_SUMMARY"
```

The report includes changed and indeterminate decisions, and any expectations that failed. Use `--all` to include unchanged decisions as well. For a local report, redirect `--markdown` to a file. For automation that consumes row data, use `--json`. [GitHub job summary documentation](https://docs.github.com/en/actions/reference/workflows-and-actions/workflow-commands#adding-a-job-summary)

## Require a trigger outcome

Add an `expect` map to any case when a workflow should always run, always skip, or be absent in that scenario. Use a workflow filename under `.github/workflows`.

```toml
[[case]]
name = "Release fix must run CI"
event = "pull_request"
branch = "releases/2026/december"
activity = "synchronize"
paths = ["services/api/hotfix.py"]
expect = { "ci.yml" = "runs" }
```

This bundled demo exits 1. Both snapshots skip the workflow, so the diff shows zero changes, but the candidate violates the expectation.

```sh
triggerdiff --before dir:examples/after --after dir:examples/after --cases examples/expectations.toml
```

Expectations check the `--after` snapshot. Supported values are `runs`, `skipped` (the file exists but its trigger does not match), and `absent` (the file is missing). Use `--all` to show matching expectations. JSON reports include an `expected` field on rows with an expectation. Cases without expectations keep the original comparison behavior.

An unmet expectation exits 1. `--fail-on-change` also exits 1 for any changed decision. Invalid input or indeterminate decisions exit 2, even when an expectation also fails. Run these checks from a workflow that itself always triggers for the PRs you want to guard.

When replaying a GitHub event file, use repeatable `--expect WORKFLOW=STATE` arguments instead of the TOML `expect` map.

```sh
triggerdiff --pr-event "$GITHUB_EVENT_PATH" --expect ci.yml=runs --expect retired.yml=absent
```

## Scope

Triggerdiff evaluates workflow-level `push` and `pull_request` filters. It handles branches, tags, PR activity types, paths, and ordered include/exclude rules. Pushes to tags ignore path filters. A workflow file can be absent from either snapshot. Parse failures and unsupported options are reported as `unknown`.

Rules are evaluated for the event and paths you supply. Job conditions, GitHub permissions, workflow enablement, skip directives, new-branch diff selection and server-side diff timeouts are outside this model. Triggerdiff conservatively reports `unknown` when a path filter needs to inspect 300 or more changes, since GitHub can truncate and order its diff independently. Local scenario output can differ from a hosted run. See the [GitHub trigger documentation](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow) and the [required-check behavior for skipped workflows](https://docs.github.com/en/pull-requests/how-tos/merge-and-close-pull-requests/troubleshooting-required-status-checks#handling-skipped-but-required-checks).

## Development

```sh
python -m pip install -e .
python -m unittest discover -s tests -v
```

If a real workflow behaves differently, open an issue with a small workflow and a single scenario that reproduces it. Include the hosted outcome if you have one.
