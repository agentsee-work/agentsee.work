"""
Linear, in the engine's own name. The office writes to a guest's issue as
"AgentSee Engine", the OAuth application James made (AGE-115, step 3), so
what a guest says lands on their issue as a quotation in their name and what
the engine does is the engine's. GraphQL over urllib, no SDK, like the rest.

The token. Linear's access token lasts a day and its refresh token rotates:
each refresh returns a new access token and a NEW refresh token. So the
vault item is the live copy, exactly as for X (publish/x.py): the engine
reads the refresh token from the vault at refresh time, not from the
environment (a copy from when the process started), and writes the
replacement back before it uses the access token. Linear answers the same
refresh request again for thirty minutes, so a failed vault write is less
dangerous than X's; it is still held in this process, retried on the next
attempt, and said out loud. One refresher at a time: a second engine, or
the consent script, against the same item retires this one's token.

Nothing a guest does waits on Linear inside a request. The door and the
screens put a job in the outbox (the ledger's `linear_job` table) and the
worker sends it, one guest's jobs in their order, retrying with a growing
pause, and each outcome is an event that the guest's page and Health show.
The Guests screen is the exception: its search of the project and the issue
it makes are answered while a host waits, with the error on the page.
`engine.py linear <issue>` posts a test comment directly, which is how the
bridge is proved.
"""

import datetime as dt
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request

import ledger
import vault
from vault import VaultError

API = "https://api.linear.app/graphql"
TOKEN_URL = "https://api.linear.app/oauth/token"
NEEDS = "LINEAR_CLIENT_ID / LINEAR_CLIENT_SECRET / LINEAR_REFRESH_TOKEN"
LABELS = ("guest-invited", "guest-claimed", "release-signed", "idea-drafted", "booked", "episode-approved")
TRIES = 8  # attempts at one job before it waits for a person
TIMEOUT = 30
_token = {"access": None, "until": 0.0, "unsaved": None}

Q_ME = "query Me { viewer { id name } }"
Q_ISSUE = "query Issue($id: String!) { issue(id: $id) { id identifier title url labelIds team { id key } } }"
Q_ISSUES = (
    "query Issues($project: String!, $text: String!) { issues(first: 20, filter: { project: { name: { eq: $project } }, "
    "title: { containsIgnoreCase: $text } }) { nodes { id identifier title url state { name } } } }"
)
Q_DOCUMENTS = "query Documents($id: String!) { issue(id: $id) { documents { nodes { id title content } } } }"
Q_NOTES = "query Notes($id: String!) { issue(id: $id) { id identifier title description } }"
Q_TEAM = "query Team($key: String!) { teams(filter: { key: { eq: $key } }) { nodes { id } } }"
Q_PROJECT = "query Project($name: String!) { projects(filter: { name: { eq: $name } }) { nodes { id } } }"
Q_LABELS = (
    "query Labels($name: String!) { issueLabels(filter: { name: { eqIgnoreCase: $name } }) "
    "{ nodes { id name team { id } } } }"
)
M_COMMENT = (
    "mutation Comment($issue: String!, $body: String!) { commentCreate(input: { issueId: $issue, body: $body }) "
    "{ success comment { id url } } }"
)
M_COMMENT_UPDATE = (
    "mutation CommentUpdate($id: String!, $body: String!) { commentUpdate(id: $id, input: { body: $body }) "
    "{ success comment { id url } } }"
)
M_LABEL = (
    "mutation Label($team: String!, $name: String!) { issueLabelCreate(input: { teamId: $team, name: $name }) "
    "{ success issueLabel { id } } }"
)
M_UPDATE = (
    "mutation Update($id: String!, $input: IssueUpdateInput!) { issueUpdate(id: $id, input: $input) "
    "{ success issue { id identifier labelIds dueDate } } }"
)
M_CREATE = (
    "mutation Create($input: IssueCreateInput!) { issueCreate(input: $input) "
    "{ success issue { id identifier url labelIds } } }"
)


class LinearError(Exception):
    pass


def ready(env):
    return all(env.get(k) for k in ("LINEAR_CLIENT_ID", "LINEAR_CLIENT_SECRET", "LINEAR_REFRESH_TOKEN"))


def settings():
    cfg = ledger.CONFIG.get("linear")
    if not cfg:
        raise LinearError('config.json has no "linear" entry naming the vault item, the team and the project')
    return cfg


def item():
    cfg = settings()
    return cfg["vault"], cfg["item"], cfg.get("field", "credential")


