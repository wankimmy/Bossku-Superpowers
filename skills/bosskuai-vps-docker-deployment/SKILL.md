---
name: bosskuai-vps-docker-deployment
description: "Use when deploying Docker workloads to a VPS, including hardening, production Compose, Caddy, Traefik or nginx TLS proxies, registry deploys, low-downtime rollout, migrations, off-box backups, restore drills, monitoring, firewalls, and rollback planning."
---

# BosskuAI VPS Docker Deployment

Use this skill when deploying a Laravel, Nuxt, Node, Go, or multi-service app to a single VPS (or a small pair) with Docker, on Hostinger, Hetzner, DigitalOcean, Linode, or a bare cloud VM.

## How this differs from nearby skills

- **`bosskuai-docker`**: the Dockerfile and Compose files themselves; this skill puts them on a server and keeps them running.
- **`bosskuai-hostinger-hosting`**: Hostinger panel, plans, non-Docker layouts, and compromise recovery; use both when the VPS is Hostinger.
- **`bosskuai-aws-deployment`**: move there when you need managed databases, autoscaling, or compliance boundaries.
- **`bosskuai-devops-iac`**: pipeline and infra principles; this skill is the single-box implementation.
- **`bosskuai-ci-cd-pipelines`**: runs tests and triggers deploys. This skill owns the commands and rollback on the server.

## Mindset

- One box means one blast radius: keep backups off the box, secrets out of images, and the previous good revision recorded.
- Test in CI. Build from the server's Git checkout by default, or use the registry option for immutable images.
- Everything a restore needs (env, compose, volumes, DNS) is written down and tested.
- The proxy owns TLS and exposure; app containers publish nothing to the host.

## Provisioning baseline

1. Ubuntu LTS; `deploy` user with sudo; SSH keys only; `PermitRootLogin no`, `PasswordAuthentication no`.
2. UFW (SSH, 80, 443) and fail2ban; `unattended-upgrades`; swap sized for the plan; `vm.overcommit_memory=1` if Redis runs here.
- UFW does not filter ports Docker publishes (Docker writes its own iptables rules): publish only the proxy, bind anything else to `127.0.0.1:PORT:PORT`, and check exposure from outside the box.
3. Docker CE from the official repository; `deploy` in the `docker` group (this is root-equivalent; treat the user accordingly); daemon `log-driver: json-file` with `max-size`/`max-file`.
4. A dedicated Git key on the server with read-only repo access. Keep it separate from the SSH key used to log into the VPS. Verify and pin the host key for each SSH connection.
5. Know the versions on the box: the Ubuntu release, Docker Engine and Compose (`docker version`, `docker compose version`). Check each support end date live on the vendor's page. After standard security maintenance ends, an Ubuntu LTS gets security fixes only with Ubuntu Pro (ESM). Without Pro, it gets none, even with `unattended-upgrades` on. Check both dates for your release on ubuntu.com/about/release-cycle.

## Compose topology

- One compose project per environment (`/srv/<app>/<env>/`): `compose.yml` + `.env` (`600`) + `overrides` per env.
- Proxy: Caddy (automatic TLS, simplest), Traefik (labels, multi-app), or nginx + certbot. Only the proxy publishes 80/443.
- Services: `app` (php-fpm+nginx image, FrankenPHP/Octane, Node, or Go), `worker` (queue), `scheduler` (`schedule:run` loop or cron container), `db` (named volume, internal network only), `redis`, optional `meilisearch`/`minio`.
- Networks: `edge` (proxy ↔ app) and `internal` (app ↔ db/redis); db and redis never on `edge`.
- Health checks on every service; `restart: unless-stopped`; memory limits on app and db; pinned image tags.
- Stop cleanly: `stop_grace_period` longer than the longest request or job. SIGKILL drops the work in progress, so jobs must be safe to run twice. Run one scheduler replica: two of them fire each due task twice unless the tasks use a shared lock.

## Default deploy over SSH

Confirm manual deploys with the owner before connecting. Use the existing key
for the target VPS through its `~/.ssh/config` Host alias.

```sshconfig
Host app-production
  HostName vps.example.com
  User deploy
  IdentityFile ~/.ssh/app-production
  IdentitiesOnly yes
  StrictHostKeyChecking yes
```

Connect with `ssh app-production`. On the VPS, use the environment's existing
checkout and its read-only Git key. Hold the same exclusive server-side lock
(for example, `flock` on `~/.app-production-deploy.lock`) for manual deploys,
CI deploys and rollbacks. Never use tar or scp to copy release files to the VPS.

1. In the target checkout, confirm clean Git status and the intended branch
   (`main`). Record the previous healthy SHA with `git rev-parse HEAD` and
   set `expected_sha` to the full SHA that passed CI. Fetch, verify and
   fast-forward in order. Stop before Compose if any command fails.

   ```sh
   git fetch origin main &&
     test "$(git rev-parse FETCH_HEAD)" = "$expected_sha" &&
     git merge --ff-only "$expected_sha" &&
     test "$(git rev-parse HEAD)" = "$expected_sha"
   ```

