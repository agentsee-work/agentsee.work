# Build runbook — mail

Standing the mail server up, in order, with a checkpoint at each phase.

[MAIL-SELFHOST.md](MAIL-SELFHOST.md) is the *spec* — what we're building and
why. This is the *procedure*. [RUNBOOK.md](RUNBOOK.md) stays what it is: how the
existing infrastructure works once it's running.

**Phases 0 and 1 have been executed** — 11 September 2026. Those two are now
transcribed from a real run rather than written from the design, and carry the
things that actually went wrong.

**Phase 2 and the rebuild path were executed on 24 October 2026**, when the
instance was replaced to pick up a corrected cloud-init. Phase 2 and the new
[Rebuilding the box](#rebuilding-the-box) section are now transcribed from that
run. **Phases 3 onward are still written from the design** — expect to correct
them as you go, and **correct them in this file as you do**, because a runbook
that drifts from reality is worse than none: it gets trusted.

## Before you start

### Accounts

| Account | State | Notes |
|---|---|---|
| Cloudflare | ✅ have | Zone, R2, Pages |
| GitHub | ✅ have | `agentsee-work` org |
| 1Password | ✅ Business, vaults created | [CREDENTIALS.md](CREDENTIALS.md) — the second Owner is still outstanding, and `op run` needs the three Engineering items to exist |
| **Infomaniak** | needed | Payment card. Public Cloud, not the hosted mail — see below |
| **SMTP2GO** | needed | Free tier, no card. The outbound relay — see below |
| healthchecks.io | needed | Free. **Two** checks — one per backup repository |
| Swiss Backup | ✅ 1 TB bought | Primary backup target. S3 protocol, not Swift |
| Cal.com | later | Free tier. Guest booking, not on this path |

### The host is Infomaniak Public Cloud

**Public Cloud**, their OpenStack IaaS — not kSuite, which is the hosted-mail
product this build exists instead of. Same company, different thing, and it is
easy to sign up for the wrong one.

Chosen over Hetzner on conduct rather than technology, and it costs roughly
£15–30/year more. The reasoning is in
[MAIL-SELFHOST.md](MAIL-SELFHOST.md#why-infomaniak-and-why-that-costs-more).

**Outbound port 25 is blocked by default**, openable by a support request. We
never need it: nothing is ever sent direct-to-MX, and the relay is reached on
8465. Don't file the request — an unused open port is only a liability.

✅ **Inbound 25 reaches the instance** — tested 11 September 2026, no support
ticket required. Their docs describe the block as *outgoing* without saying
anything about ingress, and an MX is port 25 or nothing, so this had to be
settled before building. It can be settled in five seconds:

```sh
probe() { timeout 8 bash -c "exec 3<>/dev/tcp/mail.agentsee.work/$1"; \
          echo "$1 -> rc=$?"; }
probe 8080   # control: NOT in any security group
probe 25     # the question
```

**Calibrate it, don't just run it.** A bare "connection refused" on 25 proves
nothing on its own — it looks the same whether the port is open with nothing
listening or you mistyped the host. The control is what makes it an answer:

| Result | Means |
|---|---|
| timeout, ~8s (`rc=124`) | packet dropped — filtered. This is what 8080 does |
| `Connection refused`, ~100ms | packet **reached the host**, which replied RST |

25 refuses as fast as 443 and 993 do, so it is reachable and merely has nothing
listening yet. Same method as the handle checks in [SOCIAL.md](SOCIAL.md):
without a known-blocked control, the result is a guess.

**Public Cloud is a separate product to order**, not something the account has
by default, and **projects live inside an ordered Public Cloud** — which is why
there is no mention of projects anywhere until you have one. Verifying your
identity gets you an Infomaniak account; it does not get you a project.

At `manager.infomaniak.com`, find the Public Cloud product section and use the
button to order one. The listing then gives each Public Cloud a tree icon that
opens its projects page, and an arrow that opens the OpenStack Horizon
dashboard directly.

This is the only part of the build done by hand, and it is the tenancy rather
than the server — see [infra/README.md](../infra/README.md#the-tenancy-is-clicked-the-vps-is-not).

#### The create-project form, field by field

| Field | Put in | Why |
|---|---|---|
| Project name | `agentsee` | Not `agentsee-mail`. The box is also the lab, and a project is a tenancy boundary — leaving the name generic keeps `client-<name>` projects available later without this one looking misnamed |
| Access description | `opentofu` | The `PCU-` name itself is generated and not editable. The description is the only place to record what the credential is *for*, and a second one will eventually exist for console access |
| Password | **Create now** | Not "send procedure" |

**Create now, not the emailed form.** The emailed link is one more step and it
is the step that gets left unread — and the PCU password is the credential the
entire apply depends on.

⚠ **Put the password in the vault before submitting the form.** Generate it in
1Password, save the `Infomaniak Public Cloud` item in **Engineering**, *then*
paste it into the browser. Generate it in the browser first and a mistyped copy
means a password reset rather than a correction. The `username` and `project`
fields of that item do not exist yet; add them from `clouds.yaml` afterwards.

The rules are ≥8 characters with an upper, a lower, a digit and a symbol.
1Password's generator clears that comfortably — check the generated string
actually contains all four classes, because a random 32-character password can
legitimately come out with no digit.
Nothing about the box is created this way.

Creating the project mints an OpenStack user named `PCU-XXXXXXX` — auto-
generated, not editable — and the project itself gets `PCP-XXXXXXX`.

⚠ **Set the user's password during that wizard**, and understand what it is:
the PCU user has its **own** password, unrelated to the Infomaniak account you
just signed into. This is the step people skip, because the wizard also offers
to email a link instead and an email is easy to leave unread. If it was skipped,
the manager will re-send it.

Then in the manager, open the project's **user management** section, pick
**clouds.yaml**, choose region `dc3-a`, and Download — but **don't save it to
disk**. Read three values out of it and put them in an `Infomaniak Public Cloud`
item in the **Engineering** vault:

| Vault field | From clouds.yaml | Looks like |
|---|---|---|
| `username` | `username` | `PCU-XXXXXXX` |
| `password` | `password` | the PCU password you set |
| `project` | `project_name` | `PCP-XXXXXXX` |

`infra/op.env` resolves those three at apply time, which is why there is no
credentials file left anywhere to leak or forget to `chmod`. Everything else in
that file — auth URL, region, both domains — is already in `op.env` and matches.

⚠ **SMTP2GO refuses free email addresses at signup** — but only at signup. Use
any address their form accepts, then change the account email to a **personal**
one afterwards, which they allow. That satisfies the rule that nothing in mail's
recovery path may depend on mail, and leaves nothing to maintain. See
[CREDENTIALS.md](CREDENTIALS.md#when-a-vendor-refuses-a-free-email-address).

**The relay is SMTP2GO.** Free tier is 1,000/month with no card, which two
people's correspondence will not approach. It was chosen over AWS SES because
SES starts in a sandbox and leaving it needs a support request reviewed by a
human — no API, no timebox — which put an unbounded wait on the critical path.

SES is cheaper per message and the better answer at volume. Moving to it later
is one `MtaRoute` object plus a DNS change. Don't buy the heavier signup before
there is volume to justify it.

⚠ **Verifying the sender domain is a manual step and it matters.** SMTP2GO has
no OpenTofu provider, so adding the domain and copying its three CNAMEs back
into `terraform.tfvars` is done by hand. Skip it and mail still sends — signed
as `smtp2go.com` rather than as us. Nothing appears wrong until `p=reject`, at
which point our own mail is silently discarded.

### The bootstrap is not actually blocked

Creating these needs an email address, and we're building email. But **inbound
already works**: Cloudflare Email Routing forwards `@agentsee.work` today. It
receives fine — it only can't *send*. So verification links arrive now.

Set up `accounts@agentsee.work` fanned to both of us before anything else
(step 1 of [SOCIAL.md](SOCIAL.md)), and use it for signups.

### ⚠ Except for the accounts mail depends on

**Infomaniak, the relay provider, Cloudflare and the password manager must
NOT use `@agentsee.work`.** Use personal addresses.

If mail breaks and the recovery link for the server that runs your mail is sent
to your broken mail, you are locked out of the thing you need to fix it. The
rule: **nothing in the recovery path for mail may depend on mail.**

This is one instance of a pattern with four of them — the vault's 2FA isn't in
the vault, the Emergency Kit isn't only in the vault, mail alerts don't go by
mail, mail infrastructure doesn't recover by mail. When a system is down, every
recovery channel that runs through it is down too.

Everything else — social platforms, Cal.com, anything not load-bearing — uses
`accounts@agentsee.work`.

### Tools

| Need | Where |
|---|---|
| Cloudflare token | **Engineering** vault. Zone > DNS > Edit. **Not** the Pages-only CI token |
| 1Password CLI | local — `op --version`. `op run` injects everything below |
| Infomaniak Public Cloud | **Engineering** vault. Username, project, password from the RC file. The *account login* is IT |
| SMTP2GO SMTP user | **Engineering** vault. Sending > SMTP Users — the account login is IT |
| R2 tokens ×2 | **Engineering** vault. One for state, one for backups. Separate deliberately |
| OpenTofu ≥ 1.8 | local — `tofu version` |
| SSH key | local — public half goes in `terraform.tfvars` |

Total working time is roughly a day, but **it cannot be done in a day** —
phase 4 blocks on DNS propagation and phase 5 wants a night of backups. Plan
for a few days of elapsed time with idle gaps. This is shorter than it was when
the relay was SES, and that is the main thing the switch bought.

Throughout: the apex keeps working on Cloudflare Email Routing. Nothing in
phases 0–6 touches live mail.

---

## Phase 0 — Bootstrap the things that can't be automated

The chicken-and-egg layer. Roughly 30 minutes, then waiting.

```sh
# State bucket. Must exist before there is state to put in it.
npx wrangler r2 bucket create agentsee-tfstate
npx wrangler r2 bucket create agentsee-mail-backup
```

Mint **two separate R2 tokens** in the Cloudflare dashboard, one per bucket, and
put both in the vault. Separate deliberately: one credential that can both
delete the backups and rewrite the infrastructure is a poor blast radius for
something that ends up on an internet-facing box.

Put the state token in the vault as `R2 tfstate token` — `infra/op.env`
resolves it into `AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY` at apply time, so
there is no `~/.aws/credentials` file. The backup token is read by the box from
`/etc/agentsee/backup.env` in phase 5 and never touches this machine.

**Then create the SMTP2GO account and verify the sender domain.** Sending >
Verified Senders > Sender Domains > Add `agentsee.work`. It returns three
CNAMEs — return-path, DKIM and link tracking. Keep them; they go into
`terraform.tfvars` in phase 1.

While you are there: **Sending > SMTP Users**, create one. Those credentials go
to the **Engineering** vault. They are not managed by OpenTofu and never enter
state.

**Turn tracking off — it is per SMTP user, not a global switch.** Sending >
SMTP Users > *your username* > **Tracking & Status**, and turn off **both**
Click Tracking and Open Tracking.

Both modify the message body: click tracking rewrites URLs, open tracking
injects a pixel. Stalwart signs the body before handoff, so either should
invalidate our DKIM signature — and both are unwanted for correspondence
regardless. Because the setting lives on the user, a second SMTP user created
later starts with tracking **on** again.

> ✅ **Checkpoint 0** — both buckets exist, SMTP2GO shows the sender domain
> with three CNAMEs to publish and an SMTP user created, every item named in
> `infra/op.env` resolves, and **Infomaniak has confirmed inbound 25 in
> writing.**

Prove the last-but-one before going near `tofu`, because a missing vault item
surfaces as a provider auth error that reads like a wrong credential:

```sh
cd infra && op run --env-file=op.env -- env | grep -E 'CLOUDFLARE|AWS_ACCESS|OS_USERNAME'
```

`op run` masks the values, so this shows that each reference *resolved* without
printing what it resolved to.

**If inbound 25 had turned out to be filtered**, the answer was to stop and
re-read [MAIL-SELFHOST.md](MAIL-SELFHOST.md): owning the inbox is the whole
point of this path, and without it there is no build, only kSuite. It is not
filtered — but the probe is worth re-running after any host change, because it
is the one failure that would make everything else pointless.

---

## Phase 1 — Provision

```sh
cd infra
cp terraform.tfvars.example terraform.tfvars
$EDITOR terraform.tfvars          # ssh_public_key at minimum

# ⚠ Confirm the image name exists before the first plan — they move:
op run --env-file=op.env -- openstack image list | grep -i debian

tofu fmt -check                    # no credentials needed
tofu validate

op run --env-file=op.env -- tofu init
op run --env-file=op.env -- tofu plan     # READ IT
op run --env-file=op.env -- tofu apply
```

Put the three SMTP2GO CNAMEs into `terraform.tfvars` as
`smtp2go_cname_records` before applying — they are the one input phase 0
produced.

`enable_apex_mx` stays `false`. The plan should create the instance, the two
security groups, the data volume, the `mail.` A and AAAA records, the `test.`
MX and SPF, DMARC at `p=none`, and the three relay CNAMEs — **and nothing at
the apex**. If you see the apex MX in the plan, stop and check the variable.

```sh
op run --env-file=op.env -- tofu output next_steps
op run --env-file=op.env -- tofu output smtp2go_records_present   # must be true
```

Every command touching state needs `op run`, including reads — the backend
credentials come from the vault too.

> ✅ **Checkpoint 1 — PASSED 11 September 2026.** `mail.agentsee.work` resolves
> to `188.213.129.223` and `2001:1600:10:100::7f5`, `dig +short agentsee.work MX`
> still returns **Cloudflare**, `_dmarc` still reads `p=reject`, and
> `ssh -i ~/.ssh/agentsee_mail debian@mail.agentsee.work` works.

SMTP2GO is *not* part of this checkpoint. It is outbound, and nothing before
phase 3 touches it.

The login is **`debian`**, not root — OpenStack images inject the keypair into
the image's default user.

### What actually bit, in order

All three survive a `tofu validate`, so none of them can be caught before a real
run:

**Both Keystone domains are lowercase `default`.** Not `Default`. Domain names
are case-sensitive and the failure is a bare `401 The request you have made
requires authentication`, which names nothing it could have been. Take the
values from a downloaded `clouds.yaml`, never from documentation.

**`PCU-` and `PCP-` differ by one letter and are otherwise the same string.**
`PCU-` is the user, `PCP-` the project, and the rest of the string is identical
between them. Pasting the project id
into both vault fields gives the same bare 401. A wrong *project* with a right
user gives a 404 naming the project, so a 401 means the problem is the username,
password or user domain — that distinction is the fastest way to halve the
search.

**`op run` masks resolved secret values in its output.** A vault field holding
`agentsee` concealed the domain in every line of the plan. Confusing for about a
minute, then useful: it proves at a glance when a field holds something it
shouldn't.

**Cloudflare rejects a DNS record comment over 100 characters** — error 9313,
and it fails the apply *after* every other resource has been created.

### ⚠ The DMARC record already exists — import it, don't create it

The zone has carried a DMARC record since August 2026. Applying without
importing creates a **second** TXT at `_dmarc`, and two DMARC records means
receivers treat the domain as having no policy at all — silently switching off
the `p=reject` the README is proud of.

```sh
op run --env-file=op.env -- tofu import cloudflare_dns_record.dmarc \
  <zone_id>/<record_id>
```

Set `dmarc_policy = "reject"` in `terraform.tfvars` first, so the import is a
zero diff. It drops to `none` at phase 3 — **before sending starts, not weeks
early.** While nothing sends, `p=reject` is both true and free protection.

**Rollback:** `op run --env-file=op.env -- tofu destroy`. Nothing live has changed.

⚠ It will refuse, because the data volume is `prevent_destroy`. That guard is
the point: destroying the instance should be routine and destroying the mail
should not. To actually tear everything down, remove the `lifecycle` block in
`server.tf` first — a deliberate edit, which is the intent.

---

## Phase 2 — Install Stalwart

First, the data volume. It is attached but raw, and Stalwart's datastore lives
on it so that rebuilding the instance does not take the mail with it:

```sh
ssh debian@mail.agentsee.work
lsblk -f                               # ~20G volume, no filesystem on a FIRST build.
                                       # Device is /dev/sdb on the Oct 2026 image,
                                       # /dev/vdb on the Sept one — read it, don't assume.

# ⚠ CHECK lsblk FIRST. mkfs on the wrong device is unrecoverable.
# ⚠ This mkfs is for a FIRST build ONLY. On a REBUILD the volume already holds
# the mail — do NOT format it. Skip to "Rebuilding the box" below, which mounts
# it as-is. Formatting here is the one irreversible mistake in this runbook.
sudo mkfs.ext4 -L stalwart /dev/sdb    # FIRST build only, and only if it has no filesystem

sudo install -d -m 0755 /var/lib/stalwart
echo 'LABEL=stalwart /var/lib/stalwart ext4 defaults,noatime 0 2' | sudo tee -a /etc/fstab
sudo mount -a && df -h /var/lib/stalwart

# ⚠ The container runs as uid 2000, NOT root. A root-owned volume gives
# "Permission denied (os error 13)" from inside the setup wizard, at the point
# it tries to save the data store settings — long after everything looked fine.
sudo chown -R 2000:2000 /var/lib/stalwart
```

Confirm the uid rather than trusting this number; a future image could change it:

```sh
sudo docker exec stalwart id     # expect uid=2000(stalwart)
```

Mounting by **label** rather than `/dev/vdb` on purpose: device names are
assignment order, and a second volume added later can renumber them. A mail
server whose datastore silently mounted the wrong disk is a bad morning.

Then the application:

```sh
sudo install -d -m 0755 /opt/agentsee
sudo git clone https://github.com/agentsee-work/agentsee.work.git /opt/agentsee/repo
sudo ln -s /opt/agentsee/repo/stalwart /opt/agentsee/stalwart

cd /opt/agentsee/stalwart
echo "RELAY_SMTP_PASSWORD=<from the vault>" | sudo tee .env >/dev/null
sudo chmod 0600 .env

sudo docker compose up -d
sudo docker compose logs -f
```

⚠ **Verify the image name first.** The project renamed from `mail-server` to
`stalwart` and the Docker Hub tag may not have followed.

Complete the setup wizard — admin account, domain `agentsee.work`, listeners,
and ACME. Turn **DNS management off**: it would need Cloudflare credentials on
the box, and anything it wrote would be drift `tofu plan` knows nothing about.

### ⚠ ACME: the apex cannot validate, and empty SANs are not empty

Two traps here, and together they cost an hour.

**The certificate is requested for the Domain object's own name**, and SANs are
*additional* to it — there is no way to exclude it. Our mail domain is
`agentsee.work`, which resolves to **Cloudflare Pages**, because the apex is the
marketing site. TLS-ALPN-01 validates by connecting to `agentsee.work:443`, so
that identifier can never pass, and Let's Encrypt fails the **whole order** if
any single identifier fails.

So: set `agentsee.work` to **Manual** certificate management, and create a
**second Domain object for `mail.agentsee.work`** with ACME. Its own name points
at us, so it validates. A domain object existing for a certificate rather than
for mail is odd, and it is still better than the alternative — DNS-01 would work
for the apex but needs a Cloudflare DNS-edit token on an internet-facing box,
and that token can repoint the domain.

**Then set Additional Hostnames explicitly**, in full form:

```
mail.agentsee.work
```

Leaving it empty does not mean "no SANs". It means *default* SANs, which are
`autoconfig.`, `autodiscover.`, `mta-sts.` and `ua-auto-config.` prefixed to the
domain — four names that do not exist, four NXDOMAINs, and a failed order. A
non-empty list replaces the defaults.

**None of this appears until logging works** — see below. The only symptom is
`WARN No TLS certificates available` every thirty seconds, which says nothing
about why.

### Autoconfig: what it does and does not fix

`autoconfig.` and `autodiscover.` are published and Stalwart answers on both,
plus PACC at `/.well-known/user-agent-configuration.json`. Verified:

```sh
curl -sI https://autoconfig.agentsee.work/mail/config-v1.1.xml?emailaddress=you@agentsee.work
curl -sI https://mail.agentsee.work/.well-known/user-agent-configuration.json
curl -s -o /dev/null -w '%{http_code}\n' -X POST \
  https://autodiscover.agentsee.work/autodiscover/autodiscover.xml   # POST-only; GET returns 404
```

⚠ **This does not help Apple.** Stalwart does not generate `.mobileconfig`
profiles — there is an open feature request for it — and iOS Mail does not use
Mozilla autoconfig. Apple devices are configured by hand, and that is the
current answer rather than a misconfiguration to chase. Thunderbird already
worked by probing ports; the real beneficiary is Outlook and whatever speaks
PACC later.

**Manual settings**, which are what Apple clients need:

| | Incoming | Outgoing |
|---|---|---|
| Host | `mail.agentsee.work` | `mail.agentsee.work` |
| Port | 993, SSL | **465**, SSL |
| Username | the bare local part, e.g. `abrar` | same |
| Password | an app password, not the account password | same |

⚠ **Turn off "Automatically manage connection settings".** Left on, Apple Mail
picks port **25** — the MX listener, which offers no authentication — and the
failure looks exactly like a wrong password.

### ⚠ Changing SANs DESTROYS the certificate and does not re-issue it

Confirmed twice, on 16 September 2026. Editing a domain's **Additional
Hostnames** invalidates the stored certificate — the names no longer match, so
it is discarded — and **no new order is placed**, through any number of
restarts. The server is left serving a self-signed certificate with no warning
that anything is required of you.

So adding a hostname to a mail server's certificate is a destructive operation,
which is not how it reads in the UI.

**The procedure that works**, and there is no gentler one we could find:

```sh
S="stalwart-cli --url https://mail.agentsee.work --user admin@agentsee.work -k"

$S query Domain          # the mail host's id
$S query Task            # its AcmeRenewal ids
$S query DkimSignature   # the ids on THAT DOMAIN only

$S delete Task           --ids <task-ids>
$S delete DkimSignature  --ids <that-domain's-ids>
$S delete Domain         --ids <domain-id>
```

Then recreate the domain with ACME, the existing provider, and the **full** SAN
list in one go. It orders all names at once on the next restart.

⚠ **Delete only the DKIM signatures belonging to that domain.** The ones on
`agentsee.work` are published in DNS and signing live mail; removing those
breaks alignment at `p=reject`, which is a far worse afternoon than a missing
certificate. `query DkimSignature` prints the domain for each — read it, don't
match by eye.

**Batch every hostname you might want.** Each addition costs this whole dance,
so adding `mta-sts` and `ua-auto-config` separately from `autoconfig` and
`autodiscover` meant doing it twice.

`-k` is required throughout, because by the time you are running these the
server has no valid certificate.

### ⚠ Deleting the certificate alone does not help either

Adding hostnames to a domain's **Additional Hostnames** does not trigger a new
order. Renewal is time-based (`renewBefore` on the provider), so the existing
certificate is served unchanged until it nears expiry — which can be months.

Deleting the stored certificate to force the issue is the obvious next move and
it is a trap: the server then has **no certificate at all**, and the renewal
task does not necessarily run. We spent an hour at `No TLS certificates
available, total = 0` with the site insecure.

What was actually wrong, in order, and only the first was our own fault:

1. **A typo in the SAN list** — `main.agentsee.work` for `mail.agentsee.work`.
   The UI showed it happily; `stalwart-cli get Domain <id>` is what exposed it.
   **Read objects with the CLI, not the forms** — that is twice it settled a
   question the UI had obscured.
2. **A `Failed` AcmeRenewal task** left over from the typo, plus an orphaned one
   pointing at the deleted certificate. `query Task` shows them; `delete Task
   --ids …` clears them.
3. **The remaining task stayed `Pending` and overdue and never ran**, through
   several restarts. No error, no log line.

What fixed it was deleting and recreating the Domain object. That refuses while
anything references it — clear its `Task` entries first, then its auto-generated
`DkimSignature` rows (`query DkimSignature` shows which domain each belongs to).

⚠ **Delete only the signatures belonging to that domain.** The ones on
`agentsee.work` are published in DNS and signing live mail; removing them breaks
alignment at `p=reject`, which is a far worse day than a missing certificate.

**Do this before the certificate matters.** Inbound and outbound mail were
unaffected throughout — SMTP uses opportunistic TLS and a self-signed
certificate is accepted — so the blast radius was IMAP clients and the admin UI.
It would be a different afternoon at renewal time.

### ⚠ Set up a tracer, or the server is silent

Stalwart logs nothing to stdout by default, so `docker compose logs` shows only
the startup banner and `docker logs` is useless for everything after it.

In the admin UI, add a tracer of type **Console** — not File. A file tracer
writes to `/var/log/stalwart/` *inside the container*, which does not exist,
fails every startup, and is lost on recreate anyway.

Do this **before** debugging anything else. Every problem in this phase was
invisible until it was done.

> ✅ **Checkpoint 2 — PASSED 11 September 2026.** Volume mounted, and a real
> Let's Encrypt certificate (`CN=mail.agentsee.work`) served on 443, on 25 via
> STARTTLS, and on 993.

Check all three from **off the box**, not just the browser:

```sh
for p in 443 993; do
  openssl s_client -connect mail.agentsee.work:$p </dev/null 2>/dev/null \
    | openssl x509 -noout -issuer -subject
done
openssl s_client -connect mail.agentsee.work:25 -starttls smtp </dev/null 2>/dev/null \
  | openssl x509 -noout -issuer -subject
```

`issuer=...Let's Encrypt...`, not `CN=rcgen self signed cert` — that string is
Stalwart's built-in fallback and means ACME has not succeeded.

That last one is the real test of inbound 25, and it has to be run from off the
box. If it fails, the answer Infomaniak gave in phase 0 was about egress only,
and the build stops here rather than at cutover.

---

## Phase 3 — Configure, then capture it

Configure in the WebAdmin: domains (`agentsee.work` and `test.agentsee.work`),
accounts (`james@`, `abrar@`), aliases fanning `hello@`, `show@`, `accounts@`,
`dmarc@` to both, the DKIM signature, and the SMTP2GO relay route per
[`stalwart/relay-smtp2go.reference.json`](../stalwart/relay-smtp2go.reference.json).

⚠ **Disable DANE and MTA-STS on the relay route.** They assert properties of
direct-to-MX delivery that are false with a smarthost in the path, and the
failures present as TLS errors — sending you to debug certificates instead of
routing.

### ⚠ Creating the route is not enough — nothing selects it

An `MtaRoute` on its own is inert. Routes are chosen by the **route expression
on `MtaOutboundStrategy`** (Settings → MTA → Outbound → Strategies), which is a
singleton:

```
IF    is_local_domain(rcpt_domain)
THEN  'local'
ELSE  'SMTP2GO'
```

**Use the route's `Name`, single-quoted, exact case.** Not its opaque id, and
not a lowercased version. `'local'` and `'mx'` are built-in names, which is the
clue that names are what this field takes.

**An unresolvable route name falls back to MX silently.** No warning, no log
line — mail simply goes direct, which looks identical to the route not existing.
That single behaviour cost most of an afternoon: every wrong guess produced
exactly the same output as the previous wrong guess.

The test that tells you it worked is the delivery log:

```sh
sudo docker compose logs --since 2m | grep delivery.connect
```

`hostname = "mail.smtp2go.com"` means routed. `hostname = "gmail-smtp-in.l.google.com"`
means it is still going direct, whatever the config page says.

⚠ Stalwart's built-in **delivery test goes direct regardless** — it bypasses
routing, so it will happily report success while the relay is unused. Send a
real message.

### ⚠ The relay username is the SMTP user, not your login

SMTP2GO's SMTP users have their own generated usernames and their own passwords,
separate from the account you sign in with. Using the account email gives
`535 Incorrect authentication data`, which reads like a wrong password.

Prove the pair independently before blaming the wiring:

```sh
python3 - <<'PY'
import smtplib, ssl, getpass
u = input("SMTP2GO username: ").strip()
s = smtplib.SMTP_SSL("mail.smtp2go.com", 8465, context=ssl.create_default_context())
try:    s.login(u, getpass.getpass("password: ")); print("AUTH OK")
except Exception as e: print("AUTH FAILED:", e)
PY
```

### ⚠ `docker compose restart` does not re-read `.env`

`env_file` is read when the container is **created**. After editing `.env`:

```sh
sudo docker compose up -d --force-recreate
```

A plain `restart` leaves the old value in place, so a corrected password appears
to change nothing.

Then capture it, and from here it's declarative:

```sh
export STALWART_URL=https://mail.agentsee.work STALWART_TOKEN=...
stalwart-cli snapshot > plan.json

grep -iE '"@type"\s*:\s*"(Value|Password)"|secret|password' plan.json
```

**Read that grep output before committing.** The repo is public. If the relay
password inlined itself, switch the route's `authSecret` to the
`EnvironmentVariable` variant and re-snapshot.

Publish DKIM by putting the public keys in `infra/terraform.tfvars` and
re-applying. **Plural** — out of the box Stalwart signs with both Ed25519 and
RSA, and the selector carries its generation date, so there are at least two
and they change on rotation. (Since 28 December 2026 we sign with RSA only and
publish one: see `stalwart/dkim-rsa-only.sh`.)

```sh
cd infra && $EDITOR terraform.tfvars   # dkim_records = { "v1-rsa-…" = "…" }
op run --env-file=op.env -- tofu apply
```

⚠ **Nothing breaks while these are missing.** Receivers report
`dkim=permerror (no key for signature)` and DMARC still passes, because the
relay's own aligned signature carries it. The failure only surfaces the day the
relay changes — which is the day you are least able to investigate it.

> ✅ **Checkpoint 3** — `plan.json` committed and clean, and
> `dig +short stalwart._domainkey.agentsee.work TXT` returns the key.

---

## Phase 4 — Prove it on the test subdomain

The phase that makes this safe. Real mail, real senders, a name nothing depends
on.

Send from an external account to `anything@test.agentsee.work`. It should
arrive.

⚠ **Give the test domain somewhere to deliver first** — a Catch-All Address on
the domain, or an account on it. Without one, transport succeeds completely and
then fails at the last inch with `550 Mailbox not found`, which looks like a
delivery problem and is not one.

The line that means it worked is `message-ingest.ham` with an `accountId`.
Everything before it — IPREV, SPF, DKIM, DMARC, TLS — can pass while the message
still goes nowhere.

**Inbound proven 14 September 2026:** real mail from Gmail, over IPv6, TLS 1.3,
all four checks passing, ingested into a mailbox.

### What the first bounce taught us

The `550 Mailbox not found` generated a DSN back to Gmail, and Google rejected
*that* with:

> Unauthenticated email from agentsee.work is not accepted due to domain's
> DMARC policy

Which is `p=reject` working exactly as intended — nothing is authorised to send
as us yet. Two things follow:

- **Bounces from this server are undeliverable until the relay is configured.**
  Not a fault; worth knowing before it looks like one.
- **The DSN went direct-to-MX**, not through SMTP2GO, which is the proof that
  outbound routing is still unset. That is the next step, not a bug.

Then reply, and open *Show original* in Gmail:

```
spf=pass    header.from=agentsee.work
dkim=pass   header.d=agentsee.work      ← must be OUR domain
dmarc=pass
```

`header.d` is the one that matters. Anything else means DKIM is signing as
someone other than us, and restoring `p=reject` would then reject our own mail.

**Expect two DKIM signatures**, ours from Stalwart and SMTP2GO's from the
delegated CNAME. Both should show `header.d=agentsee.work`. If only SMTP2GO's
appears, the sender domain is verified but *our* signature is being invalidated
downstream — see the link-tracking check below. If `header.d=smtp2go.com`, the
sender domain was never verified and everything else here is cosmetic.

⚠ **This is where the link-tracking question gets answered.** Send a message
containing an `<a href="https://...">` link, and compare the received body with
what was sent. If the URL was rewritten, the body changed after Stalwart signed
it and our signature cannot survive — turn link tracking off at SMTP2GO and
re-test. The design assumes this is true; it has not been confirmed against a
real message.

### ⚠ Sign only headers the relay will not rewrite

Our signatures failed for two rounds before this was understood, and the failure
mode changes as you fix it, which is confusing in itself:

| Symptom | Means |
|---|---|
| `permerror (no key for signature)` | DNS lookup failed — key missing, or negative caching |
| `fail` | Key found, hash mismatch — **something was modified after signing** |
| `neutral (no key)` | Receiver does not support the algorithm |

Stalwart's default signed set is `Subject:To:From:Date:Message-ID`. SMTP2GO
rewrites **both** `Message-Id` and `Date` — the `Date` rewrite is easy to miss
because the relay usually stamps the same second the message was signed.

Working set for relayed mail:

```
From:Subject:To
```

Every domain's signature, not only the apex's: keys made later for
`test.` and `mail.` came with the default set and were corrected on
28 December 2026 (`stalwart/dkim-headers.sh`). A key made by rotation will
come with the default again, so run that script's read-only pass after one.

The body hash is the tell for narrowing this down. If `bh=` is identical across
your signature and the relay's, and theirs passes, the body is untouched and the
problem is in the signed headers — no need to look anywhere else.

**Ed25519 will report `neutral (no key)` at Gmail.** It does not validate
RFC 8463 signatures. Neutral does not fail DMARC and the RSA signature carries
alignment, so this is not a fault to chase. That it carried nothing is also why
it was the easy one to withdraw in December 2026.

> ✅ **Checkpoint 4 — PASSED 14 September 2026.** Inbound from Gmail ingested
> into a mailbox; outbound routed through SMTP2GO with `spf=pass`,
> `dmarc=pass (p=REJECT)`, and **two** passing DKIM signatures — the relay's
> (`s989721`) and our own (`v1-rsa-20260911`), both `header.i=@agentsee.work`.

**If outbound fails:** SMTP2GO's dashboard logs every accepted message, and
"nothing in the log" versus "in the log but not delivered" points at completely
different halves of the system.

Nothing in the log means we never got there — check the SMTP user's
credentials, then that egress to `mail.smtp2go.com:8465` actually opens:

```sh
openssl s_client -connect mail.smtp2go.com:8465 -quiet
```

If that hangs, the host is filtering the port. **Do not "fix" it by moving to
465** — that is a port hosts commonly block. 2525 is the fallback.

---

## Phase 5 — Backups, and prove them

Do not skip to phase 6. This is the phase that decides whether a bad day is an
inconvenience or the end of the business.

Follow [`stalwart/backup/README.md`](../stalwart/backup/README.md), then:

```sh
systemctl start stalwart-backup.service
journalctl -u stalwart-backup -n 50

set -a; . /etc/agentsee/backup.env; set +a
/opt/agentsee/stalwart/backup/restore-test.sh
/opt/agentsee/stalwart/backup/restore-test.sh secondary
```

Both must print **RESTORE TEST PASSED**. It restores to scratch and
boots a throwaway server against the restored data — if that server doesn't come
up, the backup is bytes rather than a recovery.

### ⚠ Deploying by `git pull` needs the exec bit committed

The scripts were committed `0644`, so installing them meant `chmod +x` on the
box — which git then reports as a local modification, and the next `git pull`
**aborts**. The old script keeps running, the fix appears not to have worked,
and you debug something you already fixed. Mode is committed now; deployment is
a pull and nothing else.

### What the first restore test actually found

It failed, and the failure was in the test rather than the backups — which is
the good outcome, found on a Monday afternoon rather than during an incident.

The throwaway container ran the image's default
`--config /etc/stalwart/config.json`, a path absent from the restored tree, so
it started in **bootstrap mode** with an empty datastore. Had the port check
matched, it would have reported a healthy server and passed while proving
nothing. There is now an explicit assertion that the bootstrap banner is
**absent**.

It also ran with a working network, and the restored datastore contains the
**MTA queue** — a server booted on real data with real credentials would have
re-delivered those messages. It now runs `--network none`, so the evidence is
the startup log rather than an HTTP response. That is a more direct test anyway:
those lines only appear once RocksDB has opened and the config has been read out
of it.

> ✅ **Checkpoint 5 — restores PASSED 14 September 2026**, both repositories:
> snapshot restored, RocksDB intact, server booted, config read, no corruption.
>
**Healthchecks: one per repository**, both proven 14 September 2026 — green on a
real run, and `/fail` produces an alert that arrives at a **personal** address.
Settings are *Simple*, period 1 day, grace 2 hours: the timer is 03:20 with 20
minutes of deliberate jitter, so a tighter grace would cry wolf, and a check
that cries wolf gets muted.

Two checks rather than one because a shared check stays green on the primary's
ping while the secondary fails silently — and "we have two copies" would then be
false in the way that is only discovered when both are needed.

> Still outstanding before cutover: the restic passphrase on **paper** as well
> as in the vault.

Test the second healthcheck separately. A shared switch would keep reporting
healthy while the secondary silently failed, and two copies would be false in
the way that is only discovered when both are needed.

---

## Phase 6 — Cutover

Everything above is reversible. This is not.

**First, disable Cloudflare Email Routing** for the apex — Email → Email Routing
→ Settings → Disable. It locks its own MX records and the API will refuse to
write otherwise. Subdomains are unaffected, so the `in.agentsee.work` pipeline in
[AGENT-MAIL.md](AGENT-MAIL.md) survives.

```sh
cd infra
$EDITOR terraform.tfvars          # enable_apex_mx = true
op run --env-file=op.env -- tofu plan    # should be ~2 creates. Nothing else.
op run --env-file=op.env -- tofu apply
```

Then watch:

```sh
dig +short agentsee.work MX        # → mail.agentsee.work
```

Send to `hello@agentsee.work` from an external account. Reply. Confirm it lands.

> ✅ **Checkpoint 6 — PASSED 14 September 2026.** Apex MX is `mail.agentsee.work`,
> real mail from Gmail to `james@agentsee.work` arrived with SPF, DKIM, DMARC and
> IPREV all passing, and Thunderbird pulled it over IMAPS with an app password.

### What the cutover actually involved

**There is no unlock, only Disable.** The settings page marks the apex MX records
`Locked` with no unlock option — only the SPF TXT was unlocked. So Email Routing
has to be disabled outright, and its warning is accurate: it removes the DNS
records it manages, **including any subdomain routing**. If anything depends on
an Email Routing subdomain, move it off first.

**The SPF record is the same trap as DMARC, and it is quieter.** Email Routing's
`v=spf1 include:_spf.mx.cloudflare.net ~all` is *unlocked*, so disabling the
service leaves it behind. Applying would then create a second apex SPF — and two
SPF records is a permerror, meaning SPF fails entirely. Import it:

```sh
op run --env-file=op.env -- tofu import 'cloudflare_dns_record.apex_spf[0]' \
  <zone_id>/<record_id>
```

The plan should then read **1 to add, 1 to change, 0 to destroy** — the MX
created, the stale SPF updated in place. Anything else, stop.

**There is a window with no MX at all**, between disabling Email Routing and
applying. Nothing is lost — senders retry for days — but do the import *before*
disabling if you want it short.

**Rollback:** set `enable_apex_mx = false`, `op run --env-file=op.env -- tofu
apply`, re-enable Email Routing. Mail sent during the gap is not lost — senders retry for days.

---

## Phase 7 — Re-arm DMARC

**This phase turned out to be unnecessary, and that is worth understanding.**

The plan assumed we would relax DMARC to `p=none` during the migration and
restore `p=reject` afterwards, because that is what sending through Gmail's
"send mail as" requires — it signs as Gmail, so nothing aligns.

Relaying through a provider with a **verified sender domain** is different from
the start: SMTP2GO signs as `agentsee.work` and the VERP return-path puts SPF on
a subdomain of ours. Both align immediately. Our first outbound message scored:

```
dmarc=pass (p=REJECT sp=REJECT dis=NONE) header.from=agentsee.work
dkim=pass  header.i=@agentsee.work header.s=s989721
spf=pass   smtp.mailfrom=…@em989721.agentsee.work
```

So `p=reject` was never relaxed, and the domain was never briefly spoofable.
Keep this phase for the case where it is needed — a future sender that cannot
align — but do not relax DMARC preemptively. Verify the sender domain at the
relay first and check whether you need to at all.

If you do need it: wait for aggregate reports at `dmarc@agentsee.work` to show
our own mail passing with alignment. Days, not hours.

```sh
cd infra
$EDITOR terraform.tfvars          # dmarc_policy = "reject"
op run --env-file=op.env -- tofu apply
```

> ✅ **Checkpoint 7** — `dig +short _dmarc.agentsee.work TXT` shows `p=reject`,
> and mail still arrives at Gmail. If it doesn't, revert to `none` immediately:
> under `p=reject` the failure is silent discarding, which you will not see.

---

## After

- Update [RUNBOOK.md](RUNBOOK.md): mail is no longer Cloudflare Email Routing.
- Update the README "Mail" section — the ⚠ warning about not being able to send
  becomes history.
- Drop the Email Routing scopes from the main token? **No** — `in.agentsee.work`
  still needs them.
- Put the quarterly restore test in a calendar both of you can see.
- `workers/email-fanout` keeps running. Its fan-out job is over; it is the
  prototype for [AGENT-MAIL.md](AGENT-MAIL.md).

## If it goes wrong later

The abandonment criteria from [MAIL-SELFHOST.md](MAIL-SELFHOST.md), restated
because this is where you'll look:

- A restore test fails and isn't fixed that week.
- The canary catches two silent delivery failures in a quarter.
- It stops being interesting and becomes a chore.

Any of those: [MAIL-MIGRATION.md](MAIL-MIGRATION.md) moves us to kSuite. Same
addresses, same domain, about an hour. That exit staying cheap is what made this
worth trying.


## Moving from 0.16 to v1

Done on 15 December 2026, 0.16.27 to 1.2.4, with the server down for about
fifty seconds. Kept here because the next person to read "bump the image" in a
changelog will otherwise try exactly that.

**It is not an image swap.** A v1 server refuses a 0.16 datastore ("created by
a Stalwart version prior to 1.0"). Upstream's tool,
`stalwartlabs/stalwart-migrate`, copies the old store into a new, empty one;
their guide is <https://stalw.art/docs/install/upgrade/from-0-16/>. What we ran,
with the server stopped:

1. A fresh backup to both repositories, and note the snapshot ids.
2. `prepare`: reads the old store and writes its questions to `answers.toml`.
   Ours had four (categories, changed defaults, the OIDC registration, new
   permissions) and the recommended answer was right for each. It reported 12
   objects dropped, all `LLM_*` spam tags we never used.
3. `run --final --yes` into `/var/lib/stalwart-v1`, with
   `--target-path-map /var/lib/stalwart=/var/lib/stalwart-v1` so the new store
   records the path it will finally live at, not the one it was built at.
4. `verify`: 0 mismatches. 6 accounts, 726 messages.
5. Copy the 0.16 store to the root disk, empty the volume, copy the new store
   in, and write `etc/config.json` pointing at `/var/lib/stalwart/`.
6. Start v1 once with `STALWART_UPDATE_ROLE_PERMISSIONS=true` in `.env`, then
   take the line out and restart.

**Rehearse it on a restored backup first, with no network.** We did, twice:
once into a separate path, once in the same-path layout above. The second
rehearsal is the one that found the need for `--target-path-map`.

What to check afterwards, because each was a way this could have gone quietly
wrong: no bootstrap password in the log (the server found its config); every
listener bound; a sign-in on IMAP and on submission; mail in on port 25; mail
out through the relay, with the headers read at the far end for DKIM and DMARC;
then a backup of the new store and the restore test against it.

Three things changed for whoever comes next:

- **Backups from before 11:15 UTC on 15 December 2026 hold a 0.16 store.**
  Restoring one needs the `v0.16.27` image, not the current one; pass it to
  `restore-test.sh` as `IMAGE=`.
- **The CLI must be v2**, and `plan.json` was re-snapshotted because field
  names changed. Both are in [`stalwart/README.md`](../stalwart/README.md).
- **The spam rules were updated by hand**, as the 1.2.2 notes ask:
  `stalwart-cli create Task/SpamFilterMaintenance --field maintenanceType=updateRules`.
  The log answers with `spam.rules-updated`.
- **The `http` listener now binds `127.0.0.1:8080`**, not every address. It
  took a restart to take effect.
- **Most 1.x releases need step 6 again.** Read the release's "Upgrade
  instructions" before every bump.

The way back is the tool's `rollback`, or the kept 0.16 store with the old
image. Both stop being useful once enough new mail has arrived that losing it
would hurt more than the fault being escaped.


## Rebuilding the box

Transcribed from a real rebuild on 24 October 2026 — done to replace a
hand-fixed box with one born correctly from cloud-init, and the same path a
disaster recovery would take. The data volume survives; everything on the root
disk does not, and is rebuilt here by hand.

**What survives vs. what you recreate.** The mail, accounts, Stalwart config,
DKIM keys, the TLS certificate and the relay route all live on the data volume
(`prevent_destroy` in `server.tf`), so they come back untouched. The root disk
is destroyed, so the repo clone and its two symlinks, `/opt/agentsee/stalwart/.env`,
`/etc/agentsee/{engine,tunnel,backup}.env`, `/etc/agentsee/restic-password`, and
the backup systemd units are all gone and recreated below. cloud-init rebuilds
the base: Docker, fail2ban (with the systemd-journal fix), unattended-upgrades.

**Pre-flight.** Take a fresh backup and prove a restore first (see
[backup/README.md](../stalwart/backup/README.md)); `backup.env` is root-only, so
source it inside the root shell, not before `sudo`:

```sh
sudo systemctl start stalwart-backup.service && journalctl -u stalwart-backup -f   # wait for "done"
sudo bash -c 'set -a; . /etc/agentsee/backup.env; set +a; /opt/agentsee/stalwart/backup/restore-test.sh'
```

**Replace the instance** (from `infra/`, on the workstation):

```sh
op run --env-file=op.env -- tofu plan -replace=openstack_compute_instance_v2.mail
```

⚠ **Go/no-go gate on the plan:** it must replace `openstack_compute_instance_v2.mail`
and its `volume_attach`, and update the `mail_a`/`mail_aaaa` records. It must
**not** destroy `openstack_blockstorage_volume_v3.mail_data` — `prevent_destroy`
should block that, but stop if you see it proposed. Then:

```sh
op run --env-file=op.env -- tofu apply -replace=openstack_compute_instance_v2.mail
op run --env-file=op.env -- tofu output        # record the new IP(s)
```

The replacement gets a **new IPv6, and may keep or change the IPv4** (on 24 Oct
the v4 was retained and only the v6 moved). It also builds from a newer
`most_recent` base image — `ignore_changes` does not apply to a forced replace —
which is expected and incidentally clears a pending kernel reboot. `tofu` updates
the DNS records, so nothing else needs touching.

**Bring it back up** (on the box):

```sh
ssh-keygen -R mail.agentsee.work            # new host key; SSH to the new IP if DNS lags the 300s TTL
ssh debian@mail.agentsee.work
sudo cloud-init status --wait               # expect "status: done"

# Mount the EXISTING volume by label. ⚠ NEVER mkfs — it holds the mail.
lsblk -f                                    # confirm the ext4 "stalwart" volume is non-empty
sudo install -d -m 0755 /var/lib/stalwart
echo 'LABEL=stalwart /var/lib/stalwart ext4 defaults,noatime 0 2' | sudo tee -a /etc/fstab
sudo mount -a && sudo ls /var/lib/stalwart  # expect the RocksDB datastore: config, data/, index/…

# Repo, symlinks, relay secret (the SMTP user password — vault "SMTP2GO SMTP user")
sudo install -d -m 0755 /opt/agentsee
sudo git clone https://github.com/agentsee-work/agentsee.work.git /opt/agentsee/repo
sudo ln -s /opt/agentsee/repo/stalwart    /opt/agentsee/stalwart
sudo ln -s /opt/agentsee/repo/engine/home /opt/agentsee/engine
printf 'RELAY_SMTP_PASSWORD=%s\n' '<vault>' | sudo tee /opt/agentsee/stalwart/.env >/dev/null
sudo chmod 0600 /opt/agentsee/stalwart/.env

# Stalwart. No setup wizard — the config persists on the volume, and the cert
# re-issues itself once DNS points at the new IP.
cd /opt/agentsee/stalwart && sudo docker compose up -d && sudo docker exec stalwart id   # expect uid=2000
```

**Engine** (tokens from the vault — "Engine service account" in Security,
"Engine tunnel token" in Engineering):

```sh
sudo install -d -m 0755 /etc/agentsee
sudo install -m 0600 /dev/null /etc/agentsee/engine.env   # OP_SERVICE_ACCOUNT_TOKEN=…
sudo install -m 0600 /dev/null /etc/agentsee/tunnel.env   # TUNNEL_TOKEN=…
sudoedit /etc/agentsee/engine.env; sudoedit /etc/agentsee/tunnel.env
sudo install -d -m 0750 -o 2001 -g 2001 /var/lib/agentsee-engine
cd /opt/agentsee/engine && sudo docker compose build

# ⚠ RESTORE THE LEDGER BEFORE STARTING THE ENGINE. It lives on the root disk,
# so a rebuilt box has none. Start the engine first and it creates an EMPTY
# ledger, then the nightly worker overwrites the archive's good copy (and
# `latest`) with it — two days of posts were nearly lost this way on 24 Oct
# 2026. Pull the latest copy back in a one-off container, THEN start:
sudo docker run --rm --env-file /etc/agentsee/engine.env \
  -v /opt/agentsee/repo:/opt/agentsee/repo:ro \
  -v /var/lib/agentsee-engine:/var/lib/agentsee-engine \
  -w /opt/agentsee/repo --user 2001 agentsee-engine \
  op run --env-file=engine/engine.env -- \
  python3 engine/engine.py restore --key engine/ledger-latest.sqlite
# Expect "restored from engine/ledger-latest.sqlite, N posts" with N > 0. If N
# is 0 the latest copy is itself empty (a prior empty start reached the
# archive); restore the newest populated dated key instead and --force:
#   ... engine.py restore --key engine/ledger-YYYY-MM-DD.sqlite --force

sudo docker compose up -d
```

**Backups.** The systemd units are not installed by anything — see
[backup/README.md](../stalwart/backup/README.md) for the symlink step and the
`backup.env` values (the Swiss Backup bucket is `default`, and the restic
passphrase must be the **existing** one from Security or the old snapshots become
unreadable).

**Verify, from off the box:** the real Let's Encrypt cert on 443/993/465, SMTP
answering and refusing an external relay, `engine.agentsee.work` 302-ing to
Access, `fail2ban` active, and a backup run writing both repositories. Finally,
send real mail in and out and confirm `dkim=pass header.d=agentsee.work`.

## Reading the logs when mail "doesn't arrive"

Written after an afternoon spent debugging a message nobody had sent.

### The only line that means a message arrived

`Queued message for delivery`. Nothing before it does.

A sender can complete EHLO, TLS, IPREV, MAIL FROM and RCPT TO and still never
transmit a message, and every one of those lines will be logged. Grepping for
the recipient address shows a healthy-looking session that delivered nothing.
Grep for the queue line, or for the remote IP so you see the whole session and
can spot what is missing from the end.

### Callback verification looks exactly like a failed delivery

This is a probe, not a message:

```
EHLO      scope-client-v2-027.usw1.mailgun.co
SPF From  soft fail   from = "132e241f-…@mailgun.co"
IPREV     pass
MAIL FROM 132e241f-…@mailgun.co
RCPT TO   james@agentsee.work
<connection ends>
```

Three tells, all present at once:

- **No DATA.** So no DKIM line, no DMARC line, no queue line — those are all
  logged after the body arrives.
- **The envelope sender is a bare UUID at the validator's own domain**, not at
  the domain of whoever is signing you up.
- **The connecting host belongs to a validation service**, not a sending one.

It is [callback verification](https://en.wikipedia.org/wiki/Callback_verification):
the sender is asking whether the address exists and hanging up on the answer.
Our server said 250. The message that was supposed to follow never came, and no
amount of looking at our own configuration was going to reveal that, because
nothing on our side went wrong.

**Prove it with a control.** We re-ran the signup against `james@` — a plain
mailbox — having first seen it against `accounts@`, a `MailingList`. Identical
probe, identical silence. That exonerated the list expansion, which had been the
leading theory, in one test. When a delivery fails, change one thing about the
recipient and repeat: it separates "our server mishandled it" from "it was never
sent" faster than any amount of log reading.

### A new domain can pass every check and still be refused

Nothing was misconfigured. SPF, DKIM, DMARC, IPREV, TLS and MTA-STS all pass,
and unknown addresses are correctly rejected with 550 rather than accepted,
so we are not even flagged as a catch-all. The domain was simply five weeks old,
on `.work`, behind an MX no reputation service has heard of — and a validator
scored that as risk.

This is a real cost of self-hosting and it is worth stating plainly: you can own
your mail, configure it impeccably, and still be refused by senders who will not
talk to a domain that has not yet aged. It gets better on its own. Until then,
sign up through an SSO route where one exists, and keep a personal address for
the platforms that won't have you.

### The spam threshold was 0, and that was the whole misclassification

For twelve weeks legitimate mail went to Junk: 1Password, Instagram, Linear,
Cloudflare, Infomaniak, even other people's DMARC reports. In the sixteen days
the container log still held on 8 December 2026, 145 messages were filed to
Junk against 85 delivered, and about 125 of the junked ones were real. Every
one passed SPF, DKIM, DMARC and reverse DNS.

No rule misfired. The setting that decides what a score *means* was wrong:

```
SpamSettings   scoreSpam = 0.0   scoreDiscard = 0.0   scoreReject = 0.0
```

`scoreSpam` defaults to 5. A message is spam when its score is **at or above**
the threshold, and for this field 0 is not "off", so anything that did not
score net negative was junked. That explains the odd shape of what got
through: Google's own mail and Google Workspace senders, cold pitches
included, carry enough negative score to land in the inbox, while
authenticated bulk senders hover just above zero.

For `scoreDiscard` and `scoreReject`, 0 *does* mean off, which is why nothing
was ever thrown away or refused, and why all three reading 0 looked harmless.
How `scoreSpam` came to be 0 is not known; a settings form saved with empty
fields, or a value lost in the move to v0.16, would both produce it.

The fix, applied 8 December 2026:

```sh
stalwart-cli update SpamSettings singleton --field scoreSpam=5
stalwart-cli get SpamSettings singleton --json     # read it back
```

⚠ **The change does nothing until the settings are reloaded.** `update`
writes the stored object and the read-back shows 5, but the running server
keeps the value it started with. Forty minutes after the update a Facebook
security mail scored 4.59 and was still filed to Junk. Reload, then trust it:

```sh
stalwart-cli create Action/ReloadSettings
stalwart-cli create Action/ReloadLookupStores    # for the list below
```

Neither writes a line to the log. The proof is the next message: its
`X-Spam-Score` header says `ham` or `spam` beside the score.

(On CLI v2 a bare `create Action/ReloadSettings` stops with "no input
provided; use --field, --json, --file, or --stdin". An empty payload,
`--json '{}'`, is the likely answer and has not been tried: on 15 December
2026 the change in hand was a listener's bind address, which needed a
container restart in any case.)

**Five alone was not enough either.** The scores on the 257 messages then in
the mailbox showed real junk at 5.6 to 19.2, all of it from blocklists, and
four legitimate senders above the line with it:

| Sender | Score | What pushes it up |
|---|---|---|
| Cloudflare Access login codes | 8.6 to 9.0 | `RCPT_DOMAIN_IN_SUBJECT` +2 and `RCPT_DOMAIN_IN_MESSAGE` +2, because the mail names `engine.agentsee.work`; `HTML_SHORT_LINK_IMG_1` +2 |
| Slack | 5.5 to 7.5 | `PHISHING` +4 |
| Stripe receipts | 7.3 | `SPOOF_REPLYTO` +6 |
| Instagram | 4.3 to 8.3 | `DIRECT_TO_MX` +2, `HTML_SHORT_LINK_IMG_1` +2 |

Those rules are right about strangers, so they were left alone. The senders
went on the `trusted-domains` list instead: the stock rule
`STWT_TRUSTED_DOMAIN` gives −7 to a From domain on that list when DMARC
passes. The list is `MemoryLookupKey` objects, 828 of them out of the box
(`apple.com` among them), and the match is on the whole From domain, so a
subdomain needs its own entry:

```sh
stalwart-cli create MemoryLookupKey --field namespace=trusted-domains \
  --field key=notify.cloudflare.com --field isGlobPattern=false
```

Added 8 December 2026: `notify.cloudflare.com`, `mail.instagram.com`,
`email.slackhq.com`, `stripe.com`, `linear.app`, `updates.linear.app`,
`email.1password.com`, `info.1password.com`, `1password.com`, `1password.eu`.
Like `SpamSettings`, these are not in `plan.json`.

Cold pitches written by hand score around zero and no rule will catch them.
Moving them to Junk is the only filter, and each one is a spam sample.

**Read the settings before reading the rules.** The issue for this (AGE-43)
warned against raising the threshold to hide a misfiring rule, which is the
right instinct and sent the search towards tags and allow-lists. The threshold
itself was never looked at. `get SpamSettings singleton` takes one command and
would have ended this in September.

`SpamSettings` is a singleton and is not among the types `snapshot.sh`
exports, so `plan.json` does not carry it and a rebuilt server would come up
with whatever the default is. That is 5 today, which is what we want.

Two things found on the way and left alone:

- **URIBL answers nothing.** Every lookup from the box returns `127.0.0.1`,
  its "query refused" reply, because the box resolves through Infomaniak's
  shared resolvers and they are over URIBL's free quota. Stalwart maps that to
  `URIBL_BLOCKED`, which scores 0, so it costs nothing and catches nothing.
  Spamhaus, SURBL, SpamCop, Barracuda and Mailspike answer correctly through
  the same resolvers.
- **The log does not say which tags fired.** `message-ingest.spam` gives the
  verdict only. The tags and score are in the delivered message's
  `X-Spam-Result` and `X-Spam-Score` headers.

### The spam classifier is not running

```
Spam classifier model not ready   reason = "Not enough samples for training"
                                  details = [106, 3]   limit = [100, 100]
```

It needs 100 ham **and** 100 spam before it does anything. The pair reads
ham first: on 8 December 2026 the store held 106 ham samples, every one from a
message moved out of Junk, and 3 spam. So every verdict comes from the rules
and the blocklists, with nothing learned from our own mail.

At two people's mail volume 100 spam samples is a long way off, and the ham
came quickly only because the threshold above was junking real mail. Moving
real junk *into* Junk is what feeds it now. Check `message-ingest.spam` in the
logs occasionally rather than trusting that quiet means correct.

### `docker compose logs -f` replays the entire history first

This bit us, and it is worth more than the thing it made us believe.

`--since 30m` scopes correctly. **`-f` on its own does not** — it prints every
line the container has ever written and *then* follows. Seven days of startup
errors scroll past looking exactly like this morning's, because the only thing
distinguishing them is a timestamp nobody reads when they are scanning for a
pattern.

On that basis this section previously claimed the broken File tracer was still
configured and erroring on every startup. It was not. Every one of those lines
was dated the day it was set up and removed, and `stalwart/plan.json` says so
plainly: one `Tracer`, type `Stdout`. The fix had worked weeks earlier.

Always pair `-f` with `--since`:

```sh
sudo docker compose logs -f --since 5m | grep -iE '…'
```

And before concluding that anything in a log is current, read the date on it.