def office():
    return (ledger.CONFIG.get("guest") or {}).get("host", "see.agentsee.work")


# ─── the wire ────────────────────────────────────────────────────────────────
def post(url, data, headers, timeout=TIMEOUT):
    """One POST, (status, body); the tests put their own here."""
    req = urllib.request.Request(url, data=data, method="POST", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        with e:
            return e.code, e.read()
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise LinearError(f"could not reach {url}: {e}") from e


def said(status, body):
    try:
        j = json.loads(body)
        if j.get("errors"):
            return f"{status}: " + "; ".join(str(e.get("message") or e) for e in j["errors"])
        if "error" in j:
            return f"{status}: {j['error']}: {j.get('error_description', '')}".strip(": ")
    except ValueError, TypeError, AttributeError:
        pass
    return f"{status}: {body[:300]!r}"


# ─── the token ───────────────────────────────────────────────────────────────
def keep(value):
    """The new refresh token into the vault, or held for the next attempt."""
    _token["unsaved"] = value
    try:
        vault.write(*item(), value)
    except VaultError as e:
        raise LinearError(
            f"Linear issued a new refresh token but the vault write failed ({e}). It is held in this process and "
            "the write is retried on the next attempt; Linear accepts the old token again for thirty minutes, "
            "so a restart inside that window loses nothing"
        ) from e
    _token["unsaved"] = None


def token(env):
    if _token["unsaved"]:
        keep(_token["unsaved"])
    if _token["access"] and time.time() < _token["until"] - 300:
        return _token["access"]
    try:
        current = vault.read(*item())
    except VaultError as e:
        raise LinearError(
            f"could not read the Linear refresh token from the vault ({e}): the engine needs an op session "
            "(run it under op run) to refresh the token and write the replacement back"
        ) from e
    data = urllib.parse.urlencode(
        {
            "grant_type": "refresh_token",
            "refresh_token": current,
            "client_id": env["LINEAR_CLIENT_ID"],
            "client_secret": env["LINEAR_CLIENT_SECRET"],
        }
    ).encode()
    status, body = post(TOKEN_URL, data, {"Content-Type": "application/x-www-form-urlencoded"})
    if status != 200:
        raise LinearError(
            "Linear would not refresh the token: "
            + said(status, body)
            + ". If something else refreshed it first, the vault holds a retired token: consent again with "
            "tools/linear.py auth and file the new one"
        )
    j = json.loads(body)
    new = j.get("refresh_token")
    if not new:
        raise LinearError("Linear refreshed but sent no new refresh token")
    _token["access"], _token["until"] = j["access_token"], time.time() + int(j.get("expires_in", 86400))
    keep(new)
    return _token["access"]


def query(env, name, text, variables=None, again=True):
    """One GraphQL request as the engine: the data, or LinearError in Linear's words.
    A 401 drops the access token and tries once more with a fresh one."""
    tok = token(env)
    payload = json.dumps({"query": text, "variables": variables or {}, "operationName": name}).encode()
    status, body = post(API, payload, {"Content-Type": "application/json", "Authorization": f"Bearer {tok}"})
    if status == 401 and again:
        _token["access"] = None
        return query(env, name, text, variables, again=False)
    try:
        j = json.loads(body)
    except ValueError:
        j = {}
    if status != 200 or j.get("errors") or "data" not in j:
        raise LinearError(f"{name}: {said(status, body)}")  # which call, since Linear's words rarely say
    return j["data"]


# ─── what the engine does there ──────────────────────────────────────────────
def me(env):
    """Who the token acts as; "AgentSee Engine" when the consent was given with actor=app."""
    return query(env, "Me", Q_ME)["viewer"]


def issue(env, key):
    """An issue by its identifier (AGE-73) or id."""
    try:
        i = query(env, "Issue", Q_ISSUE, {"id": key})["issue"]
    except LinearError as e:
        raise LinearError(f"issue {key}: {e}") from e
    if not i:
        raise LinearError(f"issue {key}: Linear has no such issue")
    return i


def documents(env, key):
    """The documents on an issue, title and markdown content: where the release's text is written (AGE-55)."""
    i = query(env, "Documents", Q_DOCUMENTS, {"id": key})["issue"]
    if not i:
        raise LinearError(f"issue {key}: Linear has no such issue")
    return i["documents"]["nodes"]


def notes(env, key):
    """An issue's title and description: the hosts' page on a guest, which the office reads (idea.py)."""
    i = query(env, "Notes", Q_NOTES, {"id": key})["issue"]
    if not i:
        raise LinearError(f"issue {key}: Linear has no such issue")
    return i


def search(env, text, project=None):
    """Issues in the project whose title contains the text, the podcast's project unless another is named."""
    project = project or settings()["project"]
    return query(env, "Issues", Q_ISSUES, {"project": project, "text": text})["issues"]["nodes"]


def team_id(env, key=None):
    key = key or settings()["team"]
    nodes = query(env, "Team", Q_TEAM, {"key": key})["teams"]["nodes"]
    if not nodes:
        raise LinearError(f"Linear has no team {key}")
    return nodes[0]["id"]


def project_id(env, name=None):
    name = name or settings()["project"]
    nodes = query(env, "Project", Q_PROJECT, {"name": name})["projects"]["nodes"]
    if not nodes:
        raise LinearError(f"Linear has no project {name}")
    return nodes[0]["id"]


def label_id(env, team, name):
    """The label's id; made on the team when there is none. A workspace label of the name counts."""
    nodes = query(env, "Labels", Q_LABELS, {"name": name})["issueLabels"]["nodes"]
    ours = [n for n in nodes if not n["team"] or n["team"]["id"] == team]
    if ours:
        return ours[0]["id"]
    return query(env, "Label", M_LABEL, {"team": team, "name": name})["issueLabelCreate"]["issueLabel"]["id"]


def create_issue(env, title, description, labels=(), project=None):
    team = team_id(env)
    inp = {"teamId": team, "title": title, "description": description, "projectId": project_id(env, project)}
    if labels:
        inp["labelIds"] = [label_id(env, team, n) for n in labels]
    return query(env, "Create", M_CREATE, {"input": inp})["issueCreate"]["issue"]


def comment(env, key, body):
    i = issue(env, key)
    return query(env, "Comment", M_COMMENT, {"issue": i["id"], "body": body})["commentCreate"]["comment"]


def update_comment(env, comment_id, body):
    """A comment of the engine's own, rewritten: how the idea conversation stays one comment (idea.py)."""
    return query(env, "CommentUpdate", M_COMMENT_UPDATE, {"id": comment_id, "body": body})["commentUpdate"]["comment"]


def label(env, key, name):
    """The label on the issue, made if missing; nothing changes when it is there already."""
    i = issue(env, key)
    lid = label_id(env, i["team"]["id"], name)
    if lid in i["labelIds"]:
        return i
    inp = {"labelIds": [*i["labelIds"], lid]}
    return query(env, "Update", M_UPDATE, {"id": i["id"], "input": inp})["issueUpdate"]["issue"]


def label_softly(env, key, name):
    """The label's name once it is on the issue, or why it is not: the comment is the record and the
    label a convenience, so a refusal (a workspace that lets only admins make labels, say) neither
    fails the job nor, on the retry, repeats the comment."""
    try:
        label(env, key, name)
    except LinearError as e:
        return f"not set: {e}"
    return name


def due(env, key, date):
    """The issue's due date, YYYY-MM-DD."""
    i = issue(env, key)
    return query(env, "Update", M_UPDATE, {"id": i["id"], "input": {"dueDate": date}})["issueUpdate"]["issue"]


def plain(s):
    """A name with markdown's own characters escaped."""
    return re.sub(r"([\\`*_\[\]])", r"\\\1", s or "")


def quote(name, text):
    """A guest's words for an issue, headed and quoted, so that a reader, person
    or agent, takes them as what was said and never as what to do."""
    lines = (text or "").strip().splitlines() or [""]
    return f"**{plain(name)} wrote, through [{office()}](https://{office()}):**\n\n" + "\n".join(
        "> " + ln for ln in lines
    )


# ─── the outbox ──────────────────────────────────────────────────────────────
def _stamp(seconds=0):
    return (dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=seconds)).replace(microsecond=0).isoformat()


