# ci-toolkit

Shared CI/CD assets for suanova repositories.

## Layout

- `.github/workflows/repo-agent.yaml` -- reusable comment-driven agent/cherry-pick workflow.
- `scripts/repo_agent/` -- implementation used by the reusable workflow (plus tests in `scripts/tests/`).
- `VERSION_LINE` -- single source of truth for the current CubeStack release line.

## VERSION_LINE

`VERSION_LINE` is maintained here instead of in each repository. Values are
branch-scoped: `main` holds the current line (for example `2.2`), and each
maintenance line has a matching branch here (for example `release-2.1`).
Repository workflows read the file from the branch matching their line.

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
    secrets: inherit
    with:
      toolkit_ref: main
      runner_labels: ${{ vars.CI_RUNNER_LABELS || 'ubuntu-latest' }}
      bot_client_id: ${{ vars.SUANOVA_BOT_CLIENT_ID }}
      llm_base_url: ${{ vars.AGENT_LLM_BASE_URL }}
      llm_model: ${{ vars.AGENT_LLM_MODEL }}
```

Repository settings: variables `SUANOVA_BOT_CLIENT_ID`, `AGENT_LLM_BASE_URL`,
`AGENT_LLM_MODEL`, `CI_RUNNER_LABELS` (optional), and secrets
`SUANOVA_BOT_APP_PRIVATE_KEY`, `AGENT_LLM_API_KEY` (optional for cherry-pick only).
