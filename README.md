# ci-toolkit

Shared CI/CD assets for suanova repositories.

## Layout

- `.github/workflows/repo-agent.yaml` -- reusable comment-driven agent/cherry-pick workflow.
- `scripts/repo_agent/` -- implementation used by the reusable workflow (plus tests in `scripts/tests/`).

## Using the repo-agent workflow

Caller repositories keep a small workflow with the triggers and concurrency
settings, then call the reusable workflow:

```yaml
name: repo-agent

on:
  issue_comment:
    types: [created]
  pull_request_target:
    types: [closed]

permissions: {}

concurrency:
  group: repo-agent-${{ github.event.pull_request.number || github.event.issue.number }}
  cancel-in-progress: false
  queue: max

jobs:
  repo-agent:
    permissions:
      contents: read
      pull-requests: write
      issues: write
      checks: read
    uses: suanova/ci-toolkit/.github/workflows/repo-agent.yaml@main
    secrets:
      SUANOVA_BOT_APP_PRIVATE_KEY: ${{ secrets.SUANOVA_BOT_APP_PRIVATE_KEY }}
      AGENT_LLM_API_KEY: ${{ secrets.AGENT_LLM_API_KEY }}
    with:
      runner_labels: ${{ vars.CI_RUNNER_LABELS || 'ubuntu-latest' }}
      bot_client_id: ${{ vars.SUANOVA_BOT_CLIENT_ID }}
      llm_base_url: ${{ vars.AGENT_LLM_BASE_URL }}
      llm_model: ${{ vars.AGENT_LLM_MODEL }}
```

Repository settings: variables `SUANOVA_BOT_CLIENT_ID`, `AGENT_LLM_BASE_URL`,
`AGENT_LLM_MODEL`, `CI_RUNNER_LABELS` (optional), and secrets
`SUANOVA_BOT_APP_PRIVATE_KEY`, `AGENT_LLM_API_KEY` (optional for cherry-pick only).

## Toolkit refs

The reusable workflow reference in callers (`...@main`) is a static ref because
GitHub Actions does not allow expressions in `uses:`. The scripts checkout is
resolved per run instead:

- Leave `toolkit_ref` empty: the workflow looks for a `suanova/ci-toolkit`
  branch matching the current ref (`github.ref_name`; for `pull_request_target`
  this is the PR base branch, for `issue_comment` the default branch) and falls
  back to `main` when that branch does not exist.
- Set `toolkit_ref` explicitly (tag, branch, or commit SHA) to pin the scripts
  independent of the branch name.

Create toolkit `release-*` branches only when a product line needs a divergent
set of scripts; callers do not have to change at feature freeze.