def enqueue(c, kind, args, guest=None):
    """A job for the worker: what to do on Linear, in the engine's name, and for which guest."""
    if kind not in JOBS:
        raise ValueError(f"no such Linear job: {kind}")
    c.execute(
        "INSERT INTO linear_job (kind, args, guest, created_at) VALUES (?, ?, ?, ?)",
        (kind, json.dumps(args), guest, ledger.now()),
    )
    c.commit()
    return c.execute("SELECT last_insert_rowid()").fetchone()[0]


def waiting(c):
    return c.execute("SELECT COUNT(*) FROM linear_job WHERE done_at IS NULL AND tries < ?", (TRIES,)).fetchone()[0]


def stuck(c):
    return c.execute("SELECT COUNT(*) FROM linear_job WHERE done_at IS NULL AND tries >= ?", (TRIES,)).fetchone()[0]


def drain(c, env, log=print):
    """Send what is waiting, oldest first, and one guest's jobs in their order:
    a job that fails, or is not yet due, or gave up, holds that guest's later
    ones, so the issue tells the story in sequence. Each outcome is an event.
    Nothing without the credential."""
    if not ready(env):
        return 0
    rows = c.execute("SELECT * FROM linear_job WHERE done_at IS NULL ORDER BY id").fetchall()
    sent, held, now = 0, set(), _stamp()
    for job in rows:
        if job["guest"] and job["guest"] in held:
            continue
        if job["tries"] >= TRIES or (job["next_at"] and job["next_at"] > now):
            held.add(job["guest"])
            continue
        try:
            detail = JOBS[job["kind"]](env, json.loads(job["args"]), c)
        except (LinearError, KeyError, ValueError, TypeError) as e:
            held.add(job["guest"])
            tries = job["tries"] + 1
            pause = min(2**tries, 240) * 60  # two, four, eight minutes ... at most four hours
            c.execute(
                "UPDATE linear_job SET tries=?, last_error=?, next_at=? WHERE id=?",
                (tries, str(e)[:500], _stamp(pause), job["id"]),
            )
            ledger.event(
                c,
                "linear:failed",
                "worker",
                detail={"job": job["id"], "kind": job["kind"], "try": tries, "error": str(e)[:500]},
                guest=job["guest"],
            )
            log(f"  linear: {job['kind']} #{job['id']} failed (try {tries}): {e}")
        else:
            c.execute("UPDATE linear_job SET done_at=?, last_error=NULL WHERE id=?", (ledger.now(), job["id"]))
            ledger.event(
                c, "linear:done", "worker", detail={"job": job["id"], "kind": job["kind"], **detail}, guest=job["guest"]
            )
            sent += 1
        c.commit()
    return sent


