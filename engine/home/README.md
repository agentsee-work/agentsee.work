# The engine's home

The engine runs on the box `infra/` provisions, beside the mail server, as
two containers: the engine, and `cloudflared` holding the tunnel that is the
only way in. Cloudflare Access is the lock on `engine.agentsee.work`: a
one-time code to one of the two addresses, then a passkey. The same tunnel
also carries `see.agentsee.work`, the guest's office, to the same
container without Access; that host's lock is the engine's own code by
email (`../guests.py`). Nothing listens on the box; nothing is in the
security groups; there is no password of ours anywhere.

```
Dockerfile            Python 3.15 and the 1Password CLI. The code is mounted, not baked
docker-compose.yml    engine + cloudflared on a private network; no published port
engine.env.example    /etc/agentsee/engine.env: the service-account token, 0600, not in git
tunnel.env.example    /etc/agentsee/tunnel.env: the tunnel token, 0600, not in git
```

What is declared where:

| | File | Token |
|---|---|---|
| Tunnel, Access application, policy, one-time-code login; the guest host's ingress | `infra/podcast/engine.tf` | the podcast's |
| The `engine.agentsee.work` and `see.agentsee.work` CNAMEs to the tunnel | `infra/dns.tf` | the DNS one |
| The containers | this directory | none |
| The zone's rate-limiting rule on the guest host's sign-in paths | the dashboard, by hand (AGE-115) | none |

The box's own rule applies (`infra/cloud-init.yaml`, `/root/README`):
nothing here is hand-fixed. The engine is a permanent service, so it lives
in `/opt/agentsee`, not `/opt/lab`, and it earns that by being rebuildable
from this repo plus the nightly ledger copy in the archive bucket.

## Once, in dashboards

1. **Zero Trust organisation.** Zero Trust > Settings > Custom Pages: the
   team name. It is the login page (`<team>.cloudflareaccess.com`) and what
   cloudflared checks tokens against. Put it in
   `infra/podcast/terraform.tfvars` as `zero_trust_team` (an identifier;
   committed, like the other tfvars).
2. **Independent MFA**, on at the organisation: Zero Trust > Access
   controls > Access settings, the MFA section: allow Biometrics and
   Security key, set the authentication duration, Save. The application in
   `engine.tf` requires it; the apply fails until this is on. The dashboard
   asks for the account password before a change like this, and an account
   that signs in with GitHub has none until one is set: Forgot Password on
   the login page with the GitHub primary address sets one (Cloudflare's
   documented route; GitHub sign-in keeps working). File it in IT, and turn
   on 2FA for the account so the new password is not a weaker door than
   GitHub's.
3. **The podcast token** (`opentofu-podcast`) grows three account
   permissions: Cloudflare Tunnel > Edit; Access: Apps and Policies > Edit;
   Access: Organizations, Identity Providers, and Groups > Edit. Save the
   edit (Continue to summary > Update token).
4. **1Password service account** for the box. On 1Password.com in a
   browser (not the desktop app), signed in as an owner or administrator:
   Developer in the sidebar > Directory > Other, under Infrastructure
   Secrets Management > Create a Service Account. Name it `Engine`, no
   vault creation, access to **Engineering** only, with read and write
   items (write because the X adapter puts the rotated refresh token back;
   see `engine/publish/x.py`). Or from a terminal signed in to the account:
   `op service-account create Engine --vault Engineering:read_items,write_items`.
   Either shows the token once. File it as `Engine service account` in
   **Security**: it is a standing credential to the whole vault, and losing
   it means minting another, not recovering it.
5. **Engine people**: an API Credential item in Engineering whose
   `credential` is the list of addresses Access lets in, in HCL syntax:
   `["james@…", "abrar@…"]`. `op.env` hands it to tofu as a variable so the
   addresses never enter this public repository.

## The apply, in two roots

```sh
cd infra/podcast
op run --env-file=op.env -- tofu plan      # read it: an IdP, a policy, two apps, a tunnel, its config
op run --env-file=op.env -- tofu apply
op run --env-file=op.env -- tofu output engine_tunnel_id             # → infra/terraform.tfvars
op run --env-file=op.env -- tofu output -raw engine_tunnel_token     # → the vault, "Engine tunnel token"

cd ..
op run --env-file=op.env -- tofu plan      # one CNAME, proxied
op run --env-file=op.env -- tofu apply
```

Every `tofu` command here needs the `op run` wrapper, `output` included:
the state is in R2 and the backend's credentials come from op.env. The
tunnel id is also printed by the apply. The tunnel token identifies this
box's `cloudflared` to Cloudflare. It is not in the state's outputs in
clear (sensitive), and it goes to the box by hand, like the relay password
did.

## On the box

The repository is already at `/opt/agentsee/repo` (the mail runbook put it
there). Then, as root:

```sh
cd /opt/agentsee/repo && git pull
ln -s /opt/agentsee/repo/engine/home /opt/agentsee/engine

install -d -m 0755 /etc/agentsee
install -m 0600 /dev/null /etc/agentsee/engine.env
install -m 0600 /dev/null /etc/agentsee/tunnel.env
$EDITOR /etc/agentsee/engine.env       # OP_SERVICE_ACCOUNT_TOKEN=…   (engine.env.example)
$EDITOR /etc/agentsee/tunnel.env       # TUNNEL_TOKEN=…               (tunnel.env.example)

install -d -m 0750 -o 2001 -g 2001 /var/lib/agentsee-engine

cd /opt/agentsee/engine
docker compose build
docker compose up -d
docker compose logs -f --since 2m
```

The engine's first lines say which ledger it opened and that the worker is
on; `cloudflared`'s say the tunnel registered. A fresh box has no ledger:
the engine creates an empty one, and the posts come from the archive
(below). A rebuilt box restores it first.

Then the passkey, once per person, in a browser:
`https://<team>.cloudflareaccess.com/` (the App Launcher, which the apply
turned on for the same two addresses). Enter the address, enter the code
it emails, open Account > MFA devices > Add an MFA device, choose
Biometrics (Touch ID, Face ID or Windows Hello: the browser's own prompt)
or Security key, and follow it. A lost one is deleted by an administrator
under Team & Resources > Users; there is no "forgot".

Then `https://engine.agentsee.work/`: the address, the code, the passkey.
The screens show who is logged in in the top right, from the header
Cloudflare attaches, which `cloudflared` has already verified.

## The ledger, and the files

The ledger is `/var/lib/agentsee-engine/ledger.sqlite`. The worker copies it
to the archive bucket every night at the hour in `engine/config.json`
(`snapshot_at`), as `engine/ledger-<day>.sqlite` and
`engine/ledger-latest.sqlite`; Health shows the last one. By hand:

```sh
docker compose exec engine op run --env-file=engine/engine.env -- python3 engine/engine.py snapshot
```

Episodes reach the box through the archive too: `stage` puts
`release.json` and `staged.json` in `episodes/<slug>/out/` beside the
files, and the worker finds them there. Every ten minutes it lists the
archive and brings in what is staged and not yet in the ledger: ingest, plan
and the short links in one pass, with a mail to the hosts when it is done
(`engine/README.md`, "How an episode arrives"). Nothing is run over SSH. The
Episodes screen shows each staged episode's state and holds the buttons:
"Look now", "Bring it in" for one that waits on a host, "Set aside", and the
switch. Automatic arrival starts off after the first deploy, so the first
passes only say what they would bring in; turn it on there once.

An episode that is in sends nothing until a host confirms its plan: the
mail links to the episode's page, which shows what confirming will send and
holds "Confirm the plan" (and "Hold the plan" afterwards, to take it back).
Until then the Episodes list says "to confirm" and Health's "Plans to
confirm" row counts it, red from a day before its release.

Deliverables are fetched on demand when an adapter needs one, checked
against the hash the ledger holds, into `/var/lib/agentsee-engine/episodes/`
(a cache; safe to delete).

By hand, should the worker be unable to:

```sh
docker compose exec engine op run --env-file=engine/engine.env -- python3 engine/engine.py arrive --dry-run
docker compose exec engine op run --env-file=engine/engine.env -- python3 engine/engine.py ingest ep2
docker compose exec engine op run --env-file=engine/engine.env -- python3 engine/engine.py plan ep2
docker compose exec -e ENGINE_USER=you@example.com engine python3 engine/engine.py confirm ep2   # read the plan first: this lets it be sent, and records who said so
```

## The release

The hosts sign a version of the release on `/you`, and a signature image is
kept as its strokes alone, one ink on transparent, whatever colour it was
drawn or photographed in (`engine/release.py`). Images kept before that rule
are brought to it once, and a host who cannot reach `/you` is signed by
command; both are recorded in the ledger as done by whoever runs them:

```sh
docker compose exec engine op run --env-file=engine/engine.env -- python3 engine/engine.py release          # the versions, and the images on file
docker compose exec engine op run --env-file=engine/engine.env -- python3 engine/engine.py release normalise
docker compose exec engine op run --env-file=engine/engine.env -- python3 engine/engine.py release sign Abrar   # the image on file onto the latest version
```

`release sign <host> --png /var/lib/agentsee-engine/<file>.png` puts an image
on file first, from a file copied into the data directory, which the
container sees at the same path.

## Rebuilding

Destroy the instance and apply (`infra/README.md`), redo "On the box",
and before `up`:

```sh
docker compose run --rm engine op run --env-file=engine/engine.env -- python3 engine/engine.py restore
```

which fetches `engine/ledger-latest.sqlite` into place (a dated copy with
`--key engine/ledger-YYYY-MM-DD.sqlite`; `--force` over a ledger that
exists). The tunnel token and the service-account token come from the
vault again, and so does the deploy key: redo the box half of "Setting it
up, once" (the user, its authorized_keys line, the sudoers file). The new
box has a new host key, and the deploy job pins the old one, so
`ssh-keyscan -t rsa mail.agentsee.work` goes into `known_hosts` here,
in a PR, before the next merge is expected to deploy. Nothing else is
state.

## Deploying on green

A merge to `main` deploys itself. The Check workflow's deploy job
(`.github/workflows/check.yml`) runs once the suite and Ruff are green: one
SSH connection to the box as the `deploy` user, whose key can run
`deploy-gate.sh` and nothing else (`restrict,command=…` on its
authorized_keys line; sshd ignores whatever the client asked for). The gate
checks the three words the job sends (the commit, who merged, the run's
URL) and runs `deploy.sh` as root, the one command `sudoers-deploy` allows
it. That script fast-forwards `/opt/agentsee/repo` to the commit, which
must be on `origin/main`, and does the least that makes it live: nothing
when the engine reads none of what changed, a restart for code, a recreate
when `engine/engine.env` or the compose file changed, a build and up when
the Dockerfile did. Then it waits for the container's healthcheck
(docker-compose.yml). If the engine is not healthy within a minute, the
checkout goes back to the commit that was running, the container comes
back on it, and the run goes red with the engine's last log lines. The
outcome is written to `/var/lib/agentsee-engine/deploy.json`, and Health
shows it under "Last deploy", beside "Running", the commit the engine
started on. The box's own trail is `journalctl -t agentsee-deploy`.

What still needs a hand: a vault item before a line is added to
`engine/engine.env` (`op run` refuses to start without it, and the deploy
rolls back), and a one-off command a change asks for, like
`release normalise`. A PR says so when it does.

Whoever can push to `main` can run anything as root on the box, through
the deploy; that was already so, since the engine's code runs there.

By hand, as root on the box, the same script:

```sh
cd /opt/agentsee/repo && git fetch -q origin && engine/home/deploy.sh "$(git rev-parse origin/main)"
```

### Setting it up, once

On a workstation, with the vault: a key pair that lives in 1Password, its
private half in the repository's Actions secrets, never on a disk.

```sh
op item create --category "SSH Key" --title "Engine deploy key RSA" --vault Engineering --ssh-generate-key rsa4096
op read "op://Engineering/Engine deploy key RSA/private key?ssh-format=openssh" | gh secret set ENGINE_DEPLOY_KEY --repo agentsee-work/agentsee.work
op read "op://Engineering/Engine deploy key RSA/public key"      # for the box, below
```

On the box, as root, after a `git pull` that has this section:

```sh
useradd --system --create-home --home-dir /var/lib/agentsee-deploy --shell /bin/sh deploy
install -d -m 0700 -o deploy -g deploy /var/lib/agentsee-deploy/.ssh
$EDITOR /var/lib/agentsee-deploy/.ssh/authorized_keys
```

one line, the public key with the gate in front of it:

```
restrict,command="/opt/agentsee/repo/engine/home/deploy-gate.sh" ssh-rsa AAAA… Engine deploy key RSA
```

then

```sh
chown deploy:deploy /var/lib/agentsee-deploy/.ssh/authorized_keys && chmod 0600 /var/lib/agentsee-deploy/.ssh/authorized_keys
install -m 0440 /opt/agentsee/repo/engine/home/sudoers-deploy /etc/sudoers.d/agentsee-deploy && visudo -c
cd /opt/agentsee/engine && docker compose up -d        # the compose file gained the healthcheck
```

The next merge to `main` is the proof: Actions, Check, "Deploy the
engine", and Health's "Last deploy". `known_hosts` here pins the box's host
key, so the job can only be talking to the box; a rebuilt box has a new
one, and "Rebuilding" says what to do.

The code is mounted read-only; the image changes only when the interpreter,
the op CLI or the one Python package (fpdf2, for the release's PDF) should
(`docker compose build`, then `up -d`), which `deploy.sh` does when the
Dockerfile changed. When a change adds a line to `engine/engine.env`, a
restart is not enough: `op run` reads the file at container start, so it is
`docker compose up -d --force-recreate engine` (the script's "recreate"),
and the vault item the new line names must exist first, or `op run`
refuses to start and the log says which reference it could not resolve.

The office's assistant (the Claude API key, `engine/idea.py`) is proved the
same way, with one streamed reply:

```sh
docker compose exec engine op run --env-file=engine/engine.env -- python3 engine/engine.py idea
```

The office's mail credential is proved once, from the box, with a message
to one of your own addresses:

```sh
docker compose exec engine op run --env-file=engine/engine.env -- python3 engine/engine.py mail you@example.com
```

The Linear bridge the same way, with a comment on an issue of yours, which
Linear should show as written by AgentSee Engine:

```sh
docker compose exec engine op run --env-file=engine/engine.env -- python3 engine/engine.py linear AGE-106
```

## Two engines at once

Do not run a second engine against the same vault while this one is up: the
X refresh token is single use, and two refreshers retire each other's
tokens (`engine/publish/x.py`). A workstation engine is for a look at the
screens (`serve --no-worker`), not for publishing, once the box is live.
