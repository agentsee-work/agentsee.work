# agentsee.work

The landing page for AgentSee, set as a broadsheet. One page, no build step, no
framework, no tracking.

If you want to know what we're doing, the page says it better than this file does.

## The publishing system

The page is **Issue No. 1**, and it is built to be the first of a series rather
than a one-off. That is a deliberate constraint, not decoration: everything we
publish gets a number and a date so it can be held against us later.

- The **masthead** and **dateline** are standing furniture. The dateline
  computes itself — `Day N · <today>` — so the page can never claim to be
  fresher or staler than it is.
- The **register** (section 04) lists every issue. No. 1 is this document.
  No. 2 is listed as unwritten, and should stay that way until it exists.
  Never list an issue that hasn't been published.
- **Day 1 is 18 August 2026**, the day the domain was registered. That epoch
  lives in `public/assets/eye.js` and nowhere else.

A later issue is its own page under `/issues/`, keeps the same masthead and
dateline, and gets a row in the register in two places: the front page and
`/issues/` (`public/issues/index.html`, which also lists it in its JSON-LD).
Each issue page carries its date three times, and they must agree: the
`article:published_time` meta, the `Article` JSON-LD beside it, and the
`<time>` in the colophon. Its last row links the previous issue, the register,
whatever it belongs with (its episode), and the next issue once that exists,
so publishing No. N also means adding the "next" link to No. N−1.

## What's here

**Only `public/` is published.** Everything else — docs, tooling, the Worker —
stays in the repo and off the website. That separation is deliberate: before it
existed, `wrangler pages deploy .` was serving the README, the runbook and the
Worker source from the marketing site.

```
public/                       ← the only thing that gets deployed
  index.html                  the whole page
  issues/index.html           the register on a page of its own, newest first
  issues/02-mail.html         Issue No. 2 — the mail build, and what it cost
  issues/03-mark.html         Issue No. 3 — animating the mark, and a renderer that lied
  issues/04-music.html        Issue No. 4 — the theme music, and six tools wrong in silence
  issues/05-podcast.html      Issue No. 5 — the first episode cut by script, and the um that stayed
  issues/06-publishing.html   Issue No. 6 — everything after the render, and the token the vault would not take
  issues/07-twenty.html       Issue No. 7 — the twenty questions, and why the ending changed
  issues/11-voice.html        Issue No. 11 — Seymour's generated voice, and the four rounds that found it
  seymour/voice/              those four listening rounds, a page each with its players; written by
                              tools/voicerounds.py, the sounds under media/audio/seymour-voice/
  shortformbegone/            the home of the ShortformBeGone iPhone app: the page, privacy/,
                              support/, and the two profile files its Setup step sends people
                              to. no-shortform.mobileconfig and set-removal-password.sh are
                              copies of Profile/ in agentsee-work/ShortformBeGone, which is
                              canonical: when they change there, copy both here again in the
                              same sitting. _headers serves them as downloads. Styles in
                              assets/shortformbegone.css
  twenty-questions/           the questions to answer before building, in any assistant;
                              the page and SKILL.md are written by tools/twenty.py
  404.html                    Issue No. 404, never printed
  robots.txt / sitemap.xml    so crawlers get those, not the homepage
  apple-touch-icon.png        iOS home screen; from assets/brand/
  favicon.ico                 the mark at 16, 32 and 48 px, cut from assets/brand/avatar-newsprint.png.
                              For search engines, which want an icon they can fetch: browsers
                              still draw the inline SVG. Only the front page links it.
  _headers                    Cloudflare Pages security + cache headers
  assets/styles.css           the whole stylesheet
  assets/eye.js               pointer tracking, saccades, day counter
  assets/twenty.js            the copy button on /twenty-questions/, added only when it can work
  assets/og.png               social card, rendered from the site's own CSS
  assets/*-hartt|mahmood.jpg  portraits (see tools/portraits.py)
  assets/brand/               avatars and profile banners, not used by the page
  fonts/newsreader-latin.woff2  self-hosted display face (SIL OFL)
  media/video/reel.mp4        18s of the mark moving, for Issue No. 3
  media/audio/theme.mp3       the theme, for Issue No. 4. Outside assets/ — see _headers
  assets/score/*.musicxml     the theme itself, light and minor. What tools/score.py reads

docs/RUNBOOK.md               where the infrastructure lives, and its traps
docs/SOCIAL.md                the handle, and what signup will throw at you
docs/MAIL-MIGRATION.md        the buy-instead path — kept as the abandonment exit
docs/CREDENTIALS.md           1Password Business: the vaults and the rules
docs/AGENT-MAIL.md            inbound mail as an agent trigger — design only
docs/MAIL-SELFHOST.md         own the inbox, rent the reputation — built, running
docs/MAIL-BUILD-RUNBOOK.md    how it was built, and everything that bit on the way
docs/POST-DRAFT-MAIL.md       the long version of Issue No. 2, and podcast notes
docs/BRAND-ANIMATION.md       the mark animated — the model, and what a bad measurement looks like
docs/THEME-MUSIC.md           one score cut into eight cues, rendered and levelled
docs/PODCAST-PIPELINE.md      a recording in, the episode out, by script — and every trap on the way
docs/POST-DRAFT-PODCAST.md    the long version of Issue No. 5, and notes for the next recording
docs/POST-DRAFT-PUBLISHING.md the long version of Issue No. 6, and notes for the next platform
docs/POST-DRAFT-TWENTY.md     the long version of Issue No. 7, and notes for episode 3
infra/                        the mail server declared — OpenTofu, applied
engine/                       the podcast's publisher and its screens — the ledger, the plan, YouTube
stalwart/                     mail server config, snapshotted from the running server
tools/README.md               every tool, the model behind the mark, and the traps
tools/portraits.py            regenerates the portraits from source photos
tools/handle-probe.sh         is a social handle free? calibrated, so the answer means something
tools/banner.py               profile banners, rendered from the site's own palette
tools/episode.py              the podcast pipeline's runner; the stages are the other tools/*.py
tools/twenty.py               the twenty questions on the site, from .claude/skills/twenty-questions/
workers/email-fanout/         was the hello@/show@ fan-out; now the agent-intake prototype
```

