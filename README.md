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

## Branching

The toolkit mirrors the product lines when needed:

- `main` serves repositories on `main` (callers use `@main` and `toolkit_ref: main`).
- Release lines get matching `release-*` branches when first needed (for example
  `release-2.1`); callers on that product branch switch both the reusable
  workflow ref and `toolkit_ref` to `release-2.1`. Fixes can be cherry-picked
  from `main` to the release branch as needed.

Keep the two refs aligned so the workflow logic and scripts come from the same
toolkit revision per product branch.