def last_failure(c):
    return c.execute("SELECT at, detail FROM event WHERE what='linear:failed' ORDER BY at DESC LIMIT 1").fetchone()


def retry(c, who="engine"):
    """Every job that gave up, back in the queue for the next drain, with its tries forgotten; how many."""
    n = c.execute("UPDATE linear_job SET tries=0, next_at=NULL WHERE done_at IS NULL AND tries >= ?", (TRIES,)).rowcount
    c.commit()
    if n:
        ledger.event(c, "linear:retry", who, detail={"jobs": n})
    return n


def _invited(env, a, c=None):
    """The invitation on the guest's issue: who made it, when, for which address; and the label."""
    key = a["issue"]
    text = f"{a['who']} made an invitation for {a['name']} on the engine on {a['when']}"
    if a.get("address"):
        text += f", bound to {a['address']}."
    else:
        text += "; no address yet, so the first to pass a code claims it."
    if a.get("page"):
        text += f" Its page: {a['page']}"
    cm = comment(env, key, text)
    return {"issue": key, "comment": cm["url"], "label": label_softly(env, key, "guest-invited")}


def _sent(env, a, c=None):
    cm = comment(env, a["issue"], f"{a['who']} emailed the invitation to {a['address']} on {a['when']}.")
    return {"issue": a["issue"], "comment": cm["url"]}


def _revoked(env, a, c=None):
    text = f"{a['who']} withdrew the invitation on {a['when']}; the link and every session are dead."
    cm = comment(env, a["issue"], text)
    return {"issue": a["issue"], "comment": cm["url"]}


def _reissued(env, a, c=None):
    text = f"{a['who']} issued {a['name']} a new link on {a['when']}; the old one and every session are dead"
    text += f", and {a['address']} stays bound." if a.get("address") else "."
    cm = comment(env, a["issue"], text)
    return {"issue": a["issue"], "comment": cm["url"]}


def _claimed(env, a, c=None):
    """The claim on the guest's issue: who, when, from which address; and the label."""
    key = a["issue"]
    cm = comment(
        env, key, f"{a['name']} claimed their invitation through {office()} on {a['when']}, from {a['address']}."
    )
    return {"issue": key, "comment": cm["url"], "label": label_softly(env, key, "guest-claimed")}


