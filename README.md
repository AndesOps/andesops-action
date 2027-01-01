<p align="center">
  <img src="assets/banner.svg" alt="AndesOps Action: Terraform reviews in your GitHub pull requests" width="100%">
</p>

<p align="center">
  <a href="https://github.com/AndesOps/andesops-action/actions/workflows/ci.yml"><img src="https://github.com/AndesOps/andesops-action/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI status"></a>
  <img src="https://img.shields.io/badge/version-v0.1.0--alpha.4-f28c38" alt="Version v0.1.0-alpha.4">
  <img src="https://img.shields.io/badge/engine-v0.1.0--alpha.10-134152" alt="AndesOps engine v0.1.0-alpha.10">
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#inputs">Inputs</a> ·
  <a href="#recipes">Recipes</a> ·
  <a href="#security">Security</a> ·
  <a href="https://github.com/AndesOps/andesops-docs/blob/main/docs/github-actions.md">Full guide</a>
</p>

# AndesOps Action

Reviews the Terraform plan of a pull request with [AndesOps](https://github.com/AndesOps/andesops)
and writes the result as a comment: **what changes, what depends on it and what to check**. Later
runs update the same comment.

## What you get

This is part of [a real comment](https://github.com/AndesOps/andesops-labs/pull/9), about a pull
request that renames a virtual network:

> ## AndesOps: HIGH
>
> 2 high · 2 medium · 0 low
>
> ### 🔴 High
>
> **`azurerm_virtual_network.lab`: replace (delete first)**
>
> - Will be replaced and 3 resources depend on it. `AO-RISK-001`
> - **Cause:** name cannot be changed in place.
> - **Check:** Review the resources that depend on it and plan for their interruption.

## Quick start

```yaml
name: Terraform review
on: pull_request

permissions:
  contents: read
  pull-requests: write

jobs:
  review:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with:
          persist-credentials: false
      - uses: hashicorp/setup-terraform@v3
        with:
          terraform_wrapper: false
      # Sign in to your cloud provider here, with read-only access.
      - run: |
          terraform init -input=false
          terraform plan -input=false -out="$RUNNER_TEMP/tfplan"
          terraform show -json "$RUNNER_TEMP/tfplan" > "$RUNNER_TEMP/plan.json"
      - uses: AndesOps/andesops-action@v0.1.0-alpha.4
        with:
          plan: ${{ runner.temp }}/plan.json
```

It needs no account, token or secret of its own. It blocks nothing until you ask for it.

## Inputs

| Input | Default | Meaning |
| --- | --- | --- |
| `plan` | required | Path to the plan as JSON |
| `fail-on` | none | Fail at or above `high` or `medium` [attention](https://github.com/AndesOps/andesops/blob/main/docs/risk-assessment.md) |
| `policy` | none | Path to a [policy file](https://github.com/AndesOps/andesops/blob/main/docs/policy.md) |
| `include-addresses` | `false` | Show resource names |
| `comment` | `true` | Write the review as a pull request comment |
| `opentofu` | `false` | The plan was made by OpenTofu, without `-target` or `-exclude` |
| `name` | none | Separates several reviews in one pull request, such as `dev` and `prod` |
| `github-token` | job token | Used only to write the comment |

## Outputs

| Output | Values |
| --- | --- |
| `attention` | `high`, `medium`, `low` or `none`; empty if the plan is not valid |
| `decision` | `advisory`, `policy_passed`, `blocked_by_policy`, `indeterminate` or `invalid` |

The review is always added to the job summary too.

## Recipes

**Block what is high.** The comment is written first and the step fails afterwards, so the reason
is always visible:

```yaml
        with:
          plan: ${{ runner.temp }}/plan.json
          fail-on: high
```

**Use the rules of your team**, such as "production databases are never deleted":

```yaml
        with:
          plan: ${{ runner.temp }}/plan.json
          policy: andesops.toml
```

There are [policies ready to copy](https://github.com/AndesOps/andesops-docs/blob/main/docs/policies.md).

**Review several environments**, each one with its own comment:

```yaml
        with:
          plan: ${{ runner.temp }}/prod.json
          name: prod
```

**Review a plan made by OpenTofu.** OpenTofu does not record whether a plan is complete, so the
action asks you to say it. Do not use this input if `-target` or `-exclude` limited the plan:

```yaml
        with:
          plan: ${{ runner.temp }}/plan.json
          opentofu: true
```

## How it works

```mermaid
flowchart LR
    A[plan.json] --> B[AndesOps engine<br>exact version]
    B --> C[Comment]
    B --> D[Job summary]
    B --> E{fail-on or policy?}
    E -->|blocked| F[The job fails]
    E -->|passed| G[The job continues]
```

The action has no rules of its own: they belong to the engine.

## Security

- The analysis is offline. The action uses the network only to download the engine from
  `AndesOps/andesops` and to write the comment through the GitHub API.
- The engine is pinned to an exact commit in [`engine.txt`](engine.txt), and Git checks its
  content against it. The same version of the action always runs the same rules.
- Resource names are hidden by default, because everyone who can read the repository can read
  the comment. Attribute values are never shown.
- Keep the plan outside the repository folder, and do not upload it as an artifact.
- Pull requests from forks get a read-only token, so the comment is skipped with a warning and
  the review stays in the job summary. Do not switch to `pull_request_target` to avoid this:
  running Terraform on code from a fork with your credentials lets that code use them.
- Terraform runs code from the pull request, such as providers and external data sources. Give
  the job read-only cloud access.
- A policy file read from the pull request can be weakened by its author. See
  [how to protect it](https://github.com/AndesOps/andesops/blob/main/docs/policy.md#protect-the-policy).

> [!NOTE]
> **Alpha.** It works on Linux runners. Windows and macOS runners, and GitHub Enterprise Server,
> were not tested.

## Help

- The comment does not appear, or something else fails:
  [troubleshooting](https://github.com/AndesOps/andesops-docs/blob/main/docs/troubleshooting.md).
- A warning is wrong, missing or noisy: [open an issue](https://github.com/AndesOps/andesops/issues).

## Development

```bash
ANDESOPS_ENGINE=$(scripts/fetch_engine.sh) python3 -m unittest discover -s tests
```

## License

[Apache License 2.0](LICENSE). You can use, change and share it, also in a company. If you
share it, include the license, keep the notices and say which files you changed. It comes without
warranty.
