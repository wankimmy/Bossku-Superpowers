---
name: bosskuai-ci-cd-pipelines
description: "Use when designing, speeding up, or fixing CI/CD pipelines, including GitHub Actions, GitLab CI, matrices, caching, concurrency, required checks, OIDC, artifact promotion, releases, monorepo filters, secrets, and flaky-check policy; use ci-triage to classify a red run."
---

# CI/CD pipelines

For the pipeline itself: shape, speed, gates, secrets, and promotion to production. Not for classifying one red run (`ci-triage`) or the infra/runtime behind it (`bosskuai-devops-iac`).

1. **Read what exists.** List the workflow files' triggers and jobs, get a timing baseline (`gh run list --json name,startedAt,updatedAt,conclusion`, where duration is roughly `updatedAt` minus `startedAt`, or the Actions usage report). Take runtime versions from the project's own files (for example `node-version-file: .nvmrc` in `actions/setup-node`), not typed into the YAML. At work time, check each action's latest release and the runtime it targets, and read the deprecation warnings in the run log. Then map who depends on each workflow: `workflow_call` callers, required check names, environments, secrets and the deploy target it writes to. List them before you edit.
2. **Shape stages by trigger.** PR: lint, typecheck, tests in Docker and build, parallel where practical. Main: repeat the same checks, then deploy the configured environment automatically and smoke test. Use tags for release notes, nightly for long suites and `workflow_dispatch` for manual operations.
3. **Lock permissions and secrets first**: `permissions: contents: read` at workflow level, write scopes only where needed. Pin third-party actions to a commit SHA, use OIDC not long-lived keys, and never let a secret reach a log, fork build, or artifact. Pin runner images too (`runs-on: ubuntu-<version>`, not `ubuntu-latest`; check the current labels in the actions/runner-images README), because `latest` moves under you.
4. **Add the primitives for speed and safety**: a cache keyed on the lockfile hash, `concurrency` + `cancel-in-progress` on PR workflows only, `timeout-minutes` on every job, a path filter so a monorepo skips unaffected packages. Deploy jobs use a concurrency group per environment with `cancel-in-progress: false`: a deploy cancelled halfway through a migration leaves the database half-changed. Rollbacks use the same group name, so they never run beside a deploy. With the default `queue: single`, a newer run cancels an older pending run in that group, so check that a queued rollback was not cancelled.
5. **Wire the merge gate**: stably named required status checks (a rename silently drops protection), branch protection, a merge queue once merges are frequent. Merge only when the required checks are green on the exact head commit, and check again after every push. A `paths:` filter on a workflow that skips reports no check, so its required check blocks the PR for good.
6. **Deploy the tested revision.** By default, pull the tested Git revision over SSH on the VPS and build with Compose. If the project promotes registry images, build once and deploy the tested digest. Gate backward-compatible migrations, run a post-deploy smoke check and rehearse rollback with the previous good SHA or digest. Validate production migrations first against a recent anonymized copy.
7. **Give flakiness a policy**: quarantine with an owner and expiry, count retries as failures, fix the cause instead of sleeps or blanket retries.
8. **Verify.** `actionlint`, then `gh run watch <id> --exit-status`. Confirm no unpinned action, no `pull_request_target` with PR-head checkout, and every deploy has a gate and rollback. Walk the matching edge cases in `reference.md` through the workflow, per shared bar section 3, and name any you did not run.

**Local pre-commit hooks** (JavaScript repos) are a fast first gate, not a replacement for CI. Detect the package manager from the lockfile, then run a staged-files formatter (lint-staged with Prettier, using `--ignore-unknown`) first, and the full typecheck and tests after it. Run tests in Docker. Leave out a typecheck or test line if the repo has no such script, and tell the user. Check the installed Husky version for the init command and hook-file format, create a formatter config only if none exists, and verify by running the staged-files step and making a test commit.

## GitHub Actions template

This example runs the same Docker tests on pull requests and pushes to
`main`. CI deploys automatically after a passing main run. Local agents still
confirm manual deploys with the owner. Protect `main` and require the test job.
Restrict the production environment deployment branches to `main`. In GitHub
environment settings, choose **Selected branches and tags** and add only a
branch rule for `main`. Store `DEPLOY_SSH_KEY` and the other deploy secrets
only in that environment so the branch restriction applies even if a workflow
changes its job condition. Use a restricted deploy account and a separate
read-only Git key on the VPS. Supply a verified `DEPLOY_KNOWN_HOSTS` entry
for the deploy host from a trusted source.