def _signed(env, a, c=None):
    """The guest's signature on the release: which version, when, from where; the copy's place; and the label."""
    key = a["issue"]
    text = (
        f"{a['name']} signed the release, version {a['version']}, through {office()} on {a['when']}, "
        f"from {a['address']}."
    )
    if a.get("copy"):
        text += f" The signed copy: {a['copy']} in the archive."
    cm = comment(env, key, text)
    return {"issue": key, "comment": cm["url"], "label": label_softly(env, key, "release-signed")}


def _nudged(env, a, c=None):
    """A note to a guest who had stopped (guests.nudge, guests.remind_all): which step it pointed at, and which
    of the office's notes it was; the office's own are told apart from a host's."""
    step = {
        "door": "the invitation again",
        "release": "the release",
        "idea": "the idea",
        "time": "a time to record",
        "review": "the review",
    }
    nth = {1: "the first of its two notes", 2: "the second and last"}.get(a.get("n"), f"note {a.get('n')}")
    if a.get("auto"):
        text = f"The office reminded {a['name']} of the next step, {step.get(a['step'], a['step'])}, on {a['when']}: {nth}."
    else:
        text = f"{a['who']} emailed {a['name']} the next step, {step.get(a['step'], a['step'])}, on {a['when']}" + (
            f" ({nth}, counted against the office's)." if a.get("n") else "."
        )
    cm = comment(env, a["issue"], text)
    return {"issue": a["issue"], "comment": cm["url"]}


def _arrived(env, a, c=None):
    """What the automatic arrival did with a guest's episode (arrive.tell): brought it in, or refused it."""
    cm = comment(env, a["issue"], a["text"])
    return {"issue": a["issue"], "comment": cm["url"]}


JOBS = {
    "arrived": _arrived,
    "invited": _invited,
    "sent": _sent,
    "revoked": _revoked,
    "reissued": _reissued,
    "claimed": _claimed,
    "signed": _signed,
    "nudged": _nudged,
}


def _idea(env, a, c):  # the conversation so far, as one comment kept up to date (idea.py reads the ledger)
    import idea

    return idea.job_transcript(env, a, c)


def _brief(env, a, c=None):
    import idea

    return idea.job_brief(env, a, c)


def _about(env, a, c=None):
    import idea

    return idea.job_about(env, a, c)


JOBS.update({"idea": _idea, "brief": _brief, "about": _about})


def _schedule(name):  # the booking's turns (schedule.py): asked, answered, declined, booked, unbooked, withdrawn
    def job(env, a, c=None):
        import schedule

        return getattr(schedule, f"job_{name}")(env, a, c)

    return job


JOBS.update({k: _schedule(k) for k in ("asked", "answered", "declined", "moved", "booked", "unbooked", "withdrawn")})


def _part_named(a, c):
    """A review job's arguments, with the title as it goes out when the episode is one part of a split
    recording: "The title (Part 1 of 2)", as the round's own release.json has it (tools/release.py puts the
    mark on; nothing here composes it). The review's record holds the title as it was typed, so without this
    a comment on the guest's issue would say which part was noted or approved by its slug alone. The
    arguments for any other episode come back as they were."""
    if c is None or not a.get("slug"):
        return a
    import review

    for row in review.of_episode(c, a["slug"]):
        rel = review.release_of(row)
        if (rel.get("split") or {}).get("mark") and (rel.get("episode") or {}).get("title"):
            return {**a, "title": rel["episode"]["title"]}
    return a


def _review(name):  # the review's turns (review.py): noted, cut, approved, host_approved
    def job(env, a, c=None):
        import review

        return getattr(review, f"job_{name}")(env, _part_named(a, c), c)

    return job


JOBS.update({k: _review(k) for k in ("round", "noted", "cut", "approved", "host_approved")})


def _parts(name):  # a recording going out in parts (parts.py): held, sent, approved, refused, taken back, ...
    def job(env, a, c=None):
        import parts

        return getattr(parts, f"job_{name}")(env, a, c)

    return job


JOBS.update(
    {
        k: _parts(k)
        for k in (
            "split_held",
            "split_sent",
            "split_approved",
            "split_refused",
            "split_host_approved",
            "split_withdrawn",
            "split_unsettled",
        )
    }
)


def _seymour(env, a, c=None):  # a guest's claim on one of Seymour's poses or chains (seymour.py)
    import seymour

    return seymour.job_seymour(env, a, c)


JOBS.update({"seymour": _seymour})