2. Run `docker compose up -d --build`. For schema changes, take the required
   production backup first. Prefer a single Compose migration service that the
   app waits on. If the project uses a separate migration command, follow its
   approved order with the new image and run it once. Keep migrations compatible
   with the previous revision.
3. Check service health and run the smoke check, for example
   `curl -fsS --retry 5 --retry-connrefused https://app.example.com/healthz`.
   Check an authenticated flow, queue processing and service logs when applicable.
4. If needed, roll back under the same lock with
   `git checkout --detach <previous-good-sha>` and
   `docker compose up -d --build`. Repeat the smoke check. Code rollback
   leaves the database at its current schema. Use the agreed recovery plan
   for an incompatible migration. Return to `main` explicitly when ready to
   resume forward deploys.

## Registry images as an option

Use this path when the project already promotes immutable images. Build once in
CI, push a SHA tag or digest, and use it on the VPS to pull the app, worker and
scheduler. Run any gated migration once using that image, then run
`docker compose up -d --wait` with that same version. Run the same smoke and log
checks. To roll back, select the previous SHA tag or digest and run Compose
again. Keep the recent release images available for rollback.

## GitHub deploy setup

Prefer `gh` for GitHub settings and secrets. If neither the CLI nor API works,
use `orca-computer-use` in the owner's Microsoft Edge session. Transfer secrets
from the local key file directly into GitHub's secret input, keeping values out
of chat and logs. Pause for the owner to complete 2FA before continuing.

## Stack notes

- **Laravel**: `route:cache` and `view:cache` at image build; `config:cache` in the container entrypoint at start, once the runtime env exists (at build it bakes build-time values, or secrets if `.env` is in the build context); `storage/` and uploads on a volume; `queue:work --tries=3 --max-time=3600` under compose restart; scheduler as `while true; do php artisan schedule:run; sleep 60; done` or supercronic; Reverb/Horizon as separate services.
- **Nuxt / Node**: run the Nitro/Node server as a non-root user; `NITRO_PORT`, `NUXT_*` runtime config from env; no `pnpm install` at runtime.
- **Go**: static binary on a scratch or distroless image; `GOMEMLIMIT` set to the container limit.
- **Database**: `POSTGRES_*`/`MYSQL_*` from `.env`; tuned `shared_buffers`/`innodb_buffer_pool_size` to the plan; never publish the port.

## Backups and restore

- Nightly `pg_dump -Fc` or `mysqldump --single-transaction` from a sidecar, plus uploads volume, shipped off-box with `restic` or `rclone` to S3-compatible/B2 storage; encrypted; 30-day retention.
- Provider snapshots are for quick rollback, not backups.
- A rollback restores code, not rows. Before a release that changes the schema, take a fresh dump, and write down the reverse step or the restore that undoes what the new version wrote.
- Quarterly restore drill into a scratch VPS: time it, record it in the runbook.

## Monitoring

- External uptime check on the health URL; disk, memory, and container-restart alerts (node exporter + Grafana Cloud, or Uptime Kuma + a cron disk check).
- Check build-cache disk usage with `docker system df`. If needed, prune only older build cache with `docker builder prune --filter 'until=168h'`. Never run a global prune on the deploy host.
- Centralized logs optional (Loki/Vector) once more than one box exists; until then `docker compose logs` with rotation.
- Certificate expiry alert even with auto-renewal.

## Verification

```bash
docker compose config --quiet && docker compose ps
docker compose logs --tail=100 app worker
curl -fsS https://<domain>/healthz
ufw status verbose && sshd -T | grep -Ei 'permitrootlogin|passwordauthentication'
restic snapshots | tail -3        # or the equivalent for your backup tool
```

## Guardrails

- Do not expose database, Redis, or internal services publicly; do not publish their ports.
- Run dependency installs inside Docker builds. Keep host installs out of the deploy path.
- For a database-affecting release, take a fresh backup and record the previous good revision.
- Do not use `latest` tags in production.
- Do not keep secrets in images, compose files, or git; `.env` on the box only, `600`.

## Output format

```text
Target: [provider, plan, OS] - Stack: [services]
Hardening state: [ssh, firewall, fail2ban, updates, docker logging]
Compose topology: [proxy, app, worker, scheduler, db, redis, networks, volumes]
Deploy steps: [SSH → fetch and verify SHA → fast-forward → Compose build and up → smoke check]
Rollback: [previous Git SHA or image digest command]
Backups: [what, where off-box, last restore drill]
Monitoring: [uptime, disk, restarts, cert expiry]
Production blockers: [P0 items]
```

## References

- `../../references/playbooks/bosskuai-vps-docker-deployment-playbook.md`
- `../../references/checklists/vps-docker-deployment-checklist.md`
- `../../references/checklists/docker-checklist.md`
- `../../references/checklists/hostinger-hosting-checklist.md`
- `../../references/checklists/engineering-quality-bar.md`