Set the checkout path and smoke URL for the project. Use the same server-side
lock for manual deploys and rollbacks. Configure Compose to run a required
migration once before app startup, or add the repo's approved migration step
under that lock. The action tag below is an offline placeholder. Resolve it
from the official action repository and pin it to its full 40-character commit
SHA before applying the workflow.

```yaml
name: Test and deploy
on:
  pull_request:
  push:
    branches: [main]

permissions:
  contents: read

jobs:
  test:
    runs-on: ubuntu-24.04
    timeout-minutes: 15
    concurrency:
      group: test-${{ github.workflow }}-${{ github.event_name == 'pull_request' && github.ref || github.run_id }}
      cancel-in-progress: ${{ github.event_name == 'pull_request' }}
    steps:
      - uses: actions/checkout@v7 # Replace with a verified full commit SHA.
        with:
          persist-credentials: false
      - run: docker compose -p app-test -f compose.test.yml run --build --rm test
      - if: ${{ always() }}
        run: docker compose -p app-test -f compose.test.yml down -v

  deploy:
    if: github.event_name == 'push' && github.ref == 'refs/heads/main'
    needs: test
    permissions: {}
    runs-on: ubuntu-24.04
    timeout-minutes: 20
    environment: production
    concurrency:
      group: deploy-production
      cancel-in-progress: false
    steps:
      - name: Deploy over SSH
        env:
          DEPLOY_SSH_KEY: ${{ secrets.DEPLOY_SSH_KEY }}
          DEPLOY_HOST: ${{ secrets.DEPLOY_HOST }}
          DEPLOY_USER: ${{ secrets.DEPLOY_USER }}
          DEPLOY_KNOWN_HOSTS: ${{ secrets.DEPLOY_KNOWN_HOSTS }}
          EXPECTED_SHA: ${{ github.sha }}
        run: |
          set -euo pipefail
          umask 077
          ssh_dir="$(mktemp -d)"
          trap 'rm -rf -- "$ssh_dir"' EXIT
          printf '%s\n' "$DEPLOY_SSH_KEY" > "$ssh_dir/key"
          printf '%s\n' "$DEPLOY_KNOWN_HOSTS" > "$ssh_dir/known_hosts"
          unset DEPLOY_SSH_KEY
          ssh -i "$ssh_dir/key" -o IdentitiesOnly=yes -o BatchMode=yes -o ConnectTimeout=15 \
            -o StrictHostKeyChecking=yes -o GlobalKnownHostsFile=/dev/null \
            -o UserKnownHostsFile="$ssh_dir/known_hosts" \
            -- "$DEPLOY_USER@$DEPLOY_HOST" bash -s -- "$EXPECTED_SHA" <<'DEPLOY'
          set -euo pipefail
          exec 9>"$HOME/.app-production-deploy.lock"
          flock -w 30 9
          cd /srv/app/production
          test "$(git branch --show-current)" = main
          test -z "$(git status --porcelain)"
          git fetch origin main
          if [ "$(git rev-parse FETCH_HEAD)" != "$1" ]; then
            echo "A newer main revision is available. Skipping this deploy."
            exit 0
          fi
          echo "Checkout before deploy: $(git rev-parse HEAD)"
          git merge --ff-only "$1"
          test "$(git rev-parse HEAD)" = "$1"
          docker compose up -d --build
          curl -fsS --max-time 10 --retry 5 --retry-connrefused https://app.example.com/healthz
          DEPLOY
```

## GitHub deploy setup

Prefer `gh` for repository and environment setup. If neither the CLI nor API
works, use `orca-computer-use` in the owner's Microsoft Edge session. Transfer
key material straight from its local file into the GitHub secret field. Keep
values out of chat, command arguments and logs. Pause for the owner to complete
2FA before continuing.

If nobody can settle a policy choice, default to the smallest safe rule: required checks on main, no merge queue, zero blanket retries, and say so in one line.

Stack presets, the Actions rules list, secrets detail, and the output template: `reference.md`.

Shared bar for merge gates and release checks: `../../references/checklists/engineering-quality-bar.md`.

Pre-commit hook note adapted in part from misc/setup-pre-commit (skills pack by Matt Pocock, MIT).