There is no bundler and nothing to install:

```sh
cd public && python3 -m http.server 8000
```

## Deliberate constraints

These are choices, not shortcuts. If we can't hold a one-page site to them, we
have no business claiming taste anywhere else.

- **Zero third-party requests.** No CDN, no Google Fonts, no analytics, no
  embeds. The typeface is self-hosted. The favicon is an inline data URI. The
  page makes exactly the requests it serves itself and no others.
- **No cookies, no storage, no tracking.** Nothing to consent to, so no banner.
- **Content-Security-Policy `default-src 'none'`.** Enforced in `public/_headers`.
  Adding a third-party script would break the page, which is the point.
- **Works without JavaScript.** JS adds the eye's pointer tracking and the live
  day counter. Without it the eye still blinks (CSS), the counter reads "Early
  days" rather than a number that would silently go stale, and every contact
  link is a real `mailto:`. Nothing else depends on it.
- **Cloudflare's Email Address Obfuscation is off** for this zone, on purpose.
  It rewrites `mailto:` links into `/cdn-cgi/l/email-protection#…` and injects a
  decoder script, which breaks the contact links without JS and adds a script we
  didn't write. If the CTAs ever stop working, check that setting first.
- **`prefers-reduced-motion` is honoured.** The eye stops moving and blinking.
- **The eye pauses when off-screen or backgrounded**, via IntersectionObserver
  and the visibility API.

## Mail

`@agentsee.work` runs on our own server — Stalwart on a VPS, cut over from
Cloudflare Email Routing on **14 September 2026**. It receives directly and
sends through a relay, so the domain both receives *and* sends.

```
MX     mail.agentsee.work              ← our server. DNS-only, never proxied
SPF    v=spf1 ~all                     ← authorises nothing. see below
DKIM   v1-rsa-…_domainkey              (ours, signed before handoff)
       s989721._domainkey              (the relay's, CNAMEd to them)
DMARC  v=DMARC1; p=reject; sp=reject; rua=mailto:dmarc@agentsee.work
```

**`p=reject` was never relaxed.** The usual migration advice is to drop to
`p=none` while you get alignment working, and it exists because sending through
something like Gmail's "send mail as" can never align. Relaying through a
provider with a verified sender domain aligns from the first message, so the
domain was never briefly spoofable. Verify alignment before assuming you need to
relax anything.

**SPF authorises nobody, and that is correct.** The relay uses VERP: the
return-path is a subdomain of ours CNAMEd to them, so SPF is evaluated against
*that* name and their record. Our server never sends direct-to-MX either, so
there is nothing at the apex to authorise.

Two DKIM signatures, deliberately. The relay's leaves when the relay does; ours
is published in our own zone and survives changing supplier. DMARC passes if
either validates.

The whole build — why, what broke, and every checkpoint — is in
[docs/MAIL-SELFHOST.md](docs/MAIL-SELFHOST.md) and
[docs/MAIL-BUILD-RUNBOOK.md](docs/MAIL-BUILD-RUNBOOK.md).

## Checks

Every pull request and push to `main` runs `.github/workflows/check.yml`: the
engine's test suite (`python3 engine/test_engine.py`) and Ruff (`ruff check`
and `ruff format --check`; the rules are in `ruff.toml`). A failing test or a
lint error is a red tick. Deploying is separate and does not wait for it: the
site is `public/`, which neither check looks at.

A change under `workers/` or `infra/podcast/workers/` also runs
`.github/workflows/workers.yml`: every Worker must parse as a module, and the
edge tests run against their fakes. It is separate from `check.yml` because a
green tick there deploys the engine. Do not make it a required check, since a
pull request that touches no Worker would wait for ever.

## Deploying

**Pushing to `main` publishes the site, when the push touched it.** The site is
`public/`, uploaded as it is, so `.github/workflows/deploy.yml` runs for a push
that changes something under `public/` (or the workflow itself) and not for one
that changes only the engine, the tools, infra or the docs. When it runs, it
runs `wrangler pages deploy public`, then polls the live URL until it serves
200, so a green tick means the page is actually up rather than that the upload
returned. It also refuses to deploy if anything credential-shaped is in the
tree, and warns when the Cloudflare token is within three weeks of expiry.

Merging a pull request that touches `public/` is therefore a publish. There is
no separate step. A run by hand (`workflow_dispatch`) has no filter and
publishes whatever `main` is.

**The working copy remains the path that cannot be blocked.** The workflow is a
convenience, not the source of truth. If it is red, or GitHub is down, or you
need to ship something that is not on `main`:

```sh
export CLOUDFLARE_ACCOUNT_ID=...
export CLOUDFLARE_API_TOKEN=...        # needs Account > Cloudflare Pages > Edit
npx wrangler pages deploy public --project-name=agentsee --commit-dirty=true
```

That path never touches a git host, which is the whole reason it is documented
rather than deleted now that CI exists.

Git remotes are for reading and for history. Push targets can be mirrored so
that no single host is a dependency:

```sh
git remote set-url --add --push origin <primary>
git remote set-url --add --push origin <mirror>
git push   # goes to both
```

## Licence

Code is MIT. The Newsreader typeface is under the SIL Open Font License.
The words and the logo are ours.
