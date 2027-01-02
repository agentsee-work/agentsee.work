"""
The engine against a made-up episode, a stub YouTube and a fake KV:

    python3 engine/test_engine.py

No dependencies, nothing touched outside a temporary directory. What is
checked is the engine's own logic, from the ledger to the screens: the
platform is checked by the first real run.
"""

import base64
import contextlib
import datetime as dt
import hashlib
import http.server
import importlib.util
import io
import json
import os
import pathlib
import re
import shutil
import smtplib
import socket
import sqlite3
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import unittest.mock
import urllib.error
import urllib.parse
import urllib.request
import zlib

import archive
import collect
import deploy
import guests
import ingest
import ledger
import linear
import mail
import plan
import publish
import vault
import web
from publish import bluesky, instagram, mastodon, threads, x, youtube

DAY0 = (dt.date.today() + dt.timedelta(days=10)).isoformat()
DAY1 = (dt.date.today() + dt.timedelta(days=11)).isoformat()
EP_URL = "https://agentsee.work/podcast/ep9/"
MEDIA = "https://media.agentsee.work/podcast/ep9/"


def fixture(root):
    out = root / "ep9" / "out"
    (out / "clips").mkdir(parents=True)
    files = {
        "episode.mp4": os.urandom(3 * 256 * 1024 + 1000),  # three chunks and a bit, at the test chunk size
        "episode.mp3": b"ID3mp3" * 100,
        "captions.srt": b"1\n00:00:00,000 --> 00:00:01,000\nHello\n",
        "thumbnail.png": b"\x89PNG" + b"\0" * 100,
        "episode-art.jpg": b"\xff\xd8" + b"\0" * 50,
        "clips/01-the-point.mp4": os.urandom(256 * 1024 + 7),
        "clips/01-the-point.png": b"\x89PNG" + b"\0" * 20,
        "clips/01-the-point.jpg": b"\xff\xd8" + b"\0" * 20,
        "clips/01-the-point.vtt": b"WEBVTT\n\n00:00.000 --> 00:01.000\nHello\n",
    }
    for name, data in files.items():
        (out / name).write_bytes(data)
    (out / "youtube.txt").write_text(
        f"Nine | AgentSee Podcast, episode 9\n\nA summary.\n\nEpisode page: {EP_URL}\n\nChapters\n00:00 Start\n"
    )
    release = {
        "slug": "ep9",
        "show": {"name": "AgentSee Podcast", "hashtags": ["AgentSee", "AIagents"]},
        "episode": {
            "number": "9",
            "title": "Nine",
            "slug": "ep9",
            "guid": "g9",
            "date": DAY0,
            "release": DAY0,
            "url": EP_URL,
            "media_url": MEDIA,
            "summary": "What happened in nine.",
            "approved": {"by": "Tester", "at": "2026-10-15T10:00:00", "release": DAY0},
        },
        "youtube": {
            "title": "Nine | AgentSee Podcast, episode 9",
            "description": "desc",
            "tags": ["AgentSee", "x" * 490, "the podcast"],
            "category": 28,
            "playlist": "AgentSee Podcast",
        },
        "notes": {"youtube": "youtube.txt"},
        "files": {
            n: {
                "bytes": len(d),
                "type": "video/mp4" if n.endswith(".mp4") else "application/octet-stream",
                "sha256": hashlib.sha256(d).hexdigest(),
            }
            for n, d in files.items()
        },
        "clips": [
            {
                "index": 1,
                "slug": "the-point",
                "title": "The point",
                "file": "clips/01-the-point.mp4",
                "poster": "clips/01-the-point.png",
                "poster_jpg": "clips/01-the-point.jpg",
                "captions": "clips/01-the-point.vtt",
                "post": {
                    "text": "The point\n\nFrom episode 9.",
                    "link": EP_URL,
                    "link_at": EP_URL + "#t=42",
                    "at_hms": "00:42",
                },
                "hashtags": ["AgentSee"],
            }
        ],
        "plan": [{"asset": "episode", "day": 0, "date": DAY0}, {"asset": "clip:01-the-point", "day": 1, "date": DAY1}],
    }
    (out / "release.json").write_text(json.dumps(release))
    public = [n for n in files if n != "episode.mp4"]
    staged = {
        "slug": "ep9",
        "at": "2026-10-15T11:00:00",
        "approved": {},
        "media": {n: {"url": MEDIA + n, "sha256": "0" * 64, "state": "uploaded"} for n in public},
        "archive": {f"episodes/ep9/out/{n}": {"sha256": "0" * 64, "state": "uploaded"} for n in files},
    }
    (out / "staged.json").write_text(json.dumps(staged))
    return out


class Stub(http.server.BaseHTTPRequestHandler):
    def out(self, code, obj=None, headers=None):
        b = json.dumps(obj).encode() if obj is not None else b""
        self.send_response(code)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def body(self):
        return self.rfile.read(int(self.headers.get("Content-Length") or 0))

    def log_message(self, *_):
        pass


class StubYouTube(Stub):
    """Google's token endpoint, the resumable upload, captions, thumbnails,
    playlists. One 503 on the second chunk of every upload, to see the resume."""

    state = {
        "uploads": {},
        "playlists": [],
        "items": [],
        "captions": [],
        "thumbs": [],
        "fail_session": False,
        "metas": [],
        "aborted": set(),
        "playlist_down": False,
    }

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        s = StubYouTube.state
        if u.path == "/token":
            assert "grant_type=refresh_token" in self.body().decode()
            return self.out(200, {"access_token": "AT", "expires_in": 3600})
        assert self.headers.get("Authorization") == "Bearer AT", self.headers.get("Authorization")
        if u.path == "/upload/videos":
            if s["fail_session"]:
                s["refused"] = s.get("refused", 0) + 1
                if s["fail_session"] == "broken":
                    return self.out(403, {"error": {"message": "forbidden", "errors": [{"reason": "forbidden"}]}})
                return self.out(
                    400,
                    {
                        "error": {
                            "message": "The user has exceeded the number of videos they may upload.",
                            "errors": [{"reason": "uploadLimitExceeded"}],
                        }
                    },
                )
            meta = json.loads(self.body())
            size = int(self.headers["X-Upload-Content-Length"])
            uid = f"u{len(s['uploads']) + 1}"
            s["uploads"][uid] = {
                "size": size,
                "got": 0,
                "meta": meta,
                "failed_once": False,
                "type": self.headers["X-Upload-Content-Type"],
            }
            s["metas"].append(meta)
            return self.out(200, None, {"Location": f"http://{self.headers['Host']}/session/{uid}"})
        if u.path == "/upload/captions":
            assert "multipart/related" in self.headers["Content-Type"]
            b = self.body()
            assert b'"videoId"' in b and b"WEBVTT" in b or b"-->" in b
            s["captions"].append(b)
            return self.out(200, {"id": f"cap{len(s['captions'])}"})
        if u.path == "/upload/thumbnails/set":
            vid = urllib.parse.parse_qs(u.query)["videoId"][0]
            self.body()
            s["thumbs"].append(vid)
            if vid.startswith("VIDclip"):
                return self.out(403, {"error": {"message": "forbidden", "errors": [{"reason": "forbidden"}]}})
            return self.out(200, {"items": []})
        if u.path == "/playlists":
            meta = json.loads(self.body())
            s["playlists"].append({"id": "PL1", "snippet": {"title": meta["snippet"]["title"]}})
            return self.out(200, {"id": "PL1"})
        if u.path == "/playlistItems":
            item = json.loads(self.body())
            vid = item["snippet"]["resourceId"]["videoId"]
            if s["playlist_down"] or vid not in s["aborted"]:  # the 409 YouTube throws at the odd call, once per video
                s["aborted"].add(vid)
                return self.out(
                    409,
                    {"error": {"message": "The operation was aborted.", "errors": [{"reason": "SERVICE_UNAVAILABLE"}]}},
                )
            s["items"].append(item)
            return self.out(200, {"id": "PI1"})
        self.out(404, {"error": {"message": "no such path " + u.path}})

    def do_PUT(self):
        s = StubYouTube.state
        uid = self.path.rsplit("/", 1)[1]
        up = s["uploads"][uid]
        rng = self.headers["Content-Range"]
        data = self.body()
        if rng.startswith("bytes */"):
            return self.out(308, None, {"Range": f"bytes=0-{up['got'] - 1}"} if up["got"] else {})
        start = int(rng.split(" ")[1].split("-")[0])
        assert start == up["got"], (start, up["got"])
        if start > 0 and not up["failed_once"]:
            up["failed_once"] = True
            return self.out(503, {"error": {"message": "backend"}})
        up["got"] += len(data)
        if up["got"] >= up["size"]:
            kind = "clip" if up["type"] == "video/mp4" and up["size"] < 300 * 1024 else "ep"
            vid = f"VID{kind}{uid}"
            return self.out(200, {"id": vid, "snippet": up["meta"]["snippet"], "status": up["meta"]["status"]})
        return self.out(308, None, {"Range": f"bytes=0-{up['got'] - 1}"})

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        if u.path == "/playlists":
            return self.out(200, {"items": StubYouTube.state["playlists"]})
        if u.path == "/videos":
            q = urllib.parse.parse_qs(u.query)
            assert q["part"] == ["statistics,status"]
            items = []
            for vid in q["id"][0].split(","):
                st = (
                    {"uploadStatus": "rejected", "rejectionReason": "length", "privacyStatus": "private"}
                    if vid == "VIDbad"
                    else {"uploadStatus": "processed", "privacyStatus": "public" if vid == "VIDpublic" else "private"}
                )
                items.append(
                    {"id": vid, "statistics": {"viewCount": "12", "likeCount": "3", "commentCount": "1"}, "status": st}
                )
            return self.out(200, {"items": items})
        self.out(404, {"error": {"message": "no"}})


class StubX(Stub):
    """X's token endpoint with the rotating refresh token, the chunked media
    upload with its processing poll, and the post. The vault is FakeVault."""

    state = {"refresh": "r1", "n": 1, "refreshes": 0, "media": {}, "tweets": [], "polls": 0, "refuse": False}

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        s = StubX.state
        if u.path == "/2/oauth2/token":
            assert self.headers.get("Authorization", "").startswith("Basic "), "a confidential client sends Basic"
            q = urllib.parse.parse_qs(self.body().decode())
            assert q["grant_type"] == ["refresh_token"]
            if q["refresh_token"][0] != s["refresh"]:
                return self.out(
                    400, {"error": "invalid_request", "error_description": "Value passed for the token was invalid."}
                )
            s["n"] += 1
            s["refresh"] = f"r{s['n']}"
            s["refreshes"] += 1
            return self.out(
                200,
                {
                    "token_type": "bearer",
                    "expires_in": 7200,
                    "access_token": f"XAT{s['n']}",
                    "scope": "tweet.read tweet.write users.read media.write offline.access",
                    "refresh_token": s["refresh"],
                },
            )
        assert self.headers.get("Authorization") == f"Bearer XAT{s['n']}", self.headers.get("Authorization")
        if u.path == "/2/media/upload/initialize":
            j = json.loads(self.body())
            mid = f"m{len(s['media']) + 1}"
            s["media"][mid] = {**j, "segments": [], "got": 0, "finalized": False}
            return self.out(200, {"data": {"id": mid, "media_key": "k" + mid, "expires_after_secs": 86400}})
        m = re.match(r"^/2/media/upload/(m\d+)/(append|finalize)$", u.path)
        if m:
            mid, op = m.groups()
            up = s["media"][mid]
            if op == "append":
                ctype = self.headers["Content-Type"]
                assert ctype.startswith("multipart/form-data; boundary="), ctype
                boundary = ctype.split("boundary=", 1)[1].encode()
                idx = data = None
                for part in self.body().split(b"--" + boundary):
                    if b'name="segment_index"' in part:
                        idx = int(part.split(b"\r\n\r\n", 1)[1].strip())
                    elif b'name="media"' in part:
                        data = part.split(b"\r\n\r\n", 1)[1]
                        data = data[:-2] if data.endswith(b"\r\n") else data
                assert idx == len(up["segments"]), (idx, len(up["segments"]))
                assert data is not None and len(data) <= 5 * 1024 * 1024
                up["segments"].append(len(data))
                up["got"] += len(data)
                return self.out(204)
            assert up["got"] == up["total_bytes"], (up["got"], up["total_bytes"])
            up["finalized"] = True
            if up["media_category"] == "tweet_video":
                return self.out(
                    200, {"data": {"id": mid, "processing_info": {"state": "pending", "check_after_secs": 0}}}
                )
            return self.out(200, {"data": {"id": mid}})
        if u.path == "/2/tweets":
            j = json.loads(self.body())
            assert len(j["text"]) <= 280
            for mid in j.get("media", {}).get("media_ids", []):
                assert s["media"][mid]["finalized"]
            if s["refuse"]:
                return self.out(
                    403,
                    {"title": "Forbidden", "detail": "You are not permitted to perform this action.", "status": 403},
                )
            s["tweets"].append(j)
            return self.out(201, {"data": {"id": f"19{len(s['tweets']):04d}", "text": j["text"]}})
        self.out(404, {"title": "Not Found", "detail": u.path, "status": 404})

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        s = StubX.state
        if u.path == "/2/tweets":
            q = urllib.parse.parse_qs(u.query)
            assert "public_metrics" in q["tweet.fields"][0]
            return self.out(
                200,
                {
                    "data": [
                        {
                            "id": i,
                            "public_metrics": {
                                "impression_count": 900,
                                "like_count": 7,
                                "retweet_count": 2,
                                "reply_count": 1,
                                "quote_count": 0,
                                "bookmark_count": 4,
                            },
                            "non_public_metrics": {"url_link_clicks": 30, "user_profile_clicks": 5},
                        }
                        for i in q["ids"][0].split(",")
                    ]
                },
            )
        if u.path == "/2/media/upload":
            q = urllib.parse.parse_qs(u.query)
            assert q["command"] == ["STATUS"]
            s["polls"] += 1
            state = "in_progress" if s["polls"] % 2 else "succeeded"
            return self.out(
                200, {"data": {"id": q["media_id"][0], "processing_info": {"state": state, "check_after_secs": 0}}}
            )
        self.out(404, {"title": "Not Found", "detail": u.path, "status": 404})


class StubThreads(Stub):
    """Meta's Threads endpoints: the consent's two exchanges, debug_token, me, the publishing quota, the
    container with its status poll, the publish, the media read, the recent posts, the refresh. The vault is
    FakeVault. `mode` bends one answer: "error" (a container Meta cannot take), "limit" (a 613 with Meta's
    estimate), "bad-token" (a 190)."""

    state = {
        "mode": None,
        "token": None,
        "n": 1,
        "exchanges": 0,
        "refreshes": 0,
        "containers": {},
        "posts": [],
        "polls": 0,
        "quota": 1,
        "valid": True,
        "expires_at": 0,
        "grant_at": 0,
        "issued_at": 0,
    }

    @staticmethod
    def now():
        return int(dt.datetime.now(dt.timezone.utc).timestamp())

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        s = StubThreads.state
        q = {k: v[0] for k, v in urllib.parse.parse_qs(self.body().decode()).items()}
        if u.path == "/oauth/access_token":
            assert (q["grant_type"], q["client_id"], q["client_secret"]) == ("authorization_code", "tid", "tsec"), q
            assert q["redirect_uri"] == "https://engine.agentsee.work/meta/threads/callback", q
            if q["code"] != "CODE1":
                return self.out(400, {"error": {"message": "Invalid code", "type": "OAuthException", "code": 100}})
            s["exchanges"] += 1
            return self.out(200, {"access_token": "SL1", "token_type": "bearer", "user_id": 1784})
        if q.get("access_token") != s["token"] or s["mode"] == "bad-token":  # the mode lasts until the test ends it
            return self.out(
                400, {"error": {"message": "Invalid OAuth access token", "type": "OAuthException", "code": 190}}
            )
        if u.path == "/v1.0/1784/threads":
            if s["mode"] == "limit":
                s["mode"] = None
                usage = {"123": [{"type": "threads", "call_count": 100, "estimated_time_to_regain_access": 7}]}
                return self.out(
                    400,
                    {"error": {"message": "Application request limit reached", "type": "OAuthException", "code": 613}},
                    {"X-Business-Use-Case-Usage": json.dumps(usage)},
                )
            cid = f"c{len(s['containers']) + 1}"
            s["containers"][cid] = {**q, "status": "IN_PROGRESS", "polls": 0, "error": s["mode"] == "error"}
            s["mode"] = None
            return self.out(200, {"id": cid})
        if u.path == "/v1.0/1784/threads_publish":
            ctn = s["containers"][q["creation_id"]]
            assert ctn["status"] == "FINISHED", ctn
            ctn["status"] = "PUBLISHED"
            mid = f"m{len(s['posts']) + 1}"
            s["posts"].append(
                {
                    "id": mid,
                    "text": ctn.get("text", ""),
                    "permalink": f"https://www.threads.com/@agentsee.work/post/P{mid}",
                    "timestamp": "2026-11-06T09:00:00+0000",
                }
            )
            return self.out(200, {"id": mid})
        self.out(404, {"error": {"message": u.path, "code": 803}})

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        s = StubThreads.state
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        if u.path == "/access_token":
            assert q == {"grant_type": "th_exchange_token", "client_secret": "tsec", "access_token": "SL1"}, q
            s["token"] = "LL1"
            s["expires_at"], s["grant_at"], s["issued_at"] = (
                self.now() + 60 * 86400,
                self.now() + 90 * 86400,
                self.now(),
            )
            return self.out(200, {"access_token": "LL1", "token_type": "bearer", "expires_in": 5183944})
        if u.path == "/refresh_access_token":
            assert q["grant_type"] == "th_refresh_token"
            if q["access_token"] != s["token"]:
                return self.out(400, {"error": {"message": "Invalid OAuth access token", "code": 190}})
            s["refreshes"] += 1
            s["n"] += 1
            s["token"] = f"LL{s['n']}"
            s["expires_at"], s["grant_at"], s["issued_at"] = (
                self.now() + 60 * 86400,
                self.now() + 90 * 86400,
                self.now(),
            )
            return self.out(200, {"access_token": s["token"], "token_type": "bearer", "expires_in": 5183944})
        if q.get("access_token") != s["token"] or s["mode"] == "bad-token":  # the mode lasts until the test ends it
            return self.out(
                400, {"error": {"message": "Invalid OAuth access token", "type": "OAuthException", "code": 190}}
            )
        if u.path == "/v1.0/debug_token":
            assert q["input_token"] == s["token"]
            return self.out(
                200,
                {
                    "data": {
                        "app_id": "123",
                        "type": "USER",
                        "application": "AgentSee publisher",
                        "data_access_expires_at": s["grant_at"],
                        "expires_at": s["expires_at"],
                        "is_valid": s["valid"],
                        "issued_at": s["issued_at"],
                        "scopes": list(threads.SCOPES),
                        "user_id": "1784",
                    }
                },
            )
        if u.path == "/v1.0/me":
            return self.out(200, {"id": "1784", "username": "agentsee.work"})
        if u.path == "/v1.0/1784/threads_publishing_limit":
            return self.out(
                200, {"data": [{"quota_usage": s["quota"], "config": {"quota_total": 250, "quota_duration": 86400}}]}
            )
        if u.path == "/v1.0/1784/threads":
            return self.out(200, {"data": list(reversed(s["posts"]))})
        if u.path == "/v1.0/1784/threads_insights":
            if q["metric"] == "clicks":
                links = [{"value": 9, "link_url": "https://agentsee.work/p/e9thc01"}, {"value": 2, "link_url": "x"}]
                return self.out(200, {"data": [{"name": "clicks", "period": "day", "link_total_values": links}]})
            data = [
                {
                    "name": "views",
                    "period": "day",
                    "values": [{"value": 300, "end_time": "a"}, {"value": 40, "end_time": "b"}],
                },
                {"name": "likes", "period": "day", "total_value": {"value": 11}},
                {"name": "replies", "period": "day", "total_value": {"value": 3}},
                {"name": "reposts", "period": "day", "total_value": {"value": 2}},
                {"name": "quotes", "period": "day", "total_value": {"value": 1}},
                {"name": "followers_count", "period": "day", "total_value": {"value": 150}},
            ]
            return self.out(200, {"data": [d for d in data if d["name"] in q["metric"].split(",")]})
        m = re.fullmatch(r"/v1.0/(m\d+)/insights", u.path)
        if m:
            values = {"views": 120, "likes": 7, "replies": 1, "reposts": 2, "quotes": 0, "shares": 4}
            data = [
                {
                    "name": k,
                    "period": "lifetime",
                    "values": [{"value": v}],
                    "title": k,
                    "id": f"{m.group(1)}/insights/{k}",
                }
                for k, v in values.items()
                if k in q["metric"].split(",")
            ]
            return self.out(200, {"data": data})
        m = re.fullmatch(r"/v1.0/(c\d+)", u.path)
        if m:
            ctn = s["containers"][m.group(1)]
            s["polls"] += 1
            ctn["polls"] += 1
            if ctn["status"] == "IN_PROGRESS" and ctn["polls"] >= 2:
                ctn["status"] = "ERROR" if ctn["error"] else "FINISHED"
            ans = {"id": m.group(1), "status": ctn["status"]}
            if ctn["status"] == "ERROR":
                ans["error_message"] = "FAILED_DOWNLOADING_VIDEO"
            return self.out(200, ans)
        m = re.fullmatch(r"/v1.0/(m\d+)", u.path)
        if m:
            p = next(x for x in s["posts"] if x["id"] == m.group(1))
            return self.out(200, {**p, "shortcode": "P" + p["id"]})
        self.out(404, {"error": {"message": u.path, "code": 803}})


class StubInstagram(Stub):
    """Meta's Graph API for the Instagram account: which account the token serves, debug_token with the app's
    own token, the publishing quota, the container with its status poll, the publish, the media read and the
    recent media. `mode` bends one answer: "error" (a container Meta cannot take), "limit" (a 613 with Meta's
    estimate), "bad-token" (a 190), "restricted" (subcode 2207050)."""

    IG = "17841400001"
    state = {
        "mode": None,
        "containers": {},
        "posts": [],
        "polls": 0,
        "quota": 2,
        "valid": True,
        "asked": 0,
        "assigned": True,  # the account shared at the token's login, under /me/assigned_instagram_accounts
        "granular": None,  # the ids debug_token names under granular_scopes; None for the account itself
    }

    def no(self):
        s = StubInstagram.state
        if s["mode"] == "bad-token":
            return self.out(
                400, {"error": {"message": "Invalid OAuth access token", "type": "OAuthException", "code": 190}}
            )
        if s["mode"] == "restricted":
            return self.out(
                400,
                {
                    "error": {
                        "message": "The user is not allowed to perform this action",
                        "type": "OAuthException",
                        "code": 10,
                        "error_subcode": 2207050,
                    }
                },
            )
        return False

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        s = StubInstagram.state
        q = {k: v[0] for k, v in urllib.parse.parse_qs(self.body().decode()).items()}
        if q.get("access_token") != "IGTOK":
            return self.out(400, {"error": {"message": "Invalid OAuth access token", "code": 190}})
        if self.no() is not False:
            return None
        if u.path == f"/v27.0/{self.IG}/media":
            if s["mode"] == "limit":
                s["mode"] = None
                usage = {
                    "call_count": 100,
                    "total_cputime": 25,
                    "total_time": 25,
                    "estimated_time_to_regain_access": 12,
                }
                return self.out(
                    400,
                    {"error": {"message": "Application request limit reached", "type": "OAuthException", "code": 613}},
                    {"X-App-Usage": json.dumps(usage)},
                )
            cid = f"c{len(s['containers']) + 1}"
            s["containers"][cid] = {**q, "status_code": "IN_PROGRESS", "polls": 0, "error": s["mode"] == "error"}
            s["mode"] = None
            return self.out(200, {"id": cid})
        if u.path == f"/v27.0/{self.IG}/media_publish":
            ctn = s["containers"][q["creation_id"]]
            assert ctn["status_code"] == "FINISHED", ctn
            ctn["status_code"] = "PUBLISHED"
            mid = f"m{len(s['posts']) + 1}"
            reel = ctn.get("media_type") == "REELS"
            s["posts"].append(
                {
                    "id": mid,
                    "caption": ctn.get("caption", ""),
                    "permalink": f"https://www.instagram.com/{'reel/R' if reel else 'p/P'}{mid}/",
                    "shortcode": f"{'R' if reel else 'P'}{mid}",
                    "timestamp": "2026-11-06T09:00:00+0000",
                    "media_product_type": "REELS" if reel else "FEED",
                    "like_count": 5,
                    "comments_count": 2,
                }
            )
            return self.out(200, {"id": mid})
        self.out(404, {"error": {"message": u.path, "code": 803}})

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        s = StubInstagram.state
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        if u.path == "/v27.0/debug_token":
            assert (q["access_token"], q["input_token"]) == ("iid|isec", "IGTOK"), q
            return self.out(
                200,
                {
                    "data": {
                        "app_id": "456",
                        "type": "USER",
                        "application": "AgentSee engine",
                        "data_access_expires_at": 0,
                        "expires_at": 0,
                        "is_valid": s["valid"],
                        "issued_at": 1762400000,
                        "scopes": ["instagram_basic", "instagram_content_publish", "instagram_manage_insights"],
                        "granular_scopes": [
                            {"scope": sc, "target_ids": [self.IG] if s["granular"] is None else s["granular"]}
                            for sc in ("instagram_basic", "instagram_content_publish")
                        ],
                        "user_id": "100000001",
                    }
                },
            )
        if q.get("access_token") != "IGTOK":
            return self.out(400, {"error": {"message": "Invalid OAuth access token", "code": 190}})
        if self.no() is not False:
            return None
        if u.path == "/v27.0/me/assigned_instagram_accounts":
            s["asked"] += 1
            return self.out(200, {"data": [{"id": self.IG, "username": "agentsee.work"}] if s["assigned"] else []})
        if u.path == f"/v27.0/{self.IG}" and q.get("fields") == "id,username":
            return self.out(200, {"id": self.IG, "username": "agentsee.work"})
        if u.path == f"/v27.0/{self.IG}/content_publishing_limit":
            return self.out(
                200, {"data": [{"quota_usage": s["quota"], "config": {"quota_total": 100, "quota_duration": 86400}}]}
            )
        if u.path == f"/v27.0/{self.IG}/media":
            return self.out(200, {"data": list(reversed(s["posts"]))})
        if u.path == f"/v27.0/{self.IG}":
            return self.out(200, {"id": self.IG, "followers_count": 42, "media_count": 7})
        if u.path == f"/v27.0/{self.IG}/insights":
            if q["metric"] == "follower_count":  # under a hundred followers
                return self.out(400, {"error": {"message": "(#100) Not enough followers for this metric", "code": 100}})
            assert (q["period"], q["metric_type"]) == ("day", "total_value"), q
            values = {"reach": 80, "views": 200, "accounts_engaged": 9, "total_interactions": 14}
            data = [
                {"name": k, "period": "day", "total_value": {"value": v}, "id": f"{self.IG}/insights/{k}/day"}
                for k, v in values.items()
                if k in q["metric"].split(",")
            ]
            return self.out(200, {"data": data})
        m = re.fullmatch(r"/v27.0/(m\d+)/insights", u.path)
        if m:
            p = next(x for x in s["posts"] if x["id"] == m.group(1))
            values = {
                "views": 500,
                "reach": 410,
                "likes": 5,
                "comments": 2,
                "saved": 6,
                "shares": 3,
                "total_interactions": 16,
            }
            if p["media_product_type"] == "REELS":
                values.update(
                    ig_reels_avg_watch_time=8500, ig_reels_video_view_total_time=4225000, reels_skip_rate=0.31
                )
            else:
                values.update(follows=1, profile_visits=12)
            asked = q["metric"].split(",")
            assert all(k in values for k in asked), (asked, p["media_product_type"])
            data = [
                {"name": k, "period": "lifetime", "values": [{"value": v}]} for k, v in values.items() if k in asked
            ]
            return self.out(200, {"data": data})
        m = re.fullmatch(r"/v27.0/(c\d+)", u.path)
        if m:
            ctn = s["containers"][m.group(1)]
            s["polls"] += 1
            ctn["polls"] += 1
            if ctn["status_code"] == "IN_PROGRESS" and ctn["polls"] >= 2:
                ctn["status_code"] = "ERROR" if ctn["error"] else "FINISHED"
            ans = {"id": m.group(1), "status_code": ctn["status_code"]}
            if ctn["status_code"] == "ERROR":
                ans["status"] = "Error: Media download failed (error_subcode: 2207026)"
            return self.out(200, ans)
        m = re.fullmatch(r"/v27.0/(m\d+)", u.path)
        if m:
            return self.out(200, next(x for x in s["posts"] if x["id"] == m.group(1)))
        self.out(404, {"error": {"message": u.path, "code": 803}})


class FakeR2(Stub):
    """R2's S3 face, as far as the engine uses it: PUT, GET and HEAD of one
    object at a time under /bucket/key, with the SigV4 shape of every
    request checked and the payload hash verified against the body. The
    archive's objects are kept by their key; the media bucket's with
    `media-test/` before it."""

    state = {"objects": {}, "requests": []}

    def check(self, body):
        auth = self.headers.get("Authorization", "")
        assert auth.startswith("AWS4-HMAC-SHA256 Credential=AKID/"), auth
        assert "/auto/s3/aws4_request, SignedHeaders=" in auth and "Signature=" in auth, auth
        assert self.headers.get("x-amz-content-sha256") == hashlib.sha256(body).hexdigest(), "payload hash"
        assert re.fullmatch(r"\d{8}T\d{6}Z", self.headers.get("x-amz-date", "")), "x-amz-date"
        bucket, _, key = urllib.parse.urlsplit(self.path).path.lstrip("/").partition("/")
        assert bucket in ("archive-test", "media-test"), bucket
        if bucket == "media-test":
            key = "media-test/" + key
        FakeR2.state["requests"].append((self.command, key))
        return key

    def listing(self):
        """ListObjectsV2 with a delimiter, two entries to a page so the continuation is walked."""
        q = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(self.path).query))
        assert q.get("list-type") == "2", q
        prefix, delim = q.get("prefix", ""), q.get("delimiter")
        folders, keys = set(), []
        for k in sorted(FakeR2.state["objects"]):
            if not k.startswith(prefix):
                continue
            rest = k[len(prefix) :]
            if delim and delim in rest:
                folders.add(prefix + rest.split(delim)[0] + delim)
            else:
                keys.append(k)
        entries = [("CommonPrefixes", "Prefix", f) for f in sorted(folders)] + [("Contents", "Key", k) for k in keys]
        start = int(q.get("continuation-token", "0"))
        page, more = entries[start : start + 2], len(entries) > start + 2
        xml = '<?xml version="1.0" encoding="UTF-8"?><ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
        xml += f"<Name>archive-test</Name><Prefix>{prefix}</Prefix><IsTruncated>{str(more).lower()}</IsTruncated>"
        if more:
            xml += f"<NextContinuationToken>{start + 2}</NextContinuationToken>"
        xml += "".join(f"<{outer}><{inner}>{v}</{inner}></{outer}>" for outer, inner, v in page)
        data = (xml + "</ListBucketResult>").encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/xml")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_PUT(self):
        body = self.body()
        key = self.check(body)
        meta = {k.lower()[11:]: v for k, v in self.headers.items() if k.lower().startswith("x-amz-meta-")}
        FakeR2.state["objects"][key] = {
            "body": body,
            "type": self.headers.get("Content-Type"),
            "meta": meta,
            "cache": self.headers.get("Cache-Control"),
        }
        self.out(200)

    def do_HEAD(self):
        key = self.check(b"")
        o = FakeR2.state["objects"].get(key)
        if not o:
            return self.out(404)
        self.send_response(200)
        self.send_header("Content-Length", str(len(o["body"])))
        self.send_header("Content-Type", o["type"] or "application/octet-stream")
        self.send_header("ETag", '"' + hashlib.md5(o["body"], usedforsecurity=False).hexdigest() + '"')
        for k, v in o["meta"].items():
            self.send_header("x-amz-meta-" + k, v)
        self.end_headers()

    def do_GET(self):
        key = self.check(b"")
        if not key:
            return self.listing()
        o = FakeR2.state["objects"].get(key)
        if not o:
            return self.out(404, {"error": "NoSuchKey"})
        self.send_response(200)
        self.send_header("Content-Length", str(len(o["body"])))
        self.send_header("Content-Type", o["type"] or "application/octet-stream")
        for k, v in o["meta"].items():
            self.send_header("x-amz-meta-" + k, v)
        self.end_headers()
        self.wfile.write(o["body"])


class StubReach(Stub):
    """Analytics Engine's SQL endpoint with a day of the two datasets, Bluesky's
    public API, a Mastodon instance's status endpoint, the YouTube Analytics API."""

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        if u.path.endswith("/analytics_engine/sql"):
            assert self.headers.get("Authorization") == "Bearer cf"
            q = self.body().decode()
            assert "FORMAT JSON" in q and "INTERVAL" in q, q
            t = lambda m: (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=m)).strftime("%Y-%m-%d %H:%M:%S")  # noqa: E731
            if "podcast_media" in q:
                row = lambda m, ua, h, st, b: {  # noqa: E731
                    "timestamp": t(m),
                    "index1": "podcast/ep9/episode.mp3",
                    "blob3": ua,
                    "blob4": "GB",
                    "blob5": h,
                    "blob6": "",
                    "double1": st,
                    "double2": b,
                    "double3": 0,
                    "double4": b - 1,
                    "double5": 12000000,
                }
                rows = [
                    row(50, "Overcast/2024 (+http://overcast.fm/; iOS podcast app)", "h1", 206, 2000000),
                    row(40, "Overcast/2024 (+http://overcast.fm/; iOS podcast app)", "h1", 206, 3000000),
                    row(30, "Googlebot/2.1 (+http://www.google.com/bot.html)", "h2", 200, 12000000),
                    row(20, "Mozilla/5.0 (Macintosh) AppleWebKit/605 Version/17 Safari/605", "h3", 206, 100000),
                    row(10, "python-requests/2.31", "h4", 200, 12000000),
                    row(5, "Overcast/2024 (+http://overcast.fm/; iOS podcast app)", "h5", 304, 0),
                ]
                return self.out(200, {"meta": [], "data": rows, "rows": len(rows)})
            if "podcast_links" in q:
                rows = [
                    {
                        "timestamp": t(45),
                        "index1": "e9yte",
                        "blob2": "Mozilla/5.0 (iPhone) Safari",
                        "blob3": "GB",
                        "blob4": "h1",
                        "blob5": "https://www.youtube.com",
                        "double1": 302,
                    },
                    {
                        "timestamp": t(44),
                        "index1": "nope",
                        "blob2": "curl/8",
                        "blob3": "US",
                        "blob4": "h9",
                        "blob5": "",
                        "double1": 404,
                    },
                ]
                return self.out(200, {"meta": [], "data": rows, "rows": len(rows)})
        self.out(404, {"error": "no such path " + u.path})

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        if u.path == "/xrpc/com.atproto.identity.resolveHandle":
            assert q["handle"] == ["agentsee.work"]
            return self.out(200, {"did": "did:plc:test"})
        if u.path == "/xrpc/app.bsky.feed.getPosts":
            return self.out(
                200,
                {
                    "posts": [
                        {
                            "uri": uri,
                            "cid": "c",
                            "likeCount": 5,
                            "repostCount": 2,
                            "replyCount": 1,
                            "quoteCount": 0,
                            "bookmarkCount": 3,
                        }
                        for uri in q["uris"]
                    ]
                },
            )
        if u.path == "/api/v1/statuses/123":
            return self.out(
                200,
                {
                    "id": "123",
                    "url": "x",
                    "created_at": "2026-10-20T09:00:00Z",
                    "favourites_count": 4,
                    "reblogs_count": 1,
                    "replies_count": 0,
                },
            )
        if u.path == "/analytics/reports":
            assert q["ids"] == ["channel==MINE"] and q["dimensions"] == ["video"] and q["sort"] == ["-views"]
            ids = q["filters"][0].removeprefix("video==").split(",")
            names = ["video"] + collect.YT_METRICS.split(",")
            return self.out(
                200,
                {
                    "columnHeaders": [{"name": n} for n in names],
                    "rows": [[v, 12, 50.5, 31.2, 61.0, 3, 1, 2, 1] for v in ids],
                },
            )
        self.out(404, {"error": "no such path " + u.path})


class StubBluesky(Stub):
    """The entryway and the PDS in one: a session, a service token, blobs, the
    video service with a job that needs two polls, and the record."""

    state = {"records": [], "blobs": [], "videos": [], "polls": 0, "auths": []}

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        s = StubBluesky.state
        base = f"http://{self.headers['Host']}"
        if u.path == "/xrpc/com.atproto.server.createSession":
            d = json.loads(self.body())
            assert d == {"identifier": "agentsee.work", "password": "app-pass"}, d
            return self.out(
                200,
                {
                    "accessJwt": "JWT",
                    "refreshJwt": "R",
                    "did": "did:plc:test",
                    "handle": "agentsee.work",
                    "didDoc": {
                        "service": [
                            {"id": "#atproto_pds", "type": "AtprotoPersonalDataServer", "serviceEndpoint": base}
                        ]
                    },
                },
            )
        if u.path == "/xrpc/com.atproto.repo.uploadBlob":
            assert self.headers.get("Authorization") == "Bearer JWT"
            data = self.body()
            s["blobs"].append((self.headers["Content-Type"], len(data)))
            return self.out(
                200,
                {
                    "blob": {
                        "$type": "blob",
                        "ref": {"$link": "bafyimg"},
                        "mimeType": self.headers["Content-Type"],
                        "size": len(data),
                    }
                },
            )
        if u.path == "/xrpc/app.bsky.video.uploadVideo":
            assert self.headers.get("Authorization") == "Bearer SVC", self.headers.get("Authorization")
            assert self.headers["Content-Type"] == "video/mp4"
            q = urllib.parse.parse_qs(u.query)
            s["videos"].append((q["did"][0], q["name"][0], len(self.body())))
            return self.out(200, {"jobId": "j1", "did": q["did"][0], "state": "JOB_STATE_CREATED"})
        if u.path == "/xrpc/com.atproto.repo.createRecord":
            assert self.headers.get("Authorization") == "Bearer JWT"
            d = json.loads(self.body())
            assert d["repo"] == "did:plc:test" and d["collection"] == "app.bsky.feed.post"
            s["records"].append(d["record"])
            return self.out(200, {"uri": f"at://did:plc:test/app.bsky.feed.post/3k{len(s['records'])}", "cid": "c"})
        self.out(404, {"error": "NotFound", "message": "no such path " + u.path})

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = urllib.parse.parse_qs(u.query)
        s = StubBluesky.state
        if u.path == "/xrpc/com.atproto.server.getServiceAuth":
            assert self.headers.get("Authorization") == "Bearer JWT"
            s["auths"].append(q)
            assert q["aud"] == ["did:web:127.0.0.1"] and q["lxm"] == ["com.atproto.repo.uploadBlob"], q
            return self.out(200, {"token": "SVC"})
        if u.path == "/xrpc/app.bsky.video.getJobStatus":
            s["polls"] += 1
            if s["polls"] % 2:
                return self.out(
                    200, {"jobStatus": {"jobId": q["jobId"][0], "state": "JOB_STATE_PROCESSING", "progress": 50}}
                )
            return self.out(
                200,
                {
                    "jobStatus": {
                        "jobId": q["jobId"][0],
                        "state": "JOB_STATE_COMPLETED",
                        "blob": {"$type": "blob", "ref": {"$link": "bafyvid"}, "mimeType": "video/mp4", "size": 1},
                    }
                },
            )
        self.out(404, {"error": "NotFound", "message": "no"})


class StubMastodon(Stub):
    """An instance: the media upload (an image at once, a video after a poll), the status."""

    state = {"media": [], "statuses": [], "polls": 0}

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        s = StubMastodon.state
        assert self.headers.get("Authorization") == "Bearer MTOK"
        if u.path == "/api/v2/media":
            ct = self.headers["Content-Type"]
            assert ct.startswith("multipart/form-data; boundary=")
            body = self.body()
            m = re.search(rb'name="file"; filename="([^"]+)"\r\nContent-Type: ([^\r]+)\r\n\r\n', body)
            d = re.search(rb'name="description"\r\n\r\n([^\r]*)\r\n', body)
            s["media"].append(
                {"file": m.group(1).decode(), "type": m.group(2).decode(), "description": d.group(1).decode()}
            )
            mid = f"m{len(s['media'])}"
            if m.group(2) == b"video/mp4":
                return self.out(202, {"id": mid, "type": "video", "url": None})
            return self.out(200, {"id": mid, "type": "image", "url": f"http://{self.headers['Host']}/media/{mid}"})
        if u.path == "/api/v1/statuses":
            assert self.headers.get("Idempotency-Key", "").startswith("agentsee-post-")
            form = urllib.parse.parse_qs(self.body().decode())
            s["statuses"].append({"form": form, "key": self.headers["Idempotency-Key"]})
            sid = str(100 + len(s["statuses"]))
            return self.out(200, {"id": sid, "url": f"http://{self.headers['Host']}/@agentseework/{sid}", "uri": "x"})
        self.out(404, {"error": "no such path " + u.path})

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        s = StubMastodon.state
        m = re.fullmatch(r"/api/v1/statuses/(\d+)", u.path)
        if m:
            return self.out(
                200,
                {
                    "id": m.group(1),
                    "url": f"http://{self.headers['Host']}/@agentseework/{m.group(1)}",
                    "created_at": "2026-10-20T09:00:00Z",
                    "favourites_count": 4,
                    "reblogs_count": 1,
                    "replies_count": 0,
                },
            )
        m = re.fullmatch(r"/api/v1/media/(m\d+)", u.path)
        if m:
            s["polls"] += 1
            if s["polls"] % 2:
                return self.out(206, {"id": m.group(1), "url": None})
            return self.out(200, {"id": m.group(1), "url": f"http://{self.headers['Host']}/media/{m.group(1)}"})
        self.out(404, {"error": "no"})


class FakeVault:
    """One item the engine writes, in memory. Can refuse one write."""

    def __init__(self, value, item="X podcast token"):
        self.value, self.fail_write, self.writes, self.item, self.fields = value, False, 0, item, {}

    def read(self, vault_, item, field):
        assert (vault_, item, field) == ("Engineering", self.item, "credential")
        return self.value

    def write(self, vault_, item, field, value):
        assert (vault_, item) == ("Engineering", self.item)
        if field != "credential":  # the item's other fields (a username the consent fills in)
            self.fields[field] = value
            return
        self.writes += 1
        if self.fail_write:
            self.fail_write = False
            raise vault.VaultError("no session")
        self.value = value


class FakeLinear:
    """Linear's token endpoint and its GraphQL, as far as engine/linear.py
    uses them, in memory: a rotating refresh token, one issue, labels,
    comments, and a failure to order."""

    def __init__(self):
        self.refresh, self.access, self.n = "lr1", None, 0
        self.issues = {
            "AGE-73": {
                "id": "i-73",
                "identifier": "AGE-73",
                "title": "Ada Lovelace, on engines",
                "url": "https://linear.app/agentsee/issue/AGE-73",
                "labelIds": [],
                "dueDate": None,
                "team": {"id": "t-age", "key": "AGE"},
            }
        }
        self.labels, self.comments, self.calls = {}, [], []
        self.fail = None  # a status to answer the next GraphQL call with, once
        self.refuse = None  # an operation to answer with Linear's "not allowed to take action", every time

    def __call__(self, url, data, headers, timeout=30):
        if url.endswith("/oauth/token"):
            f = urllib.parse.parse_qs(data.decode())
            if (f.get("grant_type"), f.get("client_id"), f.get("client_secret")) != (
                ["refresh_token"],
                ["lcid"],
                ["lcs"],
            ):
                return 400, b'{"error":"invalid_request"}'
            if f.get("refresh_token") != [self.refresh]:
                return 400, b'{"error":"invalid_grant","error_description":"The refresh token is invalid"}'
            self.n += 1
            self.refresh, self.access = f"lr{self.n + 1}", f"la{self.n}"
            tok = {
                "access_token": self.access,
                "token_type": "Bearer",
                "expires_in": 86399,
                "scope": "read write issues:create comments:create",
                "refresh_token": self.refresh,
            }
            return 200, json.dumps(tok).encode()
        if headers.get("Authorization") != f"Bearer {self.access}":
            return 401, b'{"errors":[{"message":"Authentication required, not authenticated"}]}'
        if self.fail:
            status, self.fail = self.fail, None
            return status, b'{"errors":[{"message":"Something went wrong"}]}'
        q = json.loads(data)
        op, v = q["operationName"], q["variables"]
        self.calls.append(op)
        if self.refuse == op:
            return 200, b'{"errors":[{"message":"not allowed to take action"}]}'
        return 200, json.dumps({"data": self.answer(op, v)}).encode()

    def by_id(self, uuid):
        return next(i for i in self.issues.values() if i["id"] == uuid)

    def answer(self, op, v):
        if op == "Me":
            return {"viewer": {"id": "app-1", "name": "AgentSee Engine"}}
        if op == "Issue":
            return {
                "issue": self.issues.get(v["id"]) or next((i for i in self.issues.values() if i["id"] == v["id"]), None)
            }
        if op == "Notes":
            i = self.issues.get(v["id"])
            return {"issue": {k: i.get(k) for k in ("id", "identifier", "title", "description")} if i else None}
        if op == "Issues":
            hits = [i for i in self.issues.values() if v["text"].lower() in i["title"].lower()]
            return {"issues": {"nodes": [{**i, "state": {"name": "Backlog"}} for i in hits]}}
        if op == "Team":
            return {"teams": {"nodes": [{"id": "t-age"}] if v["key"] == "AGE" else []}}
        if op == "Project":
            return {"projects": {"nodes": [{"id": "p-pod"}] if v["name"] == "Podcast" else []}}
        if op == "Labels":
            return {
                "issueLabels": {"nodes": [x for x in self.labels.values() if x["name"].lower() == v["name"].lower()]}
            }
        if op == "Label":
            lid = f"l-{len(self.labels) + 1}"
            self.labels[lid] = {"id": lid, "name": v["name"], "team": {"id": v["team"]}}
            return {"issueLabelCreate": {"success": True, "issueLabel": {"id": lid}}}
        if op == "Update":
            i = self.by_id(v["id"])
            i.update({k: v["input"][k] for k in ("labelIds", "dueDate") if k in v["input"]})
            return {"issueUpdate": {"success": True, "issue": i}}
        if op == "Comment":
            i = self.by_id(v["issue"])
            self.comments.append((i["identifier"], v["body"]))
            n = len(self.comments)
            return {"commentCreate": {"success": True, "comment": {"id": f"c-{n}", "url": f"{i['url']}#comment-{n}"}}}
        if op == "Create":
            n = 100 + len(self.issues)
            i = {
                "id": f"i-{n}",
                "identifier": f"AGE-{n}",
                "title": v["input"]["title"],
                "description": v["input"].get("description"),
                "url": f"https://linear.app/agentsee/issue/AGE-{n}",
                "labelIds": v["input"].get("labelIds", []),
                "dueDate": None,
                "team": {"id": v["input"]["teamId"], "key": "AGE"},
            }
            self.issues[i["identifier"]] = i
            return {"issueCreate": {"success": True, "issue": i}}
        if op == "Documents":
            i = self.issues.get(v["id"])
            docs = [{"id": "d-1", "title": "Guest release, version 1", "content": RELEASE_TEXT}]
            return {"issue": {"documents": {"nodes": docs}} if i else None}
        if op == "CommentUpdate":
            n = int(v["id"].split("-")[1])
            ident = self.comments[n - 1][0]
            self.comments[n - 1] = (ident, v["body"])
            url = f"{self.issues[ident]['url']}#comment-{n}"
            return {"commentUpdate": {"success": True, "comment": {"id": v["id"], "url": url}}}
        raise AssertionError(f"FakeLinear has no answer for {op}")


class FakeStream(io.BytesIO):
    """A response engine/idea.py reads line by line, with a status."""

    def __init__(self, status, body):
        super().__init__(body)
        self.status = status


class GatedStream:
    """FakeStream, but held after its first text delta until the test lets it on: a reply taking its time."""

    def __init__(self, body, gate):
        self.status, self.lines, self.gate = 200, body.splitlines(keepends=True), gate

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __iter__(self):
        held = False
        for line in self.lines:
            yield line
            if not held and b'"text_delta"' in line:
                held = True
                self.gate.wait(10)

    def read(self):
        return b""


class FakeAnthropic:
    """The Messages API's stream, as far as engine/idea.py reads it: scripted
    replies as server-sent events with usage, a thinking block with nothing in
    it first; a status to fail with, once; a gate to hold the next reply at its
    first word, once; every payload kept."""

    def __init__(self):
        self.replies, self.payloads, self.fail, self.gate = [], [], None, None
        self.stops = []  # a stop reason per scripted reply; end_turn when none is given

    def __call__(self, url, data, headers, timeout=None):
        payload = json.loads(data)
        self.payloads.append((payload, headers))
        stop = self.stops.pop(0) if self.stops else "end_turn"
        if self.fail:
            status, self.fail = self.fail, None
            return FakeStream(status, b'{"type":"error","error":{"type":"overloaded_error","message":"Overloaded"}}')
        n = sum(1 for m in payload["messages"] if m["role"] == "user")
        text = (
            self.replies.pop(0)
            if self.replies
            else f"That is the spine ({n}). What have you actually done that earns it?"
        )
        events = [
            (
                "message_start",
                {
                    "type": "message_start",
                    "message": {
                        "id": "msg_1",
                        "model": payload["model"],
                        "usage": {"input_tokens": 1000, "cache_read_input_tokens": 500, "output_tokens": 1},
                    },
                },
            ),
            (
                "content_block_start",
                {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}},
            ),
            ("content_block_stop", {"type": "content_block_stop", "index": 0}),
            (
                "content_block_start",
                {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}},
            ),
        ]
        for i in range(0, len(text), 7):
            events.append(
                (
                    "content_block_delta",
                    {
                        "type": "content_block_delta",
                        "index": 1,
                        "delta": {"type": "text_delta", "text": text[i : i + 7]},
                    },
                )
            )
        events += [
            ("content_block_stop", {"type": "content_block_stop", "index": 1}),
            (
                "message_delta",
                {"type": "message_delta", "delta": {"stop_reason": stop}, "usage": {"output_tokens": 50}},
            ),
            ("message_stop", {"type": "message_stop"}),
        ]
        body = "".join(f"event: {e}\ndata: {json.dumps(d)}\n\n" for e, d in events).encode("utf-8")
        if self.gate:
            gate, self.gate = self.gate, None
            return GatedStream(body, gate)
        return FakeStream(200, body)


class FakeSMTP:
    """smtplib.SMTP_SSL as far as engine/mail.py uses it: a context manager
    with login and send_message. Keeps what was sent; can refuse once, and can hang up on the next `hangups`
    connections the way Stalwart's throttle does, closing before a word is said."""

    sent, logins, opened, fail, hangups = [], [], [], None, 0

    def __init__(self, host, port, timeout=None):
        FakeSMTP.opened.append((host, port, timeout))
        if FakeSMTP.hangups:
            FakeSMTP.hangups -= 1
            raise smtplib.SMTPServerDisconnected("Connection unexpectedly closed")

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def login(self, user, password):
        FakeSMTP.logins.append((user, password))
        if FakeSMTP.fail == "login":
            FakeSMTP.fail = None
            raise smtplib.SMTPAuthenticationError(535, b"5.7.8 Authentication credentials invalid")

    def send_message(self, m):
        if FakeSMTP.fail == "send":
            FakeSMTP.fail = None
            raise smtplib.SMTPDataError(451, b"4.3.0 try later")
        FakeSMTP.sent.append(m)


RELEASE_TEXT = """# Appearing on the AgentSee podcast

This is the agreement between you and AgentSee about the conversation we are
about to record, in plain words, by us and not by a lawyer.

## What we record

A conversation with you, on video and audio, over a video link.

## What we may publish

The recording, edited, in full and in parts, with captions and your name.

- On [agentsee.work](<https://agentsee.work>) and on **YouTube**.
- On podcast apps and social networks; the [privacy notice](<https://agentsee.work/privacy/>) covers the rest.

## Signing

Your typed name and your drawn signature, with the record, are how you agree.
"""


def test_png(w=16, h=8):
    """A valid PNG, RGBA, opaque black, of a size a signature could have."""

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + b"\x00\x00\x00\xff" * w for _ in range(h))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b"")
    )


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class EngineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(cls.tmp.name)
        cls.src = fixture(root)
        cls.db = root / "ledger.sqlite"
        cls.stub = http.server.HTTPServer(("127.0.0.1", 0), StubYouTube)
        threading.Thread(target=cls.stub.serve_forever, daemon=True).start()
        base = f"http://127.0.0.1:{cls.stub.server_address[1]}"
        youtube.TOKEN_URL, youtube.API, youtube.UPLOAD = base + "/token", base, base + "/upload"
        youtube.CHUNK = 256 * 1024
        youtube.PLAYLIST_WAIT = (0, 0)
        cls.env = {"YOUTUBE_CLIENT_ID": "id", "YOUTUBE_CLIENT_SECRET": "s", "YOUTUBE_REFRESH_TOKEN": "r"}
        cls.xstub = http.server.HTTPServer(("127.0.0.1", 0), StubX)
        threading.Thread(target=cls.xstub.serve_forever, daemon=True).start()
        xbase = f"http://127.0.0.1:{cls.xstub.server_address[1]}"
        x.TOKEN_URL, x.API, x.CHUNK = xbase + "/2/oauth2/token", xbase + "/2", 64 * 1024
        cls.vault = FakeVault("r1")
        x.vault = cls.vault
        ledger.CONFIG["x"] = {"vault": "Engineering", "item": "X podcast token", "field": "credential"}
        plan.ACCOUNTS["x"]["adapter"] = "x"  # the switch-on, here regardless of accounts.json
        cls.xenv = {"X_APP_ID": "cid", "X_APP_SECRET": "cs", "X_TOKEN": "123", "X_TOKEN_SECRET": "r1"}
        cls.r2 = http.server.HTTPServer(("127.0.0.1", 0), FakeR2)
        threading.Thread(target=cls.r2.serve_forever, daemon=True).start()
        cls.r2env = {
            "R2_ACCOUNT_ID": "acct",
            "R2_ARCHIVE_BUCKET": "archive-test",
            "AWS_ACCESS_KEY_ID": "AKID",
            "AWS_SECRET_ACCESS_KEY": "secret",
            "R2_ENDPOINT": f"http://127.0.0.1:{cls.r2.server_address[1]}",
        }
        cls.reach = http.server.HTTPServer(("127.0.0.1", 0), StubReach)
        threading.Thread(target=cls.reach.serve_forever, daemon=True).start()
        rbase = f"http://127.0.0.1:{cls.reach.server_address[1]}"
        collect.SQL_URL = rbase + "/client/v4/accounts/{account}/analytics_engine/sql"
        collect.BSKY, collect.ANALYTICS = rbase + "/xrpc", rbase + "/analytics"
        cls.rbase = rbase
        cls.bsky = http.server.HTTPServer(("127.0.0.1", 0), StubBluesky)
        threading.Thread(target=cls.bsky.serve_forever, daemon=True).start()
        bluesky.ENTRY = bluesky.VIDEO = f"http://127.0.0.1:{cls.bsky.server_address[1]}"
        bluesky.POLL = 0
        cls.masto = http.server.HTTPServer(("127.0.0.1", 0), StubMastodon)
        threading.Thread(target=cls.masto.serve_forever, daemon=True).start()
        mastodon.POLL = 0
        cls.senv = {
            "BLUESKY_IDENTIFIER": "agentsee.work",
            "BLUESKY_APP_PASSWORD": "app-pass",
            "MASTODON_ACCESS_TOKEN": "MTOK",
            "MASTODON_INSTANCE": f"http://127.0.0.1:{cls.masto.server_address[1]}",
        }
        cls.data = root / "data"
        os.environ["ENGINE_DATA"] = str(cls.data)
        mail.SMTP = FakeSMTP
        cls.menv = {"MAIL_USER": "office", "MAIL_PASSWORD": "office-pass"}

    @classmethod
    def tearDownClass(cls):
        for srv in (cls.stub, cls.xstub, cls.r2, cls.reach, cls.bsky, cls.masto):
            srv.shutdown()
            srv.server_close()
        cls.tmp.cleanup()

    def c(self):
        c = ledger.connect(self.db)
        self.addCleanup(c.close)
        return c

    def test_01_ingest(self):
        c = self.c()
        n = ingest.ingest(c, "ep9", self.src, "tester")
        self.assertEqual(n, 9)
        e = ledger.episode(c, "ep9")
        self.assertEqual(e["title"], "Nine")
        self.assertTrue(e["release_at"].startswith(DAY0 + "T06:00"))
        kinds = {
            r["name"]: (r["kind"], r["url"], r["archived"])
            for r in c.execute("SELECT * FROM deliverable WHERE episode='ep9'")
        }
        self.assertEqual(kinds["episode.mp4"], ("video", None, 1))
        self.assertEqual(kinds["clips/01-the-point.mp4"], ("clip", MEDIA + "clips/01-the-point.mp4", 1))
        self.assertEqual(kinds["clips/01-the-point.vtt"][0], "clip-captions")
        self.assertEqual(kinds["episode-art.jpg"][0], "art")
        self.assertEqual(kinds["clips/01-the-point.jpg"], ("poster", MEDIA + "clips/01-the-point.jpg", 1))
        self.assertEqual(ingest.ingest(c, "ep9", self.src), 9, "re-ingest is idempotent")

    def test_02_plan(self):
        c = self.c()
        made = plan.plan(c, "ep9", "tester")
        episode_accounts = [k for k, a in plan.ACCOUNTS.items() if "episode" in a["assets"]]
        clip_accounts = [k for k, a in plan.ACCOUNTS.items() if "clip" in a["assets"]]
        self.assertEqual(len(made), len(episode_accounts) + len(clip_accounts))
        posts = c.execute("SELECT * FROM post WHERE episode='ep9'").fetchall()
        ids = [p["link_id"] for p in posts]
        self.assertEqual(len(set(ids)), len(ids))
        for i in ids:
            self.assertRegex(i, r"^[a-z0-9]{2,16}$")
        yt = next(p for p in posts if p["account"] == "youtube" and p["asset"] == "episode")
        self.assertEqual(yt["link_id"], "e9yte")
        self.assertEqual(yt["title"], "Nine | AgentSee Podcast, episode 9")
        self.assertIn("A summary.", yt["text"])
        self.assertIn(plan.short("e9yte"), yt["text"])
        self.assertNotIn(EP_URL, yt["text"], "the raw episode URL is replaced by the short link")
        self.assertEqual(yt["media"], "episode.mp4")
        self.assertTrue(yt["scheduled_at"].startswith(DAY0 + "T06:00"))
        x = next(p for p in posts if p["account"] == "x" and p["asset"].startswith("clip:"))
        self.assertEqual(x["link_id"], "e9xc01")
        self.assertEqual(x["link_url"], EP_URL + "#t=42")
        self.assertIn("#AgentSee", x["text"])
        self.assertIn(plan.short("e9xc01"), x["text"])
        self.assertTrue(x["scheduled_at"].startswith(DAY1 + "T09:00"))
        lp = next(p for p in posts if p["account"] == "linkedin-page" and p["asset"] == "episode")
        self.assertEqual(lp["media"], "episode-art.jpg")
        self.assertFalse(yt["text"].startswith("Nine |"), "the title opens youtube.txt and is not the description")
        xe = next(p for p in posts if p["account"] == "x" and p["asset"] == "episode")
        self.assertLessEqual(len(xe["text"]), 280)
        self.assertTrue(
            xe["text"].startswith("Nine\n\nWhat happened in nine.\n\nhttps://agentsee.work/p/e9xe"), xe["text"]
        )
        long = "A sentence that is long enough to matter. " * 12
        fitted = plan.fit("Head", long, ["https://agentsee.work/p/e9xe", "#AgentSee"], 280)
        self.assertLessEqual(len(fitted), 280)
        self.assertTrue(fitted.startswith("Head\n\nA sentence") and fitted.endswith("#AgentSee"), fitted)
        self.assertEqual(
            plan.fit("Head", "", ["https://agentsee.work/p/e9xe", "#AgentSee"], 40),
            "Head\n\nhttps://agentsee.work/p/e9xe",
        )
        self.assertEqual(plan.fit("Head", "", ["https://agentsee.work/p/e9xe"], 10), "Head")
        teaser = plan.fit(
            "Head",
            "One very long opening sentence that will not fit in the budget as it stands. Second.",
            ["https://agentsee.work/p/e9xe"],
            90,
        )
        self.assertLessEqual(len(teaser), 90)
        self.assertTrue(teaser.startswith("Head\n\nOne very long") and "…\n\nhttps://" in teaser, teaser)
        self.assertEqual(plan.plan(c, "ep9"), [], "a second plan adds nothing")
        ledger.update_post(c, x["id"], text="edited")
        plan.plan(c, "ep9")
        self.assertEqual(ledger.post(c, x["id"])["text"], "edited")
        ledger.update_post(c, x["id"], text=x["text"])

    def test_02b_prune(self):
        c = self.c()
        kept = list(plan.ACCOUNTS["threads"]["assets"])
        clips = [
            p["id"]
            for p in c.execute(
                "SELECT id FROM post WHERE episode='ep9' AND account='threads' AND asset LIKE 'clip:%' ORDER BY id"
            )
        ]
        episode = c.execute(
            "SELECT id FROM post WHERE episode='ep9' AND account='threads' AND asset='episode'"
        ).fetchone()["id"]
        self.assertTrue(clips)
        ledger.update_post(c, clips[0], status="hand")  # a card a person already has
        try:
            plan.ACCOUNTS["threads"]["assets"] = ["episode"]
            gone = plan.prune(c, "ep9", "tester")
            self.assertEqual(
                set(gone), set(clips[1:]), "every planned post of the kind the account no longer takes, and only those"
            )
            self.assertEqual(ledger.post(c, clips[0])["status"], "hand", "a card a person has is left alone")
            ledger.update_post(c, clips[0], status="planned")
            self.assertEqual(plan.prune(c, "ep9", "tester"), [clips[0]], "planned again, it goes")
            self.assertEqual(ledger.post(c, clips[0])["status"], "skipped")
            self.assertEqual(ledger.post(c, episode)["status"], "planned", "the kind the account still takes stays")
            self.assertEqual(
                c.execute(
                    "SELECT COUNT(*) FROM post WHERE episode='ep9' AND account!='threads' AND status='skipped'"
                ).fetchone()[0],
                0,
            )
            why = c.execute("SELECT detail FROM event WHERE what='prune' AND post=?", (clips[0],)).fetchone()["detail"]
            self.assertIn("threads no longer takes a clip", why)
            self.assertEqual(plan.plan(c, "ep9"), [], "a re-plan does not bring a pruned post back")
            self.assertEqual(plan.prune(c, "ep9"), [], "a second prune finds nothing")
            account = plan.ACCOUNTS.pop("threads")
            self.assertEqual(plan.prune(c, "ep9"), [episode], "an account dropped altogether loses its planned posts")
            plan.ACCOUNTS["threads"] = account
            self.assertIn(
                "gone from accounts.json",
                c.execute("SELECT detail FROM event WHERE what='prune' AND post=?", (episode,)).fetchone()["detail"],
            )
        finally:
            plan.ACCOUNTS["threads"]["assets"] = kept
            for pid in clips + [episode]:
                ledger.update_post(c, pid, status="planned")

    def test_03_links(self):
        c = self.c()
        got = {}
        n = plan.links(c, "ep9", put=lambda k, v: got.__setitem__(k, v))
        self.assertEqual(n, len(got))
        self.assertEqual(
            got["e9xc01"], {"url": EP_URL + "#t=42", "episode": "ep9", "post": "clip:01-the-point", "platform": "x"}
        )
        self.assertEqual(got["e9lpe"]["url"], EP_URL)
        with self.assertRaises(RuntimeError):
            plan.kv_put("e9xc01", {}, token=None) if not os.environ.get("CLOUDFLARE_API_TOKEN") else (
                _ for _ in ()
            ).throw(RuntimeError())

    def test_03b_confirm(self):
        """Nothing of an episode is sent until a host has confirmed its plan: born unconfirmed, the publisher's
        lists leave its posts out, a run handed them by name leaves them, and one post is not published now or
        retried. Recording a post made by hand, and skipping, still go. Confirming hands them over; holding takes
        that back; the command line confirms as the page does. ep9 leaves here confirmed, as the tests after need."""
        import arrive

        c = self.c()
        quiet = lambda s: None  # noqa: E731
        far = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=400)).isoformat()
        of = lambda account: c.execute(  # noqa: E731
            "SELECT * FROM post WHERE episode='ep9' AND account=? AND asset='episode'", (account,)
        ).fetchone()
        yt, xe, card = of("youtube"), of("x"), of("linkedin-abrar")
        ids = lambda rows: {r["id"] for r in rows}  # noqa: E731
        e = ledger.episode(c, "ep9")
        self.assertEqual((e["confirmed_at"], e["confirmed_by"]), (None, None), "ingested and planned by hand")
        self.assertEqual([u["slug"] for u in arrive.unconfirmed(c)], ["ep9"])
        self.assertEqual(publish.split(c, far), ([], []), "a year on, and neither due nor late")
        self.assertEqual(publish.due(c, far, include_late=True), [])
        env = {**self.env, **self.xenv}
        for dry in (True, False):  # named one by one, as `publish --post` names them: an upload, a timed post, a card
            res = publish.run(c, [yt, xe, card], env=env, dry_run=dry, who="tester", log=quiet)
            self.assertEqual([r[1] for r in res], ["unconfirmed"] * 3)
        self.assertEqual(
            (StubYouTube.state["uploads"], StubYouTube.state["metas"], StubX.state["tweets"]), ({}, [], [])
        )
        for p in (yt, xe, card):
            now = ledger.post(c, p["id"])
            self.assertEqual((now["status"], now["attempts"], now["remote_id"]), ("planned", 0, None))
        self.assertEqual(c.execute("SELECT COUNT(*) FROM event WHERE what LIKE 'publish:%'").fetchone()[0], 0)

        # one post, from its page: not published now, not retried; skipped, put back and recorded by hand as ever
        for p in (yt, xe, card):
            with self.assertRaisesRegex(ValueError, r"^Confirm the episode's plan first\.$"):
                web.act(c, p, "publish", {}, "james")
        ledger.update_post(c, xe["id"], status="failed", last_error="the platform said no")
        with self.assertRaisesRegex(ValueError, r"^Confirm the episode's plan first\.$"):
            web.act(c, ledger.post(c, xe["id"]), "retry", {}, "james")
        self.assertEqual(ledger.post(c, xe["id"])["status"], "failed")
        ledger.update_post(c, xe["id"], status="planned", last_error=None)
        self.assertEqual(web.act(c, card, "skip", {}, "james"), "Skipped")
        self.assertEqual(web.act(c, ledger.post(c, card["id"]), "unskip", {}, "james"), "Back on the plan")
        self.assertEqual(
            web.act(c, ledger.post(c, card["id"]), "done", {"permalink": "https://www.linkedin.com/posts/a"}, "james"),
            "Published, by hand",
        )
        self.assertEqual(ledger.post(c, card["id"])["status"], "published")
        ledger.update_post(c, card["id"], status="planned", permalink=None, published_at=None)

        # confirming: not an episode nobody has, not a staging other than the one the page showed
        with self.assertRaisesRegex(ValueError, "nope is not in the ledger"):
            arrive.confirm(c, "nope", "james@example.com")
        with self.assertRaisesRegex(ValueError, "staged again since that page was made"):
            arrive.confirm(c, "ep9", "james@example.com", staged="1999-01-01T00:00:00")
        self.assertIsNone(ledger.episode(c, "ep9")["confirmed_at"])
        self.assertEqual(
            arrive.confirm(c, "ep9", "james@example.com", staged=e["staged_at"] or ""),
            "The plan of ep9 is confirmed: the publisher takes its posts from the next minute",
        )
        e = ledger.episode(c, "ep9")
        self.assertEqual(e["confirmed_by"], "james@example.com")
        self.assertLessEqual(e["confirmed_at"], ledger.now())
        ev = c.execute("SELECT who, detail FROM event WHERE what='confirm' AND episode='ep9'").fetchall()
        self.assertEqual(
            [(v["who"], json.loads(v["detail"])["posts"]) for v in ev],
            [("james@example.com", len(arrive.posts(c, "ep9")))],
        )
        self.assertEqual(
            arrive.confirm(c, "ep9", "abrar@example.com"),
            "The plan of ep9 was confirmed already, by james@example.com",
        )
        self.assertEqual(ledger.episode(c, "ep9")["confirmed_by"], "james@example.com")
        self.assertEqual(arrive.unconfirmed(c), [])
        now, late = publish.split(c, far)
        self.assertLessEqual({yt["id"], card["id"]}, ids(now), "the upload and the card are the next run's")
        self.assertIn(xe["id"], ids(late), "and the timed post, a year past its time, waits for a person as before")
        self.assertEqual({p["account"] for p in publish.due(c, "2026-01-01T00:00:00+00:00")}, {"youtube"})

        # held: nothing again, until a host confirms again
        said = arrive.hold(c, "ep9", "james@example.com")
        self.assertTrue(said.startswith("The plan of ep9 is held: nothing more is sent until it is confirmed again."))
        e = ledger.episode(c, "ep9")
        self.assertEqual((e["confirmed_at"], e["confirmed_by"]), (None, None))
        self.assertEqual(publish.split(c, far), ([], []))
        ev = c.execute("SELECT who, detail FROM event WHERE what='confirm:held' AND episode='ep9'").fetchone()
        self.assertEqual((ev["who"], json.loads(ev["detail"])["confirmed_by"]), ("james@example.com",) * 2)
        self.assertEqual(
            arrive.hold(c, "ep9", "james@example.com"), "The plan of ep9 is not confirmed: nothing of it is being sent"
        )
        with self.assertRaises(ValueError):
            arrive.hold(c, "nope", "james@example.com")

        # the command, on the box: who ran it is who confirmed
        entry = pathlib.Path(__file__).resolve().parent / "engine.py"
        run = lambda *slugs: subprocess.run(  # noqa: E731
            [sys.executable, str(entry), "--ledger", str(self.db), "confirm", *slugs],
            capture_output=True,
            text=True,
            env={**os.environ, "ENGINE_USER": "box@example.com"},
            timeout=60,
        )
        r = run("nope")
        self.assertEqual((r.returncode, r.stderr.strip()), (1, "error: nope is not in the ledger"), r.stdout)
        r = run("ep9")
        self.assertEqual(
            (r.returncode, r.stdout.strip()),
            (0, "The plan of ep9 is confirmed: the publisher takes its posts from the next minute"),
            r.stderr,
        )
        e = ledger.episode(c, "ep9")
        self.assertEqual(e["confirmed_by"], "box@example.com")
        self.assertTrue(e["confirmed_at"])

    def test_03c_ledger_before_the_gate(self):
        """A ledger made before plans were confirmed, as the box's is on the day the gate deploys and as an older
        snapshot is on the day it is restored (a restore puts the file back and the next connection opens it).
        Opening it marks every episode it holds confirmed, in the step that adds the column and in no other: an
        episode that comes in afterwards waits for a host, however often the ledger is opened."""
        import sqlite3

        import arrive

        root = pathlib.Path(self.tmp.name)
        new = {"confirmed_by", "confirmed_at"}
        stamp = "2026-11-01T09:00:00+00:00"
        hour_ago = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=1)).isoformat()
        far = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=30)).isoformat()

        def before(name, without=new):
            """A ledger file on the schema of the commit before: every table and column but the ones named."""
            path = root / name
            old = sqlite3.connect(path, isolation_level=None)
            old.execute("PRAGMA journal_mode=WAL")
            old.executescript(ledger.SCHEMA)
            for table, column, kind in ledger.MIGRATIONS:
                if column not in without and column not in ledger.columns(old, table):
                    old.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
            self.assertFalse(set(without) & set(ledger.columns(old, "episode")))
            return path, old

        def episode(c, slug, *posts):
            c.execute(
                "INSERT INTO episode (slug, number, title, release_at, release_json, ingested_at) VALUES (?,?,?,?,?,?)",
                (slug, "5", slug.title(), far, "{}", stamp),
            )
            for account, status, when in posts:
                c.execute(
                    "INSERT INTO post (episode, asset, platform, account, status, scheduled_at, created_at, updated_at) "
                    "VALUES (?,'episode',?,?,?,?,?,?)",
                    (slug, account, account, status, when, stamp, stamp),
                )

        of = lambda c, slug: tuple(ledger.episode(c, slug)[k] for k in ("confirmed_at", "confirmed_by"))  # noqa: E731
        events = lambda c: [  # noqa: E731
            tuple(r) for r in c.execute("SELECT episode, who, detail, at FROM event WHERE what='confirm' ORDER BY id")
        ]
        taken = lambda c: {(p["episode"], p["account"]) for p in publish.due(c, include_late=True)}  # noqa: E731

        path, old = before("before.sqlite")
        episode(old, "old-a", ("youtube", "planned", far), ("x", "planned", hour_ago), ("bluesky", "published", stamp))
        episode(old, "old-b")  # ingested and never planned: in the ledger all the same
        old.close()

        c = ledger.connect(path)
        self.assertLessEqual(new, set(ledger.columns(c, "episode")))
        at = ledger.episode(c, "old-a")["confirmed_at"]
        self.assertEqual(dt.datetime.fromisoformat(at).tzinfo, dt.timezone.utc)
        self.assertEqual(of(c, "old-a"), (at, ledger.BEFORE))
        self.assertEqual(of(c, "old-b"), (at, ledger.BEFORE))
        self.assertEqual(ledger.BEFORE, "the engine (in the ledger before plans were confirmed)")
        self.assertEqual(events(c), [("old-a", "engine", ledger.BEFORE, at), ("old-b", "engine", ledger.BEFORE, at)])
        self.assertEqual(arrive.unconfirmed(c), [])
        self.assertEqual(taken(c), {("old-a", "youtube"), ("old-a", "x")}, "its posts go on as they did")

        # what comes in afterwards is born unconfirmed, and stays so through every opening of the ledger
        episode(c, "new-a", ("youtube", "planned", far), ("x", "planned", hour_ago))
        episode(c, "new-b")
        self.assertEqual(of(c, "new-a"), (None, None))
        c.close()
        for _ in range(3):
            c = ledger.connect(path)
            self.assertEqual((of(c, "new-a"), of(c, "new-b")), ((None, None), (None, None)))
            self.assertEqual((of(c, "old-a"), of(c, "old-b")), ((at, ledger.BEFORE), (at, ledger.BEFORE)))
            self.assertEqual(len(events(c)), 2)
            self.assertEqual([e["slug"] for e in arrive.unconfirmed(c)], ["new-a"])
            self.assertEqual(taken(c), {("old-a", "youtube"), ("old-a", "x")})
            c.close()
        c = ledger.connect(path)
        self.addCleanup(c.close)
        ledger.add_column(c, "episode", "confirmed_at", "TEXT")  # asked for again: the column is there, so nothing
        ledger.add_column(c, "episode", "confirmed_by", "TEXT")
        self.assertEqual((of(c, "new-a"), len(events(c))), ((None, None), 2))
        with self.assertRaisesRegex(ValueError, "new-b has no posts to confirm: plan it first"):
            arrive.confirm(c, "new-b", "james@example.com")
        arrive.confirm(c, "new-a", "james@example.com")
        self.assertEqual(of(c, "new-a")[1], "james@example.com")
        self.assertEqual(taken(c), {("old-a", "youtube"), ("old-a", "x"), ("new-a", "youtube"), ("new-a", "x")})
        self.assertEqual(of(c, "old-a"), (at, ledger.BEFORE))

        # the engine stopped between the two columns: the one that carries the gate is still to come, and marks
        path, old = before("between.sqlite", without={"confirmed_at"})
        self.assertIn("confirmed_by", ledger.columns(old, "episode"))
        episode(old, "old-c", ("youtube", "planned", far))
        old.close()
        c = ledger.connect(path)
        self.addCleanup(c.close)
        self.assertEqual(of(c, "old-c")[1], ledger.BEFORE)
        self.assertEqual(len(events(c)), 1)

        # several connections open the old ledger at once, as the server's threads do: marked once
        path, old = before("together.sqlite")
        episode(old, "old-d", ("youtube", "planned", far))
        old.close()
        gate, seen, wrong = threading.Barrier(6), [], []

        def open_it():
            try:
                gate.wait(timeout=30)
                k = ledger.connect(path)
                seen.append(of(k, "old-d"))
                k.close()
            except Exception as e:
                wrong.append(repr(e))

        threads_ = [threading.Thread(target=open_it) for _ in range(6)]
        for t in threads_:
            t.start()
        for t in threads_:
            t.join(60)
        self.assertEqual(wrong, [])
        self.assertEqual(len(set(seen)), 1)
        self.assertEqual(seen[0][1], ledger.BEFORE)
        c = ledger.connect(path)
        self.addCleanup(c.close)
        self.assertEqual([e[0] for e in events(c)], ["old-d"])

        # a ledger with no episodes, and one made new: nothing to mark, and the first episode waits
        path, old = before("empty.sqlite")
        old.close()
        for p in (path, root / "fresh.sqlite"):
            c = ledger.connect(p)
            self.addCleanup(c.close)
            self.assertEqual(events(c), [])
            episode(c, "first", ("youtube", "planned", far))
            self.assertEqual(of(c, "first"), (None, None))
            self.assertEqual(taken(c), set())

    def test_04_due(self):
        c = self.c()
        before = publish.due(c, "2026-01-01T00:00:00+00:00")
        self.assertEqual({p["account"] for p in before}, {"youtube"}, "only the platform that schedules is due early")
        xe = c.execute(
            "SELECT scheduled_at FROM post WHERE episode='ep9' AND account='x' AND asset='episode'"
        ).fetchone()[0]
        plus = lambda iso, h: (dt.datetime.fromisoformat(iso) + dt.timedelta(hours=h)).isoformat()  # noqa: E731
        later = publish.due(c, plus(xe, 7))
        accounts = {p["account"] for p in later}
        self.assertIn("linkedin-page", accounts, "a card is due whenever its day has come")
        self.assertNotIn("x", accounts, "seven hours past on a platform the engine sends to: held for a person")
        self.assertIn("x", {p["account"] for p in publish.late(c, plus(xe, 7))})
        self.assertIn("x", {p["account"] for p in publish.due(c, plus(xe, 1))}, "an hour past: sent")
        self.assertNotIn("instagram", {p["account"] for p in later if p["asset"] == "episode"})

    def test_05_youtube(self):
        c = self.c()
        posts = [p for p in c.execute("SELECT * FROM post WHERE episode='ep9' AND account='youtube' ORDER BY asset")]
        self.assertEqual(len(posts), 2)
        quiet = lambda s: None  # noqa: E731
        res = publish.run(c, posts, env=self.env, dry_run=True, log=quiet)
        self.assertEqual([r[1] for r in res], ["dry-run", "dry-run"])
        res = publish.run(c, posts, env={}, log=quiet)
        self.assertEqual([r[1] for r in res], ["skipped-no-credentials"] * 2)
        res = publish.run(c, posts, env=self.env, who="tester", log=quiet)
        self.assertEqual([r[1] for r in res], ["scheduled", "scheduled"], res)
        clip = ledger.post(c, [p for p in posts if p["asset"] != "episode"][0]["id"])
        ep = ledger.post(c, [p for p in posts if p["asset"] == "episode"][0]["id"])
        self.assertTrue(ep["remote_id"].startswith("VIDep"))
        self.assertEqual(ep["permalink"], f"https://www.youtube.com/watch?v={ep['remote_id']}")
        self.assertTrue(clip["permalink"].startswith("https://www.youtube.com/shorts/VIDclip"))
        self.assertEqual(ep["attempts"], 1)
        self.assertIsNone(ep["last_error"])
        s = StubYouTube.state
        ep_meta = next(m for m in s["metas"] if m["snippet"]["title"].startswith("Nine |"))
        self.assertEqual(ep_meta["status"]["privacyStatus"], "private")
        want = dt.datetime.fromisoformat(ep["scheduled_at"]).astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertEqual(ep_meta["status"]["publishAt"], want)
        self.assertFalse(ep_meta["status"]["selfDeclaredMadeForKids"])
        self.assertEqual(ep_meta["snippet"]["categoryId"], "28")
        self.assertEqual(
            ep_meta["snippet"]["tags"],
            ["AgentSee", "x" * 490],
            "tags stop before the 500th character, quotes and commas counted",
        )
        for up in s["uploads"].values():
            self.assertEqual(up["got"], up["size"], "every byte arrived despite the 503")
            self.assertTrue(up["failed_once"])
        self.assertEqual(len(s["captions"]), 2)
        self.assertEqual(s["items"][0]["snippet"]["resourceId"]["videoId"], ep["remote_id"])
        self.assertIn(
            ep["remote_id"], s["aborted"], "the first playlist call was aborted with a 409; the retry went through"
        )
        self.assertEqual(len(s["playlists"]), 1, "the playlist was created once")
        notes = {
            ev["post"]: json.loads(ev["detail"])["note"]
            for ev in c.execute("SELECT * FROM event WHERE what='publish:scheduled'")
        }
        self.assertIn("playlist (created)", notes[ep["id"]])
        self.assertIn("thumbnail set", notes[ep["id"]])
        self.assertIn("not verified", notes[clip["id"]])
        self.assertIn("captions", notes[clip["id"]])

    def test_06_youtube_now_and_failure(self):
        c = self.c()
        p = c.execute("SELECT * FROM post WHERE episode='ep9' AND account='youtube' AND asset='episode'").fetchone()
        ledger.update_post(c, p["id"], status="planned", scheduled_at=ledger.now(), remote_id=None, permalink=None)
        res = publish.run(c, [ledger.post(c, p["id"])], env=self.env, log=lambda s: None)
        self.assertEqual(res[0][1], "published", "a post whose time has come goes public at once")
        meta = StubYouTube.state["metas"][-1]
        self.assertEqual(meta["status"]["privacyStatus"], "public")
        self.assertNotIn("publishAt", meta["status"])
        StubYouTube.state["fail_session"] = "broken"
        ledger.update_post(c, p["id"], status="planned")
        res = publish.run(c, [ledger.post(c, p["id"])], env=self.env, log=lambda s: None)
        self.assertEqual(res[0][1], "failed")
        p2 = ledger.post(c, p["id"])
        self.assertEqual(p2["status"], "failed")
        self.assertIn("forbidden", p2["last_error"])
        StubYouTube.state["fail_session"] = False
        self.assertEqual(web.act(c, p2, "retry", {}, "tester"), "Back in the queue")
        self.assertEqual(ledger.post(c, p["id"])["status"], "due")
        self.assertIn(p["id"], [q["id"] for q in publish.due(c, "2026-01-01T00:00:00+00:00")])
        # The daily upload cap is a hold, not a failure: the post keeps its state, the account rests, the worker comes back
        s = StubYouTube.state
        s["fail_session"], s["refused"] = True, 0
        clip = c.execute("SELECT * FROM post WHERE episode='ep9' AND account='youtube' AND asset!='episode'").fetchone()
        ledger.update_post(c, clip["id"], status="planned")
        res = publish.run(c, [ledger.post(c, p["id"]), ledger.post(c, clip["id"])], env=self.env, log=lambda s: None)
        self.assertEqual([r[1] for r in res], ["held", "held"], "the first refusal rests the rest of the account")
        self.assertEqual(s["refused"], 1, "the second post was not even tried")
        self.assertEqual(ledger.post(c, p["id"])["status"], "due", "a held post keeps its state")
        self.assertEqual(ledger.post(c, clip["id"])["status"], "planned")
        self.assertIn("uploadLimitExceeded", ledger.post(c, p["id"])["last_error"])
        self.assertIn("youtube", publish.HELD)
        ids = [q["id"] for q in publish.due(c)]
        self.assertNotIn(p["id"], ids)
        self.assertNotIn(clip["id"], ids)
        later = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=3)).isoformat()
        self.assertIn(p["id"], [q["id"] for q in publish.due(c, later)], "after the hold the account is due again")
        self.assertEqual(publish.HELD, {}, "an expired hold is forgotten")
        self.assertIn(
            "publish:held", [ev["what"] for ev in c.execute("SELECT what FROM event WHERE post=?", (p["id"],))]
        )
        s["fail_session"] = False
        ledger.update_post(c, clip["id"], status=clip["status"])
        # The playlist refusing for good: the video is up, so the post is published with a note, never failed
        StubYouTube.state["playlist_down"] = True
        ledger.update_post(c, p["id"], status="planned", remote_id=None, permalink=None)
        res = publish.run(c, [ledger.post(c, p["id"])], env=self.env, log=lambda s: None)
        self.assertEqual(res[0][1], "published", "a step after the upload is a note, never the loss of the video")
        p3 = ledger.post(c, p["id"])
        self.assertTrue(p3["remote_id"].startswith("VIDep"))
        note = json.loads(
            c.execute(
                "SELECT detail FROM event WHERE post=? AND what='publish:published' ORDER BY id DESC", (p["id"],)
            ).fetchone()[0]
        )["note"]
        self.assertIn("could not add to the playlist: 409", note)
        self.assertIn("by hand", note)
        StubYouTube.state["playlist_down"] = False
        ledger.update_post(c, p["id"], status="due")

    def test_06b_interrupted_and_recorded_by_hand(self):
        c = self.c()
        p = c.execute("SELECT * FROM post WHERE episode='ep9' AND account='youtube' AND asset!='episode'").fetchone()
        ledger.update_post(c, p["id"], status="publishing")
        self.assertEqual(web.recover(c, "tester"), 1)
        p2 = ledger.post(c, p["id"])
        self.assertEqual(p2["status"], "failed")
        self.assertIn("look for the result on the platform", p2["last_error"])
        self.assertEqual(web.recover(c, "tester"), 0)
        soon = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=1)).isoformat()
        ledger.update_post(c, p["id"], scheduled_at=soon)
        self.assertEqual(
            web.act(
                c,
                ledger.post(c, p["id"]),
                "done",
                {"permalink": "https://www.youtube.com/watch?v=abcDEF12-_5&t=9"},
                "james",
            ),
            "Recorded; the platform holds it until its time",
        )
        p3 = ledger.post(c, p["id"])
        self.assertEqual(
            (p3["status"], p3["remote_id"], p3["published_at"]),
            ("scheduled", "abcDEF12-_5", soon),
            "a YouTube link pasted before its time: the id out of the link, scheduled, public at its hour",
        )
        ledger.update_post(c, p["id"], status="failed", scheduled_at="2026-01-01T09:00:00+00:00")
        self.assertEqual(
            web.act(c, ledger.post(c, p["id"]), "done", {"permalink": "https://youtu.be/abcDEF12-_5"}, "james"),
            "Published, by hand",
        )
        self.assertEqual(ledger.post(c, p["id"])["status"], "published")
        ledger.update_post(
            c,
            p["id"],
            status=p["status"],
            remote_id=p["remote_id"],
            permalink=p["permalink"],
            scheduled_at=p["scheduled_at"],
            published_at=p["published_at"],
        )

    def test_07_hand(self):
        c = self.c()
        p = c.execute(
            "SELECT * FROM post WHERE episode='ep9' AND account='linkedin-page' AND asset='episode'"
        ).fetchone()
        res = publish.run(c, [p], log=lambda s: None)
        self.assertEqual(res[0][1], "hand")
        self.assertEqual(
            web.act(c, ledger.post(c, p["id"]), "done", {"permalink": "https://www.linkedin.com/posts/x"}, "james"),
            "Published, by hand",
        )
        p2 = ledger.post(c, p["id"])
        self.assertEqual((p2["status"], p2["permalink"]), ("published", "https://www.linkedin.com/posts/x"))
        with self.assertRaises(ValueError):
            web.act(c, p2, "done", {"permalink": "not a url"}, "james")
        with self.assertRaises(ValueError):
            web.act(c, p2, "text", {"text": "x"}, "james")

    def test_08_web(self):
        web.STATE["ledger"] = str(self.db)
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), web.App)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        def get(path):
            try:
                with urllib.request.urlopen(base + path, timeout=10) as r:
                    return r.status, dict(r.headers), r.read().decode(errors="replace")
            except urllib.error.HTTPError as e:
                with e:
                    return e.code, dict(e.headers), e.read().decode(errors="replace")

        def post(path, data):
            req = urllib.request.Request(base + path, data=urllib.parse.urlencode(data).encode(), method="POST")
            opener = urllib.request.build_opener(NoRedirect)
            try:
                with opener.open(req, timeout=10) as r:
                    return r.status, dict(r.headers), r.read().decode()
            except urllib.error.HTTPError as e:
                with e:
                    return e.code, dict(e.headers), e.read().decode()

        st, h, body = get("/episodes")
        self.assertEqual(st, 200)
        self.assertIn("Nine", body)
        self.assertIn("default-src 'none'", h["Content-Security-Policy"])
        self.assertIn("connect-src 'self'", h["Content-Security-Policy"], "office.js fetches /idea/say")
        self.assertIn('class="masthead"', body)
        st, h, body = get("/episodes/ep9")
        self.assertEqual(st, 200)
        self.assertIn("clips/01-the-point.mp4", body)
        self.assertEqual(get("/episodes/nope")[0], 404)
        st, h, body = get("/posts?platform=x")
        self.assertEqual(st, 200)
        self.assertIn("e9xc01", body)
        c = self.c()
        x = c.execute("SELECT * FROM post WHERE link_id='e9xc01'").fetchone()
        st, h, body = get(f"/posts/{x['id']}")
        self.assertEqual(st, 200)
        self.assertIn("<textarea", body)
        self.assertIn("Publish now", body)
        self.assertNotIn("x.com/intent/post", body, "X goes by API: no composer card")
        bs = c.execute("SELECT * FROM post WHERE link_id='e9bsc01'").fetchone()
        st, h, body = get(f"/posts/{bs['id']}")
        self.assertEqual(st, 200)
        self.assertNotIn("bsky.app/intent/compose", body, "Bluesky goes by API: no composer card")
        th = c.execute("SELECT * FROM post WHERE link_id='e9thc01'").fetchone()
        st, h, body = get(f"/posts/{th['id']}")
        self.assertEqual(st, 200)
        self.assertNotIn("threads.net/intent/post", body, "Threads goes by API since the switch-on: no composer card")
        lp = c.execute("SELECT * FROM post WHERE link_id='e9lpe'").fetchone()
        st, h, body = get(f"/posts/{lp['id']}")
        self.assertEqual(st, 200)
        self.assertIn("linkedin.com/feed/?shareActive", body, "the LinkedIn page stays a card, by decision")
        self.assertIn(MEDIA + "episode-art.jpg", body)
        self.assertIn("Paste the permalink", body)
        st, h, body = post(f"/posts/{x['id']}/text", {"_t": "wrong", "text": "nope"})
        self.assertEqual(st, 403)
        st, h, body = post(
            f"/posts/{x['id']}/text", {"_t": web.CSRF, "title": "New title", "text": "New text\r\nwith lines"}
        )
        self.assertEqual(st, 303)
        self.assertTrue(h["Location"].startswith(f"/posts/{x['id']}?msg="))
        x2 = ledger.post(c, x["id"])
        self.assertEqual((x2["title"], x2["text"]), ("New title", "New text\nwith lines"))
        st, h, body = post(f"/posts/{x['id']}/schedule", {"_t": web.CSRF, "date": DAY1, "time": "17:30"})
        self.assertEqual(st, 303)
        self.assertTrue(ledger.post(c, x["id"])["scheduled_at"].startswith(DAY1 + "T17:30"))
        st, h, body = post(f"/posts/{x['id']}/schedule", {"_t": web.CSRF, "date": "soon", "time": "17:30"})
        self.assertEqual(st, 400)
        self.assertEqual(
            post(
                f"/posts/{bs['id']}/done",
                {"_t": web.CSRF, "permalink": "https://bsky.app/profile/agentsee.work/post/1"},
            )[0],
            303,
        )
        self.assertEqual(ledger.post(c, bs["id"])["status"], "published")
        self.assertEqual(
            c.execute("SELECT who FROM event WHERE what='hand:done' AND post=?", (bs["id"],)).fetchone()[0], "local"
        )
        st, h, body = get("/due")
        self.assertEqual(st, 200)
        st, h, body = get("/health")
        self.assertEqual(st, 200)
        self.assertIn("missing", body)
        st, h, body = get("/engine.css")
        self.assertEqual((st, h["Content-Type"]), (200, "text/css"))
        self.assertEqual(get("/assets/styles.css")[0], 200)
        self.assertEqual(get("/assets/..%2Fstyles.css")[0], 404)
        self.assertEqual(get("/assets/nope.css")[0], 404)
        self.assertEqual(get("/")[0], 200, "the root lands on the episodes")
        srv.shutdown()

    def test_08b_confirm_web(self):
        """The plan on the screens. ep9 is confirmed and some of it is out: "Hold the plan" stops what is left and
        leaves what a platform has; the page then shows the plan and its button, the list says "to confirm", a
        post is not published now from its page; "Confirm the plan" hands the rest back. Both buttons want the
        form's token."""
        import arrive

        web.STATE["ledger"] = str(self.db)
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), web.App)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        def get(path):
            try:
                with urllib.request.urlopen(base + path, timeout=10) as r:
                    return r.status, r.read().decode(errors="replace")
            except urllib.error.HTTPError as e:
                with e:
                    return e.code, e.read().decode(errors="replace")

        def post(path, **data):
            req = urllib.request.Request(base + path, data=urllib.parse.urlencode(data).encode(), method="POST")
            try:
                with urllib.request.build_opener(NoRedirect).open(req, timeout=10) as r:
                    return r.status, urllib.parse.unquote_plus(r.headers.get("Location") or ""), r.read().decode()
            except urllib.error.HTTPError as e:
                with e:
                    return e.code, urllib.parse.unquote_plus(e.headers.get("Location") or ""), e.read().decode()

        c = self.c()
        far = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=400)).isoformat()
        states = lambda: {p["id"]: (p["status"], p["remote_id"], p["permalink"]) for p in arrive.posts(c, "ep9")}  # noqa: E731
        x = c.execute("SELECT * FROM post WHERE link_id='e9xc01'").fetchone()
        before = states()
        gone = [p for p in arrive.posts(c, "ep9") if arrive.out(p)]
        self.assertTrue(gone, "the uploads of test 05 are with YouTube")
        self.assertEqual(x["status"], "planned")
        self.assertIn(x["id"], {p["id"] for p in publish.due(c, far, include_late=True)})

        # confirmed: who and when, and the button that takes it back
        st, body = get("/episodes/ep9")
        self.assertEqual(st, 200)
        for part in ("Confirmed by box@example.com", 'action="/episodes/ep9/hold"', "Hold the plan</button>"):
            self.assertIn(part, body)
        self.assertNotIn("Confirm the plan", body)
        self.assertIn("planned, links pushed", get("/episodes")[1])
        self.assertIn("none waiting", get("/health")[1])
        self.assertEqual(post("/episodes/ep9/hold", _t="stale")[0], 403)
        self.assertEqual(post("/episodes/ep9/hold")[0], 403, "no token at all")
        self.assertTrue(ledger.episode(c, "ep9")["confirmed_at"])
        self.assertEqual(post("/episodes/nope/hold", _t=web.CSRF)[0], 400)

        # held: nothing more is sent, and what a platform has stays as it is
        st, to, _ = post("/episodes/ep9/hold", _t=web.CSRF)
        self.assertEqual(
            (st, to),
            (
                303,
                "/episodes/ep9?msg=The plan of ep9 is held: nothing more is sent until it is confirmed again. "
                "What a platform already has stays there",
            ),
        )
        e = ledger.episode(c, "ep9")
        self.assertEqual((e["confirmed_at"], e["confirmed_by"]), (None, None))
        self.assertEqual(
            c.execute("SELECT who FROM event WHERE what='confirm:held' ORDER BY id DESC").fetchone()[0], "local"
        )
        self.assertEqual(states(), before, "no post was touched")
        self.assertEqual(publish.split(c, far), ([], []))
        res = publish.run(c, [x], env=self.xenv, who="tester", log=lambda s: None)
        self.assertEqual(res, [(x["id"], "unconfirmed")])
        self.assertEqual(StubX.state["tweets"], [])
        st, body = get(to.replace(" ", "+"))
        self.assertEqual(st, 200)
        for part in (
            "The plan of ep9 is held",
            "Nothing is sent until a host confirms it",
            "<dt>Episode</dt><dd>9, Nine</dd>",
            f"Already out or with a platform, and staying there: {len(gone)} post",
            'action="/episodes/ep9/confirm"',
            f'name="_t" value="{web.CSRF}"',
            "Confirm the plan</button>",
            "clips/01-the-point.mp4",
        ):
            self.assertIn(part, body)
        self.assertNotIn("Hold the plan", body)
        self.assertLess(body.index("Confirm the plan</button>"), body.index("clips/01-the-point.mp4"), "at the top")
        self.assertIn('<a href="/episodes/ep9">to confirm</a>', get("/episodes")[1])
        self.assertIn('1 waiting for a host: <a href="/episodes/ep9">ep9</a>', get("/health")[1])
        st, body = get(f"/posts/{x['id']}")
        self.assertEqual(st, 200)
        self.assertNotIn("Publish now", body)
        self.assertIn('<a href="/episodes/ep9">Confirm the plan</a>', body)
        self.assertIn("<textarea", body, "its words can still be changed")
        st, _, body = post(f"/posts/{x['id']}/publish", _t=web.CSRF)
        self.assertEqual(st, 400)
        self.assertIn("Confirm the episode&#x27;s plan first.", body)
        self.assertEqual(ledger.post(c, x["id"])["status"], "planned")
        self.assertEqual(post(f"/posts/{x['id']}/skip", _t=web.CSRF)[0], 303)
        self.assertEqual(post(f"/posts/{x['id']}/unskip", _t=web.CSRF)[0], 303)
        self.assertEqual(ledger.post(c, x["id"])["status"], "planned")

        # confirmed again, from the page: the token, the staging the page showed, and who pressed it
        staged = e["staged_at"] or ""
        self.assertEqual(post("/episodes/ep9/confirm", _t="stale", staged=staged)[0], 403)
        st, _, body = post("/episodes/ep9/confirm", _t=web.CSRF, staged="1999-01-01T00:00:00")
        self.assertEqual(st, 400)
        self.assertIn("staged again since that page was made", body)
        self.assertEqual(post("/episodes/nope/confirm", _t=web.CSRF, staged="")[0], 400)
        self.assertIsNone(ledger.episode(c, "ep9")["confirmed_at"])
        st, to, _ = post("/episodes/ep9/confirm", _t=web.CSRF, staged=staged)
        self.assertEqual(
            (st, to),
            (303, "/episodes/ep9?msg=The plan of ep9 is confirmed: the publisher takes its posts from the next minute"),
        )
        e = ledger.episode(c, "ep9")
        self.assertEqual(e["confirmed_by"], "local")
        self.assertTrue(e["confirmed_at"])
        self.assertTrue(web.STATE["poke"].is_set(), "the worker is woken to take them")
        web.STATE["poke"].clear()
        self.assertEqual(states(), before)
        self.assertIn(x["id"], {p["id"] for p in publish.due(c, far, include_late=True)})
        st, body = get("/episodes/ep9")
        self.assertIn("Confirmed by local", body)
        self.assertIn("Hold the plan</button>", body)
        self.assertNotIn("Confirm the plan", body)
        self.assertNotIn("to confirm", get("/episodes")[1])
        self.assertIn("Publish now", get(f"/posts/{x['id']}")[1])
        self.assertIn("none waiting", get("/health")[1])
        srv.shutdown()

    def test_09_x(self):
        c = self.c()
        posts = [p for p in c.execute("SELECT * FROM post WHERE episode='ep9' AND account='x' ORDER BY asset")]
        self.assertEqual(len(posts), 2)
        quiet = lambda s: None  # noqa: E731
        res = publish.run(c, posts, env=self.xenv, dry_run=True, log=quiet)
        self.assertEqual([r[1] for r in res], ["dry-run"] * 2)
        res = publish.run(c, posts, env={}, log=quiet)
        self.assertEqual([r[1] for r in res], ["skipped-no-credentials"] * 2)
        res = publish.run(c, posts, env=self.xenv, who="tester", log=quiet)
        self.assertEqual([r[1] for r in res], ["published", "published"], res)
        s = StubX.state
        self.assertEqual(s["refreshes"], 1, "one refresh served both posts")
        self.assertEqual(self.vault.value, "r2", "the replacement refresh token is in the vault")
        self.assertEqual(self.vault.writes, 1)
        ep = ledger.post(c, [p for p in posts if p["asset"] == "episode"][0]["id"])
        clip = ledger.post(c, [p for p in posts if p["asset"] != "episode"][0]["id"])
        self.assertEqual(ep["permalink"], f"https://x.com/agentseework/status/{ep['remote_id']}")
        self.assertTrue(ep["published_at"])
        video = next(m for m in s["media"].values() if m["media_category"] == "tweet_video")
        image = next(m for m in s["media"].values() if m["media_category"] == "tweet_image")
        self.assertEqual((video["media_type"], image["media_type"]), ("video/mp4", "image/jpeg"))
        self.assertEqual(len(video["segments"]), 5, "256 KiB and 7 bytes in 64 KiB segments")
        self.assertEqual(sum(video["segments"]), video["total_bytes"])
        self.assertEqual(s["polls"], 2, "polled until X had processed the video; the image needed no poll")
        texts = {t["text"]: t for t in s["tweets"]}
        self.assertIn(ep["text"], texts)
        self.assertIn(clip["text"], texts)
        self.assertIn("https://agentsee.work/p/e9xe", ep["text"])
        self.assertEqual(len(texts[clip["text"]]["media"]["media_ids"]), 1)
        notes = {
            ev["post"]: json.loads(ev["detail"])["note"]
            for ev in c.execute("SELECT * FROM event WHERE what='publish:published'")
        }
        self.assertIn("of 280 characters", notes[clip["id"]])
        self.assertIn("with a link", notes[ep["id"]])

    def test_10_x_vault(self):
        c = self.c()
        p = c.execute("SELECT * FROM post WHERE episode='ep9' AND account='x' AND asset='episode'").fetchone()
        ledger.update_post(c, p["id"], status="planned", remote_id=None, permalink=None)
        quiet = lambda s: None  # noqa: E731
        x._token.update(access=None, until=0.0)  # two hours have passed
        self.vault.fail_write = True
        res = publish.run(c, [ledger.post(c, p["id"])], env=self.xenv, log=quiet)
        self.assertEqual(res[0][1], "failed")
        p2 = ledger.post(c, p["id"])
        self.assertIn("vault write failed", p2["last_error"])
        self.assertIn("Do not restart", p2["last_error"])
        self.assertEqual(self.vault.value, "r2", "the vault still holds the retired token")
        self.assertEqual(StubX.state["refresh"], "r3")
        self.assertEqual(x._token["unsaved"], "r3", "the new token is held in the process")
        self.assertEqual(len(StubX.state["tweets"]), 2, "nothing was posted")
        self.assertEqual(web.act(c, p2, "retry", {}, "tester"), "Back in the queue")
        res = publish.run(c, [ledger.post(c, p["id"])], env=self.xenv, log=quiet)
        self.assertEqual(res[0][1], "published", res)
        self.assertEqual(self.vault.value, "r3", "the held token went to the vault first")
        self.assertIsNone(x._token["unsaved"])
        self.assertEqual(
            StubX.state["refreshes"], 2, "the access token from the held refresh was used, not another refresh"
        )
        # the vault holding a token something else already used
        x._token.update(access=None, until=0.0)
        self.vault.value = "r1"
        ledger.update_post(c, p["id"], status="planned")
        res = publish.run(c, [ledger.post(c, p["id"])], env=self.xenv, log=quiet)
        self.assertEqual(res[0][1], "failed")
        self.assertIn("retired token", ledger.post(c, p["id"])["last_error"])
        self.assertEqual(StubX.state["refreshes"], 2)
        self.vault.value = StubX.state["refresh"]
        ledger.update_post(c, p["id"], status="published")

    def test_11_late(self):
        c = self.c()
        p = c.execute("SELECT * FROM post WHERE episode='ep9' AND account='x' AND asset!='episode'").fetchone()
        card = c.execute(
            "SELECT * FROM post WHERE episode='ep9' AND account='linkedin-page' AND asset='episode'"
        ).fetchone()
        now = dt.datetime.now(dt.timezone.utc)
        ago = lambda h: (now - dt.timedelta(hours=h)).isoformat(timespec="seconds")  # noqa: E731
        ids = lambda rows: [r["id"] for r in rows]  # noqa: E731
        ledger.update_post(c, p["id"], status="planned", scheduled_at=ago(7), remote_id=None, permalink=None)
        ledger.update_post(c, card["id"], status="planned", scheduled_at=ago(7))
        self.assertNotIn(p["id"], ids(publish.due(c)), "seven hours late: left for a person")
        self.assertIn(p["id"], ids(publish.late(c)))
        self.assertIn(p["id"], ids(publish.due(c, include_late=True)))
        self.assertIn(card["id"], ids(publish.due(c)), "a card is never late")
        self.assertNotIn(card["id"], ids(publish.late(c)))
        self.assertIn("Past their time, not sent", web.due_page(c)[1])
        ledger.update_post(c, p["id"], scheduled_at=ago(1))
        self.assertIn(p["id"], ids(publish.due(c)), "an hour late goes")
        ledger.update_post(c, p["id"], status="due", scheduled_at=ago(7))
        self.assertIn(p["id"], ids(publish.due(c)), "marked due by a person, it goes regardless")
        ledger.update_post(c, p["id"], status="skipped")
        ledger.update_post(c, card["id"], status="published")

    def test_12_signer(self):
        # Fixed on 15 October 2026 against botocore 1.43.112's SigV4Auth for the same inputs.
        when = dt.datetime(2026, 10, 15, 18, 0, 0, tzinfo=dt.timezone.utc)
        h = archive.sign(
            "PUT",
            "9468eccb7caed9f96283a9139c37a4df.r2.cloudflarestorage.com",
            "/agentsee-podcast-archive/engine/ledger-latest.sqlite",
            {},
            {"content-type": "application/vnd.sqlite3", "x-amz-meta-sha256": "ab" * 32},
            hashlib.sha256(b"hello ledger").hexdigest(),
            "AKIAIOSFODNN7EXAMPLE",
            "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
            "auto",
            when,
        )
        self.assertEqual(
            h["authorization"],
            "AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7EXAMPLE/20261015/auto/s3/aws4_request, "
            "SignedHeaders=content-type;host;x-amz-content-sha256;x-amz-date;x-amz-meta-sha256, "
            "Signature=cde30d8e9da6181aee80e9254e409b09b6d566487066c1d7079f31c0265a6260",
        )
        self.assertEqual(h["x-amz-date"], "20261015T180000Z")
        # The presigned GET, fixed on 5 November 2026 against botocore 1.43.112's S3SigV4QueryAuth for the same
        # inputs (the moment is the one botocore stamped on its own URL).
        url = archive.presign(
            "https://9468eccb7caed9f96283a9139c37a4df.r2.cloudflarestorage.com",
            "9468eccb7caed9f96283a9139c37a4df.r2.cloudflarestorage.com",
            "/agentsee-podcast-archive/episodes/ep3/review/clips/01-the-first-one.mp4",
            "AKIAIOSFODNN7EXAMPLE",
            "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
            3600,
            "auto",
            dt.datetime(2026, 11, 5, 9, 33, 31, tzinfo=dt.timezone.utc),
        )
        self.assertEqual(
            url,
            "https://9468eccb7caed9f96283a9139c37a4df.r2.cloudflarestorage.com/agentsee-podcast-archive/episodes/ep3/"
            "review/clips/01-the-first-one.mp4?X-Amz-Algorithm=AWS4-HMAC-SHA256&X-Amz-Credential=AKIAIOSFODNN7EXAMPLE"
            "%2F20261105%2Fauto%2Fs3%2Faws4_request&X-Amz-Date=20261105T093331Z&X-Amz-Expires=3600"
            "&X-Amz-SignedHeaders=host&X-Amz-Signature=c00d8786c654122f331ff56d806487ee3ca2da4397a6ea1432830520d27da346",
        )

    def test_13_archive_files(self):
        c = self.c()
        client = archive.Client(self.r2env)
        with self.assertRaises(archive.ArchiveError):
            archive.Client({})
        # the archive holds the clip and the captions, as stage would have put them
        for name in ("clips/01-the-point.mp4", "clips/01-the-point.vtt"):
            client.put(f"episodes/ep9/out/{name}", self.src / name, "video/mp4", {"sha256": "x"})
        self.assertIsNone(client.head("episodes/ep9/out/nope"))
        self.assertEqual(client.head("episodes/ep9/out/clips/01-the-point.mp4")["x-amz-meta-sha256"], "x")
        ep = ledger.episode(c, "ep9")
        files = archive.Files(c, ep, client)
        self.assertEqual(files / "episode.mp4", self.src / "episode.mp4", "on this machine: the local path")
        # an episode whose files are not here
        away = dict(ep)
        away["source_dir"] = str(self.src.parent / "gone")
        files = archive.Files(c, away, client)
        p = files / "clips/01-the-point.mp4"
        self.assertEqual(p, self.data / "episodes" / "ep9" / "out" / "clips" / "01-the-point.mp4")
        self.assertTrue(p.exists(), "fetched from the archive")
        self.assertEqual(p.read_bytes(), (self.src / "clips/01-the-point.mp4").read_bytes())
        self.assertFalse(list(p.parent.glob("*.part")))
        n = len(FakeR2.state["requests"])
        self.assertEqual(files / "clips/01-the-point.mp4", p)
        self.assertEqual(len(FakeR2.state["requests"]), n, "a second look does not fetch again")
        self.assertFalse((files / "episode.mp4").exists(), "not in the archive: the path is absent, not an error")
        # a file that does not match what the ledger says
        client.put("episodes/ep9/out/thumbnail.png", self.src / "episode-art.jpg", "image/png")
        with self.assertRaises(archive.ArchiveError):
            files / "thumbnail.png"
        self.assertFalse((self.data / "episodes" / "ep9" / "out" / "thumbnail.png").exists())
        self.assertTrue((files / "clips/01-the-point.vtt").exists())
        # without credentials the path is simply absent
        bare = archive.Files(c, away, None)
        self.assertFalse((bare / "captions.srt").exists())
        # and the publisher reaches the archive through the same door
        self.assertIsInstance(publish.archive.Files(c, ep), archive.Files)

    def test_14_archive_ingest_snapshot_restore(self):
        c = self.c()
        client = archive.Client(self.r2env)
        with self.assertRaises(archive.ArchiveError) as cm:
            archive.fetch_release("ep9", client)
        self.assertIn("release.json is not in the archive", str(cm.exception))
        client.put("episodes/ep9/out/release.json", self.src / "release.json", "application/json")
        with self.assertRaises(archive.ArchiveError) as cm:
            archive.fetch_release("ep9", client)
        self.assertIn("re-run `episode.py stage`", str(cm.exception))
        client.put("episodes/ep9/out/staged.json", self.src / "staged.json", "application/json")
        d = archive.fetch_release("ep9", client)
        self.assertEqual(d, self.data / "episodes" / "ep9" / "out")
        self.assertTrue((d / "release.json").exists() and (d / "staged.json").exists())
        # an ingest on a machine without build/: the data dir becomes the source
        with unittest.mock.patch.object(archive, "Client", lambda env=None: client):
            n = ingest.ingest(c, "ep9", None, "tester", from_archive=True)
        self.assertGreater(n, 5)
        self.assertEqual(ledger.episode(c, "ep9")["source_dir"], str(d))
        self.assertEqual(
            c.execute("SELECT COUNT(*) FROM post WHERE episode='ep9'").fetchone()[0],
            c.execute("SELECT COUNT(*) FROM post").fetchone()[0],
            "posts untouched",
        )
        # the snapshot: two keys, the day's and latest, with the hash in the metadata
        key = archive.snapshot(c, client, who="tester", log=lambda s: None)
        day = dt.datetime.now(ledger.ZONE).strftime("%Y-%m-%d")
        self.assertEqual(key, f"engine/ledger-{day}.sqlite")
        objs = FakeR2.state["objects"]
        self.assertIn(archive.LATEST, objs)
        self.assertEqual(objs[key]["body"], objs[archive.LATEST]["body"])
        self.assertEqual(objs[key]["meta"]["sha256"], hashlib.sha256(objs[key]["body"]).hexdigest())
        self.assertEqual(objs[key]["type"], "application/vnd.sqlite3")
        ev = c.execute("SELECT detail FROM event WHERE what='snapshot' ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(json.loads(ev["detail"])["bytes"], len(objs[key]["body"]))
        # the copy is a working ledger with everything in it
        back = self.data / "restored.sqlite"
        archive.restore(back, client)
        r = ledger.connect(back)
        self.assertEqual(
            r.execute("SELECT COUNT(*) FROM post").fetchone()[0], c.execute("SELECT COUNT(*) FROM post").fetchone()[0]
        )
        r.close()
        with self.assertRaises(archive.ArchiveError):
            archive.restore(back, client)
        archive.restore(back, client, force=True)
        with self.assertRaises(archive.ArchiveError):
            archive.restore(self.data / "x.sqlite", client, key="engine/ledger-1999-01-01.sqlite")
        # the guard: an empty ledger must never overwrite the archive's good copy
        empty = ledger.connect(self.data / "empty.sqlite")
        try:
            with self.assertRaises(archive.ArchiveError) as cm:
                archive.snapshot(empty, client, who="tester", log=lambda s: None)
            self.assertIn("no episodes and no posts", str(cm.exception))
        finally:
            empty.close()
        self.assertEqual(objs[archive.LATEST]["body"], objs[key]["body"], "latest left intact by the refusal")
        # the worker's nightly: not on the first look, once after the hour, not again that day
        web.STATE["snapshot_day"] = None
        ledger.CONFIG["snapshot_at"] = "00:00"
        self.assertFalse(web.snapshot_due(), "the first look only sets the day")
        web.STATE["snapshot_day"] = dt.date(2000, 1, 1)
        self.assertTrue(web.snapshot_due())
        web.STATE["snapshot_day"] = dt.datetime.now(ledger.ZONE).date()
        self.assertFalse(web.snapshot_due())
        ledger.CONFIG["snapshot_at"] = "23:59"
        web.STATE["snapshot_day"] = None
        web.snapshot_due()
        self.assertEqual(
            web.STATE["snapshot_day"],
            dt.datetime.now(ledger.ZONE).date() - dt.timedelta(days=1),
            "before the hour: yesterday counts as done",
        )

    def test_15_collect(self):
        c = self.c()
        quiet = lambda s: None  # noqa: E731
        ep = c.execute("SELECT * FROM post WHERE episode='ep9' AND account='youtube' AND asset='episode'").fetchone()
        clip = c.execute("SELECT * FROM post WHERE episode='ep9' AND account='youtube' AND asset!='episode'").fetchone()
        ledger.update_post(
            c, ep["id"], status="scheduled", remote_id="VIDpublic", published_at="2026-10-20T05:00:00+00:00"
        )
        ledger.update_post(c, clip["id"], status="scheduled", remote_id="VIDbad")
        bs = c.execute("SELECT * FROM post WHERE episode='ep9' AND platform='bluesky' AND asset='episode'").fetchone()
        web.act(c, bs, "done", {"permalink": "https://bsky.app/profile/agentsee.work/post/3abc"}, "james")
        ma = c.execute("SELECT * FROM post WHERE episode='ep9' AND platform='mastodon' AND asset='episode'").fetchone()
        web.act(c, ma, "done", {"permalink": f"{self.rbase}/@agentseework/123"}, "james")
        xp = c.execute("SELECT * FROM post WHERE episode='ep9' AND platform='x' AND asset='episode'").fetchone()
        ledger.update_post(c, xp["id"], status="published", remote_id="777")
        c.execute(
            "UPDATE deliverable SET duration=600, bytes=12000000 WHERE episode='ep9' AND name='episode.mp3'"
        )  # a minute is 1.2 MB
        env = {**self.env, **self.xenv, "CLOUDFLARE_API_TOKEN": "cf"}
        res = collect.run(c, env=env, who="tester", log=quiet)
        self.assertFalse([v for v in res.values() if v.startswith("failed")], res)
        # The edge: six requests, one listen (a listener twice, a bot, a library, under a minute, a 304)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM download").fetchone()[0], 6)
        self.assertEqual(sum(collect.listens(c)["ep9"].values()), 1)
        self.assertEqual(collect.by_app(c), [("app:Overcast", 1)])
        self.assertEqual(collect.by_country(c), [("GB", 1)])
        self.assertEqual(collect.clicks(c), {"e9yte": 1}, "the 404 is not a click")
        self.assertEqual(collect.clicks_from(c), [("https://www.youtube.com", 1)])
        collect.run(c, only=["edge"], env=env, who="tester", log=quiet)
        self.assertEqual(
            c.execute("SELECT COUNT(*) FROM download").fetchone()[0], 6, "the overlap is re-read, not counted twice"
        )
        self.assertEqual(c.execute("SELECT COUNT(*) FROM click").fetchone()[0], 1)
        # YouTube: counts and state from videos.list, watch time from Analytics
        m = collect.latest(c)
        self.assertEqual((m[ep["id"]]["views"]["now"], m[ep["id"]]["likes"]["now"]), (12, 3))
        self.assertEqual((m[ep["id"]]["watch_minutes"]["now"], m[ep["id"]]["avg_view_pct"]["now"]), (50.5, 61.0))
        self.assertEqual(ledger.post(c, ep["id"])["status"], "published", "public on YouTube: the post is published")
        bad = ledger.post(c, clip["id"])
        self.assertEqual(bad["status"], "failed")
        self.assertIn("rejected the video (length)", bad["last_error"])
        # The free socials, from the pasted permalinks; X from the id
        self.assertEqual((m[bs["id"]]["likes"]["now"], m[bs["id"]]["bookmarks"]["now"]), (5, 3))
        self.assertEqual((m[ma["id"]]["likes"]["now"], m[ma["id"]]["reposts"]["now"]), (4, 1))
        self.assertEqual((m[xp["id"]]["impressions"]["now"], m[xp["id"]]["link_clicks"]["now"]), (900, 30))
        raw = c.execute("SELECT raw FROM snapshot WHERE post=? AND raw IS NOT NULL", (xp["id"],)).fetchall()
        self.assertEqual(len(raw), 1, "the platform's answer is kept once per read, not per metric")
        # The user agents
        self.assertEqual(collect.classify("Overcast/2024 (+http://overcast.fm/; iOS podcast app)"), ("app", "Overcast"))
        self.assertIn(
            collect.classify("python-requests/2.31")[0],
            ("bot", "library"),
            "the bots list is asked first and claims it; neither listens",
        )
        self.assertEqual(collect.classify("Googlebot/2.1 (+http://www.google.com/bot.html)")[0], "bot")
        self.assertEqual(collect.classify(""), ("unknown", ""))
        # The screens and Health
        title, body = web.reach_page(c)
        self.assertIn("Nine", body)
        self.assertIn("50.5", body)
        title, body = web.audience_page(c)
        self.assertIn("Overcast", body)
        self.assertIn("https://www.youtube.com", body)
        self.assertIn("Last collection", web.health_page(c)[1])
        self.assertIn("collect:run", [r["what"] for r in c.execute("SELECT what FROM event ORDER BY id DESC LIMIT 3")])
        # The daily hour, like the snapshot's
        web.STATE["collect_day"] = dt.date(2000, 1, 1)
        ledger.CONFIG["collect_at"] = "00:00"
        self.assertTrue(web.daily_due("collect"))
        # Nothing to read says so, and a source that is off says so
        plan.ACCOUNTS["x"]["adapter"] = "hand"
        self.assertEqual(collect.x(c, env, ledger.now(), quiet), "skipped: the X adapter is off")
        plan.ACCOUNTS["x"]["adapter"] = "x"
        self.assertEqual(collect.edge(c, {}, ledger.now(), quiet), "skipped: CLOUDFLARE_API_TOKEN not set")

    def test_16_bluesky_mastodon(self):
        c = self.c()
        quiet = lambda s: None  # noqa: E731
        plan.ACCOUNTS["bluesky"]["adapter"], plan.ACCOUNTS["mastodon"]["adapter"] = "bluesky", "mastodon"
        try:
            ids = {}
            for platform in ("bluesky", "mastodon"):
                for asset in ("episode", "clip"):
                    p = c.execute(
                        f"SELECT * FROM post WHERE episode='ep9' AND platform=? AND asset {'=' if asset == 'episode' else '!='} 'episode'",
                        (platform,),
                    ).fetchone()
                    ledger.update_post(c, p["id"], status="planned", remote_id=None, permalink=None, published_at=None)
                    ids[platform, asset] = p["id"]
            posts = [ledger.post(c, i) for i in ids.values()]
            archive.Client(self.r2env).put(
                "episodes/ep9/out/episode-art.jpg", self.src / "episode-art.jpg", "image/jpeg"
            )
            os.environ.update(
                self.r2env
            )  # the publisher fetches a file it lacks from the archive, with the process's credentials
            res = publish.run(c, posts, env=self.senv, who="tester", log=quiet)
            self.assertEqual(
                [r[1] for r in res], ["published"] * 4, [(r, ledger.post(c, r[0])["last_error"]) for r in res]
            )
            # Bluesky: the episode with the art in an images embed, the clip through the video service
            s = StubBluesky.state
            ep, clip = ledger.post(c, ids["bluesky", "episode"]), ledger.post(c, ids["bluesky", "clip"])
            self.assertTrue(ep["remote_id"].startswith("at://did:plc:test/app.bsky.feed.post/"))
            self.assertEqual(
                ep["permalink"], "https://bsky.app/profile/agentsee.work/post/" + ep["remote_id"].rsplit("/", 1)[1]
            )
            rec = next(r for r in s["records"] if r["embed"]["$type"] == "app.bsky.embed.images")
            self.assertEqual(rec["langs"], ["en-GB"])
            self.assertEqual(rec["embed"]["images"][0]["image"]["ref"]["$link"], "bafyimg")
            self.assertIn("episode art", rec["embed"]["images"][0]["alt"])
            self.assertTrue(rec["createdAt"].endswith("Z"))
            links = [f for f in rec["facets"] if f["features"][0]["$type"] == "app.bsky.richtext.facet#link"]
            self.assertEqual(len(links), 1, rec["facets"])
            b = rec["text"].encode("utf-8")
            idx = links[0]["index"]
            self.assertEqual(
                b[idx["byteStart"] : idx["byteEnd"]].decode(),
                links[0]["features"][0]["uri"],
                "the facet points at the link's bytes",
            )
            self.assertTrue(links[0]["features"][0]["uri"].startswith("https://agentsee.work/p/"))
            tags = [
                f["features"][0]["tag"]
                for f in rec["facets"]
                if f["features"][0]["$type"] == "app.bsky.richtext.facet#tag"
            ]
            self.assertIn("AgentSee", tags)
            vrec = next(r for r in s["records"] if r["embed"]["$type"] == "app.bsky.embed.video")
            self.assertEqual(vrec["embed"]["video"]["ref"]["$link"], "bafyvid")
            self.assertEqual(s["videos"][0][0], "did:plc:test")
            self.assertEqual(
                s["auths"][0]["lxm"], ["com.atproto.repo.uploadBlob"], "the service token is for uploadBlob on our PDS"
            )
            self.assertEqual(s["polls"], 2, "polled until the job carried the blob")
            self.assertEqual(s["blobs"], [("image/jpeg", 1)] if False else s["blobs"])  # the art went up as a blob
            self.assertEqual(s["blobs"][0][0], "image/jpeg")
            self.assertEqual(clip["status"], "published")
            # Mastodon: the image at once, the video after a poll, the status with the key and the language
            m = StubMastodon.state
            mep, mclip = ledger.post(c, ids["mastodon", "episode"]), ledger.post(c, ids["mastodon", "clip"])
            self.assertEqual(mep["status"], "published")
            self.assertEqual(mclip["status"], "published")
            self.assertTrue(mep["permalink"].endswith("/@agentseework/101"))
            self.assertEqual([x["type"] for x in m["media"]], ["image/jpeg", "video/mp4"])
            self.assertIn("episode art", m["media"][0]["description"])
            self.assertEqual(m["polls"], 2, "the video was polled until processed")
            st = m["statuses"][0]
            self.assertEqual(
                (st["form"]["language"], st["form"]["visibility"], st["form"]["media_ids[]"]),
                (["en"], ["public"], ["m1"]),
            )
            self.assertEqual(st["key"], f"agentsee-post-{mep['id']}-{mep['attempts'] - 1}")
            self.assertIn("agentsee.work/p/", st["form"]["status"][0])
            # The text budgets as each platform counts them
            self.assertEqual(mastodon.length("x https://agentsee.work/p/e9mae y"), 27)
            self.assertEqual(bluesky.facets("no links")[:], [])
            self.assertEqual(bluesky.facets("see https://a.b/c, now")[0]["features"][0]["uri"], "https://a.b/c")
            self.assertEqual(
                bluesky.dimensions(self.src / "clips" / "01-the-point.png"),
                None,
                "a stub PNG header without IHDR size is no size",
            )
            # The collector reads them back from what the adapter recorded
            res = collect.run(c, only=["bluesky", "mastodon"], env=self.senv, who="tester", log=quiet)
            self.assertFalse([v for v in res.values() if v.startswith("failed")], res)
        finally:
            plan.ACCOUNTS["bluesky"]["adapter"] = plan.ACCOUNTS["mastodon"]["adapter"] = "hand"
            for k in self.r2env:
                os.environ.pop(k, None)

    def test_17_mail(self):
        c = self.c()
        self.assertFalse(mail.ready({}))
        with self.assertRaises(mail.MailError) as cm:
            mail.send("a@example.com", "x", "y", env={})
        self.assertIn("MAIL_USER", str(cm.exception))
        FakeSMTP.sent.clear()
        msgid = mail.send(
            "Ada <ada@example.com>",
            "The subject",
            "The body.",
            env=self.menv,
            attachments=[("signed.pdf", b"%PDF-1.4 x", "application/pdf")],
            copy=True,
        )
        self.assertTrue(msgid.startswith("<") and msgid.endswith("@agentsee.work>"), msgid)
        self.assertEqual(FakeSMTP.opened[-1], ("mail.agentsee.work", 465, mail.TIMEOUT))
        self.assertEqual(FakeSMTP.logins[-1], ("office", "office-pass"))
        m = FakeSMTP.sent[-1]
        self.assertEqual(m["From"], "AgentSee <office@agentsee.work>")
        self.assertEqual(m["To"], "Ada <ada@example.com>")
        self.assertEqual(m["Cc"], "hello@agentsee.work")
        self.assertEqual(m["Reply-To"], "hello@agentsee.work")
        self.assertEqual(m["Subject"], "The subject")
        self.assertEqual(m["Message-ID"], msgid)
        self.assertTrue(m.is_multipart())
        text = m.get_body(("plain",)).get_content()
        self.assertTrue(text.startswith("The body.\n\n— AgentSee\n"), text)
        self.assertIn("A reply reaches James and Abrar", text)
        att = [p for p in m.iter_attachments()]
        self.assertEqual((att[0].get_filename(), att[0].get_content_type()), ("signed.pdf", "application/pdf"))
        self.assertEqual(att[0].get_content(), b"%PDF-1.4 x")
        # plain text only, no copy, when not asked
        mail.send("b@example.com", "s", "t", env=self.menv)
        m = FakeSMTP.sent[-1]
        self.assertFalse(m.is_multipart())
        self.assertIsNone(m["Cc"])
        self.assertEqual(m.get_content_type(), "text/plain")
        # a refusal is a sentence, and the record keeps both outcomes
        FakeSMTP.fail = "login"
        with self.assertRaises(mail.MailError) as cm:
            mail.send("b@example.com", "s", "t", env=self.menv)
        self.assertIn("refused the office account's password", str(cm.exception))
        FakeSMTP.fail = "send"
        with self.assertRaises(mail.MailError) as cm:
            mail.send("b@example.com", "s", "t", env=self.menv)
        self.assertIn("SMTPDataError", str(cm.exception))
        # the server hanging up before a word (its throttle, 5 connections a second) is tried once more after
        # its window; a second hang-up is the failure, and says so
        retry_after, mail.RETRY_AFTER = mail.RETRY_AFTER, 0.05
        try:
            FakeSMTP.hangups, opened, sent = 1, len(FakeSMTP.opened), len(FakeSMTP.sent)
            t0 = time.monotonic()
            msgid = mail.send("c@example.com", "s", "t", env=self.menv)
            self.assertGreaterEqual(time.monotonic() - t0, 0.05, "the retry waits out the window")
            self.assertEqual((len(FakeSMTP.opened) - opened, len(FakeSMTP.sent) - sent), (2, 1))
            self.assertEqual(FakeSMTP.sent[-1]["Message-ID"], msgid)
            FakeSMTP.hangups, opened, sent = 2, len(FakeSMTP.opened), len(FakeSMTP.sent)
            with self.assertRaises(mail.MailError) as hung:
                mail.send("c@example.com", "s", "t", env=self.menv)
            self.assertIn(
                "SMTPServerDisconnected: Connection unexpectedly closed, twice 0.05s apart", str(hung.exception)
            )
            self.assertEqual((len(FakeSMTP.opened) - opened, len(FakeSMTP.sent) - sent, FakeSMTP.hangups), (2, 0, 0))
        finally:
            mail.RETRY_AFTER = retry_after
        self.assertIsNone(mail.last_failure(c))
        mail.record(c, "tester", "b@example.com", "s", error=cm.exception)
        mail.record(c, "tester", "b@example.com", "s", msgid="<ok@agentsee.work>")
        last = mail.last_failure(c)
        self.assertIn("SMTPDataError", last["detail"])
        ev = c.execute("SELECT detail FROM event WHERE what='mail:sent' ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(json.loads(ev["detail"])["id"], "<ok@agentsee.work>")

    def test_18_guests(self):
        """The door on the guest host, end to end: an invitation made on the
        engine, a code by email, the claim, a second device, a stranger, a
        bound invitation, withdrawal and reissue, the limits."""
        SEE = guests.HOST
        os.environ.update(self.menv, ENGINE_SESSION_KEY="a-key-for-the-tests")
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in (*self.menv, "ENGINE_SESSION_KEY")])
        client = archive.Client(self.r2env)
        patch = unittest.mock.patch.object(archive, "Client", lambda env=None: client)
        patch.start()
        self.addCleanup(patch.stop)
        web.STATE["ledger"] = str(self.db)
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), web.App)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        c = self.c()

        def req(method, path, data=None, host=None, cookies=None, headers=None):
            hdr = dict(headers or {})
            if host:
                hdr["Host"] = host
            if cookies:
                hdr["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
            body = urllib.parse.urlencode(data).encode() if data is not None else None
            r = urllib.request.Request(base + path, data=body, method=method, headers=hdr)
            opener = urllib.request.build_opener(NoRedirect)
            try:
                with opener.open(r, timeout=10) as resp:
                    return resp.status, resp.headers, resp.read().decode(errors="replace")
            except urllib.error.HTTPError as e:
                with e:
                    return e.code, e.headers, e.read().decode(errors="replace")

        def jar(h):
            out = {}
            for sc in h.get_all("Set-Cookie") or []:
                k, _, rest = sc.partition("=")
                out[k] = rest.split(";")[0]
                self.assertIn("; Secure; HttpOnly; SameSite=Lax", sc)
            return out

        def code_from_mail():
            m = FakeSMTP.sent[-1]
            self.assertEqual(m["Subject"], "Your code for the AgentSee office")
            self.assertNotIn(
                SEE, m.get_content(), "no link to the door in the code mail: the code is typed, not clicked"
            )
            return re.search(r"\n    (\d{6})\n", m.get_content()).group(1), m["To"]

        def enter(address, invite=None, cookies=None, **headers):
            data = {"address": address}
            if invite:
                data["invite"] = invite
            st, h, body = req("POST", "/enter", data, SEE, cookies, headers or None)
            if st != 200:
                return st, body, None, None
            cid = re.search(r'name="id" value="([^"]+)"', body).group(1)
            return st, body, cid, jar(h)

        def come_in(cid, code, bind):
            return req("POST", "/code", {"id": cid, "code": code}, SEE, {"see_code": bind})

        # ── the engine's side: an invitation without an address ──
        st, h, body = req("GET", "/guests")
        self.assertEqual(st, 200)
        self.assertIn("No guests yet", body)
        st, h, body = req("POST", "/guests/new", {"_t": web.CSRF, "name": "", "issue": "AGE-73"})
        self.assertEqual(st, 303)
        self.assertIn("msg=A+guest+has+a+name", h["Location"])

        # ── the issue: found in the project by name, closest first, or made there; Linear's absence and failure said ──
        st, h, body = req("POST", "/guests/find", {"_t": web.CSRF, "name": " "})
        self.assertEqual((st, h["Location"]), (303, "/guests?msg=A+guest+has+a+name"))
        st, h, body = req("POST", "/guests/find", {"_t": web.CSRF, "name": "Ada Lovelace"})
        self.assertEqual(st, 200)
        self.assertIn("Linear is not set up on this engine", body)
        self.assertIn('value="new" checked', body)
        self.assertIn('name="other"', body, "the identifier can always be typed")
        fake = FakeLinear()
        linear.post = fake
        linear.vault = FakeVault("lr1", item="Linear podcast token")
        linear._token.update(access=None, until=0.0, unsaved=None)
        lenv = {"LINEAR_CLIENT_ID": "lcid", "LINEAR_CLIENT_SECRET": "lcs", "LINEAR_REFRESH_TOKEN": "lr1"}
        os.environ.update(lenv)
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in lenv])
        fake.issues["AGE-74"] = {
            **fake.issues["AGE-73"],
            "id": "i-74",
            "identifier": "AGE-74",
            "title": "Guest episode: Ada Byron — on numbers",
            "url": "https://linear.app/agentsee/issue/AGE-74",
            "labelIds": [],
        }
        st, h, body = req(
            "POST", "/guests/find", {"_t": web.CSRF, "name": "Ada Lovelace", "address": "ada@example.com"}
        )
        self.assertEqual(st, 200)
        self.assertIn("2 in the Podcast project mention the name, closest first", body)
        self.assertLess(body.index("AGE-73"), body.index("AGE-74"), "Ada Lovelace before Ada Byron")
        self.assertIn('value="AGE-73" checked', body)
        self.assertIn('name="address" value="ada@example.com"', body)
        fake.fail = 500
        st, h, body = req("POST", "/guests/find", {"_t": web.CSRF, "name": "Ada Lovelace"})
        self.assertEqual(st, 200)
        self.assertIn("Linear did not answer", body)
        self.assertIn('name="other"', body, "the typed route stays when Linear is down")

        st, h, body = req("POST", "/guests/new", {"_t": web.CSRF, "name": "Ada Lovelace", "issue": "age-73"})
        self.assertEqual(st, 303)
        gid = re.search(r"/guests/([0-9a-f]{8})\?msg=Invitation\+made", h["Location"]).group(1)
        g = guests.guest(c, gid)
        self.assertEqual((g["name"], g["address"], g["issue"], g["state"]), ("Ada Lovelace", None, "AGE-73", "invited"))
        self.assertEqual(
            [tuple(j) for j in c.execute("SELECT kind, guest FROM linear_job")],
            [("invited", gid)],
            "told, by the worker",
        )
        st, h, body = req(
            "POST", "/guests/new", {"_t": web.CSRF, "name": "Grace Hopper", "issue": "new", "angle": " on  compilers "}
        )
        self.assertEqual(st, 303)
        grace = re.search(r"/guests/([0-9a-f]{8})\?msg=Invitation\+made", h["Location"]).group(1)
        self.assertEqual(guests.guest(c, grace)["issue"], "AGE-102", "made in Linear while the host waits")
        made = fake.issues["AGE-102"]
        self.assertEqual(made["title"], "Guest episode: Grace Hopper — on compilers")
        self.assertIn(f"**Status.** Invited through {SEE} by Local on ", made["description"])
        self.assertIn("**Proposed angle.** on compilers", made["description"])
        st, h, body = req("POST", "/guests/find", {"_t": web.CSRF, "name": "Grace Hopper"})
        self.assertIn("already Grace Hopper&#8217;s", body, "an issue another invitation has is marked")
        fake.fail = 500
        st, h, body = req("POST", "/guests/new", {"_t": web.CSRF, "name": "Nobody", "issue": "new"})
        self.assertIn("msg=Linear+would+not+make+the+issue", h["Location"])
        self.assertIsNone(
            c.execute("SELECT id FROM guest WHERE name='Nobody'").fetchone(), "no guest without its issue"
        )
        type(self).linear_made = {k: v for k, v in fake.issues.items() if k != "AGE-73"}  # for test 19's Linear
        st, h, body = req("GET", f"/guests/{gid}")
        self.assertEqual(st, 200)
        self.assertIn(f"https://{SEE}/i/{g['invite']}", body)
        self.assertIn("linear.app/agentsee/issue/AGE-73", body)
        objs = FakeR2.state["objects"]
        doc = json.loads(objs[f"guests/{gid}/guest.json"]["body"])
        self.assertEqual(
            (doc["name"], doc["state"], doc["events"][0]["what"]), ("Ada Lovelace", "invited", "guest:invited")
        )
        st, h, body = req("GET", "/guests")
        self.assertIn("Ada Lovelace", body)

        # ── the guest host is another site on the same port ──
        st, h, body = req("GET", "/", host=SEE)
        self.assertEqual(st, 200)
        self.assertIn("Send me a code", body)
        self.assertIn("runs a little script of ours", body)
        self.assertNotIn('class="engine-nav"', body, "nothing of the engine's on the guest host")
        self.assertIn("sets two cookies of its own", body, "the site's no-cookies footer is not repeated here")
        self.assertNotIn("No trackers, no cookies", body)
        self.assertNotIn('href="/podcast/"', body, "the lifted links go to the site, not this host")
        self.assertIn('href="https://agentsee.work/podcast/"', body)
        self.assertIn('href="https://agentsee.work/privacy/"', body)
        self.assertIn("default-src 'none'", h["Content-Security-Policy"])
        self.assertIn("connect-src 'self'", h["Content-Security-Policy"], "office.js fetches /idea/say")
        self.assertEqual(req("GET", "/episodes", host=SEE)[0], 404, "the engine's screens are not here")
        self.assertEqual(req("GET", "/guests", host=SEE)[0], 404)
        self.assertEqual(req("GET", f"/i/{g['invite']}")[0], 404, "nor the door on the engine host")
        st, h, body = req("GET", f"/i/{g['invite']}", host=SEE)
        self.assertEqual(st, 200)
        self.assertIn("An invitation for <b>Ada Lovelace</b>", body)
        self.assertIn('<p class="hello">Hello, <b>Ada Lovelace</b>.</p>', body, "greeted by name at the arrival")
        self.assertIn(f'name="invite" value="{g["invite"]}"', body)
        st, h, body = req("GET", "/i/nothing-like-this", host=SEE)
        self.assertIn("not one we know", body)
        st, h, body = req("GET", "/office", host=SEE)
        self.assertEqual((st, h["Location"]), (303, "/"))
        self.assertEqual(req("GET", "/see.css", host=SEE)[0], 200)
        self.assertEqual(req("GET", "/assets/styles.css", host=SEE)[0], 200)
        self.assertEqual(req("GET", "/assets/..%2Fstyles.css", host=SEE)[0], 404)

        # ── the arrival: Seymour meets a browser with no cookie of ours, once ──
        st, h, body = req("GET", "/", host=SEE)
        self.assertIn('<div class="arrival" id="arrival">', body)
        self.assertIn('aria-label="Seymour, the AgentSee eye, in his fedora"', body)
        self.assertEqual(body.count('id="mark"'), 1, "the masthead's mark keeps its ids; Seymour has his own")
        self.assertEqual((body.count('id="seymour"'), body.count("url(#seymour-clip)")), (1, 1))
        self.assertIn('class="mark dormant"', body, "no resting blink of his own: the script's sequence only")
        self.assertNotIn('class="hello"', body, "nobody to greet by name without an invitation")
        self.assertIn(f'src="{guests.pages.asset("/door.js")}"', body)
        self.assertEqual(req("GET", "/door.js", host=SEE)[0], 200)
        st, h, body = req("GET", "/", host=SEE, cookies={"see_session": "stale"})
        self.assertIn("Send me a code", body)
        self.assertNotIn(
            'id="arrival"', body, "a browser that has been here is not met again, nor is a third cookie set"
        )
        self.assertIsNone(h.get("Set-Cookie"))

        # ── the code: bound to the browser, five tries, once ──
        st, body, cid, ck = enter("not an address", g["invite"])
        self.assertEqual(st, 400)
        self.assertIn("not an email address", body)
        st, body, cid, ck = enter("Ada@Example.com ", g["invite"])
        self.assertEqual(st, 200)
        self.assertIn("A code is on its way", body)
        self.assertIn("ada@example.com", body)
        code, to = code_from_mail()
        self.assertEqual(to, "ada@example.com")
        self.assertNotIn('id="arrival"', req("GET", "/", host=SEE, cookies=ck)[2], "the code's cookie counts as been")
        st, h, body = req("POST", "/code", {"id": cid, "code": code}, SEE)
        self.assertEqual(st, 400)
        self.assertIn("another device", body, "no binding cookie, no entry")
        st, h, body = come_in(cid, "000000" if code != "000000" else "000001", ck["see_code"])
        self.assertEqual(st, 400)
        self.assertIn("Not that code; 4 more tries", body)
        self.assertIn(f'name="id" value="{cid}"', body, "the same code can be tried again")
        st, h, body = come_in(cid, code[:3] + " " + code[3:], ck["see_code"])
        self.assertEqual((st, h["Location"]), (303, "/office"))
        sess = jar(h)
        self.assertEqual(sess["see_code"], "", "the binding cookie is cleared")
        s1 = {"see_session": sess["see_session"]}
        st, h, body = come_in(cid, code, ck["see_code"])
        self.assertEqual(st, 400)
        self.assertIn("expired or was used", body, "a code works once")
        g = guests.guest(c, gid)
        self.assertEqual((g["state"], g["address"]), ("claimed", "ada@example.com"))
        self.assertTrue(g["claimed_at"])
        job = c.execute("SELECT * FROM linear_job WHERE guest=? ORDER BY id DESC", (gid,)).fetchone()
        self.assertEqual(
            (job["kind"], json.loads(job["args"])["issue"], job["done_at"]),
            ("claimed", "AGE-73", None),
            "the claim is for the worker to tell Linear, never this request",
        )
        doc = json.loads(objs[f"guests/{gid}/guest.json"]["body"])
        self.assertEqual(doc["state"], "claimed")
        self.assertEqual(len(doc["sessions"]), 1)
        self.assertEqual([e["what"] for e in doc["events"]], ["guest:invited", "guest:claimed", "guest:signin"])
        self.assertEqual(doc["events"][2]["who"], "ada@example.com", "the guest's acts are in the guest's name")

        # ── the office, on this device; a second device needs a code of its own ──
        st, h, body = req("GET", "/office", host=SEE, cookies=s1)
        self.assertEqual(st, 200)
        self.assertIn("You're in, Ada.", body)
        self.assertIn("ada@example.com", body)
        st, h, body = req("GET", "/", host=SEE, cookies=s1)
        self.assertIn("You're in, Ada.", body, "the door opens straight onto the office")
        st, h, body = req("GET", f"/i/{g['invite']}", host=SEE, cookies=s1)
        self.assertEqual((st, h["Location"]), (303, "/office"))
        forged = sess["see_session"][:-1] + ("1" if sess["see_session"].endswith("0") else "0")  # one digit changed
        st, h, body = req("GET", "/office", host=SEE, cookies={"see_session": forged})
        self.assertEqual(st, 303, "a forged signature is no session")
        st, body, cid, ck = enter("ada@example.com")  # no invite in the link this time: the address is known
        code, to = code_from_mail()
        st, h, body = come_in(cid, code, ck["see_code"])
        self.assertEqual(st, 303)
        s2 = {"see_session": jar(h)["see_session"]}
        self.assertEqual(
            c.execute("SELECT COUNT(*) FROM session WHERE guest=? AND revoked_at IS NULL", (gid,)).fetchone()[0], 2
        )
        st, h, body = req("GET", f"/guests/{gid}")
        self.assertIn("2 signed in", body)

        # ── a stranger with a right code sees no invitation ──
        st, body, cid, ck = enter("mallory@example.com")
        code, to = code_from_mail()
        st, h, body = come_in(cid, code, ck["see_code"])
        self.assertEqual(st, 403)
        self.assertIn("no invitation for this address", body)
        self.assertEqual(h.get_all("Set-Cookie"), None)
        self.assertEqual(
            c.execute("SELECT who FROM event WHERE what='guest:refused'").fetchone()[0], "mallory@example.com"
        )

        # ── an invitation made with an address refuses any other ──
        st, h, body = req("POST", "/guests/find", {"_t": web.CSRF, "name": "Bob Builder", "address": "Bob@example.com"})
        self.assertIn("Make the invitation and email it", body, "the button says a mail goes out on this click")
        mails = len(FakeSMTP.sent)
        st, h, body = req("POST", "/guests/new", {"_t": web.CSRF, "name": "Bob Builder", "address": "Bob@example.com"})
        gid2 = re.search(r"/guests/([0-9a-f]{8})", h["Location"]).group(1)
        self.assertIn("Invitation+made+and+emailed+to+bob%40example.com", h["Location"])
        g2 = guests.guest(c, gid2)
        self.assertEqual(g2["address"], "bob@example.com")
        self.assertEqual(len(FakeSMTP.sent), mails + 1, "with an address, the invitation is emailed as it is made")
        m = FakeSMTP.sent[-1]
        self.assertEqual((m["To"], m["Subject"]), ("bob@example.com", "An invitation to the AgentSee podcast"))
        self.assertIn(f"https://{SEE}/i/{g2['invite']}", m.get_content())
        st, h, body = req("GET", f"/guests/{gid2}")
        self.assertIn("Send the invitation again by email", body)
        # ── the mail failing does not lose the invitation ──
        FakeSMTP.fail = "send"
        st, h, body = req("POST", "/guests/new", {"_t": web.CSRF, "name": "Carol Shaw", "address": "carol@example.com"})
        gid3 = re.search(r"/guests/([0-9a-f]{8})", h["Location"]).group(1)
        self.assertIn("Invitation+made.+Not+sent", h["Location"])
        self.assertEqual(guests.guest(c, gid3)["address"], "carol@example.com")
        self.assertEqual(len(FakeSMTP.sent), mails + 1)
        st, h, body = req("GET", f"/guests/{gid3}")
        self.assertIn("Send the invitation by email", body)
        self.assertNotIn("again by email", body, "nothing went, so not again")
        st, h, body = req("POST", "/guests/new", {"_t": web.CSRF, "name": "Dan Nobody"})
        self.assertIn("msg=Invitation+made", h["Location"])
        self.assertNotIn("emailed", h["Location"], "no address, no mail")
        self.assertEqual(len(FakeSMTP.sent), mails + 1)
        st, body, cid, ck = enter("eve@example.com", g2["invite"])
        code, to = code_from_mail()
        self.assertEqual(come_in(cid, code, ck["see_code"])[0], 403)
        self.assertEqual(guests.guest(c, gid2)["state"], "invited")
        st, body, cid, ck = enter("bob@example.com", g2["invite"])
        code, to = code_from_mail()
        st, h, body = come_in(cid, code, ck["see_code"])
        self.assertEqual(st, 303)
        sb = {"see_session": jar(h)["see_session"]}
        self.assertEqual(guests.guest(c, gid2)["state"], "claimed")
        st, h, body = req("POST", f"/guests/{gid2}/send", {"_t": web.CSRF})
        self.assertEqual(st, 303)
        self.assertIn("Sent+to+bob%40example.com", h["Location"])
        m = FakeSMTP.sent[-1]
        self.assertEqual((m["To"], m["Subject"]), ("bob@example.com", "An invitation to the AgentSee podcast"))
        self.assertIn(f"https://{SEE}/i/{g2['invite']}", m.get_content())
        self.assertIn("Local would like to record", m.get_content())
        self.assertIn("mark it as not junk", m.get_content())  # the junk folder, and the reply that lifts it out
        self.assertIn("A reply, even one word, helps", m.get_content())

        # ── withdrawn: both devices out, the link dead; reissued: a new link, the address still bound ──
        st, h, body = req("POST", f"/guests/{gid}/revoke", {"_t": web.CSRF})
        self.assertEqual(st, 303)
        for s in (s1, s2):
            self.assertEqual(req("GET", "/office", host=SEE, cookies=s)[0], 303)
        self.assertIn("not one we know", req("GET", f"/i/{g['invite']}", host=SEE)[2])
        self.assertEqual(guests.guest(c, gid)["state"], "revoked")
        self.assertEqual(json.loads(objs[f"guests/{gid}/guest.json"]["body"])["state"], "revoked")
        st, h, body = req("GET", f"/guests/{gid}")
        self.assertIn("Reissue, with a new link", body)
        self.assertIn("withdrawn", body)
        st, h, body = req("POST", f"/guests/{gid}/reissue", {"_t": web.CSRF})
        g = guests.guest(c, gid)
        self.assertEqual((g["state"], g["address"], g["revoked_at"]), ("invited", "ada@example.com", None))
        self.assertNotEqual(g["invite"], doc["invite"])
        st, h, body = req("POST", f"/guests/{gid}/send", {"_t": web.CSRF})
        self.assertEqual((st, FakeSMTP.sent[-1]["To"]), (303, "ada@example.com"), "the new link, to the bound address")
        st, body, cid, ck = enter("other@example.com", g["invite"])
        code, to = code_from_mail()
        self.assertEqual(come_in(cid, code, ck["see_code"])[0], 403, "the address stays bound through a reissue")
        st, body, cid, ck = enter("ada@example.com", g["invite"])
        code, to = code_from_mail()
        st, h, body = come_in(cid, code, ck["see_code"])
        self.assertEqual(st, 303)
        s3 = {"see_session": jar(h)["see_session"]}
        self.assertEqual(guests.guest(c, gid)["state"], "claimed")

        # ── leaving ──
        st, h, body = req("POST", "/leave", host=SEE, cookies=s3)
        self.assertEqual((st, h["Location"], jar(h)["see_session"]), (303, "/", ""))
        self.assertEqual(req("GET", "/office", host=SEE, cookies=s3)[0], 303)
        self.assertEqual(c.execute("SELECT who FROM event WHERE what='guest:left'").fetchone()[0], "ada@example.com")

        # ── a browser's POST from another site is refused ──
        st, h, body = req("POST", "/leave", host=SEE, cookies=sb, headers={"Origin": "https://evil.example"})
        self.assertEqual(st, 403)
        st, h, body = req("POST", "/enter", {"address": "x@example.com"}, SEE, headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual(st, 403)
        st, h, body = req("POST", "/enter", {"address": "x@example.com"}, SEE, headers={"Origin": "null"})
        self.assertEqual(st, 403, "an opaque origin is another site")
        self.assertEqual(req("GET", "/office", host=SEE, cookies=sb)[0], 200, "Bob is still in")
        # which is why the guest host must not say no-referrer: under it a browser posts Origin: null to its own door
        self.assertEqual(req("GET", "/", host=SEE)[1]["Referrer-Policy"], "same-origin")
        self.assertEqual(req("GET", "/health")[1]["Referrer-Policy"], "no-referrer", "the engine host keeps its own")

        # ── the limits: codes per address, wrong tries, the cooldown, expiry ──
        sent = len(FakeSMTP.sent)
        for i in range(3):
            st, body, cid, ck = enter("many@example.com")
            self.assertEqual(st, 200)
        st, body, cid4, ck4 = enter("many@example.com")
        self.assertEqual(st, 429)
        self.assertIn("had its codes for now", body)
        self.assertEqual(len(FakeSMTP.sent), sent + 3)
        for i in range(4):
            st, h, body = come_in(cid, "000000", ck["see_code"])
            self.assertEqual(st, 400)
        self.assertIn("Not that code; 1 more try", body)
        st, h, body = come_in(cid, "000000", ck["see_code"])
        self.assertIn("that was the last try", body)
        self.assertNotIn('name="id"', body, "back at the door, not the code form")
        st, h, body = come_in(cid, "000000", ck["see_code"])
        self.assertIn("void after five wrong tries", body)
        c.execute("DELETE FROM code WHERE address='many@example.com' AND id!=?", (cid,))
        st, body, _, _ = enter("many@example.com")
        self.assertEqual(st, 429)
        self.assertIn("waits fifteen minutes", body)
        st, body, cid, ck = enter("late@example.com")
        c.execute("UPDATE code SET expires_at=? WHERE id=?", ("2000-01-01T00:00:00+00:00", cid))
        code, to = code_from_mail()
        self.assertIn("expired or was used", come_in(cid, code, ck["see_code"])[2])
        guests.PER_IP = (1, 600)
        try:
            self.assertIn("from this connection", enter("ip@example.com")[1])
        finally:
            guests.PER_IP = (12, 600)

        # ── mail that does not go is said so, on the guest's page and the engine's ──
        FakeSMTP.fail = "send"
        st, body, cid, ck = enter("quiet@example.com")
        self.assertEqual(st, 502)
        self.assertIn("could not send the code", body)
        st, h, body = req("GET", "/health")
        self.assertIn("Last mail failure", body)
        self.assertIn("SMTPDataError", body)
        self.assertIn("survive a restart", body)
        self.assertIn("office@agentsee.work", body)

        # ── a restart with the same key keeps the session; another key does not ──
        os.environ["ENGINE_SESSION_KEY"] = "another-key"
        self.assertEqual(req("GET", "/office", host=SEE, cookies=sb)[0], 303)
        os.environ["ENGINE_SESSION_KEY"] = "a-key-for-the-tests"
        self.assertEqual(req("GET", "/office", host=SEE, cookies=sb)[0], 200)
        srv.shutdown()

    def test_19_linear(self):
        """The bridge: the outbox the worker drains (the story test 18 left,
        told in order), the token refreshed and rotated into the vault, a
        comment, a label made once, a due date, a search, an issue made; then
        the day's end, a 401, a vault write that fails, a retired token;
        Health and the guest's page."""
        c = self.c()
        fake = FakeLinear()
        fake.issues.update(self.linear_made)  # what test 18 made, as Linear still has it
        linear.post = fake
        linear.vault = FakeVault("lr1", item="Linear podcast token")
        linear._token.update(access=None, until=0.0, unsaved=None)
        env = {"LINEAR_CLIENT_ID": "lcid", "LINEAR_CLIENT_SECRET": "lcs", "LINEAR_REFRESH_TOKEN": "lr1"}
        self.assertFalse(linear.ready({}))
        self.assertTrue(linear.ready(env))
        gid = c.execute("SELECT id FROM guest WHERE name='Ada Lovelace'").fetchone()[0]
        grace = c.execute("SELECT id FROM guest WHERE name='Grace Hopper'").fetchone()[0]

        # ── the outbox: the story waits for the worker; a failure holds that guest's later jobs; then it is told in order ──
        self.assertEqual(linear.drain(c, {}), 0, "nothing without the credential")
        jobs = c.execute("SELECT * FROM linear_job ORDER BY id").fetchall()
        self.assertEqual(
            [(j["kind"], j["guest"]) for j in jobs],
            [
                ("invited", gid),
                ("invited", grace),
                ("claimed", gid),
                ("revoked", gid),
                ("reissued", gid),
                ("sent", gid),
                ("claimed", gid),
            ],
            "test 18's story, in order",
        )
        self.assertEqual(linear.waiting(c), 7)
        fake.fail = 500
        self.assertEqual(
            linear.drain(c, env, log=lambda s: None), 1, "Grace's goes; Ada's first fails and holds the rest"
        )
        rows = c.execute("SELECT * FROM linear_job ORDER BY id").fetchall()
        self.assertEqual(
            (rows[0]["kind"], rows[0]["guest"], rows[0]["tries"], rows[0]["done_at"]), ("invited", gid, 1, None)
        )
        self.assertIn("Something went wrong", rows[0]["last_error"])
        self.assertGreater(rows[0]["next_at"], ledger.now())
        self.assertIsNotNone(rows[1]["done_at"])
        self.assertEqual(
            [(r["tries"], r["done_at"]) for r in rows[2:]], [(0, None)] * 5, "held behind the first, untried"
        )
        self.assertEqual(linear.drain(c, env), 0, "not before its time")
        ev = c.execute("SELECT * FROM event WHERE what='linear:failed'").fetchone()
        self.assertEqual((ev["guest"], json.loads(ev["detail"])["try"]), (gid, 1))
        c.execute("UPDATE linear_job SET next_at=NULL")
        self.assertEqual(linear.drain(c, env), 6)
        self.assertEqual((linear.waiting(c), linear.stuck(c)), (0, 0))
        self.assertEqual(fake.comments[0][0], "AGE-102")
        self.assertRegex(fake.comments[0][1], r"^Local made an invitation for Grace Hopper on the engine on .+")
        self.assertEqual([fake.labels[x]["name"] for x in fake.issues["AGE-102"]["labelIds"]], ["guest-invited"])
        story = [b for i, b in fake.comments if i == "AGE-73"]
        self.assertEqual(len(story), 6)
        page = re.escape(f"https://engine.agentsee.work/guests/{gid}")
        self.assertRegex(
            story[0],
            r"^Local made an invitation for Ada Lovelace on the engine on .+; no address yet, so the first to pass a "
            rf"code claims it\. Its page: {page}$",
        )
        self.assertRegex(
            story[1],
            r"^Ada Lovelace claimed their invitation through see\.agentsee\.work on .+, from ada@example\.com\.$",
        )
        self.assertRegex(story[2], r"^Local withdrew the invitation on .+; the link and every session are dead\.$")
        self.assertRegex(
            story[3],
            r"^Local issued Ada Lovelace a new link on .+; the old one and every session are dead, and ada@example\.com "
            r"stays bound\.$",
        )
        self.assertRegex(story[4], r"^Local emailed the invitation to ada@example\.com on .+\.$")
        self.assertRegex(story[5], r"^Ada Lovelace claimed their invitation through .+$")
        self.assertEqual(
            [fake.labels[x]["name"] for x in fake.issues["AGE-73"]["labelIds"]], ["guest-invited", "guest-claimed"]
        )
        ev = c.execute("SELECT * FROM event WHERE what='linear:done' AND guest=? ORDER BY id", (gid,)).fetchone()
        self.assertEqual(json.loads(ev["detail"])["comment"], "https://linear.app/agentsee/issue/AGE-73#comment-2")
        self.assertEqual(
            (fake.n, linear.vault.value, linear.vault.writes), (1, "lr2", 1), "one refresh, rotated into the vault"
        )

        # ── the verbs ──
        self.assertEqual(linear.me(env)["name"], "AgentSee Engine")
        q = linear.quote("Ada *Lovelace*", "First line.\n\nThird line.")
        self.assertEqual(
            q,
            "**Ada \\*Lovelace\\* wrote, through [see.agentsee.work](https://see.agentsee.work):**\n\n"
            "> First line.\n> \n> Third line.",
        )
        self.assertEqual(linear.comment(env, "AGE-73", q)["url"], "https://linear.app/agentsee/issue/AGE-73#comment-8")
        self.assertEqual(fake.comments[-1], ("AGE-73", q))
        n = len(fake.calls)
        linear.label(env, "AGE-73", "guest-claimed")
        self.assertEqual(fake.calls[n:], ["Issue", "Labels"], "a label already there is not set again")
        i = linear.label(env, "AGE-73", "booked")
        self.assertEqual(
            sorted(fake.labels[x]["name"] for x in i["labelIds"]), ["booked", "guest-claimed", "guest-invited"]
        )
        self.assertEqual(linear.due(env, "AGE-73", "2026-11-03")["dueDate"], "2026-11-03")
        self.assertEqual([i["identifier"] for i in linear.search(env, "ada")], ["AGE-73", "AGE-74"])
        self.assertEqual(linear.search(env, "nobody"), [])
        idea = linear.quote("Grace Hopper", "An idea.")
        new = linear.create_issue(env, "Grace Hopper, on compilers", idea, labels=("guest-claimed",))
        self.assertEqual(
            (new["identifier"], [fake.labels[x]["name"] for x in new["labelIds"]]), ("AGE-103", ["guest-claimed"])
        )
        self.assertEqual(fake.issues["AGE-103"]["description"], idea)
        with self.assertRaises(linear.LinearError) as cm:
            linear.issue(env, "AGE-999")
        self.assertIn("no such issue", str(cm.exception))
        self.assertEqual(fake.n, 1, "the access token is kept for the day")

        # ── the token: the day's end, a 401, a vault write that fails, a retired token ──
        linear._token["until"] = 0
        linear.me(env)
        self.assertEqual((fake.n, linear.vault.value), (2, "lr3"))
        fake.access = "revoked-elsewhere"
        linear.me(env)
        self.assertEqual(fake.n, 3, "a 401 is one fresh token and one more try")
        linear.vault.fail_write = True
        linear._token["until"] = 0
        with self.assertRaises(linear.LinearError) as cm:
            linear.me(env)
        self.assertIn("vault write failed", str(cm.exception))
        self.assertEqual(linear._token["unsaved"], "lr5")
        linear.me(env)
        self.assertEqual(
            (linear._token["unsaved"], linear.vault.value), (None, "lr5"), "held, then written on the next attempt"
        )
        linear.vault.value = "stale"
        linear._token["until"] = 0
        with self.assertRaises(linear.LinearError) as cm:
            linear.me(env)
        self.assertIn("consent again", str(cm.exception))
        linear.vault.value = fake.refresh

        # ── what the screens say ──
        os.environ.update(env)
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in env])
        title, body = web.health_page(c)
        self.assertIn("AgentSee Engine", body)
        self.assertIn("0 waiting, 0 given up; last failure", body)
        name, body = guests.guest_page(c, gid, "t")
        self.assertIn("linear:done", body)
        self.assertIn("#comment-2", body)

        # ── a label refused is not a failed job, and the error names the call; a job that gave up, put back ──
        fake.refuse = "Update"  # the label exists from Ada's story; putting it on the issue is what is refused
        args = {"issue": "AGE-102", "name": "Grace Hopper", "address": "grace@example.com", "when": "now"}
        linear.enqueue(c, "claimed", args, guest=grace)
        before = len(fake.comments)
        self.assertEqual(linear.drain(c, env, log=lambda s: None), 1, "the comment went; the label did not fail it")
        self.assertEqual(len(fake.comments), before + 1)
        ev = c.execute(
            "SELECT detail FROM event WHERE what='linear:done' AND guest=? ORDER BY id DESC", (grace,)
        ).fetchone()
        self.assertEqual(json.loads(ev["detail"])["label"], "not set: Update: 200: not allowed to take action")
        fake.refuse = None
        linear.enqueue(
            c, "sent", {"issue": "AGE-102", "who": "Local", "address": "grace@example.com", "when": "now"}, grace
        )
        c.execute("UPDATE linear_job SET tries=? WHERE done_at IS NULL", (linear.TRIES,))
        self.assertEqual((linear.waiting(c), linear.stuck(c)), (0, 1))
        self.assertEqual(linear.drain(c, env), 0, "given up: not tried again by itself")
        self.assertEqual(linear.retry(c, "local"), 1)
        self.assertEqual((linear.waiting(c), linear.stuck(c)), (1, 0))
        self.assertEqual(linear.drain(c, env, log=lambda s: None), 1)
        ev = c.execute("SELECT who, detail FROM event WHERE what='linear:retry'").fetchone()
        self.assertEqual((ev["who"], json.loads(ev["detail"])), ("local", {"jobs": 1}))
        entry = pathlib.Path(__file__).resolve().parent / "engine.py"
        r = subprocess.run(
            [sys.executable, str(entry), "--ledger", str(self.db), "linear", "--retry"],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(
            (r.returncode, r.stdout.strip()), (0, "0 put back in the queue\n0 sent; 0 waiting, 0 given up"), r.stderr
        )

    def test_20_entry(self):
        """engine.py as the box runs it, in a fresh interpreter, reaching a
        module that tools/ also has a file called: tools/ must stay off the
        engine's path, or tools/linear.py is the bridge (which it was, for a
        morning)."""
        env = {k: v for k, v in os.environ.items() if not k.startswith("LINEAR_")}
        entry = pathlib.Path(__file__).resolve().parent / "engine.py"
        r = subprocess.run(
            [sys.executable, str(entry), "--ledger", str(self.db), "linear", "--drain"],
            capture_output=True,
            text=True,
            env=env,
            timeout=60,
        )
        self.assertEqual((r.returncode, r.stdout.strip()), (0, "0 sent; 0 waiting, 0 given up"), r.stderr)

    def test_21_release(self):
        """The release: a version taken in with its hash and mirrored; a host's
        signature drawn and saved, each host signing the version once, which
        issues it; the guest's page before and after; the signing and what it
        refuses; the three copies in the archive, the PDF by email with a copy
        to hello@, the issue told and labelled; the copy re-rendered on demand
        on both hosts; a newer version leaving the signed one alone."""
        import release

        SEE = guests.HOST
        os.environ.update(self.menv, ENGINE_SESSION_KEY="a-key-for-the-tests")
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in (*self.menv, "ENGINE_SESSION_KEY", "ENGINE_USER")])
        client = archive.Client(self.r2env)
        patch = unittest.mock.patch.object(archive, "Client", lambda env=None: client)
        patch.start()
        self.addCleanup(patch.stop)
        c = self.c()
        objs = FakeR2.state["objects"]
        fake = FakeLinear()
        fake.issues.update(self.linear_made)
        linear.post = fake
        linear.vault = FakeVault("lr1", item="Linear podcast token")
        linear._token.update(access=None, until=0.0, unsaved=None)
        env = {"LINEAR_CLIENT_ID": "lcid", "LINEAR_CLIENT_SECRET": "lcs", "LINEAR_REFRESH_TOKEN": "lr1"}
        gid = c.execute("SELECT id FROM guest WHERE name='Ada Lovelace'").fetchone()[0]

        # ── versions: from text, from the issue's document; the hash; the mirror ──
        with self.assertRaises(release.ReleaseError):
            release.add(c, "# Short\n\nToo short to be the release.", "jameshartt@example.com")
        v1 = release.add(c, RELEASE_TEXT, "jameshartt@example.com", source="test")
        want = hashlib.sha256(release.clean(RELEASE_TEXT).encode()).hexdigest()
        self.assertEqual((v1["n"], v1["title"], v1["sha256"]), (1, "Appearing on the AgentSee podcast", want))
        self.assertEqual(objs["release/v1.md"]["body"].decode(), release.clean(RELEASE_TEXT))
        self.assertEqual(json.loads(objs["release/v1.json"]["body"])["signed"], {})
        with self.assertRaises(release.ReleaseError) as cm:
            release.add(c, RELEASE_TEXT, "x")
        self.assertIn("already has exactly this text", str(cm.exception))
        docs = linear.documents(env, "AGE-73")
        self.assertEqual(([d["title"] for d in docs], docs[0]["content"]), (["Guest release, version 1"], RELEASE_TEXT))
        self.assertIsNone(release.issued(c), "nobody has signed")
        self.assertEqual(release.waiting_for(c, 1), ["James", "Abrar"])

        web.STATE["ledger"] = str(self.db)
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), web.App)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        def req(method, path, data=None, host=None, cookies=None, headers=None):
            hdr = dict(headers or {})
            if host:
                hdr["Host"] = host
            if cookies:
                hdr["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
            body = urllib.parse.urlencode(data).encode() if data is not None else None
            r = urllib.request.Request(base + path, data=body, method=method, headers=hdr)
            opener = urllib.request.build_opener(NoRedirect)
            try:
                with opener.open(r, timeout=10) as resp:
                    return resp.status, resp.headers, resp.read().decode(errors="replace")
            except urllib.error.HTTPError as e:
                with e:
                    return e.code, e.headers, e.read().decode(errors="replace")

        def jar(h):
            return {sc.partition("=")[0]: sc.partition("=")[2].split(";")[0] for sc in h.get_all("Set-Cookie") or []}

        png = test_png()
        data_url = "data:image/png;base64," + base64.b64encode(png).decode()

        # ── the hosts: a profile each, a signature on file, a version signed once by each; then issued ──
        os.environ["ENGINE_USER"] = "nobody@example.com"
        st, h, body = req("GET", "/you")
        self.assertEqual(st, 200)
        self.assertIn("signs as James and Abrar", body)
        st, h, body = req("POST", "/you/sign/1", {"_t": web.CSRF})
        self.assertIn("signs+as+James+and+Abrar", h["Location"])
        os.environ["ENGINE_USER"] = "jameshartt@example.com"
        st, h, body = req("GET", "/you")
        self.assertEqual(st, 200)
        for s in ("No signature on file", "<canvas", "/sign.js", "What we may publish", "waiting for James, Abrar"):
            self.assertIn(s, body)
        st, h, body = req("POST", "/you/sign/1", {"_t": web.CSRF})
        self.assertIn("msg=Draw+or+upload+your+signature+first", h["Location"])
        st, h, body = req("POST", "/you/signature", {"_t": web.CSRF, "signature": data_url, "strokes": "0"})
        self.assertIn("msg=Draw+or+choose+a+signature+first", h["Location"])
        st, h, body = req(
            "POST", "/you/signature", {"_t": web.CSRF, "signature": "data:image/png;base64,AAAA", "strokes": "1"}
        )
        self.assertIn("msg=Not+a+PNG+image", h["Location"])
        st, h, body = req("POST", "/you/signature", {"_t": web.CSRF, "signature": data_url, "strokes": "1"})
        self.assertIn("msg=Saved", h["Location"])
        self.assertEqual(objs["release/hosts/james.png"]["body"], png)
        st, h, body = req("GET", "/you/signature.png")
        self.assertEqual((st, h["Content-Type"]), (200, "image/png"))
        st, h, body = req("POST", "/you/sign/1", {"_t": web.CSRF})
        self.assertIn("msg=Signed+version+1%3B+waiting+for+Abrar", h["Location"])
        st, h, body = req("POST", "/you/sign/1", {"_t": web.CSRF})
        self.assertIn("already", h["Location"])
        self.assertIsNone(release.issued(c), "Abrar has not signed")

        c.execute("DELETE FROM code WHERE address='ada@example.com'")  # her three codes of test 18 are spent
        st, h, body = req("POST", "/enter", {"address": "ada@example.com"}, SEE)
        self.assertEqual(st, 200)
        cid, bind = re.search(r'name="id" value="([^"]+)"', body).group(1), jar(h)["see_code"]
        code = re.search(r"\n    (\d{6})\n", FakeSMTP.sent[-1].get_content()).group(1)
        st, h, body = req("POST", "/code", {"id": cid, "code": code}, SEE, {"see_code": bind})
        self.assertEqual(st, 303)
        ada = {"see_session": jar(h)["see_session"]}
        st, h, body = req("GET", "/release", host=SEE, cookies=ada)
        self.assertEqual(st, 200)
        self.assertIn("signing this version", body, "not issued: nothing to sign yet")
        body = req("GET", "/office", host=SEE, cookies=ada)[2]
        self.assertIn("None of four done. Nothing for you yet: James and Abrar are signing the release", body)
        self.assertIn('<li data-state="waiting"><p class="head"><span class="dot" aria-hidden="true">1</span>', body)
        self.assertNotIn('class="progress"', body, "the office page is the strip at full size")
        body = req("GET", "/release", host=SEE, cookies=ada)[2]
        self.assertIn(
            '<nav class="progress" aria-label="Where you are"><a class="home" href="/office">The office</a>', body
        )
        self.assertIn('<li data-state="waiting" aria-current="page">', body, "the page's own step, with the hosts")
        self.assertIn('<p class="next">Nothing for you yet: James and Abrar are signing the release', body)

        os.environ["ENGINE_USER"] = "abrar@example.com"
        st, h, body = req("POST", "/you/signature", {"_t": web.CSRF, "signature": data_url, "strokes": "1"})
        st, h, body = req("POST", "/you/sign/1", {"_t": web.CSRF})
        self.assertIn("it+is+issued", h["Location"])
        self.assertEqual(release.issued(c), 1)
        self.assertEqual(sorted(json.loads(objs["release/v1.json"]["body"])["signed"]), ["Abrar", "James"])
        self.assertIn("issued", req("GET", "/you")[2])

        # ── the guest: the page, the refusals, the signing ──
        st, h, body = req("GET", "/office", host=SEE, cookies=ada)
        self.assertIn('href="/release"', body)
        self.assertIn("Read and sign it", body)
        self.assertIn('Next: <a href="/release">read and sign the release</a>.', body)
        self.assertIn('<li data-state="current" data-next>', body, "the next step is the card with weight")
        self.assertIn('<a class="button signal" href="/release">Read and sign it</a>', body)
        body = req("GET", "/release", host=SEE, cookies=ada)[2]
        self.assertIn('<li data-state="current" aria-current="page">', body)
        self.assertIn('<p class="next">Next: <a href="/release">read and sign the release</a>.</p>', body)
        self.assertNotIn('<p class="kicker">Next</p>', body, "no hand-off while the step is the guest's to do")
        st, h, body = req("GET", "/release", host=SEE, cookies=ada)
        self.assertEqual(st, 200)
        for s in (
            "Appearing on the AgentSee podcast",
            "What we may publish",
            "<ul>",
            "<canvas",
            "/sign.js",
            "/release/signature/James.png",
            "/release/signature/Abrar.png",
            'value="Ada Lovelace"',
            "Recorded with your signature",
            '<li>On <a href="https://agentsee.work" target="_blank" rel="noopener">agentsee.work</a> and on <b>YouTube</b>.</li>',
            '<a href="https://agentsee.work/privacy/" target="_blank" rel="noopener">privacy notice</a> covers',
        ):
            self.assertIn(s, body)
        self.assertNotIn("](", body, "Linear's link syntax never reaches a page")
        self.assertEqual(
            release.plain_inline(
                "On [agentsee.work](<https://agentsee.work>) and the [notice](<https://agentsee.work/privacy/>), **always**."
            ),
            "On agentsee.work and the notice (https://agentsee.work/privacy/), always.",
            "nor the PDF",
        )
        st, h, body = req("GET", "/release/signature/James.png", host=SEE, cookies=ada)
        self.assertEqual((st, h["Content-Type"]), (200, "image/png"))
        self.assertEqual(req("GET", "/release/signature/James.png", host=SEE)[0], 404, "nothing without a session")
        self.assertEqual(req("GET", "/release", host=SEE)[0], 303)
        self.assertEqual(req("GET", "/release.pdf", host=SEE, cookies=ada)[1]["Location"], "/release")

        def sign(live=False, **kw):
            data = {"name": "Ada Lovelace", "signature": data_url, "strokes": "1", "agree": "yes", **kw}
            return req("POST", "/release/sign", data, SEE, ada, {"X-Office": "live"} if live else None)

        for kw, said in (
            ({"strokes": "0"}, "Draw your signature in the box"),
            ({"name": " "}, "Type your full name"),
            ({"agree": ""}, "Tick the box"),
            ({"signature": "data:image/png;base64,AAAA"}, "Not a PNG image"),
        ):
            st, h, body = sign(**kw)
            self.assertEqual(st, 400, kw)
            self.assertIn(said, body)
            st, h, body = sign(live=True, **kw)  # from the script: the word alone, the drawing kept on the pad
            self.assertEqual(st, 400, kw)
            self.assertIn(said, json.loads(body)["error"])
        self.assertIsNone(guests.guest(c, gid)["signed_at"])
        sent = len(FakeSMTP.sent)
        st, h, body = sign(name="  Ada   Lovelace ")
        self.assertEqual((st, h["Location"]), (303, "/release"))
        g = guests.guest(c, gid)
        self.assertEqual(g["signed_version"], 1)
        self.assertTrue(g["signed_at"])
        row = release.guest_signature(c, gid)
        self.assertEqual(
            (row["name"], row["address"], row["version"], row["png"] == png, row["sha256"]),
            ("Ada Lovelace", "ada@example.com", 1, True, v1["sha256"]),
        )
        self.assertEqual(row["ip"], "127.0.0.1")

        # ── the copies, the mail, the issue ──
        rec = json.loads(objs[f"guests/{gid}/release-v1.json"]["body"])
        self.assertEqual(
            [(s["role"], s["name"]) for s in rec["signatures"]],
            [("host", "James"), ("host", "Abrar"), ("guest", "Ada Lovelace")],
        )
        self.assertEqual((rec["version"]["sha256"], rec["signatures"][0]["address"]), (v1["sha256"], None))
        self.assertIn("What we may publish", rec["text"])
        page = objs[f"guests/{gid}/release-v1.html"]["body"].decode()
        self.assertIn("data:image/png;base64,", page)
        self.assertIn('<a href="https://agentsee.work" target="_blank" rel="noopener">agentsee.work</a>', page)
        self.assertNotIn("](", page)
        self.assertIn("Ada Lovelace", page)
        self.assertIn("verified by a code", page)
        pdf = objs[f"guests/{gid}/release-v1.pdf"]["body"]
        self.assertTrue(pdf.startswith(b"%PDF-"), "fpdf2 is installed for the suite (check.yml)")
        self.assertEqual(json.loads(objs[f"guests/{gid}/guest.json"]["body"])["signed_version"], 1)
        self.assertEqual(len(FakeSMTP.sent), sent + 1)
        m = FakeSMTP.sent[-1]
        self.assertEqual(
            (m["To"], m["Cc"], m["Subject"]),
            ("ada@example.com", "hello@agentsee.work", "Your signed release for the AgentSee podcast"),
        )
        self.assertIn("Thank you for signing", m.get_body(preferencelist=("plain",)).get_content())
        att = list(m.iter_attachments())
        self.assertEqual(
            [(a.get_filename(), a.get_content_type()) for a in att], [("agentsee-release-v1.pdf", "application/pdf")]
        )
        self.assertEqual(att[0].get_payload(decode=True), pdf)
        job = c.execute("SELECT * FROM linear_job WHERE kind='signed'").fetchone()
        self.assertEqual((job["guest"], json.loads(job["args"])["version"]), (gid, 1))
        self.assertEqual(linear.drain(c, env, log=lambda s: None), 1)
        issue, text = fake.comments[-1]
        self.assertEqual(issue, "AGE-73")
        self.assertRegex(
            text,
            r"^Ada Lovelace signed the release, version 1, through see\.agentsee\.work on .+, from ada@example\.com\. "
            rf"The signed copy: guests/{gid}/release-v1\.pdf in the archive\.$",
        )
        self.assertIn("release-signed", [fake.labels[x]["name"] for x in fake.issues["AGE-73"]["labelIds"]])

        # ── afterwards: the signed page, the copy on demand on both hosts, a newer version ──
        st, h, body = req("GET", "/release", host=SEE, cookies=ada)
        self.assertEqual(st, 200)
        for s in (
            "Signed on",
            "/release.pdf",
            "/release/signature/mine.png",
            "by James, Abrar and you",
            '<a class="button" href="/office">Back to the office</a>',
            '<p class="kicker">Next</p><h2>The idea</h2>',
            '<a class="button signal" href="/idea">Sit down with the office</a>',
            '<li data-state="done" aria-current="page"><span class="dot" aria-hidden="true">&#10003;</span>',
            '<p class="next">Next: <a href="/idea">flesh the idea out with the office</a>.</p>',
        ):
            self.assertIn(s, body)
        self.assertLess(
            body.index("<h2>All three</h2>"), body.index("<h2>The idea</h2>"), "the hand-off under the signatures"
        )
        self.assertNotIn("<canvas", body)
        st, h, body = req("GET", "/release.pdf", host=SEE, cookies=ada)
        self.assertEqual((st, h["Content-Type"]), (200, "application/pdf"))
        self.assertTrue(body.startswith("%PDF-"))
        self.assertEqual(req("GET", "/release/signature/mine.png", host=SEE, cookies=ada)[0], 200)
        self.assertIn("Your copy", req("GET", "/office", host=SEE, cookies=ada)[2])
        st, h, body = req("GET", f"/guests/{gid}")
        self.assertIn("signed version 1 on", body)
        self.assertIn(f"/guests/{gid}/release.pdf", body)
        self.assertEqual(req("GET", f"/guests/{gid}/release.pdf")[1]["Content-Type"], "application/pdf")
        body = req("GET", "/guests")[2]
        self.assertIn("Signed", body)
        self.assertIn("<th>Next</th>", body)
        self.assertIn('flesh the idea out with the office <span class="muted">today</span>', body)
        self.assertIn('<span class="muted">not in yet</span>', body, "Grace has not come through her link")
        body = req("GET", f"/guests/{gid}")[2]
        today = dt.datetime.now(ledger.ZONE).strftime("%-d %B")
        self.assertIn(f"One of four done. Next: flesh the idea out with the office, since {today} (today).", body)
        self.assertIn(f'action="/guests/{gid}/nudge"', body)
        sent, before = len(FakeSMTP.sent), len(c.execute("SELECT id FROM linear_job").fetchall())
        st, h, body = req("POST", f"/guests/{gid}/nudge", {"_t": web.CSRF})
        self.assertEqual(st, 303)
        self.assertIn("msg=Sent+to+ada%40example.com%3A+Next%3A+flesh+the+idea+out+with+the+office.", h["Location"])
        m = FakeSMTP.sent[-1]
        self.assertEqual(
            (len(FakeSMTP.sent), m["To"], m["Subject"]),
            (sent + 1, "ada@example.com", "The idea for your AgentSee episode"),
        )
        text = m.get_content()  # the office's letter for the stage (remind.py), the one the daily pass sends
        self.assertIn("Hello Ada,", text)
        self.assertIn("A note from Abrar, in case it helps.", text, "a hand note opens in the host's name")
        self.assertIn(f"You signed the release on {today}; thank you. The next thing is the", text)
        self.assertIn(f"https://{SEE}/idea", text)
        self.assertIn("If anything is unclear or in the way, reply to this message", text)
        job = c.execute("SELECT * FROM linear_job ORDER BY id DESC").fetchone()
        self.assertEqual(
            tuple(json.loads(job["args"])[k] for k in ("step", "n", "auto")), ("idea", 1, False), job["args"]
        )
        self.assertEqual(job["kind"], "nudged")
        self.assertEqual(len(c.execute("SELECT id FROM linear_job").fetchall()), before + 1)
        self.assertEqual(linear.drain(c, env, log=lambda s: None), 1)
        self.assertIn("emailed Ada Lovelace the next step, the idea, on", fake.comments[-1][1])
        self.assertIn("(the first of its two notes, counted against the office's).", fake.comments[-1][1])
        body = req("GET", "/guests")[2]
        self.assertIn('<span class="muted">today</span> <span class="muted">reminded once</span>', body)
        v2 = release.add(c, RELEASE_TEXT.replace("video link", "studio link"), "jameshartt@example.com")
        self.assertEqual((v2["n"], release.issued(c)), (2, 1), "a new version is not issued until both sign it")
        st, h, body = req("GET", "/release", host=SEE, cookies=ada)
        self.assertIn("Signed on", body)
        self.assertIn("video link", body, "the guest's copy is the version they signed")
        self.assertIn("waiting for James, Abrar", req("GET", "/you")[2])
        entry = pathlib.Path(__file__).resolve().parent / "engine.py"
        r = subprocess.run(
            [sys.executable, str(entry), "--ledger", str(self.db), "release"],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("v1  Appearing on the AgentSee podcast", r.stdout)
        self.assertIn("[issued]", r.stdout)
        self.assertIn("v2 ", r.stdout)
        self.assertIn("[waiting for James, Abrar]", r.stdout)
        srv.shutdown()

    def test_21a_signature_ink(self):
        """A signature is kept as one ink on transparent whatever it came in: white
        strokes drawn on the dark theme, black on a photo of paper, white on black,
        trimmed and fitted alike; a second pass changes nothing; a flat image is
        kept. `release normalise` brings the images already in the ledger to the
        same, once. A host signs by command, with the record saying so."""
        from PIL import Image, ImageChops, ImageDraw

        import release

        def strokes(fill, paper):
            im = Image.new("RGBA", (300, 140), paper)
            ImageDraw.Draw(im).line([(40, 100), (90, 30), (140, 100), (200, 40), (250, 90)], fill=fill, width=5)
            out = io.BytesIO()
            im.save(out, "PNG")
            return out.getvalue()

        white_on_clear = strokes((239, 233, 224, 255), (0, 0, 0, 0))
        black_on_paper = strokes((0, 0, 0, 255), (247, 243, 234, 255))
        white_on_black = strokes((255, 255, 255, 255), (12, 12, 12, 255))
        outs = [release.normalise_png(x) for x in (white_on_clear, black_on_paper, white_on_black)]
        ims = [Image.open(io.BytesIO(o)) for o in outs]
        self.assertEqual([(i.mode, i.size) for i in ims], [("RGBA", release.CANVAS)] * 3)
        alpha = ims[0].getchannel("A")
        box = alpha.getbbox()
        self.assertTrue(box, "the strokes are there")
        self.assertTrue(box[0] >= release.PAD and box[2] <= release.CANVAS[0] - release.PAD, "fitted with room")
        self.assertTrue(box[2] - box[0] > release.CANVAS[0] // 2, "and scaled up to the canvas")
        for i in ims[1:]:
            self.assertEqual(i.getchannel("A").tobytes(), alpha.tobytes(), "the same strokes, any colour")
        ink = Image.new("RGB", release.CANVAS, release.INK)
        self.assertIsNone(ImageChops.difference(ims[0].convert("RGB"), ink).getbbox(), "one ink")
        self.assertEqual(release.normalise_png(outs[0]), outs[0], "a second pass changes nothing")
        flat = test_png()
        self.assertEqual(release.normalise_png(flat), flat, "no paper to tell the ink from: kept")
        self.assertLess(len(outs[1]), release.MAX_PNG)

        # ── the images already in the ledger: white strokes on file and on version 1, from the dark theme ──
        os.environ.update(self.menv)
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in (*self.menv, "ENGINE_USER")])
        client = archive.Client(self.r2env)
        patch = unittest.mock.patch.object(archive, "Client", lambda env=None: client)
        patch.start()
        self.addCleanup(patch.stop)
        c = self.c()
        objs = FakeR2.state["objects"]
        c.execute("UPDATE host_signature SET png=? WHERE host='James'", (white_on_clear,))
        c.execute("UPDATE release_signature SET png=? WHERE host='James' AND version=1", (white_on_clear,))
        changed = release.normalise_all(c, "jameshartt@example.com")
        self.assertEqual([(k, n) for k, n, *_ in changed], [("file", "James"), ("v1", "James")], "the flat ones kept")
        self.assertEqual(c.execute("SELECT png FROM host_signature WHERE host='James'").fetchone()[0], outs[0])
        self.assertEqual(release.signed_by(c, 1)["James"]["png"], outs[0])
        self.assertEqual(objs["release/hosts/james.png"]["body"], outs[0], "mirrored again")
        ev = c.execute("SELECT who, detail FROM event WHERE what='release:normalised'").fetchone()
        self.assertEqual(
            (ev["who"], json.loads(ev["detail"])), ("jameshartt@example.com", {"images": ["file James", "v1 James"]})
        )
        self.assertEqual(release.normalise_all(c, "x"), [], "once")

        # ── a host signs by command: the image from a file, then the version; the record says who ran it ──
        sig = pathlib.Path(self.tmp.name) / "james-on-paper.png"
        sig.write_bytes(black_on_paper)
        entry = pathlib.Path(__file__).resolve().parent / "engine.py"

        def run(*args):
            r = subprocess.run(
                [sys.executable, str(entry), "--ledger", str(self.db), "release", *args],
                capture_output=True,
                text=True,
                timeout=60,
                env={**os.environ, "ENGINE_USER": "jameshartt@example.com"},
            )
            return r.returncode, (r.stdout + r.stderr).strip()

        self.assertEqual(run("sign")[0], 1)
        rc, out = run("sign", "Nobody")
        self.assertEqual((rc, "signs as James and Abrar" in out), (1, True), out)
        rc, out = run("sign", "James", "--version", "9")
        self.assertEqual((rc, "no such version" in out), (1, True), out)
        rc, out = run("sign", "James", "--png", str(sig), "--version", "2")
        self.assertEqual(rc, 0, out)
        self.assertIn("James: signature image on file", out)
        self.assertIn("v2 signed by James [waiting for Abrar]", out)
        row = release.signed_by(c, 2)["James"]
        self.assertEqual(
            (row["png"], row["ip"], row["address"]), (outs[1], None, "jameshartt@example.com, by command for James")
        )
        self.assertEqual(row["ua"], "by command: engine.py release sign, run by jameshartt@example.com")
        rc, out = run("sign", "James", "--version", "2")
        self.assertEqual((rc, "already" in out), (1, True), out)
        rc, out = run("sign", "Abrar", "--version", "2")
        self.assertEqual((rc, "v2 signed by Abrar [issued: a guest sees it now]" in out), (0, True), out)
        self.assertEqual(release.issued(c), 2)
        rc, out = run("normalise")
        self.assertEqual((rc, out), (0, "nothing to change: every signature is ink on transparent"))
        rc, out = run()
        self.assertIn("James: image on file since", out)
        self.assertIn("v2 ", out)
        self.assertIn("[issued]", out)

    def test_22_idea(self):
        """The idea conversation: the skill as the system prompt and as a file;
        the start, a reply streamed and a reply waited for; what the API is
        sent and never sent; the ledger's turns and tokens; the issue's one
        transcript comment created then rewritten; the run-sheet draft found,
        saved, told and revised; the caps and a failure said in a sentence;
        the about-you form with a headshot; who may not talk."""
        import idea

        SEE = guests.HOST
        os.environ.update(self.menv, ENGINE_SESSION_KEY="a-key-for-the-tests", ANTHROPIC_API_KEY="sk-test")
        self.addCleanup(
            lambda: [os.environ.pop(k, None) for k in (*self.menv, "ENGINE_SESSION_KEY", "ANTHROPIC_API_KEY")]
        )
        client = archive.Client(self.r2env)
        patch = unittest.mock.patch.object(archive, "Client", lambda env=None: client)
        patch.start()
        self.addCleanup(patch.stop)
        c = self.c()
        objs = FakeR2.state["objects"]
        fake = FakeLinear()
        fake.issues.update(self.linear_made)
        linear.post = fake
        linear.vault = FakeVault("lr1", item="Linear podcast token")
        linear._token.update(access=None, until=0.0, unsaved=None)
        env = {"LINEAR_CLIENT_ID": "lcid", "LINEAR_CLIENT_SECRET": "lcs", "LINEAR_REFRESH_TOKEN": "lr1"}
        ai = FakeAnthropic()
        idea.open_stream = ai
        gid = c.execute("SELECT id FROM guest WHERE name='Ada Lovelace'").fetchone()[0]

        # ── the skill: the one source, with the site's questions and the episodes so far in it ──
        text = idea.skill_text(c)
        self.assertNotIn("---\nname:", text)
        self.assertIn("## The opening", text)
        self.assertNotIn("Question 4 of about 20", text)
        self.assertIn("1. If writing the code is no longer the expensive part", text)
        nine = f"### Episode 9: Nine ({DAY0})\n\nWhat happened in nine."
        self.assertIn(nine, text)
        self.assertNotIn("## Transcripts", text, "the file a guest takes away holds the notes, not the transcripts")
        self.assertIn("# Run-sheet draft:", text)
        self.assertEqual(
            idea.skill_text(),
            text.replace(nine, "(none yet: this would be the first)"),
        )

        # ── the system prompt: the skill and the transcripts cached, then this guest ──
        objs["episodes/ep9/out/transcript.txt"] = {
            "body": b"Abrar Mahmood: Nine is about nine things.\nJames Hartt: Nine of them.\n",
            "type": "text/plain",
            "meta": {},
        }
        self.assertFalse((archive.out_dir("ep9") / "transcript.txt").exists())
        prompt = idea.system_prompt(c, guests.guest(c, gid))
        self.assertEqual([b.get("cache_control") for b in prompt], [{"type": "ephemeral", "ttl": "1h"}, None])
        self.assertIn("## The episodes so far", prompt[0]["text"])
        self.assertIn("## Transcripts\n", prompt[0]["text"])
        self.assertIn("### Episode 9: Nine\n\nAbrar Mahmood: Nine is about nine things.", prompt[0]["text"])
        self.assertIn("with Ada Lovelace, who has signed the release", prompt[1]["text"])
        self.assertNotIn("Ada Lovelace", prompt[0]["text"], "the cached block is the same for every guest")
        self.assertTrue((archive.out_dir("ep9") / "transcript.txt").exists(), "fetched from the archive once")
        n = len(FakeR2.state["requests"])
        idea.system_prompt(c, guests.guest(c, gid))
        self.assertEqual(len(FakeR2.state["requests"]), n, "then read from the data dir")
        self.assertEqual(idea.known(c), (1, 1))

        # ── the hosts' page on the guest: the issue, read once an hour, kept, never in the cached block ──
        self.assertIn("## What the hosts noted", prompt[0]["text"], "how the page is held is in the skill")
        self.assertIn("no page on this guest that the office can read", prompt[1]["text"], "nothing read yet")
        fake.issues["AGE-73"]["description"] = (
            "## Who they are\n\nWrote the first program.\n\n## Caveats\n\nNever name the Analytical Engine's backer."
        )
        prompt = idea.system_prompt(c, guests.guest(c, gid), env=env)
        self.assertEqual(fake.calls.count("Notes"), 1)
        self.assertIn("## The hosts' page on this guest", prompt[1]["text"])
        self.assertIn(
            "AGE-73: Ada Lovelace, on engines\n\n## Who they are\n\nWrote the first program.", prompt[1]["text"]
        )
        self.assertIn("Never name the Analytical Engine's backer.", prompt[1]["text"])
        self.assertIn("The guest decides what the episode is about.", prompt[1]["text"])
        self.assertNotIn("Wrote the first program", prompt[0]["text"], "the cached block is the same for every guest")
        self.assertNotIn("no page on this guest", prompt[1]["text"])
        g = guests.guest(c, gid)
        self.assertTrue(g["notes"].startswith("AGE-73: Ada Lovelace, on engines"))
        self.assertTrue(g["notes_at"])
        idea.system_prompt(c, guests.guest(c, gid), env=env)
        self.assertEqual(fake.calls.count("Notes"), 1, "within the hour the copy serves")
        stale = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=2)).replace(microsecond=0).isoformat()
        c.execute("UPDATE guest SET notes_at=? WHERE id=?", (stale, gid))
        fake.issues["AGE-73"]["description"] += "\n\nConfirm the dates."
        fake.fail = 500
        prompt = idea.system_prompt(c, guests.guest(c, gid), env=env)
        self.assertIn("Wrote the first program", prompt[1]["text"], "Linear down: the copy serves")
        self.assertNotIn("Confirm the dates", prompt[1]["text"])
        self.assertEqual(guests.guest(c, gid)["notes_at"], stale, "and is not called fresh")
        prompt = idea.system_prompt(c, guests.guest(c, gid), env=env)
        self.assertIn("Confirm the dates.", prompt[1]["text"], "Linear back: read again")
        self.assertNotEqual(guests.guest(c, gid)["notes_at"], stale)
        self.assertNotIn("Confirm the dates", idea.skill_text(c), "the file a guest takes away carries no page")
        bob = guests.guest(c, c.execute("SELECT id FROM guest WHERE name='Bob Builder'").fetchone()[0])
        self.assertIsNone(idea.notes(c, bob, env), "no issue, no page")
        self.assertEqual(fake.calls.count("Notes"), 2, "the refused call is not counted; Bob's is never made")

        web.STATE["ledger"] = str(self.db)
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), web.App)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        def req(method, path, data=None, host=None, cookies=None, headers=None, raw=None):
            hdr = dict(headers or {})
            if host:
                hdr["Host"] = host
            if cookies:
                hdr["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
            body = urllib.parse.urlencode(data).encode() if data is not None else None
            if raw:
                body, hdr["Content-Type"] = raw
            r = urllib.request.Request(base + path, data=body, method=method, headers=hdr)
            opener = urllib.request.build_opener(NoRedirect)
            try:
                with opener.open(r, timeout=20) as resp:
                    return resp.status, resp.headers, resp.read().decode(errors="replace")
            except urllib.error.HTTPError as e:
                with e:
                    return e.code, e.headers, e.read().decode(errors="replace")

        def jar(h):
            return {sc.partition("=")[0]: sc.partition("=")[2].split(";")[0] for sc in h.get_all("Set-Cookie") or []}

        def sign_in(address):
            c.execute("DELETE FROM code WHERE address=?", (address,))
            st, h, body = req("POST", "/enter", {"address": address}, SEE)
            cid, bind = re.search(r'name="id" value="([^"]+)"', body).group(1), jar(h)["see_code"]
            code = re.search(r"\n    (\d{6})\n", FakeSMTP.sent[-1].get_content()).group(1)
            st, h, body = req("POST", "/code", {"id": cid, "code": code}, SEE, {"see_code": bind})
            self.assertEqual(st, 303)
            return {"see_session": jar(h)["see_session"]}

        ada, bobs = sign_in("ada@example.com"), sign_in("bob@example.com")

        # ── who may talk: a signed guest; the page before the first word ──
        self.assertEqual(req("GET", "/idea", host=SEE)[0], 303)
        st, h, body = req("GET", "/idea", host=SEE, cookies=bobs)
        self.assertEqual(st, 200)
        self.assertIn("The release comes first", body)
        st, h, body = req("POST", "/idea/say", {"start": "1"}, SEE, bobs)
        self.assertEqual(st, 400)
        self.assertIn("The release comes first", body)
        self.assertIn("After the release", req("GET", "/office", host=SEE, cookies=bobs)[2])
        self.assertIn("Sit down with the office", req("GET", "/office", host=SEE, cookies=ada)[2])
        st, h, body = req("GET", "/idea", host=SEE, cookies=ada)
        self.assertEqual(st, 200)
        for s in ("Begin", "/office.js", "The questions, as a file", "Europe/London", "The run-sheet draft"):
            self.assertIn(s, body)
        self.assertIn('<div id="next"></div>', body, "the hand-off's place, empty until there is a draft")
        self.assertIn('<li data-state="current" aria-current="page">', body)
        self.assertIn(
            '<li data-state="current"><span class="dot" aria-hidden="true">3</span><b><a href="/time">Time</a></b><small>To do</small>',
            body,
        )
        self.assertIn('<p class="next">Next: <a href="/idea">flesh the idea out with the office</a>.</p>', body)
        self.assertIn('<a class="button" href="/office">Back to the office</a>', body)
        self.assertNotIn(
            "Back to the office</a>",
            body.replace('<a class="button" href="/office">Back to the office</a>', ""),
            "one way back",
        )
        st, h, body = req("GET", "/idea/skill.md", host=SEE, cookies=ada)
        self.assertEqual((st, h["Content-Type"]), (200, "text/markdown; charset=utf-8"))
        self.assertIn("1. If writing the code", body)
        self.assertIn("## What the hosts noted", body)
        self.assertNotIn("Wrote the first program", body, "the hosts' page stays in the office")
        self.assertEqual((req("GET", "/office.js", host=SEE)[0], req("GET", "/chat.js", host=SEE)[0]), (200, 404))
        import pages

        self.assertRegex(pages.asset("/engine.css"), r"^/engine\.css\?v=[0-9a-f]{10}$", "a deploy changes the URL")
        self.assertEqual(pages.asset("/nothing.css"), "/nothing.css")
        self.assertIn('href="' + pages.asset("/see.css") + '"', req("GET", "/idea", host=SEE, cookies=ada)[2])
        self.assertEqual(req("GET", pages.asset("/office.js"), host=SEE)[0], 200, "the query is ignored")

        # ── the start, waited for; what the API is sent ──
        st, h, body = req("POST", "/idea/say", {"start": "1"}, SEE, ada, {"Accept": "text/event-stream"})
        self.assertEqual((st, h["Content-Type"]), (200, "text/event-stream; charset=utf-8"))
        done = json.loads(body.strip().split("\n\n")[-1].split("\n", 1)[1][len("data: ") :])
        self.assertEqual([s["id"] for s in done["sections"]], ["conversation"], "the Begin button becomes the box")
        self.assertTrue(
            done["sections"][0]["html"].startswith('<section class="section engine-section" id="conversation">')
        )
        self.assertIn('class="composer"', done["sections"][0]["html"])
        payload, headers = ai.payloads[-1]
        self.assertEqual(headers["x-api-key"], "sk-test")
        self.assertEqual(headers["anthropic-beta"], "server-side-fallback-2026-07-01")
        self.assertEqual((payload["model"], payload["max_tokens"], payload["stream"]), ("claude-opus-5-5", 4000, True))
        self.assertEqual((payload["fallbacks"], payload["output_config"]), ("default", {"effort": "medium"}))
        self.assertEqual(payload["system"][0]["cache_control"], {"type": "ephemeral", "ttl": "1h"})
        self.assertIn("The idea, before we record", payload["system"][0]["text"])
        self.assertIn("Nine is about nine things", payload["system"][0]["text"])
        self.assertIn("with Ada Lovelace", payload["system"][1]["text"])
        self.assertIn("Wrote the first program.", payload["system"][1]["text"], "the page, from the copy kept")
        self.assertEqual(payload["messages"], [{"role": "user", "content": idea.START}])
        self.assertNotIn("tools", payload)
        self.assertNotIn("thinking", payload)
        rows = idea.turns(c, gid)
        self.assertEqual([t["role"] for t in rows], ["start", "agent"])
        self.assertEqual((rows[1]["input_tokens"], rows[1]["output_tokens"], rows[1]["stop"]), (1500, 50, "end_turn"))
        self.assertEqual(guests.guest(c, gid)["idea_tokens"], 1050, "the cache read is not charged to the budget")
        st, h, body = req("GET", "/idea", host=SEE, cookies=ada)
        self.assertIn('<div class="turn agent"><p>That is the spine (1).', body)
        self.assertIn("<textarea", body)
        self.assertNotIn(">Begin<", body)
        self.assertNotIn(idea.START, body, "the start is the engine's line, not the guest's")
        self.assertLess(body.index("A conversation, here"), body.index("Or your own assistant"), "the office leads")
        self.assertIn("James and Abrar read the conversation as well as the draft", body)
        self.assertIn("and not the conversation behind it", body)
        self.assertIn('class="composer"', body)
        self.assertIn('placeholder="Your answer. Enter sends; Shift+Enter for a new line."', body)

        # ── a reply streamed ──
        st, h, body = req(
            "POST", "/idea/say", {"text": "It is about compilers."}, SEE, ada, {"Accept": "text/event-stream"}
        )
        self.assertEqual((st, h["Content-Type"]), (200, "text/event-stream; charset=utf-8"))
        events = [chunk.split("\n", 1) for chunk in body.strip().split("\n\n")]
        kinds = [e[0] for e in events]
        self.assertEqual(kinds[0], "event: delta")
        self.assertEqual(kinds[-1], "event: done")
        done = json.loads(events[-1][1][len("data: ") :])
        self.assertIn('class="turn agent"', done["html"])
        self.assertEqual(done["sections"], [], "a plain reply changes no section")
        streamed = "".join(json.loads(e[1][len("data: ") :])["t"] for e in events if e[0] == "event: delta")
        self.assertEqual(streamed, idea.turns(c, gid)[-1]["text"])
        self.assertEqual(ai.payloads[-1][0]["messages"][-1], {"role": "user", "content": "It is about compilers."})
        self.assertEqual(idea.exchanges(c, gid), 1)

        # ── the issue: one transcript comment, created then rewritten ──
        jobs = c.execute("SELECT kind FROM linear_job WHERE guest=? AND done_at IS NULL ORDER BY id", (gid,)).fetchall()
        self.assertEqual([j["kind"] for j in jobs], ["idea", "idea"])
        before = len(fake.comments)
        self.assertEqual(linear.drain(c, env, log=lambda s: None), 2)
        self.assertEqual(len(fake.comments), before + 1, "the second exchange rewrote the comment, not a new one")
        ident, transcript = fake.comments[-1]
        self.assertEqual(ident, "AGE-73")
        self.assertIn("**Ada Lovelace's conversation with the office", transcript)
        self.assertIn("1 exchanges", transcript)
        self.assertIn("> **The office:**", transcript)
        self.assertIn("> **Ada:**\n> It is about compilers.", transcript)
        self.assertNotIn(idea.START, transcript)
        self.assertTrue(guests.guest(c, gid)["idea_comment"].startswith("c-"))

        # ── the draft: found in the reply, saved, told, labelled; then revised ──
        ai.replies.append(
            "My guess: an hour on compilers.\n\n```markdown\n# Run-sheet draft: Compilers for everyone\n\n"
            "Ada on compilers.\n\n**Run length: 30 minutes.**\n\n## Areas\n\n**1. Intro**\n\n- What the podcast is\n```\n\n"
            "The office saves this and sends it to James and Abrar."
        )
        self.assertIn("finish the idea with the office", req("GET", "/office", host=SEE, cookies=ada)[2], "begun")
        sent = len(FakeSMTP.sent)
        st, h, body = req("POST", "/idea/say", {"text": "Write it up."}, SEE, ada)
        self.assertEqual(st, 303)
        g = guests.guest(c, gid)
        self.assertTrue(g["brief"].startswith("# Run-sheet draft: Compilers for everyone"))
        self.assertIn("**1. Intro**", g["brief"])
        self.assertNotIn("```", g["brief"])
        m = FakeSMTP.sent[-1]
        self.assertEqual(
            (len(FakeSMTP.sent), m["To"], m["Subject"]),
            (sent + 1, "ada@example.com", "Your run-sheet draft, and the next step"),
        )
        text = m.get_content()
        self.assertIn("Your run-sheet draft is with James and Abrar.", text)
        self.assertIn(
            f"The next step is a time to record. Pick the time you would prefer and up to two backups at\n\n    https://{SEE}/time",
            text,
        )
        self.assertIn("--- the draft ---\n\n# Run-sheet draft: Compilers for everyone", text)
        self.assertEqual(
            [
                e["who"]
                for e in c.execute(
                    "SELECT who FROM event WHERE what='mail:sent' AND guest=? ORDER BY id DESC LIMIT 1", (gid,)
                )
            ],
            ["see"],
        )
        st, h, body = req("GET", "/idea", host=SEE, cookies=ada)
        self.assertIn("Saved", body)
        self.assertIn("James and Abrar have it. Change anything here", body)
        self.assertIn("Compilers for everyone", body)
        self.assertIn('<pre class="brief">', body)
        self.assertIn(
            '<div id="next"><section class="section engine-section"><p class="kicker">Next</p><h2>The time</h2>', body
        )
        self.assertIn('<a class="button signal" href="/time">Pick a time</a>', body)
        self.assertLess(body.index('id="draft"'), body.index('id="next"'), "the hand-off under the draft")
        self.assertLess(body.index('id="next"'), body.index('id="about"'), "and before the about-you form")
        self.assertIn('<li data-state="done" aria-current="page">', body, "the idea, done, is where the page is")
        self.assertIn(
            '<li data-state="current"><span class="dot" aria-hidden="true">3</span><b><a href="/time">Time</a></b><small>Next</small>',
            body,
        )
        self.assertIn('<p class="next">Next: <a href="/time">pick a time to record</a>.</p>', body)
        body = req("GET", "/office", host=SEE, cookies=ada)[2]
        self.assertIn("Drafted", body)
        self.assertIn('Two of four done. Next: <a href="/time">pick a time to record</a>.', body)
        self.assertIn(
            '<li data-state="current" data-next><p class="head"><span class="dot" aria-hidden="true">3</span><b>The time</b></p>',
            body,
        )
        self.assertIn('<a class="button signal" href="/time">Pick a time</a>', body)
        self.assertIn("pick a time to record <span", req("GET", "/guests")[2], "the Guests screen's Next column")
        self.assertEqual(linear.drain(c, env, log=lambda s: None), 2)
        drafted = [b for i, b in fake.comments if "The run-sheet draft for Ada Lovelace" in b]
        self.assertEqual(len(drafted), 1)
        self.assertIn("written by the office from what they said", drafted[0])
        self.assertIn("> # Run-sheet draft: Compilers for everyone", drafted[0])
        self.assertIn("idea-drafted", [fake.labels[x]["name"] for x in fake.issues["AGE-73"]["labelIds"]])
        st, h, body = req("POST", "/idea/brief", {"brief": "# Run-sheet draft: Better\n\nRevised by hand."}, SEE, ada)
        self.assertEqual((st, h["Location"]), (303, "/idea?saved=draft#draft"), "back to the draft, not the top")
        self.assertEqual(guests.guest(c, gid)["brief"], "# Run-sheet draft: Better\n\nRevised by hand.")
        st, h, body = req("GET", "/idea?saved=draft", host=SEE, cookies=ada)
        self.assertLess(body.index('id="draft"'), body.index("<b>Saved.</b>"), "the word in its section")
        st, h, body = req(
            "POST", "/idea/brief", {"brief": "# Run-sheet draft: Live\n\nIn place."}, SEE, ada, {"X-Office": "live"}
        )
        self.assertEqual((st, h["Content-Type"]), (200, "application/json; charset=utf-8"), "the script's save")
        j = json.loads(body)
        self.assertEqual((j["ok"], [s["id"] for s in j["sections"]]), (True, ["draft", "next"]))
        self.assertTrue(j["sections"][1]["html"].startswith('<div id="next"><section'), "the hand-off, in place")
        self.assertEqual(len(FakeSMTP.sent), sent + 1, "a revision gets no second mail; the first draft did")
        html = j["sections"][0]["html"]
        self.assertTrue(html.startswith('<section class="section engine-section" id="draft">'), "the section, whole")
        self.assertIn("data-said><b>Saved.</b>", html)
        self.assertIn("Run-sheet draft: Live", html)
        self.assertEqual(guests.guest(c, gid)["brief"], "# Run-sheet draft: Live\n\nIn place.")
        st, h, body = req("POST", "/idea/brief", {"brief": "x"}, SEE, ada, {"X-Office": "live"})
        self.assertEqual((st, json.loads(body)), (400, {"ok": False, "error": "That is not a run-sheet."}))
        self.assertEqual(linear.drain(c, env, log=lambda s: None), 2)
        self.assertIn("as they revised it", fake.comments[-1][1])
        st, h, body = req("POST", "/idea/brief", {"brief": "x"}, SEE, ada)
        self.assertEqual((st, h["Location"]), (303, "/idea?err=That+is+not+a+run-sheet.&at=draft#draft"))
        st, h, body = req("GET", "/idea?err=That+is+not+a+run-sheet.&at=draft", host=SEE, cookies=ada)
        self.assertLess(body.index('id="draft"'), body.index("not a run-sheet"))
        self.assertLess(body.index("not a run-sheet"), body.index('id="about"'))
        self.assertIn("Run-sheet draft: Live", req("GET", f"/guests/{gid}")[2])

        # ── a failure said in a sentence, waited for and streamed; the caps ──
        ai.fail = 529
        st, h, body = req("POST", "/idea/say", {"text": "Again?"}, SEE, ada)
        self.assertEqual(st, 400)
        self.assertIn("would not answer: 529", body)
        self.assertEqual(idea.turns(c, gid)[-1]["role"], "guest", "the guest's words are kept; the reply never came")
        ai.fail = 529
        st, h, body = req("POST", "/idea/say", {"text": "Again?"}, SEE, ada, {"Accept": "text/event-stream"})
        self.assertEqual(st, 200)
        events = [chunk.split("\n", 1) for chunk in body.strip().split("\n\n")]
        self.assertEqual([e[0] for e in events], ["event: fail"])
        failed = json.loads(events[0][1][len("data: ") :])
        self.assertIn("would not answer", failed["m"])
        self.assertEqual((failed["kept"], failed["writing"]), (True, False), "the words stay; nothing is being written")
        st, h, body = req("GET", "/idea", host=SEE, cookies=ada)
        self.assertIn(pages.esc(idea.MISSING), body, "the page says the reply never came")
        self.assertLess(body.index("Again?</p></div>"), body.index(pages.esc(idea.MISSING)))
        self.assertNotIn(" disabled", body, "and the box is open")
        self.assertNotIn("data-writing", body)
        st, h, body = req("POST", "/idea/say", {"text": "Once more."}, SEE, ada)
        self.assertEqual(st, 303)
        sent = ai.payloads[-1][0]["messages"]
        self.assertEqual(sent[-1]["role"], "user")
        self.assertEqual(sent[-1]["content"], "Again?\n\nAgain?\n\nOnce more.", "neighbours of one role joined")
        self.assertEqual(
            [m["role"] for m in sent], ["user", "assistant", "user", "assistant", "user", "assistant", "user"]
        )
        before = len(fake.comments)
        self.assertEqual(linear.drain(c, env, log=lambda s: None), 1, "the transcript, rewritten")
        self.assertEqual(len(fake.comments), before)
        self.assertIn(
            "5 exchanges",
            [b for i, b in fake.comments if "conversation with the office" in b][-1],
            "the two the office never answered count: they were said",
        )
        cfg = dict(ledger.CONFIG.get("idea") or {})
        ledger.CONFIG["idea"] = {**cfg, "max_turns": 5}
        try:
            st, h, body = req("POST", "/idea/say", {"text": "More."}, SEE, ada)
            self.assertEqual(st, 400)
            self.assertIn("limit of 5 turns", body)
            ledger.CONFIG["idea"] = {**cfg, "token_budget": 10}
            st, h, body = req("POST", "/idea/say", {"text": "More."}, SEE, ada)
            self.assertEqual(st, 400)
            self.assertIn("used all the office set aside", body)
            self.assertIn("used all the office set aside", req("GET", "/idea", host=SEE, cookies=ada)[2])
        finally:
            ledger.CONFIG["idea"] = cfg
        st, h, body = req("POST", "/idea/say", {"text": ""}, SEE, ada)
        self.assertEqual(st, 400)
        self.assertIn("Say something first", body)

        # ── about you: the fields, the headshot, the issue ──
        def multipart(fields, files):
            b = "----agentsee-test"
            out = []
            for k, v in fields.items():
                out.append(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
            for k, (fn, data, ct) in files.items():
                out.append(
                    f'--{b}\r\nContent-Disposition: form-data; name="{k}"; filename="{fn}"\r\nContent-Type: {ct}\r\n\r\n'.encode()
                    + data
                    + b"\r\n"
                )
            out.append(f"--{b}--\r\n".encode())
            return b"".join(out), f"multipart/form-data; boundary={b}"

        png = test_png(32, 32)
        about = {
            "shown_name": " Ada  Lovelace ",
            "bio": "Wrote the first program.",
            "link": "https://example.com/ada",
            "tz": "Europe/Paris",
        }
        st, h, body = req("POST", "/idea/about", host=SEE, cookies=ada, raw=multipart({**about, "link": "ftp://x"}, {}))
        self.assertEqual(
            (st, h["Location"]), (303, "/idea?err=The+link+should+start+with+https%3A%2F%2F&at=about#about")
        )
        body = req("GET", "/idea?err=The+link+should+start+with+https%3A%2F%2F&at=about", host=SEE, cookies=ada)[2]
        self.assertLess(body.index('id="about"'), body.index("should start with https://"))
        st, h, body = req(
            "POST",
            "/idea/about",
            host=SEE,
            cookies=ada,
            raw=multipart(about, {"headshot": ("me.png", png, "image/png")}),
        )
        self.assertEqual((st, h["Location"]), (303, "/idea?saved=about#about"))
        g = guests.guest(c, gid)
        self.assertEqual(
            (g["shown_name"], g["bio"], g["link"], g["tz"]),
            ("Ada Lovelace", about["bio"], about["link"], "Europe/Paris"),
        )
        shot = idea.headshot(c, gid)
        self.assertEqual((shot["type"], shot["name"], shot["data"] == png), ("image/png", "me.png", True))
        self.assertEqual(objs[f"guests/{gid}/headshot.png"]["body"], png)
        st, h, body = req("GET", "/idea/headshot", host=SEE, cookies=ada)
        self.assertEqual((st, h["Content-Type"]), (200, "image/png"))
        self.assertIn('value="Europe/Paris" selected', req("GET", "/idea", host=SEE, cookies=ada)[2])
        st, h, body = req(
            "POST", "/idea/about", host=SEE, cookies=ada, headers={"X-Office": "live"}, raw=multipart(about, {})
        )
        self.assertEqual(st, 200, body)
        j = json.loads(body)
        self.assertEqual([s["id"] for s in j["sections"]], ["about"])
        self.assertTrue(j["sections"][0]["html"].startswith('<section class="section engine-section" id="about">'))
        self.assertIn("data-said><b>Saved.</b>", j["sections"][0]["html"])
        self.assertIn('value="Europe/Paris" selected', j["sections"][0]["html"])
        self.assertEqual(linear.drain(c, env, log=lambda s: None), 2)
        self.assertIn("About Ada Lovelace", fake.comments[-1][1])
        self.assertIn("> Time zone: Europe/Paris", fake.comments[-1][1])
        self.assertIn(f"guests/{gid}/headshot.png", fake.comments[-2][1], "the save with the headshot, told")
        st, h, body = req(
            "POST",
            "/idea/about",
            host=SEE,
            cookies=ada,
            raw=multipart(about, {"headshot": ("x.gif", b"GIF89a....", "image/gif")}),
        )
        self.assertEqual(st, 303)
        self.assertIn("err=The+headshot+should+be+a+JPEG+or+a+PNG&at=about#about", h["Location"])
        self.assertIn("shown as Ada Lovelace, Europe/Paris", req("GET", f"/guests/{gid}")[2])
        self.assertIn("The office", req("GET", "/health")[2])
        self.assertIn("knows 1 episodes, 1 transcripts", req("GET", "/health")[2])

        # ── a reply that runs out of room is carried on from its last word, so the draft comes out whole ──
        head = (
            "Here it is.\n\n```markdown\n# Run-sheet draft: Whole again\n\nAda on compilers, in full.\n\n"
            "## Areas\n\n**1. Intro**\n\n- What the"
        )
        tail = " podcast is\n- Why Ada\n```\n\nThe office saves this and sends it to James and Abrar."
        ai.replies += [head, tail]
        ai.stops += ["max_tokens", "end_turn"]
        n = len(ai.payloads)
        st, h, body = req("POST", "/idea/say", {"text": "Write it whole."}, SEE, ada, {"Accept": "text/event-stream"})
        self.assertEqual(st, 200)
        self.assertEqual(len(ai.payloads), n + 2, "one more call, to carry on")
        more = ai.payloads[-1][0]["messages"]
        self.assertEqual(more[-2], {"role": "user", "content": "Write it whole."})
        self.assertEqual(more[-1], {"role": "assistant", "content": head}, "the text so far, as the assistant's own")
        last = idea.turns(c, gid)[-1]
        self.assertEqual((last["role"], last["text"], last["stop"]), ("agent", head + tail, "end_turn"))
        self.assertEqual((last["input_tokens"], last["output_tokens"]), (3000, 100), "both calls' usage")
        streamed = "".join(
            json.loads(e.split("\n", 1)[1][len("data: ") :])["t"]
            for e in body.strip().split("\n\n")
            if e.startswith("event: delta")
        )
        self.assertEqual(streamed, head + tail, "the page saw all of it, the seam included")
        done = json.loads(body.strip().split("\n\n")[-1].split("\n", 1)[1][len("data: ") :])
        self.assertEqual([s["id"] for s in done["sections"]], ["draft", "next"], "the draft and the hand-off, rendered")
        self.assertIn("Whole again", done["sections"][0]["html"])
        g = guests.guest(c, gid)
        self.assertTrue(g["brief"].startswith("# Run-sheet draft: Whole again"))
        self.assertIn("- What the podcast is", g["brief"])
        self.assertNotIn("```", g["brief"])

        # ── a reply still being written when the browser goes: the page meanwhile, a second message refused, the
        #    line kept open, and the reply finished and kept all the same ──
        ai.gate = gate = threading.Event()
        guests.PULSE = 0.2
        self.addCleanup(setattr, guests, "PULSE", 15)
        s = socket.create_connection(("127.0.0.1", srv.server_address[1]), timeout=5)
        self.addCleanup(s.close)
        said = urllib.parse.urlencode({"text": "I think this is a great episode for about 45 minutes"}).encode()
        s.sendall(
            b"POST /idea/say HTTP/1.1\r\nHost: %s\r\nCookie: see_session=%s\r\nAccept: text/event-stream\r\n"
            b"Content-Type: application/x-www-form-urlencoded\r\nContent-Length: %d\r\n\r\n%s"
            % (SEE.encode(), ada["see_session"].encode(), len(said), said)
        )
        got = b""
        while b"event: delta" not in got:
            got += s.recv(4096)
        self.assertTrue(idea.writing(gid), "the first word is out; the rest is held")
        st, h, body = req("GET", "/idea", host=SEE, cookies=ada)
        self.assertIn("great episode for about 45 minutes</p></div>", body, "the words are there")
        self.assertIn('<div class="turn agent" data-writing>', body, "and the turn being written")
        self.assertIn("The office is writing; its reply appears here when it is done.", body)
        self.assertIn('required disabled placeholder="Your answer.', body, "the box is closed")
        self.assertIn('class="signal" disabled>Send<', body)
        self.assertNotIn(pages.esc(idea.MISSING), body)
        st, h, body = req("GET", "/idea/live", host=SEE, cookies=ada)
        self.assertEqual(
            (st, h["Content-Type"], json.loads(body)), (200, "application/json; charset=utf-8", {"writing": True})
        )
        st, h, body = req(
            "POST",
            "/idea/say",
            {"text": "Continue, seemed to have stalled."},
            SEE,
            ada,
            {"Accept": "text/event-stream"},
        )
        events = [chunk.split("\n", 1) for chunk in body.strip().split("\n\n")]
        self.assertEqual([e[0] for e in events], ["event: fail"])
        self.assertEqual(
            json.loads(events[0][1][len("data: ") :]),
            {
                "m": "One thing at a time: the office is still writing its last reply. It appears here when it is done.",
                "kept": False,
                "writing": True,
            },
        )
        self.assertEqual(idea.turns(c, gid)[-1]["text"], "I think this is a great episode for about 45 minutes")
        while b": writing\n\n" not in got:
            got += s.recv(4096)
        self.assertNotIn(b"event: done", got, "a comment keeps the line open while the model is silent")
        s.close()  # the browser goes (a reload, a phone in a pocket)
        gate.set()
        for _ in range(200):
            if not idea.writing(gid):
                break
            time.sleep(0.02)
        rows = idea.turns(c, gid)
        self.assertEqual(
            ([t["role"] for t in rows[-2:]], rows[-1]["stop"]), (["guest", "agent"], "end_turn"), "finished, and kept"
        )
        self.assertTrue(rows[-1]["text"].startswith("That is the spine ("))
        st, h, body = req("GET", "/idea/live", host=SEE, cookies=ada)
        j = json.loads(body)
        self.assertEqual((j["writing"], [x["id"] for x in j["sections"]]), (False, ["conversation", "draft", "next"]))
        self.assertIn(rows[-1]["text"][:24], j["sections"][0]["html"], "the reply, for the page to put in place")
        self.assertNotIn("data-writing", j["sections"][0]["html"])
        self.assertNotIn(" disabled", j["sections"][0]["html"])
        self.assertIn("Whole again", j["sections"][1]["html"])
        self.assertEqual(req("GET", "/idea/live", host=SEE)[2], '{"writing": false, "go": "/"}', "no session: the door")
        self.assertEqual(
            json.loads(req("GET", "/idea/live", host=SEE, cookies=bobs)[2]),
            {"writing": False, "go": "/idea"},
            "unsigned",
        )
        srv.shutdown()

    def test_23_booking(self):
        """The time (AGE-109, AGE-155): the rules on the guest's page; a request
        refused for notice, for the hour, for an overlap; one asked in the guest's
        zone with London beside it, told to the hosts by mail and to the issue; the
        tiles, one per time, that each host ticks in one go and can change until the
        other answers; the guest's highest time both can do booked, with the
        confirmation, the calendar file, the due date and the label; a request the
        booking leaves hopeless declined by the office; a tick on a time that clashes
        with another recording refused; a second recording on a day, clear of the
        first (AGE-158), named on its tile, ticked and booked, and the request that
        clashes with it declined; the hosts' calendar with both on the day;
        a host who can do none, and two hosts with nothing in common, each a decline
        at once; a request from before, answered one at a time, still read; the join
        link before, inside and after its window; a cancel; a withdrawal."""
        from zoneinfo import ZoneInfo

        import schedule

        SEE = guests.HOST
        os.environ.update(self.menv, ENGINE_SESSION_KEY="a-key-for-the-tests")
        self.addCleanup(
            lambda: [
                os.environ.pop(k, None)
                for k in (*self.menv, "ENGINE_SESSION_KEY", "ENGINE_USER", "RIVERSIDE_GUEST_LINK")
            ]
        )
        client = archive.Client(self.r2env)
        patch = unittest.mock.patch.object(archive, "Client", lambda env=None: client)
        patch.start()
        self.addCleanup(patch.stop)
        c = self.c()
        fake = FakeLinear()
        fake.issues.update(self.linear_made)
        linear.post = fake
        linear.vault = FakeVault("lr1", item="Linear podcast token")
        linear._token.update(access=None, until=0.0, unsaved=None)
        env = {"LINEAR_CLIENT_ID": "lcid", "LINEAR_CLIENT_SECRET": "lcs", "LINEAR_REFRESH_TOKEN": "lr1"}
        gid = c.execute("SELECT id FROM guest WHERE name='Ada Lovelace'").fetchone()[0]
        web.STATE["ledger"] = str(self.db)
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), web.App)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        def req(method, path, data=None, host=None, cookies=None, headers=None):
            hdr = dict(headers or {})
            if host:
                hdr["Host"] = host
            if cookies:
                hdr["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
            body = urllib.parse.urlencode(data).encode() if data is not None else None
            r = urllib.request.Request(base + path, data=body, method=method, headers=hdr)
            opener = urllib.request.build_opener(NoRedirect)
            try:
                with opener.open(r, timeout=10) as resp:
                    return resp.status, resp.headers, resp.read().decode(errors="replace")
            except urllib.error.HTTPError as e:
                with e:
                    return e.code, e.headers, e.read().decode(errors="replace")

        def jar(h):
            return {sc.partition("=")[0]: sc.partition("=")[2].split(";")[0] for sc in h.get_all("Set-Cookie") or []}

        def drained():
            n = linear.drain(c, env, log=lambda s: None)
            self.assertGreaterEqual(n, 1)
            return fake.comments[-1]

        # ── Ada comes in on a fresh device; the page, signed in only ──
        c.execute("DELETE FROM code WHERE address='ada@example.com'")
        st, h, body = req("POST", "/enter", {"address": "ada@example.com"}, SEE)
        cid, bind = re.search(r'name="id" value="([^"]+)"', body).group(1), jar(h)["see_code"]
        code = re.search(r"\n    (\d{6})\n", FakeSMTP.sent[-1].get_content()).group(1)
        st, h, body = req("POST", "/code", {"id": cid, "code": code}, SEE, {"see_code": bind})
        ada = {"see_session": jar(h)["see_session"]}
        self.assertIn("Pick a time", req("GET", "/office", host=SEE, cookies=ada)[2])
        self.assertEqual(req("GET", "/time", host=SEE)[0], 303, "signed in only")
        st, h, body = req("GET", "/time", host=SEE, cookies=ada)
        self.assertEqual(st, 200)
        for s in (
            "Monday 10:00 London is perfect",
            "latest start is 16:00 London",
            "At least 7 days",
            'name="tz"',
            'name="when0"',
            'option value="Europe/Paris" selected',
            "data-calendar",
            'data-from="08:00"',
            'data-to="16:00"',
            'class="cal"',
            "<noscript>",
            "data-chosen",
            'name="when0"',
        ):
            self.assertIn(s, body)
        self.assertNotIn('step="900"', body, "no grid of minutes counted from the moment the page loaded")
        soon = (dt.datetime.now(ledger.ZONE) + dt.timedelta(days=3)).date()
        self.assertIn(
            f'<span class="day soon" title="too soon: we ask for a week&#x27;s notice">{soon.day}</span>', body
        )
        ten = dt.datetime.now(ledger.ZONE) + dt.timedelta(days=10)
        self.assertIn(
            f'data-day="{ten.date().isoformat()}" data-offset="{int(ten.utcoffset().total_seconds() // 60)}"', body
        )
        self.assertEqual(req("GET", "/time.js", host=SEE)[0], 200)

        # ── the request: refused for notice, the hour, an overlap, a zone, no time; then asked ──
        day = (dt.datetime.now(ledger.ZONE) + dt.timedelta(days=10)).replace(hour=10, minute=0, second=0, microsecond=0)
        while day.weekday() >= 5:
            day += dt.timedelta(days=1)
        backup = day + dt.timedelta(days=7)

        def sydney(t):
            return t.astimezone(ZoneInfo("Australia/Sydney")).strftime("%Y-%m-%dT%H:%M")

        def ask(**kw):
            return req("POST", "/time/ask", {"tz": "Australia/Sydney", "when0": sydney(day), **kw}, SEE, ada)

        for kw, said in (
            ({"when0": sydney(day - dt.timedelta(days=8))}, "at least 7 days from today"),
            ({"when0": sydney(day.replace(hour=17))}, "between 08:00 and 16:00 London, so nothing runs past 18:00"),
            ({"when1": sydney(day + dt.timedelta(hours=1))}, "overlaps another of your times"),
            ({"tz": "Mars/Olympus"}, "not a time zone"),
            ({"when0": ""}, "the slot you would prefer"),
            ({"when0": "soon"}, "A day and a time"),
        ):
            st, h, body = ask(**kw)
            self.assertEqual(st, 400, kw)
            self.assertIn(said, body)
        live = {"X-Office": "live"}
        st, h, body = req(
            "POST", "/time/ask", {"tz": "Australia/Sydney", "when0": sydney(day.replace(hour=17))}, SEE, ada, live
        )
        self.assertEqual(st, 400)
        self.assertIn("between 08:00 and 16:00 London", json.loads(body)["error"])
        sent = len(FakeSMTP.sent)
        st, h, body = req(
            "POST",
            "/time/ask",
            {"tz": "Australia/Sydney", "when0": sydney(day), "when1": sydney(backup)},
            SEE,
            ada,
            live,
        )
        self.assertEqual((st, h["Content-Type"]), (200, "application/json; charset=utf-8"), body)
        j = json.loads(body)
        self.assertEqual([s["id"] for s in j["sections"]], ["time"], "the block that changed, in place")
        self.assertTrue(j["sections"][0]["html"].startswith('<div id="time">'))
        for s in ("Asked", "Withdraw and pick again", "data-live"):
            self.assertIn(s, j["sections"][0]["html"])
        b = schedule.current(c, gid)
        self.assertEqual((b["state"], b["tz"], b["offered"], b["answers"]), ("asked", "Australia/Sydney", 0, "{}"))
        choices = [dt.datetime.fromisoformat(x) for x in json.loads(b["choices"])]
        self.assertEqual(choices, [day, backup], "the guest's wall time is the London instant")
        self.assertEqual(guests.guest(c, gid)["tz"], "Australia/Sydney", "the zone they booked in is theirs")
        st, h, body = req("GET", "/time", host=SEE, cookies=ada)
        for s in (day.strftime("%a %d %b %Y, %H:%M"), "Sydney", "with James and Abrar", "Withdraw and pick again"):
            self.assertIn(s, body)
        self.assertIn(
            '<p class="kicker">Next</p><h2>Nothing for you just now</h2><p>James and Abrar are answering', body
        )
        self.assertIn('<li data-state="waiting" aria-current="page">', body)
        self.assertIn(
            '<p class="next">Nothing for you just now: James and Abrar are answering the times you gave', body
        )
        body = req("GET", "/office", host=SEE, cookies=ada)[2]
        self.assertIn("Asked for", body)
        self.assertIn("Two of four done. Nothing for you just now:", body)
        self.assertNotIn("data-next", body, "nothing is the guest's to do")
        self.assertIn('<span class="muted">nothing for you just now</span>', req("GET", "/guests")[2])
        m = FakeSMTP.sent[-1]
        self.assertEqual(
            (len(FakeSMTP.sent), m["To"], m["Subject"]),
            (sent + 1, "hello@agentsee.work", "A time to accept: Ada Lovelace"),
        )
        self.assertIn(f"/guests/{gid}", m.get_content())
        issue, text = drained()
        self.assertEqual(issue, "AGE-73")
        self.assertIn(f"Ada Lovelace asked, through {linear.office()}, to record on", text)
        self.assertIn("backups", text)

        # ── the hosts: a stranger refused; the tiles; James ticks the backup, then changes to both; Abrar ticks
        #    the backup alone, and Ada's highest time both can do, the backup, is booked ──
        os.environ["ENGINE_USER"] = "nobody@example.com"
        st, h, body = req("POST", f"/guests/{gid}/accept", {"_t": web.CSRF, "pick0": "1"})
        self.assertIn("hosts+are+James+and+Abrar", h["Location"])
        os.environ["ENGINE_USER"] = "jameshartt@example.com"
        st, h, body = req("GET", f"/guests/{gid}")
        kind, word = schedule._day_word(day, {}, set(), schedule.settings())
        for s in (
            'class="offers"',
            f'<label class="offer {kind}" title="{word}"><input type="checkbox" name="pick0" value="1"><span class="medal">🥇</span>',
            '<span class="medal">🥈</span>',
            f'<span class="wday">{day.strftime("%A")}</span><span class="dom">{day.day}</span><span class="month">{day.strftime("%B")}</span>',
            '<span class="time">10:00 London</span>',
            f'<span class="theirs">{day.astimezone(ZoneInfo("Australia/Sydney")).strftime("%a %-d %b, %H:%M")} Sydney</span>',
            f'<span class="word">{schedule.TILE_WORDS[kind]}</span>',
            "Tick every time you can do, then accept. Ada&#8217;s highest that suits you both is booked.",
            "Accept the ticked times",
            "None of these",
        ):
            self.assertIn(s, body)
        self.assertNotIn('name="pick2"', body, "two times asked for, two tiles")
        self.assertIn("asked; waiting for James, Abrar", req("GET", "/guests")[2])
        sent = len(FakeSMTP.sent)
        st, h, body = req("POST", f"/guests/{gid}/accept", {"_t": web.CSRF})
        self.assertIn("Tick+the+times+you+can+do%2C+or+say+none+of+these", h["Location"])
        st, h, body = req("POST", f"/guests/{gid}/accept", {"_t": web.CSRF, "pick1": "1"})
        self.assertIn("You+can+do+silver%3B+waiting+for+Abrar", h["Location"])
        b = schedule.current(c, gid)
        self.assertEqual(
            (b["state"], b["offered"], schedule.picks_of(b, "James"), schedule.picks_of(b, "Abrar")),
            ("asked", 0, [1], None),
        )
        self.assertEqual(len(FakeSMTP.sent), sent, "the guest hears the outcome only")
        self.assertIn("James can do silver; waiting for Abrar", drained()[1])
        self.assertIn("asked; waiting for Abrar", req("GET", "/guests")[2])
        st, h, body = req("GET", f"/guests/{gid}")
        self.assertIn('<input type="checkbox" name="pick1" value="1" checked>', body)
        self.assertIn("You said silver; change it until Abrar has answered.", body)
        self.assertIn("Change to the ticked times", body)
        st, h, body = req("POST", f"/guests/{gid}/accept", {"_t": web.CSRF, "pick0": "1", "pick1": "1"})
        self.assertIn("You+can+do+gold+and+silver%3B+waiting+for+Abrar", h["Location"])
        self.assertEqual(schedule.picks_of(schedule.current(c, gid), "James"), [0, 1])
        grace = c.execute("SELECT id FROM guest WHERE name='Grace Hopper'").fetchone()[0]
        c.execute("UPDATE guest SET address='grace@example.com', signed_version=1 WHERE id=?", (grace,))
        clash = backup.replace(hour=11)  # Grace asks for the same day, an hour into Ada's two, and a week on
        c.execute(
            "INSERT INTO booking (id, guest, tz, choices, offered, answers, state, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (
                "graceclash01",
                grace,
                "Europe/London",
                json.dumps([clash.isoformat(), (clash + dt.timedelta(days=7)).isoformat()]),
                0,
                "{}",
                "asked",
                ledger.now(),
                ledger.now(),
            ),
        )
        said = schedule.answer(c, schedule.booking(c, "graceclash01"), "James", [0], "jameshartt@example.com")
        self.assertEqual(said, "You can do gold; waiting for Abrar", "James can do only the hours Ada is about to take")
        bob = c.execute("SELECT id FROM guest WHERE name='Bob Builder'").fetchone()[0]
        same = backup.replace(hour=14)  # Bob asks for that day too, both times clear of Ada's two hours
        c.execute(
            "INSERT INTO booking (id, guest, tz, choices, offered, answers, state, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (
                "bobsameday01",
                bob,
                "Europe/London",
                json.dumps([same.isoformat(), same.replace(hour=16).isoformat()]),
                0,
                "{}",
                "asked",
                ledger.now(),
                ledger.now(),
            ),
        )
        os.environ["ENGINE_USER"] = "abrar@example.com"
        body = req("GET", f"/guests/{gid}")[2]
        self.assertEqual(
            body.count('<span class="who">James can</span>'), 2, "what the other host ticked, on the tiles"
        )
        self.assertIn("Tick every time you can do", body)
        sent = len(FakeSMTP.sent)
        st, h, body = req("POST", f"/guests/{gid}/accept", {"_t": web.CSRF, "pick1": "1"})
        self.assertIn("Booked%3A", h["Location"])
        self.assertIn("Ada%27s+first+backup%3B+Ada+has+the+confirmation", h["Location"])
        b = schedule.current(c, gid)
        self.assertEqual((b["state"], b["offered"], dt.datetime.fromisoformat(b["start_at"])), ("booked", 1, backup))
        m = FakeSMTP.sent[sent]
        self.assertEqual(
            (len(FakeSMTP.sent), m["To"], m["Cc"], m["Subject"]),
            (sent + 2, "ada@example.com", "hello@agentsee.work", "Booked: your recording with AgentSee"),
            "the confirmation; then Grace, whose only tick from James clashes with it, asked to pick again",
        )
        gone = FakeSMTP.sent[sent + 1]
        self.assertEqual((gone["To"], gone["Subject"]), ("grace@example.com", "Your recording: another time, please"))
        self.assertIn("the times that could have worked were booked by another guest since", gone.get_content())
        self.assertEqual(schedule.booking(c, "graceclash01")["state"], "declined")
        self.assertEqual(
            schedule.booking(c, "bobsameday01")["state"], "asked", "the same day, clear of the clock: the hosts' still"
        )
        self.assertIn(f"https://{SEE}/join/{b['id']}", m.get_body(preferencelist=("plain",)).get_content())
        att = list(m.iter_attachments())
        self.assertEqual(
            [(a.get_filename(), a.get_content_type()) for a in att], [("agentsee-recording.ics", "text/calendar")]
        )
        ics = att[0].get_payload(decode=True).decode()
        self.assertIn("DTSTART:" + backup.astimezone(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ"), ics)
        self.assertIn(f"UID:{b['id']}@agentsee.work", ics)
        self.assertGreaterEqual(linear.drain(c, env, log=lambda s: None), 2)
        self.assertIn("Booked:", fake.comments[-2][1])
        self.assertIn("Ada Lovelace's first backup, accepted by James and Abrar", fake.comments[-2][1])
        self.assertIn(
            "Declined: the times that could have worked were booked by another guest since", fake.comments[-1][1]
        )
        self.assertEqual(fake.issues["AGE-73"]["dueDate"], backup.strftime("%Y-%m-%d"))
        self.assertIn("booked", [fake.labels[x]["name"] for x in fake.issues["AGE-73"]["labelIds"]])
        body = req("GET", f"/guests/{gid}")[2]
        self.assertIn("<b>booked</b>", body)
        self.assertIn("James can</td>", body, "the table once settled: who could do each")
        self.assertNotIn('class="offers"', body)

        # ── the day has a recording: the guest's calendar says taken and a request for it is refused, clear of
        #    the clock or not; a tick on a time that clashes is refused and its tile struck through; the hosts'
        #    calendar wears the medals; Abrar can do none and the request is declined at once; a request from
        #    before 18 November 2026 still reads, James's yes as a tick on the time that was on offer ──
        self.assertIn(backup.date(), schedule.taken_days(c))
        cal = schedule.calendar_html(c)
        self.assertIn(f'<span class="day taken" title="taken: a recording that day">{backup.day}</span>', cal)
        self.assertIn('class="day week"', cal, "the rest of that week says ask us")
        with self.assertRaises(schedule.ScheduleError) as cm:
            schedule.ask(c, guests.guest(c, grace), "Europe/London", [clash.strftime("%Y-%m-%dT%H:%M")], "grace")
        self.assertIn("taken by a recording already", str(cm.exception))
        with self.assertRaises(schedule.ScheduleError) as cm:
            schedule.ask(c, guests.guest(c, grace), "Europe/London", [same.strftime("%Y-%m-%dT%H:%M")], "grace")
        self.assertIn("taken by a recording already", str(cm.exception), "a guest picking afresh, the hours clear")
        c.execute(
            "UPDATE booking SET state='asked', answers='{}', note=NULL WHERE id='graceclash01'"
        )  # unanswered again
        gb = schedule.booking(c, "graceclash01")
        with self.assertRaises(schedule.ScheduleError) as cm:
            schedule.answer(c, gb, "James", [0, 1], "jameshartt@example.com")
        self.assertIn("clashes with another recording since; untick it", str(cm.exception))
        os.environ["ENGINE_USER"] = "jameshartt@example.com"
        body = req("GET", f"/guests/{grace}")[2]
        struck = "clashes with another recording, at 10:00 with Ada Lovelace"
        self.assertIn(
            f'<label class="offer taken" title="{struck}"><input type="checkbox" name="pick0" value="1" disabled>',
            body,
        )
        self.assertIn(f'<span class="word">{struck}</span>', body)
        self.assertEqual(
            schedule.answer(c, gb, "James", [1], "jameshartt@example.com"), "You can do silver; waiting for Abrar"
        )
        st, h, body = req("GET", "/calendar")
        self.assertEqual(st, 200)
        self.assertIn(f'<a class="booked" href="/guests/{gid}">Ada Lovelace</a>', body)
        self.assertIn(f'<a class="asked" href="/guests/{grace}">🥇 Grace Hopper?</a>', body)
        self.assertIn(f'<a class="asked" href="/guests/{grace}">🥈 Grace Hopper?</a>', body)
        sent = len(FakeSMTP.sent)
        said = schedule.answer(
            c, schedule.booking(c, gb["id"]), "Abrar", [], "abrar@example.com", "away that  fortnight"
        )
        self.assertEqual(
            said, "Declined: Abrar could not make any of them (away that fortnight); Grace is asked to pick again"
        )
        self.assertEqual(schedule.booking(c, gb["id"])["state"], "declined")
        m = FakeSMTP.sent[-1]
        self.assertEqual(
            (len(FakeSMTP.sent), m["To"], m["Subject"]),
            (sent + 1, "grace@example.com", "Your recording: another time, please"),
        )
        self.assertIn("Abrar could not make any of them (away that fortnight)", m.get_content())
        self.assertIn("Declined: Abrar could not make any of them", drained()[1])
        # "Book it now, without Abrar": a host's ticks book at once when they say so, and only then.
        was = dict(schedule.booking(c, gb["id"]))
        c.execute("UPDATE booking SET state='asked', answers='{}', note=NULL WHERE id=?", (gb["id"],))
        self.assertIn(
            '<button type="submit" name="force" value="1">Book it now, without Abrar</button>',
            req("GET", f"/guests/{grace}")[2],
        )
        with unittest.mock.patch.object(schedule, "book") as booked:
            with self.assertRaises(schedule.ScheduleError):
                schedule.answer(c, schedule.booking(c, gb["id"]), "James", [], "jameshartt@example.com", force=True)
            said = schedule.answer(c, schedule.booking(c, gb["id"]), "James", [1], "jameshartt@example.com")
            self.assertEqual((said, booked.called), ("You can do silver; waiting for Abrar", False))
            said = schedule.answer(c, schedule.booking(c, gb["id"]), "James", [1], "jameshartt@example.com", force=True)
            self.assertIn("without waiting for Abrar", said)
            self.assertEqual(booked.call_args.args[4], 1)
        c.execute(
            "UPDATE booking SET state=?, answers=?, note=? WHERE id=?",
            (was["state"], was["answers"], was["note"], gb["id"]),
        )
        far = backup + dt.timedelta(days=21)
        c.execute(
            "INSERT INTO booking (id, guest, tz, choices, offered, answers, state, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (
                "graceold0001",
                grace,
                "Europe/London",
                json.dumps([(far - dt.timedelta(days=7)).isoformat(), far.isoformat()]),
                1,
                json.dumps({"James": {"yes": True, "at": ledger.now(), "note": ""}}),
                "asked",
                ledger.now(),
                ledger.now(),
            ),
        )
        gb = schedule.booking(c, "graceold0001")
        self.assertEqual(
            (schedule.picks_of(gb, "James"), schedule.waiting_for(gb), schedule.open_choices(gb)), ([1], ["Abrar"], [1])
        )
        with self.assertRaises(schedule.ScheduleError) as cm:
            schedule.answer(c, gb, "Abrar", [0], "abrar@example.com")
        self.assertIn("not one of Grace's times", str(cm.exception), "declined one at a time, before")
        said = schedule.answer(c, gb, "Abrar", [1], "abrar@example.com")
        self.assertTrue(said.startswith("Booked: "), said)
        self.assertIn("Grace's first backup", said)
        self.assertEqual(schedule.booking(c, "graceold0001")["state"], "booked")
        schedule.cancel(c, schedule.booking(c, "graceold0001"), "James", "jameshartt@example.com")
        self.assertEqual(schedule.booking(c, "graceold0001")["state"], "cancelled")
        self.assertIsNone(schedule.current(c, grace))

        # ── a second recording on a day (AGE-158): Bob's times are on Ada's day and clear of her two hours, so
        #    they are the hosts' to tick, each tile naming hers, and his own copy naming no one; both hosts tick
        #    both and his gold is booked; Grace's times, clear of Ada's, clash with Bob's now, and the office
        #    declines her; the hosts' calendar shows the two on the day ──
        rules = schedule.settings()
        bb = schedule.booking(c, "bobsameday01")
        self.assertFalse(schedule.hopeless(c, bb))
        named = "another recording that day, at 10:00 with Ada Lovelace"
        self.assertEqual(schedule._day_word(same, schedule.taken_days(c), set(), rules), ("day", named))
        own = schedule.choices_table(c, bb)
        self.assertIn("another recording that day", own)
        self.assertNotIn("Ada Lovelace", own, "the guest's own copy names no other guest")
        os.environ["ENGINE_USER"] = "jameshartt@example.com"
        body = req("GET", f"/guests/{bob}")[2]
        for i in (0, 1):
            self.assertIn(
                f'<label class="offer day" title="{named}"><input type="checkbox" name="pick{i}" value="1">', body
            )
        self.assertEqual(body.count(f'<span class="word">{named}</span>'), 2, "the tile names the other recording")
        st, h, body = req("POST", f"/guests/{bob}/accept", {"_t": web.CSRF, "pick0": "1", "pick1": "1"})
        self.assertIn("You+can+do+gold+and+silver%3B+waiting+for+Abrar", h["Location"])
        between = [backup.replace(hour=12, minute=30), backup.replace(hour=15, minute=30)]
        c.execute(
            "INSERT INTO booking (id, guest, tz, choices, offered, answers, state, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            (
                "graceclash02",
                grace,
                "Europe/London",
                json.dumps([t.isoformat() for t in between]),
                0,
                "{}",
                "asked",
                ledger.now(),
                ledger.now(),
            ),
        )
        self.assertFalse(schedule.hopeless(c, schedule.booking(c, "graceclash02")), "clear of Ada's; Bob's not booked")
        os.environ["ENGINE_USER"] = "abrar@example.com"
        sent = len(FakeSMTP.sent)
        st, h, body = req("POST", f"/guests/{bob}/accept", {"_t": web.CSRF, "pick0": "1", "pick1": "1"})
        self.assertIn("Booked%3A", h["Location"])
        self.assertIn("Bob%27s+first+choice%3B+Bob+has+the+confirmation", h["Location"])
        bb = schedule.booking(c, "bobsameday01")
        self.assertEqual((bb["state"], bb["offered"], dt.datetime.fromisoformat(bb["start_at"])), ("booked", 0, same))
        m, gone = FakeSMTP.sent[sent], FakeSMTP.sent[sent + 1]
        self.assertEqual(
            (len(FakeSMTP.sent), m["To"], m["Subject"]),
            (sent + 2, "bob@example.com", "Booked: your recording with AgentSee"),
            "the confirmation; then Grace, whose every time clashes by the clock now, asked to pick again",
        )
        self.assertEqual((gone["To"], gone["Subject"]), ("grace@example.com", "Your recording: another time, please"))
        self.assertIn("the times that could have worked were booked by another guest since", gone.get_content())
        self.assertEqual(schedule.booking(c, "graceclash02")["state"], "declined")
        self.assertIn("Declined: the times that could have worked", drained()[1])
        taken = schedule.taken_days(c)
        self.assertEqual([x["name"] for x in taken[backup.date()]], ["Ada Lovelace", "Bob Builder"])
        self.assertEqual(
            schedule._day_word(backup.replace(hour=16), taken, set(), rules),
            ("day", named + " and at 14:00 with Bob Builder"),
            "each recording that day named",
        )
        self.assertEqual(
            schedule._day_word(between[1], taken, set(), rules),
            ("taken", "clashes with another recording, at 14:00 with Bob Builder"),
        )
        self.assertIn(
            f'<a class="booked" href="/guests/{gid}">Ada Lovelace</a>'
            f'<a class="booked" href="/guests/{bob}">Bob Builder</a>',
            req("GET", "/calendar")[2],
            "two on a day, in the order they happen",
        )
        body = req("GET", f"/guests/{bob}")[2]
        self.assertIn("<b>booked</b>", body)
        self.assertIn(named, body, "the table once settled says so too")
        schedule.cancel(c, bb, "James", "jameshartt@example.com")
        self.assertEqual([x["name"] for x in schedule.taken_days(c)[backup.date()]], ["Ada Lovelace"])
        st, h, body = req("GET", "/time", host=SEE, cookies=ada)
        for s in (
            "Booked",
            f"/join/{b['id']}",
            "Add it to your calendar",
            "<h2>The recording</h2>",
            "The review follows",
        ):
            self.assertIn(s, body)
        body = req("GET", "/office", host=SEE, cookies=ada)[2]
        self.assertIn("Booked for", body)
        self.assertIn("Three of four done. The recording:", body)
        self.assertIn('<span class="muted">the recording</span>', req("GET", "/guests")[2])
        st, h, body = req("GET", "/time/recording.ics", host=SEE, cookies=ada)
        self.assertEqual((st, h["Content-Type"]), (200, "text/calendar; charset=utf-8"))
        self.assertIn(backup.strftime("%a %d %b, %H:%M"), req("GET", "/guests")[2])

        # ── a booking still to come can move: the guest asks again from the same page, inside the week too; the
        #    booking, its link and its calendar file stand until the hosts accept; kept as it is, nothing changed ──
        self.assertIn("<summary>Move it</summary>", req("GET", "/time", host=SEE, cookies=ada)[2])
        st, h, body = ask(when0=sydney(backup))
        self.assertEqual(st, 400)
        self.assertIn("that is the time you have", body)
        near = (dt.datetime.now(ledger.ZONE) + dt.timedelta(days=2)).replace(hour=10, minute=0, second=0, microsecond=0)
        self.assertEqual(ask(when0=sydney(near))[0], 303)
        self.assertEqual(FakeSMTP.sent[-1]["Subject"], "A time to move: Ada Lovelace")
        body = req("GET", "/time", host=SEE, cookies=ada)[2]
        self.assertIn("To move it: with James and Abrar now", body)
        self.assertIn("You are still booked for", body)
        self.assertIn("asked to move the booking for", req("GET", f"/guests/{gid}")[2])
        self.assertEqual(req("GET", "/time/recording.ics", host=SEE, cookies=ada)[0], 200, "still the booking")
        self.assertEqual(req("POST", "/time/withdraw", {}, SEE, ada)[0], 303)
        self.assertEqual(schedule.current(c, gid)["id"], b["id"])
        self.assertIn('action="/guests/' + gid + '/move"', req("GET", f"/guests/{gid}")[2])
        linear.drain(c, env, log=lambda s: None)

        # ── the join link: a page before the window, the studio inside it, a page after; nothing for a stranger id ──
        st, h, body = req("GET", f"/join/{b['id']}", host=SEE)
        self.assertEqual(st, 200)
        self.assertIn("Not yet", body)
        self.assertIn("opens the studio from an hour before", body)
        self.assertEqual(req("GET", "/join/not-a-booking-id", host=SEE)[0], 404)
        soon = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(minutes=30)).isoformat()
        c.execute("UPDATE booking SET start_at=? WHERE id=?", (soon, b["id"]))
        self.assertEqual(req("GET", f"/join/{b['id']}", host=SEE)[0], 503, "no studio link on this engine")
        self.assertIn("Studio link", req("GET", "/health")[2])
        self.assertIn("not set: the join link tells the guest so", req("GET", "/health")[2])
        os.environ["RIVERSIDE_GUEST_LINK"] = "https://riverside.fm/studio/agentsee?t=guest"
        body = req("GET", "/health")[2]
        self.assertIn("set: a booking's join link opens the studio", body)
        self.assertNotIn("riverside.fm", body, "the value itself is never shown")
        st, h, body = req("GET", f"/join/{b['id']}", host=SEE)
        self.assertEqual((st, h["Location"]), (303, "https://riverside.fm/studio/agentsee?t=guest"))
        ev = c.execute("SELECT detail FROM event WHERE what='booking:join' ORDER BY id DESC").fetchone()
        self.assertEqual(json.loads(ev["detail"])["state"], "studio")
        gone = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=4)).isoformat()
        c.execute("UPDATE booking SET start_at=? WHERE id=?", (gone, b["id"]))
        st, h, body = req("GET", f"/join/{b['id']}", host=SEE)
        self.assertEqual(st, 200)
        self.assertIn("has been", body)
        c.execute("UPDATE booking SET start_at=? WHERE id=?", (backup.isoformat(), b["id"]))

        # ── a host cancels: the guest told, the due date cleared, the form back; the link shows nothing ──
        sent = len(FakeSMTP.sent)
        st, h, body = req("POST", f"/guests/{gid}/cancel", {"_t": web.CSRF, "note": "Abrar is away"})
        self.assertIn("Cancelled%3B", h["Location"])
        self.assertEqual(schedule.booking(c, b["id"])["state"], "cancelled")
        self.assertIsNone(schedule.current(c, gid))
        self.assertNotIn(backup.date(), schedule.taken_days(c), "the day is free again")
        m = FakeSMTP.sent[-1]
        self.assertEqual(
            (len(FakeSMTP.sent), m["To"], m["Subject"]),
            (sent + 1, "ada@example.com", "Your recording: cancelled, another time please"),
        )
        self.assertIn("cancelled the booking", drained()[1])
        self.assertIsNone(fake.issues["AGE-73"]["dueDate"])
        st, h, body = req("GET", "/time", host=SEE, cookies=ada)
        for s in ("That recording was cancelled", "Abrar is away", 'name="when0"'):
            self.assertIn(s, body)
        self.assertIn("No booking here", req("GET", f"/join/{b['id']}", host=SEE)[2])

        # ── asked again with a backup: James gold, Abrar silver, nothing in common, declined; asked again and
        #    withdrawn by the guest; asked with no backup and declined by James at once ──
        self.assertEqual(ask(when1=sydney(backup))[0], 303)
        b2 = schedule.current(c, gid)
        os.environ["ENGINE_USER"] = "jameshartt@example.com"
        st, h, body = req("POST", f"/guests/{gid}/accept", {"_t": web.CSRF, "pick0": "1"})
        self.assertIn("You+can+do+gold%3B+waiting+for+Abrar", h["Location"])
        os.environ["ENGINE_USER"] = "abrar@example.com"
        sent = len(FakeSMTP.sent)
        st, h, body = req("POST", f"/guests/{gid}/accept", {"_t": web.CSRF, "pick1": "1"})
        self.assertIn("Declined%3A+none+of+them+suited+both+of+us+%28James+gold%3B+Abrar+silver%29", h["Location"])
        self.assertEqual(schedule.booking(c, b2["id"])["state"], "declined")
        m = FakeSMTP.sent[-1]
        self.assertEqual(
            (len(FakeSMTP.sent), m["To"], m["Subject"]),
            (sent + 1, "ada@example.com", "Your recording: another time, please"),
        )
        self.assertIn("none of them suited both of us (James gold; Abrar silver)", m.get_content())
        body = req("GET", f"/guests/{gid}")[2]
        self.assertIn("James can</td>", body)
        self.assertIn("Abrar can</td>", body)
        self.assertEqual(ask()[0], 303)
        b3 = schedule.current(c, gid)
        st, h, body = req("POST", "/time/withdraw", {}, SEE, ada)
        self.assertEqual((st, h["Location"]), (303, "/time"))
        self.assertEqual(schedule.booking(c, b3["id"])["state"], "withdrawn")
        self.assertIn("withdrew", drained()[1])
        self.assertEqual(ask()[0], 303)
        b4 = schedule.current(c, gid)
        os.environ["ENGINE_USER"] = "jameshartt@example.com"
        st, h, body = req("POST", f"/guests/{gid}/decline", {"_t": web.CSRF})
        self.assertIn("Declined%3A+James+could+not+make+any+of+them%3B+Ada+is+asked+to+pick+again", h["Location"])
        self.assertEqual(schedule.booking(c, b4["id"])["state"], "declined")
        self.assertEqual(FakeSMTP.sent[-1]["Subject"], "Your recording: another time, please")
        self.assertIn("None of those times worked", req("GET", "/time", host=SEE, cookies=ada)[2])
        self.assertIn("pick again", drained()[1])
        self.assertEqual(
            [x["state"] for x in json.loads(FakeR2.state["objects"][f"guests/{gid}/guest.json"]["body"])["bookings"]],
            ["cancelled", "withdrawn", "declined", "withdrawn", "declined"],  # the second, the move kept as it was
            "the archive copy carries the bookings",
        )
        srv.shutdown()

    def test_23b_move(self):
        """A booking moves, because a week changes (schedule.py). The guest's first request is held to the week's
        notice; once booked they ask again for any time still to come, and that request names the booking, which
        stands while the hosts answer and after a no; accepted, the old booking is moved and its link is off. A
        host moves a booking to a time they give, at once, outside the guest's hours if they like, but not onto
        another recording; the guest's pending request to move it is withdrawn. A booking a host cancels leaves
        the guest free of the week. A recording that has been does not move."""
        import schedule

        c = self.c()
        os.environ.update(self.menv)
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in self.menv])
        pace, mail.PACE = mail.PACE, 0
        self.addCleanup(setattr, mail, "PACE", pace)
        gid = guests.create(c, "Edsger Dijkstra", "edsger@example.com", None, "james@example.com")["id"]
        c.execute(
            "UPDATE guest SET signed_version=1, signed_at=?, claimed_at=? WHERE id=?", (ledger.now(),) * 2 + (gid,)
        )
        g = c.execute("SELECT * FROM guest WHERE id=?", (gid,)).fetchone()
        ada, tz = g["address"], "Europe/London"
        now = dt.datetime.now(ledger.ZONE)

        def tidy():  # nothing of this guest is left for the tests after
            c.execute("DELETE FROM booking WHERE guest=? OR id='another'", (gid,))
            c.execute("DELETE FROM guest WHERE id=?", (gid,))

        self.addCleanup(tidy)

        def at(days, hour=10):
            return (now + dt.timedelta(days=days)).replace(hour=hour, minute=0, second=0, microsecond=0)

        def iso(t):
            return t.strftime("%Y-%m-%dT%H:%M")

        def ask(*times):
            return schedule.ask(c, g, tz, [iso(t) for t in times], ada)

        def both(b):
            schedule.answer(c, b, "James", [0], "james@example.com")
            return schedule.answer(c, schedule.booking(c, b["id"]), "Abrar", [0], "abrar@example.com")

        def letter(subject):
            m = next(m for m in reversed(FakeSMTP.sent) if m["Subject"] == subject)
            return (m.get_body(("plain",)) or m).get_content()

        # a first request is held to the week; booked, the guest is not
        self.assertFalse(schedule.waived(c, gid))
        with self.assertRaisesRegex(schedule.ScheduleError, "at least 7 days"):
            ask(at(2))
        b = ask(at(10))
        self.assertIsNone(b["moves"])
        both(b)
        first = schedule.booked(c, gid)
        self.assertEqual((first["id"], first["state"]), (b["id"], "booked"))
        self.assertTrue(schedule.waived(c, gid))
        self.assertIn("move it at", letter("Booked: your recording with AgentSee"))
        page = schedule.time_body(c, g)
        self.assertIn("<summary>Move it</summary>", page)
        self.assertIn(f'data-day="{now.date().isoformat()}"', page, "today can be asked for")

        # the guest asks to move it: two days out, and later on the day they already have; the booking stands
        with self.assertRaisesRegex(schedule.ScheduleError, "that is the time you have"):
            ask(at(10))
        with self.assertRaisesRegex(schedule.ScheduleError, "a time still to come"):
            ask(at(-1))
        mv = ask(at(2), at(10, 14))
        self.assertEqual(mv["moves"], first["id"])
        self.assertEqual((schedule.booked(c, gid)["id"], schedule.current(c, gid)["id"]), (first["id"], mv["id"]))
        self.assertIn("has to move the recording on", letter("A time to move: Edsger Dijkstra"))
        self.assertIn("The booking stands until then.", letter("A time to move: Edsger Dijkstra"))
        page = schedule.time_body(c, g)
        self.assertIn("You are still booked for", page)
        self.assertIn("Keep the booking as it is", page)
        self.assertIn("asked to move it", schedule.summary(c, gid))
        self.assertNotIn("disabled", schedule.offer_tiles(c, mv, "James"), "its own day is not another recording")

        # a no leaves it where it was, and so does a host's cancel of the request
        said = schedule.answer(c, mv, "James", [], "james@example.com", note="away")
        self.assertRegex(said, r"^Declined: James could not make any of them \(away\); Edsger's booking for .* stands$")
        self.assertEqual(schedule.current(c, gid)["id"], first["id"])
        self.assertIn("Your recording stays where\nit was", letter("Your recording: it stays where it was"))
        mv = ask(at(3))
        self.assertIn("booking for", schedule.cancel(c, mv, "Abrar", "abrar@example.com"))
        self.assertEqual(schedule.booking(c, mv["id"])["state"], "declined")
        self.assertEqual(schedule.current(c, gid)["id"], first["id"])
        mv = ask(at(3))
        schedule.withdraw(c, mv, g, ada)
        self.assertEqual(schedule.current(c, gid)["id"], first["id"])

        # accepted: the new time is the booking, the old one is moved and its link opens nothing
        mv = ask(at(2))
        self.assertIn("Booked:", both(mv))
        self.assertEqual(schedule.booking(c, first["id"])["state"], "moved")
        new = schedule.booked(c, gid)
        self.assertEqual((new["id"], dt.datetime.fromisoformat(new["start_at"])), (mv["id"], at(2)))
        self.assertIn("This replaces the recording on", letter("Moved: your recording with AgentSee"))
        self.assertEqual(schedule.join(c, schedule.booking(c, first["id"]), "ip", "ua")[0], "off")
        self.assertNotIn(at(10).date(), schedule.taken_days(c), "the old day is free again")

        # a host moves it, at once: any time still to come, the guest's request to move it withdrawn
        with self.assertRaisesRegex(schedule.ScheduleError, "A time still to come"):
            schedule.move(c, new, "James", "james@example.com", iso(at(-1)))
        with self.assertRaisesRegex(schedule.ScheduleError, "That is the time it has"):
            schedule.move(c, new, "James", "james@example.com", iso(at(2)))
        with self.assertRaisesRegex(schedule.ScheduleError, "hosts are James and Abrar"):
            schedule.move(c, new, "Mallory", "mallory@example.com", iso(at(6)))
        with self.assertRaisesRegex(schedule.ScheduleError, "A day and a time"):
            schedule.move(c, new, "James", "james@example.com", "")
        pending = ask(at(4))
        said = schedule.move(c, new, "Abrar", "abrar@example.com", iso(at(1, 19)), "school  run")
        self.assertRegex(said, r"^Moved to .*; Edsger has the new time$")
        new = schedule.booking(c, new["id"])
        self.assertEqual((new["state"], dt.datetime.fromisoformat(new["start_at"])), ("booked", at(1, 19)))
        self.assertEqual(schedule.choices_of(new), [at(1, 19)])
        self.assertEqual(schedule.can_do(new, 0), ["Abrar"])
        self.assertEqual(schedule.booking(c, pending["id"])["state"], "withdrawn")
        self.assertEqual(schedule.current(c, gid)["id"], new["id"])
        text = letter("Moved: your recording with AgentSee")
        self.assertIn("Abrar has had to move your recording (school run). It is now", text)
        self.assertIn(schedule.join_url(new), text)
        ev = c.execute("SELECT detail FROM event WHERE what='booking:moved' ORDER BY id DESC LIMIT 1").fetchone()
        self.assertEqual(json.loads(ev["detail"])["by"], "Abrar")

        # but not onto another guest's recording
        other = c.execute("SELECT id FROM guest WHERE id != ? LIMIT 1", (gid,)).fetchone()["id"]
        t = at(5).astimezone(dt.timezone.utc).isoformat()
        c.execute(
            "INSERT INTO booking (id, guest, tz, choices, offered, answers, state, start_at, created_at, updated_at) "
            "VALUES ('another', ?, ?, ?, 0, '{}', 'booked', ?, ?, ?)",
            (other, tz, json.dumps([t]), t, ledger.now(), ledger.now()),
        )
        with self.assertRaisesRegex(schedule.ScheduleError, "That clashes with .* recording at 10:00 that day"):
            schedule.move(c, new, "James", "james@example.com", iso(at(5, 11)))
        schedule.move(c, new, "James", "james@example.com", iso(at(5, 13)))  # the same day, clear of its hours
        new = schedule.booking(c, new["id"])

        # a host cancels: the guest picks again, and is not held to the week
        schedule.cancel(c, new, "James", "james@example.com", "ill")
        text = letter("Your recording: cancelled, another time please")
        self.assertIn("the week's notice was for the\nfirst request", text)
        self.assertNotIn("with a week's notice or more", text)
        self.assertIn("The week&#8217;s notice was for your first request", schedule.time_body(c, g))
        again = ask(at(3))
        self.assertIsNone(again["moves"])
        said = schedule.answer(c, again, "James", [], "james@example.com")
        self.assertIn("is asked to pick again", said)
        self.assertNotIn("week's notice or more", letter("Your recording: another time, please"))

        # a recording that has been does not move, by the guest or by a host
        again = ask(at(3))
        both(again)
        c.execute(
            "UPDATE booking SET start_at=? WHERE id=?",
            ((dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=5)).isoformat(), again["id"]),
        )
        again = schedule.booking(c, again["id"])
        self.assertFalse(schedule.upcoming(again))
        self.assertNotIn("<summary>Move it</summary>", schedule.time_body(c, g))
        with self.assertRaisesRegex(schedule.ScheduleError, "That recording has been"):
            ask(at(6))
        with self.assertRaisesRegex(schedule.ScheduleError, "Only a booking still to come is moved"):
            schedule.move(c, again, "James", "james@example.com", iso(at(6)))

        # the issue is told in the same words
        with (
            unittest.mock.patch.object(linear, "comment", lambda env, issue, text: {"url": text}),
            unittest.mock.patch.object(linear, "due", lambda env, issue, date: None),
            unittest.mock.patch.object(linear, "label_softly", lambda env, issue, label: None),
        ):
            a = {"issue": "AGE-1", "name": "Ada Lovelace", "page": "P", "why": "W"}
            said = schedule.job_asked({}, {**a, "first": "F", "moving": "M"})["comment"]
            self.assertIn("to move the recording on M to F", said)
            self.assertEqual(
                schedule.job_declined({}, {**a, "stands": "M"})["comment"], "Declined: W; the booking for M stands."
            )
            booked = {**a, "time": "T", "date": "2026-12-09", "hosts": ["Abrar"], "join": "J", "moved": "M"}
            said = schedule.job_booked({}, {**booked, "by": "Abrar", "note": "school run"})["comment"]
            self.assertTrue(said.startswith("Moved from M by Abrar (school run). Booked: T, accepted by Abrar."), said)
            del booked["moved"]
            said = schedule.job_booked({}, {**booked, "by": "Abrar", "note": "agreed by text"})["comment"]
            self.assertTrue(said.startswith("Booked: T, set by Abrar (agreed by text)."), said)

    def test_23c_set(self):
        """A host sets a guest's time themselves (schedule.place), for a date agreed outside the office: only
        once the run-sheet is drafted, at any time still to come that no other recording clashes with, the
        week's notice and the guest's hours aside. The guest gets the time, the link and the way to move it; a
        request of theirs still unanswered is withdrawn. A booking still to come is moved, not set again."""
        import schedule

        c = self.c()
        os.environ.update(self.menv)
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in self.menv])
        pace, mail.PACE = mail.PACE, 0
        self.addCleanup(setattr, mail, "PACE", pace)
        gid = guests.create(c, "Barbara Liskov", "barbara@example.com", None, "james@example.com")["id"]
        c.execute(
            "UPDATE guest SET signed_version=1, signed_at=?, claimed_at=? WHERE id=?", (ledger.now(),) * 2 + (gid,)
        )

        def tidy():  # nothing of this guest is left for the tests after
            c.execute("DELETE FROM booking WHERE guest=?", (gid,))
            c.execute("DELETE FROM guest WHERE id=?", (gid,))

        self.addCleanup(tidy)

        def g():
            return c.execute("SELECT * FROM guest WHERE id=?", (gid,)).fetchone()

        now = dt.datetime.now(ledger.ZONE)

        def at(days, hour=10):
            return (now + dt.timedelta(days=days)).replace(hour=hour, minute=0, second=0, microsecond=0)

        def iso(t):
            return t.strftime("%Y-%m-%dT%H:%M")

        def letter(subject):
            m = next(m for m in reversed(FakeSMTP.sent) if m["Subject"] == subject)
            return (m.get_body(("plain",)) or m).get_content()

        # no draft, no time: the page says why, and the action refuses
        self.assertFalse(schedule.settable(c, g()))
        page = schedule.host_section(c, g(), "t", "James")
        self.assertNotIn(f"/guests/{gid}/set", page)
        self.assertIn("once the run-sheet is drafted", page)
        with self.assertRaisesRegex(ValueError, "there is no draft yet"):
            guests.act(c, g(), "set", "james@example.com", {"when": iso(at(2))})

        c.execute("UPDATE guest SET brief='# Run-sheet draft', brief_at=? WHERE id=?", (ledger.now(), gid))
        self.assertTrue(schedule.settable(c, g()))
        self.assertIn(f'action="/guests/{gid}/set"', schedule.host_section(c, g(), "t", "James"))
        self.assertNotIn(f"/guests/{gid}/set", schedule.host_section(c, g(), "t", "someone else"))
        with self.assertRaisesRegex(schedule.ScheduleError, "hosts are"):
            schedule.place(c, g(), "Mallory", "mallory@example.com", iso(at(2)))
        with self.assertRaisesRegex(schedule.ScheduleError, "A time still to come"):
            schedule.place(c, g(), "James", "james@example.com", iso(at(-1)))

        # the guest's own request, unanswered, gives way to the time a host sets: two days off, at seven
        asked = schedule.ask(c, g(), "Europe/London", [iso(at(12))], "barbara@example.com")
        self.assertIn(f'action="/guests/{gid}/set"', schedule.host_section(c, g(), "t", "James"))
        t = at(2, hour=19)
        msg = guests.act(c, g(), "set", "james@example.com", {"when": iso(t), "note": "as  agreed on the phone"})
        self.assertRegex(msg, r"^Booked for .*; Barbara has the time and the link$")
        self.assertEqual(schedule.booking(c, asked["id"])["state"], "withdrawn")
        b = schedule.booked(c, gid)
        self.assertEqual(dt.datetime.fromisoformat(b["start_at"]), t)
        self.assertEqual((b["state"], b["note"], b["moves"]), ("booked", "as agreed on the phone", None))
        self.assertEqual(schedule.can_do(b, 0), ["James"])
        text = letter("Booked: your recording with AgentSee")
        self.assertIn("James has booked your recording with James and Abrar (as agreed on the phone).", text)
        self.assertIn(schedule.join_url(b), text)
        self.assertIn("move it at", text)
        self.assertIn("<summary>Move it</summary>", schedule.time_body(c, g()))

        # booked, it is moved and not set again; and it holds its hours against another guest's time
        page = schedule.host_section(c, g(), "t", "James")
        self.assertNotIn(f"/guests/{gid}/set", page)
        self.assertIn(f'action="/guests/{gid}/move"', page)
        with self.assertRaisesRegex(schedule.ScheduleError, "move that one"):
            schedule.place(c, g(), "Abrar", "abrar@example.com", iso(at(3)))
        other = guests.create(c, "Grace Hopper", "grace@example.com", None, "james@example.com")["id"]
        self.addCleanup(c.execute, "DELETE FROM guest WHERE id=?", (other,))
        self.addCleanup(c.execute, "DELETE FROM booking WHERE guest=?", (other,))
        c.execute("UPDATE guest SET brief='# Run-sheet draft' WHERE id=?", (other,))
        o = c.execute("SELECT * FROM guest WHERE id=?", (other,)).fetchone()
        with self.assertRaisesRegex(schedule.ScheduleError, "clashes with Barbara Liskov's recording at 19:00"):
            schedule.place(c, o, "Abrar", "abrar@example.com", iso(at(2, hour=20)))

        # a recording that has been leaves the host free to set another
        past = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=5)).isoformat()
        c.execute("UPDATE booking SET start_at=? WHERE id=?", (past, b["id"]))
        self.assertTrue(schedule.settable(c, g()))
        schedule.place(c, g(), "Abrar", "abrar@example.com", iso(at(5)))
        self.assertEqual(len(schedule.bookings(c, gid)), 3)

    def test_23d_recorded_without_a_draft(self):
        """A guest who recorded from a conversation that never saved a run-sheet (progress.steps): until the
        recording the idea is theirs to finish; once the booked time has passed it is done, nothing sends them
        back to it, and with the round approved they are all done and no reminder is due."""
        import progress
        import remind
        import schedule

        c = self.c()
        gid = guests.create(c, "Alan Kay", "alan@example.com", None, "james@example.com")["id"]
        at = ledger.now()
        c.execute("UPDATE guest SET signed_version=1, signed_at=?, claimed_at=? WHERE id=?", (at, at, gid))

        def tidy():
            for t in ("approval", "episode_review", "booking"):
                c.execute(f"DELETE FROM {t} WHERE guest=?", (gid,))
            c.execute("DELETE FROM guest WHERE id=?", (gid,))

        self.addCleanup(tidy)

        def w():
            return progress.where(c, c.execute("SELECT * FROM guest WHERE id=?", (gid,)).fetchone())

        def book(start):
            c.execute("DELETE FROM booking WHERE guest=?", (gid,))
            c.execute(
                "INSERT INTO booking (id, guest, tz, choices, offered, answers, state, start_at, created_at, updated_at) "
                "VALUES ('kay', ?, 'Europe/London', ?, 0, '{}', 'booked', ?, ?, ?)",
                (gid, json.dumps([start.isoformat()]), start.isoformat(), at, at),
            )

        now = dt.datetime.now(dt.timezone.utc)
        book(now + dt.timedelta(days=3))  # booked, not yet recorded: the idea is still theirs
        self.assertEqual((w()["next"]["key"], w()["by"]["idea"]["state"]), ("idea", "current"))

        book(now - dt.timedelta(days=1))  # the time has passed: the idea is settled, the review is awaited
        got = w()
        self.assertEqual(
            (got["by"]["idea"]["state"], got["by"]["idea"]["line"]), ("done", "Settled before the recording")
        )
        self.assertIsNone(got["next"])
        self.assertIsNone(remind.stage(c, c.execute("SELECT * FROM guest WHERE id=?", (gid,)).fetchone()))

        c.execute(  # the round arrives and is approved: all four
            "INSERT INTO episode_review (guest, slug, round, record, seen_at, fetched_at) VALUES (?, 'kay', 1, '{}', ?, ?)",
            (gid, at, at),
        )
        self.assertEqual(w()["next"]["key"], "review")
        c.execute(
            "INSERT INTO approval (guest, slug, round, vetoed, name, address, png, at, sha256) "
            "VALUES (?, 'kay', 1, '[]', 'Alan Kay', 'alan@example.com', x'00', ?, 'x')",
            (gid, at),
        )
        got = w()
        self.assertEqual((got["done"], got["next"]), (4, None))
        self.assertEqual(progress.rest(got)[0], "All done")
        self.assertFalse(schedule.settable(c, c.execute("SELECT * FROM guest WHERE id=?", (gid,)).fetchone()))

    def test_24_deploy(self):
        """What Health says about the commit running and the last deploy (deploy.py),
        and the gate GitHub's key opens on the box (home/deploy-gate.sh): three
        checked words through to deploy.sh as root, anything else refused."""
        home = ledger.ROOT / "engine" / "home"
        root = pathlib.Path(self.tmp.name) / "deploy"
        sha = "0123456789abcdef" * 2 + "01234567"

        # ── head(): a branch, a packed ref, a worktree, a detached HEAD; None without a .git ──
        plain = root / "plain"
        (plain / ".git" / "refs" / "heads").mkdir(parents=True)
        (plain / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
        (plain / ".git" / "refs" / "heads" / "main").write_text(sha + "\n")
        self.assertEqual(deploy.head(plain), sha)
        (plain / ".git" / "refs" / "heads" / "main").unlink()
        (plain / ".git" / "packed-refs").write_text(
            f"# pack-refs with: peeled fully-peeled sorted\n{sha[::-1]} refs/heads/other\n{sha} refs/heads/main\n"
        )
        self.assertEqual(deploy.head(plain), sha, "a packed ref")
        wt = root / "wt"
        wt.mkdir()
        gitdir = plain / ".git" / "worktrees" / "wt"
        gitdir.mkdir(parents=True)
        (wt / ".git").write_text(f"gitdir: {gitdir}\n")
        (gitdir / "commondir").write_text("../..\n")
        (gitdir / "HEAD").write_text("ref: refs/heads/main\n")
        self.assertEqual(deploy.head(wt), sha, "a worktree's refs are in the main .git")
        (gitdir / "HEAD").write_text(sha[::-1] + "\n")
        self.assertEqual(deploy.head(wt), sha[::-1], "detached")
        self.assertIsNone(deploy.head(root / "nowhere"))
        self.assertRegex(deploy.RUNNING or "", r"^[0-9a-f]{40}$", "this checkout's own commit, once, at import")
        got = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, cwd=ledger.ROOT)
        self.assertEqual(deploy.RUNNING, got.stdout.strip())

        # ── Health: the commit running; the record deploy.sh writes, or its absence ──
        web.STATE["ledger"] = str(self.db)
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), web.App)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        def health():
            with urllib.request.urlopen(base + "/health", timeout=10) as r:
                return r.read().decode()

        rec = ledger.data_dir() / deploy.RECORD
        self.addCleanup(lambda: rec.unlink(missing_ok=True))
        body = health()
        self.assertIn("Running", body)
        self.assertIn(deploy.RUNNING[:7], body)
        self.assertIn("Last deploy", body)
        self.assertIn("no record", body)
        run = "https://github.com/agentsee-work/agentsee.work/actions/runs/41"
        record = {
            "at": "2026-11-03T17:20:00+00:00",
            "sha": sha,
            "subject": "feat(engine): deploys itself",
            "by": "jameshartt",
            "run": run,
            "action": "restart",
            "outcome": "ok",
            "detail": "up on 0123456 within 60s",
        }
        rec.write_text(json.dumps(record))
        body = health()
        self.assertIn("Tue 03 Nov 2026, 17:20", body)
        self.assertIn('<span class="mono">0123456</span> feat(engine): deploys itself; restart, by jameshartt', body)
        self.assertIn("ok: up on 0123456 within 60s", body)
        self.assertIn(f'<a href="{run}" rel="noopener" target="_blank">the run</a>', body)
        self.assertNotIn('class="error">ok', body)
        record.update(outcome="rolled back", detail="the engine did not come up on 0123456; back on 76543210")
        rec.write_text(json.dumps(record))
        self.assertIn('<span class="error">rolled back: the engine did not come up on 0123456', health())
        rec.write_text("{not json")
        self.assertIn("no record", health(), "a half-written record is no record")
        srv.shutdown()

        # ── the gate: sshd runs it with the client's words in SSH_ORIGINAL_COMMAND ──
        self.assertTrue(os.access(home / "deploy-gate.sh", os.X_OK) and os.access(home / "deploy.sh", os.X_OK))
        for script in ("deploy.sh", "deploy-gate.sh"):
            self.assertEqual(subprocess.run(["bash", "-n", str(home / script)]).returncode, 0, script)
        fake = root / "bin"
        fake.mkdir()
        (fake / "sudo").write_text('#!/bin/sh\necho "sudo $*"\n')
        (fake / "sudo").chmod(0o755)

        def gate(command):
            env = {**os.environ, "PATH": f"{fake}:{os.environ.get('PATH', '')}", "SSH_ORIGINAL_COMMAND": command}
            return subprocess.run([str(home / "deploy-gate.sh")], env=env, capture_output=True, text=True)

        r = gate(f"{sha} jameshartt {run}")
        self.assertEqual(
            (r.returncode, r.stdout.strip()),
            (0, f"sudo -n /opt/agentsee/repo/engine/home/deploy.sh {sha} jameshartt {run}"),
            r.stderr,
        )
        self.assertEqual(gate(f"{sha} github-actions[bot] {run}").returncode, 0, "a bot's login")
        for bad in (
            "",
            sha,
            f"{sha} jameshartt",
            f"{sha[:7]} jameshartt {run}",
            f"{sha.upper()} jameshartt {run}",
            f"{sha} jameshartt https://github.com/someone-else/agentsee.work/actions/runs/41",
            f"{sha} jameshartt {run} extra",
            f"{sha} jameshartt {run};id",
            f"{sha} jameshartt {run}/../41",
            f"{sha} 'a b' {run}",
        ):
            r = gate(bad)
            self.assertEqual((r.returncode, r.stdout), (2, ""), bad)
            self.assertIn("refused", r.stderr, bad)

        # ── the wiring the runbook relies on ──
        self.assertIn("/opt/agentsee/repo/engine/home/deploy.sh", (home / "sudoers-deploy").read_text())
        # One pin, and the box's RSA key: not an elliptic-curve one (AGE-163).
        pins = [ln.split() for ln in (home / "known_hosts").read_text().splitlines() if ln and not ln.startswith("#")]
        self.assertEqual([p[:2] for p in pins], [["mail.agentsee.work", "ssh-rsa"]])
        flow = (ledger.ROOT / ".github" / "workflows" / "check.yml").read_text()
        self.assertIn("needs: [engine, ruff]", flow)
        self.assertIn("UserKnownHostsFile=engine/home/known_hosts", flow)
        self.assertIn("deploy@mail.agentsee.work", flow)
        compose = (home / "docker-compose.yml").read_text()
        self.assertIn("healthcheck:", compose)
        self.assertIn("8877/health", compose)

    def test_25_review(self):
        """The review: the round's record from the archive into the ledger and
        the office's step; the page with the player and the clips through
        signed links, the archive named in the policy; a note with its moment,
        mirrored as the pipeline reads it; the notes sent, by mail and on the
        issue; the approval with a clip vetoed, its signature and record, the
        copies, the mail, the issue labelled; a second approval refused; a new
        round asking again; the hosts' page."""
        import idea
        import review

        SEE = guests.HOST
        os.environ.update(self.menv, ENGINE_SESSION_KEY="a-key-for-the-tests", ANTHROPIC_API_KEY="sk-test")
        self.addCleanup(
            lambda: [
                os.environ.pop(k, None) for k in (*self.menv, "ENGINE_SESSION_KEY", "ENGINE_USER", "ANTHROPIC_API_KEY")
            ]
        )
        ai = FakeAnthropic()
        idea.open_stream = ai
        client = archive.Client(self.r2env)
        patch = unittest.mock.patch.object(archive, "Client", lambda env=None: client)
        patch.start()
        self.addCleanup(patch.stop)
        c = self.c()
        objs = FakeR2.state["objects"]
        fake = FakeLinear()
        fake.issues.update(self.linear_made)
        linear.post = fake
        linear.vault = FakeVault("lr1", item="Linear podcast token")
        linear._token.update(access=None, until=0.0, unsaved=None)
        env = {"LINEAR_CLIENT_ID": "lcid", "LINEAR_CLIENT_SECRET": "lcs", "LINEAR_REFRESH_TOKEN": "lr1"}
        gid = c.execute("SELECT id FROM guest WHERE name='Ada Lovelace'").fetchone()[0]
        self.assertEqual(guests.guest(c, gid)["signed_version"], 1, "Ada signed the release in test 21")

        web.STATE["ledger"] = str(self.db)
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), web.App)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        def req(method, path, data=None, host=None, cookies=None, headers=None):
            hdr = dict(headers or {})
            if host:
                hdr["Host"] = host
            if cookies:
                hdr["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
            body = urllib.parse.urlencode(data).encode() if data is not None else None
            r = urllib.request.Request(base + path, data=body, method=method, headers=hdr)
            opener = urllib.request.build_opener(NoRedirect)
            try:
                with opener.open(r, timeout=10) as resp:
                    return resp.status, resp.headers, resp.read().decode(errors="replace")
            except urllib.error.HTTPError as e:
                with e:
                    return e.code, e.headers, e.read().decode(errors="replace")

        def jar(h):
            return {sc.partition("=")[0]: sc.partition("=")[2].split(";")[0] for sc in h.get_all("Set-Cookie") or []}

        c.execute("DELETE FROM code WHERE address='ada@example.com'")
        st, h, body = req("POST", "/enter", {"address": "ada@example.com"}, SEE)
        self.assertEqual(st, 200)
        cid, bind = re.search(r'name="id" value="([^"]+)"', body).group(1), jar(h)["see_code"]
        code = re.search(r"\n    (\d{6})\n", FakeSMTP.sent[-1].get_content()).group(1)
        st, h, body = req("POST", "/code", {"id": cid, "code": code}, SEE, {"see_code": bind})
        self.assertEqual(st, 303)
        ada = {"see_session": jar(h)["see_session"]}

        # ── nothing yet: the page says so, the office says so, the step waits ──
        st, h, body = req("GET", "/review", host=SEE, cookies=ada)
        self.assertEqual(st, 200)
        self.assertIn("Nothing to watch yet", body)
        self.assertIn("After the recording.", req("GET", "/office", host=SEE, cookies=ada)[2])
        self.assertEqual(req("GET", "/review", host=SEE)[0], 303, "nothing without a session")
        self.assertEqual(review.of_guest(c, gid), [])
        self.assertIsNone(review.the_one(c, gid))

        # ── the pipeline's records in the archive: the round and its release ──
        clips = [
            {"index": 1, "slug": "the-first-one", "title": "The first one", "file": "clips/01-the-first-one.mp4"},
            {"index": 2, "slug": "the-second", "title": "The second", "file": "clips/02-the-second.mp4"},
        ]
        files = {
            k: hashlib.sha256(k.encode()).hexdigest()
            for k in (
                "episode.mp4",
                "episode.mp3",
                "thumbnail.png",
                "release.json",
                "captions.srt",
                "clips/01-the-first-one.mp4",
                "clips/01-the-first-one.png",
                "clips/02-the-second.mp4",
            )
        }
        rel = {
            "episode": {
                "title": "Ada, on engines",
                "number": None,
                "summary": "Ada on what the engine is for.",
                "afterword": "Ada wanted to add one thing & forgot.",
            },
            "clips": clips,
            "files": {},
        }
        doc = {
            "slug": "ada-engines",
            "round": 1,
            "at": "2026-11-05T10:00:00",
            "number": None,
            "title": "Ada, on engines",
            "guests": [gid],
            "edit": {"edl.json": "e" * 64},
            "files": files,
            "changed": [],
        }

        def put(key, body):
            objs[key] = {"body": json.dumps(body).encode(), "type": "application/json", "meta": {}}

        # Where the round's record sat before a review was an episode's (AGE-166), and where one from then
        # still is: this guest's is read from there throughout, as a round put up before the change is.
        put(f"guests/{gid}/review.json", doc)
        put("episodes/ada-engines/review/release.json", rel)
        put(
            "episodes/ada-engines/review/transcript.json",
            {
                "version": 1,
                "segments": [
                    {
                        "speaker": "James Hartt",
                        "startTime": 740.0,
                        "endTime": 748.0,
                        "body": "So tell us about the loom.",
                    },
                    {
                        "speaker": "Ada Lovelace",
                        "startTime": 748.5,
                        "endTime": 760.0,
                        "body": "It was my grandmother's loom, and it still works. The cards are the thing.",
                    },
                    {
                        "speaker": "James Hartt",
                        "startTime": 2000.0,
                        "endTime": 2004.0,
                        "body": "And that is the ending.",
                    },
                ],
            },
        )
        body = req("GET", "/office", host=SEE, cookies=ada)[2]
        self.assertIn("Round 1 is ready: the episode and the clips, to watch, note and approve", body)
        self.assertIn('<a class="button signal" href="/review">Watch, note, approve</a>', body)
        self.assertIn('Three of four done. Next: <a href="/review">watch the episode and approve it</a>.', body)
        row = review.current(c, gid, "ada-engines")
        self.assertEqual(
            (row["slug"], row["round"], json.loads(row["release"])["clips"][1]["title"]),
            ("ada-engines", 1, "The second"),
        )
        self.assertEqual([r["slug"] for r in review.of_guest(c, gid)], ["ada-engines"])
        self.assertEqual([r["guest"] for r in review.of_episode(c, "ada-engines")], [gid])
        self.assertEqual(review.the_one(c, gid)["slug"], "ada-engines", "the only one, when none is named")
        self.assertIsNone(review.the_one(c, gid, "another"), "not one that is not theirs")
        self.assertEqual(review.address(c, gid, "ada-engines"), "/review", "one review keeps the address it had")
        ev = c.execute(
            "SELECT detail FROM event WHERE what='review:round' AND guest=? ORDER BY id DESC", (gid,)
        ).fetchone()
        self.assertEqual(json.loads(ev["detail"])["round"], 1)

        # ── the worker's look: the round is announced once, to the guest, the hosts and the issue ──
        n = len(FakeSMTP.sent)
        found = guests.rounds(c)
        self.assertEqual((found["rounds"], found["told"], found.get("error")), (1, ["Ada Lovelace"], None))
        to_guest, to_hosts = FakeSMTP.sent[n], FakeSMTP.sent[n + 1]
        self.assertEqual(
            (to_guest["To"], to_guest["Subject"]), ("ada@example.com", "Your AgentSee episode is ready to watch")
        )
        self.assertIn('"Ada, on engines"', to_guest.get_content().replace("\n", " "))
        self.assertIn(f"\n    https://{SEE}/review\n", to_guest.get_content())
        self.assertEqual(to_hosts["Subject"], "Round 1 of Ada, on engines is up for review (Ada Lovelace)")
        self.assertIn(f"/guests/{gid}/review", to_hosts.get_content())
        job = c.execute("SELECT * FROM linear_job WHERE guest=? ORDER BY id DESC", (gid,)).fetchone()
        self.assertEqual((job["kind"], json.loads(job["args"])["mailed"]), ("round", True))
        self.assertEqual(linear.drain(c, env, log=lambda s: None), 1)
        said = fake.comments[-1][1]
        self.assertIn('Review round 1 of "Ada, on engines" (ada-engines) is in the archive', said)
        self.assertIn("Ada Lovelace was written to at ada@example.com.", said)
        self.assertEqual(guests.rounds(c)["told"], [], "said once")
        self.assertEqual(len(FakeSMTP.sent), n + 2)
        self.assertIn("1 round waiting on approvals", review.health(c))

        # ── the page: the player and the clips through signed links, the archive in the policy ──
        st, h, body = req("GET", "/review", host=SEE, cookies=ada)
        self.assertEqual(st, 200)
        endpoint = self.r2env["R2_ENDPOINT"].rstrip("/")
        signed = f"{endpoint}/archive-test/episodes/ada-engines/review/"
        for s in (
            "Ada, on engines",
            "Round 1, from",
            '<video class="episode" data-episode controls playsinline',
            f'src="{signed}episode.mp4?X-Amz-Algorithm=AWS4-HMAC-SHA256&amp;X-Amz-Credential=AKID%2F',
            f'poster="{signed}thumbnail.png?X-Amz-Algorithm',
            "X-Amz-Expires=3600&amp;X-Amz-SignedHeaders=host&amp;X-Amz-Signature=",
            f'<a href="{signed}episode.mp3?X-Amz-Algorithm',
            "Download the video",
            "What goes out with it",
            "<p>Ada on what the engine is for.</p><p>Ada wanted to add one thing &amp; forgot.</p>",
            "say so in a note below",
            "2 for the socials",
            "1. The first one",
            f'poster="{signed}clips/01-the-first-one.png?',
            f'src="{signed}clips/02-the-second.mp4?',
            'name="use-1" value="yes" checked',
            'name="use-2" value="yes" checked',
            "No notes yet on this round",
            'name="at" class="at"',
            '<input type="hidden" name="round" value="1">',
            "<canvas",
            "/review.js",
            "/sign.js",
        ):
            self.assertIn(s, body, s)
        self.assertNotIn('poster="" ', body)
        self.assertLess(body.index('id="watch"'), body.index('id="notes"'), "the episode, then the notes under it")
        self.assertLess(body.index('id="notes"'), body.index('id="clips"'), "then the clips")
        self.assertLess(body.index('id="clips"'), body.index('id="approve"'), "then the approval")
        self.assertIn(f"media-src 'self' {endpoint}", h["Content-Security-Policy"])
        self.assertIn(f"img-src 'self' {endpoint} https://media.agentsee.work", h["Content-Security-Policy"])
        self.assertIn(
            f"media-src 'self' {endpoint}",
            req("GET", "/health")[1]["Content-Security-Policy"],
            "the engine's policy too",
        )
        self.assertEqual(req("GET", "/review.js", host=SEE)[0], 200)

        # ── the captions: a track on the player from this host, the round's SRT served as WebVTT ──
        track = (
            '<track kind="captions" srclang="en" label="English" default '
            'src="/review/captions.vtt?e=ada-engines&amp;r=1"></video>'
        )
        self.assertIn(track, body)
        self.assertIn(f"media-src 'self' {endpoint}", h["Content-Security-Policy"], "a track is media, from here")
        self.assertEqual(req("GET", "/review/captions.vtt?r=1", host=SEE, cookies=ada)[0], 404, "none in the archive")
        srt = "﻿1\r\n00:12:20,000 --> 00:12:23,500\r\nSo tell us, about the loom.\r\n\r\n2\r\n00:12:28,500 --> 00:12:31,000\r\nIt was my grandmother's loom,\r\n"
        objs["episodes/ada-engines/review/captions.srt"] = {"body": srt.encode(), "type": "text/plain", "meta": {}}
        st, vh, vtt = req("GET", "/review/captions.vtt?r=1", host=SEE, cookies=ada)
        self.assertEqual((st, vh["Content-Type"]), (200, "text/vtt; charset=utf-8"))
        self.assertEqual(
            vtt,
            "WEBVTT\n\n1\n00:12:20.000 --> 00:12:23.500\nSo tell us, about the loom.\n\n"
            "2\n00:12:28.500 --> 00:12:31.000\nIt was my grandmother's loom,\n",
            "the times with a full stop, the words' commas kept",
        )
        self.assertEqual(req("GET", "/review/captions.vtt", host=SEE)[0], 404, "nothing without a session")
        was = os.environ.get("ENGINE_USER")
        os.environ["ENGINE_USER"] = "jameshartt@example.com"
        theirs = req("GET", f"/guests/{gid}/review")[2]
        self.assertIn(
            f'default src="/guests/{gid}/review/captions.vtt?e=ada-engines&amp;r=1"></video>',
            theirs,
            "the hosts' player too",
        )
        self.assertEqual(req("GET", f"/guests/{gid}/review/captions.vtt?r=1")[2], vtt, "an address from before")
        self.assertEqual(req("GET", f"/guests/{gid}/review/captions.vtt?e=ada-engines&r=1")[2], vtt)
        self.assertEqual(req("GET", f"/guests/{gid}/review/captions.vtt?e=another&r=1")[0], 404)
        self.assertEqual(req("GET", "/guests/00000000/review/captions.vtt")[0], 404)
        if was is None:
            del os.environ["ENGINE_USER"]
        else:
            os.environ["ENGINE_USER"] = was
        row = review.current(c, gid, "ada-engines")
        self.assertIsNone(review.captions_vtt({**dict(row), "record": json.dumps({"files": {}})}), "a round without")

        # ── a note with its moment, sent as it is made: mirrored, mailed, on the issue; a bad one refused ──
        notes_key = f"guests/{gid}/episodes/ada-engines/notes.json"  # the episode's own, not the guest's one
        ai.replies = [
            '{"cut": true, "phrase": "It was my grandmother\'s loom, and it still works.", "why": "the loom"}',
            '{"cut": false}',
        ]
        sent = len(FakeSMTP.sent)
        st, h, body = req("POST", "/review/note", {"text": "Cut the bit about the loom", "at": "12:34"}, SEE, ada)
        self.assertEqual((st, h["Location"]), (303, "/review#notes"))
        self.assertEqual(len(FakeSMTP.sent), sent + 1)
        m = FakeSMTP.sent[-1]
        self.assertEqual(
            (m["To"], m["Subject"]), ("hello@agentsee.work", "Ada Lovelace's note on round 1 of Ada, on engines")
        )
        self.assertIn("- at 12:34: Cut the bit about the loom", m.get_content())
        self.assertIn("episode.py notes ada-engines", m.get_content())
        self.assertIn(f"in the archive at {notes_key};", m.get_content())
        self.assertIn(
            'awaiting their confirmation: "It was my grandmother\'s loom, and it still works."', m.get_content()
        )
        asked = ai.payloads[-1][0]
        self.assertIn("JSON only", asked["system"][0]["text"])
        self.assertIn("about the moment 12:34", asked["messages"][0]["content"])
        self.assertIn("[12:28] Ada Lovelace: It was my grandmother's loom", asked["messages"][0]["content"])
        self.assertNotIn("And that is the ending", asked["messages"][0]["content"], "a window around the moment")
        st, h, body = req("POST", "/review/note", {"text": "Nice", "at": "noon"}, SEE, ada)
        self.assertEqual(st, 400)
        self.assertIn("A moment is m:ss", body)
        st, h, body = req("POST", "/review/note", {"text": " ", "at": ""}, SEE, ada, {"X-Office": "live"})
        self.assertEqual(st, 400)
        self.assertIn("Write the note first", json.loads(body)["error"])
        self.assertEqual(len(FakeSMTP.sent), sent + 1, "a refused note sends nothing")
        st, h, body = req(
            "POST",
            "/review/note",
            {"text": "The ending is lovely.\n\nKeep it.", "at": ""},
            SEE,
            ada,
            {"X-Office": "live"},
        )
        self.assertEqual(st, 200)
        j = json.loads(body)
        self.assertEqual((j["ok"], j["sections"][0]["id"]), (True, "notes"))
        self.assertIn("Sent.", j["sections"][0]["html"])
        self.assertIn('data-t="754.0">12:34</a> Cut the bit about the loom', j["sections"][0]["html"])
        self.assertIn('<span class="t muted">general</span> The ending is lovely.', j["sections"][0]["html"])
        self.assertIn("Send the note", j["sections"][0]["html"])
        self.assertNotIn("/review/send", j["sections"][0]["html"], "no second step")
        self.assertIn(
            "Cut these words? <q>It was my grandmother&#x27;s loom, and it still works.</q>", j["sections"][0]["html"]
        )
        self.assertIn("Yes, cut them", j["sections"][0]["html"])
        mirrored = json.loads(objs[notes_key]["body"])
        self.assertEqual((mirrored["guest"], mirrored["slug"], len(mirrored["rounds"])), (gid, "ada-engines", 1))
        self.assertNotIn(f"guests/{gid}/notes.json", objs, "nothing is written where there was one to a guest")
        r1 = mirrored["rounds"][0]
        year = ledger.now()[:4]  # the notes are sent now, whatever the year is
        self.assertEqual((r1["n"], r1["slug"], r1["sent"][:4]), (1, "ada-engines", year))
        self.assertEqual(
            [(n["t"], n["text"], n["sent"][:4]) for n in r1["notes"]],
            [(754.0, "Cut the bit about the loom", year), (None, "The ending is lovely.\n\nKeep it.", year)],
        )
        self.assertEqual(
            (r1["notes"][0]["remove"], r1["notes"][0]["confirmed"]),
            ({"phrase": "It was my grandmother's loom, and it still works."}, False),
            "found, not answered yet",
        )
        self.assertNotIn("remove", r1["notes"][1])
        jobs = c.execute("SELECT * FROM linear_job WHERE kind='noted' ORDER BY id").fetchall()
        self.assertEqual(
            [(x["guest"], json.loads(x["args"])["notes"][0]["t"]) for x in jobs], [(gid, 754.0), (gid, None)]
        )
        self.assertEqual(linear.drain(c, env, log=lambda s: None), 2)
        issue, text = fake.comments[-2]
        self.assertEqual(issue, "AGE-73")
        self.assertIn('Ada Lovelace left a note on review round 1 of "Ada, on engines" (ada-engines)', text)
        self.assertIn("**Ada Lovelace wrote, through [see.agentsee.work](https://see.agentsee.work):**", text)
        self.assertIn("> At 12:34: Cut the bit about the loom", text)
        self.assertIn('awaiting their confirmation: "It was my grandmother\'s loom, and it still works."', text)
        self.assertIn("> The ending is lovely.", fake.comments[-1][1])
        self.assertNotIn("confirmation", fake.comments[-1][1])
        self.assertEqual(req("GET", "/review/send", host=SEE, cookies=ada)[0], 404, "no send step any more")

        # ── the cut: the guest's word on the words found; words the model named that are not there; the model down ──
        nid = c.execute("SELECT id FROM review_note WHERE guest=? AND remove IS NOT NULL", (gid,)).fetchone()[0]
        self.assertEqual(req("POST", "/review/cut", {"id": "999", "answer": "yes"}, SEE, ada)[0], 400)
        sent = len(FakeSMTP.sent)
        st, h, body = req("POST", "/review/cut", {"id": str(nid), "answer": "yes"}, SEE, ada, {"X-Office": "live"})
        self.assertEqual(st, 200)
        self.assertIn("Cut confirmed: <q>It was my grandmother", json.loads(body)["sections"][0]["html"])
        n0 = json.loads(objs[notes_key]["body"])["rounds"][0]["notes"][0]
        self.assertEqual(
            (n0["remove"]["phrase"], n0["confirmed"]), ("It was my grandmother's loom, and it still works.", True)
        )
        self.assertEqual(len(FakeSMTP.sent), sent + 1)
        self.assertEqual(FakeSMTP.sent[-1]["Subject"], "Ada Lovelace confirmed the cut on round 1 of Ada, on engines")
        self.assertEqual(linear.drain(c, env, log=lambda s: None), 1)
        self.assertIn('confirmed the cut on review round 1 of "Ada, on engines" (ada-engines)', fake.comments[-1][1])
        self.assertIn("takes it into removals.json", fake.comments[-1][1])
        st, h, body = req("POST", "/review/cut", {"id": str(nid), "answer": "no"}, SEE, ada)
        self.assertEqual(st, 400)
        self.assertIn("answered that one already", body)
        ai.replies = ['{"cut": true, "phrase": "my joke about bananas", "why": "bananas"}']
        st, h, body = req("POST", "/review/note", {"text": "Remove my joke about bananas", "at": ""}, SEE, ada)
        self.assertEqual(st, 303)
        self.assertIn("could not be found in the transcript", FakeSMTP.sent[-1].get_content())
        last = c.execute("SELECT remove FROM review_note WHERE guest=? ORDER BY id DESC LIMIT 1", (gid,)).fetchone()
        self.assertIsNone(last["remove"], "words that are not in the transcript are not recorded")
        self.assertEqual(
            c.execute("SELECT COUNT(*) FROM event WHERE what='review:cut:missed' AND guest=?", (gid,)).fetchone()[0], 1
        )
        whole = ai.payloads[-1][0]["messages"][0]["content"]
        self.assertNotIn("about the moment", whole, "no moment: the whole transcript")
        self.assertIn("[33:20] James Hartt: And that is the ending.", whole)
        ai.fail = 500
        st, h, body = req(
            "POST", "/review/note", {"text": "Lose the bit where I cough", "at": "0:05"}, SEE, ada, {"X-Office": "live"}
        )
        self.assertEqual(st, 200, "the model down does not stop a note")
        self.assertEqual(
            c.execute("SELECT COUNT(*) FROM event WHERE what='review:cut:failed' AND guest=?", (gid,)).fetchone()[0], 1
        )
        ai.replies = ['{"cut": true, "phrase": "The cards are the thing.", "why": "the cards"}']
        st, h, body = req(
            "POST",
            "/review/note",
            {"text": "Drop the line about the cards", "at": "12:40"},
            SEE,
            ada,
            {"X-Office": "live"},
        )
        self.assertIn("Cut these words? <q>The cards are the thing.</q>", json.loads(body)["sections"][0]["html"])
        nid = c.execute("SELECT id FROM review_note WHERE guest=? ORDER BY id DESC LIMIT 1", (gid,)).fetchone()[0]
        st, h, body = req("POST", "/review/cut", {"id": str(nid), "answer": "no"}, SEE, ada, {"X-Office": "live"})
        self.assertIn("Left in: <q>The cards are the thing.</q>", json.loads(body)["sections"][0]["html"])
        self.assertEqual(
            [n.get("confirmed") for n in json.loads(objs[notes_key]["body"])["rounds"][0]["notes"]],
            [True, None, None, None, False],
        )
        self.assertEqual(linear.drain(c, env, log=lambda s: None), 4, "three notes and an answer")
        self.assertIn("decided against the cut", fake.comments[-1][1])

        # ── the approval: the refusals, then the signing with a clip vetoed ──
        png = test_png()
        data_url = "data:image/png;base64," + base64.b64encode(png).decode()

        def approve(live=False, **kw):
            data = {
                "round": "1",
                "name": "Ada Lovelace",
                "signature": data_url,
                "strokes": "1",
                "agree": "yes",
                "use-1": "yes",
            }
            data.update(kw)
            for k in [k for k, v in data.items() if v is None]:
                del data[k]
            return req("POST", "/review/approve", data, SEE, ada, {"X-Office": "live"} if live else None)

        for kw, said in (
            ({"strokes": "0"}, "Draw your signature in the box"),
            ({"round": "2"}, "Round 1 is the one here now"),
            ({"name": " "}, "Type your full name"),
            ({"agree": ""}, "Tick the box"),
            ({"signature": "data:image/png;base64,AAAA"}, "Not a PNG image"),
        ):
            st, h, body = approve(**kw)
            self.assertEqual(st, 400, kw)
            self.assertIn(said, body)
            st, h, body = approve(live=True, **kw)
            self.assertEqual(st, 400, kw)
            self.assertIn(said, json.loads(body)["error"])
        self.assertIsNone(review.approval(c, gid))
        sent = len(FakeSMTP.sent)
        st, h, body = approve(live=True, name=" Ada  Lovelace ")  # use-2 absent: the second clip is vetoed
        self.assertEqual((st, json.loads(body)["go"]), (200, "/review#approve"))
        a = review.approval(c, gid)
        self.assertEqual(
            (a["slug"], a["round"], json.loads(a["vetoed"]), a["name"], a["address"], a["png"] == png, a["ip"]),
            ("ada-engines", 1, ["clips/02-the-second.mp4"], "Ada Lovelace", "ada@example.com", True, "127.0.0.1"),
        )
        self.assertEqual(
            a["sha256"], hashlib.sha256(review.current(c, gid, "ada-engines")["record"].encode()).hexdigest()
        )
        self.assertEqual(review.approval(c, gid, slug="ada-engines")["id"], a["id"])
        self.assertIsNone(review.approval(c, gid, slug="another"))
        akey = f"guests/{gid}/episodes/ada-engines/approval.json"
        rec = json.loads(objs[akey]["body"])
        self.assertEqual(rec["copies"], {"json": akey, "html": akey[:-4] + "html"})
        self.assertNotIn(f"guests/{gid}/approval.json", objs, "nothing is written where there was one to a guest")
        self.assertEqual(
            (rec["review"]["slug"], rec["review"]["round"], rec["review"]["sha256"], rec["episode"]),
            ("ada-engines", 1, a["sha256"], True),
        )
        self.assertEqual(rec["clips"], {"vetoed": ["clips/02-the-second.mp4"], "kept": ["clips/01-the-first-one.mp4"]})
        self.assertEqual(
            (rec["signature"]["name"], rec["signature"]["address"], rec["signature"]["ip"], rec["review"]["files"]),
            ("Ada Lovelace", "ada@example.com", "127.0.0.1", files),
        )
        page = objs[f"guests/{gid}/episodes/ada-engines/approval.html"]["body"].decode()
        for s in (
            "data:image/png;base64,",
            "Clips not to use</h2><ul><li>The second</li>",
            "verified by a code",
            "review round 1",
        ):
            self.assertIn(s, page)
        self.assertEqual(len(FakeSMTP.sent), sent + 1)
        m = FakeSMTP.sent[-1]
        self.assertEqual(
            (m["To"], m["Cc"], m["Subject"]),
            ("ada@example.com", "hello@agentsee.work", "Your approval of Ada, on engines"),
        )
        self.assertIn(
            "1 clip may be used; 1 (The second) will not be.", m.get_body(preferencelist=("plain",)).get_content()
        )
        att = list(m.iter_attachments())
        self.assertEqual(
            [(x.get_filename(), x.get_content_type()) for x in att], [("agentsee-approval-round-1.html", "text/html")]
        )
        self.assertEqual(att[0].get_payload(decode=True).decode(), page)
        job = c.execute("SELECT * FROM linear_job WHERE kind='approved'").fetchone()
        self.assertEqual((job["guest"], json.loads(job["args"])["vetoed"]), (gid, ["clips/02-the-second.mp4"]))
        self.assertEqual(linear.drain(c, env, log=lambda s: None), 1)
        issue, text = fake.comments[-1]
        self.assertRegex(
            text,
            r'^Ada Lovelace approved review round 1 of "Ada, on engines" \(ada-engines\) through see\.agentsee\.work on .+, '
            rf"from ada@example\.com\. Clips vetoed: clips/02-the-second\.mp4\. The record: "
            rf"guests/{gid}/episodes/ada-engines/approval\.json ",
        )
        self.assertIn("episode-approved", [fake.labels[x]["name"] for x in fake.issues["AGE-73"]["labelIds"]])
        self.assertEqual(
            json.loads(objs[f"guests/{gid}/guest.json"]["body"])["id"], gid, "the guest's record mirrored too"
        )
        # an approval whose copy did not reach the archive still gets its comment, naming where the copy belongs
        args = {k: v for k, v in json.loads(job["args"]).items() if k != "copy"}
        review.job_approved(env, args)
        self.assertIn(
            f"The record: guests/{gid}/episodes/ada-engines/approval.json in the archive", fake.comments[-1][1]
        )

        # ── afterwards: the page, the copy, no second approval; the office; the hosts' page ──
        st, h, body = req("GET", "/review", host=SEE, cookies=ada)
        self.assertEqual(st, 200)
        for s in (
            "You approved round 1 on",
            "with 1 clip to use and 1 not to (The second)",
            '<a href="/review/approval.html?e=ada-engines">Your copy</a>',
        ):
            self.assertIn(s, body)
        self.assertNotIn("<canvas", body)
        st, h, body = req("GET", "/review/approval.html", host=SEE, cookies=ada)
        self.assertEqual(
            (st, h["Content-Type"], h["Content-Disposition"]),
            (200, "text/html; charset=utf-8", 'attachment; filename="agentsee-approval-round-1.html"'),
        )
        self.assertEqual(body, page)
        self.assertEqual(req("GET", "/review/approval.html?e=ada-engines", host=SEE, cookies=ada)[2], page)
        st, h, body = req("GET", "/review/approval.html?e=another", host=SEE, cookies=ada)
        self.assertEqual((st, h["Location"]), (303, "/review"), "no approval of an episode that is not theirs")
        self.assertEqual(req("GET", "/review/approval.html", host=SEE)[0], 303)
        st, h, body = approve()
        self.assertEqual(st, 400)
        self.assertIn("You approved round 1 already", body)
        body = req("GET", "/office", host=SEE, cookies=ada)[2]
        self.assertIn("Round 1 approved ", body)
        self.assertIn("All four done. All done: James and Abrar take it from here", body)
        os.environ["ENGINE_USER"] = "jameshartt@example.com"
        body = req("GET", f"/guests/{gid}")[2]
        self.assertIn("ada-engines round 1, seen", body)
        self.assertIn("5 notes; approved on", body)
        self.assertIn("vetoed clips/02-the-second.mp4", body)
        self.assertIn("no host has approved yet", body)
        self.assertIn(f'href="/guests/{gid}/review"', body)
        self.assertIn(f"guests/{gid}/episodes/ada-engines/notes.json, approval.json; episodes/ada-engines/", body)

        # ── the hosts' side: the same round on the engine, their notes, their approvals, the pipeline's record ──
        st, h, body = req("GET", f"/guests/{gid}/review")
        self.assertEqual(st, 200)
        for s in (
            "Ada Lovelace: the review",
            f'src="{signed}episode.mp4?X-Amz-Algorithm',
            "<b>Ada</b>: ",
            "Cut confirmed: <q>It was my grandmother",
            f'action="/guests/{gid}/review/note"',
            f'name="_t" value="{web.CSRF}"',
            "Approve round 1 as James",
            "<b>Ada Lovelace</b> approved round 1",
            "vetoing clips/02-the-second.mp4",
            "<b>James</b>: not yet",
            "<b>Abrar</b>: not yet",
            "/review.js",
            "/office.js",
        ):
            self.assertIn(s, body, s)
        self.assertNotIn("Yes, cut them", body, "the guest's cuts are the guest's to answer")
        self.assertIn(f"media-src 'self' {endpoint}", h["Content-Security-Policy"])
        self.assertEqual(req("GET", f"/guests/{gid}/review", host=SEE, cookies=ada)[0], 404, "not on the guest host")
        self.assertEqual(req("GET", "/office.js")[0], 200)
        ai.replies = ['{"cut": true, "phrase": "So tell us about the loom.", "why": "the lead-in"}']
        sent = len(FakeSMTP.sent)
        st, h, body = req(
            "POST",
            f"/guests/{gid}/review/note",
            {"_t": web.CSRF, "text": "Lose my lead-in", "at": "12:21"},
            headers={"X-Office": "live"},
        )
        self.assertEqual(st, 200)
        html = json.loads(body)["sections"][0]["html"]
        self.assertIn("<b>James</b>: ", html)
        self.assertIn("Lose my lead-in", html)
        self.assertIn("Cut these words? <q>So tell us about the loom.</q>", html)
        self.assertIn(f'action="/guests/{gid}/review/cut"', html)
        self.assertIn("Sent.", html)
        self.assertEqual(len(FakeSMTP.sent), sent, "a host's note mails nobody")
        self.assertIn("The host's note", ai.payloads[-1][0]["messages"][0]["content"])
        rounds = json.loads(objs[notes_key]["body"])["rounds"][0]["notes"]
        self.assertEqual(
            (rounds[-1]["by"], rounds[-1]["text"], rounds[-1]["remove"]["phrase"], rounds[-1]["confirmed"]),
            ("James", "Lose my lead-in", "So tell us about the loom.", False),
        )
        self.assertNotIn("by", rounds[0], "the guest's own carry no author")
        nid = c.execute("SELECT id FROM review_note WHERE guest=? ORDER BY id DESC LIMIT 1", (gid,)).fetchone()[0]
        st, h, body = req("POST", "/review/cut", {"id": str(nid), "answer": "yes"}, SEE, ada)
        self.assertEqual(st, 400)
        self.assertIn("not yours to answer", body)
        st, h, body = req("POST", f"/guests/{gid}/review/cut", {"_t": web.CSRF, "id": str(nid), "answer": "yes"})
        self.assertEqual((st, h["Location"]), (303, f"/guests/{gid}/review#notes"))
        self.assertTrue(json.loads(objs[notes_key]["body"])["rounds"][0]["notes"][-1]["confirmed"])
        self.assertEqual(linear.drain(c, env, log=lambda s: None), 2)
        self.assertIn(
            'James left a note on review round 1 of "Ada, on engines" (ada-engines) on the engine', fake.comments[-2][1]
        )
        self.assertNotIn("wrote, through", fake.comments[-2][1], "a host's words are not quoted as the guest's")
        self.assertIn('awaiting their confirmation: "So tell us about the loom."', fake.comments[-2][1])
        self.assertIn("James confirmed the cut", fake.comments[-1][1])
        body = req("GET", "/review", host=SEE, cookies=ada)[2]
        self.assertIn("<b>James</b>: ", body, "the guest sees the hosts' notes, by name")
        self.assertIn("Lose my lead-in", body)
        self.assertNotIn(f'action="/guests/{gid}/review/cut"', body)
        self.assertEqual(
            req("POST", f"/guests/{gid}/review/note", {"text": "no token"})[0],
            403,
            "the engine's forms carry the token",
        )

        st, h, body = req("POST", f"/guests/{gid}/review/approve", {"_t": web.CSRF}, headers={"X-Office": "live"})
        self.assertEqual(st, 200)
        html = json.loads(body)["sections"][0]["html"]
        self.assertIn("<b>James</b>: approved on", html)
        self.assertIn("<b>Abrar</b>: not yet", html)
        self.assertNotIn("Approve round 1 as James", html)
        hosts_rec = json.loads(objs["episodes/ada-engines/review/hosts.json"]["body"])
        self.assertEqual(
            (hosts_rec["round"], hosts_rec["sha256"], hosts_rec["hosts"], [x["host"] for x in hosts_rec["approvals"]]),
            (1, a["sha256"], ["James", "Abrar"], ["James"]),
        )
        self.assertEqual(
            (hosts_rec["approvals"][0]["who"], hosts_rec["approvals"][0]["ip"]), ("jameshartt@example.com", "127.0.0.1")
        )
        st, h, body = req("POST", f"/guests/{gid}/review/approve", {"_t": web.CSRF})
        self.assertIn("msg=You+approved+round+1+already", h["Location"])
        os.environ["ENGINE_USER"] = "nobody@example.com"
        st, h, body = req("POST", f"/guests/{gid}/review/approve", {"_t": web.CSRF})
        self.assertIn("hosts+are+James+and+Abrar", h["Location"])
        os.environ["ENGINE_USER"] = "abrar@example.com"
        st, h, body = req("POST", f"/guests/{gid}/review/approve", {"_t": web.CSRF})
        self.assertEqual(h["Location"], f"/guests/{gid}/review#approve")
        hosts_rec = json.loads(objs["episodes/ada-engines/review/hosts.json"]["body"])
        self.assertEqual([x["host"] for x in hosts_rec["approvals"]], ["James", "Abrar"])
        self.assertEqual(linear.drain(c, env, log=lambda s: None), 2)
        self.assertIn("James approved review round 1", fake.comments[-2][1])
        self.assertIn("waiting for Abrar", fake.comments[-2][1])
        self.assertIn("Abrar approved review round 1", fake.comments[-1][1])
        self.assertIn("the last of the hosts (James, Abrar). The guest has approved too", fake.comments[-1][1])
        os.environ["ENGINE_USER"] = "jameshartt@example.com"
        self.assertIn("hosts approved: James, Abrar", req("GET", f"/guests/{gid}")[2])
        self.assertIn("The guest, and the hosts", req("GET", f"/guests/{gid}/review")[2])

        # ── a new round: the office sees it, the page says what changed and asks again ──
        put(
            f"guests/{gid}/review.json",
            {**doc, "round": 2, "at": "2026-11-06T09:00:00", "changed": ["episode.mp4", "episode.mp3"]},
        )
        st, h, body = req("GET", "/review", host=SEE, cookies=ada)
        self.assertEqual(st, 200)
        for s in (
            "Round 2, from",
            "Since the last round these changed: episode.mp4, episode.mp3",
            "You approved round 1 on",
            "this is round 2, so it asks for your approval again",
            '<input type="hidden" name="round" value="2">',
            "<canvas",
            "No notes yet on this round",
            "What you asked on round 1",
            "Cut confirmed: <q>It was my grandmother",
        ):
            self.assertIn(s, body, s)
        self.assertNotIn("Yes, cut them", body, "the last round's cuts are a record, not a question")
        self.assertEqual(review.current(c, gid, "ada-engines")["round"], 2)
        self.assertEqual(len(review.of_guest(c, gid)), 1, "a new round of the same episode is the same review")
        self.assertIn("Round 2 is ready", req("GET", "/office", host=SEE, cookies=ada)[2])
        st, h, body = req("POST", "/review/note", {"text": "Round two is right.", "at": ""}, SEE, ada)
        self.assertEqual(st, 303)
        self.assertEqual([r["n"] for r in json.loads(objs[notes_key]["body"])["rounds"]], [1, 2])
        self.assertIn("Nothing to watch yet", review.not_yet(c, guests.guest(c, gid), "")[1])
        # A host goes ahead without the other, for the weeks one is away: asked for on the round, after their
        # own approval, and only theirs to ask; the mirror carries it for the pipeline.
        linear.drain(c, env, log=lambda s: None)
        os.environ["ENGINE_USER"] = "jameshartt@example.com"
        st, h, body = req("POST", f"/guests/{gid}/review/force", {"_t": web.CSRF})
        self.assertIn("msg=Approve+round+2+yourself+first", h["Location"])
        self.assertNotIn("Go ahead without", req("GET", f"/guests/{gid}/review")[2])
        req("POST", f"/guests/{gid}/review/approve", {"_t": web.CSRF})
        self.assertIn('<button type="submit">Go ahead without Abrar</button>', req("GET", f"/guests/{gid}/review")[2])
        self.assertNotIn("forced", json.loads(objs["episodes/ada-engines/review/hosts.json"]["body"])["approvals"][0])
        st, h, body = req("POST", f"/guests/{gid}/review/force", {"_t": web.CSRF})
        self.assertEqual(h["Location"], f"/guests/{gid}/review#approve")
        rec = json.loads(objs["episodes/ada-engines/review/hosts.json"]["body"])
        self.assertEqual([(x["host"], bool(x.get("forced"))) for x in rec["approvals"]], [("James", True)])
        body = req("GET", f"/guests/{gid}/review")[2]
        self.assertIn("<b>Abrar</b>: not waited for: James went ahead", body)
        self.assertNotIn("Go ahead without", body)
        self.assertIn("hosts approved: James (James went ahead without Abrar)", req("GET", f"/guests/{gid}")[2])
        st, h, body = req("POST", f"/guests/{gid}/review/force", {"_t": web.CSRF})
        self.assertIn("msg=Round+2+is+not+waiting+for+a+host", h["Location"])
        linear.drain(c, env, log=lambda s: None)
        self.assertIn("James went ahead with review round 2", fake.comments[-1][1])
        self.assertIn("without Abrar", fake.comments[-1][1])

    def test_25b_reminders(self):
        """The office's notes (AGE-154): who is due one, by stage and quiet days; the letter for each stage; the
        cap of two, a host's note counted; the weekend; the Guests screen, Health and the issue."""
        import remind

        SEE = guests.HOST
        os.environ.update(self.menv)
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in self.menv])
        c = self.c()
        fake = FakeLinear()
        fake.issues.update(self.linear_made)
        linear.post = fake
        linear.vault = FakeVault("lr1", item="Linear podcast token")
        linear._token.update(access=None, until=0.0, unsaved=None)
        env = {"LINEAR_CLIENT_ID": "lcid", "LINEAR_CLIENT_SECRET": "lcs", "LINEAR_REFRESH_TOKEN": "lr1"}
        quiet = lambda s: None  # noqa: E731
        day = lambda iso: guests.when(iso, "%-d %B")  # noqa: E731
        flat = lambda m: " ".join(m.get_content().split())  # noqa: E731 — the letters are wrapped at 72
        now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
        sunday = dt.datetime(2026, 11, 15, 9, 35, tzinfo=ledger.ZONE)
        # the guests below are dated from today, so today stands for a weekday whatever day the suite runs
        # on: the weekday rule itself is read on `sunday` alone
        hours = remind.office_hours
        remind.office_hours = lambda when=None: hours(when) if when is sunday else True
        self.addCleanup(setattr, remind, "office_hours", hours)
        # the guests the earlier tests made keep their addresses out of this, and get them back after
        had = {r["id"]: r["address"] for r in c.execute("SELECT id, address FROM guest WHERE address IS NOT NULL")}
        c.execute("UPDATE guest SET address=NULL")
        self.addCleanup(lambda: [c.execute("UPDATE guest SET address=? WHERE id=?", (a, i)) for i, a in had.items()])

        def ago(days):
            return (now - dt.timedelta(days=days)).isoformat()

        def make(name, address, days, issue=None, **cols):
            """A guest whose whole story so far happened `days` ago: made then, the invitation mailed then, and
            each column given set then too, so the quiet clock reads from that day."""
            g = guests.create(c, name, address, issue, "james@example.com")
            guests.act(c, g, "send", "james@example.com")
            sets = {"created_at": ago(days), "updated_at": ago(days), **cols}
            if cols:
                sets.update(state="claimed", claimed_at=ago(days))
            c.execute(f"UPDATE guest SET {', '.join(f'{k}=?' for k in sets)} WHERE id=?", (*sets.values(), g["id"]))
            c.execute("UPDATE event SET at=? WHERE guest=?", (ago(days), g["id"]))
            return g["id"]

        def book(gid, state, created, updated, start_at=None):
            c.execute(
                "INSERT INTO booking (id, guest, tz, choices, offered, answers, state, start_at, created_at, "
                "updated_at) VALUES (?, ?, 'Europe/London', ?, 0, '{}', ?, ?, ?, ?)",
                (f"bk-{gid}-{created[:10]}", gid, json.dumps([start]), state, start_at, created, updated),
            )

        FakeSMTP.sent.clear()
        start = (now + dt.timedelta(days=21)).replace(hour=10, minute=0, second=0).isoformat()
        door = make("Dora Door", "dora@example.com", 8)  # invited by mail, never came in; the door is slower
        fresh = make("Finn Fresh", "finn@example.com", 1)  # invited yesterday: too soon
        unmailed = guests.create(c, "Ulla Unmailed", "ulla@example.com", None, "james@example.com")  # link by hand
        c.execute("UPDATE guest SET created_at=? WHERE id=?", (ago(9), unmailed["id"]))
        rel = make("Rex Release", "rex@example.com", 5)  # in, release unsigned
        c.execute("UPDATE guest SET state='claimed', claimed_at=? WHERE id=?", (ago(5), rel))
        idle = make("Ida Idle", "ida@example.com", 4, signed_version=1, signed_at=ago(4))  # signed, idea untouched
        booked = make("Bea Booked", "bea@example.com", 6, signed_version=1, signed_at=ago(6))  # booked first
        book(booked, "booked", ago(5), ago(5), start)
        drafted = make(  # James's case: the run-sheet written, no time picked (AGE-150)
            "Tim Time",
            "tim@example.com",
            8,
            "AGE-73",
            signed_version=1,
            signed_at=ago(10),
            brief="A run-sheet.",
            brief_at=ago(8),
        )
        asked = make(
            "Wanda Waiting", "wanda@example.com", 5, signed_version=1, signed_at=ago(9), brief="x", brief_at=ago(5)
        )
        book(asked, "asked", ago(4), ago(4))
        fell = make(
            "Finlay Fell", "fin@example.com", 12, signed_version=1, signed_at=ago(12), brief="x", brief_at=ago(11)
        )
        book(fell, "declined", ago(10), ago(4))
        gone = make("Gus Gone", "gus@example.com", 20, signed_version=1, signed_at=ago(20))
        guests.revoke(c, gone, "james@example.com")
        c.execute("DELETE FROM linear_job")
        mine = (door, fresh, unmailed["id"], rel, idle, booked, drafted, asked, fell, gone)

        # ── who is due, and why ──
        due = {g["name"]: (stage, n) for g, stage, since, n, w in remind.due(c, now)}
        self.assertEqual(
            due,
            {
                "Dora Door": ("door", 1),
                "Rex Release": ("release", 1),
                "Ida Idle": ("idea", 1),
                "Bea Booked": ("idea", 1),
                "Tim Time": ("time", 1),
                "Finlay Fell": ("time", 1),
            },
        )
        # not Finn (a day), not Ulla (never emailed, so mail would be a surprise), not Wanda (with the hosts), not Gus
        self.assertEqual(
            [g["name"] for g, *_ in remind.due(c, now - dt.timedelta(days=4)) if g["id"] == door],
            [],
            "a door unopened for four days is not yet a stop",
        )
        self.assertEqual(
            sorted(g["name"] for g, *_ in remind.due(c, now - dt.timedelta(days=2))),
            ["Bea Booked", "Rex Release", "Tim Time"],
            "two days earlier only those three had been quiet three days",
        )

        # ── a Sunday sends nothing; a dry run lists anyway ──
        self.assertEqual(guests.remind_all(c, now=sunday, log=quiet), [])
        self.assertEqual(len(FakeSMTP.sent), 9, "the nine invitations, nothing more")
        lines = guests.remind_all(c, now=now, dry_run=True, log=quiet)
        self.assertEqual(len(lines), 6)
        self.assertIn(f"Tim Time (tim@example.com): a time to record, since {day(ago(8))}, note 1", lines)
        self.assertEqual(len(FakeSMTP.sent), 9, "a dry run sends nothing")
        self.assertIsNone(c.execute("SELECT 1 FROM event WHERE what='remind:run'").fetchone())

        # ── the pass, on a weekday: six notes, paced under the mail server's five connections a second ──
        said = []
        pace, mail.PACE = mail.PACE, 0.02
        try:
            t0 = time.monotonic()
            lines = guests.remind_all(c, now=now, log=said.append)
            self.assertGreaterEqual(time.monotonic() - t0, 5 * 0.02, "a pause between notes, none before the first")
        finally:
            mail.PACE = pace
        self.assertEqual(len(lines), 6)
        self.assertTrue(all(line.endswith(": sent") for line in lines), lines)
        self.assertEqual(len(FakeSMTP.sent), 15)
        by = {m["To"]: m for m in FakeSMTP.sent[9:]}
        m = by["dora@example.com"]
        self.assertEqual(m["Subject"], "The invitation to the AgentSee podcast, again")
        text = flat(m)
        self.assertIn(
            f"James invited you to record an episode of the AgentSee podcast on {day(ago(8))}, and the office has "
            "not seen you yet.",
            text,
        )
        self.assertIn(f"https://{SEE}/i/{guests.guest(c, door)['invite']}", text)
        self.assertIn("junk folder", text)
        self.assertNotIn("sends you a code.", text, "the door's letter has its own ending")
        m = by["rex@example.com"]
        self.assertEqual(m["Subject"], "The release for your AgentSee episode")
        text = flat(m)
        self.assertIn("A note from the office, in case it helps.", text)
        self.assertIn(f"You came into the office on {day(ago(5))}, and the release has been waiting", text)
        self.assertIn(f" https://{SEE}/release ", text)
        self.assertIn("If anything is unclear or in the way, reply to this message; it reaches James and Abrar", text)
        self.assertIn(f"The office at https://{SEE} shows where everything stands", text)
        m = by["ida@example.com"]
        self.assertEqual(m["Subject"], "The idea for your AgentSee episode")
        self.assertIn(f"You signed the release on {day(ago(4))}; thank you.", flat(m))
        self.assertIn("Nothing has moved since, which is fine, and this is a note in case it is not.", flat(m))
        m = by["bea@example.com"]
        self.assertEqual(m["Subject"], "The idea for your AgentSee episode")
        self.assertIn("Your recording is booked for", flat(m))
        self.assertIn("that starts when you do, at https://", flat(m), "booked first: pointed at the idea")
        m = by["tim@example.com"]
        self.assertEqual(m["Subject"], "A time to record your AgentSee episode")
        text = flat(m)
        self.assertIn(
            "Your run-sheet draft is written and with James and Abrar, and the one thing left before the recording is "
            "the time, which only you can pick.",
            text,
        )
        self.assertIn(f" https://{SEE}/time ", text)
        self.assertIn("Both hosts say which they can do, your highest that suits both is booked", text)
        m = by["fin@example.com"]
        self.assertIn(
            "The time you asked for did not work out, and nothing has been picked since; the calendar is open again.",
            flat(m),
        )
        for m in FakeSMTP.sent[9:]:
            self.assertEqual(m["Auto-Submitted"], "auto-generated")
            self.assertIn("A reply reaches James and Abrar.", flat(m))
        run = c.execute("SELECT * FROM event WHERE what='remind:run'").fetchone()
        self.assertEqual((run["who"], json.loads(run["detail"])["sent"]), ("worker", 6))
        self.assertIn("Tim Time (a time to record, 1)", json.loads(run["detail"])["to"])
        self.assertEqual(len([line for line in said if line.startswith("remind: ")]), 6)
        # the record under the stage's kind, by the worker; the issue told as the office's own note
        rec = c.execute(
            "SELECT who, detail FROM event WHERE guest=? AND what='mail:sent' ORDER BY id DESC", (drafted,)
        ).fetchone()
        self.assertEqual((rec["who"], json.loads(rec["detail"])["subject"]), ("worker", "reminder:time"))
        job = c.execute("SELECT * FROM linear_job WHERE guest=? ORDER BY id DESC", (drafted,)).fetchone()
        args = json.loads(job["args"])
        self.assertEqual((job["kind"], args["auto"], args["n"], args["step"]), ("nudged", True, 1, "time"))
        self.assertEqual(linear.drain(c, env, log=quiet), 1, "only Tim has an issue")
        self.assertEqual(
            fake.comments[-1][1],
            f"The office reminded Tim Time of the next step, a time to record, on {guests.when(ledger.now())}: "
            "the first of its two notes.",
        )

        # ── the same day again: nothing; the Guests screen and Health say what went ──
        self.assertEqual(remind.due(c, now), [])
        title, body = guests.guests_page(c, "csrf")
        self.assertIn(
            'pick a time to record <span class="late">8 days</span> <span class="muted">reminded once</span>', body
        )
        self.assertIn(
            '<span class="muted">not in yet</span> <span class="muted">8 days</span> '
            '<span class="muted">reminded once</span>',
            body,
        )
        self.assertIn(
            'flesh the idea out with the office <span class="muted">4 days</span> '
            '<span class="muted">reminded once</span>',
            body,
        )
        self.assertEqual(remind.mark(c, guests.guest(c, asked)), "", "no mark on a guest who is with the hosts")
        health = web.health_page(c)[1]
        self.assertIn("Last reminders", health)
        self.assertIn("&quot;sent&quot;: 6", health)
        web.STATE["remind_day"] = dt.date(2000, 1, 1)
        ledger.CONFIG["remind_at"] = "00:00"
        self.assertTrue(web.daily_due("remind"))
        ledger.CONFIG["remind_at"] = "09:30"

        # ── the second note after seven more quiet days, and its last; then the hosts ──
        self.assertEqual(
            [g["name"] for g, *_ in remind.due(c, now + dt.timedelta(days=6))],
            ["Finn Fresh"],
            "six days is not seven; Finn's own first note is due by then",
        )
        later = now + dt.timedelta(days=7, minutes=1)
        due = {g["name"]: n for g, stage, since, n, w in remind.due(c, later)}
        self.assertEqual(
            due,
            {n: 2 for n in ("Rex Release", "Ida Idle", "Bea Booked", "Tim Time", "Finlay Fell")} | {"Finn Fresh": 1},
            "the door's second note waits fourteen days, so Dora is not here",
        )
        lines = guests.remind_all(c, now=later, log=quiet)
        self.assertEqual(len(lines), 6)
        m = next(m for m in FakeSMTP.sent[15:] if m["To"] == "tim@example.com")
        self.assertIn(
            "This is the office's second note, and its last; anything after it comes from James or Abrar in person.",
            flat(m),
        )
        self.assertEqual(remind.count(c, drafted, "time", ago(8)), 2)
        self.assertEqual(remind.mark(c, guests.guest(c, drafted)), "reminded twice")
        self.assertEqual(
            [g["name"] for g, *_ in remind.due(c, later + dt.timedelta(days=30))],
            ["Dora Door", "Finn Fresh"],
            "two is the cap; the hosts take it from here; the door's second notes come in their own time",
        )
        # a host's hand note is never capped, counts, opens in their name and reads as theirs on the issue
        msg = guests.nudge(c, guests.guest(c, drafted), "abrar@example.com")
        self.assertEqual(msg, "Sent to tim@example.com: Next: pick a time to record.")
        self.assertIn("A note from Abrar, in case it helps.", flat(FakeSMTP.sent[-1]))
        self.assertEqual(remind.mark(c, guests.guest(c, drafted)), "reminded 3 times")
        self.assertEqual(linear.drain(c, env, log=quiet), 2, "the office's second and Abrar's")
        self.assertTrue(fake.comments[-1][1].startswith("Abrar emailed Tim Time the next step, a time to record, on"))
        self.assertIn("(note 3, counted against the office's).", fake.comments[-1][1])
        # a step re-entered starts the count again: Tim's time falls through, and the office may write once more
        again = (later + dt.timedelta(days=1)).isoformat()
        book(drafted, "declined", later.isoformat(), again)
        self.assertEqual(remind.count(c, drafted, "time", again), 0)
        due = {g["name"]: n for g, stage, since, n, w in remind.due(c, later + dt.timedelta(days=5))}
        self.assertEqual(due.get("Tim Time"), 1, "the first note about the step as it now stands")
        self.assertFalse(set(due) & {"Dora Door", "Rex Release", "Ida Idle", "Bea Booked", "Finlay Fell"}, due)
        # nothing is theirs: the hand button refuses with the sentence
        with self.assertRaises(ValueError) as e:
            guests.nudge(c, guests.guest(c, asked), "james@example.com")
        self.assertIn("Nothing is theirs to do: Nothing for you just now", str(e.exception))
        for gid in mine:
            c.execute("DELETE FROM guest WHERE id=?", (gid,))
        c.execute("DELETE FROM linear_job")

    def test_26_threads(self):
        c = self.c()
        stub = http.server.HTTPServer(("127.0.0.1", 0), StubThreads)
        threading.Thread(target=stub.serve_forever, daemon=True).start()
        self.addCleanup(stub.server_close)
        self.addCleanup(stub.shutdown)
        base = f"http://127.0.0.1:{stub.server_address[1]}"
        threads.API, threads.AUTH, threads.POLL = base, base + "/oauth/authorize", 0
        tvault = FakeVault("pending", item="Threads podcast token")
        threads.vault = tvault
        was = dict(plan.ACCOUNTS["threads"])
        plan.ACCOUNTS["threads"]["adapter"] = "threads"  # on, here regardless of accounts.json
        self.addCleanup(lambda: plan.ACCOUNTS["threads"].update(was))
        tenv = {"THREADS_APP_ID": "tid", "THREADS_APP_SECRET": "tsec", **self.menv}
        quiet = lambda s: None  # noqa: E731
        s = StubThreads.state
        posts = c.execute("SELECT * FROM post WHERE episode='ep9' AND account='threads' ORDER BY asset").fetchall()
        self.assertEqual(len(posts), 2)
        ep, clip = next(p for p in posts if p["asset"] == "episode"), next(p for p in posts if p["asset"] != "episode")
        for p in posts:
            ledger.update_post(c, p["id"], status="planned", remote_id=None, permalink=None)
        posts = [ledger.post(c, p["id"]) for p in posts]
        # before the consent: the dry run describes; without the app, skipped; with it, the error says where to go
        res = publish.run(c, posts, env=tenv, dry_run=True, log=quiet)
        self.assertEqual([r[1] for r in res], ["dry-run"] * 2)
        self.assertIn("video post of clips/01-the-point.mp4 with its alt text", threads.describe(clip, None, None))
        self.assertEqual([r[1] for r in publish.run(c, posts, env={}, log=quiet)], ["skipped-no-credentials"] * 2)
        res = publish.run(c, [posts[0]], env=tenv, log=quiet)
        self.assertEqual(res[0][1], "failed")
        self.assertIn(
            "give the consent at https://engine.agentsee.work/meta/threads/consent",
            ledger.post(c, posts[0]["id"])["last_error"],
        )
        ledger.update_post(c, posts[0]["id"], status="planned")
        # the consent, through the engine
        web.STATE["ledger"] = str(self.db)
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), web.App)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        wbase = f"http://127.0.0.1:{srv.server_address[1]}"
        os.environ.update(THREADS_APP_ID="tid", THREADS_APP_SECRET="tsec", **self.menv)
        self.addCleanup(lambda: [os.environ.pop(k, None) for k in ("THREADS_APP_ID", "THREADS_APP_SECRET", *self.menv)])

        def get(path, cookie=None):
            req = urllib.request.Request(wbase + path, headers={"Cookie": cookie} if cookie else {})
            try:
                with urllib.request.build_opener(NoRedirect).open(req, timeout=10) as r:
                    return r.status, dict(r.headers), r.read().decode(errors="replace")
            except urllib.error.HTTPError as e:
                with e:
                    return e.code, dict(e.headers), e.read().decode(errors="replace")

        st, h, body = get("/meta/threads/consent")
        self.assertEqual(st, 303)
        self.assertTrue(h["Location"].startswith(threads.AUTH + "?"), h["Location"])
        qs = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(h["Location"]).query).items()}
        self.assertEqual(qs["client_id"], "tid")
        self.assertEqual(qs["redirect_uri"], "https://engine.agentsee.work/meta/threads/callback")
        self.assertEqual(qs["scope"], "threads_basic,threads_content_publish,threads_manage_insights,threads_delete")
        self.assertEqual(qs["response_type"], "code")
        cookie = "th_state=" + re.search(r"th_state=([^;]+)", h["Set-Cookie"]).group(1)
        self.assertIn("HttpOnly", h["Set-Cookie"])
        self.assertEqual(get("/meta/threads/callback?code=CODE1&state=wrong", cookie)[0], 403, "the state is checked")
        self.assertEqual(get(f"/meta/threads/callback?code=CODE1&state={qs['state']}")[0], 403, "and the cookie")
        st, h, body = get(
            f"/meta/threads/callback?error=access_denied&error_reason=user_denied"
            f"&error_description=The+user+denied+your+request&state={qs['state']}",
            cookie,
        )
        self.assertEqual(st, 400)
        self.assertIn("denied your request", body)
        st, h, body = get(f"/meta/threads/callback?code=CODE1%23_&state={qs['state']}", cookie)
        self.assertEqual(st, 200, body)
        self.assertIn("the token is in", body)
        self.assertIn("@agentsee.work", body)
        self.assertIn("valid to", body)
        self.assertEqual((s["exchanges"], tvault.value), (1, "LL1"), "the sixty-day token is in the vault")
        row = threads.status(c)
        self.assertEqual((row["who"], row["state"]), ("1784", "valid"))
        days = lambda col: (dt.datetime.fromisoformat(row[col]) - dt.datetime.now(dt.timezone.utc)).days  # noqa: E731
        self.assertIn(days("expires_at"), (59, 60))
        self.assertIn(days("grant_expires_at"), (89, 90))
        st, h, body = get("/health")
        self.assertIn("Threads token", body)
        self.assertIn("valid to", body)
        # the posts: the art as an image, the clip as a video, each a container, a poll, a publish, a read
        res = publish.run(c, [ledger.post(c, p["id"]) for p in posts], env=tenv, who="tester", log=quiet)
        self.assertEqual([r[1] for r in res], ["published", "published"], res)
        image = next(x for x in s["containers"].values() if x["media_type"] == "IMAGE")
        video = next(x for x in s["containers"].values() if x["media_type"] == "VIDEO")
        self.assertEqual((image["image_url"], image["alt_text"]), (MEDIA + "episode-art.jpg", "Nine: the episode art"))
        self.assertEqual((video["video_url"], video["alt_text"]), (MEDIA + "clips/01-the-point.mp4", "The point"))
        self.assertEqual(image["text"], ep["text"])
        self.assertIn("https://agentsee.work/p/e9thc01", video["text"])
        self.assertEqual(s["polls"], 4, "two polls per container: in progress, then finished")
        ep2, clip2 = ledger.post(c, ep["id"]), ledger.post(c, clip["id"])
        self.assertTrue(ep2["permalink"].startswith("https://www.threads.com/@agentsee.work/post/P"), ep2["permalink"])
        self.assertEqual(ep2["remote_id"], ep2["permalink"].rsplit("/P", 1)[1])
        self.assertTrue(clip2["published_at"])
        events = c.execute("SELECT * FROM event WHERE what='publish:container' AND post=?", (clip["id"],)).fetchall()
        self.assertEqual(len(events), 1)
        self.assertEqual(json.loads(events[0]["detail"])["media"], "clips/01-the-point.mp4")
        # a container Meta cannot take (the clip as a post never tried: its container events gone)
        ledger.update_post(c, clip["id"], status="planned", remote_id=None, permalink=None)
        c.execute("DELETE FROM event WHERE what='publish:container' AND post=?", (clip["id"],))
        s["mode"] = "error"
        res = publish.run(c, [ledger.post(c, clip["id"])], env=tenv, log=quiet)
        self.assertEqual(res[0][1], "failed")
        self.assertIn("FAILED_DOWNLOADING_VIDEO", ledger.post(c, clip["id"])["last_error"])
        # not now: Meta's rate limit, with its estimate of the wait
        ledger.update_post(c, clip["id"], status="planned")
        s["mode"] = "limit"
        res = publish.run(c, [ledger.post(c, clip["id"])], env=tenv, log=quiet)
        self.assertEqual(res[0][1], "held")
        until, why = publish.HELD.pop("threads")
        wait = until - dt.datetime.now(dt.timezone.utc)
        self.assertTrue(dt.timedelta(minutes=6) < wait <= dt.timedelta(minutes=7), wait)
        self.assertIn("613", why)
        self.assertEqual(ledger.post(c, clip["id"])["status"], "planned", "a hold keeps the state")
        # and the day's quota spent
        s["quota"] = 250
        res = publish.run(c, [ledger.post(c, clip["id"])], env=tenv, log=quiet)
        self.assertEqual(res[0][1], "held")
        self.assertIn("250 of 250", publish.HELD.pop("threads")[1])
        s["quota"] = 3
        # a token Meta refuses marks the record and names the consent
        s["mode"] = "bad-token"
        res = publish.run(c, [ledger.post(c, clip["id"])], env=tenv, log=quiet)
        self.assertEqual(res[0][1], "failed")
        err = ledger.post(c, clip["id"])["last_error"]
        self.assertIn("190", err)
        self.assertIn("/meta/threads/consent", err)
        self.assertEqual(threads.status(c)["state"], "invalid")
        self.assertIn("invalid", get("/health")[2])
        s["mode"] = None
        line = threads.upkeep(c, tenv, log=quiet)
        self.assertIn("valid to", line)
        self.assertEqual(threads.status(c)["state"], "valid", "the upkeep asked Meta, which vouched for the token")
        # never twice: a retry whose container was published finds the post by its text
        c.execute("DELETE FROM event WHERE what='publish:container' AND post=?", (clip["id"],))
        ledger.update_post(c, clip["id"], status="planned")
        res = publish.run(c, [ledger.post(c, clip["id"])], env=tenv, log=quiet)
        self.assertEqual(res[0][1], "published", res)
        mid, n = ledger.post(c, clip["id"])["remote_id"], len(s["containers"])
        ledger.update_post(c, clip["id"], status="planned", remote_id=None, permalink=None)
        res = publish.run(c, [ledger.post(c, clip["id"])], env=tenv, log=quiet)
        self.assertEqual(res[0][1], "published", res)
        self.assertEqual((len(s["containers"]), ledger.post(c, clip["id"])["remote_id"]), (n, mid), "no new container")
        note = json.loads(
            c.execute("SELECT detail FROM event WHERE what='publish:published' ORDER BY id DESC").fetchone()[0]
        )["note"]
        self.assertIn("found by its text", note)
        # the upkeep: a refresh at 29 days, with the write-back guard
        s["expires_at"], s["issued_at"] = StubThreads.now() + 29 * 86400, StubThreads.now() - 31 * 86400
        tvault.fail_write = True
        FakeSMTP.sent.clear()
        line = threads.upkeep(c, tenv, log=quiet)
        self.assertIn("refresh failed", line)
        self.assertIn("Do not restart", line)
        self.assertEqual((s["refreshes"], threads._token["unsaved"], tvault.value), (1, "LL2", "LL1"))
        self.assertEqual(threads.status(c)["state"], "failed")
        self.assertEqual(
            (FakeSMTP.sent[-1]["To"], FakeSMTP.sent[-1]["Subject"]),
            ("hello@agentsee.work", "The Threads token needs a look"),
        )
        line = threads.upkeep(c, tenv, log=quiet)
        self.assertEqual(
            (tvault.value, threads._token["unsaved"], s["refreshes"]),
            ("LL2", None, 1),
            "the held token went to the vault first; no second refresh",
        )
        self.assertIn("valid to", line)
        row = threads.status(c)
        self.assertEqual(row["state"], "valid")
        self.assertTrue(row["refreshed_at"])
        self.assertEqual(len(FakeSMTP.sent), 1, "nothing more to say")
        # the mail at 13 days of grant, once a week at most
        s["grant_at"] = StubThreads.now() + 13 * 86400
        threads.record(c, warned_at=None)
        line = threads.upkeep(c, tenv, log=quiet)
        self.assertIn("grant to", line)
        self.assertEqual(len(FakeSMTP.sent), 2)
        self.assertIn("grant lapses", FakeSMTP.sent[-1].get_content())
        self.assertEqual(threads.status(c)["state"], "warned")
        threads.upkeep(c, tenv, log=quiet)
        self.assertEqual(len(FakeSMTP.sent), 2, "not again this week")
        # a token Meta no longer vouches for
        s["valid"] = False
        threads.record(c, warned_at=None)
        line = threads.upkeep(c, tenv, log=quiet)
        self.assertIn("consent must be given again", line)
        self.assertEqual(threads.status(c)["state"], "invalid")
        self.assertIn("no longer valid", FakeSMTP.sent[-1].get_content())
        s["valid"] = True
        srv.shutdown()

    def test_27_instagram(self):
        c = self.c()
        stub = http.server.HTTPServer(("127.0.0.1", 0), StubInstagram)
        threading.Thread(target=stub.serve_forever, daemon=True).start()
        self.addCleanup(stub.server_close)
        self.addCleanup(stub.shutdown)
        instagram.API, instagram.POLL = f"http://127.0.0.1:{stub.server_address[1]}", 0
        named = ledger.CONFIG.pop("instagram", None)  # config.json names the real account; here Meta is asked
        self.addCleanup(lambda: ledger.CONFIG.__setitem__("instagram", named))
        was = dict(plan.ACCOUNTS["instagram"])
        plan.ACCOUNTS["instagram"].update(adapter="instagram", assets=["episode", "clip"])  # on, with the grid
        self.addCleanup(lambda: plan.ACCOUNTS["instagram"].update(was))
        plan.plan(c, "ep9", "tester")  # the episode post the account now takes
        ienv = {"INSTAGRAM_APP_ID": "iid", "INSTAGRAM_APP_SECRET": "isec", "INSTAGRAM_TOKEN": "IGTOK", **self.menv}
        quiet = lambda s: None  # noqa: E731
        s = StubInstagram.state
        posts = c.execute("SELECT * FROM post WHERE episode='ep9' AND account='instagram' ORDER BY asset").fetchall()
        self.assertEqual([p["asset"] for p in posts], ["clip:01-the-point", "episode"])
        clip, ep = posts
        for p in posts:
            ledger.update_post(c, p["id"], status="planned", remote_id=None, permalink=None)
        posts = [ledger.post(c, p["id"]) for p in posts]
        self.assertEqual(ep["media"], "episode-art.jpg")
        self.assertIn("an Instagram reel of clips/01-the-point.mp4", instagram.describe(clip, None, None))
        self.assertIn("an Instagram image post of episode-art.jpg", instagram.describe(ep, None, None))
        self.assertEqual([r[1] for r in publish.run(c, posts, env=ienv, dry_run=True, log=quiet)], ["dry-run"] * 2)
        self.assertEqual([r[1] for r in publish.run(c, posts, env={}, log=quiet)], ["skipped-no-credentials"] * 2)
        # the Reel with its cover, the art on the grid: the account asked once, then the container, poll, publish
        res = publish.run(c, posts, env=ienv, who="tester", log=quiet)
        self.assertEqual([r[1] for r in res], ["published", "published"], res)
        reel = next(x for x in s["containers"].values() if x.get("media_type") == "REELS")
        image = next(x for x in s["containers"].values() if "image_url" in x)
        self.assertEqual(
            (reel["video_url"], reel["cover_url"], reel["share_to_feed"]),
            (MEDIA + "clips/01-the-point.mp4", MEDIA + "clips/01-the-point.jpg", "true"),
        )
        self.assertNotIn("thumb_offset", reel)
        self.assertIn("https://agentsee.work/p/e9igc01", reel["caption"])
        self.assertEqual((image["image_url"], image["alt_text"]), (MEDIA + "episode-art.jpg", "Nine: the episode art"))
        self.assertEqual(image["caption"], ep["text"])
        self.assertEqual(s["asked"], 1, "which account the token serves was asked once")
        row = ledger.credential(c, "instagram")
        self.assertEqual((row["who"], row["state"], row["note"]), (StubInstagram.IG, "valid", "@agentsee.work"))
        self.assertTrue(ledger.post(c, clip["id"])["permalink"].startswith("https://www.instagram.com/reel/R"))
        self.assertTrue(ledger.post(c, ep["id"])["permalink"].startswith("https://www.instagram.com/p/P"))
        self.assertEqual(s["polls"], 4, "two polls per container")
        e = ledger.episode(c, "ep9")
        self.assertIsNone(instagram.cover_for(c, e, {"files": {}}, "clips/01-the-point.mp4"), "no JPEG: first frame")
        self.assertEqual(instagram.cover_for(c, e, ledger.release(e), clip["media"]), MEDIA + "clips/01-the-point.jpg")
        # a container Meta cannot take, with Meta's subcode
        c.execute("DELETE FROM event WHERE what='publish:container' AND post=?", (clip["id"],))
        ledger.update_post(c, clip["id"], status="planned", remote_id=None, permalink=None)
        s["mode"] = "error"
        res = publish.run(c, [ledger.post(c, clip["id"])], env=ienv, log=quiet)
        self.assertEqual(res[0][1], "failed")
        self.assertIn("2207026", ledger.post(c, clip["id"])["last_error"])
        # not now, with Meta's estimate from the app-usage header
        ledger.update_post(c, clip["id"], status="planned")
        s["mode"] = "limit"
        res = publish.run(c, [ledger.post(c, clip["id"])], env=ienv, log=quiet)
        self.assertEqual(res[0][1], "held")
        until, why = publish.HELD.pop("instagram")
        wait = until - dt.datetime.now(dt.timezone.utc)
        self.assertTrue(dt.timedelta(minutes=11) < wait <= dt.timedelta(minutes=12), wait)
        self.assertIn("613", why)
        # the day's quota spent: a hold of a day
        s["quota"] = 100
        res = publish.run(c, [ledger.post(c, clip["id"])], env=ienv, log=quiet)
        self.assertEqual(res[0][1], "held")
        until, why = publish.HELD.pop("instagram")
        self.assertIn("100 of 100", why)
        self.assertTrue(until - dt.datetime.now(dt.timezone.utc) > dt.timedelta(hours=23))
        s["quota"] = 2
        # an account Meta restricts, and a token it refuses: both mark the record and say what to do
        for mode, code in (("restricted", "2207050"), ("bad-token", "190")):
            s["mode"] = mode
            res = publish.run(c, [ledger.post(c, clip["id"])], env=ienv, log=quiet)
            self.assertEqual(res[0][1], "failed", mode)
            err = ledger.post(c, clip["id"])["last_error"]
            self.assertIn(code, err)
            self.assertIn("app dashboard", err)
            self.assertEqual(ledger.credential(c, "instagram")["state"], "invalid")
            s["mode"] = None
            ledger.update_post(c, clip["id"], status="planned")
        line = instagram.upkeep(c, ienv, log=quiet)
        self.assertEqual(line, f"@agentsee.work (id {StubInstagram.IG}), token valid, no expiry")
        self.assertEqual(ledger.credential(c, "instagram")["state"], "valid")
        self.assertEqual(s["asked"], 1, "the account id came from the ledger")
        # a token whose login shared no asset: the account is found through the token's granular scopes instead
        ledger.set_credential(c, "instagram", who=None)
        instagram._account.clear()
        s["assigned"] = False
        self.assertEqual(instagram.account(c, ienv), {"id": StubInstagram.IG, "username": "agentsee.work"})
        self.assertEqual((s["asked"], ledger.credential(c, "instagram")["who"]), (2, StubInstagram.IG))
        ledger.set_credential(c, "instagram", who=None)
        instagram._account.clear()
        s["granular"] = []
        with self.assertRaises(publish.PublishError) as got:
            instagram.account(c, ienv)
        self.assertIn("names none in the token's granular scopes", str(got.exception))
        self.assertIn("instagram_content_publish", str(got.exception), "the permissions it does carry, for a look")
        self.assertIn('type USER for the app "AgentSee engine", issued 2025-11-06', str(got.exception))
        # config.json naming the account: the token reads it, which proves the asset is shared, and Meta is not
        # asked to name it
        ledger.CONFIG["instagram"] = {"account": StubInstagram.IG}
        self.assertEqual(instagram.account(c, ienv), {"id": StubInstagram.IG, "username": "agentsee.work"})
        self.assertEqual((s["asked"], ledger.credential(c, "instagram")["who"]), (3, StubInstagram.IG))
        self.assertEqual(
            json.loads(
                c.execute("SELECT detail FROM event WHERE what='instagram:account' ORDER BY id DESC").fetchone()[0]
            )["from"],
            "config.json",
        )
        instagram._account.clear()
        self.assertEqual(instagram.account(c, ienv)["id"], StubInstagram.IG, "from the row, which agrees with config")
        self.assertEqual(s["asked"], 3)
        instagram._account.clear()
        ledger.CONFIG["instagram"] = {"account": "999"}
        with self.assertRaises(publish.PublishError) as got:
            instagram.account(c, ienv)
        self.assertIn("reading the account 999 that config.json names", str(got.exception))
        del ledger.CONFIG["instagram"]
        instagram._account.clear()
        s["assigned"], s["granular"] = True, None
        instagram.account(c, ienv)
        # never twice: a retry whose container was published finds the post by its caption
        c.execute("DELETE FROM event WHERE what='publish:container' AND post=?", (clip["id"],))
        res = publish.run(c, [ledger.post(c, clip["id"])], env=ienv, log=quiet)
        self.assertEqual(res[0][1], "published", res)
        mid, n = ledger.post(c, clip["id"])["remote_id"], len(s["containers"])
        ledger.update_post(c, clip["id"], status="planned", remote_id=None, permalink=None)
        res = publish.run(c, [ledger.post(c, clip["id"])], env=ienv, log=quiet)
        self.assertEqual(res[0][1], "published", res)
        self.assertEqual((len(s["containers"]), ledger.post(c, clip["id"])["remote_id"]), (n, mid), "no new container")
        note = json.loads(
            c.execute("SELECT detail FROM event WHERE what='publish:published' ORDER BY id DESC").fetchone()[0]
        )["note"]
        self.assertIn("found by its caption", note)
        # a token Meta no longer honours: the upkeep says so and hello@ hears
        s["valid"] = False
        FakeSMTP.sent.clear()
        ledger.set_credential(c, "instagram", warned_at=None)
        line = instagram.upkeep(c, ienv, log=quiet)
        self.assertIn("invalid", line)
        self.assertEqual(ledger.credential(c, "instagram")["state"], "invalid")
        self.assertEqual(FakeSMTP.sent[-1]["Subject"], "The Instagram token needs a look")
        self.assertIn("app dashboard", FakeSMTP.sent[-1].get_content())
        s["valid"] = True
        instagram.upkeep(c, ienv, log=quiet)
        # the callback page Meta was given, and Health
        web.STATE["ledger"] = str(self.db)
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), web.App)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        wbase = f"http://127.0.0.1:{srv.server_address[1]}"
        os.environ.update(INSTAGRAM_APP_ID="iid", INSTAGRAM_APP_SECRET="isec", INSTAGRAM_TOKEN="IGTOK")
        self.addCleanup(
            lambda: [os.environ.pop(k) for k in ("INSTAGRAM_APP_ID", "INSTAGRAM_APP_SECRET", "INSTAGRAM_TOKEN")]
        )
        with urllib.request.urlopen(wbase + "/meta/instagram/callback", timeout=10) as r:
            self.assertEqual(r.status, 200)
            self.assertIn("Nothing to do here", r.read().decode())
        with urllib.request.urlopen(wbase + "/health", timeout=10) as r:
            body = r.read().decode()
        self.assertIn("Instagram token", body)
        self.assertIn("@agentsee.work", body)
        self.assertIn("token honoured by Meta", body)
        srv.shutdown()

    def test_28_meta_collect(self):
        c = self.c()
        quiet = lambda s: None  # noqa: E731
        tstub = http.server.HTTPServer(("127.0.0.1", 0), StubThreads)
        istub = http.server.HTTPServer(("127.0.0.1", 0), StubInstagram)
        for srv in (tstub, istub):
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            self.addCleanup(srv.server_close)
            self.addCleanup(srv.shutdown)
        threads.API = f"http://127.0.0.1:{tstub.server_address[1]}"
        instagram.API = f"http://127.0.0.1:{istub.server_address[1]}"
        named = ledger.CONFIG.pop("instagram", None)  # config.json names the real account; here Meta is asked
        self.addCleanup(lambda: ledger.CONFIG.__setitem__("instagram", named))
        was = {k: dict(plan.ACCOUNTS[k]) for k in ("threads", "instagram")}
        plan.ACCOUNTS["threads"]["adapter"] = "threads"
        plan.ACCOUNTS["instagram"]["adapter"] = "instagram"
        self.addCleanup(lambda: [plan.ACCOUNTS[k].update(v) for k, v in was.items()])
        env = {
            "THREADS_APP_ID": "tid",
            "THREADS_APP_SECRET": "tsec",
            "INSTAGRAM_APP_ID": "iid",
            "INSTAGRAM_APP_SECRET": "isec",
            "INSTAGRAM_TOKEN": "IGTOK",
            **self.menv,
        }
        th = {p["asset"]: p for p in c.execute("SELECT * FROM post WHERE episode='ep9' AND platform='threads'")}
        ig = {p["asset"]: p for p in c.execute("SELECT * FROM post WHERE episode='ep9' AND platform='instagram'")}
        self.assertTrue(th["clip:01-the-point"]["remote_id"] and ig["clip:01-the-point"]["remote_id"])
        # two posts made by hand: a pasted permalink, no id
        ledger.update_post(
            c, th["episode"]["id"], remote_id=None, permalink="https://www.threads.com/@agentsee.work/post/Pm1"
        )
        ledger.update_post(c, ig["episode"]["id"], remote_id=None, permalink="https://www.instagram.com/p/Pm2/")
        self.assertEqual(ledger.credential(c, "threads")["state"], "invalid", "as the last test left it")
        res = collect.run(c, only=["tokens", "threads", "instagram"], env=env, who="tester", log=quiet)
        self.assertEqual(ledger.credential(c, "threads")["state"], "valid", "the tokens source asked Meta first")
        self.assertFalse([v for v in res.values() if v.startswith("failed")], res)
        self.assertIn("threads: valid to", res["tokens"])
        self.assertIn("instagram: @agentsee.work", res["tokens"])
        self.assertIn("2 posts, the account, 1 links clicked, 1 matched by shortcode", res["threads"])
        self.assertIn("2 posts, the account (42 followers; the day's count not yet", res["instagram"])
        self.assertIn("1 matched by shortcode", res["instagram"])
        # Threads: the post's lifetime numbers, the account's day, the clicks on the post's short link
        m = collect.latest(c)
        clip = th["clip:01-the-point"]["id"]
        self.assertEqual(
            (m[clip]["views"]["now"], m[clip]["shares"]["now"], m[clip]["link_clicks"]["now"]), (120, 4, 9)
        )
        self.assertEqual(ledger.post(c, th["episode"]["id"])["remote_id"], "m1", "matched by the shortcode")
        self.assertEqual(m[th["episode"]["id"]]["likes"]["now"], 7)
        acct = collect.account_latest(c)
        self.assertEqual((acct["threads"]["followers_count"], acct["threads"]["views"]), (150, 40))
        # Instagram: the media's counts and its insights, a Reel's watch time, the account under a hundred followers
        reel = ig["clip:01-the-point"]["id"]
        self.assertEqual((m[reel]["likes"]["now"], m[reel]["views"]["now"], m[reel]["saved"]["now"]), (5, 500, 6))
        self.assertEqual((m[reel]["ig_reels_avg_watch_time"]["now"], m[reel]["reels_skip_rate"]["now"]), (8500, 0.31))
        self.assertNotIn("follows", m[reel])
        grid = ig["episode"]["id"]
        self.assertEqual(ledger.post(c, grid)["remote_id"], "m2", "matched by the shortcode")
        self.assertEqual((m[grid]["follows"]["now"], m[grid]["profile_visits"]["now"]), (1, 12))
        self.assertNotIn("reels_skip_rate", m[grid])
        self.assertEqual((acct["instagram"]["followers_count"], acct["instagram"]["reach"]), (42, 80))
        self.assertNotIn("follower_count", acct["instagram"])
        raw = c.execute("SELECT COUNT(*) FROM snapshot WHERE post=? AND raw IS NOT NULL", (reel,)).fetchone()[0]
        self.assertEqual(raw, 1, "the platform's answer kept once per read")
        # the screens
        title, body = web.reach_page(c)
        self.assertIn("Instagram Reels", body)
        self.assertIn("8.5 s", body)
        self.assertIn("Accounts", body)
        self.assertIn("150", body)
        # a token in trouble: its source says so and the run goes on; an adapter off, likewise
        ledger.set_credential(c, "threads", state="invalid", note="test")
        self.assertIn("skipped: the token is invalid", collect.threads(c, env, ledger.now(), quiet))
        ledger.set_credential(c, "threads", state="valid", note=None)
        plan.ACCOUNTS["instagram"]["adapter"] = "hand"
        self.assertEqual(collect.instagram(c, env, ledger.now(), quiet), "skipped: the Instagram adapter is off")
        self.assertEqual(collect.instagram(c, {}, ledger.now(), quiet), "skipped: the Instagram adapter is off")
        plan.ACCOUNTS["instagram"]["adapter"] = "instagram"
        self.assertEqual(collect.instagram(c, {}, ledger.now(), quiet), f"skipped: {instagram.NEEDS} not set")
        self.assertIn("skipped: INSTAGRAM_APP_ID", collect.tokens(c, {}, ledger.now(), quiet))

    def test_29_switch_on(self):
        """The accounts are on their adapters in accounts.json, and the backlog of cards nobody posted is skipped
        (AGE-134): a card past its day and a planned post past its day go, a published post and a future one stay."""
        self.assertEqual(
            (plan.ACCOUNTS["threads"]["adapter"], plan.ACCOUNTS["instagram"]["adapter"]), ("threads", "instagram")
        )
        self.assertEqual(plan.ACCOUNTS["instagram"]["assets"], ["episode", "clip"], "the episode on the grid")
        c = self.c()
        th = {p["asset"]: p for p in c.execute("SELECT * FROM post WHERE episode='ep9' AND platform='threads'")}
        ig = {p["asset"]: p for p in c.execute("SELECT * FROM post WHERE episode='ep9' AND platform='instagram'")}
        past, future = (
            "2026-10-20T09:00:00+01:00",
            (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=3)).isoformat(),
        )
        ledger.update_post(c, th["episode"]["id"], status="hand", scheduled_at=past)  # a card never pasted back
        ledger.update_post(c, ig["clip:01-the-point"]["id"], status="planned", scheduled_at=past)  # left behind
        ledger.update_post(c, ig["episode"]["id"], status="planned", scheduled_at=future)  # its day to come
        self.assertEqual(ledger.post(c, th["clip:01-the-point"]["id"])["status"], "published")
        rows = plan.skip_backlog(c, ["threads", "instagram"], who="tester", dry_run=True)
        self.assertEqual(sorted(p["id"] for p in rows), sorted([th["episode"]["id"], ig["clip:01-the-point"]["id"]]))
        self.assertEqual(ledger.post(c, th["episode"]["id"])["status"], "hand", "a dry run changes nothing")
        rows = plan.skip_backlog(c, ["threads", "instagram"], who="tester")
        self.assertEqual(len(rows), 2)
        self.assertEqual(ledger.post(c, th["episode"]["id"])["status"], "skipped")
        self.assertEqual(ledger.post(c, ig["clip:01-the-point"]["id"])["status"], "skipped")
        self.assertEqual(ledger.post(c, ig["episode"]["id"])["status"], "planned", "its day has not come")
        self.assertEqual(ledger.post(c, th["clip:01-the-point"]["id"])["status"], "published", "left alone")
        why = c.execute("SELECT detail FROM event WHERE what='skip:backlog' ORDER BY id DESC LIMIT 1").fetchone()[0]
        self.assertIn("nobody posted the card", why)
        self.assertEqual(plan.skip_backlog(c, ["threads", "instagram"], who="tester"), [], "nothing twice")
        self.assertEqual(plan.skip_backlog(c, ["instagram"], before="2026-10-01", dry_run=True), [], "before the day")

    def test_30_arrive(self):
        """A staged episode into the ledger with nobody at a shell (arrive.py): the archive listed and each staged
        record judged; off until a host turns it on; an episode ingested by hand adopted without a word; the
        arrival, its posts, its links and its mail; a number and a date followed while nothing is out, an edited
        post keeping its words; two numbers swapped in one pass; what is refused, what waits for a host and what
        is tried again; a guest's approval held against the ledger's, and told on the issue; the screens."""
        import arrive

        c = self.c()
        client = archive.Client(self.r2env)
        objs = FakeR2.state["objects"]
        pace, mail.PACE = mail.PACE, 0
        self.addCleanup(setattr, mail, "PACE", pace)
        arrive.LAST.clear()
        self.addCleanup(arrive.LAST.clear)
        kv, down = {}, []
        first = len(FakeSMTP.sent)
        fixture_release = json.loads((self.src / "release.json").read_text())
        quiet = lambda s: None  # noqa: E731
        sha = lambda b: hashlib.sha256(b).hexdigest()  # noqa: E731
        day = lambda n: (dt.date.today() + dt.timedelta(days=n)).isoformat()  # noqa: E731
        ago = lambda m: (dt.datetime.now(dt.timezone.utc) - dt.timedelta(minutes=m)).isoformat(timespec="seconds")  # noqa: E731
        subjects = lambda: [m["Subject"] for m in FakeSMTP.sent[first:]]  # noqa: E731
        mailed = lambda: FakeSMTP.sent[-1].get_content()  # noqa: E731
        ids = lambda slug: [p["link_id"] for p in arrive.posts(c, slug)]  # noqa: E731
        by = lambda slug: {(p["account"], p["asset"]): p for p in arrive.posts(c, slug)}  # noqa: E731

        def put(link_id, value):
            if down:
                raise RuntimeError("KV answered 503: try later")
            kv[link_id] = value

        def look(**kw):
            found = arrive.look(c, client, "tester", put, self.menv, log=quiet, **kw)
            return found, {r["slug"]: r for r in found["results"]}

        def press(what, slug=None):
            return arrive.act(c, what, slug, "james@example.com", client=client, put=put, env=self.menv, log=quiet)

        def stage(slug, number, title, at, release=DAY0, approved=True, **more):
            """An episode approved and staged: the two records in the archive, hashed as tools/stage.py hashes them."""
            r = json.loads(json.dumps(fixture_release))
            r["slug"] = slug
            r["episode"].update(
                number=str(number),
                title=title,
                slug=slug,
                guid=f"g-{slug}",
                date=release,
                release=release,
                url=f"https://agentsee.work/podcast/{slug}/",
                media_url=f"https://media.agentsee.work/podcast/{slug}/",
                approved={
                    "by": "Tester",
                    "at": "2026-11-20T09:00:00",
                    "release": release,
                    "number": str(number),
                    **more,
                },
            )
            if not approved:
                del r["episode"]["approved"]
            after = (dt.date.fromisoformat(release) + dt.timedelta(days=1)).isoformat()
            r["plan"] = [
                {"asset": "episode", "day": 0, "date": release},
                {"asset": "clip:01-the-point", "day": 1, "date": after},
            ]
            raw = json.dumps(r).encode()
            staged = {
                "slug": slug,
                "at": at,
                "approved": {},
                "media": {},
                "archive": {f"episodes/{slug}/out/release.json": {"sha256": sha(raw), "state": "uploaded"}},
            }
            client.put_bytes(f"episodes/{slug}/out/release.json", raw, "application/json")
            client.put_bytes(f"episodes/{slug}/out/staged.json", json.dumps(staged).encode(), "application/json")
            return r

        def restage9(digest):
            """ep9's staged record as test 14 archived it, naming a release.json of this hash; the fixture's
            names none."""
            s = json.loads((self.src / "staged.json").read_text())
            s["archive"]["episodes/ep9/out/release.json"] = {"sha256": digest, "state": "uploaded"}
            client.put_bytes("episodes/ep9/out/staged.json", json.dumps(s).encode(), "application/json")

        # off by default: a look only says what it would do, and a dry run writes nothing at all
        self.assertFalse(arrive.on(c))
        stage("arr-a", 31, "Arrive A", "2026-11-20T10:00:00")
        restage9("0" * 64)  # a stage under way: the record names a release.json the archive does not hold yet
        FakeR2.state["requests"].clear()
        found, res = look(dry_run=True)
        self.assertGreater(FakeR2.state["requests"].count(("GET", "")), 1, "the listing's continuation is walked")
        self.assertEqual((found["staged"], found["on"]), (2, False), "ep9 and arr-a; a review alone is not staged")
        self.assertEqual((res["arr-a"]["state"], res["arr-a"]["why"]), ("waiting", "automatic arrival is off"))
        self.assertEqual(res["ep9"]["state"], "failed")
        self.assertIn("is not the one staged.json names", res["ep9"]["why"])
        self.assertEqual((arrive.arrival(c, "arr-a"), arrive.LAST), (None, {}))

        # a real look keeps its answer and tells the hosts once; a failure this young is not worth a mail
        look()
        self.assertEqual(arrive.arrival(c, "arr-a")["state"], "waiting")
        self.assertIsNone(ledger.episode(c, "arr-a"))
        self.assertEqual(subjects(), ["Episode 31, Arrive A is staged and waiting for you"])
        self.assertEqual(FakeSMTP.sent[-1]["To"], mail.settings()["copy_to"])
        self.assertIn("automatic arrival is off", mailed())
        look()
        self.assertEqual(len(subjects()), 1, "one note per answer per staging")
        self.assertIn("Turned on, it would bring in: <b>arr-a (Arrive A)</b>", arrive.panel(c, "t"))

        # an episode ingested and planned by hand, at this staging, is adopted without a word
        was, n9 = ledger.episode(c, "ep9"), len(arrive.posts(c, "ep9"))
        restage9(sha(objs["episodes/ep9/out/release.json"]["body"]))
        res = look()[1]
        self.assertEqual((res["ep9"]["state"], res["ep9"]["quiet"]), ("in", True))
        self.assertEqual(
            (ledger.episode(c, "ep9")["ingested_at"], len(arrive.posts(c, "ep9"))), (was["ingested_at"], n9)
        )
        self.assertEqual(len(subjects()), 1)
        self.assertNotIn("ep9", look()[1], "settled: a staged record with the same ETag is not read again")

        # a host turns it on, and the pass that follows brings arr-a in: ingested, planned, linked, told
        said = press("auto/on")
        self.assertTrue(arrive.on(c))
        e = ledger.episode(c, "arr-a")
        self.assertEqual((e["number"], e["staged_at"], e["approved_by"]), ("31", "2026-11-20T10:00:00", "Tester"))
        n = len(arrive.posts(c, "arr-a"))
        self.assertGreater(n, 5)
        self.assertEqual(
            said,
            f"Automatic arrival is on. arr-a is in ({n} posts planned, {n} links pushed), and nothing of it is sent "
            "until its plan is confirmed",
        )
        self.assertEqual(
            (self.data / "episodes" / "arr-a" / "out" / "release.json").read_bytes(),
            objs["episodes/arr-a/out/release.json"]["body"],
            "the record as the archive holds it, where plan and the adapters look",
        )
        self.assertTrue(all(i.startswith("e31") and i in kv for i in ids("arr-a")), ids("arr-a"))
        self.assertEqual(arrive.stage(c, e), '<a href="/episodes/arr-a">to confirm</a>')
        self.assertEqual(subjects()[-1], "Episode 31, Arrive A is in: confirm its plan")
        for part in (
            "brought it in by itself",
            f"Posts     {n} planned\n",
            f"Links     {n} short links pushed",
            "still yours to merge",
            "Nothing of it is sent anywhere until a host confirms its plan: no upload, no post, no card.",
            "/episodes/arr-a",
        ):
            self.assertIn(part, mailed())
        self.assertEqual(look()[0]["results"], [], "in, and nothing staged since")

        # arrived, it is planned and nothing more: none of its posts is the publisher's until a host confirms the
        # plan, and then its uploads are, at once, and the rest on their days
        far = (dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=400)).isoformat()
        mine = lambda rows, slug: {(p["account"], p["asset"]) for p in rows if p["episode"] == slug}  # noqa: E731
        self.assertEqual((e["confirmed_at"], e["confirmed_by"]), (None, None))
        self.assertEqual(
            mine(publish.due(c, far, include_late=True), "arr-a"), set(), "an upload, a timed post, a card"
        )
        self.assertEqual(
            arrive.confirm(c, "arr-a", "james@example.com", staged="2026-11-20T10:00:00"),
            "The plan of arr-a is confirmed: the publisher takes its posts from the next minute",
        )
        taken, late = publish.split(c)
        self.assertEqual(mine(taken, "arr-a"), {("youtube", "episode"), ("youtube", "clip:01-the-point")})
        self.assertEqual(mine(late, "arr-a"), set())
        self.assertEqual(len(mine(publish.due(c, far, include_late=True), "arr-a")), n)
        self.assertEqual(arrive.stage(c, ledger.episode(c, "arr-a")), "planned, links pushed")

        # staged again with another number and day while nothing is out: every post follows, an edited one keeps
        # its words and takes the new link
        d12 = day(12)
        xe = by("arr-a")["x", "episode"]
        ledger.update_post(c, xe["id"], "james@example.com", text="My own words. " + plan.short(xe["link_id"]))
        ledger.event(c, "edit:text", "james@example.com", post=xe["id"], episode="arr-a")
        stage("arr-a", 32, "Arrive A, moved", "2026-11-20T12:00:00", release=d12)
        self.assertEqual(look()[1]["arr-a"]["state"], "in")
        e = ledger.episode(c, "arr-a")
        self.assertEqual((e["number"], e["release"], e["title"]), ("32", d12, "Arrive A, moved"))
        self.assertEqual(len(arrive.posts(c, "arr-a")), n, "none made twice")
        self.assertTrue(all(i.startswith("e32") and i in kv for i in ids("arr-a")), ids("arr-a"))
        a = by("arr-a")
        self.assertEqual(a["x", "episode"]["text"], "My own words. " + plan.short("e32xe"))
        self.assertIn("Arrive A, moved", a["bluesky", "episode"]["text"])
        self.assertEqual(
            (a["x", "episode"]["scheduled_at"], a["x", "clip:01-the-point"]["scheduled_at"]),
            (ledger.at(d12, "09:00"), ledger.at(day(13), "09:00")),
        )
        self.assertEqual(subjects()[-1], "Episode 32, Arrive A, moved was staged again: confirm its plan again")
        for part in (
            "Number    31 became 32",
            f"Date      {DAY0} became {d12}",
            "1 edited post(s) kept their words",
            "written again from the new record",
            "moved to the plan's new day",
            f"Posts     {n} planned, 0 of them new",
            "Its plan had been confirmed. It was staged again with none of its posts out, so that word is gone",
            "/episodes/arr-a",
        ):
            self.assertIn(part, mailed())
        # what a host confirmed is not what is staged now, and none of it had gone: the word is taken back
        self.assertEqual((e["confirmed_at"], e["confirmed_by"]), (None, None))
        held = c.execute("SELECT who, detail FROM event WHERE what='confirm:held' AND episode='arr-a'").fetchall()
        self.assertEqual(
            [(h["who"], json.loads(h["detail"])["confirmed_by"], json.loads(h["detail"])["why"]) for h in held],
            [("tester", "james@example.com", "staged again with none of its posts out")],
        )
        self.assertEqual(mine(publish.due(c, far, include_late=True), "arr-a"), set())
        self.assertEqual(arrive.stage(c, e), '<a href="/episodes/arr-a">to confirm</a>')

        # two episodes swapping numbers go in one pass, and e32… is never two posts'
        stage("arr-b", 33, "Arrive B", "2026-11-20T10:30:00")
        self.assertEqual(look()[1]["arr-b"]["state"], "in")
        stage("arr-a", 33, "Arrive A, moved", "2026-11-20T13:00:00", release=d12)
        stage("arr-b", 32, "Arrive B", "2026-11-20T13:30:00")
        res = look()[1]
        self.assertEqual((res["arr-a"]["state"], res["arr-b"]["state"]), ("in", "in"))
        self.assertEqual((ledger.episode(c, "arr-a")["number"], ledger.episode(c, "arr-b")["number"]), ("33", "32"))
        self.assertTrue(all(i.startswith("e33") and i in kv for i in ids("arr-a")), ids("arr-a"))
        self.assertTrue(all(i.startswith("e32") and i in kv for i in ids("arr-b")), ids("arr-b"))
        self.assertEqual(by("arr-a")["x", "episode"]["text"], "My own words. " + plan.short("e33xe"))

        # a number that is another episode's is refused; a host sets it aside, and puts it back
        stage("arr-c", 9, "Arrive C", "2026-11-20T14:00:00")
        res = look()[1]
        self.assertEqual((res["arr-c"]["state"], res["arr-c"]["why"]), ("refused", "episode number 9 is ep9's"))
        self.assertIsNone(ledger.episode(c, "arr-c"))
        self.assertEqual(subjects()[-1], "Episode 9, Arrive C was not brought in")
        sent = len(subjects())
        self.assertEqual(press("aside", "arr-c"), "arr-c is set aside until it is staged again")
        self.assertNotIn("arr-c", look()[1])
        self.assertIn("set aside", arrive.panel(c, "t"))
        self.assertEqual(press("back", "arr-c"), "arr-c is back on the list")
        self.assertEqual(look()[1]["arr-c"]["state"], "refused")
        self.assertEqual(len(subjects()), sent, "the same refusal is not mailed twice")
        with self.assertRaises(ValueError):
            press("bring", "arr-a")  # it is in: nothing is waiting for anyone
        with self.assertRaises(ValueError):
            press("aside", "nope")

        # once a post is out the number and the date are frozen; the words of what is left still follow. A post
        # is out only after a host's word, and that word stays when the episode is staged again
        arrive.confirm(c, "arr-b", "james@example.com")
        gone = by("arr-b")["x", "episode"]
        ledger.update_post(c, gone["id"], "tester", status="published", published_at=ledger.now())
        stage("arr-b", 34, "Arrive B", "2026-11-20T15:00:00")
        res = look()[1]
        self.assertEqual(res["arr-b"]["state"], "refused")
        self.assertIn("1 of its posts is out as episode 32", res["arr-b"]["why"])
        self.assertIn("frozen", res["arr-b"]["why"])
        self.assertEqual(ledger.episode(c, "arr-b")["number"], "32")
        self.assertEqual(subjects()[-1], "Episode 34, Arrive B was not brought in")
        stage("arr-b", 32, "Arrive B, retitled", "2026-11-20T15:30:00")
        self.assertEqual(look()[1]["arr-b"]["state"], "in")
        b = by("arr-b")
        self.assertEqual(
            (b["x", "episode"]["text"], ledger.episode(c, "arr-b")["title"]), (gone["text"], "Arrive B, retitled")
        )
        self.assertIn("Arrive B, retitled", b["bluesky", "episode"]["text"], "what has not gone is written again")
        self.assertEqual(subjects()[-1], "Episode 32, Arrive B, retitled was staged again")
        self.assertEqual(ledger.episode(c, "arr-b")["confirmed_by"], "james@example.com", "a post is out: it stays")
        self.assertIn("Its plan stays confirmed, so the publisher goes on with what has not gone out.", mailed())
        self.assertIsNone(c.execute("SELECT 1 FROM event WHERE what='confirm:held' AND episode='arr-b'").fetchone())
        left = mine(publish.due(c, far, include_late=True), "arr-b")
        self.assertEqual(len(left), len(b) - 1, "all but the one that is out are still the publisher's")
        self.assertNotIn(("x", "episode"), left)

        # a release time that has passed waits for a host's word, which is for that staging alone; staged again
        # after its release, it plans nothing new
        stage("arr-d", 35, "Arrive D", "2026-11-20T16:00:00", release=day(-1))
        res = look()[1]
        self.assertEqual(res["arr-d"]["state"], "waiting")
        self.assertIn("has passed", res["arr-d"]["why"])
        self.assertEqual(subjects()[-1], "Episode 35, Arrive D is staged and waiting for you")
        said = press("bring", "arr-d")
        self.assertIn("arr-d is in (", said)
        self.assertNotIn("arr-c", said, "the button's sentence is about its own episode")
        nd = len(arrive.posts(c, "arr-d"))
        self.assertGreater(nd, 5)
        c.execute("DELETE FROM post WHERE id=?", (arrive.posts(c, "arr-d")[-1]["id"],))
        stage("arr-d", 35, "Arrive D", "2026-11-20T16:30:00", release=day(-1))
        self.assertEqual(look()[1]["arr-d"]["state"], "waiting", "the host's word was for the staging before")
        self.assertIn("arr-d is in (", press("bring", "arr-d"))
        self.assertEqual(len(arrive.posts(c, "arr-d")), nd - 1)
        self.assertEqual(subjects()[-1], "Episode 35, Arrive D was staged again: confirm its plan")
        self.assertIn("already released, so no new posts were planned", mailed())

        # a plan nobody has confirmed with its release under a day away, or passed: red on Health, and said once
        # more, once for each wait, and not on the heels of the mail that asked
        hence = lambda h: (dt.datetime.now(dt.timezone.utc) + dt.timedelta(hours=h)).isoformat(timespec="seconds")  # noqa: E731
        chase = lambda: arrive.chase(c, self.menv, log=quiet)  # noqa: E731
        self.assertEqual(
            [arrive.soon({"release_at": hence(h)}) for h in (-1, 23, 25)], [True, True, False], "a day is the line"
        )
        self.assertEqual([u["slug"] for u in arrive.unconfirmed(c)], ["arr-d", "arr-a"], "soonest release first")
        self.assertEqual(
            arrive.confirm_health(c),
            '<span class="error">1 not confirmed with the release under 24 hours away or passed: '
            '<a href="/episodes/arr-d">arr-d</a></span>; 2 waiting in all',
        )
        sent = len(subjects())
        self.assertEqual(chase(), [], "it came in a moment ago, and that mail asked")
        c.execute("UPDATE event SET at=? WHERE episode='arr-d' AND what='ingest'", (ago(31),))
        self.assertEqual(chase(), ["arr-d"])
        self.assertEqual(subjects()[sent:], ["Episode 35, Arrive D is not confirmed, and its release has passed"])
        self.assertEqual(FakeSMTP.sent[-1]["To"], mail.settings()["copy_to"])
        for part in (
            "arr-d is in the ledger and planned, and no host has confirmed its plan.",
            "Nothing of it is sent until one of you confirms",
            "This is the only reminder.",
            "/episodes/arr-d",
        ):
            self.assertIn(part, mailed())
        self.assertEqual((chase(), chase()), ([], []))
        self.assertEqual(len(subjects()), sent + 1, "once for the wait, however many minutes pass")
        arrive.confirm(c, "arr-d", "james@example.com")
        self.assertEqual(arrive.confirm_health(c), '1 waiting for a host: <a href="/episodes/arr-a">arr-a</a>')
        self.assertEqual(chase(), [], "confirmed: nothing to chase")
        arrive.hold(c, "arr-d", "james@example.com")
        at = ledger.episode(c, "arr-d")["release_at"]
        c.execute("UPDATE episode SET release_at=? WHERE slug='arr-d'", (hence(23),))
        self.assertEqual(chase(), [], "held a moment ago: the host who held it knows")
        c.execute("UPDATE event SET at=? WHERE episode='arr-d' AND what='confirm:held'", (ago(31),))
        self.assertEqual((chase(), chase()), (["arr-d"], []), "a hold begins another wait, said once too")
        self.assertEqual(
            subjects()[sent + 1 :], ["Episode 35, Arrive D is not confirmed, and its release is under a day away"]
        )
        c.execute("UPDATE episode SET release_at=? WHERE slug='arr-d'", (hence(25),))
        self.assertEqual(arrive.confirm_health(c).split(":")[0], "2 waiting for a host", "over a day away: not red")
        c.execute("UPDATE episode SET release_at=? WHERE slug='arr-d'", (at,))

        # approved with the guests' gate waived: a host brings it in, or sets it aside
        stage("arr-e", 36, "Arrive E", "2026-11-20T17:00:00", waived="the guest is travelling")
        res = look()[1]
        self.assertEqual(res["arr-e"]["state"], "waiting")
        self.assertIn("waived (the guest is travelling)", res["arr-e"]["why"])
        press("aside", "arr-e")

        # staged and not approved
        stage("arr-f", 37, "Arrive F", "2026-11-20T17:30:00", approved=False)
        res = look()[1]
        self.assertEqual((res["arr-f"]["state"], res["arr-f"]["why"]), ("refused", "the staged record is not approved"))

        # a guest's episode: the approval it was approved with is the archive's, and the one this engine took
        gid = c.execute("SELECT id FROM guest WHERE name='Ada Lovelace'").fetchone()[0]
        akey = f"guests/{gid}/episodes/ada-engines/approval.json"
        signed = objs[akey]["body"]
        rec = json.loads(signed)
        g = {
            "id": gid,
            "name": "Ada Lovelace",
            "approval": akey,
            "sha256": sha(signed),
            "at": rec["at"],
            "round": rec["review"]["round"],
        }
        jobs = c.execute("SELECT COALESCE(MAX(id), 0) FROM linear_job").fetchone()[0]

        def ada(minute, **kw):
            stage("ada-engines", 38, "Ada, on engines", f"2026-11-21T10:{minute:02d}:00", guests=[{**g, **kw}])
            return look()[1]["ada-engines"]

        c.execute("UPDATE episode_review SET round=? WHERE guest=? AND slug='ada-engines'", (g["round"] + 1, gid))
        r = ada(0)
        self.assertEqual(r["state"], "refused")
        self.assertIn("and the review is at round", r["why"])
        c.execute("UPDATE episode_review SET round=? WHERE guest=? AND slug='ada-engines'", (g["round"], gid))
        r = ada(1, sha256="0" * 64)
        self.assertEqual(r["state"], "refused")
        self.assertIn("is not the one the episode was approved with", r["why"])
        r = ada(2, id="zzzzzzzz")
        self.assertEqual(r["state"], "refused")
        self.assertIn("cannot know", r["why"])
        altered = json.dumps({**rec, "at": "2026-01-01T00:00:00+00:00"}).encode()
        objs[akey]["body"] = altered
        r = ada(3, sha256=sha(altered))
        self.assertEqual(r["state"], "refused")
        self.assertIn("does not match the one this engine recorded", r["why"])
        objs[akey]["body"] = signed
        self.assertIsNone(ledger.episode(c, "ada-engines"))
        self.assertEqual(ada(4)["state"], "in")
        self.assertEqual(ledger.episode(c, "ada-engines")["number"], "38")
        self.assertEqual(subjects()[-1], "Episode 38, Ada, on engines is in: confirm its plan")
        told = c.execute("SELECT * FROM linear_job WHERE id > ? AND kind='arrived' ORDER BY id", (jobs,)).fetchall()
        self.assertEqual(
            [(j["guest"], json.loads(j["args"])["issue"]) for j in told],
            [(gid, "AGE-73")] * 4,
            "three refusals and the arrival on her issue; the guest nobody knows has none",
        )
        self.assertIn("is in", json.loads(told[-1]["args"])["text"])
        fake = FakeLinear()
        fake.issues.update(self.linear_made)
        linear.post = fake
        linear.vault = FakeVault("lr1", item="Linear podcast token")
        linear._token.update(access=None, until=0.0, unsaved=None)
        lenv = {"LINEAR_CLIENT_ID": "lcid", "LINEAR_CLIENT_SECRET": "lcs", "LINEAR_REFRESH_TOKEN": "lr1"}
        self.assertGreaterEqual(linear.drain(c, lenv, log=quiet), 4)
        self.assertEqual(fake.comments[-1][0], "AGE-73")
        self.assertIn("Episode 38, Ada, on engines is in", fake.comments[-1][1])

        # KV says no: the episode is in and planned, only its links are tried again, and it is said once, after
        # half an hour; the links go whatever the switch says
        down.append(1)
        sent = len(subjects())
        stage("arr-g", 39, "Arrive G", "2026-11-21T11:00:00")
        res = look()[1]
        self.assertEqual(res["arr-g"]["state"], "unlinked")
        self.assertIn("KV answered 503", res["arr-g"]["why"])
        e = ledger.episode(c, "arr-g")
        self.assertGreater(len(arrive.posts(c, "arr-g")), 5)
        self.assertIn("links not pushed", arrive.stage(c, e))
        self.assertIn('<a href="/episodes/arr-g">to confirm</a>', arrive.stage(c, e))
        self.assertEqual(len(subjects()), sent, "too young to be worth a mail")
        self.assertIn("refused or failing", arrive.health(c))
        c.execute("UPDATE arrival SET since=? WHERE slug='arr-g'", (ago(31),))
        look()
        self.assertEqual(subjects()[sent:], ["Episode 39, Arrive G is in without its short links"])
        self.assertIn("None goes out until a host confirms its plan (https://", mailed())
        look()
        self.assertEqual(len(subjects()), sent + 1, "the only note about it")
        arrive.switch(c, False, "tester")
        down.clear()
        res = look()[1]
        self.assertEqual(res["arr-g"]["state"], "in", "only the links were left, and those are not the switch's")
        self.assertTrue(all(i.startswith("e39") and i in kv for i in ids("arr-g")), ids("arr-g"))
        self.assertEqual(subjects()[sent + 1 :], ["Episode 39, Arrive G is in: confirm its plan"])

        # the plan's panel counts as the publisher will: what it says before the word is what a run takes after.
        # An upload past its time goes public at once; a timed post over six hours late is left for a person
        g = arrive.posts(c, "arr-g")
        kept = {p["id"]: p["scheduled_at"] for p in g}
        has = lambda p, name: getattr(publish.adapter(p["account"]), name, name == "SENDS")  # noqa: E731
        up = [p for p in g if has(p, "SCHEDULES")]
        cards = [p for p in g if not has(p, "SENDS")]
        timed = [p for p in g if has(p, "SENDS") and not has(p, "SCHEDULES")]
        self.assertEqual((len(up), len(cards) > 1, len(timed) > 3), (2, True, True))
        for p, h in [(up[0], -1), (timed[0], -7), (timed[1], -1)] + [(p, 72) for p in up[1:] + timed[2:]]:
            ledger.update_post(c, p["id"], scheduled_at=hence(h))
        html = arrive.plan_panel(c, ledger.episode(c, "arr-g"), "tok")
        for part in (
            "Nothing is sent until a host confirms it",
            "<dt>Episode</dt><dd>39, Arrive G</dd>",
            '<a href="https://agentsee.work/podcast/arr-g/"',
            "YouTube takes 2 uploads now, 1 of them private until their times.",
            f"{len(timed) - 2} posts go out by themselves from ",
            f"{len(cards)} cards for a person to post come up on By hand, each on its day.",
            "Public at once, not private: 1 upload at or past the time set, or within 15 minutes of it.",
            "Sent within a minute of confirming: 1 post past the time set by less than 6 hours.",
            "Not sent: 1 post more than 6 hours past the time set.",
            "text, time and skip can still be changed below before confirming",
            'action="/episodes/arr-g/confirm"',
            'name="_t" value="tok"',
            'name="staged" value="2026-11-21T11:00:00"',
            "Confirm the plan</button>",
        ):
            self.assertIn(part, html)
        for part in ("The release time has passed.", "Hold the plan", "Already out"):
            self.assertNotIn(part, html)
        self.assertIn("The release time has passed.", arrive.plan_panel(c, ledger.episode(c, "arr-d"), "tok"))
        arrive.confirm(c, "arr-g", "james@example.com")
        of = lambda rows: {p["id"] for p in rows if p["episode"] == "arr-g"}  # noqa: E731
        taken, late = publish.split(c)
        self.assertEqual(of(taken), {up[0]["id"], up[1]["id"], timed[1]["id"]}, "both uploads, and the hour-late post")
        self.assertEqual(of(late), {timed[0]["id"]}, "seven hours late: under Late on By hand, as the panel said")
        html = arrive.plan_panel(c, ledger.episode(c, "arr-g"), "tok")
        for part in (
            "Confirmed by james@example.com",
            "What a platform already has stays there",
            'action="/episodes/arr-g/hold"',
            "Hold the plan</button>",
        ):
            self.assertIn(part, html)
        self.assertNotIn("Confirm the plan", html)
        arrive.hold(c, "arr-g", "james@example.com")
        self.assertEqual(of(publish.due(c, include_late=True)), set())
        for i, at in kept.items():
            ledger.update_post(c, i, scheduled_at=at)
        # what waits is held to the numbers too: off, a pass still refuses what it would refuse when on
        self.assertEqual((res["arr-c"]["state"], res["arr-c"]["why"]), ("refused", "episode number 9 is ep9's"))
        self.assertIn("Nothing is waiting on the switch", arrive.panel(c, "t"))
        waits = [
            {"slug": s, "number": n, "state": "waiting"} for s, n in (("arr-a", "39"), ("arr-g", "33"), ("new", "38"))
        ]
        arrive.settle(c, waits, "waiting")
        self.assertEqual([w["state"] for w in waits], ["waiting", "waiting", "refused"], "a swap would go; 38 is Ada's")
        self.assertEqual(waits[2]["why"], "episode number 38 is ada-engines's")

        # a staged record that leaves the archive leaves nothing waiting
        del objs["episodes/arr-f/out/staged.json"]
        look()
        self.assertIsNone(arrive.arrival(c, "arr-f"))

        # one pass at a time, and the worker's is due every ten minutes
        with arrive.LOCK:
            self.assertEqual(press("look"), "A look is running already; reload in a moment")
        self.assertFalse(arrive.due())
        arrive.LAST["at"] = ago(11)
        self.assertTrue(arrive.due())

        # the screens
        web.STATE["ledger"] = str(self.db)
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), web.App)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        def get(path):
            try:
                with urllib.request.urlopen(base + path, timeout=10) as r:
                    return r.status, dict(r.headers), r.read().decode(errors="replace")
            except urllib.error.HTTPError as e:
                with e:
                    return e.code, dict(e.headers), e.read().decode(errors="replace")

        def post(path, token=web.CSRF):
            data = urllib.parse.urlencode({"_t": token}).encode()
            req = urllib.request.Request(base + path, data=data, method="POST")
            try:
                with urllib.request.build_opener(NoRedirect).open(req, timeout=10) as r:
                    return r.status, urllib.parse.unquote_plus(r.headers.get("Location") or "")
            except urllib.error.HTTPError as e:
                with e:
                    return e.code, urllib.parse.unquote_plus(e.headers.get("Location") or "")

        with unittest.mock.patch.object(archive, "Client", lambda env=None: client):  # the engine's own pass
            st, h, body = get("/episodes")
            self.assertEqual(st, 200)
            for part in (
                "Arrivals",
                "Automatic arrival is <b>off</b>",
                "Look now",
                "Put it back",
                "Bring it in",
                "In the ledger",
                "planned, links pushed",
                "arr-c",
            ):
                self.assertIn(part, body)
            self.assertEqual(post("/episodes/arr-e/back"), (303, "/episodes?msg=arr-e is back on the list"))
            self.assertEqual(arrive.arrival(c, "arr-e")["state"], "waiting")
            with unittest.mock.patch("sys.stdout", new_callable=io.StringIO) as logged:  # the pass tells the log
                st, to = post("/episodes/look")
            self.assertEqual(st, 303)
            self.assertIn("arr-c was refused", to)
            self.assertIn("arrive: arr-c: refused: episode number 9 is ep9's", logged.getvalue())
            self.assertEqual(post("/episodes/nope/bring")[0], 400)
            self.assertEqual(post("/episodes/look", "stale")[0], 403)
            self.assertIn("Hello there", get("/episodes?msg=Hello+there")[2])
            self.assertIn("Episode arrivals", get("/health")[2])
            # the plans that wait: on the list, on Health (arr-d was released yesterday), and not on By hand
            body = get("/episodes")[2]
            for slug in ("arr-a", "arr-d", "arr-g", "ada-engines"):
                self.assertIn(f'<a href="/episodes/{slug}">to confirm</a>', body)
            for slug in ("ep9", "arr-b"):
                self.assertNotIn(f'<a href="/episodes/{slug}">to confirm</a>', body)
            body = get("/health")[2]
            self.assertIn("Plans to confirm", body)
            self.assertIn(
                '<span class="error">1 not confirmed with the release under 24 hours away or passed: '
                '<a href="/episodes/arr-d">arr-d</a></span>; 4 waiting in all',
                body,
            )
            late = [
                p for p in arrive.posts(c, "arr-d") if publish.fate_of(p, dt.datetime.now(dt.timezone.utc)) == "late"
            ]
            self.assertTrue(late, "arr-d has timed posts more than six hours past, and nobody confirmed it")
            body = get("/due")[2]
            self.assertNotIn("Past their time, not sent", body)
            for p in late:
                self.assertNotIn(f'href="/posts/{p["id"]}"', body)
        srv.shutdown()

        # no credentials, and an archive that cannot be listed
        found = arrive.look(c, None, env={}, log=quiet)
        self.assertIn("not set", found["skipped"])
        self.assertTrue(arrive.sentence(found).startswith("Not looked: "))
        nowhere = archive.Client({**self.r2env, "R2_ENDPOINT": "http://127.0.0.1:9"})
        found = arrive.look(c, nowhere, env={}, log=quiet)
        self.assertTrue(found["error"].startswith("the archive could not be listed: "), found["error"])

        # the commands by hand say why, and leave the stopping to the command line
        with self.assertRaises(ingest.IngestError):
            ingest.read("nope", self.data / "nowhere")
        with self.assertRaises(plan.PlanError):
            plan.draft(c, "nope")

    def test_31_media(self):
        """An episode staged to the archive alone (stage.py without --media) waits for a host to publish its
        public files (media.py): the wait and its button; each file read from the archive, checked and put with
        its type, its hash and the cache header; nothing but what the release record hashed; a file already
        there with other bytes left alone without "replace"; a guest's approval held against the ledger's; the
        same files staged again needing no second word, changed ones needing one; nothing ever deleted."""
        import arrive
        import media

        c = self.c()
        client = archive.Client(self.r2env)
        shelf = media.client({**self.r2env, "R2_MEDIA_BUCKET": "media-test"})
        objs = FakeR2.state["objects"]
        pace, mail.PACE = mail.PACE, 0
        self.addCleanup(setattr, mail, "PACE", pace)
        arrive.LAST.clear()
        self.addCleanup(arrive.LAST.clear)
        kv = {}
        quiet = lambda s: None  # noqa: E731
        sha = lambda b: hashlib.sha256(b).hexdigest()  # noqa: E731
        on_host = lambda slug: sorted(k for k in objs if k.startswith(f"media-test/podcast/{slug}/"))  # noqa: E731
        first = {"episode.mp3": b"the mp3", "clips/01-the-point.mp4": b"the clip", "episode.mp4": b"the video"}

        def press(what, slug, **kw):
            return arrive.act(
                c,
                what,
                slug,
                "james@example.com",
                shelf=shelf,
                client=client,
                put=kv.__setitem__,
                env=self.menv,
                log=quiet,
                **kw,
            )

        def stage(slug, number, at, files=first, by="engine", public=None, **more):
            """Approved and staged as stage.py does without --media: every file in the archive, the public ones
            listed for the engine, none of them on the media host."""
            r = json.loads((self.src / "release.json").read_text())
            r["slug"] = slug
            r["episode"].update(
                number=str(number),
                title=f"Media {number}",
                slug=slug,
                guid=f"g-{slug}",
                date=DAY1,
                release=DAY1,
                url=f"https://agentsee.work/podcast/{slug}/",
                media_url=f"https://media.agentsee.work/podcast/{slug}/",
                approved={"by": "Tester", "at": "2026-12-01T09:00:00", "release": DAY1, "number": str(number), **more},
            )
            archived = {}
            for name, body in files.items():
                r["files"][name] = {**r["files"].get(name, {}), "bytes": len(body), "sha256": sha(body)}
                ctype = "audio/mpeg" if name.endswith(".mp3") else "video/mp4"
                client.put_bytes(f"episodes/{slug}/out/{name}", body, ctype)
                archived[f"episodes/{slug}/out/{name}"] = {"sha256": sha(body), "state": "put"}
            raw = json.dumps(r).encode()
            archived[f"episodes/{slug}/out/release.json"] = {"sha256": sha(raw), "state": "put"}
            names = public if public is not None else [n for n in files if n != "episode.mp4"]
            staged = {
                "slug": slug,
                "at": at,
                "approved": {},
                "archive": archived,
                "media": {
                    n: {
                        "url": f"https://media.agentsee.work/podcast/{slug}/{n}",
                        "sha256": sha(files[n]) if n in files else "0" * 64,
                        "state": "archived",
                    }
                    for n in names
                },
            }
            if by:
                staged["media_by"] = by
            client.put_bytes(f"episodes/{slug}/out/release.json", raw, "application/json")
            client.put_bytes(f"episodes/{slug}/out/staged.json", json.dumps(staged).encode(), "application/json")

        def looked(slug):
            found = arrive.look(c, client, "tester", kv.__setitem__, self.menv, log=quiet)
            return next((r for r in found["results"] if r["slug"] == slug), None)

        # staged to the archive alone: it waits for the files whatever the switch says, and the row has the button
        arrive.switch(c, True, "tester")
        stage("med-a", 51, "2026-12-02T10:00:00")
        res = looked("med-a")
        self.assertEqual((res["state"], res["why"]), ("waiting", media.WAIT))
        self.assertIsNone(ledger.episode(c, "med-a"))
        self.assertEqual(on_host("med-a"), [])
        self.assertIn("Episode 51, Media 51 is staged and waiting for you", [m["Subject"] for m in FakeSMTP.sent])
        panel = arrive.panel(c, "t")
        self.assertIn('action="/episodes/med-a/publish"', panel)
        self.assertIn('name="replace"', panel)
        self.assertNotIn("/episodes/med-a/bring", panel, "bringing it in is not the answer to this wait")
        with self.assertRaises(ValueError):
            arrive.allow(c, "nope", "tester")
        arrive.allow(c, "med-a", "tester")  # a host's "bring it in" by another road does not get past the files
        self.assertEqual(looked("med-a")["why"], media.WAIT)

        # a host publishes: the public files and no others, as the archive holds them, and the pass brings it in
        said = press("publish", "med-a")
        self.assertTrue(
            said.startswith("med-a's public files are on the media host: 2 put, 0 already there. med-a is in ("), said
        )
        self.assertEqual(
            on_host("med-a"),
            ["media-test/podcast/med-a/clips/01-the-point.mp4", "media-test/podcast/med-a/episode.mp3"],
            "the video stays in the archive",
        )
        mp3 = objs["media-test/podcast/med-a/episode.mp3"]
        self.assertEqual(
            (mp3["body"], mp3["type"], mp3["meta"], mp3["cache"]),
            (b"the mp3", "audio/mpeg", {"sha256": sha(b"the mp3")}, "public, max-age=86400"),
        )
        self.assertEqual(ledger.episode(c, "med-a")["number"], "51")
        ev = c.execute("SELECT who, detail FROM event WHERE episode='med-a' AND what='media:published'").fetchall()
        self.assertEqual(len(ev), 1)
        detail = json.loads(ev[0]["detail"])
        self.assertEqual((ev[0]["who"], detail["put"], detail["unchanged"]), ("james@example.com", 2, 0))

        # the same files staged again need no second word; pressed anyway, nothing is put twice
        stage("med-a", 51, "2026-12-02T11:00:00")
        self.assertEqual(looked("med-a")["state"], "in")
        FakeR2.state["requests"].clear()
        self.assertIn("0 put, 2 already there", press("publish", "med-a"))
        self.assertFalse([r for r in FakeR2.state["requests"] if r[0] == "PUT" and r[1].startswith("media-test/")])

        # a changed file needs the word again, and is not written over what is public without "replace"
        stage("med-a", 51, "2026-12-02T12:00:00", files={**first, "episode.mp3": b"another mp3"})
        self.assertEqual(looked("med-a")["why"], media.WAIT)
        said = press("publish", "med-a")
        self.assertIn("were not published", said)
        self.assertIn("with other bytes (episode.mp3). Nothing was put. Tick replace", said)
        self.assertEqual(objs["media-test/podcast/med-a/episode.mp3"]["body"], b"the mp3")
        self.assertIn("1 replaced", press("publish", "med-a", replace=True))
        self.assertEqual(objs["media-test/podcast/med-a/episode.mp3"]["body"], b"another mp3")
        self.assertEqual(ledger.episode(c, "med-a")["staged_at"], "2026-12-02T12:00:00")

        # what the engine will not put: a file the release record did not hash, a path out of the episode's
        # folder, bytes in the archive that are not the ones staged, an unapproved record, a stage under way
        stage("med-b", 52, "2026-12-02T10:00:00", public=["episode.mp3", "extra.bin"])
        self.assertIn("extra.bin is not the file the release record hashed", press("publish", "med-b"))
        stage("med-b", 52, "2026-12-02T10:01:00", public=["../med-a/episode.mp3"])
        self.assertIn("will not put", press("publish", "med-b"))
        stage("med-b", 52, "2026-12-02T10:02:00")
        client.put_bytes("episodes/med-b/out/episode.mp3", b"swapped in the archive", "audio/mpeg")
        self.assertIn("does not match the sha256", press("publish", "med-b"))
        self.assertNotIn("media-test/podcast/med-b/episode.mp3", objs)
        stage("med-b", 52, "2026-12-02T10:03:00")
        s = json.loads(objs["episodes/med-b/out/staged.json"]["body"])
        s["archive"]["episodes/med-b/out/release.json"]["sha256"] = "0" * 64
        client.put_bytes("episodes/med-b/out/staged.json", json.dumps(s).encode(), "application/json")
        self.assertIn("a stage is under way", press("publish", "med-b"))
        stage("med-b", 52, "2026-12-02T10:04:00", by=None)
        self.assertIn("nothing is left to do", press("publish", "med-b"))
        self.assertIn("is not staged", press("publish", "med-nowhere"))
        self.assertTrue(
            c.execute("SELECT COUNT(*) FROM event WHERE episode='med-b' AND what='media:refused'").fetchone()[0]
        )

        # a guest's approval is held against this engine's own before anything is put
        stage("med-c", 53, "2026-12-02T10:00:00", guests=[{"id": "0" * 8, "name": "Nobody", "sha256": "0" * 64}])
        self.assertIn(
            "Nobody's approval (guests/00000000/episodes/med-c/approval.json) is not in the archive",
            press("publish", "med-c"),
        )
        self.assertEqual(on_host("med-c"), [])

        # nothing is ever deleted, and the media bucket's name must be given
        self.assertFalse([r for r in FakeR2.state["requests"] if r[0] == "DELETE"])
        with self.assertRaisesRegex(media.MediaError, "R2_MEDIA_BUCKET is not set"):
            media.client(self.r2env)

    def test_32_tidy(self):
        """A copy fetched from the archive leaves the data dir once every post that carries it has gone to its
        platform, been done by hand or been skipped (archive.tidy): not while one still waits, not a file the
        archive does not hold, not a file no post carries; a stopped download's .part only when the process starts."""
        c = self.c()
        d = archive.out_dir("ep9")
        video, clip = "episode.mp4", "clips/01-the-point.mp4"
        for name in (video, clip):
            self.assertTrue(c.execute("SELECT 1 FROM post WHERE episode='ep9' AND media=?", (name,)).fetchone(), name)
        c.execute("BEGIN")
        self.addCleanup(c.execute, "ROLLBACK")

        def put(*names):
            for name in names:
                (d / name).parent.mkdir(parents=True, exist_ok=True)
                (d / name).write_bytes(b"0123456789")

        def posts(name, status):
            c.execute("UPDATE post SET status=? WHERE episode='ep9' AND media=?", (status, name))

        def held(name, archived):
            c.execute("UPDATE deliverable SET archived=? WHERE episode='ep9' AND name=?", (archived, name))

        said = []
        put(video, clip, "transcript.txt", "episode.mp4.part")
        held(video, 1)
        held(clip, 1)
        posts(video, "scheduled")
        posts(clip, "published")
        one = c.execute("SELECT id FROM post WHERE episode='ep9' AND media=? LIMIT 1", (clip,)).fetchone()["id"]
        for waiting in archive.WAITING:  # one post of the clip's still to go: the clip stays, whichever way it waits
            c.execute("UPDATE post SET status=? WHERE id=?", (waiting, one))
            put(video)
            self.assertEqual(archive.tidy(c, "tester", log=said.append), 10, waiting)
            self.assertFalse((d / video).exists())
            self.assertTrue((d / clip).exists(), waiting)
        self.assertIn("ep9/episode.mp4 removed, 10 bytes", said[0])
        self.assertTrue((d / "transcript.txt").exists(), "no post carries it")
        self.assertTrue((d / "episode.mp4.part").exists(), "a download may be under way")
        ev = c.execute("SELECT who, detail FROM event WHERE what='tidy' AND episode='ep9' ORDER BY id DESC").fetchone()
        self.assertEqual((ev["who"], json.loads(ev["detail"])), ("tester", {"removed": {video: 10}}))

        # a file the archive does not hold is the only copy this machine can reach
        put(video)
        held(video, 0)
        self.assertEqual(archive.tidy(c, "tester"), 0)
        self.assertTrue((d / video).exists())
        held(video, 1)

        # by hand, skipped, with the platform: all gone; and when the process starts, the .part with them
        for i, status in enumerate(("hand", "skipped", "scheduled", "published")):
            c.execute("UPDATE post SET status=? WHERE id=?", (status, one))
            put(clip)
            self.assertEqual(archive.tidy(c, "tester", parts=(i == 0)), 30 if i == 0 else 10, status)
            self.assertFalse((d / clip).exists(), status)
        self.assertFalse((d / video).exists())
        self.assertFalse((d / "episode.mp4.part").exists())
        self.assertEqual(archive.tidy(c, "tester", parts=True), 0, "nothing left to remove")


class FakeS3:
    """boto3's S3 client as tools/stage.py reads and writes a record with it, over the objects the fake R2
    holds: the workstation's tools and the engine then look at one archive."""

    class exceptions:
        class ClientError(Exception):
            def __init__(self, status):
                super().__init__(status)
                self.response = {"ResponseMetadata": {"HTTPStatusCode": status}, "Error": {}}

    def get_object(self, Bucket, Key):
        o = FakeR2.state["objects"].get(Key)
        if not o:
            raise self.exceptions.ClientError(404)
        return {"Body": io.BytesIO(o["body"])}

    def put_object(self, Bucket, Key, Body, ContentType=None, Metadata=None):
        FakeR2.state["objects"][Key] = {"body": Body, "type": ContentType, "meta": Metadata or {}}


class ReviewsTest(unittest.TestCase):
    """A review is a guest's and an episode's (AGE-166), on a ledger of its own: a ledger made before carries
    its reviews over by itself; an episode approved under the old paths still stages and arrives, before and
    after its records are carried to the episode's folder; two episodes under review for one guest leave
    each other alone, and the first arrives after the second is sent for review and approved; the office
    with one review is as it was, and with two it lists them."""

    # The table as the schema made it before AGE-166: one review to a guest.
    BEFORE = (
        "CREATE TABLE IF NOT EXISTS review ("
        "guest TEXT PRIMARY KEY REFERENCES guest(id) ON DELETE CASCADE, slug TEXT NOT NULL, round INTEGER NOT NULL, "
        "record TEXT NOT NULL, release TEXT, seen_at TEXT NOT NULL, fetched_at TEXT NOT NULL)"
    )

    @classmethod
    def setUpClass(cls):
        import arrive
        import progress
        import remind
        import review

        cls.arrive, cls.progress, cls.remind, cls.review = arrive, progress, remind, review
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.root = pathlib.Path(cls.tmp.name)
        cls.db = cls.root / "ledger.sqlite"
        cls.r2 = http.server.HTTPServer(("127.0.0.1", 0), FakeR2)
        threading.Thread(target=cls.r2.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.r2.server_close)
        cls.addClassCleanup(cls.r2.shutdown)
        cls.client = archive.Client(
            {
                "R2_ACCOUNT_ID": "acct",
                "R2_ARCHIVE_BUCKET": "archive-test",
                "AWS_ACCESS_KEY_ID": "AKID",
                "AWS_SECRET_ACCESS_KEY": "secret",
                "R2_ENDPOINT": f"http://127.0.0.1:{cls.r2.server_address[1]}",
            }
        )
        patch = unittest.mock.patch.object(archive, "Client", lambda env=None: cls.client)
        patch.start()
        cls.addClassCleanup(patch.stop)
        mail.SMTP = FakeSMTP
        cls.menv = {"MAIL_USER": "office", "MAIL_PASSWORD": "office-pass"}
        was = {k: os.environ.get(k) for k in ("ENGINE_DATA", "ENGINE_USER", *cls.menv)}
        os.environ.update(cls.menv, ENGINE_DATA=str(cls.root / "data"), ENGINE_USER="james@agentsee.work")
        cls.addClassCleanup(
            lambda: [os.environ.pop(k, None) if v is None else os.environ.__setitem__(k, v) for k, v in was.items()]
        )
        pace, mail.PACE = mail.PACE, 0
        cls.addClassCleanup(setattr, mail, "PACE", pace)
        cls.release = json.loads((fixture(cls.root) / "release.json").read_text())
        c = ledger.connect(cls.db)
        cls.addClassCleanup(c.close)
        cls.conn = c
        arrive.switch(c, True, "tester")  # automatic arrival on: an episode that clears the checks comes in
        # tools/stage.py by file, as FaceTest loads it: its `release` is the tools' own while it is loaded.
        tools = pathlib.Path(__file__).resolve().parent.parent / "tools"

        def load(name, file=None):
            spec = importlib.util.spec_from_file_location(name, tools / (file or f"{name}.py"))
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            cls.addClassCleanup(sys.modules.pop, name, None)
            spec.loader.exec_module(module)
            return module

        load("eplib")
        engines = sys.modules.get("release")
        try:
            sys.modules["release"] = load("tools_release", "release.py")
            cls.stage = load("stage")
        finally:
            if engines is not None:
                sys.modules["release"] = engines
            else:
                sys.modules.pop("release", None)
        cls.office = load("office")
        cls.s3 = FakeS3()

    # ── the made-up guests, rounds and episodes ──
    def guest(self, name):
        c = self.conn
        g = guests.create(c, name, f"{name.split()[0].lower()}@example.com", None, "tester")
        now = ledger.now()
        c.execute(
            "UPDATE guest SET state='claimed', claimed_at=?, signed_at=?, signed_version=1 WHERE id=?",
            (now, now, g["id"]),
        )
        guests.mirror(c, g["id"])  # guest.json, which the workstation reads first
        return guests.guest(c, g["id"])

    def episode(self, slug):
        """An episode's folder as the workstation has it, less the media: the edit a round is hashed from."""
        d = self.root / "episodes" / slug
        (d / "out").mkdir(parents=True, exist_ok=True)
        (d / "edl.json").write_text(json.dumps({"items": [{"slug": slug}]}))
        (d / "chapters.json").write_text(json.dumps([{"title": slug}]))
        return d

    def put_round(self, g, slug, rnd=1, old=False, title=None):
        """A round put up for review, as `episode.py review` leaves it: the record in the archive for the guest
        (where it goes now, or `old`, where it went before AGE-166), the round's release.json, and
        out/review.json on the workstation. Returns the record."""
        d = self.episode(slug)
        doc = {
            "slug": slug,
            "round": rnd,
            "at": "2026-12-29T10:00:00",
            "number": None,
            "title": title or f"An episode ({slug})",
            "guests": [g["id"]],
            "edit": {n: self.stage.sha256_of(d / n) for n in ("edl.json", "chapters.json")},
            "files": {"episode.mp4": "a" * 64, "clips/01-one.mp4": "b" * 64, "captions.srt": "c" * 64},
            "changed": [],
        }
        (d / "out" / "review.json").write_text(json.dumps(doc, indent=1))
        key = f"guests/{g['id']}/review.json" if old else self.stage.guest_key(g["id"], slug, "review.json")
        self.stage.put_json(self.s3, "archive-test", key, doc)
        rel = {
            "episode": {"title": doc["title"]},
            "clips": [{"index": 1, "slug": "one", "title": "One", "file": "clips/01-one.mp4"}],
        }
        self.stage.put_json(self.s3, "archive-test", f"episodes/{slug}/review/release.json", rel)
        srt = f"1\n00:00:01,000 --> 00:00:02,500\nSaid in {slug}.\n"
        self.client.put_bytes(f"episodes/{slug}/review/captions.srt", srt.encode(), "text/plain")
        return doc

    def sign(self, g, slug, rnd=1):
        """The guest's approval of the round in hand of one episode."""
        form = {
            "slug": slug,
            "round": str(rnd),
            "name": g["name"],
            "agree": "yes",
            "use-1": "yes",
            "signature": "data:image/png;base64," + base64.b64encode(test_png()).decode(),
        }
        return self.review.approve(self.conn, g, form, "203.0.113.9", "a phone")[0]

    def hosts_approve(self, g, slug):
        for host in ("James", "Abrar"):
            self.review.approve_as_host(
                self.conn, g, slug, host, f"{host.lower()}@agentsee.work", "203.0.113.1", "a desk"
            )

    def gate(self, g, slug):
        """What `episode.py approve` and `stage` read and decide on the workstation: the guests' records, why
        they would refuse (nothing, when they would not), and the guest as approve writes them into the
        approved record, which is what the arrival is given."""
        cfg = {"slug": slug, "guests": [g["id"]]}
        found = self.stage.guests_of(cfg, self.s3, "archive-test")
        hosts = self.stage.hosts_of(cfg, self.s3, "archive-test")
        why = self.stage.unapproved(found, self.root / "episodes" / slug, cfg, hosts)
        one = found[0]
        approved = {
            "id": one["id"],
            "name": one["name"],
            "approval": one["approval_key"],
            "sha256": one["approval_sha256"],
            "at": (one["approval"] or {}).get("at"),
            "round": ((one["approval"] or {}).get("review") or {}).get("round"),
        }
        return one, why, approved

    def arrives(self, slug, number, approved, at="2026-12-30T10:00:00"):
        """The episode approved and staged with this guest's approval, and the engine's look at the archive:
        the state it came to, and why."""
        c, sha = self.conn, lambda b: hashlib.sha256(b).hexdigest()  # noqa: E731
        release = (dt.date.today() + dt.timedelta(days=10 + number)).isoformat()
        r = json.loads(json.dumps(self.release))
        r["slug"] = slug
        r["episode"].update(
            number=str(number),
            title=f"Episode {number}",
            slug=slug,
            guid=f"g-{slug}",
            date=release,
            release=release,
            url=f"https://agentsee.work/podcast/{slug}/",
            media_url=f"https://media.agentsee.work/podcast/{slug}/",
            approved={"by": "Tester", "at": at, "release": release, "number": str(number), "guests": [approved]},
        )
        after = (dt.date.fromisoformat(release) + dt.timedelta(days=1)).isoformat()
        r["plan"] = [
            {"asset": "episode", "day": 0, "date": release},
            {"asset": "clip:01-the-point", "day": 1, "date": after},
        ]
        raw = json.dumps(r).encode()
        staged = {
            "slug": slug,
            "at": at,
            "approved": {},
            "media": {},
            "archive": {f"episodes/{slug}/out/release.json": {"sha256": sha(raw), "state": "uploaded"}},
        }
        self.client.put_bytes(f"episodes/{slug}/out/release.json", raw, "application/json")
        self.client.put_bytes(f"episodes/{slug}/out/staged.json", json.dumps(staged).encode(), "application/json")
        found = self.arrive.look(c, self.client, "tester", lambda link, value: None, self.menv, log=lambda s: None)
        res = {x["slug"]: x for x in found["results"]}.get(slug) or {}
        return res.get("state"), res.get("why")

    def cli(self, *args):
        """engine.py as the box runs it, in a fresh interpreter, on this ledger and the fake archive: what it
        printed, by line."""
        entry = pathlib.Path(__file__).resolve().parent / "engine.py"
        env = {
            **os.environ,
            "R2_ACCOUNT_ID": "acct",
            "R2_ARCHIVE_BUCKET": "archive-test",
            "AWS_ACCESS_KEY_ID": "AKID",
            "AWS_SECRET_ACCESS_KEY": "secret",
            "R2_ENDPOINT": self.client.endpoint,
        }
        r = subprocess.run(
            [sys.executable, str(entry), "--ledger", str(self.db), *args],
            capture_output=True,
            text=True,
            timeout=60,
            env=env,
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout.splitlines()

    def body_of(self, key):
        return FakeR2.state["objects"][key]["body"]

    # ── the ledger ──
    def test_1_a_ledger_made_before_carries_its_reviews_over_by_itself(self):
        """The engine starting on a ledger whose reviews are one to a guest: the rows are carried into
        episode_review as they are and the old table goes, once; opening it again changes nothing. The same
        happens for a ledger restored from an older snapshot, which is such a file. And for a deploy rolled
        back: the engine from before makes its table again and fills it, and this code, started again,
        carries what it wrote without writing over what episode_review holds, and drops the table again."""
        review = self.review
        path = self.root / "before.sqlite"
        c = ledger.connect(path)
        ada = guests.create(c, "Ada Lovelace", "ada@example.com", None, "tester")["id"]
        alan = guests.create(c, "Alan Kay", "alan@example.com", None, "tester")["id"]
        c.execute("DROP TABLE episode_review")  # back to the shape it had
        c.execute(self.BEFORE)
        rec, rel = json.dumps({"slug": "ep11", "round": 1}, sort_keys=True), json.dumps({"clips": []})
        c.execute(
            "INSERT INTO review (guest, slug, round, record, release, seen_at, fetched_at) VALUES (?,?,?,?,?,?,?)",
            (ada, "ep11", 1, rec, rel, "2026-12-29T15:00:00+00:00", "2026-12-30T09:00:00+00:00"),
        )
        c.close()

        def tables(c):
            return {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}

        def rekeyed(c):
            return [json.loads(r[0]) for r in c.execute("SELECT detail FROM event WHERE what='ledger:reviews:rekeyed'")]

        c = ledger.connect(path)  # the engine starting on it
        self.addCleanup(c.close)
        self.assertIn("episode_review", tables(c))
        self.assertNotIn("review", tables(c), "the old table is gone, which is what makes it run once")
        row = review.current(c, ada, "ep11")
        self.assertEqual(
            (row["guest"], row["slug"], row["round"], row["record"], row["release"], row["seen_at"], row["fetched_at"]),
            (ada, "ep11", 1, rec, rel, "2026-12-29T15:00:00+00:00", "2026-12-30T09:00:00+00:00"),
            "carried as it was: its round, its record, when it was first seen",
        )
        self.assertEqual(rekeyed(c), [{"carried": 1}])
        pk = [r[1] for r in sorted(c.execute("PRAGMA table_info(episode_review)"), key=lambda r: r[5]) if r[5]]
        self.assertEqual(pk, ["guest", "slug"], "a review is a guest's and an episode's")
        c2 = ledger.connect(path)
        self.addCleanup(c2.close)
        self.assertEqual(rekeyed(c2), [{"carried": 1}], "opening it again carries nothing")
        # a second episode for the same guest sits beside the first, which the old key refused
        c.execute(
            "INSERT INTO episode_review (guest, slug, round, record, seen_at, fetched_at) VALUES (?,?,?,?,?,?)",
            (ada, "ep11-1", 1, "{}", ledger.now(), ledger.now()),
        )
        self.assertEqual([r["slug"] for r in review.of_guest(c, ada)], ["ep11", "ep11-1"])
        # rolled back and forward: what this code holds stands, what the old engine saw meanwhile is carried
        c.execute("UPDATE episode_review SET round=2 WHERE guest=? AND slug='ep11'", (ada,))
        c.execute(self.BEFORE)
        for gid, slug, rnd in ((ada, "ep11", 1), (alan, "ep12", 3)):
            c.execute(
                "INSERT INTO review (guest, slug, round, record, seen_at, fetched_at) VALUES (?,?,?,?,?,?)",
                (gid, slug, rnd, "{}", ledger.now(), ledger.now()),
            )
        c3 = ledger.connect(path)
        self.addCleanup(c3.close)
        self.assertNotIn("review", tables(c3))
        self.assertEqual(review.current(c3, ada, "ep11")["round"], 2, "not written over by an older row")
        self.assertEqual(review.current(c3, alan, "ep12")["round"], 3)
        self.assertEqual(rekeyed(c3), [{"carried": 1}, {"carried": 1}])
        c3.execute("DELETE FROM guest WHERE id=?", (alan,))
        self.assertEqual(review.of_guest(c3, alan), [], "a guest's reviews go with the guest")

    # ── the old paths ──
    def test_2_an_episode_approved_under_the_old_paths_still_stages_and_arrives(self):
        """Records laid out as they were before AGE-166, one to a guest straight under guests/<id>/: the round
        is read into the ledger from there; approve and stage on the workstation find the approval there and
        are cleared; the arrival holds it against the ledger's and brings the episode in. Carried over
        (`engine.py reviews --carry`), the copies are the same bytes, a second run changes nothing, and the
        same approved record still stages and arrives."""
        review, c, objs = self.review, self.conn, FakeR2.state["objects"]
        g = self.guest("Grace Hopper")
        gid = g["id"]
        self.put_round(g, "old-ep", old=True)
        rows = review.fetch(c, g)
        self.assertEqual([(r["slug"], r["round"]) for r in rows], [("old-ep", 1)], "read from guests/<id>/review.json")
        review.add_note(c, g, "old-ep", "Lovely.", "0:10")
        a = self.sign(g, "old-ep")
        self.hosts_approve(g, "old-ep")
        # what the engine wrote then sat one to a guest: put it back there, as the archive holds such a guest's
        new = {n: review.key(gid, "old-ep", n) for n in ("approval.json", "approval.html", "notes.json")}
        old = {n: review.old_key(gid, n) for n in new}
        for n in new:
            objs[old[n]] = objs.pop(new[n])
        self.assertEqual(self.client.list(f"guests/{gid}/episodes/")[0], [], "nothing under the episode's folder")
        signed = objs[old["approval.json"]]["body"]

        one, why, approved = self.gate(g, "old-ep")
        self.assertEqual(why, [], "approve and stage are cleared by the records where they were")
        self.assertEqual(
            (one["approval_key"], one["approval_sha256"], one["approval"]["review"]["slug"]),
            (old["approval.json"], hashlib.sha256(signed).hexdigest(), "old-ep"),
        )
        self.assertEqual([r["n"] for r in one["notes"]["rounds"]], [1])
        self.assertEqual(approved["approval"], f"guests/{gid}/approval.json", "the record names where it was read")
        self.arrive.check_guest(c, self.client, "old-ep", approved)  # no Verdict
        self.assertEqual(self.arrives("old-ep", 61, approved), ("in", None), "it arrives")
        self.assertEqual(ledger.episode(c, "old-ep")["number"], "61")

        # an approval of another episode, sitting where there was one to a guest, is none of this one's
        self.episode("another-ep")
        _, why, _ = self.gate(g, "another-ep")
        self.assertEqual(
            why,
            [
                f"Grace Hopper ({gid}) has not approved: no guests/{gid}/episodes/another-ep/approval.json in the archive"
            ],
        )

        # carried over: a dry run says what it would do and writes nothing; then the copies, the same bytes
        before = set(objs)
        said = self.cli("reviews")  # the command a host runs on the box: what the ledger holds
        mine = next(ln for ln in said if gid in ln)
        self.assertRegex(
            mine, rf"^  {gid}  Grace Hopper +old-ep +round 1  seen \S+  approved \S+ +hosts: James, Abrar$"
        )
        self.assertRegex(said[-1], r"^\d+ review\(s\), one to a guest and an episode$")
        said = self.cli("reviews", "--carry", "--dry-run")
        self.assertIn(f"  guests/{gid}/approval.json -> {new['approval.json']}: would be copied (round 1)", said)
        self.assertRegex(
            said[-1],
            r"^\d+ would be copied, \d+ already there, 0 left alone; the old files stay where they were; "
            r"dry run, nothing written$",
        )
        self.assertEqual(set(objs), before, "the command's dry run writes nothing")
        lines, n = review.carry(c, dry_run=True)
        mine = [ln for ln in lines if gid in ln]
        self.assertEqual(set(objs), before, "a dry run writes nothing")
        self.assertEqual(len(mine), 4)
        self.assertIn(f"  guests/{gid}/approval.json -> {new['approval.json']}: would be copied (round 1)", mine)
        lines, n = review.carry(c)
        self.assertGreaterEqual(n["copied"], 4)
        for name in ("approval.json", "approval.html"):
            self.assertEqual(objs[new[name]]["body"], objs[old[name]]["body"], f"{name}: the same bytes")
        self.assertEqual(objs[old["approval.json"]]["body"], signed, "the old file stays, as it was")
        self.assertEqual(
            objs[review.key(gid, "old-ep", "review.json")]["body"], objs[f"guests/{gid}/review.json"]["body"]
        )
        notes = json.loads(objs[new["notes.json"]]["body"])
        self.assertEqual((notes["guest"], notes["slug"], [r["n"] for r in notes["rounds"]]), (gid, "old-ep", [1]))
        said = self.cli("reviews", "--carry")  # the command again, after the carry: nothing left to do
        self.assertRegex(said[-1], r"^0 copied, \d+ already there, 0 left alone; the old files stay where they were$")
        again, n2 = review.carry(c)
        self.assertEqual((n2["copied"], n2["left"]), (0, 0), "a second run changes nothing")
        self.assertTrue(all("already there" in ln for ln in again if gid in ln))
        self.assertEqual(
            json.loads(c.execute("SELECT detail FROM event WHERE what='review:carried'").fetchone()[0])["copied"],
            n["copied"],
        )
        one, why, moved = self.gate(g, "old-ep")
        self.assertEqual(
            (why, one["approval_key"], one["approval_sha256"]), ([], new["approval.json"], approved["sha256"])
        )
        self.arrive.check_guest(c, self.client, "old-ep", approved)  # approved before the carry, checked after
        self.arrive.check_guest(c, self.client, "old-ep", moved)
        self.assertEqual(self.arrives("old-ep", 61, moved, at="2026-12-31T10:00:00"), ("in", None), "and again")
        self.assertEqual(review.fetch(c, g)[0]["round"], 1, "the round is the same one from either place")
        self.assertEqual(a["id"], review.approval(c, gid, slug="old-ep")["id"])
        # a folder that holds another record is left alone, and the carry says so
        objs[new["approval.json"]]["body"] = b'{"another": true}'
        lines, n3 = review.carry(c)
        self.assertEqual(n3["left"], 1)
        self.assertIn(
            f"  guests/{gid}/approval.json -> {new['approval.json']}: left alone: the episode's folder holds "
            "another, which stands",
            lines,
        )
        objs[new["approval.json"]]["body"] = signed

    # ── two at once ──
    def test_3_two_episodes_under_review_for_one_guest_leave_each_other_alone(self):
        """The failure this was built for: a guest's first episode approved and waiting to arrive, and a second
        sent for review. Each has its own round, notes, approval and hosts' approvals; the second is announced
        by itself; approving it changes no byte of the first's approval; and the first still arrives, after
        the second was sent for review, after it was approved, and after it went to another round."""
        review, c, objs = self.review, self.conn, FakeR2.state["objects"]
        g = self.guest("Katherine Johnson")
        gid = g["id"]
        self.put_round(g, "ep40-1", title="Orbits, part one")
        sent = len(FakeSMTP.sent)
        found = guests.rounds(c)
        self.assertEqual(found.get("error"), None)
        self.assertIn("Katherine Johnson", found["told"])
        to_guest = next(m for m in FakeSMTP.sent[sent:] if m["To"] == "katherine@example.com")
        self.assertIn(f"\n    https://{guests.HOST}/review\n", to_guest.get_content(), "one review: the address it had")
        review.add_note(c, g, "ep40-1", "The first one is right.", "")
        first = self.sign(g, "ep40-1")
        self.hosts_approve(g, "ep40-1")
        one, why, approved = self.gate(g, "ep40-1")
        self.assertEqual((why, one["approval_key"]), ([], f"guests/{gid}/episodes/ep40-1/approval.json"))
        signed = self.body_of(one["approval_key"])

        # the second is sent for review before the first has arrived
        self.put_round(g, "ep40-2", title="Orbits, part two")
        sent = len(FakeSMTP.sent)
        found = guests.rounds(c)
        self.assertEqual((found["rounds"], found["told"]), (1, ["Katherine Johnson"]), "only the new one waits")
        mails = [m for m in FakeSMTP.sent[sent:] if m["To"] == "katherine@example.com"]
        self.assertEqual(len(mails), 1)
        self.assertIn("Orbits, part two", mails[0].get_content().replace("\n", " "))
        self.assertIn(
            f"\n    https://{guests.HOST}/review?e=ep40-2\n", mails[0].get_content(), "which one, now there are two"
        )
        to_hosts = FakeSMTP.sent[-1].get_content()
        self.assertIn(f"/guests/{gid}/review?e=ep40-2", to_hosts)
        self.assertEqual(guests.rounds(c)["told"], [], "said once")
        self.assertEqual([(r["slug"], r["round"]) for r in review.of_guest(c, gid)], [("ep40-1", 1), ("ep40-2", 1)])
        self.assertEqual([r["slug"] for r in review.waiting(c, gid)], ["ep40-2"])
        self.assertEqual(review.address(c, gid, "ep40-2"), "/review?e=ep40-2")
        self.assertEqual(
            review.address(c, gid, "ep40-2", host=True, anchor="notes"), f"/guests/{gid}/review?e=ep40-2#notes"
        )
        self.assertIsNone(review.the_one(c, gid), "two to choose from, and none named")
        self.arrive.check_guest(c, self.client, "ep40-1", approved)  # the first is not blocked
        self.assertEqual(self.gate(g, "ep40-1")[1], [], "nor on the workstation")
        self.assertEqual(self.arrives("ep40-1", 62, approved), ("in", None), "the first arrives")

        # the second has its own notes, approval and hosts; none of it touches the first's
        with self.assertRaisesRegex(review.ReviewError, "Say which episode the note is about"):
            review.add_note(c, g, None, "Which?", "")
        with self.assertRaisesRegex(review.ReviewError, "Say which episode you approve"):
            review.approve(c, g, {"round": "1", "name": g["name"], "agree": "yes"}, "203.0.113.9", "a phone")
        review.add_note(c, g, "ep40-2", "Trim the ending.", "1:05")
        n1 = json.loads(self.body_of(review.key(gid, "ep40-1", "notes.json")))
        n2 = json.loads(self.body_of(review.key(gid, "ep40-2", "notes.json")))
        self.assertEqual([x["text"] for r in n1["rounds"] for x in r["notes"]], ["The first one is right."])
        self.assertEqual([x["text"] for r in n2["rounds"] for x in r["notes"]], ["Trim the ending."])
        self.assertEqual(
            self.gate(g, "ep40-2")[1],
            [
                "James has not approved round 1 on the engine (episodes/ep40-2/review/hosts.json)",
                "Abrar has not approved round 1 on the engine (episodes/ep40-2/review/hosts.json)",
                f"Katherine Johnson ({gid}) has not approved: no guests/{gid}/episodes/ep40-2/approval.json in the archive",
            ],
            "the second is nobody's yet, whatever the first has",
        )
        second = self.sign(g, "ep40-2")
        self.assertEqual(
            self.body_of(one["approval_key"]), signed, "approving the second changes no byte of the first's"
        )
        self.assertEqual(
            [(x["slug"], x["round"]) for x in c.execute("SELECT * FROM approval WHERE guest=? ORDER BY id", (gid,))],
            [("ep40-1", 1), ("ep40-2", 1)],
        )
        self.assertEqual(
            (review.approval(c, gid, slug="ep40-1")["id"], review.approval(c, gid, slug="ep40-2")["id"]),
            (first["id"], second["id"]),
        )
        self.assertNotIn("episodes/ep40-2/review/hosts.json", objs, "the hosts approved the first, not the second")
        self.assertIn("James has not approved round 1", " ".join(self.gate(g, "ep40-2")[1]))
        self.hosts_approve(g, "ep40-2")
        two, why, approved2 = self.gate(g, "ep40-2")
        self.assertEqual((why, two["approval_key"]), ([], f"guests/{gid}/episodes/ep40-2/approval.json"))
        self.assertNotEqual(approved2["sha256"], approved["sha256"])
        self.assertEqual([r["n"] for r in two["notes"]["rounds"]], [1])
        self.assertEqual(
            self.office.seed_removals(self.root / "episodes" / "ep40-2", [two]), [], "no cut confirmed, none seeded"
        )
        self.arrive.check_guest(c, self.client, "ep40-1", approved)  # still
        self.assertEqual(self.arrives("ep40-1", 62, approved, at="2026-12-31T09:00:00"), ("in", None))
        with self.assertRaisesRegex(self.arrive.Verdict, "not the one the episode was approved with"):
            self.arrive.check_guest(c, self.client, "ep40-1", approved2)  # one episode's is not another's

        # the second goes to another round: it asks again, and the first is as it was
        self.put_round(g, "ep40-2", rnd=2, title="Orbits, part two")
        self.assertEqual(guests.rounds(c)["rounds"], 1)
        self.assertEqual([(r["slug"], r["round"]) for r in review.of_guest(c, gid)], [("ep40-1", 1), ("ep40-2", 2)])
        self.arrive.check_guest(c, self.client, "ep40-1", approved)
        with self.assertRaisesRegex(self.arrive.Verdict, "approved round 1, and the review is at round 2 now"):
            self.arrive.check_guest(c, self.client, "ep40-2", approved2)
        self.assertEqual(self.arrives("ep40-1", 62, approved, at="2026-12-31T11:00:00"), ("in", None))
        state, why = self.arrives("ep40-2", 63, approved2)
        self.assertEqual(state, "refused")
        self.assertIn("the review is at round 2 now", why)
        self.assertEqual([r["guest"] for r in review.of_episode(c, "ep40-2")], [gid])

    # ── the office ──
    def test_4_the_office_with_one_review_is_as_it_was_and_with_two_lists_both(self):
        """Through the two hosts' pages: a guest with one review gets the round at /review, as before; with two
        they get the list, each with its way in, and each round at its own address; a note and an approval
        name their episode and come back to it; the step on the office and the reminder count what waits; and
        the hosts' page for the guest does the same."""
        review, progress, c = self.review, self.progress, self.conn
        web.STATE["ledger"] = str(self.db)
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), web.App)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        SEE = guests.HOST

        def req(method, path, data=None, host=None, cookies=None, headers=None):
            hdr = dict(headers or {})
            if host:
                hdr["Host"] = host
            if cookies:
                hdr["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
            body = urllib.parse.urlencode(data).encode() if data is not None else None
            r = urllib.request.Request(base + path, data=body, method=method, headers=hdr)
            try:
                with urllib.request.build_opener(NoRedirect).open(r, timeout=10) as resp:
                    return resp.status, resp.headers, resp.read().decode(errors="replace")
            except urllib.error.HTTPError as e:
                with e:
                    return e.code, e.headers, e.read().decode(errors="replace")

        g = self.guest("Mary Jackson")
        gid = g["id"]
        sid = guests.start_session(c, gid, "mary@example.com", "127.0.0.1", "test")
        mary = {guests.SESSION_COOKIE: guests.session_cookie(sid)}
        png = "data:image/png;base64," + base64.b64encode(test_png()).decode()

        # ── one review: the page, the office and the strip as they have always been ──
        self.put_round(g, "ep50-1", title="Wind tunnels, part one")
        st, h, body = req("GET", "/review", host=SEE, cookies=mary)
        self.assertEqual(st, 200)
        for s in (
            "<h1>Wind tunnels, part one</h1>",
            'id="watch"',
            'id="notes"',
            'id="approve"',
            '<input type="hidden" name="slug" value="ep50-1">',
            'action="/review/note"',
        ):
            self.assertIn(s, body, s)
        self.assertNotIn("Your episodes", body)
        self.assertIn('src="/review/captions.vtt?e=ep50-1&amp;r=1">', body)
        st, h, vtt = req("GET", "/review/captions.vtt", host=SEE, cookies=mary)
        self.assertEqual((st, "Said in ep50-1." in vtt), (200, True), "an address that names no episode still plays")
        self.assertNotIn("?e=", body.replace("captions.vtt?e=", ""), "no address on the page names the episode")
        st, h, body = req("GET", "/review?e=ep99", host=SEE, cookies=mary)
        self.assertEqual(st, 404)
        self.assertIn("That episode is not here; this one is.", body)
        self.assertIn("<h1>Wind tunnels, part one</h1>", body, "the one they have, not a list of one")
        self.assertEqual(req("GET", "/review/captions.vtt?e=ep99", host=SEE, cookies=mary)[0], 404)
        st, h, body = req("POST", "/review/note", {"slug": "ep99", "text": "For another.", "at": ""}, SEE, mary)
        self.assertEqual(st, 400, "a form that names another episode is not applied to this one")
        self.assertEqual(review.notes(c, gid), [])
        body = req("GET", "/office", host=SEE, cookies=mary)[2]
        self.assertIn("Round 1 is ready: the episode and the clips, to watch, note and approve", body)
        self.assertIn('<a class="button signal" href="/review">Watch, note, approve</a>', body)
        self.assertIn('Next: <a href="/review">watch the episode and approve it</a>.', body)
        st, h, body = req("POST", "/review/note", {"text": "From a page made before.", "at": ""}, SEE, mary)
        self.assertEqual((st, h["Location"]), (303, "/review#notes"), "a form that names no episode still lands")

        # ── a second: /review lists both, and each has its own address ──
        self.put_round(g, "ep50-2", title="Wind tunnels, part two")
        st, h, body = req("GET", "/review", host=SEE, cookies=mary)
        self.assertEqual(st, 200)
        for s in (
            "<h1>Your episodes</h1>",
            "2 are here, and 2 wait for you.",
            "<b>Wind tunnels, part one</b>",
            "<b>Wind tunnels, part two</b>",
            '<a class="button signal" href="/review?e=ep50-1">Watch, note, approve</a>',
            '<a class="button signal" href="/review?e=ep50-2">Watch, note, approve</a>',
            '<ol class="journey">',
        ):
            self.assertIn(s, body, s)
        self.assertLess(body.index("part one"), body.index("part two"), "in the episodes' order")
        self.assertNotIn('id="watch"', body, "the list, not a round")
        st, h, body = req("GET", "/review?e=ep50-2", host=SEE, cookies=mary)
        self.assertEqual(st, 200)
        for s in (
            "<h1>Wind tunnels, part two</h1>",
            '<input type="hidden" name="slug" value="ep50-2">',
            '<input type="hidden" name="e" value="ep50-2">',
            "No notes yet on this round",
        ):
            self.assertIn(s, body, s)
        self.assertNotIn("From a page made before.", body, "the other episode's note is not this one's")
        self.assertIn('src="/review/captions.vtt?e=ep50-2&amp;r=1">', body)
        st, h, vtt = req("GET", "/review/captions.vtt?e=ep50-2&r=1", host=SEE, cookies=mary)
        self.assertEqual((st, "Said in ep50-2." in vtt), (200, True))
        st, h, vtt = req("GET", "/review/captions.vtt?e=ep50-1&r=1", host=SEE, cookies=mary)
        self.assertEqual((st, "Said in ep50-1." in vtt), (200, True))
        st, h, body = req("GET", "/review?e=ep99", host=SEE, cookies=mary)
        self.assertEqual(st, 404)
        self.assertIn("That episode is not here; these are.", body)
        self.assertIn("<h1>Your episodes</h1>", body)
        body = req("GET", "/office", host=SEE, cookies=mary)[2]
        self.assertIn("Two episodes are ready: each with its clips, to watch, note and approve", body)
        self.assertIn('<a class="button signal" href="/review">Watch, note, approve</a>', body)
        self.assertIn('Next: <a href="/review">watch the episodes and approve them</a>.', body)
        w = progress.where(c, guests.guest(c, gid))
        subject, text = self.remind.letter(c, guests.guest(c, gid), "review", w["next"]["since"], 1, w, SEE)
        flat = " ".join(text.split())
        self.assertIn("Two episodes of yours are ready, the first since", flat)
        self.assertIn(f"https://{SEE}/review ", flat)

        # ── a note and an approval name their episode, and come back to it ──
        st, h, body = req("POST", "/review/note", {"text": "No episode named.", "at": ""}, SEE, mary)
        self.assertEqual(st, 400)
        self.assertIn("Say which episode the note is about", body)
        self.assertIn("<h1>Your episodes</h1>", body, "and the list to choose from")
        st, h, body = req(
            "POST", "/review/note", {"slug": "ep50-2", "text": "Trim the start.", "at": "0:20"}, SEE, mary
        )
        self.assertEqual((st, h["Location"]), (303, "/review?e=ep50-2#notes"))
        st, h, body = req(
            "POST",
            "/review/note",
            {"slug": "ep50-2", "text": "And the end.", "at": ""},
            SEE,
            mary,
            {"X-Office": "live"},
        )
        html = json.loads(body)["sections"][0]["html"]
        self.assertIn("Trim the start.", html)
        self.assertIn("And the end.", html)
        self.assertNotIn("From a page made before.", html)
        form = {
            "slug": "ep50-1",
            "round": "1",
            "name": "Mary Jackson",
            "signature": png,
            "strokes": "1",
            "agree": "yes",
        }
        st, h, body = req("POST", "/review/approve", {**form, "slug": ""}, SEE, mary)
        self.assertEqual(st, 400)
        self.assertIn("Say which episode you approve", body)
        st, h, body = req("POST", "/review/approve", form, SEE, mary, {"X-Office": "live"})
        self.assertEqual((st, json.loads(body)["go"]), (200, "/review?e=ep50-1#approve"))
        self.assertIsNotNone(review.approval(c, gid, review.current(c, gid, "ep50-1")))
        self.assertIsNone(review.approval(c, gid, review.current(c, gid, "ep50-2")), "approving one is not the other")
        body = req("GET", "/review?e=ep50-2", host=SEE, cookies=mary)[2]
        self.assertIn("<canvas", body, "the second still asks")
        self.assertNotIn(
            "so it asks for your approval again", body, "the other episode's approval is not an earlier round"
        )
        body = req("GET", "/review?e=ep50-1", host=SEE, cookies=mary)[2]
        self.assertIn('<a href="/review/approval.html?e=ep50-1">Your copy</a>', body)
        st, h, copy = req("GET", "/review/approval.html?e=ep50-1", host=SEE, cookies=mary)
        self.assertEqual(st, 200)
        self.assertIn("Wind tunnels, part one", copy)
        self.assertIn(f"guests/{gid}/episodes/ep50-1/approval.json and .html", copy)
        self.assertEqual(
            req("GET", "/review/approval.html?e=ep50-2", host=SEE, cookies=mary)[0], 303, "none of that one"
        )
        st, h, body = req("GET", "/review", host=SEE, cookies=mary)
        for s in (
            "2 are here, and one waits for you.",
            '<li data-state="done"><p class="head"><span class="dot" aria-hidden="true">&#10003;</span>'
            "<b>Wind tunnels, part one</b></p><p>Round 1 approved ",
            '<a href="/review?e=ep50-1">The episode, and your approval</a>',
            '<li data-state="current" data-next><p class="head"><span class="dot" aria-hidden="true">2</span>'
            "<b>Wind tunnels, part two</b></p>",
        ):
            self.assertIn(s, body, s)
        body = req("GET", "/office", host=SEE, cookies=mary)[2]
        self.assertIn("Round 1 of “Wind tunnels, part two” is ready: the episode and the clips", body)
        self.assertIn('<a class="button signal" href="/review?e=ep50-2">Watch, note, approve</a>', body)
        w = progress.where(c, guests.guest(c, gid))
        subject, text = self.remind.letter(c, guests.guest(c, gid), "review", w["next"]["since"], 1, w, SEE)
        self.assertIn("Round 1 of your episode has been ready since", " ".join(text.split()))
        self.assertIn(f"\n    https://{SEE}/review?e=ep50-2\n", text)

        # ── the hosts' side: the list, each round's page, and an approval that names its episode ──
        st, h, body = req("GET", f"/guests/{gid}/review")
        self.assertEqual(st, 200)
        for s in (
            "Mary Jackson: 2 episodes",
            f'<a href="/guests/{gid}/review?e=ep50-1">Wind tunnels, part one</a>',
            f'<a href="/guests/{gid}/review?e=ep50-2">Wind tunnels, part two</a>',
            "not approved yet",
            "waiting for James, Abrar",
        ):
            self.assertIn(s, body, s)
        st, h, body = req("GET", f"/guests/{gid}/review?e=ep50-2")
        self.assertEqual(st, 200)
        self.assertIn("Approve round 1 as James", body)
        self.assertIn('<input type="hidden" name="slug" value="ep50-2">', body)
        self.assertIn(f'src="/guests/{gid}/review/captions.vtt?e=ep50-2&amp;r=1">', body)
        st, h, vtt = req("GET", f"/guests/{gid}/review/captions.vtt?e=ep50-2&r=1")
        self.assertEqual((st, "Said in ep50-2." in vtt), (200, True), "that episode's captions")
        self.assertEqual(req("GET", f"/guests/{gid}/review/captions.vtt")[0], 404, "two, and none named")
        st, h, body = req("POST", f"/guests/{gid}/review/approve", {"_t": web.CSRF})
        self.assertIn("msg=Say+which+episode+you+approve", h["Location"])
        st, h, body = req("POST", f"/guests/{gid}/review/approve", {"_t": web.CSRF, "slug": "ep50-2"})
        self.assertEqual((st, h["Location"]), (303, f"/guests/{gid}/review?e=ep50-2#approve"))
        st, h, body = req("POST", f"/guests/{gid}/review/approve", {"_t": web.CSRF, "slug": "ep50-2"})
        self.assertEqual(
            h["Location"], f"/guests/{gid}/review?e=ep50-2&msg=You+approved+round+1+already", "back to that round"
        )
        self.assertEqual(
            [r["host"] for r in review.host_approvals(c, gid, review.current(c, gid, "ep50-2"))], ["James"]
        )
        self.assertEqual(review.host_approvals(c, gid, review.current(c, gid, "ep50-1")), [])
        st, h, body = req(
            "POST", f"/guests/{gid}/review/note", {"_t": web.CSRF, "slug": "ep50-1", "text": "A host's, on the first."}
        )
        self.assertEqual(h["Location"], f"/guests/{gid}/review?e=ep50-1#notes")
        body = req("GET", f"/guests/{gid}")[2]
        self.assertIn("ep50-1 round 1, seen", body)
        self.assertIn("<br>ep50-2 round 1, seen", body)
        self.assertIn(f'<a href="/guests/{gid}/review?e=ep50-2">Watch, note, approve</a>', body)
        self.assertIn(
            f"guests/{gid}/episodes/ep50-2/notes.json, approval.json; episodes/ep50-2/review/hosts.json", body
        )

        # ── both approved: the step is done, and the list says so ──
        st, h, body = req("POST", "/review/approve", {**form, "slug": "ep50-2"}, SEE, mary)
        self.assertEqual((st, h["Location"]), (303, "/review?e=ep50-2#approve"))
        body = req("GET", "/office", host=SEE, cookies=mary)[2]
        self.assertIn("Two episodes approved, the last on ", body)
        self.assertIn("All done: James and Abrar take it from here", body)
        body = req("GET", "/review", host=SEE, cookies=mary)[2]
        self.assertIn("2 are here, and you have approved each.", body)
        self.assertNotIn("data-next", body)
        self.assertIsNone(self.remind.stage(c, guests.guest(c, gid)), "nothing is theirs to do, so no reminder")


class SplitPageTest(unittest.TestCase):
    """A recording going out in parts (AGE-167), on a ledger of its own with ReviewsTest's archive, mail and
    workstation tools: the parts are held when they arrive and the hosts see all of them first; a host sends
    them and the guest gets one mail, one entry and one page; they tick each new thing and sign once, and
    each part gets an approval that cites the whole recording's; the whole recording leaves the lists and
    the reminders; a clip carried from it keeps the choice made then; a refused clip, a refused join and a
    refused split are each recorded and said to the hosts; a part edited since is reviewed in full; with no
    earlier review nothing is marked as approved; the consent sentence is read only by a guest whose release
    lacks it, and nothing is sent while it is unwritten; and a guest with no recording in parts sees what
    they always saw."""

    guest_of = ReviewsTest.guest
    episode = ReviewsTest.episode
    put_round = ReviewsTest.put_round
    gate = ReviewsTest.gate
    cli = ReviewsTest.cli
    body_of = ReviewsTest.body_of

    @classmethod
    def setUpClass(cls):
        ReviewsTest.setUpClass.__func__(cls)
        import parts
        import release

        cls.parts, cls.rel = parts, release
        c = cls.conn
        # Two versions of the release, as the live ledger will have: the one guests have signed, which says
        # nothing of parts, and a later one that carries the consent.
        release.add(c, RELEASE_TEXT, "tester")
        release.add(c, RELEASE_TEXT + "\nAn episode may go out in more than one part.\n", "tester", in_parts=True)
        cls.png = "data:image/png;base64," + base64.b64encode(test_png()).decode()

    # ── the made-up guests and rounds ──
    def guest(self, name, version=2, issue=None):
        g = self.guest_of(name)
        self.conn.execute("UPDATE guest SET signed_version=?, issue=? WHERE id=?", (version, issue, g["id"]))
        return guests.guest(self.conn, g["id"])

    def put_whole(self, g, slug, rnd=1):
        """The whole recording's round, with two clips, as `episode.py review` leaves it."""
        d = self.episode(slug)
        doc = {
            "slug": slug,
            "round": rnd,
            "at": "2026-12-29T10:00:00",
            "number": None,
            "title": f"The whole of it ({slug})",
            "guests": [g["id"]],
            "edit": {n: self.stage.sha256_of(d / n) for n in ("edl.json", "chapters.json")},
            "files": {
                "episode.mp4": "a" * 64,
                "captions.srt": "c" * 64,
                "clips/01-one.mp4": "b" * 64,
                "clips/02-two.mp4": "d" * 64,
            },
            "changed": [],
        }
        (d / "out" / "review.json").write_text(json.dumps(doc, indent=1))
        self.stage.put_json(self.s3, "archive-test", self.stage.guest_key(g["id"], slug, "review.json"), doc)
        rel = {
            "episode": {"title": doc["title"], "summary": "All of it.", "duration": 4460.0},
            "clips": [
                {"index": 1, "slug": "one", "title": "One", "file": "clips/01-one.mp4"},
                {"index": 2, "slug": "two", "title": "Two", "file": "clips/02-two.mp4"},
            ],
        }
        self.stage.put_json(self.s3, "archive-test", f"episodes/{slug}/review/release.json", rel)
        return doc

    def approve_whole(self, g, slug):
        """The guest approves the whole recording, keeping its first clip and refusing its second."""
        form = {"slug": slug, "round": "1", "name": g["name"], "agree": "yes", "use-1": "yes", "signature": self.png}
        return self.review.approve(self.conn, g, form, "203.0.113.9", "a phone")[0]

    def put_part(self, gs, of, k, n, rnd=1, verdict="slice", clips=(), parent_round=1, dropped=()):
        """One part's round as `episode.py split` and `episode.py review` leave it: the record with the proof
        under "split" in the archive for each guest (none for the hosts' own episode), the round's
        release.json, and out/review.json on the workstation. `clips` are (slug, title, the whole
        recording's file it was carried from or None); `dropped` is the proof's list of what the recording
        kept between two parts and no part has, which every part's record carries."""
        slug = f"{of}-{k}"
        d = self.episode(slug)
        whole = self.root / "episodes" / of / "edl.json"
        length, seam = 2400.0, 14.0
        additions = []
        if k > 1:
            additions.append(
                {"at": "start", "type": "seam", "name": "seam-in", "seconds": 9.0, "allowed": True, "starts": 0.0}
            )
        if k < n:
            additions.append(
                {
                    "at": "end",
                    "type": "seam",
                    "name": "seam-out",
                    "seconds": seam,
                    "allowed": True,
                    "starts": length - seam,
                    "words": f"That is where part {k} ends.",
                    "speaker": "Seymour",
                    "generated": True,
                    "voice": "a made voice",
                }
            )
        files = {"episode.mp4": "a" * 64, "captions.srt": "c" * 64, "thumbnail.png": "e" * 64}
        listed = []
        for i, (cslug, title, was) in enumerate(clips, 1):
            f = f"clips/{i:02d}-{cslug}.mp4"
            files[f] = "b" * 64
            files[f[:-4] + ".png"] = "f" * 64
            cl = {"index": i, "slug": cslug, "title": title, "file": f}
            if was:
                cl["carried"] = {"from": of, "index": int(was[6:8]), "file": was}
            listed.append(cl)
        doc = {
            "slug": slug,
            "round": rnd,
            "at": "2027-01-02T10:00:00",
            "number": None,
            "title": f"Part {k} of it ({slug})",
            "guests": [g["id"] for g in gs],
            "edit": {name: self.stage.sha256_of(d / name) for name in ("edl.json", "chapters.json")},
            "files": files,
            "changed": [],
            "split": {
                "of": of,
                "part": k,
                "parts": n,
                "round": parent_round,
                "edit": self.stage.sha256_of(whole) if whole.exists() and parent_round else None,
                "verdict": verdict,
                "carries": verdict == "slice",
                "reason": None if verdict == "slice" else "a cut was made in it after the round was approved",
                "against": "the render of the round" if parent_round else None,
                "heard": {"from": 6.0 + (k - 1) * 2403.0, "to": 6.0 + k * 2400.0},
                "differs": [],
                "additions": additions,
                "parent_round": parent_round,
                "whole": {
                    "complete": True,
                    "reason": None,
                    "dropped_seconds": round(sum(x["seconds"] for x in dropped), 3),
                    "parts": [],
                    "dropped": list(dropped),
                },
                "checked": "2027-01-02T09:59:00",
            },
        }
        (d / "out" / "review.json").write_text(json.dumps(doc, indent=1))
        for g in gs:
            self.stage.put_json(self.s3, "archive-test", self.stage.guest_key(g["id"], slug, "review.json"), doc)
        rel = {
            "episode": {"title": doc["title"], "summary": f"What part {k} is about.", "duration": length},
            "clips": listed,
        }
        self.stage.put_json(self.s3, "archive-test", f"episodes/{slug}/review/release.json", rel)
        srt = f"1\n00:00:01,000 --> 00:00:02,500\nSaid in {slug}.\n"
        self.client.put_bytes(f"episodes/{slug}/review/captions.srt", srt.encode(), "text/plain")
        return doc

    def answers(self, g, of, drop=(), skip=()):
        """The signing form as the page sends it with every new thing ticked (but `skip`) and every new clip
        allowed (but `drop`)."""
        c, parts = self.conn, self.parts
        s = parts.the_split(c, g["id"], of)
        seen = parts.look(c, g, s)
        form = {"of": of, "name": g["name"], "agree": "yes", "signature": self.png, "strokes": "3"}
        for p in seen["parts"]:
            if not p["pending"]:
                continue
            form[f"round:{p['slug']}"] = str(p["row"]["round"])
            for thing in p["asks"]:
                if thing["key"] not in skip:
                    form[f"ok:{thing['key']}"] = "yes"
            for cl in p["clips"]:
                if cl["before"] is None and cl["key"] not in skip:
                    form[cl["key"]] = "drop" if cl["key"] in drop else "use"
        ask = parts.consent_ask(c, g)
        if ask and "consent" not in skip:
            form.update({"ok:consent": "yes", "consent": str(ask["n"])})
        return form

    def serve(self):
        """The two hosts' pages over HTTP: a function that asks, and the office's host name."""
        web.STATE["ledger"] = str(self.db)
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), web.App)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{srv.server_address[1]}"

        def req(method, path, data=None, host=None, cookies=None, headers=None):
            hdr = dict(headers or {})
            if host:
                hdr["Host"] = host
            if cookies:
                hdr["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
            body = urllib.parse.urlencode(data).encode() if data is not None else None
            r = urllib.request.Request(base + path, data=body, method=method, headers=hdr)
            try:
                with urllib.request.build_opener(NoRedirect).open(r, timeout=20) as resp:
                    return resp.status, resp.headers, resp.read().decode(errors="replace")
            except urllib.error.HTTPError as e:
                with e:
                    return e.code, e.headers, e.read().decode(errors="replace")

        return req, guests.HOST

    def cookie(self, g):
        sid = guests.start_session(self.conn, g["id"], g["address"], "127.0.0.1", "test")
        return {guests.SESSION_COOKIE: guests.session_cookie(sid)}

    def mails(self, since):
        """(to, subject, text) of each mail since a count of them, the text on one line."""
        out = []
        for m in FakeSMTP.sent[since:]:
            body = m.get_body(preferencelist=("plain",))
            out.append((m["To"], m["Subject"], " ".join((body.get_content() if body else "").split())))
        return out

    def jobs(self, g, kind):
        rows = self.conn.execute("SELECT args FROM linear_job WHERE guest=? AND kind=? ORDER BY id", (g["id"], kind))
        return [json.loads(r["args"]) for r in rows]

    def said(self, job, args):
        """What a job for the issue would comment, with Linear stood in for."""
        with (
            unittest.mock.patch.object(linear, "comment", lambda env, key, body: {"url": body}),
            unittest.mock.patch.object(linear, "label_softly", lambda env, key, name: name),
        ):
            return getattr(self.parts, f"job_{job}")({}, args)["comment"]

    # ── two parts, start to finish ──
    def test_1_two_parts_are_held_shown_to_the_hosts_sent_once_and_signed_once(self):
        """The whole flow for two parts of a recording its guest approved whole: nothing reaches the guest
        while one part is in, or while both are and no host has sent them; the hosts are told once and see
        every part; the send is one mail; the whole recording then leaves the guest's list and the reminders;
        the page says what has not changed from the proof, marks each new thing, and keeps the earlier choice
        on a carried clip; a missing tick stops the signature; one signature makes an approval to a part, each
        citing the whole recording's by key and hash; a refused new clip is recorded; and the workstation's
        gate and the arrival's check read a part's approval as they read any other."""
        c, parts, review, progress = self.conn, self.parts, self.review, self.progress
        req, SEE = self.serve()
        g = self.guest("Rosalind Franklin", issue="AGE-73")
        gid = g["id"]
        me = self.cookie(g)
        self.put_whole(g, "ep60")
        guests.rounds(c)
        whole = self.approve_whole(g, "ep60")
        self.assertEqual(json.loads(whole["vetoed"]), ["clips/02-two.mp4"])
        office_before = req("GET", "/office", host=SEE, cookies=me)[2]
        self.assertIn("Round 1 approved", office_before)

        # ── one part in: not a split yet, and nothing of it is the guest's ──
        sent = len(FakeSMTP.sent)
        self.put_part([g], "ep60", 1, 2, clips=[("one", "One", "clips/01-one.mp4"), ("fresh", "A new one", None)])
        guests.rounds(c)
        self.assertEqual(self.mails(sent), [], "a part by itself is said to nobody")
        st, h, body = req("GET", "/review", host=SEE, cookies=me)
        self.assertEqual(st, 200)
        self.assertIn("<h1>The whole of it (ep60)</h1>", body, "the whole recording's page, as it was")
        self.assertNotIn("parts", body)
        st, h, body = req("GET", "/review?e=ep60-1", host=SEE, cookies=me)
        self.assertEqual(st, 404, "a part no host has sent is not there by any address")
        self.assertNotIn("Part 1 of it", body)
        self.assertEqual(req("GET", "/review/captions.vtt?e=ep60-1", host=SEE, cookies=me)[0], 404)
        st, h, body = req("POST", "/review/note", {"slug": "ep60-1", "text": "On a held part.", "at": ""}, SEE, me)
        self.assertEqual(st, 400)
        self.assertEqual(review.notes(c, gid), [])
        st, h, body = req("GET", f"/guests/{gid}/review?s=ep60")
        self.assertEqual(st, 200)
        self.assertIn("<b>Not whole yet.</b>", body)
        self.assertIn(
            "Part 2 of 2 is not in the archive for this guest yet (<code>episode.py review ep60-2</code>)", body
        )
        self.assertNotIn("/review/split/send", body, "an incomplete split cannot be sent")
        st, h, _ = req("POST", f"/guests/{gid}/review/split/send", {"_t": web.CSRF, "s": "ep60", "sure": "yes"})
        self.assertIn("is+not+in+the+archive", h["Location"])
        self.assertEqual(parts.turns(c, gid, "ep60"), [])

        # ── both in: held, and said to the hosts alone, once ──
        self.put_part([g], "ep60", 2, 2, clips=[("two", "Two", "clips/02-two.mp4")])
        guests.rounds(c)
        told = self.mails(sent)
        self.assertEqual(len(told), 1, told)
        to, subject, text = told[0]
        self.assertEqual(
            (to, subject), ("hello@agentsee.work", "ep60 in two parts is up for your review, held (Rosalind Franklin)")
        )
        self.assertIn("Rosalind Franklin has not been told", text)
        self.assertIn(f"/guests/{gid}/review?s=ep60", text)
        guests.rounds(c)
        self.assertEqual(len(self.mails(sent)), 1, "said once, not at every look")
        held = self.jobs(g, "split_held")
        self.assertEqual(len(held), 1)
        self.assertIn(
            "ep60 is in the archive in 2 parts (ep60-1 round 1, ep60-2 round 1)", self.said("split_held", held[0])
        )
        s = parts.the_split(c, gid, "ep60")
        self.assertEqual(parts.standing(c, gid, s)["state"], "held")
        self.assertEqual([r["slug"] for r in review.listed(c, gid)], ["ep60"], "the guest still has the whole, alone")
        self.assertEqual(req("GET", "/office", host=SEE, cookies=me)[2], office_before, "the office has not changed")
        self.assertIsNone(self.remind.stage(c, guests.guest(c, gid)), "a held split is not reminded about")
        st, h, body = req("GET", "/review?s=ep60", host=SEE, cookies=me)
        self.assertIn("<h1>The whole of it (ep60)</h1>", body)
        self.assertNotIn("going out", body)
        self.assertEqual(req("GET", "/review?e=ep60-2", host=SEE, cookies=me)[0], 404)
        form = self.answers(g, "ep60")
        st, h, body = req("POST", "/review/split/approve", form, SEE, me)
        self.assertEqual(st, 400, "a held split cannot be signed, whatever is sent")
        self.assertEqual(c.execute("SELECT COUNT(*) FROM approval WHERE guest=?", (gid,)).fetchone()[0], 1)

        # ── the hosts' page: every part at once, and the button ──
        st, h, body = req("GET", f"/guests/{gid}/review?s=ep60")
        for want in (
            "<h1>Rosalind Franklin: ep60 in two parts</h1>",
            "<b>Held.</b> Rosalind has not been told of these rounds",
            "Rosalind approved round 1 of ep60 on ",
            "release carries consent to going out in parts",
            "<h2>Part 1 of it (ep60-1)</h2>",
            "<h2>Part 2 of it (ep60-2)</h2>",
            "What part 1 is about.",
            "40 minutes",
            "Part 1 of 2 runs from 0:06 to 40:06 of the episode you approved",
            "The join at the end of part 1, said by Seymour in a generated voice (14 seconds)",
            "<b>A generated voice.</b>",
            'data-from="2356.0" data-to="2400.0"',
            "#t=2356.0,2400.0",
            "From before: allowed.",
            "From before: refused, stays unused.",
            f'action="/guests/{gid}/review/split/send"',
            "Send the split to Rosalind",
            "Approve both parts as James",
        ):
            self.assertIn(want, body, want)
        self.assertNotIn("a made voice", body, "what made the voice is on record, not on the page")
        self.assertNotIn('name="ok:', body, "the hosts' page asks for no ticks")
        self.assertNotIn("AGE-170", body)
        self.assertIn("ep60 in two parts: held, not sent", req("GET", f"/guests/{gid}")[2])
        st, h, _ = req("POST", f"/guests/{gid}/review/split/send", {"_t": web.CSRF, "s": "ep60"})
        self.assertIn("Tick+the+box+to+send+it", h["Location"])
        self.assertEqual(parts.turns(c, gid, "ep60"), [])

        # ── each host approves every part in one go; the pipeline's mirror is each part's own ──
        st, h, _ = req("POST", f"/guests/{gid}/review/split/approve", {"_t": web.CSRF, "s": "ep60"})
        self.assertEqual(st, 303)
        abrar = {"Cf-Access-Authenticated-User-Email": "abrar@agentsee.work"}
        req("POST", f"/guests/{gid}/review/split/approve", {"_t": web.CSRF, "s": "ep60"}, headers=abrar)
        for slug in ("ep60-1", "ep60-2"):
            mirror = json.loads(self.body_of(f"episodes/{slug}/review/hosts.json"))
            self.assertEqual([a["host"] for a in mirror["approvals"]], ["James", "Abrar"], slug)
        last = self.jobs(g, "split_host_approved")[-1]
        self.assertIn(
            "Abrar approved ep60 in 2 parts (ep60-1 round 1, ep60-2 round 1)", self.said("split_host_approved", last)
        )
        self.assertEqual(len(self.mails(sent)), 1, "still nothing to the guest")

        # ── a host sends it: one mail, one turn ──
        st, h, _ = req("POST", f"/guests/{gid}/review/split/send", {"_t": web.CSRF, "s": "ep60", "sure": "yes"})
        self.assertIn("Sent+to+rosalind%40example.com", h["Location"])
        new = self.mails(sent)[1:]
        self.assertEqual([to for to, _, _ in new], ["rosalind@example.com", "hello@agentsee.work"], new)
        to, subject, text = new[0]
        self.assertEqual(subject, "Your AgentSee episode is going out in two parts")
        self.assertIn(f"https://{SEE}/review?s=ep60", text)
        self.assertIn("What you approved has not changed", text)
        self.assertEqual(new[1][1], "ep60 in two parts was sent to Rosalind Franklin")
        turn = parts.turns(c, gid, "ep60")[-1]
        self.assertEqual((turn["kind"], turn["who"]), ("sent", "james@agentsee.work"))
        self.assertEqual(json.loads(turn["rounds"]), {"ep60-1": 1, "ep60-2": 1})
        self.assertTrue(json.loads(turn["detail"])["mailed"])
        job = self.jobs(g, "split_sent")
        self.assertEqual(len(job), 1)
        self.assertIn("James sent ep60 in 2 parts", self.said("split_sent", job[0]))

        # ── the whole recording retires: one entry, one thing to do, one reminder ──
        g = guests.guest(c, gid)
        self.assertEqual(review.listed(c, gid), [], "the whole is no longer an episode of its own in their list")
        self.assertEqual(len(review.of_guest(c, gid)), 3, "and every row is still on record")
        body = req("GET", "/office", host=SEE, cookies=me)[2]
        self.assertIn("Your episode is going out in two parts: each part and each new thing", body)
        self.assertIn('href="/review?s=ep60"', body)
        self.assertNotIn("episodes are ready", body)
        stage, since, w = self.remind.stage(c, g)
        self.assertEqual((stage, since), ("review", turn["at"]))
        subject, text = self.remind.letter(c, g, stage, since, 1, w, SEE)
        self.assertEqual(subject, "Your AgentSee episode in two parts, ready to approve")
        self.assertIn("Your episode is going out in two parts", text)
        self.assertIn(f"https://{SEE}/review?s=ep60", text)
        self.assertNotIn("Round 1 of your episode", text)
        self.assertIn("look at the two parts and approve them", progress.cell(c, g))

        # ── the guest's page ──
        st, h, body = req("GET", "/review", host=SEE, cookies=me)
        self.assertEqual(st, 200)
        day = web.when(whole["at"], "%-d %B %Y")
        for want in (
            "<h1>Your episode is going out in two parts</h1>",
            "<h2>What has not changed</h2>",
            f"Every word of the episode you approved in round 1, on {day}, is in one of the two parts",
            "<b>Part 1</b>: 0:06 to 40:06 of that episode, unchanged.",
            "<h2>Part 1 of it (ep60-1)</h2>",
            "What part 2 is about.",
            'name="ok:divide:ep60-1" value="yes" form="split-sign" required',
            'name="ok:title:ep60-1"',
            'name="ok:summary:ep60-2"',
            'name="ok:seam:ep60-1:0"',
            'name="ok:seam:ep60-2:0"',
            '<b class="isnew">New</b>',
            "<b>A generated voice.</b> Seymour here is not a person speaking: the voice is made by a computer, "
            "from words James and Abrar wrote.</p>",
            "That is where part 1 ends.",
            "Approved before: you allowed it.",
            "Refused before: it stays unused.",
            'name="clip:ep60-1:2" value="use" form="split-sign" required',
            'name="clip:ep60-1:2" value="drop" form="split-sign"',
            '<form id="split-sign" method="post" action="/review/split/approve"',
            "One signature for every part.",
            'action="/review/split/refuse"',
            'name="no:seam:ep60-1:0"',
            "I would rather the episode went out whole, as I approved it",
            'src="/review/captions.vtt?e=ep60-1&amp;r=1"',
        ):
            self.assertIn(want, body, want)
        self.assertNotIn('name="clip:ep60-1:1"', body, "a carried clip is not asked again")
        self.assertNotIn('name="clip:ep60-2:1"', body)
        self.assertNotIn("One more thing to agree to", body, "their release carries the consent")
        self.assertNotIn('name="ok:edit:', body)
        self.assertEqual(req("GET", "/review?e=ep60", host=SEE, cookies=me)[2].count("going out in two parts</h1>"), 1)
        st, h, body = req("GET", "/review?e=ep60-1", host=SEE, cookies=me)
        self.assertEqual(st, 200)
        self.assertIn('action="/review/note"', body, "a part has its notes, by the route notes have always taken")
        self.assertIn("The parts are approved together, with one", body)
        self.assertNotIn('action="/review/approve"', body)
        st, h, vtt = req("GET", "/review/captions.vtt?e=ep60-1&r=1", host=SEE, cookies=me)
        self.assertEqual((st, "Said in ep60-1." in vtt), (200, True))
        st, h, _ = req("POST", "/review/note", {"slug": "ep60-1", "text": "Cut the aside.", "at": "1:05"}, SEE, me)
        self.assertEqual((st, h["Location"]), (303, "/review?e=ep60-1#notes"))
        self.assertEqual([(n["slug"], n["t"]) for n in review.notes(c, gid)], [("ep60-1", 65.0)])

        # ── what cannot be signed ──
        old = {"slug": "ep60-1", "round": "1", "name": g["name"], "agree": "yes", "signature": self.png, "strokes": "3"}
        st, h, body = req("POST", "/review/approve", old, SEE, me)
        self.assertEqual(st, 400)
        self.assertIn("they are approved together, on their page", body)
        st, h, body = req("POST", "/review/split/approve", self.answers(g, "ep60", skip=["seam:ep60-1:0"]), SEE, me)
        self.assertEqual(st, 400)
        self.assertIn("Not ticked: The join at the end of part 1", body)
        st, h, body = req("POST", "/review/split/approve", self.answers(g, "ep60", skip=["clip:ep60-1:2"]), SEE, me)
        self.assertEqual(st, 400)
        self.assertIn("Say whether clip 2 of part 1 may be used: A new one", body)
        st, h, body = req("POST", "/review/split/approve", {**self.answers(g, "ep60"), "strokes": "0"}, SEE, me)
        self.assertEqual(st, 400)
        stale = {**self.answers(g, "ep60"), "round:ep60-2": "7"}
        self.assertEqual(req("POST", "/review/split/approve", stale, SEE, me)[0], 400)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM approval WHERE guest=?", (gid,)).fetchone()[0], 1)

        # ── one signature: an approval to a part, a new clip refused ──
        sent = len(FakeSMTP.sent)
        st, h, _ = req("POST", "/review/split/approve", self.answers(g, "ep60", drop=["clip:ep60-1:2"]), SEE, me)
        self.assertEqual((st, h["Location"]), (303, "/review?s=ep60#approve"))
        a1, a2 = (review.approval(c, gid, slug=s) for s in ("ep60-1", "ep60-2"))
        self.assertEqual(
            (a1["at"], a1["png"], a1["name"]), (a2["at"], a2["png"], a2["name"]), "one signature, one moment"
        )
        for a in (a1, a2):
            row = review.current(c, gid, a["slug"])
            self.assertEqual(a["sha256"], hashlib.sha256(row["record"].encode()).hexdigest(), "of that part's record")
        self.assertEqual(json.loads(a1["vetoed"]), ["clips/02-fresh.mp4"], "the new clip they refused")
        self.assertEqual(json.loads(a2["vetoed"]), ["clips/01-two.mp4"], "the carried clip they refused before")
        cited = self.body_of(f"guests/{gid}/episodes/ep60/approval.json")
        for k, a in ((1, a1), (2, a2)):
            doc = json.loads(self.body_of(f"guests/{gid}/episodes/ep60-{k}/approval.json"))
            self.assertEqual(
                (doc["review"]["slug"], doc["review"]["round"], doc["signature"]["sha256"]),
                (f"ep60-{k}", 1, a["sha256"]),
            )
            sp = doc["split"]
            self.assertEqual(
                (sp["of"], sp["part"], sp["parts"], sp["verdict"], sp["carries"]), ("ep60", k, 2, "slice", True)
            )
            self.assertEqual(
                sp["parent"],
                {
                    "slug": "ep60",
                    "round": 1,
                    "approval": f"guests/{gid}/episodes/ep60/approval.json",
                    "sha256": hashlib.sha256(cited).hexdigest(),
                    "review": whole["sha256"],
                    "at": whole["at"],
                },
            )
            self.assertEqual(
                [x["kind"] for x in sp["new"] if x["kind"] != "clip"], ["divide", "title", "summary", "seam"], sp["new"]
            )
            self.assertTrue(all(x["answer"] == "approved" for x in sp["new"] if x["kind"] != "clip"))
            self.assertEqual(self.body_of(f"guests/{gid}/episodes/ep60-{k}/approval.html").decode(), a["html"])
        one, two = (json.loads(a["split"]) for a in (a1, a2))
        self.assertEqual(
            one["clips"],
            {
                "carried": [
                    {"file": "clips/01-one.mp4", "parent_file": "clips/01-one.mp4", "title": "One", "answer": "kept"}
                ],
                "new": [{"file": "clips/02-fresh.mp4", "title": "A new one", "answer": "vetoed"}],
            },
        )
        self.assertEqual(
            [x for x in one["new"] if x["kind"] == "clip"],
            [{"kind": "clip", "what": "Clip 2 of part 1, \u201cA new one\u201d", "answer": "refused"}],
        )
        self.assertEqual(
            two["clips"]["carried"],
            [{"file": "clips/01-two.mp4", "parent_file": "clips/02-two.mp4", "title": "Two", "answer": "vetoed"}],
        )
        self.assertEqual(one["sent"]["by"], "james@agentsee.work")
        self.assertIn("Approval of an episode in two parts", a1["html"])
        self.assertIn("Part 2 of 2: &#8220;Part 2 of it (ep60-2)&#8221;", a1["html"])
        copy = [m for m in FakeSMTP.sent[sent:] if m["To"] == "rosalind@example.com"]
        self.assertEqual([m["Subject"] for m in copy], ["Your approval of your episode in two parts"], "one mail")
        self.assertEqual([p.get_filename() for p in copy[0].iter_attachments()], ["agentsee-approval-in-parts.html"])
        job = self.jobs(g, "split_approved")
        self.assertEqual(len(job), 1, "one comment for the split, not one to a part")
        text = self.said("split_approved", job[0])
        self.assertIn("approved ep60 in 2 parts (ep60-1 round 1, ep60-2 round 1)", text)
        self.assertIn("Clips refused: clips/02-fresh.mp4, clips/01-two.mp4", text)

        # ── the workstation's gate and the arrival read a part's approval as any other ──
        for slug in ("ep60-1", "ep60-2"):
            found, why, approved = self.gate(g, slug)
            self.assertEqual(why, [], slug)
            self.assertEqual(found["approval"]["split"]["of"], "ep60")
            self.arrive.check_guest(c, self.client, slug, approved)
        d = self.root / "episodes" / "ep60-1"
        (d / "clips.json").write_text(
            json.dumps([{"slug": "one", "title": "One"}, {"slug": "fresh", "title": "A new one"}])
        )
        found = self.gate(g, "ep60-1")[0]
        self.assertEqual(
            self.office.vetoed_clips(d, [found])[1], ["A new one"], "the refused clip is dropped, not made"
        )

        # ── done: the office, the page, the reminders ──
        g = guests.guest(c, gid)
        body = req("GET", "/office", host=SEE, cookies=me)[2]
        self.assertIn("Both parts approved", body)
        self.assertIn("All done: James and Abrar take it from here", body)
        self.assertIsNone(self.remind.stage(c, g))
        st, h, body = req("GET", "/review", host=SEE, cookies=me)
        self.assertIn("You approved both parts on ", body)
        self.assertNotIn('id="split-sign"', body)
        self.assertIn("Not to be used.", body)
        st, h, page = req("GET", "/review/approval.html?e=ep60-2", host=SEE, cookies=me)
        self.assertEqual((st, page), (200, a2["html"]))
        self.assertEqual(req("POST", "/review/split/approve", self.answers(g, "ep60"), SEE, me)[0], 400, "signed once")
        body = req("GET", f"/guests/{gid}/review?s=ep60")[2]
        self.assertIn("<b>Approved</b> by Rosalind: every part, with one signature.", body)
        self.assertNotIn("/review/split/send", body)
        self.assertIn("ep60 in two parts  [signed]", "\n".join(self.cli("split")))

    # ── three parts, one edited since, and the refusals ──
    def test_2_three_parts_one_reviewed_in_full_and_a_refused_join_then_a_refused_split(self):
        """Nothing assumes two. With three parts of which the second was cut again after the round: it is
        shown for a full review, and its clip is asked afresh. The guest says a join is not right: nothing is
        signed, the hosts hear by mail and on the issue, and the page waits. A new round of a part is held
        again until a host sends it. The guest then refuses the split itself: the whole recording stands as
        they approved it and is theirs in the list again. Sent once more, they sign all three at once."""
        c, parts, review = self.conn, self.parts, self.review
        req, SEE = self.serve()
        g = self.guest("Chien-Shiung Wu", issue="AGE-73")
        gid = g["id"]
        me = self.cookie(g)
        self.put_whole(g, "ep61")
        guests.rounds(c)
        self.approve_whole(g, "ep61")
        sent = len(FakeSMTP.sent)
        self.put_part([g], "ep61", 1, 3, clips=[("one", "One", "clips/01-one.mp4")])
        self.put_part([g], "ep61", 2, 3, verdict="fresh", clips=[("two", "Two", "clips/02-two.mp4")])
        guests.rounds(c)
        self.assertEqual(self.mails(sent), [], "two of three are not a split yet")
        self.put_part([g], "ep61", 3, 3)
        guests.rounds(c)
        self.assertEqual(
            [s for _, s, _ in self.mails(sent)], ["ep61 in three parts is up for your review, held (Chien-Shiung Wu)"]
        )
        body = req("GET", f"/guests/{gid}/review?s=ep61")[2]
        self.assertIn("Approve all three parts as James", body)
        self.assertIn(
            "Chien-Shiung is shown this part in full: a cut was made in it after the round was approved", body
        )
        guests.send_split(c, g, "ep61", "james@agentsee.work")
        to, subject, text = self.mails(sent)[1]
        self.assertEqual(
            (to, subject), ("chien-shiung@example.com", "Your AgentSee episode is going out in three parts")
        )
        # a part was edited since: neither the mail nor the page says that what they approved has not changed
        self.assertNotIn("What you approved has not changed", text)
        self.assertIn("says what is as you approved it and shows what is not", text)
        self.assertIn("the joins between the parts, anything edited or left out since", text)

        st, h, body = req("GET", "/review", host=SEE, cookies=me)
        self.assertNotIn("What you approved has not changed", body)
        self.assertIn("This page says what is as you approved it and shows what is not", body)
        for want in (
            "<h1>Your episode is going out in three parts</h1>",
            "<h2>What has not changed</h2>",
            "<b>Part 2</b>: edited since, so it is here to watch in full.",
            "<b>Part 3</b>: 1:20:12 to 2:00:06 of that episode, unchanged.",
            'name="ok:divide:ep61-1"',
            'name="ok:edit:ep61-2"',
            "Part 2 of 3, the whole of it, as round 1",
            'name="ok:divide:ep61-3"',
            'name="clip:ep61-2:1" value="use"',
            'name="ok:seam:ep61-2:1"',
            "I have looked at each part and each new thing above",
        ):
            self.assertIn(want, body, want)
        self.assertNotIn('name="ok:divide:ep61-2"', body, "nothing of the second part is said to be unchanged")
        self.assertNotIn("Every word of the episode you approved", body)
        self.assertNotIn('name="clip:ep61-1:1"', body)

        # ── a join is not right ──
        sent = len(FakeSMTP.sent)
        no = {"of": "ep61", "round:ep61-1": "1", "round:ep61-2": "1", "round:ep61-3": "1"}
        st, h, body = req("POST", "/review/split/refuse", {**no, "text": "No."}, SEE, me)
        self.assertEqual(st, 400, "what is not right has to be named")
        words = "The join into part two talks over my last line."
        st, h, _ = req("POST", "/review/split/refuse", {**no, "no:seam:ep61-1:0": "yes", "text": words}, SEE, me)
        self.assertEqual((st, h["Location"]), (303, "/review?s=ep61"))
        turn = parts.turns(c, gid, "ep61")[-1]
        kept = json.loads(turn["detail"])
        self.assertEqual(
            (turn["kind"], turn["who"], kept["whole"], kept["text"]), ("refused", g["address"], False, words)
        )
        self.assertEqual([x["key"] for x in kept["items"]], ["seam:ep61-1:0"])
        to, subject, text = self.mails(sent)[0]
        self.assertEqual(
            (to, subject), ("hello@agentsee.work", "Chien-Shiung Wu says something is not right: ep61 in 3 parts")
        )
        self.assertIn(words, text)
        self.assertIn("Not right: The join at the end of part 1", text)
        said = self.said("split_refused", self.jobs(g, "split_refused")[-1])
        self.assertIn("something in ep61 in 3 parts is not right", said)
        self.assertIn("> " + words, said)
        s = parts.the_split(c, gid, "ep61")
        self.assertEqual(parts.standing(c, gid, s)["state"], "objected")
        self.assertEqual(c.execute("SELECT COUNT(*) FROM approval WHERE guest=?", (gid,)).fetchone()[0], 1)
        body = req("GET", "/review", host=SEE, cookies=me)[2]
        self.assertIn("With James and Abrar", body)
        self.assertIn(words, body)
        self.assertNotIn('id="split-sign"', body)
        self.assertEqual(req("POST", "/review/split/approve", self.answers(g, "ep61"), SEE, me)[0], 400)
        g = guests.guest(c, gid)
        self.assertIsNone(self.remind.stage(c, g), "nothing is theirs to do while the hosts change it")
        self.assertIn(
            "James and Abrar are changing what you said was not right", req("GET", "/office", host=SEE, cookies=me)[2]
        )
        self.assertEqual(review.listed(c, gid), [], "the whole stays retired: the split was not refused")
        self.assertIn("<b>Not right.</b>", req("GET", f"/guests/{gid}/review?s=ep61")[2])

        # ── a new round of the part: held again, then sent again ──
        self.put_part([g], "ep61", 1, 3, rnd=2, clips=[("one", "One", "clips/01-one.mp4")])
        sent = len(FakeSMTP.sent)
        guests.rounds(c)
        self.assertEqual(
            [to for to, _, _ in self.mails(sent)], ["hello@agentsee.work"], "the new round is the hosts' first"
        )
        s = parts.the_split(c, gid, "ep61")
        self.assertEqual(parts.standing(c, gid, s)["state"], "held")
        st, h, body = req("GET", "/review", host=SEE, cookies=me)
        self.assertIn("James and Abrar are getting a new round of it ready", body)
        self.assertNotIn("<video", body, "nothing of a round nobody has sent")
        self.assertEqual(req("GET", "/review?e=ep61-1", host=SEE, cookies=me)[0], 404)
        self.assertIsNone(self.remind.stage(c, guests.guest(c, gid)))
        body = req("GET", f"/guests/{gid}/review?s=ep61")[2]
        self.assertIn("A round before this one was sent; this one has not been.", body)
        self.assertIn("Send the split to Chien-Shiung", body)
        guests.send_split(c, g, "ep61", "abrar@agentsee.work")
        subjects = [s for to, s, _ in self.mails(sent) if to == g["address"]]
        self.assertEqual(subjects, ["Your AgentSee episode in three parts: it is here again"])
        self.assertIn('id="split-sign"', req("GET", "/review", host=SEE, cookies=me)[2])

        # ── the split itself refused: the whole stands ──
        sent = len(FakeSMTP.sent)
        no["round:ep61-1"] = "2"
        st, h, _ = req("POST", "/review/split/refuse", {**no, "whole": "yes", "text": "One episode, please."}, SEE, me)
        self.assertEqual((st, h["Location"]), (303, "/review"))
        s = parts.the_split(c, gid, "ep61")
        st_ = parts.standing(c, gid, s)
        self.assertEqual((st_["state"], st_["seen"]), ("refused", False))
        self.assertEqual([r["slug"] for r in review.listed(c, gid)], ["ep61"], "the whole recording is theirs again")
        to, subject, text = self.mails(sent)[0]
        self.assertEqual(subject, "Chien-Shiung Wu would rather it went out whole: ep61 in 3 parts")
        self.assertIn("It stands as they approved it", text)
        self.assertIn(
            "The whole episode stands as they approved it.",
            self.said("split_refused", self.jobs(g, "split_refused")[-1]),
        )
        st, h, body = req("GET", "/review", host=SEE, cookies=me)
        self.assertIn("<h1>The whole of it (ep61)</h1>", body)
        self.assertIn("You approved round 1 on ", body)
        self.assertIn("Round 1 approved", req("GET", "/office", host=SEE, cookies=me)[2])
        self.assertEqual(req("GET", "/review?e=ep61-2", host=SEE, cookies=me)[0], 404)
        self.assertIn("<b>Refused.</b>", req("GET", f"/guests/{gid}/review?s=ep61")[2])
        self.assertIn("they refused it; the whole stands", req("GET", f"/guests/{gid}")[2])

        # ── talked round, sent again, and signed: three approvals from one signature ──
        guests.send_split(c, g, "ep61", "james@agentsee.work")
        self.assertEqual(review.listed(c, gid), [])
        st, h, _ = req("POST", "/review/split/approve", self.answers(g, "ep61"), SEE, me)
        self.assertEqual((st, h["Location"]), (303, "/review?s=ep61#approve"))
        rows = c.execute("SELECT * FROM approval WHERE guest=? AND split IS NOT NULL ORDER BY slug", (gid,)).fetchall()
        self.assertEqual([(a["slug"], a["round"]) for a in rows], [("ep61-1", 2), ("ep61-2", 1), ("ep61-3", 1)])
        self.assertEqual(len({(a["at"], a["png"]) for a in rows}), 1)
        docs = [json.loads(a["split"]) for a in rows]
        self.assertEqual([(d["verdict"], d["carries"], d["shown"]) for d in docs][1], ("fresh", False, "in full"))
        self.assertEqual([x["kind"] for x in docs[1]["new"]], ["edit", "title", "summary", "seam", "seam", "clip"])
        self.assertEqual(
            docs[1]["clips"], {"carried": [], "new": [{"file": "clips/01-two.mp4", "title": "Two", "answer": "kept"}]}
        )
        self.assertEqual(docs[0]["with"], ["ep61-1", "ep61-2", "ep61-3"])
        self.assertIn("All three parts approved", req("GET", "/office", host=SEE, cookies=me)[2])

        # ── one host away: the other goes ahead, for every part at once ──
        force = {"_t": web.CSRF, "s": "ep61"}
        st, h, _ = req("POST", f"/guests/{gid}/review/split/force", force)
        self.assertIn("Approve+the+parts+yourself+first", h["Location"])
        req("POST", f"/guests/{gid}/review/split/approve", force)
        self.assertIn("Abrar has not approved round 2", " ".join(self.gate(g, "ep61-1")[1]))
        self.assertIn("Go ahead without Abrar", req("GET", f"/guests/{gid}/review?s=ep61")[2])
        st, h, _ = req("POST", f"/guests/{gid}/review/split/force", force)
        self.assertIn("Went+ahead+without+Abrar", h["Location"])
        for k in (1, 2, 3):
            self.assertEqual(self.gate(g, f"ep61-{k}")[1], [], f"part {k} has what the pipeline asks for")
        said = self.said("split_host_approved", self.jobs(g, "split_host_approved")[-1])
        self.assertIn(
            "James went ahead with ep61 in 3 parts (ep61-1 round 2, ep61-2 round 1, ep61-3 round 1) without Abrar", said
        )
        self.assertIn("not waited for", req("GET", f"/guests/{gid}/review?s=ep61")[2])

    # ── no earlier review, and the consent sentence ──
    def test_3_with_no_earlier_review_nothing_is_marked_approved_and_the_consent_sentence_gates_the_send(self):
        """A recording that went for review only in parts, with two guests: one signed a release that says
        nothing of parts, the other one that carries the consent. While the sentence is unwritten the first
        cannot be sent the split, and the hosts' page and note say so by the issue's name; the second can.
        Once a host sets it by command, the first reads it above the signature and has to tick it; the second
        never sees it. Nothing is said to have been approved before, every part is reviewed in full, and the
        approvals cite no earlier one. Each guest is sent it, and confirms it, on their own."""
        c, parts, review = self.conn, self.parts, self.review
        req, SEE = self.serve()
        ada = self.guest("Ada Byron", version=1)
        eve = self.guest("Eve Curie", version=2)
        me, her = self.cookie(ada), self.cookie(eve)
        sent = len(FakeSMTP.sent)
        for k in (1, 2):
            self.put_part(
                [ada, eve], "ep62", k, 2, verdict="unreviewed", parent_round=None, clips=[("c", "A clip", None)]
            )
        guests.rounds(c)
        notes = self.mails(sent)
        self.assertEqual([to for to, _, _ in notes], ["hello@agentsee.work"] * 2, "a note for each guest, to the hosts")
        mine = next(t for _, s, t in notes if "Ada Byron" in s)
        self.assertIn("The consent sentence is not written yet: AGE-170.", " ".join(mine.split()))
        self.assertNotIn("AGE-170", next(t for _, s, t in notes if "Eve Curie" in s))

        # ── unwritten: a marked gap, and no way to send to the guest who needs it ──
        self.assertTrue(parts.needs_consent(c, ada))
        self.assertFalse(parts.needs_consent(c, eve))
        body = req("GET", f"/guests/{ada['id']}/review?s=ep62")[2]
        self.assertIn("<b>The consent sentence is not written yet: AGE-170.</b>", body)
        self.assertIn("<b>It cannot be sent yet.</b>", body)
        self.assertIn("<code>engine.py split consent &lt;file&gt;</code> sets the sentence", body)
        self.assertNotIn("/review/split/send", body)
        self.assertIn("Nothing is marked as approved before: ep62 never went for review", body)
        send = {"_t": web.CSRF, "s": "ep62", "sure": "yes"}
        st, h, _ = req("POST", f"/guests/{ada['id']}/review/split/send", send)
        self.assertIn("AGE-170", h["Location"])
        self.assertEqual(parts.turns(c, ada["id"], "ep62"), [])
        with self.assertRaisesRegex(parts.PartsError, "The consent sentence is not written yet: AGE-170"):
            guests.send_split(c, ada, "ep62", "james@agentsee.work")
        self.assertEqual(len(self.mails(sent)), 2, "nothing went to either guest")
        out = "\n".join(self.cli("split"))
        self.assertIn("Ada Byron  ep62 in two parts  [held]  asked for consent on the page", out)
        self.assertIn("Eve Curie  ep62 in two parts  [held]  release carries consent", out)
        self.assertIn("consent sentence: not written yet (AGE-170)", out)
        self.assertIn("no consent sentence yet (AGE-170)", self.cli("split", "consent")[0])

        # ── the guest whose release carries it is not held up, and is sent it on her own ──
        body = req("GET", f"/guests/{eve['id']}/review?s=ep62")[2]
        self.assertNotIn("AGE-170", body)
        st, h, _ = req("POST", f"/guests/{eve['id']}/review/split/send", send)
        self.assertIn("Sent+to+eve%40example.com", h["Location"])
        self.assertEqual([to for to, _, _ in self.mails(sent)[2:]], ["eve@example.com", "hello@agentsee.work"])
        self.assertIn("Each part is on the page below to watch", self.mails(sent)[2][2])
        self.assertEqual(req("GET", "/review", host=SEE, cookies=me)[2].count("going out"), 0, "Ada has heard nothing")
        seymour = parts.seymour
        self.assertFalse(seymour.may_pick(c, ada), "a held part is not an episode there to watch")
        self.assertTrue(seymour.may_pick(c, eve))
        self.assertIn("After the recording.", req("GET", "/office", host=SEE, cookies=me)[2])
        st, h, body = req("GET", "/review", host=SEE, cookies=her)
        self.assertIn("<h1>Your episode is going out in two parts</h1>", body)
        self.assertNotIn(
            "What has not changed", body, "nothing was approved before, so nothing is said to be unchanged"
        )
        self.assertNotIn("Approved before", body)
        self.assertNotIn("One more thing to agree to", body)
        self.assertIn('name="ok:edit:ep62-1"', body)
        self.assertIn('name="clip:ep62-1:1" value="use"', body)
        self.assertIn("I would rather it went out as one episode", body)
        st, h, _ = req("POST", "/review/split/approve", self.answers(eve, "ep62"), SEE, her)
        self.assertEqual(st, 303)
        doc = json.loads(self.body_of(f"guests/{eve['id']}/episodes/ep62-1/approval.json"))["split"]
        self.assertEqual(
            doc["parent"], {"slug": "ep62", "round": None, "approval": None, "sha256": None, "review": None, "at": None}
        )
        self.assertEqual((doc["verdict"], doc["carries"], doc["consent"]), ("unreviewed", False, None))
        self.assertEqual(c.execute("SELECT COUNT(*) FROM approval WHERE guest=?", (ada["id"],)).fetchone()[0], 0)

        # ── the hosts write the sentence, by command; then Ada can be sent it, and reads it ──
        words = "I agree that this recording may be published as more than one episode. (Test wording.)"
        out = self.cli("split", "consent", "--text", words)
        self.assertIn("consent sentence version 1, set by james@agentsee.work", out[0])
        self.assertEqual(self.cli("split", "consent")[1], words)
        row = parts.sentence(c)
        self.assertEqual((row["n"], row["text"], row["set_by"]), (1, words, "james@agentsee.work"))
        body = req("GET", f"/guests/{ada['id']}/review?s=ep62")[2]
        self.assertNotIn("not written yet", body)
        self.assertIn("version 1 of the sentence, set by james@agentsee.work", body)
        self.assertIn(words, body)
        st, h, _ = req("POST", f"/guests/{ada['id']}/review/split/send", send)
        self.assertIn("Sent+to+ada%40example.com", h["Location"])
        st, h, body = req("GET", "/review", host=SEE, cookies=me)
        self.assertIn("One more thing to agree to", body)
        self.assertIn(f"<blockquote>{words}</blockquote>", body)
        self.assertIn('name="ok:consent" value="yes" form="split-sign" required', body)
        self.assertLess(body.index("One more thing to agree to"), body.index('<canvas id="pad"'), "above the signature")
        st, h, body = req("POST", "/review/split/approve", self.answers(ada, "ep62", skip=["consent"]), SEE, me)
        self.assertEqual(st, 400)
        self.assertIn("Tick the consent sentence above the signature", body)
        st, h, _ = req("POST", "/review/split/approve", self.answers(ada, "ep62"), SEE, me)
        self.assertEqual(st, 303)
        a = review.approval(c, ada["id"], slug="ep62-2")
        doc = json.loads(a["split"])
        self.assertEqual(doc["consent"], {"version": 1, "sha256": row["sha256"], "text": words})
        self.assertEqual(
            doc["new"][-1],
            {"kind": "consent", "what": f"The consent sentence, version 1: \u201c{words}\u201d", "answer": "approved"},
        )
        self.assertIn(f"<blockquote>{words}</blockquote>", a["html"])
        self.assertNotIn("Consent to going out in parts", review.approval(c, eve["id"], slug="ep62-2")["html"])

        # ── the release's own mark, by command ──
        self.assertIn("v1 carries consent to going out in parts", self.cli("release", "parts", "1")[0])
        self.assertFalse(parts.needs_consent(c, guests.guest(c, ada["id"])))
        self.assertIn("[consent to parts]", self.cli("release")[0])
        self.assertIn("v1 does not carry it", self.cli("release", "parts", "1", "--without")[0])
        self.assertTrue(parts.needs_consent(c, guests.guest(c, ada["id"])))
        self.assertNotIn("[consent to parts]", self.cli("release")[0])

    # ── everyone else ──
    def test_4_a_guest_with_no_recording_in_parts_sees_what_they_always_saw_and_a_split_is_one_entry_beside_another_episode(
        self,
    ):
        """With no part among a guest's reviews the pages are the review's own, to the byte (less the signed
        links' own clocks), the round is announced as it always was, and the step and the reminder read as
        before. And a guest with a recording in parts and another episode besides has two things in the
        list, not three or four: the split is one of them."""
        c, parts, review = self.conn, self.parts, self.review
        req, SEE = self.serve()
        g = self.guest("Dorothy Vaughan")
        gid = g["id"]
        sent = len(FakeSMTP.sent)
        self.put_round(g, "ep63", title="An ordinary one")
        guests.rounds(c)
        self.assertEqual(
            [(to, s) for to, s, _ in self.mails(sent)],
            [
                ("dorothy@example.com", "Your AgentSee episode is ready to watch"),
                ("hello@agentsee.work", "Round 1 of An ordinary one is up for review (Dorothy Vaughan)"),
            ],
        )
        g = guests.guest(c, gid)
        clock = re.compile(r"X-Amz-[A-Za-z]+=[^&\"]+")
        mine = parts.review_page(c, g)
        theirs = review.review_page(c, g)
        self.assertEqual([clock.sub("", str(x)) for x in mine], [clock.sub("", str(x)) for x in theirs])
        mine = parts.host_review_page(c, g, "James", "t")
        theirs = review.host_review_page(c, g, "James", "t")
        self.assertEqual([clock.sub("", x) for x in mine], [clock.sub("", x) for x in theirs])
        self.assertEqual(review.listed(c, gid), review.of_guest(c, gid))
        self.assertEqual(parts.splits(c, gid), [])
        self.assertEqual(parts.back(c, gid, "ep63", "notes"), review.address(c, gid, "ep63", anchor="notes"))
        self.assertEqual(parts.guard(c, gid, None), None)
        stage, since, w = self.remind.stage(c, g)
        self.assertEqual(self.remind.letter(c, g, stage, since, 1, w, SEE)[0], "Your AgentSee episode, ready to watch")
        self.assertIn("Round 1 is ready: the episode and the clips", w["next"]["line"])
        self.assertNotIn("In parts", req("GET", f"/guests/{gid}")[2])

        # ── a split beside it: two entries ──
        me = self.cookie(g)
        for k in (1, 2):
            self.put_part([g], "ep64", k, 2, verdict="unreviewed", parent_round=None)
        guests.rounds(c)
        self.assertIn("<h1>An ordinary one</h1>", req("GET", "/review", host=SEE, cookies=me)[2], "held: still the one")
        with unittest.mock.patch.object(guests, "_mail", lambda *a: False):  # the mail server says no
            word = guests.send_split(c, g, "ep64", "james@agentsee.work")
        self.assertIn("Their page is open, but the mail to dorothy@example.com did not go", word)
        self.assertFalse(json.loads(parts.turns(c, gid, "ep64")[-1]["detail"])["mailed"])
        self.assertIn("; the mail did not go", req("GET", f"/guests/{gid}/review?s=ep64")[2])
        sent = len(FakeSMTP.sent)
        self.assertIn("Sent to dorothy@example.com", guests.send_split(c, g, "ep64", "james@agentsee.work"))
        to, subject, text = self.mails(sent)[0]
        self.assertEqual(
            subject,
            "Your AgentSee episode is going out in two parts",
            "the first mail that reaches them is a first mail",
        )
        self.assertNotIn("has changed since you last saw it", text)
        self.assertNotIn("again", text)
        g = guests.guest(c, gid)
        st, h, body = req("GET", "/review", host=SEE, cookies=me)
        self.assertIn("<h1>Your episodes</h1>", body)
        self.assertIn("2 are here, and 2 wait for you.", body)
        self.assertIn("<b>Your episode, in two parts</b>", body)
        self.assertIn('href="/review?s=ep64"', body)
        self.assertIn("<b>An ordinary one</b>", body)
        self.assertEqual(body.split('<ol class="journey">')[1].split("</ol>")[0].count("<li data-state"), 2)
        self.assertIn("Two episodes are ready", req("GET", "/office", host=SEE, cookies=me)[2])
        stage, since, w = self.remind.stage(c, g)
        self.assertIn(
            "Two episodes of yours are ready", " ".join(self.remind.letter(c, g, stage, since, 1, w, SEE)[1].split())
        )
        body = req("GET", "/review?e=ep63", host=SEE, cookies=me)[2]
        self.assertIn("<h1>An ordinary one</h1>", body)
        self.assertIn('action="/review/approve"', body, "the ordinary one is approved as it always was")
        body = req("GET", f"/guests/{gid}/review")[2]
        self.assertIn("One page for all the parts", body)
        self.assertIn(f'href="/guests/{gid}/review?s=ep64"', body)

    # ── what cannot be told is held ──
    def test_5_a_split_that_cannot_be_told_is_held_and_a_broken_chain_is_reviewed_in_full(self):
        """Whatever the engine cannot tell, it holds. A record with anything under "split" is a part and is
        kept from its guest; parts that disagree on how many there are, or that claim the same place, are not
        a split that can be sent. And a part is shown as unchanged only while every link holds: the whole
        recording's review has moved to another round, or the part was sliced from another edit, and it is
        reviewed in full with its clips asked afresh."""
        c, parts, review = self.conn, self.parts, self.review
        g = self.guest("Lise Meitner")
        gid = g["id"]

        def sync():
            review.fetch(c, g, self.client)
            return parts.the_split(c, gid, "ep66")

        # a record that says it is a part and nothing usable about which
        doc = self.put_round(g, "ep65")
        doc["split"] = "yes"
        self.stage.put_json(self.s3, "archive-test", self.stage.guest_key(gid, "ep65", "review.json"), doc)
        sent = len(FakeSMTP.sent)
        guests.rounds(c)
        self.assertEqual(self.mails(sent), [], "not announced: it is a part, whatever else it says")
        self.assertEqual(review.listed(c, gid), [])
        (s,) = parts.splits(c, gid)
        self.assertEqual((s["of"], parts.standing(c, gid, s)["state"]), ("", "unsettled"))
        self.assertIn("says it is one part of a recording, but not which part or of what", s["why"])
        self.assertEqual(parts.review_page(c, g)[1].count("<video"), 0)
        self.assertIsNone(parts.theirs(c, gid, "ep65"))

        # parts that disagree on how many there are; then two that claim the same place
        self.put_whole(g, "ep66")
        review.fetch(c, g, self.client)
        self.approve_whole(g, "ep66")
        self.put_part([g], "ep66", 1, 2, clips=[("one", "One", "clips/01-one.mp4")])
        two = self.put_part([g], "ep66", 2, 3)
        s = sync()
        self.assertIn("do not agree on how many there are", s["why"])
        with self.assertRaisesRegex(parts.PartsError, "do not agree on how many"):
            parts.send(c, g, "ep66", "james@agentsee.work")
        two["split"].update(part=1, parts=2)
        self.stage.put_json(self.s3, "archive-test", self.stage.guest_key(gid, "ep66-2", "review.json"), two)
        self.assertIn("ep66-1 and ep66-2 both say they are part 1 of ep66", sync()["why"])
        self.assertEqual([r["slug"] for r in review.listed(c, gid)], ["ep66"], "the whole is theirs, and only that")

        # made right: carried, with the clip's earlier choice
        self.put_part([g], "ep66", 2, 2)
        s = sync()
        self.assertIsNone(s["why"])
        seen = parts.look(c, g, s)
        self.assertEqual([p["carried"] for p in seen["parts"]], [True, True])
        self.assertEqual(seen["parts"][0]["clips"][0]["before"], "kept")

        # the part was sliced from another edit than the round's
        one = self.put_part([g], "ep66", 1, 2, clips=[("one", "One", "clips/01-one.mp4")])
        one["split"]["edit"] = "0" * 64
        self.stage.put_json(self.s3, "archive-test", self.stage.guest_key(gid, "ep66-1", "review.json"), one)
        seen = parts.look(c, g, sync())
        first = seen["parts"][0]
        self.assertEqual(
            (first["carried"], first["why"]), (False, "it was not split from the edit that round was rendered from")
        )
        self.assertEqual([x["kind"] for x in first["asks"]][0], "edit")
        self.assertIsNone(first["clips"][0]["before"], "and its clip is asked afresh")
        self.assertTrue(seen["parts"][1]["carried"], "the other part's chain still holds")

        # the whole recording's review moved on after the split was made
        self.put_part([g], "ep66", 1, 2, clips=[("one", "One", "clips/01-one.mp4")])
        self.put_whole(g, "ep66", rnd=2)
        seen = parts.look(c, g, sync())
        self.assertEqual([p["carried"] for p in seen["parts"]], [False, False])
        self.assertEqual(seen["why"], "the parts were split from round 1 of ep66, and its review is at round 2 now")
        self.assertIsNone(seen["cites"]["approval"])
        title, body = parts.host_page(c, g, parts.the_split(c, gid, "ep66"), "James", "t")
        self.assertIn("Nothing is marked as approved before: the parts were split from round 1 of ep66", body)

    # ── what was left out where the parts divide ──
    def test_6_words_left_out_where_the_parts_divide_are_shown_and_approved_by_themselves(self):
        """The recording kept a few words between two parts and neither part has them (the proof's
        whole.dropped). The page no longer says every word is there: it shows the words, to the hosts and to
        the guest, as a new thing with a tick of its own, and the approval records it. A boundary where
        nothing was dropped shows nothing."""
        c, review = self.conn, self.review
        req, SEE = self.serve()
        g = self.guest("Hedy Lamarr")
        gid = g["id"]
        me = self.cookie(g)
        self.put_whole(g, "ep67")
        review.fetch(c, g, self.client)
        self.approve_whole(g, "ep67")
        dropped = [
            {
                "before": "ep67-2",
                "seconds": 7.4,
                "spans": [[2400.0, 2407.4]],
                "words": "so anyway where were we".split(),
            },
            {"before": "ep67-3", "seconds": 0.0, "spans": [], "words": []},
        ]
        for k in (1, 2, 3):
            self.put_part([g], "ep67", k, 3, dropped=dropped)
        guests.rounds(c)
        body = req("GET", f"/guests/{gid}/review?s=ep67")[2]
        self.assertIn("7 seconds left out between part 1 and part 2</h3>", body)
        self.assertIn("<blockquote>so anyway where were we</blockquote>", body)
        sent = len(FakeSMTP.sent)
        guests.send_split(c, g, "ep67", "james@agentsee.work")
        to, subject, text = self.mails(sent)[0]
        self.assertEqual((to, subject), (g["address"], "Your AgentSee episode is going out in three parts"))
        self.assertNotIn("What you approved has not changed", text, "words were left out")
        self.assertIn("anything edited or left out since", text)
        st, h, body = req("GET", "/review", host=SEE, cookies=me)
        self.assertNotIn("What you approved has not changed", body)
        for want in (
            "and 7 seconds left out where they divide, shown there for you to approve",
            '<div class="seam" id="dropped-ep67-2">',
            "<blockquote>so anyway where were we</blockquote>",
            "These words were in the episode you approved, and are in no part",
            'name="ok:dropped:ep67-2" value="yes" form="split-sign" required',
            'name="no:dropped:ep67-2"',
        ):
            self.assertIn(want, body, want)
        self.assertNotIn("Every word of the episode you approved", body)
        self.assertNotIn("dropped:ep67-3", body, "nothing was dropped at the second dividing point")
        self.assertNotIn("dropped:ep67-1", body)
        st, h, body = req("POST", "/review/split/approve", self.answers(g, "ep67", skip=["dropped:ep67-2"]), SEE, me)
        self.assertEqual(st, 400)
        self.assertIn("Not ticked: 7 seconds left out between part 1 and part 2.", body)
        st, h, _ = req("POST", "/review/split/approve", self.answers(g, "ep67"), SEE, me)
        self.assertEqual(st, 303)
        new = json.loads(review.approval(c, gid, slug="ep67-2")["split"])["new"]
        self.assertEqual([x["kind"] for x in new], ["divide", "dropped", "title", "summary", "seam", "seam"])
        self.assertEqual(
            new[1],
            {
                "kind": "dropped",
                "what": "7 seconds left out between part 1 and part 2: \u201cso anyway where were we\u201d",
                "answer": "approved",
            },
        )
        self.assertNotIn(
            "dropped", [x["kind"] for x in json.loads(review.approval(c, gid, slug="ep67-3")["split"])["new"]]
        )
        self.assertIn("7 seconds left out between part 1 and part 2", review.approval(c, gid, slug="ep67-1")["html"])

    # ── the hosts' own episode ──
    def test_7_a_split_of_the_hosts_own_episode_has_no_guest_page_and_waits_for_nobody(self):
        """An episode of the two hosts alone, in parts: `episode.py review` writes no guest's record for it,
        so the engine has no review of it to hold, nobody to write to and no page to make; the workstation's
        gate asks for no guest; and the hosts' screens are as they were."""
        c, parts = self.conn, self.parts
        req, SEE = self.serve()
        other = self.guest("Emmy Noether")  # a guest of another episode, so the worker's pass has someone to read
        sent, turns = len(FakeSMTP.sent), c.execute("SELECT COUNT(*) FROM split_turn").fetchone()[0]
        for k in (1, 2):
            self.put_part([], "ep68", k, 2, verdict="unreviewed", parent_round=None)
        self.assertIn("episodes/ep68-1/review/release.json", FakeR2.state["objects"])
        self.assertEqual([k for k in FakeR2.state["objects"] if k.startswith("guests/") and "ep68" in k], [])
        found = guests.rounds(c)
        self.assertNotIn("error", found)
        self.assertEqual(self.mails(sent), [], "nobody is written to: no guest, and no hosts' note of a hold")
        self.assertEqual(c.execute("SELECT COUNT(*) FROM episode_review WHERE slug LIKE 'ep68%'").fetchone()[0], 0)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM split_turn").fetchone()[0], turns, "nothing is held or sent")
        every = [s["of"] for g in c.execute("SELECT * FROM guest").fetchall() for s in parts.splits(c, g["id"])]
        self.assertNotIn("ep68", every)
        self.assertNotIn("ep68", "\n".join(self.cli("split")))
        for slug in ("ep68-1", "ep68-2"):  # what `episode.py approve` and `stage` decide on the workstation
            cfg = {"slug": slug, "guests": []}
            named = self.stage.guests_of(cfg, self.s3, "archive-test")
            hosts = self.stage.hosts_of(cfg, self.s3, "archive-test")
            self.assertEqual(named, [])
            self.assertEqual(self.stage.unapproved(named, self.root / "episodes" / slug, cfg, hosts), [], slug)
        for path in ("/guests", f"/guests/{other['id']}", f"/guests/{other['id']}/review", "/episodes"):
            self.assertEqual(req("GET", path)[0], 200, path)
        self.assertEqual(req("GET", f"/guests/{other['id']}/review?s=ep68")[0], 200, "a split that is nobody's here")
        self.assertNotIn("ep68", req("GET", f"/guests/{other['id']}/review?s=ep68")[2].split("<main")[1])
        me = self.cookie(other)
        st, h, body = req("GET", "/review?s=ep68", host=SEE, cookies=me)
        self.assertNotIn("going out", body)
        self.assertIn("Nothing to watch yet", body)

    # ── what the signature insists on ──
    def sentence_set(self):
        """A consent sentence in the ledger, for a test that is run by itself."""
        if not self.parts.sentence(self.conn):
            self.parts.set_sentence(
                self.conn, "I agree that it may go out as more than one episode. (A test.)", "tester"
            )

    def mails_of(self, since, g):
        """The mails since a count that are to this guest or, to the hosts, about them: the worker's pass
        reads every guest in the ledger, and another test's may have news of its own."""
        return [m for m in self.mails(since) if m[0] == g["address"] or g["name"] in m[1]]

    def approvals(self, g):
        """How many approvals of parts the guest has."""
        return self.conn.execute(
            "SELECT COUNT(*) FROM approval WHERE guest=? AND split IS NOT NULL", (g["id"],)
        ).fetchone()[0]

    def test_8_the_signature_needs_every_tick_the_sentence_in_hand_and_is_all_or_nothing(self):
        """Each new thing is ticked by itself, not only the joins: where an unchanged part divides, the whole
        of a part edited since, each title and each summary. The approval box is needed. The consent sentence
        is the version in hand: a form that names another version, or none, or one made before the sentence
        was written again, signs nothing. Two parts are approved together or not at all: when the second
        part's approval cannot be written, the first part's is not kept. And a round that is held again
        cannot be signed by a form sent straight to the route."""
        c, parts, review = self.conn, self.parts, self.review
        self.sentence_set()
        g = self.guest("Vera Rubin", version=1)
        self.assertTrue(parts.needs_consent(c, g))
        self.put_whole(g, "ep70")
        review.fetch(c, g, self.client)
        self.approve_whole(g, "ep70")
        self.put_part([g], "ep70", 1, 2, clips=[("one", "One", "clips/01-one.mp4")])
        self.put_part([g], "ep70", 2, 2, verdict="fresh")
        review.fetch(c, g, self.client)
        guests.send_split(c, g, "ep70", "james@agentsee.work")

        def sign(form):
            return parts.sign(c, g, form, "203.0.113.9", "a phone")

        for key, said in (
            ("divide:ep70-1", "Part 1 of 2 runs from 0:06 to 40:06"),
            ("title:ep70-1", "Part 1\u2019s title"),
            ("summary:ep70-1", "Part 1\u2019s summary"),
            ("edit:ep70-2", "Part 2 of 2, the whole of it, as round 1"),
            ("title:ep70-2", "Part 2\u2019s title"),
            ("summary:ep70-2", "Part 2\u2019s summary"),
        ):
            with self.assertRaisesRegex(parts.PartsError, "Not ticked: " + said, msg=key):
                sign(self.answers(g, "ep70", skip=[key]))
        full = self.answers(g, "ep70")
        with self.assertRaisesRegex(parts.PartsError, "Tick the box to approve the parts"):
            sign({k: v for k, v in full.items() if k != "agree"})
        with self.assertRaisesRegex(parts.PartsError, "Tick the consent sentence"):
            sign({**full, "consent": "99"})  # a version that was never set
        with self.assertRaisesRegex(parts.PartsError, "Tick the consent sentence"):
            sign({k: v for k, v in full.items() if k != "consent"})  # the tick, and no version
        was = parts.sentence(c)["n"]
        parts.set_sentence(c, f"A later wording of the consent sentence, number {was + 1}. (A test.)", "tester")
        self.assertEqual(full["consent"], str(was))
        with self.assertRaisesRegex(parts.PartsError, "Tick the consent sentence"):
            sign(full)  # the form was made when the sentence read otherwise
        self.assertEqual(self.approvals(g), 0)

        # the second part's approval cannot be written: the first part's goes with it
        c.execute(
            "CREATE TEMP TRIGGER no_second BEFORE INSERT ON approval WHEN NEW.slug='ep70-2' "
            "BEGIN SELECT RAISE(ABORT, 'the second part is refused'); END"
        )
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                sign(self.answers(g, "ep70"))
        finally:
            c.execute("DROP TRIGGER no_second")
        self.assertFalse(c.in_transaction, "nothing is left half written")
        self.assertEqual(self.approvals(g), 0, "one signature for every part, or none")

        # a new round of a part: held again, whatever form is sent
        self.put_part([g], "ep70", 1, 2, rnd=2, clips=[("one", "One", "clips/01-one.mp4")])
        review.fetch(c, g, self.client)
        self.assertEqual(parts.standing(c, g["id"], parts.the_split(c, g["id"], "ep70"))["state"], "held")
        form = self.answers(g, "ep70")
        self.assertEqual(form["round:ep70-1"], "2", "the form is of the rounds in hand, with every tick")
        with self.assertRaisesRegex(parts.PartsError, "with James and Abrar just now"):
            sign(form)
        self.assertEqual(self.approvals(g), 0)
        guests.send_split(c, g, "ep70", "james@agentsee.work")
        s, done, keys, mailed = sign(self.answers(g, "ep70"))
        self.assertEqual([(a["slug"], a["round"]) for a in done], [("ep70-1", 2), ("ep70-2", 1)])
        self.assertEqual(json.loads(done[0]["split"])["consent"]["version"], was + 1)

    # ── what the parts stand on ──
    def test_9_the_parts_stand_on_this_guests_own_approval_of_the_record_in_hand_and_cite_that_copy(self):
        """Two guests on one recording, of whom one approved it whole: her parts are shown as unchanged and
        the other's in full, since an approval is the guest's own. A clip that says it was carried from a
        file the approved round never had is asked afresh. The copy the parts cite is held to the ledger's
        approval: another moment's, another round's or another record's approval.json in its place is no
        copy to cite, and nothing is sent. And when the whole recording's record is written again under the
        same round, it is no longer the one she signed, and nothing is unchanged."""
        c, parts, review = self.conn, self.parts, self.review
        mae, annie = self.guest("Mae Jemison"), self.guest("Annie Cannon")
        doc = self.put_whole(mae, "ep71")
        self.stage.put_json(self.s3, "archive-test", self.stage.guest_key(annie["id"], "ep71", "review.json"), doc)
        for g in (mae, annie):
            review.fetch(c, g, self.client)
        whole = self.approve_whole(mae, "ep71")
        clips = [("one", "One", "clips/01-one.mp4"), ("ghost", "A ghost", "clips/09-ghost.mp4")]
        self.put_part([mae, annie], "ep71", 1, 2, clips=clips)
        self.put_part([mae, annie], "ep71", 2, 2)
        for g in (mae, annie):
            review.fetch(c, g, self.client)
        hers = parts.look(c, mae, parts.the_split(c, mae["id"], "ep71"))
        self.assertEqual([p["carried"] for p in hers["parts"]], [True, True])
        self.assertEqual(hers["a"]["id"], whole["id"])
        self.assertEqual(
            [(cl["title"], cl["before"]) for cl in hers["parts"][0]["clips"]],
            [("One", "kept"), ("A ghost", None)],
            "a clip the approved round never had was never chosen",
        )
        other = parts.look(c, annie, parts.the_split(c, annie["id"], "ep71"))
        self.assertIsNone(other["a"], "another guest's approval is not hers")
        self.assertEqual(other["why"], "they have not approved round 1 of ep71")
        self.assertEqual([p["carried"] for p in other["parts"]], [False, False])
        self.assertEqual([p["asks"][0]["kind"] for p in other["parts"]], ["edit", "edit"])

        # the copy the parts cite is this approval's, or there is none
        key = f"guests/{mae['id']}/episodes/ep71/approval.json"
        real = self.body_of(key)
        for change in (
            lambda d: d.update(at="2020-01-01T00:00:00+00:00"),
            lambda d: d["review"].update(round=2),
            lambda d: d["signature"].update(sha256="0" * 64),
            lambda d: d["review"].update(slug="ep70"),
        ):
            forged = json.loads(real)
            change(forged)
            self.client.put_bytes(key, json.dumps(forged).encode(), "application/json")
            with self.assertRaisesRegex(parts.PartsError, "the archive holds no copy of it for the parts to cite"):
                parts.send(c, mae, "ep71", "james@agentsee.work")
        self.assertEqual(parts.turns(c, mae["id"], "ep71"), [], "nothing was sent")
        self.client.put_bytes(key, real, "application/json")
        cites = parts.cite(c, mae, parts.the_split(c, mae["id"], "ep71"), whole, self.client)
        self.assertEqual(
            (cites["approval"], cites["sha256"], cites["review"]),
            (key, hashlib.sha256(real).hexdigest(), whole["sha256"]),
        )

        # the record she signed is the one in the ledger, or nothing stands on it
        doc["title"] = "The whole of it, written again"
        self.stage.put_json(self.s3, "archive-test", self.stage.guest_key(mae["id"], "ep71", "review.json"), doc)
        review.fetch(c, mae, self.client)
        self.assertEqual(review.current(c, mae["id"], "ep71")["round"], 1, "the same round's number")
        hers = parts.look(c, mae, parts.the_split(c, mae["id"], "ep71"))
        self.assertIsNone(hers["a"])
        self.assertEqual(hers["why"], "the review record of round 1 of ep71 is not the one they signed")
        self.assertEqual([p["carried"] for p in hers["parts"]], [False, False])

    # ── what is news, and what stays a part ──
    def test_9a_an_old_split_is_no_news_and_a_part_whose_record_loses_the_proof_stays_held(self):
        """Parts the engine first saw more than a fortnight ago are not said to the hosts as news; one seen
        lately makes the split news, once. And a slug once seen as a part stays a part: when its next round
        reaches the archive with no proof in the record, the guest is not written to as for an ordinary
        round, cannot see it or approve it alone, and the hosts are told once, by mail and on the issue,
        with what writes the record again."""
        c, parts, review = self.conn, self.parts, self.review
        g = self.guest("Maria Mitchell", issue="AGE-73")
        gid = g["id"]
        for k in (1, 2):
            self.put_part([g], "ep72", k, 2, verdict="unreviewed", parent_round=None)
        review.fetch(c, g, self.client)
        long_ago = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=15)).replace(microsecond=0).isoformat()
        c.execute("UPDATE episode_review SET seen_at=? WHERE guest=?", (long_ago, gid))
        sent = len(FakeSMTP.sent)
        guests.rounds(c)
        self.assertEqual(self.mails_of(sent, g), [], "first seen fifteen days ago: no news")
        self.assertEqual(self.jobs(g, "split_held"), [])
        self.assertEqual(parts.standing(c, gid, parts.the_split(c, gid, "ep72"))["state"], "held", "and still held")
        c.execute("UPDATE episode_review SET seen_at=? WHERE guest=? AND slug='ep72-2'", (ledger.now(), gid))
        guests.rounds(c)
        self.assertEqual(
            [(to, s) for to, s, _ in self.mails_of(sent, g)],
            [("hello@agentsee.work", "ep72 in two parts is up for your review, held (Maria Mitchell)")],
        )

        # the next round of part 2, and its record says nothing of parts
        doc = self.put_part([g], "ep72", 2, 2, rnd=2, verdict="unreviewed", parent_round=None)
        del doc["split"]
        self.stage.put_json(self.s3, "archive-test", self.stage.guest_key(gid, "ep72-2", "review.json"), doc)
        sent = len(FakeSMTP.sent)
        guests.rounds(c)
        told = self.mails_of(sent, g)
        self.assertEqual(
            [(to, s) for to, s, _ in told],
            [("hello@agentsee.work", "ep72 in parts cannot be sent as it is, held (Maria Mitchell)")],
            "the hosts alone, and not as an ordinary round",
        )
        self.assertIn("The review record of ep72-2, round 2, no longer says it is one part of ep72", told[0][2])
        self.assertIn("`episode.py review ep72-2` writes its record again", told[0][2])
        self.assertIn(f"/guests/{gid}/review?s=ep72", told[0][2])
        row = review.current(c, gid, "ep72-2")
        self.assertEqual((row["round"], "split" in review.record(row), row["part_of"]), (2, False, "ep72"))
        self.assertTrue(review.is_part(row), "remembered as a part")
        self.assertEqual(review.listed(c, gid), [])
        s = parts.the_split(c, gid, "ep72")
        self.assertEqual((parts.standing(c, gid, s)["state"], s["kind"], s["lost"]), ("unsettled", "lost", ["ep72-2"]))
        self.assertEqual((s["n"], len(s["rows"])), (2, 2), "still two parts, as the part that kept its proof says")
        guests.rounds(c)
        self.assertEqual(len(self.mails_of(sent, g)), 1, "said once")
        job = self.jobs(g, "split_unsettled")
        self.assertEqual(len(job), 1)
        self.assertIn("ep72 in parts is not one split that can be sent", self.said("split_unsettled", job[0]))
        self.assertEqual(self.jobs(g, "round"), [], "never announced as a round")
        with self.assertRaisesRegex(parts.PartsError, "no longer says it is one part of ep72"):
            parts.send(c, g, "ep72", "james@agentsee.work")
        form = {"slug": "ep72-2", "round": "2", "name": g["name"], "agree": "yes", "signature": self.png}
        with self.assertRaisesRegex(review.ReviewError, "they are approved together, on their page"):
            review.approve(c, g, form, "203.0.113.9", "a phone")
        self.assertIsNone(parts.theirs(c, gid, "ep72-2"))
        self.assertIn("Nothing to watch yet", parts.review_page(c, g)[1])
        title, body = parts.host_page(c, g, s, "James", "t")
        self.assertIn("<b>Not whole yet.</b> The review record of ep72-2, round 2, no longer says", body)
        self.assertIn("Set ep72-2 aside", body)

        # written again with its proof: one split, held, as before
        self.put_part([g], "ep72", 2, 2, rnd=3, verdict="unreviewed", parent_round=None)
        review.fetch(c, g, self.client)
        s = parts.the_split(c, gid, "ep72")
        self.assertEqual((s["why"], s["lost"], parts.standing(c, gid, s)["state"]), (None, [], "held"))

    # ── what was left out, by the records being signed ──
    def test_9b_words_left_out_are_asked_from_the_records_being_signed_whichever_part_waits(self):
        """What was left out where the parts divide is approved from the record being signed. Two parts that
        wait and say different things of it are not a split that can be sent, and the hosts' page says which
        says what. Once they agree the guest is asked in those words. When one part is then trimmed at the
        divide and reviewed again while the other stays signed, the stretch is asked at the part that waits,
        in its record's words, and kept in its approval; and the same the other way round."""
        c, parts, review = self.conn, self.parts, self.review
        g = self.guest("Sophie Germain")
        gid = g["id"]
        self.put_whole(g, "ep73")
        review.fetch(c, g, self.client)
        self.approve_whole(g, "ep73")

        def left(seconds, words):
            return [
                {"before": "ep73-2", "seconds": seconds, "spans": [[2400.0, 2400.0 + seconds]], "words": words.split()}
            ]

        def sync():
            review.fetch(c, g, self.client)
            return parts.the_split(c, gid, "ep73")

        def sign(form):
            return parts.sign(c, g, form, "203.0.113.9", "a phone")

        self.put_part([g], "ep73", 1, 2, dropped=left(3.0, "yeah so"))
        self.put_part([g], "ep73", 2, 2, dropped=left(11.2, "and that is the thing yeah so"))
        s = sync()
        self.assertEqual((s["kind"], parts.standing(c, gid, s)["state"]), ("dropped", "unsettled"))
        self.assertIn(
            "ep73-1 says 3 seconds was left out before ep73-2; ep73-2 says 11 seconds was left out before ep73-2",
            s["why"],
        )
        with self.assertRaisesRegex(parts.PartsError, "do not agree about what was left out"):
            parts.send(c, g, "ep73", "james@agentsee.work")
        title, body = parts.host_page(c, g, s, "James", "t")
        self.assertIn("The review records of the parts do not agree about what was left out", body)
        self.assertNotIn("/review/split/send", body)
        self.assertNotIn("/review/split/aside", body, "neither part is left from an earlier split")

        # part 1 reviewed again: both records say the same, and those are the words asked
        self.put_part([g], "ep73", 1, 2, rnd=2, dropped=left(11.2, "and that is the thing yeah so"))
        s = sync()
        self.assertIsNone(s["why"])
        guests.send_split(c, g, "ep73", "james@agentsee.work")
        seen = parts.look(c, g, s)
        asked = [(p["slug"], x["what"]) for p in seen["parts"] for x in p["asks"] if x["kind"] == "dropped"]
        self.assertEqual(
            asked,
            [("ep73-2", "11 seconds left out between part 1 and part 2: \u201cand that is the thing yeah so\u201d")],
        )
        sign(self.answers(g, "ep73"))

        # part 1 trimmed at its tail and reviewed again, part 2 signed: asked at part 1, from part 1's record
        self.put_part([g], "ep73", 1, 2, rnd=3, dropped=left(19.0, "one more thought before the break"))
        s = sync()
        self.assertIsNone(s["why"], "a part already signed is not held to the newer record")
        guests.send_split(c, g, "ep73", "james@agentsee.work")
        seen = parts.look(c, g, s)
        self.assertEqual([p["pending"] for p in seen["parts"]], [True, False])
        what = "19 seconds left out between part 1 and part 2: \u201cone more thought before the break\u201d"
        self.assertEqual([x["what"] for x in seen["parts"][0]["asks"] if x["kind"] == "dropped"], [what])
        self.assertEqual(seen["dropped"], 19.0)
        body = parts.review_page(c, g)[1]
        for want in (
            'name="ok:dropped:ep73-2" value="yes" form="split-sign" required',
            "<blockquote>one more thought before the break</blockquote>",
            "19 seconds left out where they",
            'name="no:dropped:ep73-2"',
        ):
            self.assertIn(want, body, want)
        self.assertNotIn("and that is the thing", body, "not the words of the record signed before")
        self.assertLess(body.index('id="part-1"'), body.index('id="dropped-ep73-2"'))
        self.assertLess(body.index('id="dropped-ep73-2"'), body.index('id="part-2"'), "shown at the part that waits")
        with self.assertRaisesRegex(parts.PartsError, "Not ticked: 19 seconds left out between part 1 and part 2"):
            sign(self.answers(g, "ep73", skip=["dropped:ep73-2"]))
        sign(self.answers(g, "ep73"))
        a = review.approval(c, gid, slug="ep73-1")
        self.assertEqual(a["round"], 3)
        self.assertIn({"kind": "dropped", "what": what, "answer": "approved"}, json.loads(a["split"])["new"])
        self.assertEqual(a["sha256"], hashlib.sha256(review.current(c, gid, "ep73-1")["record"].encode()).hexdigest())

        # and the other way round: part 2 reviewed again, part 1 signed
        self.put_part([g], "ep73", 2, 2, rnd=2, dropped=left(5.0, "right where was I"))
        s = sync()
        self.assertIsNone(s["why"])
        guests.send_split(c, g, "ep73", "james@agentsee.work")
        seen = parts.look(c, g, s)
        what = "5 seconds left out between part 1 and part 2: \u201cright where was I\u201d"
        self.assertEqual(
            [(p["slug"], x["what"]) for p in seen["parts"] for x in p["asks"] if x["kind"] == "dropped"],
            [("ep73-2", what)],
        )
        sign(self.answers(g, "ep73"))
        self.assertIn(
            {"kind": "dropped", "what": what, "answer": "approved"},
            json.loads(review.approval(c, gid, slug="ep73-2")["split"])["new"],
        )

    # ── sent twice, and taken back ──
    def test_9c_sending_twice_writes_once_and_a_sent_split_is_taken_back(self):
        """Rounds that are open, their mail gone, are not written about again by a form pressed twice; the
        hosts' page then asks for a tick of its own, and that mail says only that the page was sent again. A
        host takes the split back: it is recorded, the guest's page closes by every address, the whole
        recording stands in their office as they approved it, nothing reminds them, and a guest who never
        opened the page is not written to. Sent again and opened, then taken back, they are written to. A
        split that is all signed is not taken back."""
        c, parts, review = self.conn, self.parts, self.review
        req, SEE = self.serve()
        g = self.guest("Caroline Herschel", issue="AGE-73")
        gid = g["id"]
        me = self.cookie(g)
        self.put_whole(g, "ep74")
        review.fetch(c, g, self.client)
        self.approve_whole(g, "ep74")
        for k in (1, 2):
            self.put_part([g], "ep74", k, 2)
        guests.rounds(c)
        send = {"_t": web.CSRF, "s": "ep74", "sure": "yes"}
        take = {"_t": web.CSRF, "s": "ep74", "sure": "yes"}
        host = f"/guests/{gid}/review"
        self.assertNotIn(
            "/review/split/withdraw", req("GET", f"{host}?s=ep74")[2], "nothing sent, nothing to take back"
        )
        st, h, _ = req("POST", f"{host}/split/withdraw", take)
        self.assertIn("has+not+been+sent+to+Caroline+Herschel", h["Location"])
        st, h, _ = req("POST", f"{host}/split/send", send)
        self.assertIn("Sent+to+caroline%40example.com", h["Location"])

        # pressed twice: once is what was meant
        sent = len(FakeSMTP.sent)
        st, h, _ = req("POST", f"{host}/split/send", send)
        self.assertIn("These+rounds+were+sent+to+Caroline+Herschel+already", h["Location"])
        self.assertEqual(self.mails_of(sent, g), [])
        self.assertEqual([t["kind"] for t in parts.turns(c, gid, "ep74")], ["sent"])
        body = req("GET", f"{host}?s=ep74")[2]
        for want in (
            'name="again" value="yes" required',
            "Yes, send Caroline another mail about these same rounds",
            "This sends a second mail",
            "Caroline has not opened it yet.",
            f'action="{host}/split/withdraw"',
            "Caroline has not opened the page, so they are not written to",
        ):
            self.assertIn(want, body, want)
        self.assertNotIn('name="sure" value="yes" required> Yes, write to Caroline now', body)
        st, h, _ = req("POST", f"{host}/split/send", {"_t": web.CSRF, "s": "ep74", "again": "yes"})
        self.assertIn("Sent+to+caroline%40example.com", h["Location"])
        to, subject, text = self.mails_of(sent, g)[0]
        self.assertEqual((to, subject), (g["address"], "Your AgentSee episode in two parts: sent again"))
        self.assertIn("James and Abrar have sent you the page for your episode in two parts again.", text)
        self.assertNotIn("changed since you last saw it", text)

        # taken back, unopened: recorded, closed, and the guest is not written to
        st, h, _ = req("POST", f"{host}/split/withdraw", {"_t": web.CSRF, "s": "ep74"})
        self.assertIn("Tick+the+box+to+take+it+back", h["Location"])
        sent = len(FakeSMTP.sent)
        st, h, _ = req("POST", f"{host}/split/withdraw", take)
        self.assertIn("Taken+back+from+Caroline+Herschel", h["Location"])
        self.assertIn("They+were+not+written+to", h["Location"])
        told = self.mails_of(sent, g)
        self.assertEqual(
            [(to, s) for to, s, _ in told],
            [("hello@agentsee.work", "ep74 in two parts was taken back from Caroline Herschel")],
        )
        self.assertIn("Caroline Herschel was not written to: they had not opened the page", told[0][2])
        turn = parts.turns(c, gid, "ep74")[-1]
        self.assertEqual((turn["kind"], turn["who"]), ("withdrawn", "james@agentsee.work"))
        self.assertEqual(json.loads(turn["rounds"]), {"ep74-1": 1, "ep74-2": 1})
        s = parts.the_split(c, gid, "ep74")
        st_ = parts.standing(c, gid, s)
        self.assertEqual(
            (st_["state"], st_["seen"], st_["sent"], st_["withdrawn"]["id"]), ("held", False, None, turn["id"])
        )
        self.assertEqual([r["slug"] for r in review.listed(c, gid)], ["ep74"], "the whole recording stands again")
        st, h, body = req("GET", "/review", host=SEE, cookies=me)
        self.assertIn("<h1>The whole of it (ep74)</h1>", body)
        self.assertIn("You approved round 1 on ", body)
        self.assertNotIn("going out in two parts", body)
        st, h, body = req("GET", "/review?s=ep74", host=SEE, cookies=me)
        self.assertIn(
            "The page that showed this episode in parts is closed for now. Nothing about the parts is waiting",
            body,
            "the link in the first mail",
        )
        self.assertNotIn('id="split-sign"', body)
        self.assertEqual(req("GET", "/review?e=ep74-1", host=SEE, cookies=me)[0], 404)
        self.assertEqual(req("GET", "/review/captions.vtt?e=ep74-1", host=SEE, cookies=me)[0], 404)
        self.assertEqual(req("POST", "/review/split/approve", self.answers(g, "ep74"), SEE, me)[0], 400)
        self.assertEqual(self.approvals(g), 0)
        self.assertIsNone(self.remind.stage(c, guests.guest(c, gid)), "nothing reminds them of the parts")
        self.assertIn("Round 1 approved", req("GET", "/office", host=SEE, cookies=me)[2])
        said = self.said("split_withdrawn", self.jobs(g, "split_withdrawn")[-1])
        self.assertIn("James took ep74 in 2 parts (ep74-1 round 1, ep74-2 round 1) back from Caroline Herschel", said)
        self.assertIn("ep74 stands whole, as they approved it.", said)
        self.assertIn("Caroline Herschel was not written to: they had not opened the page.", said)
        body = req("GET", f"{host}?s=ep74")[2]
        self.assertIn("<b>Taken back</b> by james@agentsee.work on ", body)
        self.assertIn("They were not written to: they had not opened the page.", body)
        self.assertIn("Send the split to Caroline again", body)
        self.assertNotIn("/review/split/withdraw", body)
        st, h, _ = req("POST", f"{host}/split/withdraw", take)
        self.assertIn("was+taken+back+already", h["Location"])
        self.assertIn("ep74 in two parts: taken back; held", req("GET", f"/guests/{gid}")[2])
        self.assertIn("    taken back by james@agentsee.work on ", "\n".join(self.cli("split")))

        # sent again, opened, and taken back: now they are written to
        sent = len(FakeSMTP.sent)
        st, h, _ = req("POST", f"{host}/split/send", send)
        self.assertIn("Sent+to+caroline%40example.com", h["Location"])
        self.assertEqual(self.mails_of(sent, g)[0][1], "Your AgentSee episode in two parts: sent again")
        self.assertEqual(review.listed(c, gid), [])
        self.assertIn('id="split-sign"', req("GET", "/review", host=SEE, cookies=me)[2])
        self.assertTrue(json.loads(parts.turns(c, gid, "ep74")[-1]["detail"])["opened"])
        body = req("GET", f"{host}?s=ep74")[2]
        self.assertIn("Caroline opened it on ", body)
        self.assertIn("Caroline has opened its page, so they are sent a short mail", body)
        sent = len(FakeSMTP.sent)
        st, h, _ = req("POST", f"{host}/split/withdraw", take)
        self.assertIn("They+were+written+to", h["Location"])
        told = self.mails_of(sent, g)
        self.assertEqual(
            [(to, s) for to, s, _ in told],
            [
                (g["address"], "Your AgentSee episode in two parts: the page is closed for now"),
                ("hello@agentsee.work", "ep74 in two parts was taken back from Caroline Herschel"),
            ],
        )
        self.assertIn("There is nothing for you to do.", told[0][2])
        self.assertIn("Your approval of the episode as one piece stands as it was.", told[0][2])
        self.assertIn("since they had opened its page", told[1][2])
        self.assertTrue(json.loads(parts.turns(c, gid, "ep74")[-1]["detail"])["mailed"])

        # signed: there is nothing to take back
        guests.send_split(c, g, "ep74", "james@agentsee.work")
        st, h, _ = req("POST", "/review/split/approve", self.answers(g, "ep74"), SEE, me)
        self.assertEqual(st, 303)
        st, h, _ = req("POST", f"{host}/split/withdraw", take)
        self.assertIn("has+approved+every+part+as+it+stands", h["Location"])
        self.assertEqual(parts.turns(c, gid, "ep74")[-1]["kind"], "sent")
        self.assertNotIn("/review/split/withdraw", req("GET", f"{host}?s=ep74")[2])

    # ── a new round of the whole, and a part left from an earlier split ──
    def test_9d_a_new_round_of_the_whole_closes_the_split_and_a_part_left_over_is_set_aside(self):
        """A new round of the whole recording that arrives after its parts were sent is not swallowed: the
        split closes by itself, recorded as the engine's, the round is announced to the guest as the
        ordinary round it is and is theirs to watch, and the hosts are told once that the split closed. The
        recording is then split again, into two where it was three: the third part, still in the archive,
        keeps the two from being one split until a host sets it aside, which is recorded; it stays hidden
        from the guest, and a new round of it counts again."""
        c, parts, review = self.conn, self.parts, self.review
        req, SEE = self.serve()
        g = self.guest("Inge Lehmann", issue="AGE-73")
        gid = g["id"]
        me = self.cookie(g)
        host = f"/guests/{gid}/review"
        self.put_whole(g, "ep75")
        guests.rounds(c)
        self.approve_whole(g, "ep75")
        for k in (1, 2, 3):
            self.put_part([g], "ep75", k, 3)
        guests.rounds(c)
        guests.send_split(c, g, "ep75", "james@agentsee.work")
        self.assertEqual(review.listed(c, gid), [])

        # round 2 of the whole recording
        self.put_whole(g, "ep75", rnd=2)
        sent = len(FakeSMTP.sent)
        guests.rounds(c)
        told = self.mails_of(sent, g)
        self.assertEqual(
            sorted((to, s) for to, s, _ in told),
            [
                ("hello@agentsee.work", "Round 2 of The whole of it (ep75) is up for review (Inge Lehmann)"),
                ("hello@agentsee.work", "ep75 in parts is closed: a new round of ep75 arrived (Inge Lehmann)"),
                (g["address"], "Round 2 of your AgentSee episode is ready to watch"),
            ],
        )
        closed = next(t for _, s, t in told if "is closed" in s)
        self.assertIn("Round 2 of ep75 reached the archive after its parts were sent to Inge Lehmann", closed)
        self.assertIn("round 2 is with them as an ordinary round", closed)
        turn = parts.turns(c, gid, "ep75")[-1]
        kept = json.loads(turn["detail"])
        self.assertEqual((turn["kind"], turn["who"], kept["round"], kept["told"]), ("withdrawn", "engine", 2, True))
        st_ = parts.standing(c, gid, parts.the_split(c, gid, "ep75"))
        self.assertEqual((st_["seen"], st_["withdrawn"]["who"]), (False, "engine"))
        self.assertEqual([r["slug"] for r in review.listed(c, gid)], ["ep75"])
        st, h, body = req("GET", "/review", host=SEE, cookies=me)
        self.assertIn('action="/review/approve"', body, "the round is theirs to watch and approve, as any round")
        self.assertIn('name="round" value="2"', body)
        self.assertNotIn("going out in three parts", body)
        self.assertIn("is closed for now", req("GET", "/review?s=ep75", host=SEE, cookies=me)[2])
        self.assertIn("ep75 in three parts: closed by a new round of the whole; held", req("GET", f"/guests/{gid}")[2])
        self.assertEqual(req("POST", "/review/split/approve", self.answers(g, "ep75"), SEE, me)[0], 400)
        stage, since, w = self.remind.stage(c, guests.guest(c, gid))
        self.assertIn("Round 2", w["next"]["line"], "and it is the round they are reminded of")
        guests.rounds(c)
        self.assertEqual(len(self.mails_of(sent, g)), 3, "said once")
        said = self.said("split_withdrawn", self.jobs(g, "split_withdrawn")[-1])
        self.assertIn("Round 2 of ep75 reached the archive after ep75 in parts was sent to Inge Lehmann", said)
        body = req("GET", f"{host}?s=ep75")[2]
        self.assertIn("<b>Closed</b> on ", body)
        self.assertIn("round 2 of ep75 arrived after the parts were sent", body)

        # split again from round 2, into two: the third part is left from before
        for k in (1, 2):
            self.put_part([g], "ep75", k, 2, rnd=2, parent_round=2)
        review.fetch(c, g, self.client)
        s = parts.the_split(c, gid, "ep75")
        self.assertEqual((s["kind"], len(s["rows"])), ("count", 3))
        body = req("GET", f"{host}?s=ep75")[2]
        self.assertIn("do not agree on how many there are: one is left from an earlier split", body)
        self.assertIn(f'action="{host}/split/aside"', body)
        self.assertIn('name="part" value="ep75-3"', body)
        self.assertIn("ep75-3, round 1, says it is part 3 of 3, split from round 1.", body)
        self.assertNotIn("/review/split/send", body)
        aside = {"_t": web.CSRF, "s": "ep75", "part": "ep75-3"}
        st, h, _ = req("POST", f"{host}/split/aside", aside)
        self.assertIn("Tick+the+box+to+set+the+part+aside", h["Location"])
        self.assertIsNotNone(parts.the_split(c, gid, "ep75")["why"])
        st, h, _ = req("POST", f"{host}/split/aside", {**aside, "sure": "yes"})
        self.assertIn("Set+aside%3A+ep75-3+round+1.+The+parts+that+are+left+make+one+split.", h["Location"])
        turn = c.execute("SELECT * FROM split_turn WHERE guest=? AND kind='aside'", (gid,)).fetchone()
        row = review.current(c, gid, "ep75-3")
        self.assertEqual(
            (turn["who"], json.loads(turn["detail"])),
            (
                "james@agentsee.work",
                {"slug": "ep75-3", "round": 1, "sha256": hashlib.sha256(row["record"].encode()).hexdigest()},
            ),
        )
        s = parts.the_split(c, gid, "ep75")
        self.assertEqual(
            (s["why"], s["n"], [r["slug"] for r in s["rows"]], [r["slug"] for r in s["aside"]]),
            (None, 2, ["ep75-1", "ep75-2"], ["ep75-3"]),
        )
        self.assertEqual(parts.standing(c, gid, s)["state"], "held")
        self.assertEqual([r["slug"] for r in review.listed(c, gid)], ["ep75"], "set aside is still not the guest's")
        self.assertEqual(req("GET", "/review?e=ep75-3", host=SEE, cookies=me)[0], 404)
        st, h, _ = req("POST", f"{host}/split/aside", {**aside, "sure": "yes"})
        self.assertIn("ep75-3+is+set+aside+already", h["Location"])
        st, h, _ = req("POST", f"{host}/split/aside", {**aside, "part": "ep75-1", "sure": "yes"})
        self.assertIn("is+one+of+the+parts+of+ep75+as+it+stands", h["Location"])
        body = req("GET", f"{host}?s=ep75")[2]
        self.assertIn("Set aside, and no part of this split: ep75-3 round 1.", body)
        self.assertIn("<h1>Inge Lehmann: ep75 in two parts</h1>", body)
        self.assertIn("    set aside: ep75-3 round 1", "\n".join(self.cli("split")))
        guests.send_split(c, g, "ep75", "james@agentsee.work")
        st, h, body = req("GET", "/review?s=ep75", host=SEE, cookies=me)
        self.assertIn("<h1>Your episode is going out in two parts</h1>", body)
        self.assertNotIn("ep75-3", body)
        self.assertEqual(review.listed(c, gid), [], "and the whole recording retires again")

        # a new round of the part that was set aside counts again
        self.put_part([g], "ep75", 3, 3, rnd=2)
        review.fetch(c, g, self.client)
        s = parts.the_split(c, gid, "ep75")
        self.assertEqual((s["kind"], len(s["rows"]), s["aside"]), ("count", 3, []))

    # ── what a part says of the whole is fixed when it is sent ──
    def test_9e_what_a_part_says_of_the_whole_is_fixed_when_sent_and_a_sending_is_of_its_records(self):
        """Sent while the guest had not approved the whole recording, the parts are a full review and stay
        one: the whole cannot be approved from a page left open, and even with such an approval in the ledger
        the page, the ticks and the record say "in full" under that sending, with nothing cited. No approval
        in the ledger says "unchanged" without the approval it stands on, by key and hash. A later sending
        cites what exists then. And a part's record written again under the same round's number is not what
        was sent: it is held, and cannot be signed."""
        c, parts, review = self.conn, self.parts, self.review
        g = self.guest("Gerty Cori")
        gid = g["id"]
        self.put_whole(g, "ep76")
        review.fetch(c, g, self.client)
        for k in (1, 2):
            self.put_part([g], "ep76", k, 2, clips=[("one", "One", "clips/01-one.mp4")] if k == 1 else ())
        review.fetch(c, g, self.client)
        guests.send_split(c, g, "ep76", "james@agentsee.work")
        self.assertIsNone(json.loads(parts.turns(c, gid, "ep76")[-1]["detail"])["cites"]["approval"])

        def sign(form):
            return parts.sign(c, g, form, "203.0.113.9", "a phone")

        # the retired whole, from a page left open
        with self.assertRaisesRegex(review.ReviewError, "This episode is going out in parts now"):
            self.approve_whole(g, "ep76")
        self.assertIsNone(review.approval(c, gid, slug="ep76"))
        # and were it approved all the same, as it could be before: nothing flips under this sending
        with unittest.mock.patch.object(review, "listed", review.of_guest):
            self.approve_whole(g, "ep76")
        s = parts.the_split(c, gid, "ep76")
        self.assertIsNotNone(parts.earlier(c, gid, s)[0], "the ledger has the approval")
        seen = parts.look(c, g, s)
        self.assertEqual(
            ([p["carried"] for p in seen["parts"]], seen["a"], seen["why"]),
            ([False, False], None, "the parts were sent before they had approved ep76 whole"),
        )
        self.assertEqual([p["asks"][0]["kind"] for p in seen["parts"]], ["edit", "edit"])
        self.assertIsNone(seen["parts"][0]["clips"][0]["before"], "its clip is asked, not carried")
        body = parts.review_page(c, g)[1]
        self.assertNotIn("What has not changed", body)
        self.assertIn('name="ok:edit:ep76-1"', body)
        s, done, keys, mailed = sign(self.answers(g, "ep76"))
        for a in done:
            d = json.loads(a["split"])
            self.assertEqual((d["shown"], d["parent"]["approval"], d["parent"]["sha256"]), ("in full", None, None))

        # a later sending cites what exists then: part 1's next round is unchanged, with a real citation
        self.put_part([g], "ep76", 1, 2, rnd=2, clips=[("one", "One", "clips/01-one.mp4")])
        review.fetch(c, g, self.client)
        guests.send_split(c, g, "ep76", "james@agentsee.work")
        s, done, keys, mailed = sign(self.answers(g, "ep76"))
        d = json.loads(done[0]["split"])
        key = f"guests/{gid}/episodes/ep76/approval.json"
        self.assertEqual(
            (d["shown"], d["parent"]["approval"], d["parent"]["sha256"]),
            ("unchanged", key, hashlib.sha256(self.body_of(key)).hexdigest()),
        )
        for a in c.execute("SELECT * FROM approval WHERE split IS NOT NULL").fetchall():  # every test's, so far
            d = json.loads(a["split"])
            if d["shown"] == "unchanged":
                self.assertTrue(d["parent"]["approval"] and d["parent"]["sha256"] and d["parent"]["review"], a["slug"])

        # the same round's number, another record: not what was sent
        doc = self.put_part([g], "ep76", 2, 2, rnd=2)
        review.fetch(c, g, self.client)
        guests.send_split(c, g, "ep76", "james@agentsee.work")
        s = parts.the_split(c, gid, "ep76")
        self.assertEqual(parts.standing(c, gid, s)["state"], "open")
        form = self.answers(g, "ep76")
        doc["split"].update(verdict="fresh", carries=False, reason="a cut was made in it after the round was approved")
        self.stage.put_json(self.s3, "archive-test", self.stage.guest_key(gid, "ep76-2", "review.json"), doc)
        review.fetch(c, g, self.client)
        s = parts.the_split(c, gid, "ep76")
        self.assertEqual(parts.rounds_of(s), {"ep76-1": 2, "ep76-2": 2}, "no round moved")
        st_ = parts.standing(c, gid, s)
        self.assertEqual((st_["state"], st_["sent"], st_["seen"]), ("held", None, True))
        with self.assertRaisesRegex(parts.PartsError, "with James and Abrar just now"):
            sign(form)
        self.assertIn("James and Abrar are getting a new round of it ready", parts.review_page(c, g)[1])
        self.assertIn(
            "A round before this one was sent; this one has not been.", parts.host_page(c, g, s, "James", "t")[1]
        )
        guests.send_split(c, g, "ep76", "james@agentsee.work")
        s, done, keys, mailed = sign(self.answers(g, "ep76"))
        self.assertEqual(json.loads(done[0]["split"])["shown"], "in full")

    # ── the copies in the archive ──
    def test_9f_a_copy_the_archive_did_not_get_is_said_and_is_written_again_from_the_ledger(self):
        """The archive refuses one part's approval.json at the signature. The ledger has both approvals; the
        issue's comment and the hosts' page name the copy that is missing and the command that writes it, and
        the workstation's gate refuses that part meanwhile. `engine.py split mirror --dry-run` says what
        would be written and writes nothing; without it the copy is written, the bytes the ledger kept, and a
        second run writes nothing. Then the whole recording's approval is lost from the archive: the split
        cannot be sent, the message names the command, and after it the parts cite the copy again."""
        c, parts, review = self.conn, self.parts, self.review
        req, SEE = self.serve()
        g = self.guest("Jocelyn Bell", issue="AGE-73")
        gid = g["id"]
        me = self.cookie(g)
        self.put_whole(g, "ep78")
        review.fetch(c, g, self.client)
        self.approve_whole(g, "ep78")
        for k in (1, 2):
            self.put_part([g], "ep78", k, 2)
        review.fetch(c, g, self.client)
        for hostname in ("James", "Abrar"):
            parts.approve_as_host(c, g, "ep78", hostname, f"{hostname.lower()}@agentsee.work", "203.0.113.1", "a desk")
        guests.send_split(c, g, "ep78", "james@agentsee.work")
        one, two = (f"guests/{gid}/episodes/ep78-{k}/approval.json" for k in (1, 2))
        put = self.client.put

        def refusing(key, path, *a, **kw):
            if key == two:
                raise archive.ArchiveError(f"PUT {key}: 503 Slow Down")
            return put(key, path, *a, **kw)

        with unittest.mock.patch.object(self.client, "put", refusing):
            st, h, _ = req("POST", "/review/split/approve", self.answers(g, "ep78"), SEE, me)
        self.assertEqual(st, 303, "the signature stands: the ledger has it")
        self.assertEqual(self.approvals(g), 2)
        self.assertIn(one, FakeR2.state["objects"])
        self.assertNotIn(two, FakeR2.state["objects"])
        job = self.jobs(g, "split_approved")[-1]
        self.assertEqual((job["copies"], job["missing"]), ([one], [two]))
        said = self.said("split_approved", job)
        self.assertIn(f"In the archive: {one}. Not in the archive: {two}.", said)
        self.assertIn(f"`engine.py split mirror {gid} ep78` writes them again from the ledger", said)
        self.assertNotIn("`episode.py approve` reads each part's", said)
        self.assertEqual(self.gate(g, "ep78-1")[1], [])
        self.assertIn(f"has not approved: no {two} in the archive", " ".join(self.gate(g, "ep78-2")[1]))
        body = req("GET", f"/guests/{gid}/review?s=ep78")[2]
        self.assertIn(f"<b>Not in the archive:</b> {two}.", body)
        self.assertIn(f"<code>engine.py split mirror {gid} ep78</code>", body)

        def mirror(*more):
            return [" ".join(ln.split()) for ln in self.cli("split", "mirror", gid, "ep78", *more)]

        out = mirror("--dry-run")
        self.assertIn(f"would be written {two} (the archive has no copy)", out)
        self.assertIn(f"in the archive {one}", out)
        self.assertEqual(out[-1], "1 to write; nothing was written")
        self.assertNotIn(two, FakeR2.state["objects"])
        out = mirror()
        self.assertIn(f"written {two} (the archive has no copy)", out)
        self.assertEqual(out[-1], "every record is in the archive")
        a = review.approval(c, gid, slug="ep78-2")
        self.assertEqual(self.body_of(two), a["record_json"].encode(), "the bytes the ledger kept at the signature")
        self.assertEqual(json.loads(self.body_of(two))["split"], json.loads(a["split"]))
        self.assertEqual(self.body_of(one), review.approval(c, gid, slug="ep78-1")["record_json"].encode())
        out = mirror()
        self.assertEqual([ln for ln in out if not ln.startswith("in the archive")], ["every record is in the archive"])
        self.assertEqual(len(out), 9, "the whole's two, each part's two, and each part's hosts.json")
        self.assertEqual(self.gate(g, "ep78-2")[1], [], "and the workstation reads it")
        self.assertNotIn("Not in the archive", req("GET", f"/guests/{gid}/review?s=ep78")[2])

        # the hosts' mirror of a part, which the workstation's gate reads
        hosts = "episodes/ep78-2/review/hosts.json"
        was = self.body_of(hosts)
        del FakeR2.state["objects"][hosts]
        self.assertIn("James has not approved round 1 on the engine", " ".join(self.gate(g, "ep78-2")[1]))
        found = {k: state for k, state, _ in parts.mirror(c, g, "ep78", self.client, dry_run=True)}
        self.assertEqual(found[hosts], "missing")
        self.assertEqual({state for k, state in found.items() if k != hosts}, {"there"})
        found = {k: state for k, state, _ in parts.mirror(c, g, "ep78", self.client)}
        self.assertEqual((found[hosts], self.body_of(hosts)), ("written", was))
        self.assertEqual(self.gate(g, "ep78-2")[1], [])

        # the whole recording's approval, which the parts cite: lost, nothing can be sent until it is back
        whole = f"guests/{gid}/episodes/ep78/approval.json"
        was = self.body_of(whole)
        self.put_part([g], "ep78", 1, 2, rnd=2)
        review.fetch(c, g, self.client)
        del FakeR2.state["objects"][whole]
        with self.assertRaisesRegex(parts.PartsError, f"`engine.py split mirror {gid} ep78` writes the copy again"):
            parts.send(c, g, "ep78", "james@agentsee.work")
        found = {k: state for k, state, _ in parts.mirror(c, g, "ep78", self.client, dry_run=True)}
        self.assertEqual(found[whole], "missing")
        self.assertNotIn(whole, FakeR2.state["objects"], "a dry run writes nothing")
        found = {k: state for k, state, _ in parts.mirror(c, g, "ep78", self.client)}
        self.assertEqual(found[whole], "written")
        self.assertEqual(self.body_of(whole), was, "byte for byte")
        guests.send_split(c, g, "ep78", "james@agentsee.work")
        cites = json.loads(parts.turns(c, gid, "ep78")[-1]["detail"])["cites"]
        self.assertEqual((cites["approval"], cites["sha256"]), (whole, hashlib.sha256(was).hexdigest()))

    # ── two guests, one recording ──
    def test_9g_the_hosts_approval_is_the_episodes_whichever_guests_page_it_was_given_on(self):
        """Two guests on one recording in parts. James approves every part from the first guest's page and
        Abrar from the second's: each part's hosts.json carries both, both pages say both approved, and the
        workstation's gate asks for no host. The same for an ordinary episode with two guests, where a host
        who approved on one page is told so on the other, and goes ahead from either."""
        c, review = self.conn, self.review
        req, SEE = self.serve()
        tu, nettie = self.guest("Tu Youyou"), self.guest("Nettie Stevens")
        for k in (1, 2):
            self.put_part([tu, nettie], "ep79", k, 2, verdict="unreviewed", parent_round=None)
        guests.rounds(c)
        abrar = {"Cf-Access-Authenticated-User-Email": "abrar@agentsee.work"}
        approve = {"_t": web.CSRF, "s": "ep79"}
        st, h, _ = req("POST", f"/guests/{tu['id']}/review/split/approve", approve)
        self.assertIn("Approved+as+James", h["Location"])
        st, h, _ = req("POST", f"/guests/{nettie['id']}/review/split/approve", approve, headers=abrar)
        self.assertIn("Approved+as+Abrar", h["Location"])
        for slug in ("ep79-1", "ep79-2"):
            mirror = json.loads(self.body_of(f"episodes/{slug}/review/hosts.json"))
            self.assertEqual([a["host"] for a in mirror["approvals"]], ["James", "Abrar"], slug)
            for g in (tu, nettie):
                why = self.gate(g, slug)[1]
                self.assertEqual([w for w in why if "on the engine" in w], [], f"{slug}, {g['name']}: {why}")
        for g in (tu, nettie):
            body = req("GET", f"/guests/{g['id']}/review?s=ep79")[2]
            self.assertIn("Hosts: <b>James</b> approved every part, <b>Abrar</b> approved every part.", body)
            self.assertNotIn("Approve both parts as James", body)
        st, h, _ = req("POST", f"/guests/{nettie['id']}/review/split/approve", approve)
        self.assertIn("You+approved+every+part+in+two+parts+already", h["Location"])
        self.assertEqual(c.execute("SELECT COUNT(*) FROM host_approval WHERE slug LIKE 'ep79-%'").fetchone()[0], 4)

        # an ordinary episode with two guests
        for slug in ("ep80", "ep81"):
            doc = self.put_round(tu, slug)
            self.stage.put_json(self.s3, "archive-test", self.stage.guest_key(nettie["id"], slug, "review.json"), doc)
        for g in (tu, nettie):
            review.fetch(c, g, self.client)
        desk = ("203.0.113.1", "a desk")
        review.approve_as_host(c, tu, "ep80", "James", "james@agentsee.work", *desk)
        told = review.approve_as_host(c, nettie, "ep80", "Abrar", "abrar@agentsee.work", *desk)
        self.assertEqual((told["approved"], told["waiting"]), (["James", "Abrar"], []))
        mirror = json.loads(self.body_of("episodes/ep80/review/hosts.json"))
        self.assertEqual([a["host"] for a in mirror["approvals"]], ["James", "Abrar"])
        self.assertEqual(
            mirror["sha256"], hashlib.sha256(review.current(c, tu["id"], "ep80")["record"].encode()).hexdigest()
        )
        for g in (tu, nettie):
            self.assertEqual([w for w in self.gate(g, "ep80")[1] if "on the engine" in w], [], g["name"])
            self.assertEqual(
                [r["host"] for r in review.host_approvals(c, g["id"], review.current(c, g["id"], "ep80"))],
                ["James", "Abrar"],
            )
        with self.assertRaisesRegex(review.ReviewError, "You approved round 1 already"):
            review.approve_as_host(c, nettie, "ep80", "James", "james@agentsee.work", *desk)
        # going ahead without the other host, from the page the approval was not given on
        review.approve_as_host(c, tu, "ep81", "James", "james@agentsee.work", *desk)
        told = review.force_as_host(c, nettie, "ep81", "James", "james@agentsee.work", desk[0])
        self.assertEqual((told["without"], told["waiting"]), (["Abrar"], []))
        mirror = json.loads(self.body_of("episodes/ep81/review/hosts.json"))
        self.assertTrue(mirror["approvals"][0]["forced"])
        self.assertEqual([w for w in self.gate(tu, "ep81")[1] if "on the engine" in w], [])


class SeymourTest(unittest.TestCase):
    """A Seymour of their own (AGE-159), on a ledger of its own: one owner to a pose or chain and one to a
    person, by the table; the reserved ones refused; a swap that frees what was left; a host's own, with no
    head start; a host's assignment and release; the records in the archive; the pages on both hosts."""

    @classmethod
    def setUpClass(cls):
        import seymour

        cls.seymour = seymour
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.db = pathlib.Path(cls.tmp.name) / "ledger.sqlite"
        cls.r2 = http.server.HTTPServer(("127.0.0.1", 0), FakeR2)
        threading.Thread(target=cls.r2.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.r2.server_close)
        cls.addClassCleanup(cls.r2.shutdown)
        client = archive.Client(
            {
                "R2_ACCOUNT_ID": "acct",
                "R2_ARCHIVE_BUCKET": "archive-test",
                "AWS_ACCESS_KEY_ID": "AKID",
                "AWS_SECRET_ACCESS_KEY": "secret",
                "R2_ENDPOINT": f"http://127.0.0.1:{cls.r2.server_address[1]}",
            }
        )
        patch = unittest.mock.patch.object(archive, "Client", lambda env=None: client)
        patch.start()
        cls.addClassCleanup(patch.stop)
        mail.SMTP = FakeSMTP
        os.environ.update(MAIL_USER="office", MAIL_PASSWORD="office-pass", ENGINE_USER="james@agentsee.work")
        cls.addClassCleanup(lambda: [os.environ.pop(k, None) for k in ("MAIL_USER", "MAIL_PASSWORD", "ENGINE_USER")])
        c = ledger.connect(cls.db)
        cls.addClassCleanup(c.close)
        cls.conn = c
        cls.guests = {}
        for name in ("Besar Krasniqi", "Ada Lovelace", "Grace Hopper"):
            g = guests.create(c, name, f"{name.split()[0].lower()}@example.com", None, "tester")
            now = ledger.now()
            c.execute(
                "UPDATE guest SET state='claimed', claimed_at=?, signed_at=?, signed_version=1 WHERE id=?",
                (now, now, g["id"]),
            )
            cls.guests[name.split()[0]] = g["id"]
        for first in ("Besar", "Ada"):  # their episodes are there to watch; Grace's is not yet
            cls.round(c, cls.guests[first], f"{first.lower()}-ep")

    @staticmethod
    def round(c, gid, slug):
        doc = {"slug": slug, "round": 1, "at": "2026-11-24T10:00:00", "title": f"An episode ({slug})", "files": {}}
        c.execute(
            "INSERT INTO episode_review (guest, slug, round, record, release, seen_at, fetched_at) "
            "VALUES (?,?,?,?,?,?,?)",
            (gid, slug, 1, json.dumps(doc, sort_keys=True), json.dumps({"clips": []}), ledger.now(), ledger.now()),
        )

    def g(self, first):
        return guests.guest(self.conn, self.guests[first])

    def stored(self, key):
        return json.loads(FakeR2.state["objects"][key]["body"])

    def test_1_the_board(self):
        """What may be claimed: 19 poses and 12 chains; the show's three and six are not among them, and the
        cards' chains are reserved (tools/cards.py names them)."""
        sy = self.seymour
        free = sy.claimable()
        self.assertEqual((sum(k == "pose" for k, _ in free), sum(k == "chain" for k, _ in free)), (19, 12))
        names = {(k, item["name"]) for k, item in free}
        for kind, name in (
            ("pose", "attentive"),
            ("pose", "asleep"),
            ("pose", "closed"),
            ("chain", "blink"),
            ("chain", "listen"),
            ("chain", "idle"),
            ("chain", "intro"),
            ("chain", "signoff"),
            ("chain", "sleep"),
        ):
            self.assertNotIn((kind, name), names)
            self.assertTrue(sy.reserved(kind, name))
        self.assertIn(("pose", "wry"), names)
        self.assertIn(("chain", "eyeroll"), names)

    def test_2_claim_taken_swap(self):
        """First come, first served: a claim; the same one refused to the next guest; the reserved, the unknown
        and the too-early refused; a swap frees what was left; every step an event, and the archive's copies."""
        sy, c = self.seymour, self.conn
        told = sy.take(c, "pose", "wry", "besar@example.com", guest=self.g("Besar"))
        self.assertEqual((told["what"], told["seymour"], told["how"], told["was"]), ("pose", "wry", "claimed", None))
        row = sy.of_guest(c, self.guests["Besar"])
        self.assertEqual(
            (row["kind"], row["name"], row["how"], row["slug"], row["round"]), ("pose", "wry", "claimed", "besar-ep", 1)
        )
        with self.assertRaisesRegex(sy.SeymourError, "wry is Besar Krasniqi's"):
            sy.take(c, "pose", "wry", "ada@example.com", guest=self.g("Ada"))
        self.assertIsNone(sy.of_guest(c, self.guests["Ada"]), "a refused claim leaves nothing")
        with self.assertRaisesRegex(sy.SeymourError, "yours already"):
            sy.take(c, "pose", "wry", "besar@example.com", guest=self.g("Besar"))
        for kind, name in (("pose", "attentive"), ("chain", "signoff"), ("chain", "intro")):
            with self.assertRaisesRegex(sy.SeymourError, "the show's own"):
                sy.take(c, kind, name, "ada@example.com", guest=self.g("Ada"))
        for kind, name in (("pose", "smug"), ("chain", "wry"), ("hat", "wry")):
            with self.assertRaisesRegex(sy.SeymourError, "from the board"):
                sy.take(c, kind, name, "ada@example.com", guest=self.g("Ada"))
        with self.assertRaisesRegex(sy.SeymourError, "from the board"):
            sy.parse("pose:smug")
        self.assertEqual(sy.parse("chain:eyeroll"), ("chain", "eyeroll"))
        self.assertTrue(sy.may_pick(c, self.g("Ada")))
        self.assertFalse(sy.may_pick(c, self.g("Grace")), "nothing to watch yet, and nothing given")

        # the table itself holds the rule, whatever the code above it does
        with self.assertRaises(sqlite3.IntegrityError, msg="one owner to a pose"):
            c.execute(
                "INSERT INTO claim (kind, name, owner, guest, shown, how, by, at) VALUES ('pose','wry','guest:x','x','X','claimed','x','t')"
            )
        with self.assertRaises(sqlite3.IntegrityError, msg="one to a person"):
            c.execute(
                "INSERT INTO claim (kind, name, owner, guest, shown, how, by, at) VALUES ('pose','sad',?,?,'B','claimed','b','t')",
                (f"guest:{self.guests['Besar']}", self.guests["Besar"]),
            )

        # the archive: the guest's record beside their approval, and the board
        doc = self.stored(f"guests/{self.guests['Besar']}/claim.json")
        self.assertEqual(
            (doc["kind"], doc["name"], doc["by"], doc["how"]), ("pose", "wry", "besar@example.com", "claimed")
        )
        self.assertEqual(doc["review"], {"slug": "besar-ep", "round": 1})
        self.assertEqual([(h["what"], h["name"]) for h in doc["history"]], [("claimed", "wry")])
        board = self.stored("seymour/claims.json")
        self.assertEqual(
            [(x["kind"], x["name"], x["owner"], x["guest"], x["host"]) for x in board["claims"]],
            [("pose", "wry", "Besar Krasniqi", self.guests["Besar"], None)],
        )

        # a swap: the chain is his, the pose is free again and the next guest takes it
        told = sy.take(c, "chain", "eyeroll", "besar@example.com", guest=self.g("Besar"))
        self.assertEqual((told["how"], told["was"]), ("swapped", "the pose wry"))
        self.assertIsNone(sy.holder(c, "pose", "wry"))
        self.assertEqual(c.execute("SELECT COUNT(*) FROM claim").fetchone()[0], 1, "one each, never two")
        sy.take(c, "pose", "wry", "ada@example.com", guest=self.g("Ada"))
        doc = self.stored(f"guests/{self.guests['Besar']}/claim.json")
        self.assertEqual((doc["kind"], doc["name"]), ("chain", "eyeroll"))
        self.assertEqual([h["what"] for h in doc["history"]], ["claimed", "swapped"])
        self.assertEqual(doc["history"][1]["was"], {"kind": "pose", "name": "wry"})
        events = c.execute("SELECT who, what, guest FROM event WHERE what LIKE 'seymour:%' ORDER BY id").fetchall()
        self.assertEqual(
            [(e["who"], e["what"]) for e in events],
            [
                ("besar@example.com", "seymour:claimed"),
                ("besar@example.com", "seymour:swapped"),
                ("ada@example.com", "seymour:claimed"),
            ],
        )
        # the name others see is the one the guest asked to be shown by, as of today
        c.execute("UPDATE guest SET shown_name='Ada, Countess of Lovelace' WHERE id=?", (self.guests["Ada"],))
        self.assertEqual(sy.shown(c, sy.holder(c, "pose", "wry")), "Ada, Countess of Lovelace")
        c.execute("UPDATE guest SET shown_name=NULL WHERE id=?", (self.guests["Ada"],))

    def test_3_two_at_once(self):
        """Two connections claiming the same pose in the same moment: one has it, the other is told."""
        sy = self.seymour
        c = self.conn
        a = guests.create(c, "Race One", "one@example.com", None, "tester")
        b = guests.create(c, "Race Two", "two@example.com", None, "tester")
        gate, got = threading.Barrier(2), []

        def claim(g):
            conn = ledger.connect(self.db)
            try:
                gate.wait(timeout=5)
                sy.take(conn, "pose", "cold", g["address"], guest=g)
                got.append(("won", g["name"]))
            except sy.SeymourError as e:
                got.append(("lost", str(e)))
            finally:
                conn.close()

        threads = [threading.Thread(target=claim, args=(g,)) for g in (a, b)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        self.assertEqual(sorted(x[0] for x in got), ["lost", "won"], got)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM claim WHERE kind='pose' AND name='cold'").fetchone()[0], 1)
        sy.release(c, "pose", "cold", "tester")

    def test_4_hosts(self):
        """A host's own, by the same rule and with no head start; a host's assignment for a guest, which is
        the guest's to swap; a host's release, which frees it; all recorded with the host's name."""
        sy, c = self.seymour, self.conn
        with self.assertRaisesRegex(sy.SeymourError, "wry is Ada Lovelace's"):
            sy.take(c, "pose", "wry", "james@agentsee.work", host="James")
        with self.assertRaisesRegex(sy.SeymourError, "hosts are James and Abrar"):
            sy.take(c, "pose", "sad", "eve@agentsee.work", host="Eve")
        self.assertIsNone(sy.take(c, "chain", "deadpan", "james@agentsee.work", host="James"))
        sy.take(c, "pose", "delighted", "james@agentsee.work", host="James")  # a swap, like anyone's
        self.assertIsNone(sy.holder(c, "chain", "deadpan"))
        self.assertEqual(sy.of_host(c, "James")["name"], "delighted")
        with self.assertRaisesRegex(sy.SeymourError, "delighted is James's"):
            sy.take(c, "pose", "delighted", "grace@example.com", guest=self.g("Grace"))

        # an assignment: Grace has no episode to watch yet, and a host gives her one
        told = sy.take(c, "pose", "curious", "abrar@agentsee.work", guest=self.g("Grace"), how="assigned")
        self.assertEqual((told["how"], told["seymour"]), ("assigned", "curious"))
        row = sy.of_guest(c, self.guests["Grace"])
        self.assertEqual((row["how"], row["by"]), ("assigned", "abrar@agentsee.work"))
        self.assertTrue(sy.may_pick(c, self.g("Grace")), "what a host gave is hers to swap")
        told = sy.take(c, "pose", "sad", "grace@example.com", guest=self.g("Grace"))
        self.assertEqual((told["how"], told["was"]), ("swapped", "the pose curious"))
        doc = self.stored(f"guests/{self.guests['Grace']}/claim.json")
        self.assertEqual(
            [(h["what"], h["by"]) for h in doc["history"]],
            [("assigned", "abrar@agentsee.work"), ("swapped", "grace@example.com")],
        )

        # a release: hers is free again, her record says none, the board no longer names her
        with self.assertRaisesRegex(sy.SeymourError, "Nobody holds"):
            sy.release(c, "pose", "curious", "james@agentsee.work")
        was = sy.release(c, "pose", "sad", "james@agentsee.work")
        self.assertEqual(was["guest"], self.guests["Grace"])
        self.assertIsNone(sy.of_guest(c, self.guests["Grace"]))
        doc = self.stored(f"guests/{self.guests['Grace']}/claim.json")
        self.assertEqual(
            (doc["kind"], doc["name"], doc["history"][-1]["what"], doc["history"][-1]["by"]),
            (None, None, "released", "james@agentsee.work"),
        )
        board = self.stored("seymour/claims.json")["claims"]
        self.assertEqual(
            sorted((x["kind"], x["name"], x["owner"], x["host"]) for x in board),
            [
                ("chain", "eyeroll", "Besar Krasniqi", None),
                ("pose", "delighted", "James", "James"),
                ("pose", "wry", "Ada Lovelace", None),
            ],
        )
        sy.take(c, "pose", "sad", "ada@example.com", guest=self.g("Ada"))  # free again, so the next person may
        sy.take(c, "pose", "wry", "ada@example.com", guest=self.g("Ada"))
        done = sy.mirror_all(c)  # everything again, as `engine.py seymour --mirror` does
        self.assertEqual(done[0], "seymour/claims.json")
        for gid in self.guests.values():
            self.assertIn(f"guests/{gid}/claim.json", done)

    def test_5_approval(self):
        """The approval's record carries what the guest held when they signed; a swap afterwards rewrites
        claim.json and leaves the approval as it was signed."""
        import review

        sy, c = self.seymour, self.conn
        g = self.g("Besar")
        row = review.current(c, g["id"], "besar-ep")
        form = {
            "round": "1",
            "name": "Besar Krasniqi",
            "agree": "yes",
            "signature": "data:image/png;base64," + base64.b64encode(test_png()).decode(),
        }
        review.approve(c, g, form, "203.0.113.9", "a phone")
        akey = f"guests/{g['id']}/episodes/besar-ep/approval.json"
        doc = self.stored(akey)
        self.assertEqual(
            (doc["seymour"]["kind"], doc["seymour"]["name"], doc["seymour"]["how"]), ("chain", "eyeroll", "claimed")
        )
        self.assertIn("Seymour</td><td>the chain eyeroll, theirs since", review.approval(c, g["id"], row)["html"])
        before = FakeR2.state["objects"][akey]["body"]
        sy.take(c, "chain", "doubletake", "besar@example.com", guest=g)
        self.assertEqual(FakeR2.state["objects"][akey]["body"], before)
        self.assertEqual(self.stored(f"guests/{g['id']}/claim.json")["name"], "doubletake")
        # a guest who approves without one: the record says none
        ada = self.g("Ada")
        sy.release(c, "pose", "wry", "james@agentsee.work")
        review.approve(c, ada, {**form, "name": "Ada Lovelace"}, "203.0.113.9", "a phone")
        self.assertIsNone(self.stored(f"guests/{ada['id']}/episodes/ada-ep/approval.json")["seymour"])
        sy.take(c, "pose", "wry", "ada@example.com", guest=ada)

    def test_6_pages(self):
        """Both hosts' pages: the review's section under the clips and above the approval, every face with
        its data; a claim from the page, live and as a form; a taken one not offered to the next guest; the
        guest's own page and the office's card; the engine's board, a host's claim, an assignment and a
        release from a guest's page, each behind the form token."""
        sy, c = self.seymour, self.conn
        web.STATE["ledger"] = str(self.db)
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), web.App)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        base = f"http://127.0.0.1:{srv.server_address[1]}"
        SEE = guests.HOST

        def req(method, path, data=None, host=None, cookies=None, headers=None):
            hdr = dict(headers or {})
            if host:
                hdr["Host"] = host
            if cookies:
                hdr["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
            body = urllib.parse.urlencode(data).encode() if data is not None else None
            r = urllib.request.Request(base + path, data=body, method=method, headers=hdr)
            try:
                with urllib.request.build_opener(NoRedirect).open(r, timeout=10) as resp:
                    return resp.status, resp.headers, resp.read().decode(errors="replace")
            except urllib.error.HTTPError as e:
                with e:
                    return e.code, e.headers, e.read().decode(errors="replace")

        def signed_in(first):
            sid = guests.start_session(c, self.guests[first], f"{first.lower()}@example.com", "127.0.0.1", "test")
            return {guests.SESSION_COOKIE: guests.session_cookie(sid)}

        besar, ada, grace = signed_in("Besar"), signed_in("Ada"), signed_in("Grace")
        self.assertEqual(req("GET", "/seymour", host=SEE)[0], 303, "nothing without a session")

        # ── the guest's side ──
        st, h, body = req("GET", "/review", host=SEE, cookies=ada)
        self.assertEqual(st, 200)
        self.assertLess(body.index('id="notes"'), body.index('id="seymour"'), "under the episode and its notes")
        self.assertLess(body.index('id="seymour"'), body.index('id="approve"'), "and above the approval")
        for s in (
            "Your Seymour",
            'data-seymour="pose:wry"',
            'action="/seymour/claim"',
            'name="back" value="review"',
            "/assets/seymour-data.js",
            "/assets/seymour-core.js",
            "/assets/seymour-face.js",
            "/assets/seymour-face.css",
        ):
            self.assertIn(s, body, s)
        self.assertNotIn(
            "style=",
            body[body.index('id="seymour"') : body.index('id="approve"')],
            "the policy refuses a style attribute",
        )
        self.assertEqual(body.count('name="pick"'), 31, "every claimable pose and chain, and no reserved one")
        self.assertNotIn('value="pose:attentive"', body)
        self.assertNotIn('value="chain:signoff"', body)
        self.assertIn('<label class="seyopt mine"><input type="radio" name="pick" value="pose:wry" disabled>', body)
        self.assertRegex(
            body,
            r'<label class="seyopt taken"><input type="radio" name="pick" value="chain:doubletake" disabled>.*?Besar Krasniqi&#8217;s',
        )
        self.assertRegex(
            body,
            r'<label class="seyopt taken"><input type="radio" name="pick" value="pose:delighted" disabled>.*?James&#8217;s',
        )
        for name in ("seymour-data.js", "seymour-core.js", "seymour-face.js", "seymour-face.css"):
            self.assertEqual(req("GET", f"/assets/{name}", host=SEE)[0], 200, name)
            self.assertEqual(req("GET", f"/assets/{name}")[0], 200, name)

        st, h, body = req(
            "POST", "/seymour/claim", {"pick": "chain:doubletake", "back": "review"}, SEE, ada, {"X-Office": "live"}
        )
        self.assertEqual(st, 400)
        self.assertIn("doubletake is Besar Krasniqi's", json.loads(body)["error"])
        st, h, body = req("POST", "/seymour/claim", {"pick": "pose:closed", "back": "seymour"}, SEE, ada)
        self.assertEqual(st, 400)
        self.assertIn("the show&#x27;s own", body)
        st, h, body = req(
            "POST", "/seymour/claim", {"pick": "pose:bored", "back": "review"}, SEE, ada, {"X-Office": "live"}
        )
        self.assertEqual(st, 200)
        j = json.loads(body)
        self.assertEqual((j["ok"], j["sections"][0]["id"]), (True, "seymour"))
        self.assertIn("The pose bored is yours.", j["sections"][0]["html"])
        self.assertTrue(j["sections"][0]["html"].startswith('<section class="section engine-section" id="seymour">'))
        self.assertEqual(sy.of_guest(c, self.guests["Ada"])["name"], "bored")
        st, h, body = req("POST", "/seymour/claim", {"pick": "pose:wry", "back": "seymour"}, SEE, ada)
        self.assertEqual((st, h["Location"]), (303, "/seymour"))
        st, h, body = req("POST", "/seymour/claim", {"pick": "pose:sad", "back": "review"}, SEE, ada)
        self.assertEqual((st, h["Location"]), (303, "/review#seymour"))
        st, h, body = req("GET", "/seymour", host=SEE, cookies=ada)
        self.assertEqual(st, 200)
        self.assertIn('<b class="seyname">sad</b> Yours: the pose claimed on', body)
        self.assertIn("Swap it for another", body)
        body = req("GET", "/office", host=SEE, cookies=ada)[2]
        self.assertIn('<b class="seyname">sad</b> Your Seymour. <a href="/seymour">See it, or swap it</a>', body)
        # Grace has nothing to watch and nothing given: the page says when, and a claim is refused
        st, h, body = req("GET", "/seymour", host=SEE, cookies=grace)
        self.assertIn("once your episode is here to watch", body)
        self.assertNotIn('name="pick"', body)
        st, h, body = req("POST", "/seymour/claim", {"pick": "pose:cold", "back": "seymour"}, SEE, grace)
        self.assertEqual(st, 400)
        self.assertNotIn("Pick your Seymour", req("GET", "/office", host=SEE, cookies=grace)[2])
        self.assertEqual(req("POST", "/seymour/claim", {"pick": "pose:cold"}, SEE)[0], 303, "nothing without a session")
        self.assertIsNone(sy.holder(c, "pose", "cold"))

        # ── the engine's side ──
        t = web.CSRF
        st, h, body = req("GET", "/seymour")
        self.assertEqual(st, 200)
        for s in (
            "James&#x27;s Seymour",
            "3 claimed",
            "Besar Krasniqi</a>",
            ">doubletake</b>",
            'href="/seymour" aria-current="page"',
        ):
            self.assertIn(s, body, s)
        self.assertEqual(req("POST", "/seymour/claim", {"pick": "pose:cold"})[0], 403, "the form token")
        st, h, body = req("POST", "/seymour/claim", {"_t": t, "pick": "pose:sad"})
        self.assertEqual(st, 303)
        self.assertIn("sad+is+Ada+Lovelace%27s", h["Location"], "a host has no head start")
        st, h, body = req("POST", "/seymour/claim", {"_t": t, "pick": "chain:hardno"})
        self.assertIn("The+chain+hardno+is+yours", h["Location"])
        self.assertEqual(sy.of_host(c, "James")["name"], "hardno")
        gid = self.guests["Grace"]
        body = req("GET", f"/guests/{gid}")[2]
        self.assertIn("Grace holds none.", body)
        self.assertIn(f'action="/guests/{gid}/seymour"', body)
        self.assertNotIn('<option value="pose:sad">', body, "only the free ones are offered")
        self.assertNotIn('<option value="pose:attentive">', body)
        st, h, body = req("POST", f"/guests/{gid}/seymour", {"_t": t, "pick": "pose:sad"})
        self.assertIn("sad+is+Ada+Lovelace%27s", h["Location"])
        st, h, body = req("POST", f"/guests/{gid}/seymour", {"_t": t, "pick": "pose:cold"})
        self.assertIn("The+pose+cold+is+Grace%27s", h["Location"])
        row = sy.of_guest(c, gid)
        self.assertEqual((row["name"], row["how"], row["by"]), ("cold", "assigned", "james@agentsee.work"))
        body = req("GET", f"/guests/{gid}")[2]
        self.assertIn("the pose <b>cold</b>, assigned by james@agentsee.work", body)
        self.assertIn("Grace&#x27;s: the pose assigned by James on", body)
        self.assertIn(
            '<b class="seyname">cold</b> Yours: the pose given to you by James on',
            req("GET", "/seymour", host=SEE, cookies=grace)[2],
        )
        st, h, body = req("POST", f"/guests/{gid}/seymour/release", {"_t": t})
        self.assertIn("Released%3A+the+pose+cold+is+free+again", h["Location"])
        self.assertIsNone(sy.of_guest(c, gid))
        st, h, body = req("POST", "/seymour/release", {"_t": t, "pick": "pose:sad"})
        self.assertIn("Released%3A+the+pose+sad+is+free+again", h["Location"])
        self.assertIsNone(sy.of_guest(c, self.guests["Ada"]))
        self.assertIsNone(self.stored(f"guests/{self.guests['Ada']}/claim.json")["name"])
        whats = [e["what"] for e in c.execute("SELECT what FROM event WHERE what LIKE 'seymour:%' ORDER BY id")]
        self.assertEqual(whats[-4:], ["seymour:swapped", "seymour:assigned", "seymour:released", "seymour:released"])
        # the guest's issue hears of it through the outbox, when they have one
        c.execute("UPDATE guest SET issue='AGE-76' WHERE id=?", (self.guests["Besar"],))
        st, h, body = req("POST", "/seymour/claim", {"pick": "pose:sad", "back": "seymour"}, SEE, besar)
        self.assertEqual(st, 303)
        job = c.execute("SELECT * FROM linear_job WHERE kind='seymour' ORDER BY id DESC").fetchone()
        args = json.loads(job["args"])
        self.assertEqual(
            (args["issue"], args["what"], args["seymour"], args["how"], args["was"]),
            ("AGE-76", "pose", "sad", "swapped", "the chain doubletake"),
        )
        said = []
        with unittest.mock.patch.object(
            linear, "comment", lambda env, issue, text: said.append((issue, text)) or {"url": "u"}
        ):
            sy.job_seymour({}, args)
        self.assertIn("Besar Krasniqi swapped their Seymour for the pose `sad`", said[0][1])
        self.assertIn("the chain doubletake is free again", said[0][1])


class PartsTest(unittest.TestCase):
    """What a listener sees of one part of a split recording (AGE-171), on made-up records: no episode data,
    no render."""

    @classmethod
    def setUpClass(cls):
        # By file, as FaceTest does: tools/ is not on the engine's path, engine/ has a release.py of its own,
        # and tools/site.py by name is the standard library's.
        tools = pathlib.Path(__file__).resolve().parent.parent / "tools"

        def load(name, file=None):
            spec = importlib.util.spec_from_file_location(name, tools / (file or f"{name}.py"))
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            cls.addClassCleanup(sys.modules.pop, name, None)
            spec.loader.exec_module(module)
            return module

        for name in ("banner", "eye", "eyeanim", "eplib", "show"):
            setattr(cls, name, load(name))
        cls.release = load("tools_release", "release.py")
        cls.site = load("tools_site", "site.py")

    SHOW = {
        "name": "The Show",
        "site": "https://example.test",
        "feed_url": "https://example.test/podcast/feed.xml",
        "episode_url": "https://example.test/podcast/{slug}/",
        "description": {"paragraph": "A show."},
        "language": "en-GB",
        "owner": {"name": "The Hosts", "email": "hosts@example.test"},
        "categories": ["Technology"],
        "guid": "show-guid",
        "hashtags": ["TheShow"],
        "footer": [],
        "youtube": {"title": "{title} | {show}, episode {number}"},
    }

    def staged(self, root, slug, number, release, part=None, parts=2, title=None, before=None):
        """One staged episode as the site reads it: its release record, its staging record and its folder.
        With `part` it is that part of the recording "long", its record made as tools/release.py makes it."""
        d = root / slug
        (d / "out").mkdir(parents=True)
        cfg = {"slug": slug, "title": title or slug, "notes": {"summary": "What it is about."}}
        if part:
            cfg["split"] = {"of": "long", "part": part, "parts": parts}
            if before:
                cfg["notes"]["before"] = before
            (root / "long").mkdir(exist_ok=True)
            (root / "long" / "episode.json").write_text(
                json.dumps({"slug": "long", "parts": [f"long-{j}" for j in range(1, parts + 1)]})
            )
        (d / "episode.json").write_text(json.dumps(cfg))
        ep = {
            "slug": slug,
            "number": str(number),
            "title": self.eplib.marked(cfg["title"], cfg.get("split")),
            "url": self.SHOW["episode_url"].format(slug=slug),
            "guid": f"guid-{slug}",
            "release": release,
            "duration": 600.0,
            "summary": "What it is about.",
        }
        r = {"episode": ep, "files": {"episode.mp3": {"bytes": 1}}, "notes": {"html": "description.html"}, "people": []}
        said = ""
        if part:
            r["split"] = self.release.part_words(d, cfg, ep, self.SHOW, cfg["notes"])
            said = r["split"]["said"]["html"] + "\n"
        (d / "out" / "description.html").write_text(
            f"<p>What it is about.</p>\n{said}<p>Chapters:</p><ul><li>00:00 Start</li></ul>\n"
        )
        names = ("episode.mp3", "episode-art.jpg", "transcript.vtt", "transcript.json", "chapters.json")
        return r, {"media": {n: {"url": f"https://media.test/{slug}/{n}"} for n in names}}, d

    def test_a_part_is_marked_in_one_form_and_once(self):
        eplib = self.eplib
        self.assertIsNone(eplib.part_mark(None))
        self.assertIsNone(eplib.part_mark({}))
        self.assertEqual(eplib.part_mark({"part": 1, "parts": 2}), "Part 1 of 2")
        self.assertEqual(eplib.part_mark({"part": "10", "parts": "12"}), "Part 10 of 12", "any number of parts")
        self.assertEqual(eplib.marked("Keys, old and new", {"part": 2, "parts": 3}), "Keys, old and new (Part 2 of 3)")
        self.assertEqual(eplib.marked("Keys", None), "Keys", "an episode that is not a part goes out as it was typed")
        once = eplib.marked("Keys", {"part": 2, "parts": 3})
        self.assertEqual(eplib.marked(once, {"part": 2, "parts": 3}), once, "marked twice is marked once")

    def test_the_cards_draw_the_part_and_are_untouched_without_one(self):
        show = self.show
        title = "Keys, old and new: what a key costs to break"
        for kind in ("titlecard", "thumbnail", "episodeart"):
            plain, w, h = show.build(kind, "noir", title, None, number=11)
            self.assertEqual(show.build(kind, "noir", title, None, number=11, part=None)[0], plain)
            self.assertEqual(show.build(kind, "noir", title, None, number=11, part="")[0], plain)
            self.assertNotIn("part", re.findall(r'class="([^"]*)"', plain), f"{kind}: nothing of a part is drawn")
            self.assertNotIn("{signal}", plain)
            drawn = show.build(kind, "noir", title, None, number=11, part="Part 1 of 2")[0]
            self.assertIn('<p class="part">Part 1 of 2</p>', drawn, kind)
            self.assertNotIn("{signal}", drawn, "the mark's colour is the theme's")
            self.assertIn(show.THEMES["noir"]["signal"], drawn)
            # a guest's pose or none: the part is drawn the same on the hosts' own recording and on a guest's
            self.assertIn(
                '<p class="part">Part 1 of 2</p>', show.build(kind, "noir", title, "wry", part="Part 1 of 2")[0]
            )
        hosts_own = show.build("titlecard", "noir", title, None, number=11, part="Part 1 of 2")[0]
        self.assertIn(f'<p class="part">Part 1 of 2</p>\n<p class="hosts">{show._esc(show.HOSTS)}</p>', hosts_own)
        for kind in ("chapter", "endcard", "clip"):  # these name no episode, so they say nothing of its part
            self.assertEqual(
                show.build(kind, "noir", "Keys", None, number=2, part="Part 1 of 2")[0],
                show.build(kind, "noir", "Keys", None, number=2)[0],
                kind,
            )

    def test_a_long_title_gives_way_to_the_part_under_it(self):
        room = self.show._room
        self.assertEqual(room("Keys", (23, 39), (119, 71, 16), 335), 1.0)
        self.assertEqual(room("", (23, 39), (119, 71, 16), 335), 1.0)
        long = "The last five percent of the work is where all of the value is: and why nobody wants to pay for it"
        k = room(long, (23, 39), (119, 71, 16), 335)
        self.assertLess(k, 1.0)
        self.assertGreater(k, 0.4)
        plain = self.show.build("titlecard", "noir", "Keys", None, number=1, part="Part 1 of 2")[0]
        small = self.show.build("titlecard", "noir", long, None, number=1, part="Part 10 of 12")[0]
        size = r"\.title\s*\{[^}]*?font-size:\s*([0-9.]+)px"  # the last rule for it is the one that holds
        self.assertLess(float(re.findall(size, small)[-1]), float(re.findall(size, plain)[-1]))
        self.assertEqual(len(re.findall(size, plain)), 1, "a title that fits is set as on any other card")

    def test_the_notes_that_cannot_be_written_again_link_only_what_is_out(self):
        release = self.release
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            one = self.staged(root, "long-1", 11, "2027-01-05", 1, 3, "Keys")
            two = self.staged(root, "long-2", 13, "2027-01-19", 2, 3, "Agents & keys", "In part one: keys.")
            three = self.staged(root, "long-3", 14, "2027-01-26", 3, 3, "Basics", "In parts one and two: keys.")
        page = "This episode's page links each part once it is out: https://example.test/podcast/long-"
        self.assertEqual(
            one[0]["split"],
            {
                "of": "long",
                "part": 1,
                "parts": 3,
                "mark": "Part 1 of 3",
                "title": "Keys",
                "before": None,
                "said": {
                    "text": f"This is part 1 of 3 of one conversation.\nParts 2 and 3 are coming. {page}1/",
                    "html": "<p>This is part 1 of 3 of one conversation. Parts 2 and 3 are coming. "
                    '<a href="https://example.test/podcast/long-1/">This episode\'s page</a> links each part once it '
                    "is out.</p>",
                },
            },
        )
        self.assertEqual(one[0]["episode"]["title"], "Keys (Part 1 of 3)")
        self.assertEqual(
            two[0]["split"]["said"]["text"],
            "This is part 2 of 3 of one conversation.\n"
            f"Part 1: “Keys” https://example.test/podcast/long-1/\nPart 3 is coming. {page}2/",
        )
        self.assertEqual(
            three[0]["split"]["said"],
            {
                "text": "This is part 3 of 3 of one conversation.\nPart 1: “Keys” https://example.test/podcast/long-1/\n"
                "Part 2: “Agents & keys” https://example.test/podcast/long-2/",
                "html": "<p>This is part 3 of 3 of one conversation. "
                'Part 1: <a href="https://example.test/podcast/long-1/">Keys</a>. '
                'Part 2: <a href="https://example.test/podcast/long-2/">Agents &amp; keys</a>.</p>',
            },
            "the parts ahead by the titles they were typed with; no day for a later one, which may move",
        )
        ep = {**two[0]["episode"], "date": "2026-12-29", "duration_hms": "10:00"}
        chapters = [{"hms": f"0{i}:00", "title": f"C{i}", "start": i * 60} for i in range(3)]
        warned = []
        notes = release.build_notes(ep, self.SHOW, chapters, [], [], [], warned.append, part=two[0]["split"])
        plain = release.build_notes(ep, self.SHOW, chapters, [], [], [], warned.append)
        self.assertEqual(warned, [])
        said = two[0]["split"]["said"]
        self.assertTrue(notes["markdown"].startswith("# Agents & keys (Part 2 of 3)\n"))
        self.assertIn("\n\nIn part one: keys.\n\nWhat it is about.\n\nThis is part 2 of 3", notes["markdown"])
        self.assertTrue(
            notes["text"].startswith(f"In part one: keys.\n\nWhat it is about.\n\n{said['text']}\n\nChapters:")
        )
        self.assertTrue(
            notes["html"].startswith(
                f"<p>In part one: keys.</p>\n<p>What it is about.</p>\n{said['html']}\n<p>Chapters:"
            )
        )
        self.assertTrue(
            notes["youtube"]["description"].startswith("In part one: keys.\n\nWhat it is about.\n\nThis is")
        )
        self.assertEqual(notes["youtube"]["title"], "Agents & keys (Part 2 of 3) | The Show, episode 13")
        for form in ("markdown", "text", "html"):
            self.assertNotIn("part one", plain[form])
            self.assertNotIn("one conversation", plain[form], "an episode that is not a part says nothing of parts")

    def test_the_site_finds_the_parts_by_their_split_and_says_where_each_stands(self):
        site = self.site
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            one = self.staged(root, "long-1", 11, "2027-01-05", 1, 2, "Keys")
            between = self.staged(root, "other", 12, "2027-01-12")
            two = self.staged(root, "long-2", 13, "2027-01-19", 2, 2, "Agents", "In part one: keys.")
            lead = "This is part 1 of 2 of one conversation."

            # the first part out, and nothing known of the second
            self.assertIsNone(site.parts_of(between[0], [one, between], []))
            self.assertEqual(site.parts_of(one[0], [one, between], []), {})
            self.assertEqual(site.parts_said(one[0]["split"], {})[0], f"{lead}\nPart 2 is coming.")
            self.assertEqual(
                site.part_status(one[0], {}),
                '\n    <p class="status">\n      <b>Part 1 of 2</b>\n      <span class="sep">/</span> '
                "Part 2 is coming\n    </p>",
            )
            feed = site.feed([one, between], self.SHOW, [], [])
            self.assertEqual(feed.count(f"<p>{lead} Part 2 is coming.</p>\n<p>Chapters:"), 2, "both descriptions")
            self.assertNotIn("This episode", feed, "the feed is written again, so it needs no pointer to the page")
            self.assertIn("<title>Keys (Part 1 of 2)</title>", feed)
            self.assertIn('<podcast:episode display="11: Part 1 of 2">11</podcast:episode>', feed)
            self.assertEqual(feed.count("<podcast:episode "), 1, "an episode that is not a part carries no such tag")

            # the second staged with its day still to come
            others = site.parts_of(one[0], [one, between], [two])
            self.assertEqual(
                others,
                {
                    2: {
                        "title": "Agents",
                        "url": "https://example.test/podcast/long-2/",
                        "slug": "long-2",
                        "release": "2027-01-19",
                        "out": False,
                    }
                },
                "found by the split it names: its number is not the next one",
            )
            dated = "Part 2, “Agents”, comes out on Tuesday 19 January 2027."
            self.assertEqual(site.parts_said(one[0]["split"], others), (f"{lead}\n{dated}", f"<p>{lead} {dated}</p>"))
            self.assertIn("Part 2 on Tuesday 19 January 2027\n", site.part_status(one[0], others))
            feed = site.feed([one, between], self.SHOW, [], [two])
            self.assertIn(f"<p>{lead} {dated}</p>", feed)
            self.assertNotIn("long-2", feed, "nothing of a part that is not out but its title and its day")
            frozen = site.parts_said(one[0]["split"], others, page="https://example.test/podcast/long-1/")[0]
            self.assertNotIn("19 January", frozen, "words that cannot be changed name no day")
            self.assertIn("Part 2 is coming. This episode's page links each part once it is out", frozen)

            # both out
            due = [one, between, two]
            linked = 'Part 2: <a href="https://example.test/podcast/long-2/">Agents</a>.'
            feed = site.feed(due, self.SHOW, [], [])
            self.assertIn(f"<p>{lead} {linked}</p>", feed)
            self.assertIn(
                "<p>This is part 2 of 2 of one conversation. "
                'Part 1: <a href="https://example.test/podcast/long-1/">Keys</a>.</p>',
                feed,
            )
            self.assertIn('<podcast:episode display="13: Part 2 of 2">13</podcast:episode>', feed)
            titles = re.findall(r"<item>\s*<title>([^<]*)</title>", feed)
            self.assertEqual(titles, ["Agents (Part 2 of 2)", "other", "Keys (Part 1 of 2)"], "in release order")
            self.assertEqual(len(set(re.findall(r'<guid isPermaLink="false">([^<]*)</guid>', feed))), 3)
            self.assertEqual(
                site.part_status(two[0], site.parts_of(two[0], due, [])),
                '\n    <p class="status">\n      <a href="/podcast/long-1/">Part 1: Keys</a>\n      '
                '<span class="sep">/</span> <b>Part 2 of 2</b>\n    </p>',
            )
            self.assertIn("<h3>What came before</h3>\n      <p>In part one: keys.</p>", site.page_notes(two[0], two[2]))
            self.assertNotIn("What came before", site.page_notes(one[0], one[2]))
            self.assertNotIn("What came before", site.page_notes(between[0], between[2]))

            # notes staged before they said anything of the parts: the paragraph goes above the chapters
            (one[2] / "out" / "description.html").write_text("<p>Sum.</p>\n<p>Chapters:</p><ul></ul>\n")
            self.assertEqual(
                site.part_notes(one[0], one[2], {}),
                f"<p>Sum.</p>\n<p>{lead} Part 2 is coming.</p>\n<p>Chapters:</p><ul></ul>",
            )
            self.assertEqual(site.part_notes(between[0], between[2], None), site.notes_html(between[0], between[2]))

    def test_every_post_names_the_part_and_links_to_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            r, _, _ = self.staged(pathlib.Path(tmp), "long-2", 13, "2027-01-19", 2, 2, "Agents", "In part one: keys.")
        url = r["episode"]["url"]
        r["show"] = self.SHOW
        r["files"]["episode-art.jpg"] = {"bytes": 1}
        r["youtube"] = {"title": "Agents (Part 2 of 2) | The Show, episode 13", "description": f"Sum.\n\n{url}\n"}
        r["clips"] = [
            {
                "index": 1,
                "file": "clips/01-never-tired.mp4",
                "title": "Agents never get tired",
                "post": {
                    "text": f"Agents never get tired.\n\nFrom The Show episode 13, “{r['episode']['title']}”.\n\n{url}",
                    "link": url,
                    "link_at": f"{url}?t=61",
                },
            }
        ]
        for account, a in plan.ACCOUNTS.items():
            lid = plan.link_id(13, account, "episode", r)
            title, text, _ = plan.compose(r, "episode", account, lid)
            self.assertIn("(Part 2 of 2)", title, account)
            self.assertIn(plan.short(lid), text, account)
            if a["platform"] != "youtube":
                self.assertTrue(text.startswith("Agents (Part 2 of 2)"), account)
            if "clip" in a["assets"]:
                lid = plan.link_id(13, account, "clip:01-never-tired", r)
                _, text, _ = plan.compose(r, "clip:01-never-tired", account, lid)
                self.assertIn(plan.short(lid), text, account)
                if a.get("limit", 5000) >= 300:
                    self.assertIn("“Agents (Part 2 of 2)”", text, f"{account}: the clip says which part it is from")
        self.assertEqual(plan.link_url(r, "episode"), url, "the short link goes to the part's own page")
        self.assertEqual(plan.link_url(r, "clip:01-never-tired"), f"{url}?t=61", "and a clip's to its moment in it")

    def test_the_guests_issue_is_told_which_part(self):
        import review

        rows = {
            "long-2": [{"release": json.dumps({"episode": {"title": "Agents (Part 2 of 2)"}, "split": {"mark": "x"}})}],
            "ep9": [{"release": json.dumps({"episode": {"title": "Whole, as staged"}})}],
            "unstaged": [{"release": None}],
        }
        said = []
        args = {"by": "James", "round": 1, "when": "1 January", "notes": [{"text": "Good."}], "issue": "AGE-1"}
        with (
            unittest.mock.patch.object(review, "of_episode", lambda c, slug: rows.get(slug, [])),
            unittest.mock.patch.object(linear, "comment", lambda env, i, text: said.append(text) or {"url": "u"}),
        ):
            part = {"slug": "long-2", "title": "Agents"}
            self.assertEqual(linear._part_named(part, object()), {"slug": "long-2", "title": "Agents (Part 2 of 2)"})
            self.assertEqual(part["title"], "Agents", "the job's own arguments are left as they were")
            for whole in ({"slug": "ep9", "title": "Whole"}, {"slug": "unstaged", "title": "T"}, {"title": "T"}):
                self.assertIs(linear._part_named(whole, object()), whole)
            self.assertIs(linear._part_named(part, None), part)
            linear.JOBS["noted"]({}, {**args, **part}, object())
            linear.JOBS["noted"]({}, {**args, "slug": "ep9", "title": "Whole"}, object())
        self.assertIn('review round 1 of "Agents (Part 2 of 2)" (long-2)', said[0])
        self.assertIn('review round 1 of "Whole" (ep9)', said[1])


class FaceTest(unittest.TestCase):
    """The pipeline's end of a guest's Seymour (AGE-159), on made-up records: no episode data, no render."""

    @classmethod
    def setUpClass(cls):
        # By file, as TidyTest does. tools/stage.py imports tools/release.py as `release`, which here is the
        # engine's, so the tools' own stands in for it while stage is loaded.
        tools = pathlib.Path(__file__).resolve().parent.parent / "tools"

        def load(name, file=None):
            spec = importlib.util.spec_from_file_location(name, tools / (file or f"{name}.py"))
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            cls.addClassCleanup(sys.modules.pop, name, None)
            spec.loader.exec_module(module)
            return module

        for name in ("banner", "eye", "eyeanim", "eplib", "show"):
            setattr(cls, name, load(name))
        cls.cards = load("cards")
        engines = sys.modules.get("release")
        try:
            sys.modules["release"] = load("tools_release", "release.py")
            load("stage")
        finally:
            if engines is not None:
                sys.modules["release"] = engines
            else:
                sys.modules.pop("release", None)
        cls.office = load("office")
        cls.site = load("tools_site", "site.py")

    def test_the_export_is_current_and_whole(self):
        ea = self.eyeanim
        self.assertEqual(ea.problems(claims=[]), [])
        self.assertEqual(ea.SITE_DATA.read_text(), ea.export_text(), "run tools/eyeanim.py --export and commit it")
        self.assertEqual((len(self.eye.EXPRESSIONS), len(ea.CHAINS)), (22, 18))
        self.assertEqual(
            {c for _, c, _ in self.cards.CARDS.values()} - set(ea.RESERVED_CHAINS),
            set(),
            "the cards' chains are the show's",
        )
        gone = ea.problems(
            claims=[
                {"kind": "pose", "name": "smug", "owner": "Ada"},
                {"kind": "chain", "name": "eyeroll", "owner": "B"},
            ]
        )
        self.assertEqual(len(gone), 1)
        self.assertIn("the pose smug is Ada's and is not in the tables", gone[0])

    def test_the_credits_are_the_hosts_on_the_tracks(self):
        credits = self.show.credits
        self.assertEqual(credits(), self.show.HOSTS)
        self.assertEqual(credits({"abrar", "james", "besar"}), self.show.HOSTS)
        self.assertEqual(credits({"james", "sam"}), "James Hartt")
        self.assertEqual(credits({"abrar", "sam"}), "Abrar Mahmood")
        self.assertEqual(credits({"sam"}), self.show.HOSTS)

    def test_the_face_of_an_episode(self):
        face = self.show.face
        self.assertIsNone(face({"title": "Ours"}))
        self.assertEqual(face({"seymour": {"kind": "pose", "name": "wry"}})["pose"], "wry")
        f = face({"seymour": {"kind": "chain", "name": "eyeroll", "owner": {"id": "x", "name": "B"}}})
        self.assertEqual((f["chain"], f["pose"], f["owner"]["name"]), ("eyeroll", "unimpressed", "B"))
        warned = []
        self.assertIsNone(face({"seymour": {"kind": "pose", "name": "smug"}}, warned.append))
        self.assertIn("smug", warned[0])

    def test_the_cards_wrap_the_guests_face(self):
        cards, ea, rate = self.cards, self.eyeanim, 48
        intro, signoff = ea.CHAINS["intro"], ea.CHAINS["signoff"]
        plain = cards.card_frames("title", "intro", rate)
        self.assertEqual(plain, ea.timeline(intro["seq"], rate, ea.HOLD, ea.TRANS, blink=False), "no claim: as before")
        self.assertEqual(
            cards.card_frames("end", "signoff", rate), ea.timeline(signoff["seq"], rate, ea.HOLD, ea.TRANS, blink=False)
        )
        wry = self.show.face({"seymour": {"kind": "pose", "name": "wry"}})
        title, end = (
            cards.card_frames("title", "intro", rate, wry, 7 * rate),
            cards.card_frames("end", "signoff", rate, wry, 19 * rate),
        )
        self.assertEqual(
            (title[0], title[-1]), (ea.step_axes("asleep"), ea.step_axes("wry")), "he wakes, and lands on theirs"
        )
        self.assertEqual(len(title), len(plain))
        self.assertEqual(
            (end[0], end[-1]), (ea.step_axes("wry"), ea.step_axes("asleep")), "from theirs, he goes to sleep"
        )
        lead = round(cards.END_LEAD * rate)
        self.assertTrue(all(fr == end[0] for fr in end[:lead]), "still while the end card fades in")
        for name in ea.CHAINS:
            if name in ea.RESERVED_CHAINS:
                continue
            f = self.show.face({"seymour": {"kind": "chain", "name": name}})
            title = cards.card_frames("title", "intro", rate, f, 7 * rate)
            end = cards.card_frames("end", "signoff", rate, f, 19 * rate)
            self.assertLessEqual(len(title), 6 * rate, f"{name} fits the title card with a second to hold")
            self.assertEqual(title[0]["lt"], ea.step_axes("asleep")["lt"], f"{name}: he starts asleep")
            self.assertEqual(end[-1], ea.step_axes("asleep"), name)
            self.assertLessEqual(len(end), 18 * rate, f"{name} fits the end card with a second to hold")
            played = cards.chain_frames(name, rate)
            self.assertTrue(all(fr == played[0] for fr in end[:lead]), f"{name} waits for the card to fade in")
            self.assertEqual(end[lead : lead + len(played)], played, f"{name} plays on the end card")
            # the eye that leaves a card for the corner: from the card's pose into the chain, whole, then still
            ride = cards.travel_axes(f, rate)
            glide = round(cards.TRAVEL["glide"] * rate)
            self.assertEqual(ride[glide : glide + len(played)], played, f"{name} plays whole in the corner")
            self.assertEqual(ride[glide - 1], played[0], f"{name}: the glide lands on the chain's first step")
            still = round((cards.TRAVEL["hold"] + cards.TRAVEL["fade"]) * rate)
            self.assertEqual(len(ride), glide + len(played) + still)
            self.assertTrue(all(fr == played[-1] for fr in ride[-still:]), f"{name} holds where the chain ends")
        ride = cards.travel_axes(wry, rate)
        self.assertEqual(ride[-1], ea.step_axes("wry"), "a pose: he ends on it")
        self.assertIn(ea.step_axes("attentive"), ride, "having turned to attentive on the way")
        tight = cards.card_frames(
            "title", "intro", rate, self.show.face({"seymour": {"kind": "chain", "name": "lose-interest"}}), 4 * rate
        )
        self.assertEqual(tight[-1], ea.step_axes("asleep"), "no room for the chain: its last pose, not half of it")
        self.assertEqual(len(tight), len(plain))

    def test_where_a_note_points_in_the_recording(self):
        """`notes` says, for each moment a note of the newest round names, where in the recording it is and
        what was said there, from the edit that round was rendered from; without that edit it says so."""
        office = self.office
        with tempfile.TemporaryDirectory() as tmp:
            d = pathlib.Path(tmp)
            words = [
                {"w": w, "t0": 100.0 + i, "t1": 100.5 + i, "spk": "ada"}
                for i, w in enumerate("my mum's middle name into my professional name".split())
            ]
            (d / "transcript").mkdir()
            (d / "transcript" / "words.json").write_text(json.dumps({"words": words}))
            ada = {
                "name": "Ada Lovelace",
                "notes": {
                    "rounds": [
                        {"n": 1, "notes": [{"t": None, "text": "old, at 0:01"}]},
                        {
                            "n": 2,
                            "notes": [{"t": None, "text": "At 0:48 I said middle"}, {"t": None, "text": "Lovely"}],
                        },
                    ]
                },
            }
            lines = office.note_moments(d, [ada])
            self.assertEqual(len(lines), 2)
            self.assertIn("round 2, note 1", lines[0])
            self.assertIn("the edit of round 2 is not on this machine", lines[1])
            edit = {"round": 2, "dialogue_in": 6.0, "items": [{"type": "src", "t0": 60.0, "t1": 200.0, "out": 0.0}]}
            (d / "rounds").mkdir()
            (d / "rounds" / "2.json").write_text(json.dumps(edit))
            lines = office.note_moments(d, [ada])
            self.assertIn("00:00:48 in the render is 00:01:42.000 in the recording", lines[1])
            self.assertIn("ada: my mum's middle name into my professional name", lines[2])
            self.assertEqual(office.note_moments(d, [{"name": "B", "notes": None}]), [])

    def test_the_claim_into_episode_json(self):
        office = self.office
        besar = {
            "id": "aaaa1111",
            "name": "Besar Krasniqi",
            "claim": {"kind": "chain", "name": "eyeroll"},
            "approval": {"seymour": {"kind": "pose", "name": "wry"}},
        }
        ada = {
            "id": "bbbb2222",
            "name": "Ada Lovelace",
            "claim": None,
            "approval": {"seymour": {"kind": "pose", "name": "sad"}},
        }
        none = {
            "id": "cccc3333",
            "name": "Grace Hopper",
            "claim": {"kind": None, "name": None},
            "approval": {"seymour": {"kind": "pose", "name": "cold"}},
        }
        self.assertEqual(
            office.claim_of([besar, ada])["name"], "eyeroll", "what they hold today, over what they signed with"
        )
        self.assertEqual(
            office.claim_of([ada, besar]),
            {"kind": "pose", "name": "sad", "owner": {"id": "bbbb2222", "name": "Ada Lovelace"}},
        )
        self.assertEqual(office.claim_of([none, besar])["owner"]["id"], "aaaa1111", "the first named who holds one")
        self.assertIsNone(office.claim_of([none]), "given up since the approval: none")
        self.assertIsNone(office.claim_of([{"id": "d", "name": "D", "claim": None, "approval": None}]))
        cfg = {"slug": "x"}
        self.assertEqual(office.fill_claim(cfg, []), (False, None), "the hosts' own episode is left alone")
        changed, line = office.fill_claim(cfg, [besar])
        self.assertTrue(changed)
        self.assertEqual(
            cfg["seymour"], {"kind": "chain", "name": "eyeroll", "owner": {"id": "aaaa1111", "name": "Besar Krasniqi"}}
        )
        self.assertEqual(office.fill_claim(cfg, [besar]), (False, None))
        changed, line = office.fill_claim(cfg, [none])
        self.assertTrue(changed)
        self.assertNotIn("seymour", cfg)

    def test_the_site_names_the_owner(self):
        site = self.site
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)

            def episode(slug, number, gids, seymour=None):
                d = root / slug
                d.mkdir()
                (d / "episode.json").write_text(json.dumps({"slug": slug, "guests": gids}))
                ep = {"slug": slug, "number": str(number)}
                if seymour:
                    ep["seymour"] = seymour
                return ({"episode": ep}, {}, d)

            mine = {"kind": "pose", "name": "wry", "owner": {"id": "aaaa1111", "name": "Besar Krasniqi"}}
            eps = [episode("ep5", 5, []), episode("ep6", 6, ["aaaa1111"], mine)]
            with unittest.mock.patch.object(site, "BOARD", root / "none.json"):
                claims = site.seymour_claims(eps)  # no board on the workstation: what the episodes were drawn with
            self.assertEqual(
                claims,
                {
                    "pose": {
                        "wry": {
                            "owner": "Besar Krasniqi",
                            "href": "/podcast/ep6/",
                            "what": "Episode 6",
                            "guest": "aaaa1111",
                        }
                    },
                    "chain": {},
                },
            )
            self.assertEqual(site.face_of(*eps[1][::2], claims), {"Besar Krasniqi": ("pose", "wry")})
            self.assertEqual(site.face_of(*eps[0][::2], claims), {})
            board = {
                "claims": [
                    {"kind": "chain", "name": "eyeroll", "owner": "Besar Krasniqi", "guest": "aaaa1111", "host": None},
                    {"kind": "pose", "name": "sad", "owner": "Someone Unreleased", "guest": "ffff0000", "host": None},
                    {"kind": "pose", "name": "delighted", "owner": "James", "guest": None, "host": "James"},
                    {"kind": "pose", "name": "renamed-away", "owner": "X", "guest": "aaaa1111", "host": None},
                ]
            }
            (root / "claims.json").write_text(json.dumps(board))
            with unittest.mock.patch.object(site, "BOARD", root / "claims.json"):
                claims = site.seymour_claims(eps)  # the board: he swapped, a host holds one, a guest is not out yet
            self.assertEqual(set(claims["pose"]), {"delighted"}, "a guest is named once their episode is out")
            self.assertEqual(
                claims["pose"]["delighted"], {"owner": "James Hartt", "href": "/podcast/#people", "what": "Host"}
            )
            self.assertEqual(claims["chain"]["eyeroll"]["href"], "/podcast/ep6/")
            self.assertEqual(
                site.face_of(*eps[1][::2], claims), {"Besar Krasniqi": ("chain", "eyeroll")}, "what he holds today"
            )
            js = site.claims_js(claims)
            self.assertTrue(js.startswith("// Written by tools/site.py"))
            self.assertEqual(json.loads(js[js.index("{") : js.rindex("}") + 1]), claims)
        html = site.people_section(
            "06 — On this episode",
            [{"name": "Besar Krasniqi", "role": "guest"}],
            {},
            {"Besar Krasniqi": ("chain", "eyeroll")},
        )
        self.assertIn('<a class="seyface" data-seymour="chain:eyeroll" href="/seymour/#eyeroll">', html)
        self.assertIn("Besar&#8217;s Seymour, for good: the chain of poses Besar chose", html)
        self.assertNotIn("style=", html, "the site's policy refuses a style attribute")
        self.assertNotIn("seyface", site.people_section("04 — Hosts", [{"name": "James Hartt"}], {}))
        svg = site.seymour_face("pose", "wry", "t")
        self.assertIn('id="sey-t"', svg)
        self.assertIn('transform="rotate(-1.000 120 100)"', svg)
        self.assertIn('transform="translate(5.000 0.000)"', svg)


class SplitTest(unittest.TestCase):
    """One recording into several episodes (AGE-165), on a made-up recording: no episode data, no media."""

    @classmethod
    def setUpClass(cls):
        # By file, as TidyTest does: tools/ is not on the engine's path.
        tools = pathlib.Path(__file__).resolve().parent.parent / "tools"

        def load(file, name):
            spec = importlib.util.spec_from_file_location(name, tools / file)
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            cls.addClassCleanup(sys.modules.pop, name, None)
            spec.loader.exec_module(module)
            return module

        cls.eplib = load("eplib.py", "eplib")
        cls.split = load("split.py", "tools_split")

    # Eleven lines of talk, ten seconds apart, and one aside that the edit took out. The fourth and fifth
    # run on with half a second between them, so the edit keeps them as one stretch.
    LINES = [
        ("ann", "welcome to the show today", 1.0),
        ("bo", "thanks for having me on", 11.0),
        ("ann", "first tell us about keys", 21.0),
        ("bo", "keys are old and still good", 31.0),
        ("bo", "and passkeys are newer", 33.8),
        ("ann", "now something else entirely agents", 41.0),
        ("bo", "agents never get tired", 51.0),
        ("bo", "sorry my dog barked", 55.0),
        ("bo", "which cuts both ways", 61.0),
        ("ann", "last question where to start", 71.0),
        ("bo", "start with the basics", 81.0),
        ("ann", "thank you and goodbye", 91.0),
    ]
    STRETCHES = [[0], [1], [2], [3, 4], [5], [6], [8], [9], [10], [11]]  # lines 3 and 4 are one; line 7 was cut
    CARDS = {2: "Keys", 5: "Agents", 9: "Starting"}  # the line a chapter card stands before

    def recording(self, root, reviewed=True, slug="long", move=None, guests=("bo12345",)):
        """A cut episode in `root`/<slug>: its words, its edit, and what goes with them. With `reviewed`,
        round 1 went to the guest from this edit. `move` is (the line moved, "before" | "after", the line
        it is set down beside): a passage said in the wrong place, as moves.json and the cutter leave it."""
        d = root / slug
        (d / "transcript").mkdir(parents=True)
        (d / "source").mkdir()
        (d / "erm").mkdir()
        for name, size in (("ann.wav", 100), ("bo.wav", 120)):
            (d / "source" / name).write_bytes(b"\0" * size)
        words, said = [], []
        for spk, text, at in self.LINES:
            line = []
            for i, w in enumerate(text.split()):
                line.append({"w": w, "t0": round(at + 0.4 * i, 3), "t1": round(at + 0.4 * i + 0.3, 3), "spk": spk})
            said.append(line)
            words += line
        (d / "transcript" / "words.json").write_text(json.dumps({"words": words, "segments": [], "aligned": True}))
        (d / "manifest.json").write_text(
            json.dumps(
                {
                    "slug": slug,
                    "duration": 100.0,
                    "tracks": ["source/ann.wav", "source/bo.wav"],
                    "participants": [
                        {"short": "ann", "offset": 0.0, "layout": {"centre": -0.25}},
                        {"short": "bo", "offset": 0.0833, "layout": {"centre": 0.25}},
                    ],
                }
            )
        )
        items, stretch = [], {}
        for group in self.STRETCHES:
            if group[0] in self.CARDS:
                items.append({"type": "card", "name": None, "number": None, "title": self.CARDS[group[0]], "dur": 2.7})
            items.append(
                {
                    "type": "src",
                    "t0": round(said[group[0]][0]["t0"] - 0.1, 3),
                    "t1": round(said[group[-1]][-1]["t1"] + 0.1, 3),
                    "xf_in": 0.06,
                    "xf_out": 0.06,
                }
            )
            stretch[group[0]] = items[-1]
        moves = []
        if move:
            which, side, beside = move
            block, there = stretch[which], stretch[beside]
            items.remove(block)
            items.insert(items.index(there) + (side == "after"), block)
            land = there["t1"] if side == "after" else there["t0"]
            moves = [{"t0": block["t0"], "t1": block["t1"], "to": land, "side": side, "why": "said too late"}]
            text = {i: t for i, (_, t, _) in enumerate(self.LINES)}
            (d / "moves.json").write_text(
                json.dumps([{"from": text[which], "to": text[which], side: text[beside], "why": "said too late"}])
            )
        items[0].pop("xf_in")
        items[-1].pop("xf_out")
        n = 1
        for it in items:
            if it["type"] == "card":
                n += 1
                it["number"], it["name"] = n, f"chapter-{n:02d}"
        duration = self.eplib.edl_finalise(items)
        src = sorted((it for it in items if it["type"] == "src"), key=lambda it: it["t0"])
        removed = [{"t0": a["t1"], "t1": b["t0"], "why": "pause"} for a, b in zip(src, src[1:])]
        chapters = [{"title": "Hello", "out": 0.0, "number": 1}]
        chapters += [{"title": it["title"], "out": it["out"]} for it in items if it["type"] == "card"]
        for i, c in enumerate(chapters, 1):
            c["number"] = i
        edl = {
            "slug": slug,
            "head": src[0]["t0"],
            "tail": src[-1]["t1"],
            "how": {"head": "first word", "tail": "last word"},
            "params": {"pad": 0.25},
            "items": items,
            "duration": duration,
            "chapters": chapters,
            "removed": removed,
            "removed_seconds": round(sum(r["t1"] - r["t0"] for r in removed), 3),
            "source_seconds": round(src[-1]["t1"] - src[0]["t0"], 3),
            "stats": {"threshold_db": -45.0},
            "by_request": [{"t0": 54.9, "t1": 56.6, "what": "the dog"}],
        }
        if moves:
            edl["moves"] = moves
        (d / "edl.json").write_text(json.dumps(edl, indent=2))
        (d / "chapters.json").write_text(
            json.dumps(
                [
                    {"title": "Hello"},
                    {"title": "Keys", "after": "having me on", "at": "first tell us about keys"},
                    {"title": "Agents", "at": "now something else entirely"},
                    {"title": "Starting", "at": "last question where to start"},
                ]
            )
        )
        (d / "removals.json").write_text(
            json.dumps(
                [{"phrase": "sorry my dog barked", "why": "the dog"}, {"t0": 15.0, "t1": 18.0, "why": "a cough"}]
            )
        )
        (d / "clips.json").write_text(
            json.dumps(
                [
                    {"slug": "old-keys", "t0": 31.0, "t1": 35.3, "title": "Keys are old and still good"},
                    {"slug": "across", "t0": 33.8, "t1": 42.9, "title": "Across the divide"},
                    {"t0": 51.0, "t1": 62.5, "title": "Agents never get tired"},
                ]
            )
        )
        cfg = {
            "slug": slug,
            "title": "Keys and agents",
            "guests": list(guests),
            "thumb": "Keys",
            "date": "2026-12-29",
            "package": "/somewhere/package",
            "names": "bo=Bo",
            "fixes": ["pass keys=passkeys"],
            "cut": {"max_pause": 0.45, "slate_in": "rolling"},
            "guid": "be28d40e-0541-4788-9c90-4925759b51b2",
            "seymour": {"kind": "pose", "name": "wry"},
            "notes": {"summary": "The whole recording.", "guests": [{"name": "Bo"}], "tags": ["keys"]},
        }
        (d / "episode.json").write_text(json.dumps(cfg, indent=2))
        if reviewed:
            self.review(d, 1)
        return d

    def review(self, d, n):
        """Round `n` of `d` goes to the guest from the edit and the transcript as they stand: the record,
        the copy of the edit `review` keeps, and the transcript file the guest is shown, as release.py
        makes it from the words the edit keeps (eplib.map_words, tidied)."""
        (d / "out").mkdir(exist_ok=True)
        (d / "rounds").mkdir(exist_ok=True)
        edl = json.loads((d / "edl.json").read_text())
        words = json.loads((d / "transcript" / "words.json").read_text())["words"]
        shown = self.eplib.tidy_words(self.eplib.map_words(edl, words, shift=6.0))
        body = " ".join(w["w"] for w in shown)
        (d / "out" / "transcript.json").write_text(
            json.dumps({"version": "1.0.0", "segments": [{"speaker": "Ann", "startTime": 6.0, "body": body}]})
        )

        def sha(path):
            return hashlib.sha256(path.read_bytes()).hexdigest()

        (d / "out" / "review.json").write_text(
            json.dumps(
                {
                    "slug": d.name,
                    "round": n,
                    "edit": {"edl.json": sha(d / "edl.json")},
                    "files": {"transcript.json": sha(d / "out" / "transcript.json")},
                }
            )
        )
        (d / "rounds" / f"{n}.json").write_text(json.dumps({"round": n, "dialogue_in": 6.0, "items": edl["items"]}))

    def make(self, d, *ats, **kw):
        lines = []
        parts = self.split.make(d, list(ats), say=lines.append, **kw)
        return parts, lines

    def heard(self, d):
        """The words an episode's edit keeps, in the order they are heard."""
        words = json.loads((d / "transcript" / "words.json").read_text())["words"]
        edl = json.loads((d / "edl.json").read_text())
        return [w["w"] for w in self.eplib.map_words(edl, words)]

    def kept(self, d):
        return sum(
            it["t1"] - it["t0"] for it in json.loads((d / "edl.json").read_text())["items"] if it["type"] == "src"
        )

    def remove(self, d, t0, t1):
        """One more removal in a part's edit, as a cut asked for afterwards leaves it."""
        edl = json.loads((d / "edl.json").read_text())
        items = []
        for it in edl["items"]:
            if it["type"] == "src" and it["t0"] < t0 and t1 < it["t1"]:
                items += [{**it, "t1": t0}, {**it, "t0": t1}]
            else:
                items.append(it)
        edl["items"] = items
        self.eplib.edl_finalise(items)
        (d / "edl.json").write_text(json.dumps(edl))

    def test_two_parts_and_three_are_the_recording_laid_end_to_end(self):
        """N-1 dividing points give N parts named <slug>-<k>; what they say, joined, is what the parent
        said, to the word and to the millisecond; and each part counts its chapters and its time from zero."""
        split = self.split
        for ats in (["now something else entirely"], ["now something else entirely", "last question where to start"]):
            with self.subTest(parts=len(ats) + 1), tempfile.TemporaryDirectory() as tmp:
                d = self.recording(pathlib.Path(tmp))
                parts, lines = self.make(d, *ats)
                n = len(ats) + 1
                self.assertEqual([p.name for p in parts], [f"long-{k}" for k in range(1, n + 1)])
                self.assertEqual(json.loads((d / "episode.json").read_text())["parts"], [p.name for p in parts])
                self.assertEqual([w for p in parts for w in self.heard(p)], self.heard(d))
                self.assertAlmostEqual(sum(self.kept(p) for p in parts), self.kept(d), places=6)
                parent = split.spans(json.loads((d / "edl.json").read_text())["items"])
                joined = [s for p in parts for s in split.spans(json.loads((p / "edl.json").read_text())["items"])]
                self.assertEqual(joined, parent)
                for k, p in enumerate(parts, 1):
                    cfg, edl = json.loads((p / "episode.json").read_text()), json.loads((p / "edl.json").read_text())
                    self.assertEqual(
                        {key: cfg["split"][key] for key in ("of", "part", "parts", "round")},
                        {"of": "long", "part": k, "parts": n, "round": 1},
                    )
                    self.assertRegex(cfg["split"]["edit"], r"^[0-9a-f]{64}$")
                    self.assertEqual(edl["items"][0]["out"], 0.0)
                    self.assertEqual((edl["items"][0]["type"], edl["items"][-1]["type"]), ("src", "src"))
                    self.assertNotIn("xf_in", edl["items"][0])
                    self.assertNotIn("xf_out", edl["items"][-1])
                    self.assertEqual(edl["chapters"][0]["out"], 0.0)
                    self.assertEqual([c["number"] for c in edl["chapters"]], list(range(1, len(edl["chapters"]) + 1)))
                    cards = [it for it in edl["items"] if it["type"] == "card"]
                    self.assertEqual(
                        [it["name"] for it in cards], [f"chapter-{i:02d}" for i in range(2, len(cards) + 2)]
                    )
                    self.assertEqual(edl["split"], {"of": "long", "part": k, "parts": n})
                titles = [[c["title"] for c in json.loads((p / "edl.json").read_text())["chapters"]] for p in parts]
                want = (
                    [["Hello", "Keys"], ["Agents", "Starting"]]
                    if n == 2
                    else [["Hello", "Keys"], ["Agents"], ["Starting"]]
                )
                self.assertEqual(titles, want, "the card at a dividing point goes, and its title opens the part")
                self.assertTrue(any("begins at a join the edit already has" in line for line in lines))
                self.assertTrue(split.check(d, say=lines.append))
                self.assertIn("the parts end to end are the whole of round 1: nothing dropped between them", lines)

    def test_a_part_has_its_parents_recording_and_none_of_its_own(self):
        """A part's recording, transcript and fillers are its parent's, by link, and the stages that would
        write them refuse; what is one episode's own (the guid, the number, the package) is not carried;
        the title is, and is said to be the parent's until it is written."""
        split, eplib = self.split, self.eplib
        with tempfile.TemporaryDirectory() as tmp:
            d = self.recording(pathlib.Path(tmp))
            (one, two), _ = self.make(d, "now something else entirely")
            for name in ("source", "transcript", "erm"):
                self.assertTrue((two / name).is_symlink())
                self.assertEqual((two / name).resolve(), (d / name).resolve())
                self.assertFalse(os.path.isabs(os.readlink(two / name)), "the link survives the folder being moved")
            self.assertEqual(eplib.part_of(two)["of"], "long")
            self.assertIsNone(eplib.part_of(d))
            for stage in ("ingest", "transcribe", "fillers", "align"):
                with self.assertRaisesRegex(SystemExit, f"part 2 of long .* {stage} never runs for a part"):
                    eplib.own_recording(two, stage)
            eplib.own_recording(d, "transcribe")  # the parent's own stages are the parent's still
            cfg = json.loads((two / "episode.json").read_text())
            for key in ("guid", "number", "approved", "release", "package", "names", "fixes", "parts"):
                self.assertNotIn(key, cfg)
            self.assertEqual((cfg["slug"], cfg["guests"], cfg["date"]), ("long-2", ["bo12345"], "2026-12-29"))
            self.assertEqual(cfg["seymour"], {"kind": "pose", "name": "wry"})
            self.assertEqual(cfg["notes"], {"guests": [{"name": "Bo"}]}, "a summary of the whole is nobody's summary")
            self.assertEqual(cfg["split"]["carried"], {"title": "Keys and agents", "thumb": "Keys"})
            self.assertEqual(cfg["split"]["at"], "now something else entirely")
            self.assertIsNone(json.loads((one / "episode.json").read_text())["split"]["at"])
            # the part's own stretch of the recording, for a cut asked for later: no slate, no padding
            edl = json.loads((two / "edl.json").read_text())
            self.assertEqual(
                cfg["cut"],
                {
                    "max_pause": 0.45,
                    "start": round(edl["head"] + 0.001, 3),
                    "end": round(edl["tail"] + 0.001, 3),
                    "pad": 0.0,
                },
            )
            self.assertEqual(
                [key for key, _ in split.unwritten(two)], ["title", "thumb", "notes.summary", "notes.before", "clips"]
            )
            self.assertNotIn("notes.before", [key for key, _ in split.unwritten(one)], "nothing came before part 1")
            cfg["title"], cfg["thumb"] = "Agents never tire", "Agents"
            cfg["notes"]["summary"] = "The second half."
            cfg["notes"]["before"] = "In part one: keys, old and new."
            (two / "episode.json").write_text(json.dumps(cfg))
            clips = json.loads((two / "clips.json").read_text()) + [{"t0": 81.0, "t1": 82.5, "title": "The basics"}]
            (two / "clips.json").write_text(json.dumps(clips))
            self.assertEqual(split.unwritten(two), [])
            self.assertEqual(split.unwritten(d), [], "an episode that is not a part has nothing of a parent's")
            self.assertTrue(any("part 2 of 2 of long" in line for line in split.describe(two)))
            self.assertEqual(
                split.describe(d), ["split into 2 parts, and never staged itself: long-1 (slice), long-2 (slice)"]
            )

    def test_chapters_clips_and_cuts_go_to_the_part_that_holds_them(self):
        """Each part gets the chapters that start in it, its first by title alone as the cutter takes an
        episode's first; the clips inside it, each marked with the name it had in the parent's render; and
        the cuts asked for in its stretch. A clip across a dividing point goes to neither, and is said."""
        with tempfile.TemporaryDirectory() as tmp:
            d = self.recording(pathlib.Path(tmp))
            (one, two), lines = self.make(d, "now something else entirely")
            self.assertEqual(
                json.loads((one / "chapters.json").read_text()),
                [{"title": "Hello"}, {"title": "Keys", "after": "having me on", "at": "first tell us about keys"}],
            )
            self.assertEqual(
                json.loads((two / "chapters.json").read_text()),
                [{"title": "Agents"}, {"title": "Starting", "at": "last question where to start"}],
            )
            self.assertEqual(
                json.loads((one / "clips.json").read_text()),
                [
                    {
                        "slug": "old-keys",
                        "t0": 31.0,
                        "t1": 35.3,
                        "title": "Keys are old and still good",
                        "carried": {"from": "long", "index": 1, "file": "clips/01-old-keys.mp4"},
                    }
                ],
            )
            self.assertEqual(
                [c["carried"] for c in json.loads((two / "clips.json").read_text())],
                [{"from": "long", "index": 3, "file": "clips/03-clip-03.mp4"}],
            )
            self.assertIn("  clip 'Across the divide' runs across a dividing point and goes to neither part", lines)
            self.assertEqual([r["why"] for r in json.loads((one / "removals.json").read_text())], ["a cough"])
            self.assertEqual([r["why"] for r in json.loads((two / "removals.json").read_text())], ["the dog"])
            self.assertNotIn("by_request", json.loads((one / "edl.json").read_text()))
            self.assertEqual(json.loads((two / "edl.json").read_text())["by_request"][0]["what"], "the dog")

    def test_the_proof_holds_against_the_round_the_guest_reviewed(self):
        """Each part is an unbroken slice of round 1, says where in that render it was heard, and the
        parts together are the whole round; that is what `review` writes into the part's record."""
        split = self.split
        with tempfile.TemporaryDirectory() as tmp:
            d = self.recording(pathlib.Path(tmp))
            (one, two), _ = self.make(d, "now something else entirely")
            p1, p2 = split.proof(one), split.proof(two)
            for k, p in ((1, p1), (2, p2)):
                self.assertEqual((p["of"], p["part"], p["parts"], p["round"]), ("long", k, 2, 1))
                self.assertEqual((p["verdict"], p["carries"], p["reason"]), ("slice", True, None))
                self.assertEqual((p["against"], p["parent_cut_again"], p["additions"]), ("rounds/1.json", False, []))
                self.assertEqual((p["whole"]["complete"], p["whole"]["dropped_seconds"]), (True, 0.0))
            self.assertEqual(p1["run"]["from"], 0.0)
            self.assertEqual(p1["run"]["to"], p2["run"]["from"], "nothing of the recording lies between them")
            self.assertAlmostEqual(p2["run"]["to"], self.kept(d), places=3)
            rnd = json.loads((d / "edl.json").read_text())["items"]
            card = next(it for it in rnd if it.get("title") == "Agents")
            self.assertEqual(p1["heard"], {"from": 6.0, "to": round(6.0 + card["out"], 3)})
            self.assertEqual(p2["heard"]["from"], round(6.0 + card["out"] + 2.7, 3), "after the card that was dropped")
            self.assertEqual(p2["heard"]["to"], round(6.0 + json.loads((d / "edl.json").read_text())["duration"], 3))
            self.assertEqual([r["slug"] for r in p2["whole"]["parts"]], ["long-1", "long-2"])
            block = split.review_block(two)
            self.assertEqual(
                {k: v for k, v in block.items() if k != "checked"}, {k: v for k, v in p2.items() if k != "checked"}
            )
            self.assertIsNone(split.review_block(d), "an episode that is not a part has no such record")
            self.assertIsNone(split.proof(d))
            json.dumps(block)  # it goes into review.json as it is

    def test_one_more_removal_makes_a_part_a_fresh_edit(self):
        """A cut added to a part after the split: that part is no longer a slice and says what is missing,
        the other part still is, the parts are no longer the whole, and the gates have a line to say."""
        split = self.split
        with tempfile.TemporaryDirectory() as tmp:
            d = self.recording(pathlib.Path(tmp))
            (one, two), _ = self.make(d, "now something else entirely")
            was = split.proof(two)
            self.remove(two, 51.5, 52.0)
            p = split.proof(two)
            self.assertEqual((p["verdict"], p["carries"]), ("fresh", False))
            self.assertEqual(p["differs"]["missing"], [[51.5, 52.0]])
            self.assertEqual(
                (p["differs"]["missing_seconds"], p["differs"]["added_seconds"], p["differs"]["moved"]),
                (0.5, 0.0, False),
            )
            self.assertIn("0.5 s that round 1 kept is not in this part, first at 00:00:51.500", p["reason"])
            self.assertIn("a removal was added", p["reason"])
            self.assertIn("a fresh edit, to be reviewed in full", p["reason"])
            self.assertIsNone(p["run"])
            self.assertEqual(split.proof(one)["verdict"], "slice", "the other part is what it was")
            self.assertEqual(
                (split.proof(one)["whole"]["complete"], split.proof(one)["whole"]["reason"]),
                (False, "long-2 is not an unbroken run of round 1"),
            )
            lines = []
            self.assertFalse(split.check(d, say=lines.append))
            self.assertTrue(lines[1].startswith("long-2: 0.5 s that round 1 kept"))
            # the gates: reviewed as a slice, and not one now
            self.assertEqual(split.gate(two, rev=None), [], "never reviewed from here: the other gate says so")
            why = split.gate(two, rev={"round": 1, "split": was})
            self.assertEqual(len(why), 1)
            self.assertIn("long-2 was reviewed as an unchanged slice of round 1 of long and is not one now", why[0])
            self.assertEqual(split.gate(two, rev={"round": 1, "split": p}), [], "reviewed as the fresh edit it is")
            self.assertIn("says nothing of the split", split.gate(two, rev={"round": 1})[0])
            self.assertEqual(split.gate(one, rev={"round": 1, "split": split.proof(one)}), [])
            self.assertEqual(split.gate(d), [], "not a part")

    def test_a_move_or_something_put_back_is_a_fresh_edit_too(self):
        """Not only a removal: the same recording in another order, and a stretch the round had cut."""
        split = self.split
        with tempfile.TemporaryDirectory() as tmp:
            d = self.recording(pathlib.Path(tmp))
            (one, two), _ = self.make(d, "now something else entirely")
            edl = json.loads((two / "edl.json").read_text())
            moved = dict(edl, items=[*edl["items"][2:], *edl["items"][:2]])
            (two / "edl.json").write_text(json.dumps(moved))
            p = split.proof(two)
            self.assertEqual((p["verdict"], p["differs"]["moved"]), ("fresh", True))
            self.assertIn("heard in another order than in round 1 (a passage was moved)", p["reason"])
            back = dict(edl, items=[*edl["items"][:2], {"type": "src", "t0": 54.9, "t1": 56.6}, *edl["items"][2:]])
            (two / "edl.json").write_text(json.dumps(back))
            p = split.proof(two)
            self.assertEqual((p["verdict"], p["differs"]["added"]), ("fresh", [[54.9, 56.6]]))
            self.assertIn("1.7 s is in this part that round 1 did not keep, first at 00:00:54.900", p["reason"])
            (two / "edl.json").unlink()
            self.assertEqual(
                (split.proof(two)["verdict"], split.proof(two)["reason"]), ("fresh", "long-2 has no edl.json")
            )

    def test_a_parent_cut_or_reviewed_again_takes_the_approval_with_it(self):
        """The round a part was split from has to be the parent's latest, and the parent's edit still that
        round's. Cut again, or sent for review again as round 2, and no part carries round 1's approval,
        though each is still a run of it: the reason says to split the parent again, `--check` fails, and
        a split made again from round 2 carries that."""
        split = self.split
        with tempfile.TemporaryDirectory() as tmp:
            d = self.recording(pathlib.Path(tmp))
            (one, two), _ = self.make(d, "now something else entirely")
            was, edit = split.proof(one), (d / "edl.json").read_text()
            self.assertEqual((was["verdict"], was["parent_round"], was["parent_cut_again"]), ("slice", 1, False))
            self.remove(d, 21.5, 22.0)  # the guest asked for a cut, and the parent was cut again
            p = split.proof(one)
            self.assertEqual((p["verdict"], p["carries"]), ("fresh", False))
            self.assertEqual((p["against"], p["parent_cut_again"], p["parent_round"]), ("rounds/1.json", True, 1))
            self.assertIsNotNone(p["run"], "it is still a run of round 1; it is round 1 that no longer stands")
            self.assertIn("long has been cut again since round 1", p["reason"])
            self.assertIn("review long again and split it from that round, or put its edit back", p["reason"])
            lines = []
            self.assertFalse(split.check(d, say=lines.append))
            self.assertTrue(lines[0].startswith("long-1: a fresh edit: long has been cut again since round 1"))
            self.assertIn(
                "long has been cut again since round 1, which this part was split from",
                split.gate(one, rev={"round": 1, "split": was}),
            )
            self.assertEqual(split.describe(d)[0].split(": ")[1], "long-1 (fresh), long-2 (fresh)")

            self.review(d, 2)  # and sent for review again
            for part in (one, two):
                p = split.proof(part)
                self.assertEqual((p["verdict"], p["carries"], p["round"], p["parent_round"]), ("fresh", False, 1, 2))
                self.assertIn(
                    f"long went for review again as round 2 after {part.name} was split from round 1", p["reason"]
                )
                self.assertIn("Remove the parts and split long again from round 2", p["reason"])
            lines = []
            self.assertFalse(split.check(d, say=lines.append), "exit 1")
            self.assertIn("long went for review again as round 2", lines[0])
            self.assertTrue(any("proof: a fresh edit: long went for review again" in x for x in split.describe(one)))
            shutil.rmtree(one)
            shutil.rmtree(two)
            (one, two), _ = self.make(d, "now something else entirely")
            p = split.proof(one)
            self.assertEqual(
                (p["verdict"], p["round"], p["parent_round"], p["against"]), ("slice", 2, 2, "rounds/2.json")
            )
            self.assertTrue(split.check(d, say=lines.append))
        with tempfile.TemporaryDirectory() as tmp:
            # the round's own edit: the copy `review` kept, or the parent's edl.json while it is that round's
            d = self.recording(pathlib.Path(tmp))
            (one, two), _ = self.make(d, "now something else entirely")
            edit, kept = (d / "edl.json").read_text(), (d / "rounds" / "1.json").read_text()
            self.remove(d, 21.5, 22.0)
            (d / "rounds" / "1.json").write_text(
                json.dumps({"round": 1, "items": json.loads((d / "edl.json").read_text())["items"]})
            )
            p = split.proof(one)
            self.assertEqual(
                (p["verdict"], p["reason"]), ("fresh", "rounds/1.json of long is not the edit long-1 was split from")
            )
            (d / "rounds" / "1.json").unlink()
            p = split.proof(one)
            self.assertEqual((p["verdict"], p["against"]), ("fresh", None))
            self.assertIn("the edit of round 1 of long is not on this machine", p["reason"])
            (d / "rounds" / "1.json").write_text(kept)
            self.assertEqual(
                split.proof(one)["verdict"], "fresh", "the copy is back, and the parent is still cut again"
            )
            (d / "edl.json").write_text(edit)
            self.assertEqual(split.proof(one)["verdict"], "slice", "its edit put back")
            (d / "rounds" / "1.json").unlink()
            p = split.proof(two)
            self.assertEqual((p["verdict"], p["against"]), ("slice", "edl.json"))
            (d / "out" / "review.json").unlink()
            p = split.proof(two)
            self.assertEqual((p["verdict"], p["parent_round"]), ("fresh", None))
            self.assertIn("long has no review record any more", p["reason"])
        with tempfile.TemporaryDirectory() as tmp:
            # no copy kept, and the parent's edit still the round's: that is the round
            d = self.recording(pathlib.Path(tmp))
            (d / "rounds" / "1.json").unlink()
            (one, two), _ = self.make(d, "now something else entirely")
            p = split.proof(two)
            self.assertEqual((p["verdict"], p["against"], p["heard"]), ("slice", "edl.json", None))
        with tempfile.TemporaryDirectory() as tmp:
            # cut again before the split: the parts are made from an edit no guest has seen, and it is said
            d = self.recording(pathlib.Path(tmp))
            self.remove(d, 21.5, 22.0)
            (one, two), lines = self.make(d, "now something else entirely")
            self.assertTrue(any("long has been cut again since round 1: its parts are made from" in x for x in lines))
            self.assertEqual([split.proof(x)["verdict"] for x in (one, two)], ["fresh", "fresh"])

    def test_a_recording_never_reviewed_has_nothing_to_carry(self):
        """The split works before any review: no round, no approval to carry, every part reviewed in full;
        the parts are still shown to be the parent's edit, whole."""
        split = self.split
        with tempfile.TemporaryDirectory() as tmp:
            d = self.recording(pathlib.Path(tmp), reviewed=False)
            (one, two), lines = self.make(d, "now something else entirely")
            self.assertEqual(lines[0], "long into 2 parts, which has not been reviewed")
            cfg = json.loads((one / "episode.json").read_text())
            self.assertEqual((cfg["split"]["round"], cfg["split"]["edit"], cfg["split"]["spans"]), (None, None, None))
            p = split.proof(one)
            self.assertEqual((p["verdict"], p["carries"], p["round"]), ("unreviewed", False, None))
            self.assertIn("long has never gone for review: there is no approval to carry", p["reason"])
            self.assertEqual((p["against"], p["whole"]["complete"], p["heard"]), ("edl.json", True, None))
            self.assertIsNotNone(p["run"])
            self.assertEqual([w for part in (one, two) for w in self.heard(part)], self.heard(d))
            out = []
            self.assertTrue(split.check(d, say=out.append))
            self.assertEqual(out[-1], "the parts end to end are the whole of long's edit: nothing dropped between them")
            # reviewed only after it was split: the parts were made with no round, and still carry none
            self.review(d, 1)
            p = split.proof(one)
            self.assertEqual(
                (p["verdict"], p["carries"], p["round"], p["parent_round"]), ("unreviewed", False, None, 1)
            )
            self.assertIn("long went for review (round 1) after it was split", p["reason"])
            self.assertIn("split long again from round 1, or review each part in full", p["reason"])
        with tempfile.TemporaryDirectory() as tmp:
            # the hosts' own episode names no guest: it is split like any other, and there is no review to carry
            d = self.recording(pathlib.Path(tmp), reviewed=False, guests=())
            (one, two), _ = self.make(d, "now something else entirely")
            p = split.proof(two)
            self.assertEqual((p["verdict"], p["carries"], p["whole"]["complete"]), ("unreviewed", False, True))
            self.assertIn("long names no guest, so there is no guest's review to carry", p["reason"])
            self.assertTrue(split.check(d, say=out.append))
            # no part of it is ever "fresh", and a part cut since is still not the parent's edit whole
            self.remove(two, 51.5, 52.0)
            self.assertEqual(split.proof(two)["verdict"], "unreviewed")
            self.assertFalse(split.check(d, say=out.append))
            self.assertEqual(
                out[-1], "the parts end to end are not the whole: long-2 is not an unbroken run of long's edit"
            )

    def test_an_addition_is_listed_and_allowed_only_at_a_seam(self):
        """What is neither the recording nor a chapter card is an addition. After the last words of a part
        that is not the last, or before the first of one that is not the first, it is a seam: listed, and
        the part is still a slice. Anywhere else the part is a fresh edit."""
        split = self.split
        seam = {"type": "seam", "name": "seymour-close", "dur": 8.5}
        with tempfile.TemporaryDirectory() as tmp:
            d = self.recording(pathlib.Path(tmp))
            (one, two), _ = self.make(d, "now something else entirely")
            edl = json.loads((one / "edl.json").read_text())

            def with_items(part, items):
                (part / "edl.json").write_text(json.dumps(dict(edl, items=items)))
                return split.proof(part)

            p = with_items(one, [*edl["items"], seam])
            self.assertEqual((p["verdict"], p["carries"]), ("slice", True))
            self.assertEqual(
                p["additions"],
                [{"at": "end", "type": "seam", "name": "seymour-close", "seconds": 8.5, "allowed": True}],
            )
            self.assertTrue(p["whole"]["complete"], "a seam drops nothing of the round")
            p = with_items(one, [seam, *edl["items"]])
            self.assertEqual(
                (p["verdict"], p["additions"][0]["at"], p["additions"][0]["allowed"]), ("fresh", "start", False)
            )
            self.assertIn(
                "an addition (seam seymour-close) sits at the start of part 1, which is not a seam", p["reason"]
            )
            p = with_items(one, [*edl["items"][:2], seam, *edl["items"][2:]])
            self.assertEqual((p["verdict"], p["additions"][0]["at"]), ("fresh", "inside"))
            self.assertIn("sits at the middle of part 1", p["reason"])
            two_edl = json.loads((two / "edl.json").read_text())
            (two / "edl.json").write_text(json.dumps(dict(two_edl, items=[seam, *two_edl["items"]])))
            self.assertEqual(
                (split.proof(two)["verdict"], split.proof(two)["additions"][0]["allowed"]), ("slice", True)
            )
            (two / "edl.json").write_text(json.dumps(dict(two_edl, items=[*two_edl["items"], seam])))
            self.assertEqual(split.proof(two)["verdict"], "fresh", "the end of the last part is the end, not a seam")

    def test_a_part_may_begin_in_the_middle_of_a_kept_stretch(self):
        """Words that do not start a stretch divide it just before the word, on the cutter's 2 ms grid;
        nothing is dropped, the chapter in progress carries on as the part's first, and the proof holds."""
        split = self.split
        with tempfile.TemporaryDirectory() as tmp:
            d = self.recording(pathlib.Path(tmp))
            (one, two), lines = self.make(d, "and passkeys are newer")
            self.assertTrue(
                any("part 2 begins inside a kept stretch, 00:00:33.550 in the recording" in x for x in lines)
            )
            a, b = json.loads((one / "edl.json").read_text()), json.loads((two / "edl.json").read_text())
            self.assertEqual(
                (a["items"][-1]["t1"], b["items"][0]["t0"]), (33.55, 33.55), "halfway between the two words"
            )
            self.assertEqual(
                self.heard(one)[-3:] + self.heard(two)[:4], "and still good and passkeys are newer".split()
            )
            self.assertEqual([c["title"] for c in b["chapters"]], ["Keys", "Agents", "Starting"])
            self.assertEqual(json.loads((two / "chapters.json").read_text())[0], {"title": "Keys"})
            p = split.proof(two)
            self.assertEqual(
                (p["verdict"], p["whole"]["complete"], p["whole"]["dropped_seconds"]), ("slice", True, 0.0)
            )
            self.assertEqual(split.proof(one)["run"]["to"], p["run"]["from"])
            # the second part begun half a second early: each is a run of the round, and the listener
            # would hear that half second twice
            b["items"][0]["t0"] = 33.05
            (two / "edl.json").write_text(json.dumps(b))
            p = split.proof(two)
            self.assertEqual((p["verdict"], p["whole"]["reason"]), ("fresh", "long-2 starts before long-1 ends"))
            self.assertIn("it starts 0.5 s before long-1 ends: both parts hold that much of round 1", p["reason"])
            self.assertEqual(split.proof(one)["verdict"], "slice")

    def test_what_is_dropped_between_two_parts_is_listed_with_its_words(self):
        """A part trimmed at a dividing point: each is still an unbroken run, the parts are the round save
        what lies between them, and that is listed with what was said in it."""
        split = self.split
        with tempfile.TemporaryDirectory() as tmp:
            d = self.recording(pathlib.Path(tmp))
            (one, two), _ = self.make(d, "now something else entirely")
            edl = json.loads((one / "edl.json").read_text())
            last = edl["items"].pop()
            self.assertEqual(last["type"], "src")
            while edl["items"][-1]["type"] != "src":
                edl["items"].pop()
            (one / "edl.json").write_text(json.dumps(edl))
            p = split.proof(one)
            self.assertEqual(p["verdict"], "slice")
            w = p["whole"]
            self.assertEqual((w["complete"], w["dropped_seconds"]), (True, round(last["t1"] - last["t0"], 3)))
            self.assertEqual(w["dropped"][0]["before"], "long-2")
            self.assertEqual(w["dropped"][0]["spans"], [[last["t0"], last["t1"]]])
            self.assertEqual(w["dropped"][0]["words"], "keys are old and still good and passkeys are newer".split())
            lines = []
            self.assertTrue(split.check(d, say=lines.append), "allowed, and said")
            self.assertEqual(
                lines[-2:],
                [
                    "the parts end to end are the whole of round 1, but for 4.5 s dropped at a dividing point: it "
                    "was in what the guest reviewed and is in no part, and the guest will be shown it",
                    "  dropped before long-2: 4.5 s from 00:00:30.900 in the recording, "
                    "'keys are old and still good and passkeys are newer'",
                ],
            )
            self.assertIn(lines[-1], split.describe(one), "and `status` says it of either part")
            self.assertIn(lines[-1], split.describe(two))

    def test_the_first_part_starts_and_the_last_ends_where_the_round_does(self):
        """What lies between two parts is dropped at a dividing point. What is lopped off the start of the
        first or the end of the last is a cut nobody was shown: that part is a fresh edit, though it is
        still an unbroken run, and the parts are not the whole. A middle part may lose either end."""
        split = self.split
        with tempfile.TemporaryDirectory() as tmp:
            d = self.recording(pathlib.Path(tmp))
            (one, two, three), _ = self.make(d, "now something else entirely", "last question where to start")

            def without(part, first=False, last=False):
                edl = json.loads((part / "edl.json").read_text())
                keep = [it for it in edl["items"] if it["type"] == "src"]
                gone = ([keep[0]] if first else []) + ([keep[-1]] if last else [])
                items = [it for it in edl["items"] if it not in gone]
                while items[0]["type"] != "src":
                    items.pop(0)
                while items[-1]["type"] != "src":
                    items.pop()
                (part / "edl.json").write_text(json.dumps(dict(edl, items=items)))
                return edl

            was = without(one, first=True)
            p = split.proof(one)
            self.assertEqual((p["verdict"], p["run"]["from"]), ("fresh", 2.1))
            self.assertIn("it starts 2.1 s into round 1, and the first part starts where that does", p["reason"])
            self.assertEqual((p["differs"]["missing"], p["differs"]["missing_seconds"]), ([[0.9, 3.0]], 2.1))
            self.assertEqual(
                (p["whole"]["complete"], p["whole"]["reason"]), (False, "long-1 starts 2.1 s into round 1")
            )
            (one / "edl.json").write_text(json.dumps(was))
            was = without(three, last=True)
            p = split.proof(three)
            self.assertEqual(p["verdict"], "fresh")
            self.assertIn("it ends 1.7 s before round 1 does, and the last part ends where it does", p["reason"])
            self.assertEqual(p["differs"]["missing"], [[90.9, 92.6]])
            self.assertEqual(
                (p["whole"]["complete"], p["whole"]["reason"]), (False, "long-3 ends 1.7 s before round 1 does")
            )
            self.assertFalse(split.check(d, say=lambda line: None))
            (three / "edl.json").write_text(json.dumps(was))
            two_edl = without(two, first=True, last=True)
            p = split.proof(two)
            self.assertEqual((p["verdict"], p["whole"]["complete"]), ("slice", True))
            self.assertEqual([x["seconds"] for x in p["whole"]["dropped"]], [2.1, 1.7])
            # two parts that both hold one stretch of the round are not the round end to end
            edl = json.loads((one / "edl.json").read_text())
            again = [it for it in edl["items"] if it["type"] == "src"][-1]
            (two / "edl.json").write_text(json.dumps(dict(two_edl, items=[again, *two_edl["items"]])))
            rnd = split.spans(json.loads((d / "rounds" / "1.json").read_text())["items"])
            w = split.whole(d, json.loads((two / "episode.json").read_text())["split"], rnd, 1)
            self.assertEqual((w["complete"], w["reason"]), (False, "long-2 starts before long-1 ends"))
            self.assertEqual([r["unbroken"] for r in w["parts"]], [True, True, True])

    def test_a_part_is_held_to_the_recording_and_the_transcript_it_was_split_from(self):
        """The seconds of an edit mean nothing without what they index. A part whose source leads somewhere
        else, whose manifest has other tracks or offsets, whose tracks are other files, or whose parent's
        transcript has changed is not a slice, whatever its spans say; where someone sits in the picture
        is not part of that."""
        split = self.split
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            d = self.recording(root)
            self.recording(root, slug="other")
            (one, two), lines = self.make(d, "now something else entirely")
            block = json.loads((two / "episode.json").read_text())["split"]
            self.assertRegex(block["words"], r"^[0-9a-f]{64}$")
            self.assertRegex(block["manifest"], r"^[0-9a-f]{64}$")
            self.assertEqual(block["tracks"], {"source/ann.wav": 100, "source/bo.wav": 120})
            good = {"links": True, "manifest": True, "tracks": True, "transcript": True, "transcript_by": "round"}
            self.assertEqual(split.proof(two)["pinned"], good)
            self.assertFalse(any("transcript" in x for x in lines), "nothing to say when it is the one shown")

            def fresh(why, **pinned):
                p = split.proof(two)
                self.assertEqual((p["verdict"], p["carries"]), ("fresh", False), why)
                self.assertIn(why, p["reason"])
                self.assertEqual(p["pinned"], {**good, **pinned})
                self.assertIsNotNone(p["run"], "the spans are what they were: that is the point")

            def slice_again():
                self.assertEqual((split.proof(two)["verdict"], split.proof(two)["pinned"]), ("slice", good))

            # the link to the recording led elsewhere, or is a folder of the part's own
            (two / "source").unlink()
            os.symlink(os.path.join("..", "other", "source"), two / "source")
            fresh("long-2/source does not lead to long/source", links=False)
            (two / "source").unlink()
            shutil.copytree(d / "source", two / "source")
            fresh("long-2/source does not lead to long/source", links=False)
            shutil.rmtree(two / "source")
            fresh("long-2/source does not lead to long/source", links=False, tracks=False)
            os.symlink(os.path.join("..", "long", "source"), two / "source")
            (two / "transcript").unlink()
            os.symlink(os.path.join("..", "other", "transcript"), two / "transcript")
            fresh("long-2/transcript does not lead to long/transcript", links=False)
            (two / "transcript").unlink()
            os.symlink(os.path.join("..", "long", "transcript"), two / "transcript")
            slice_again()

            # the part's manifest: an offset moved a minute, a track exchanged
            kept = (two / "manifest.json").read_text()
            m = json.loads(kept)
            m["participants"][1]["offset"] = 60.0833
            (two / "manifest.json").write_text(json.dumps(m))
            fresh("manifest.json of long-2 is not the one the split was made with", manifest=False)
            m = json.loads(kept)
            m["tracks"][0] = "source/anne.wav"
            (two / "manifest.json").write_text(json.dumps(m))
            fresh("manifest.json of long-2 is not the one the split was made with", manifest=False, tracks=False)
            m = json.loads(kept)
            m["participants"][0]["layout"]["centre"] = 0.0  # where she sits is the picture's business
            (two / "manifest.json").write_text(json.dumps(m))
            slice_again()
            (two / "manifest.json").write_text(kept)

            # the parent's manifest, and a track that is another file
            theirs = (d / "manifest.json").read_text()
            m = json.loads(theirs)
            m["participants"][0]["offset"] = 1.5
            (d / "manifest.json").write_text(json.dumps(m))
            fresh("manifest.json of long has changed since the split", manifest=False)
            (d / "manifest.json").write_text(theirs)
            (d / "source" / "bo.wav").write_bytes(b"\0" * 121)
            fresh("the tracks of long-2 are not the files the split was made from", tracks=False)
            (d / "source" / "bo.wav").write_bytes(b"\0" * 120)
            slice_again()

            # the transcript: a fix merged into the parent's words after the split changes every part unseen
            words = (d / "transcript" / "words.json").read_text()
            (d / "transcript" / "words.json").write_text(words.replace('"tired"', '"tyred"'))
            fresh("transcript/words.json of long has changed since the split", transcript=False)
            self.assertIn(
                "it now reads 'never get tyred which cuts' where the guest was shown 'never get tired which cuts'",
                split.proof(two)["reason"],
            )
            self.assertEqual(split.proof(one)["verdict"], "fresh", "every part reads the one transcript")
            self.assertFalse(split.check(d, say=lambda line: None))
            (d / "transcript" / "words.json").write_text(words)
            slice_again()

            # a split made before any of this was recorded is made again
            cfg = json.loads((two / "episode.json").read_text())
            for key in ("words", "manifest", "tracks"):
                cfg["split"].pop(key)
            (two / "episode.json").write_text(json.dumps(cfg))
            p = split.proof(two)
            self.assertEqual(p["verdict"], "fresh")
            self.assertIn("remove the parts of long and split it again", p["reason"])

    def test_the_transcript_is_the_one_the_round_showed_the_guest(self):
        """Between the review and the split the transcript can change too, and the split would record the
        changed one. So a reviewed parent's words are set against the transcript file its round hashed:
        the words the round's edit keeps, as they read now, must be the words the guest was shown. When
        that file has been written again, only the split's own record is left to hold to, and it says so."""
        split, eplib = self.split, self.eplib
        with tempfile.TemporaryDirectory() as tmp:
            d = self.recording(pathlib.Path(tmp))
            edl = json.loads((d / "edl.json").read_text())
            words = json.loads((d / "transcript" / "words.json").read_text())["words"]
            kept = split.heard_words(edl["items"], words)
            self.assertEqual([w["w"] for w in kept], [w["w"] for w in eplib.map_words(edl, words)])
            self.assertTrue(all(w in words for w in kept), "the words as the transcript has them, times untouched")
            self.assertNotIn("barked", [w["w"] for w in kept])
            text = (d / "transcript" / "words.json").read_text()
            (d / "transcript" / "words.json").write_text(text.replace('"passkeys"', '"passwords"'))
            (one, two), lines = self.make(d, "now something else entirely")
            said = [x for x in lines if x.endswith("no part will carry the approval of round 1")]
            self.assertEqual(len(said), 1)
            self.assertIn(
                "it now reads 'good and passwords are newer' where the guest was shown 'good and passkeys are newer'",
                said[0],
            )
            self.assertTrue(said[0].endswith("no part will carry the approval of round 1"))
            for part in (one, two):
                p = split.proof(part)
                self.assertEqual(
                    (p["verdict"], p["pinned"]["transcript"], p["pinned"]["transcript_by"]), ("fresh", False, "round")
                )
                self.assertIn("the transcript of long is not the one round 1 showed", p["reason"])
            (d / "transcript" / "words.json").write_text(text)
            self.assertEqual(split.proof(one)["verdict"], "fresh", "and not the one the split recorded either")
        with tempfile.TemporaryDirectory() as tmp:
            # a word in what the edit cut is nobody's business: the guest was never shown it
            d = self.recording(pathlib.Path(tmp))
            text = (d / "transcript" / "words.json").read_text()
            (d / "transcript" / "words.json").write_text(text.replace('"barked"', '"howled"'))
            (one, two), lines = self.make(d, "now something else entirely")
            self.assertEqual(split.proof(two)["verdict"], "slice")
            # the file the round showed written again (the parent released again): the split's record is what is left
            (d / "out" / "transcript.json").write_text(json.dumps({"version": "1.0.0", "segments": []}))
            p = split.proof(two)
            self.assertEqual((p["verdict"], p["pinned"]["transcript_by"]), ("slice", "split"))
            shutil.rmtree(one)
            shutil.rmtree(two)
            _, lines = self.make(d, "now something else entirely")
            self.assertTrue(any("the transcript round 1 showed is not on this machine" in x for x in lines))
        with tempfile.TemporaryDirectory() as tmp:
            # with a passage moved, the words come in the order they are heard, as the transcript file has them
            d = self.recording(pathlib.Path(tmp), move=(8, "after", 10))
            (one, two), _ = self.make(d, "now something else entirely")
            self.assertEqual([split.proof(x)["pinned"]["transcript_by"] for x in (one, two)], ["round", "round"])
            self.assertEqual([split.proof(x)["verdict"] for x in (one, two)], ["slice", "slice"])
            edl = json.loads((d / "edl.json").read_text())
            words = json.loads((d / "transcript" / "words.json").read_text())["words"]
            self.assertEqual(
                [w["w"] for w in split.heard_words(edl["items"], words)], [w["w"] for w in eplib.map_words(edl, words)]
            )
            self.assertEqual(self.heard(two)[-12:-4], "start with the basics which cuts both ways".split())

    def test_a_fade_that_is_not_the_rounds_is_not_a_slice(self):
        """A crossfade takes half its length from beyond each side of a join, so a long one plays what was
        cut. Every join's fades are the round's; the part's own first and last are `assemble`'s to make;
        and a stretch divided where nothing is heard of it (the same fade on both sides) is one stretch."""
        split = self.split
        with tempfile.TemporaryDirectory() as tmp:
            d = self.recording(pathlib.Path(tmp))
            (one, two), _ = self.make(d, "now something else entirely")
            edl = json.loads((two / "edl.json").read_text())

            def with_items(items):
                (two / "edl.json").write_text(json.dumps(dict(edl, items=items)))
                return split.proof(two)

            src = [i for i, it in enumerate(edl["items"]) if it["type"] == "src"]
            items = json.loads(json.dumps(edl["items"]))
            items[src[1]]["xf_in"] = 2.0
            p = with_items(items)
            self.assertEqual((p["verdict"], p["carries"]), ("fresh", False))
            self.assertEqual(p["differs"]["fades"], [{"at": 50.9, "side": "in", "round": 0.06, "part": 2.0}])
            self.assertEqual((p["differs"]["missing"], p["differs"]["added"], p["differs"]["cards"]), ([], [], []))
            self.assertIn(
                "1 crossfade(s) are not round 1's, first at 00:00:50.900 in the recording (2 s here, 0.06 s in round 1)",
                p["reason"],
            )
            self.assertIsNotNone(p["run"])
            items = json.loads(json.dumps(edl["items"]))
            items[src[1]].pop("xf_out")  # no fade named is the 20 ms `assemble` gives, and the round named 60
            p = with_items(items)
            self.assertEqual(p["differs"]["fades"], [{"at": 52.6, "side": "out", "round": 0.06, "part": 0.02}])
            items = json.loads(json.dumps(edl["items"]))
            items[0]["xf_in"], items[-1]["xf_out"] = 2.0, 2.0  # the part's own ends: assemble fades those itself
            self.assertEqual(with_items(items)["verdict"], "slice")
            # one stretch written as two that meet
            it = edl["items"][src[1]]
            mid = round((it["t0"] + it["t1"]) / 2, 3)
            for fade_out, fade_in, verdict in ((0.02, 0.02, "slice"), (0.5, 0.5, "slice"), (0.5, 0.02, "fresh")):
                halves = [{**it, "t1": mid, "xf_out": fade_out}, {**it, "t0": mid, "xf_in": fade_in}]
                p = with_items([*edl["items"][: src[1]], *halves, *edl["items"][src[1] + 1 :]])
                self.assertEqual(p["verdict"], verdict, (fade_out, fade_in))
            self.assertEqual(
                p["differs"]["fades"],
                [
                    {"at": mid, "side": "in", "round": None, "part": 0.02},
                    {"at": mid, "side": "out", "round": None, "part": 0.5},
                ],
            )
            self.assertIn("(no join in round 1)".replace("(", ""), p["reason"].replace("0.02 s here, ", ""))
            self.assertEqual(with_items(edl["items"])["verdict"], "slice")
            self.assertEqual(split.proof(one)["verdict"], "slice")

    def test_a_parts_cards_are_the_rounds_cards(self):
        """A chapter card is part of what the guest watched: where it stands, how long, what it says. The
        one a dividing point drops aside, a part's cards are the round's in its run; moved, lengthened,
        retitled, added or taken away, the part is not a slice, and the record says which."""
        split = self.split
        with tempfile.TemporaryDirectory() as tmp:
            d = self.recording(pathlib.Path(tmp))
            (one, two), _ = self.make(d, "now something else entirely")
            edl = json.loads((one / "edl.json").read_text())
            at = next(i for i, it in enumerate(edl["items"]) if it["type"] == "card")
            card = edl["items"][at]
            self.assertEqual((card["title"], edl["items"][at + 1]["t0"]), ("Keys", 20.9))

            def with_items(items):
                (one / "edl.json").write_text(json.dumps(dict(edl, items=items)))
                p = split.proof(one)
                self.assertIsNotNone(p["run"], "the recording it keeps is the round's, to the millisecond")
                return p

            rest = [it for it in edl["items"] if it is not card]
            p = with_items([*rest[: at + 1], card, *rest[at + 1 :]])  # one stretch later
            self.assertEqual((p["verdict"], p["carries"]), ("fresh", False))
            self.assertEqual(
                p["differs"]["cards"], [{"what": "moved", "title": "Keys", "before": 30.9, "round": 20.9, "part": 30.9}]
            )
            self.assertIn(
                "the chapter card 'Keys' is not where round 1 has it, before 00:00:30.900 in the recording", p["reason"]
            )
            # in the middle of a sentence: the stretch divided around it, every second of it still there
            it = rest[at + 1]
            p = with_items([*rest[: at + 1], {**it, "t1": 33.0}, card, {**it, "t0": 33.0}, *rest[at + 2 :]])
            self.assertEqual(
                (p["verdict"], p["differs"]["cards"][0]["what"], p["differs"]["cards"][0]["part"]),
                ("fresh", "moved", 33.0),
            )
            p = with_items([{**x, "dur": 30.0} if x is card else x for x in edl["items"]])
            self.assertEqual(
                p["differs"]["cards"], [{"what": "length", "title": "Keys", "before": 20.9, "round": 2.7, "part": 30.0}]
            )
            self.assertIn("the chapter card 'Keys' is 30.0 s long and round 1's is 2.7 s", p["reason"])
            p = with_items([{**x, "title": "Passwords"} if x is card else x for x in edl["items"]])
            self.assertEqual(
                p["differs"]["cards"],
                [{"what": "title", "title": "Passwords", "before": 20.9, "round": "Keys", "part": "Passwords"}],
            )
            self.assertIn("the chapter card 'Keys' of round 1 reads 'Passwords' in this part", p["reason"])
            p = with_items(rest)
            self.assertEqual((p["verdict"], p["differs"]["cards"][0]["what"]), ("fresh", "missing"))
            self.assertIn("the chapter card 'Keys' of round 1 is not in this part", p["reason"])
            extra = {"type": "card", "title": "Thanks", "dur": 2.7}
            p = with_items([*edl["items"][:1], extra, *edl["items"][1:]])
            self.assertEqual(
                p["differs"]["cards"],
                [{"what": "added", "title": "Thanks", "before": 10.9, "round": None, "part": 2.7}],
            )
            self.assertIn("a chapter card 'Thanks' is in this part that round 1 does not have", p["reason"])
            for items in ([extra, *edl["items"]], [*edl["items"], extra]):  # nor at either end
                self.assertEqual(with_items(items)["verdict"], "fresh")
            self.assertEqual(
                (with_items(edl["items"])["verdict"], with_items(edl["items"])["differs"]), ("slice", None)
            )
            # the card the dividing point dropped is not missed, in either part
            self.assertEqual(split.proof(two)["verdict"], "slice")

    def test_where_a_part_sits_in_a_round(self):
        """The arithmetic under the proof, on bare spans: a run may start inside the round's stretch and
        end inside one, and nothing else about any stretch may differ; two stretches that meet are one."""
        split = self.split
        rnd = [[10.0, 20.0], [30.0, 45.0], [50.0, 60.0]]
        self.assertEqual(split.locate([[10.0, 20.0], [30.0, 45.0], [50.0, 60.0]], rnd), (0.0, 35.0))
        self.assertEqual(split.locate([[10.0, 20.0], [30.0, 40.0]], rnd), (0.0, 20.0), "it ends inside a stretch")
        self.assertEqual(split.locate([[12.0, 20.0], [30.0, 45.0]], rnd), (2.0, 25.0), "it starts inside one")
        self.assertEqual(split.locate([[32.0, 41.0]], rnd), (12.0, 21.0), "or both, inside the same one")
        self.assertEqual(split.locate([[50.0, 60.0]], rnd), (25.0, 35.0))
        for part, why in (
            ([[10.0, 25.0], [30.0, 45.0]], "a stretch runs past the round's"),
            ([[10.0, 20.0], [28.0, 45.0]], "a stretch starts before the round's"),
            ([[10.0, 18.0], [30.0, 45.0]], "a stretch stops short at a join: a removal widened"),
            ([[10.0, 20.0], [32.0, 45.0]], "a stretch starts late at a join"),
            ([[10.0, 20.0], [30.0, 47.0]], "the last stretch runs past the round's"),
            ([[30.0, 45.0], [50.0, 62.0]], "the last stretch runs past the end of the round"),
            ([[8.0, 20.0], [30.0, 45.0]], "it starts before the round does"),
            ([[22.0, 24.0]], "it is in what the round cut"),
            ([[10.0, 20.0], [50.0, 60.0]], "a stretch of the round is left out"),
            ([[30.0, 45.0], [10.0, 20.0]], "the same stretches in another order"),
            ([[50.0, 60.0], [70.0, 80.0]], "it goes on after the round has ended"),
            ([], "nothing"),
        ):
            self.assertIsNone(split.locate(part, rnd), why)
        src = [{"type": "src", "t0": 0.0, "t1": 5.0}, {"type": "src", "t0": 5.0, "t1": 9.0}]
        card = {"type": "card", "title": "Next", "dur": 2.7}
        self.assertEqual(split.spans(src), [[0.0, 9.0]], "the cutter divided a stretch; nothing was cut")
        self.assertEqual(
            split.spans([src[0], card, src[1], {"type": "src", "t0": 9.5, "t1": 12.0}]), [[0.0, 9.0], [9.5, 12.0]]
        )
        self.assertEqual(split.spans_hash(split.spans(src)), split.spans_hash([[0.0, 9.0]]))
        self.assertNotEqual(split.spans_hash([[0.0, 9.0]]), split.spans_hash([[0.0, 5.0], [5.5, 9.0]]))

    def test_a_passage_moved_stays_in_one_part(self):
        """A passage set down elsewhere (moves.json) goes with the part that holds it, which can then cut
        itself again; a split that would leave the passage in one part and where it came from, or where it
        was set down, in another is refused, and so is one whose moves.json is not the edit's."""
        split = self.split
        at = "now something else entirely"
        with tempfile.TemporaryDirectory() as tmp:
            d = self.recording(pathlib.Path(tmp), move=(8, "after", 10))  # "which cuts both ways", after "the basics"
            (one, two), _ = self.make(d, at)
            self.assertFalse((one / "moves.json").exists())
            self.assertNotIn("moves", json.loads((one / "edl.json").read_text()))
            self.assertEqual(json.loads((two / "moves.json").read_text()), json.loads((d / "moves.json").read_text()))
            self.assertEqual(
                [mv["why"] for mv in json.loads((two / "edl.json").read_text())["moves"]], ["said too late"]
            )
            self.assertEqual([w for p in (one, two) for w in self.heard(p)], self.heard(d))
            self.assertEqual([split.proof(p)["verdict"] for p in (one, two)], ["slice", "slice"])
            shutil.rmtree(one)
            shutil.rmtree(two)
            (d / "moves.json").write_text("[]")
            with self.assertRaisesRegex(SystemExit, "long: moves.json has 0 moves and the edit 1: cut it again first"):
                split.make(d, [at], say=lambda line: None)
        with tempfile.TemporaryDirectory() as tmp:
            # "agents never get tired", from the second half, set down in the first
            d = self.recording(pathlib.Path(tmp), move=(6, "after", 2))
            with self.assertRaisesRegex(
                SystemExit, "part 2 holds recording from before the end of part 1: a passage was moved across"
            ):
                split.make(d, [at], say=lambda line: None)
            self.assertEqual(sorted(x.name for x in pathlib.Path(tmp).iterdir()), ["long"])
        with tempfile.TemporaryDirectory() as tmp:
            # "first tell us about keys" set down before the words part 2 opens on: the passage would be in
            # part 1 and the words it was set down before in part 2, and part 1 could not be cut again
            d = self.recording(pathlib.Path(tmp), move=(2, "before", 5))
            with self.assertRaisesRegex(SystemExit, "the move 'said too late' does not lie inside one part"):
                split.make(d, [at], say=lambda line: None)
            self.assertEqual(sorted(x.name for x in pathlib.Path(tmp).iterdir()), ["long"])

    def test_the_stages_that_make_a_recording_refuse_a_part(self):
        """ingest, transcribe, fillers and align themselves, and `episode.py run` asked for any of them:
        each stops at a part before it looks for a venv, a tool or a file, and variants.py --choose leaves
        a part cut on its own stretch of the recording."""
        tools = pathlib.Path(__file__).resolve().parent.parent / "tools"

        def load(file, name):
            spec = importlib.util.spec_from_file_location(name, tools / file)
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return module

        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            d = self.recording(root)
            (one, two), _ = self.make(d, "now something else entirely")
            before = sorted(str(x.relative_to(root)) for x in root.rglob("*"))

            def refused(module, argv, why):
                for name in ("EPISODES",):
                    if hasattr(module, name):
                        setattr(module, name, root)
                if hasattr(module, "ep_dir"):
                    module.ep_dir = lambda slug: root / slug
                started = AssertionError("the stage went on past a part")
                with (
                    unittest.mock.patch.object(sys, "argv", [module.__file__, *argv]),
                    unittest.mock.patch.object(subprocess, "call", side_effect=started),
                    unittest.mock.patch.object(subprocess, "run", side_effect=started),
                    unittest.mock.patch.object(os, "execv", side_effect=started),
                    self.assertRaisesRegex(SystemExit, why),
                ):
                    module.main()

            for stage in ("ingest", "transcribe", "fillers", "align"):
                with self.subTest(stage=stage):
                    module = load(f"{stage}.py", f"tools_{stage}")
                    argv = ["long-2", str(root / "package")] if stage == "ingest" else ["long-2"]
                    refused(module, argv, f"long-2 is part 2 of long .* {stage} never runs for a part")
            episode = load("episode.py", "tools_episode")
            for stage in ("ingest", "transcribe", "fillers", "align"):
                for how in ("--from", "--only"):
                    with self.subTest(run=stage, how=how):
                        refused(
                            episode,
                            ["run", "long-2", how, stage],
                            f"long-2 is part 2 of long and shares its recording and transcript: {stage} never runs",
                        )
            self.assertEqual(
                sorted(str(x.relative_to(root)) for x in root.rglob("*")), before, "and nothing was written"
            )

            variants = load("variants.py", "tools_variants")
            variants.ep_dir = lambda slug: root / slug
            bounds = {
                key: json.loads((two / "episode.json").read_text())["cut"][key] for key in ("start", "end", "pad")
            }
            with unittest.mock.patch.object(sys, "argv", [variants.__file__, "long-2", "--choose", "tightest"]):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(variants.main(), 0)
            cfg = json.loads((two / "episode.json").read_text())
            self.assertEqual(cfg["variant"], "tightest")
            self.assertEqual({key: cfg["cut"].get(key) for key in bounds}, bounds, "how it is cut, never where")
            self.assertEqual((cfg["cut"]["fillers"], cfg["cut"]["gap_clear"]), ("all", 0.06), "the variant's settings")
            with unittest.mock.patch.object(sys, "argv", [variants.__file__, "long", "--choose", "tightest"]):
                with contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(variants.main(), 0)
            for key in bounds:
                self.assertNotIn(
                    key, json.loads((d / "episode.json").read_text())["cut"], "an episode's own is replaced"
                )

    def test_what_split_refuses(self):
        """A folder of a part's name, a part, an approved or staged parent, an episode not yet cut, words
        nobody said, words said twice, words the edit cut, and points out of order; and a refusal leaves
        nothing behind."""
        split = self.split
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            d = self.recording(root)
            at = "now something else entirely"

            def refused(why, *ats, folder=d):
                with self.assertRaisesRegex(SystemExit, why):
                    split.make(folder, list(ats), say=lambda line: None)
                self.assertEqual(sorted(p.name for p in root.iterdir()), ["long"], "nothing was written")
                self.assertNotIn("parts", json.loads((d / "episode.json").read_text()))

            refused("'the moon landing' is not in the transcript", "the moon landing")
            refused("the first words of part 2: 'and' is said 3 times, at .*; quote more of it$", "and")
            refused("'sorry my dog barked' .* are not in the edit, they were cut", "sorry my dog barked")
            refused("the dividing points are out of order: 'first tell us about keys'", at, "first tell us about keys")
            refused("the dividing points are out of order", at, at)
            refused("part 1 would be empty", "welcome to the show")
            (root / "long-2").mkdir()
            with self.assertRaisesRegex(SystemExit, "long-2 exists: long is split already, or the name is taken"):
                split.make(d, [at], say=lambda line: None)
            self.assertFalse((root / "long-1").exists())
            (root / "long-2").rmdir()

            cfg = json.loads((d / "episode.json").read_text())
            (d / "episode.json").write_text(
                json.dumps(dict(cfg, number="12", approved={"number": "12", "release": "2027-01-05"}))
            )
            with self.assertRaisesRegex(
                SystemExit, "long is approved as episode 12 for release 2027-01-05: a split comes"
            ):
                split.make(d, [at], say=lambda line: None)
            (d / "episode.json").write_text(json.dumps(cfg))
            (d / "out" / "staged.json").write_text("{}")
            refused(r"long is staged \(out/staged.json\)", at)
            (d / "out" / "staged.json").unlink()
            edl = (d / "edl.json").read_text()
            (d / "edl.json").unlink()
            refused("long has no edl.json: a split divides the edit, so the episode is cut first", at)
            (d / "edl.json").write_text(edl)

            out = []
            self.assertEqual([p.name for p in split.make(d, [at], dry_run=True, say=out.append)], ["long-1", "long-2"])
            self.assertEqual(out[-1], "dry run: nothing written")
            self.assertEqual(sorted(p.name for p in root.iterdir()), ["long"])
            (one, two), _ = self.make(d, at)
            with self.assertRaisesRegex(SystemExit, "long-1 is part 1 of long: a part is not split again"):
                split.make(one, ["first tell us about keys"], say=lambda line: None)
            with self.assertRaisesRegex(SystemExit, "long-1 exists"):
                split.make(d, [at], say=lambda line: None)
            with self.assertRaisesRegex(SystemExit, "is not a slug the engine takes"):
                split.make(self.recording(root, slug="Long Episode"), [at], say=lambda line: None)
            again = self.recording(root, slug="again")
            self.make(again, "first tell us about keys", at)
            shutil.rmtree(root / "again-1")
            shutil.rmtree(root / "again-2")
            with self.assertRaisesRegex(SystemExit, "again-3 is a part of again from an earlier split"):
                split.make(again, [at], say=lambda line: None)

    def test_a_parts_slug_is_one_the_engine_takes_and_is_never_read_as_a_number(self):
        """ep11-2 is a slug like any other to the engine: the pattern an arrival is held to is the one
        split holds a part's name to, the Episodes screen's addresses take the hyphen, and a short link
        is made from the episode's number, which a part is given at approval, never from its slug."""
        import arrive

        self.assertEqual(self.split.SLUG.pattern, arrive.SLUG.pattern)
        self.assertTrue(arrive.SLUG.fullmatch("ep11-2"))
        source = (pathlib.Path(__file__).resolve().parent / "web.py").read_text()
        routes = re.findall(r're\.fullmatch\(\s*r"([^"]*/episodes/[^"]*)"', source)
        self.assertGreaterEqual(len(routes), 3)
        for route in routes:
            for path in ("/episodes/ep11-2", "/episodes/ep11-2/confirm", "/episodes/ep11-2/publish"):
                if re.fullmatch(route, path):
                    break
            else:
                self.fail(f"no address of a part's matches the Episodes route {route}")
        self.assertEqual(plan.link_id("13", "x", "episode", {}), f"e13{plan.ACCOUNTS['x']['code']}e")

    def test_a_quote_is_found_the_way_the_cutter_finds_a_chapter(self):
        """One matcher for a chapter's first words and a part's: on one speaker's own words, so the other
        person's "mm" in the middle does not break it; said twice, it is the one nearest the second named."""
        eplib = self.eplib
        words = [
            {"w": w, "t0": float(i), "t1": i + 0.5, "spk": spk}
            for i, (spk, w) in enumerate(
                [
                    ("a", "One"),
                    ("a", "thing,"),
                    ("b", "mm"),
                    ("a", "I"),
                    ("a", "did"),
                    ("b", "one"),
                    ("b", "thing"),
                    ("a", "more"),
                ]
            )
        ]
        self.assertEqual(eplib.find_quote(words, ["a", "b"], "one thing I did", None, "x"), (0, 4))
        self.assertEqual(eplib.find_quote(words, ["a", "b"], "one thing", 5.0, "x"), (5, 6))
        with self.assertRaisesRegex(
            SystemExit, "x: 'one thing' is said 2 times, at 00:00:00.000, 00:00:05.000; quote more"
        ):
            eplib.find_quote(words, ["a", "b"], "one thing", None, "x", more="quote more")
        self.assertEqual(eplib.find_phrase(words, "i did"), (3, 4))
        self.assertEqual(eplib.tok("Thing,"), "thing")


class FakeBoto:
    """boto3 as tools/stage.py names it when an upload fails."""

    class exceptions:
        class S3UploadFailedError(Exception):
            pass


class GateS3(FakeS3):
    """FakeS3 with what a staging and a number need besides: a HEAD, an upload from a file, and the listing
    of the episodes' folders. `sent` is every key an upload wrote, in order, so a test can say what a
    staging did not send."""

    def __init__(self):
        self.sent = []

    @staticmethod
    def _key(bucket, key):
        return ("media-test/" if bucket == "media-test" else "") + key

    def head_object(self, Bucket, Key):
        o = FakeR2.state["objects"].get(self._key(Bucket, Key))
        if not o:
            raise self.exceptions.ClientError(404)
        return {"ContentLength": len(o["body"]), "Metadata": dict(o["meta"])}

    def upload_file(self, path, bucket, key, ExtraArgs=None, Callback=None):
        extra = ExtraArgs or {}
        FakeR2.state["objects"][self._key(bucket, key)] = {
            "body": pathlib.Path(path).read_bytes(),
            "type": extra.get("ContentType"),
            "meta": dict(extra.get("Metadata") or {}),
            "cache": extra.get("CacheControl"),
        }
        self.sent.append(self._key(bucket, key))

    def get_paginator(self, name):
        objects = FakeR2.state["objects"]

        class Pages:
            def paginate(self, Bucket, Prefix, Delimiter):
                found = {
                    Prefix + k[len(Prefix) :].split(Delimiter)[0] + Delimiter
                    for k in objects
                    if k.startswith(Prefix) and Delimiter in k[len(Prefix) :]
                }
                return [{"CommonPrefixes": [{"Prefix": f} for f in sorted(found)]}]

        return Pages()


class SplitGatesTest(unittest.TestCase):
    """The three gates between an approved part of a recording and the public (AGE-168): `approve` and
    `stage` on the workstation and the arrival on the engine, run as the hosts run them. Each test has an
    archive, a ledger and a folder of episodes of its own. The recording is SplitTest's made-up one, split
    by tools/split.py; its rounds go up with `stage --review`, its guest signs on the engine's own pages
    (review.py, parts.py), and `office.py approve` and `stage.py` run in this process against the fake
    archive. Only the render is stood in for (`render`): a few small files and the release.json a gate or
    the engine reads."""

    guest_of = ReviewsTest.guest
    guest = SplitPageTest.guest
    answers = SplitPageTest.answers
    AT = "now something else entirely"  # where the made-up recording is divided in two

    @classmethod
    def setUpClass(cls):
        kept = dict(FakeR2.state["objects"])  # the other classes' archive, put back as it was afterwards

        def back():
            FakeR2.state["objects"].clear()
            FakeR2.state["objects"].update(kept)

        cls.addClassCleanup(back)
        SplitPageTest.setUpClass.__func__(cls)
        # tools/split.py under the name stage.py and office.py import it by, which they do as they need it
        tools = pathlib.Path(__file__).resolve().parent.parent / "tools"
        spec = importlib.util.spec_from_file_location("split", tools / "split.py")
        cls.split = importlib.util.module_from_spec(spec)
        sys.modules["split"] = cls.split
        cls.addClassCleanup(sys.modules.pop, "split", None)
        spec.loader.exec_module(cls.split)
        cls.made = SplitTest("test_what_split_refuses")  # for its made-up recording
        cls.made.eplib, cls.made.split = sys.modules["eplib"], cls.split

    def setUp(self):
        FakeR2.state["objects"].clear()
        self.work = pathlib.Path(tempfile.mkdtemp(dir=self.root))
        c = ledger.connect(self.work / "ledger.sqlite")
        self.addCleanup(c.close)
        self.conn = c
        self.arrive.switch(c, True, "tester")
        self.rel.add(c, RELEASE_TEXT, "tester")
        self.rel.add(c, RELEASE_TEXT + "\nAn episode may go out in more than one part.\n", "tester", in_parts=True)
        self.s3 = s3 = GateS3()

        def connect(boto3, slug="<slug>", media=True):
            return s3, {"archive": "archive-test", **({"media": "media-test"} if media else {})}

        def folder(slug):
            if not (self.work / slug).exists():
                raise SystemExit(f"error: no episode at {slug}")
            return self.work / slug

        class Run:  # the render `approve` starts, and the release after it
            run = staticmethod(subprocess.run)

            @staticmethod
            def call(cmd):
                self.render(str(cmd[2] if str(cmd[1]) == "run" else cmd[1]))
                return 0

        for mod, name, value in (
            (self.office, "EPISODES", self.work),
            (self.office, "BOARD", self.work / "claims.json"),
            (self.office, "ep_dir", folder),
            (self.stage, "ep_dir", folder),
            (self.office, "boto", lambda script=None: FakeBoto),
            (self.stage, "boto", lambda script=None: FakeBoto),
            (self.office, "connect", connect),
            (self.stage, "connect", connect),
            (self.office, "subprocess", Run),
        ):
            patch = unittest.mock.patch.object(mod, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        # one episode went out before any of this, so the next number is 11
        old = {"episode": {"number": "10", "release": "2026-12-22"}}
        self.stage.put_json(s3, "archive-test", "episodes/ep10/out/release.json", old)

    # ── the made-up recording, its rounds and its people ──
    def day(self, n=0):
        """A release date well ahead of today, `n` days after the first."""
        return (dt.date.today() + dt.timedelta(days=30 + n)).isoformat()

    def said(self, n=0):
        return self.split.day(self.day(n))

    def cfg(self, slug):
        return json.loads((self.work / slug / "episode.json").read_text())

    def recording(self, slug, g=None, reviewed=True):
        """The made-up recording as episode `slug`, with `g` its guest or nobody (the hosts' own). With
        `reviewed`, the files round 1 leaves on the workstation are there; `round` sends it."""
        d = self.made.recording(
            self.work, reviewed=reviewed and g is not None, slug=slug, guests=(g["id"],) if g else ()
        )
        cfg = json.loads((d / "episode.json").read_text())
        cfg["notes"]["guests"] = [{"name": g["name"]}] if g else []
        cfg.pop("seymour", None)
        (d / "episode.json").write_text(json.dumps(cfg, indent=2))
        return d

    def render(self, slug):
        """What the render and tools/release.py leave in out/, as far as a gate or the engine reads it: a
        few small deliverables that change with the edit and the number, and release.json with the number,
        the date, the approval less its file hashes, and for a part which part of what it is."""
        d = self.work / slug
        cfg = self.cfg(slug)
        out = d / "out"
        out.mkdir(exist_ok=True)
        edit = hashlib.sha256((d / "edl.json").read_bytes()).hexdigest()
        number = str(cfg.get("number") or "")
        for name in ("episode.mp4", "episode.mp3", "captions.srt", "thumbnail.png"):
            (out / name).write_bytes(f"{name} of {slug}, episode {number}, from the edit {edit}".encode())
        made = ("release.json", "review.json", "staged.json")
        files = {p.relative_to(out).as_posix(): p for p in sorted(out.rglob("*")) if p.is_file() and p.name not in made}
        release = cfg.get("release") or self.day()
        r = json.loads(json.dumps(self.release))
        r["slug"] = slug
        r["episode"].update(
            number=number,
            title=cfg["title"],
            slug=slug,
            guid=f"g-{slug}",
            date=release,
            release=release,
            url=f"https://agentsee.work/podcast/{slug}/",
            media_url=f"https://media.agentsee.work/podcast/{slug}/",
            summary=f"What {slug} is about.",
            duration=600.0,
        )
        r["episode"].pop("approved", None)
        if cfg.get("approved"):
            r["episode"]["approved"] = {k: v for k, v in cfg["approved"].items() if k != "files"}
        r["files"] = {
            n: {
                "bytes": p.stat().st_size,
                "type": "application/octet-stream",
                "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
            }
            for n, p in files.items()
        }
        r["clips"] = []
        r["plan"] = [{"asset": "episode", "day": 0, "date": release}]
        if cfg.get("split"):
            r["split"] = {k: cfg["split"][k] for k in ("of", "part", "parts")}
        (out / "release.json").write_text(json.dumps(r))

    def tool(self, which, *args):
        """One of the workstation's commands as a host runs it, in this process: what it printed, and the
        error it stopped with (None when it ran to its end)."""
        mod = {"office": self.office, "stage": self.stage}[which]
        buf = io.TextIOWrapper(io.BytesIO(), encoding="utf-8", write_through=True)
        stop = None
        with unittest.mock.patch.object(sys, "argv", [which, *args]), contextlib.redirect_stdout(buf):
            try:
                mod.main()
            except SystemExit as e:
                stop = str(e.code)
        return buf.buffer.getvalue().decode(), stop

    def approve(self, slug, release=None, *more):
        return self.tool(
            "office", "approve", slug, "--by", "Tester", *(["--release", release] if release else []), *more
        )

    def stage_it(self, slug, *more):
        """`stage`, the public files put from here so the arrival has nothing to wait for. A staging is
        known by the second it was made in, so one of an episode staged a moment ago waits for the next."""
        was = self.work / slug / "out" / "staged.json"
        while was.exists() and json.loads(was.read_text())["at"] == dt.datetime.now().isoformat(timespec="seconds"):
            time.sleep(0.05)
        return self.tool("stage", slug, "--media", *more)

    def round(self, slug):
        """The render as it stands, up for review, and the engine's look for rounds."""
        self.render(slug)
        out, stop = self.tool("stage", slug, "--review")
        self.assertIsNone(stop, out)
        guests.rounds(self.conn)
        return json.loads((self.work / slug / "out" / "review.json").read_text())

    def whole(self, g, slug):
        """A recording its guest has reviewed and approved whole, round 1."""
        d = self.recording(slug, g)
        self.round(slug)
        form = {"slug": slug, "round": "1", "name": g["name"], "agree": "yes", "signature": self.png}
        self.review.approve(self.conn, g, form, "203.0.113.9", "a phone")
        return d

    def send(self, g, of):
        self.parts.send(self.conn, g, of, "james@agentsee.work")

    def sign(self, g, of):
        """The guest's one signature for every part that waits, and both hosts' approval of the rounds."""
        c = self.conn
        self.parts.sign(c, g, self.answers(g, of), "203.0.113.9", "a phone")
        for host in ("James", "Abrar"):
            with contextlib.suppress(self.parts.PartsError):  # a host who has approved every part already
                self.parts.approve_as_host(c, g, of, host, f"{host.lower()}@agentsee.work", "203.0.113.1", "a desk")

    def in_parts(self, slug, g=None, ats=None, reviewed=True):
        """A recording in parts, each part's round sent to its guest and approved by them and by both hosts
        (for the hosts' own, each part rendered, which is all it gets). Returns the recording's folder and
        its parts'."""
        d = self.whole(g, slug) if g and reviewed else self.recording(slug, g, reviewed=False)
        parts, _ = self.made.make(d, *(ats or [self.AT]))
        for p in parts:
            if g:
                self.round(p.name)
            else:
                self.render(p.name)
        if g:
            self.send(g, slug)
            self.sign(g, slug)
        return d, parts

    def look(self):
        """The engine's pass over the archive: each episode it had to think about, as (state, why)."""
        found = self.arrive.look(
            self.conn, self.client, "tester", lambda link, value: None, self.menv, log=lambda s: None
        )
        return {x["slug"]: (x["state"], x["why"]) for x in found["results"]}

    def numbers(self):
        """The episodes in the engine's ledger, with their numbers."""
        return {e["slug"]: str(e["number"]) for e in self.conn.execute("SELECT slug, number FROM episode")}

    def staged_again(self, slug, at, **changed):
        """A staged record put into the archive as another staging would leave it, with the episode's
        `changed` fields (its date, its number) as given: what reaches the engine when a date moves."""
        key = f"episodes/{slug}/out/"
        r = json.loads(FakeR2.state["objects"][key + "release.json"]["body"])
        r["episode"].update(changed)
        r["episode"]["approved"].update({k: v for k, v in changed.items() if k in ("release", "number")})
        raw = json.dumps(r).encode()
        s = json.loads(FakeR2.state["objects"][key + "staged.json"]["body"])
        s["at"] = at
        s["archive"][key + "release.json"] = {"sha256": hashlib.sha256(raw).hexdigest(), "state": "put"}
        self.client.put_bytes(key + "release.json", raw, "application/json")
        self.client.put_bytes(key + "staged.json", json.dumps(s).encode(), "application/json")

    # ── two parts, start to finish ──
    def test_two_parts_are_approved_one_by_one_staged_and_brought_in(self):
        """A recording its guest approved whole, in two parts they signed once: the recording itself is
        refused at `approve` and says when each part would go out, a week apart, recording nothing; a part
        is not approved before the part ahead of it, nor without a date; a dry run writes nothing; each
        part's approval carries the proof as it stands and the approval of the whole recording it stands
        on; the numbers are the next two; and both are staged and come in."""
        c = self.conn
        g = self.guest("Grace Hopper")
        d, (one, two) = self.in_parts("long", g)
        before = {p.name: (p / "episode.json").read_text() for p in (d, one, two)}

        def untouched():
            return {p.name: (p / "episode.json").read_text() for p in (d, one, two)} == before

        # the recording itself: never approved, and the proposal is said
        out, stop = self.approve("long", self.day())
        self.assertIn("long is in 2 parts (long-1, long-2) and is never approved itself", stop)
        self.assertIn(f"part 1  long-1  {self.said()}, as given", out)
        self.assertIn(f"part 2  long-2  {self.said(7)}, proposed: the week after part 1", out)
        self.assertIn(
            f"Nothing is recorded for it until `./tools/episode.py approve long-2 --release {self.day(7)}`", out
        )
        out, stop = self.approve("long")
        self.assertIn("never approved itself", stop)
        self.assertIn("part 1  long-1  no date yet", out)
        self.assertTrue(untouched(), "asking the recording records nothing")

        # a part: the part ahead first, and a date from the hosts
        out, stop = self.approve("long-2", self.day(7))
        self.assertEqual(stop, "error: the order of the parts does not clear long-2: nothing written")
        self.assertIn("gate: part 1 (long-1) is not approved yet, and a part is never released before the part", out)
        out, stop = self.approve("long-1")
        self.assertIn("a part takes its release date from the hosts: --release YYYY-MM-DD", stop)
        out, stop = self.approve("long-1", "next Tuesday")
        self.assertIn("'next Tuesday' is not a date", out)
        self.assertIsNotNone(stop)
        out, stop = self.approve("long-1", self.day(), "--dry-run")
        self.assertIsNone(stop, out)
        self.assertIn("part 1 of 2 of long: an unbroken slice of round 1 of long", out)
        self.assertIn(f"part 1  long-1  {self.said()}, as given", out)
        self.assertIn(f"part 2  long-2  {self.said(7)}, proposed: the week after part 1", out)
        self.assertIn("episode 11, minted (taken: 10)", out)
        self.assertIn("dry run: nothing written, nothing rendered", out)
        self.assertTrue(untouched(), "a dry run writes nothing")

        out, stop = self.approve("long-1", self.day())
        self.assertIsNone(stop, out)
        self.assertIn(f"approved by Tester, release {self.day()}, episode 11", out)
        self.assertIn("with the approval of Grace Hopper", out)
        ok = self.cfg("long-1")["approved"]
        self.assertEqual((ok["number"], ok["release"], ok["review"]), ("11", self.day(), 1))
        self.assertEqual(
            {k: v for k, v in ok["split"].items() if k != "checked"},
            {"of": "long", "part": 1, "parts": 2, "round": 1, "verdict": "slice"},
        )
        whole = FakeR2.state["objects"][f"guests/{g['id']}/episodes/long/approval.json"]["body"]
        self.assertEqual(
            ok["guests"][0]["cites"],
            {
                "slug": "long",
                "round": 1,
                "approval": f"guests/{g['id']}/episodes/long/approval.json",
                "sha256": hashlib.sha256(whole).hexdigest(),
            },
        )
        self.assertEqual(ok["guests"][0]["approval"], f"guests/{g['id']}/episodes/long-1/approval.json")
        self.assertNotIn("approved", self.cfg("long-2"), "one `approve` is one part")
        self.assertNotIn("approved", self.cfg("long"))

        # the part behind: never before the part ahead; the same day is not before
        out, stop = self.approve("long-2", self.day(-1))
        self.assertEqual(stop, "error: the order of the parts does not clear long-2: nothing written")
        self.assertIn(f"gate: part 1 (long-1) goes out on {self.day()}, after {self.day(-1)}", out)
        self.assertIn("a part is never released before the part ahead of it", out)
        self.assertNotIn("approved", self.cfg("long-2"))
        out, stop = self.approve("long-2", self.day(), "--dry-run")
        self.assertIsNone(stop, out)
        out, stop = self.approve("long-2", self.day(7), "--number", "5")
        self.assertEqual(stop, "error: the order of the parts does not clear long-2: nothing written")
        self.assertIn("gate: part 1 (long-1) is episode 11 and part 2 would be episode 5: numbers follow the", out)
        self.assertNotIn("approved", self.cfg("long-2"))
        out, stop = self.approve("long-2", self.day(7))
        self.assertIsNone(stop, out)
        self.assertIn(f"part 1  long-1  {self.said()}, approved as episode 11", out)
        self.assertEqual(self.cfg("long-2")["approved"]["number"], "12")
        out, stop = self.approve("long")
        self.assertIn(f"part 2  long-2  {self.said(7)}, approved as episode 12", out)

        # staged, and in
        for slug in ("long-1", "long-2"):
            out, stop = self.stage_it(slug)
            self.assertIsNone(stop, out)
        self.assertEqual(self.look(), {"long-1": ("in", None), "long-2": ("in", None)})
        self.assertEqual(self.numbers(), {"long-1": "11", "long-2": "12"})
        rows = c.execute("SELECT slug, release FROM episode ORDER BY slug").fetchall()
        self.assertEqual([(r["slug"], r["release"]) for r in rows], [("long-1", self.day()), ("long-2", self.day(7))])

        # a date that moves before anything is out: approved again, with no second signature
        signed = c.execute("SELECT COUNT(*) FROM approval").fetchone()[0]
        out, stop = self.approve("long-2", self.day(14))
        self.assertIsNone(stop, out)
        self.assertIn("episode 12", out)
        out, stop = self.approve("long-2")
        self.assertIsNone(stop, out)
        self.assertEqual(self.cfg("long-2")["approved"]["release"], self.day(14), "approved again, it keeps its date")
        self.assertIsNone(self.stage_it("long-2")[1])
        self.assertEqual(self.look()["long-2"], ("in", None))
        row = c.execute("SELECT number, release FROM episode WHERE slug='long-2'").fetchone()
        self.assertEqual((str(row["number"]), row["release"]), ("12", self.day(14)))
        self.assertEqual(c.execute("SELECT COUNT(*) FROM approval").fetchone()[0], signed)

    def test_the_recording_that_has_parts_is_refused_at_approve_stage_and_review(self):
        """Once it is in parts, the recording is the record of what was reviewed: approving it, staging it
        and sending it for review again are each refused with the parts named, with and without a dry run,
        before the archive is asked anything; and what was there before is still there to be read."""
        c = self.conn
        g = self.guest("Grace Hopper")
        d, _ = self.in_parts("long", g)
        held = dict(FakeR2.state["objects"])
        files = {p: p.read_bytes() for p in d.rglob("*") if p.is_file()}
        sent = len(self.s3.sent)
        with unittest.mock.patch.object(self.stage, "connect", side_effect=AssertionError("the archive was asked")):
            with unittest.mock.patch.object(
                self.office, "connect", side_effect=AssertionError("the archive was asked")
            ):
                for args in (["--release", self.day()], ["--release", self.day(), "--dry-run"], ["--despite-guests"]):
                    out, stop = self.tool("office", "approve", "long", *args)
                    self.assertIn("long is in 2 parts (long-1, long-2) and is never approved itself", stop)
                for args in ([], ["--dry-run"], ["--media"], ["--no-source"]):
                    out, stop = self.tool("stage", "long", *args)
                    self.assertIn("long is in 2 parts (long-1, long-2) and is never staged itself", stop)
                    self.assertIn("`./tools/episode.py stage long-1` and so on stage the parts", stop)
                for args in (["--review"], ["--review", "--dry-run"]):
                    out, stop = self.tool("stage", "long", *args)
                    self.assertIn("long is in 2 parts (long-1, long-2) and is not sent for review again", stop)
                    self.assertIn("round 1 of it is what the parts were split from", stop)
        self.assertEqual(self.split.whole_refusal(self.work / "long-1"), [], "a part is not the recording")
        self.assertEqual(len(self.s3.sent), sent)
        self.assertEqual(FakeR2.state["objects"], held, "nothing in the archive changed")
        self.assertEqual({p: p.read_bytes() for p in d.rglob("*") if p.is_file()}, files, "nor on the workstation")
        # its round and its guest's approval are read as before
        row = self.review.current(c, g["id"], "long")
        self.assertEqual((row["slug"], row["round"]), ("long", 1))
        self.assertIsNotNone(self.review.approval(c, g["id"], row))
        found = self.stage.guests_of(self.cfg("long"), self.s3, "archive-test")[0]
        self.assertEqual(found["approval"]["review"]["slug"], "long")
        self.assertEqual(
            self.stage.unapproved([found], d, self.cfg("long"), None)[2:], [], "only the hosts are missing"
        )

    # ── the proof, again at each gate ──
    def test_a_part_changed_since_it_was_signed_is_refused_at_approve_and_at_stage(self):
        """What the guest signed is the part's review record with its proof, and each gate works the proof
        out again from the files: a part with one more cut, a part whose recording was cut again or went
        for review again, and a part with something added where no seam is allowed are each refused by
        `approve` before it writes anything and by `stage` before it sends anything, with a sentence that
        says which; put back, the part clears."""
        g = self.guest("Grace Hopper")
        d, (one, two) = self.in_parts("long", g)
        edits = {p: (p / "edl.json").read_text() for p in (d, one, two)}
        record = (d / "out" / "review.json").read_text()

        def refused_at_approve(slug, *said):
            had = (self.work / slug / "episode.json").read_text()
            out, stop = self.approve(slug, self.day(7 * (int(slug[-1]) - 1)))
            self.assertIn("the office's records do not clear this episode", stop, out)
            for line in said:
                self.assertIn(line, out)
            self.assertEqual((self.work / slug / "episode.json").read_text(), had, "nothing written")

        def refused_at_stage(slug, *said):
            sent = len(self.s3.sent)
            out, stop = self.stage_it(slug)
            self.assertEqual(stop, f"error: the split does not clear {slug}: it stays out of the archive", out)
            for line in said:
                self.assertIn(line, out)
            self.assertEqual(len(self.s3.sent), sent, "nothing sent")
            self.assertNotIn(f"episodes/{slug}/out/staged.json", FakeR2.state["objects"])
            dry, stop = self.tool("stage", slug, "--dry-run")
            self.assertIsNone(stop, "a dry run says it and goes on to the list")
            for line in said:
                self.assertIn(line, dry)

        # one more cut in the part, before it is approved
        slice_gone = "gate: long-1 was reviewed as an unchanged slice of round 1 of long and is not one now"
        self.made.remove(one, 21.5, 22.0)
        refused_at_approve(
            "long-1", slice_gone, "a removal was added", "gate: edl.json is not the one reviewed in round 1"
        )
        (one / "edl.json").write_text(edits[one])
        out, stop = self.approve("long-1", self.day())
        self.assertIsNone(stop, out)

        # and after: approved as it was, cut since
        self.made.remove(one, 21.5, 22.0)
        refused_at_stage("long-1", slice_gone)
        (one / "edl.json").write_text(edits[one])

        # the whole recording cut again since the round the parts were split from
        self.made.remove(d, 21.5, 22.0)
        again = "gate: long has been cut again since round 1, which this part was split from"
        refused_at_stage("long-1", again)
        refused_at_approve("long-2", again, "gate: long-2 was reviewed as an unchanged slice of round 1 of long")
        (d / "edl.json").write_text(edits[d])

        # the whole recording reviewed again, as it can be only from another machine
        (d / "out" / "review.json").write_text(json.dumps({**json.loads(record), "round": 2}))
        round_2 = "long went for review again as round 2 after {} was split from round 1"
        refused_at_stage("long-1", round_2.format("long-1"))
        refused_at_approve("long-2", round_2.format("long-2"))
        (d / "out" / "review.json").write_text(record)

        # something added where no seam is: after the last words of the last part
        edl = json.loads(edits[two])
        seam = {"type": "seam", "name": "seymour-close", "dur": 8.5}
        (two / "edl.json").write_text(json.dumps(dict(edl, items=[*edl["items"], seam])))
        refused_at_approve("long-2", "gate: long-2 was reviewed as an unchanged slice", "which is not a seam")
        (two / "edl.json").write_text(edits[two])

        # everything as it was signed: both clear, and what cleared is what was signed
        out, stop = self.stage_it("long-1")
        self.assertIsNone(stop, out)
        out, stop = self.approve("long-2", self.day(7))
        self.assertIsNone(stop, out)
        self.made.remove(two, 51.5, 52.0)
        refused_at_stage("long-2", "gate: long-2 was reviewed as an unchanged slice of round 1 of long")
        (two / "edl.json").write_text(edits[two])
        self.assertIsNone(self.stage_it("long-2")[1])
        self.assertEqual(self.look(), {"long-1": ("in", None), "long-2": ("in", None)})

    def test_what_the_guest_signed_is_what_is_on_the_workstation_and_what_it_cites_is_in_the_archive(self):
        """The signature is over the part's review record; an approval shown as unchanged stands on the
        guest's approval of the whole recording, cited by key and hash. A record on the workstation that
        is not the one signed, and a cited approval that is gone or is not those bytes, each refuse the
        part at `approve` and at `stage`."""
        g = self.guest("Grace Hopper")
        gid = g["id"]
        d, (one, two) = self.in_parts("long", g)
        cfg = self.cfg("long-1")
        key = f"guests/{gid}/episodes/long/approval.json"

        def why():
            found = self.stage.guests_of(cfg, self.s3, "archive-test")
            return self.stage.cited(found, one, cfg, self.s3, "archive-test")

        self.assertEqual(why(), [])
        self.assertEqual(self.stage.cited([], d, self.cfg("long"), self.s3, "archive-test"), [], "not a part")
        # the record on this machine is not the one signed
        record = (one / "out" / "review.json").read_text()
        (one / "out" / "review.json").write_text(json.dumps({**json.loads(record), "title": "Another title"}))
        self.assertIn("signed a record of round 1 of long-1 that is not the one on this machine", why()[0])
        out, stop = self.approve("long-1", self.day())
        self.assertIn("the office's records do not clear this episode", stop)
        self.assertIn("gate: Grace Hopper signed a record of round 1 of long-1 that is not the one on", out)
        (one / "out" / "review.json").write_text(record)
        # the approval it stands on: gone from the archive, then other bytes
        held = FakeR2.state["objects"].pop(key)
        self.assertIn(f"stands on their approval of round 1 of long, and {key} is not in the archive", why()[0])
        FakeR2.state["objects"][key] = {**held, "body": held["body"] + b"\n"}
        self.assertIn("in the archive is not the file their approval of the part cites", why()[0])
        out, stop = self.approve("long-1", self.day())
        self.assertIn("the office's records do not clear this episode", stop)
        FakeR2.state["objects"][key] = held
        # the whole recording's record on this machine is not the one that approval signed
        was = (d / "out" / "review.json").read_text()
        (d / "out" / "review.json").write_text(json.dumps({**json.loads(was), "title": "Another"}))
        self.assertIn("what they signed then is not the review record of long on this machine", why()[0])
        (d / "out" / "review.json").write_text(was)
        self.assertEqual(why(), [])
        # approved, then the cited approval changes before the part is staged
        out, stop = self.approve("long-1", self.day())
        self.assertIsNone(stop, out)
        FakeR2.state["objects"][key] = {**held, "body": held["body"] + b"\n"}
        out, stop = self.stage_it("long-1")
        self.assertEqual(stop, "error: the office's records do not clear this render: it stays off the media host")
        self.assertIn("in the archive is not the file their approval of the part cites", out)
        self.assertNotIn("episodes/long-1/out/staged.json", FakeR2.state["objects"])
        FakeR2.state["objects"][key] = held
        self.assertIsNone(self.stage_it("long-1")[1])

    # ── a part by itself ──
    def test_a_part_arrives_while_a_later_part_is_still_under_review(self):
        """Part 2 is cut after the guest signed, so it goes for review again and waits for them. Part 1 is
        approved, staged and brought in meanwhile; part 2 cannot be approved until its new round is
        signed, and then it is, as the part reviewed in full that it now is, with the next number."""
        c = self.conn
        g = self.guest("Grace Hopper")
        d, (one, two) = self.in_parts("long", g)
        self.made.remove(two, 51.5, 52.0)
        rev = self.round("long-2")
        self.assertEqual((rev["round"], rev["split"]["verdict"]), (2, "fresh"))
        s = self.parts.the_split(c, g["id"], "long")
        self.assertEqual(self.parts.standing(c, g["id"], s)["state"], "held", "part 2 is not yet sent to its guest")

        out, stop = self.approve("long-1", self.day())
        self.assertIsNone(stop, out)
        self.assertIsNone(self.stage_it("long-1")[1])
        self.assertEqual(self.look(), {"long-1": ("in", None)})
        self.assertEqual(self.numbers(), {"long-1": "11"})

        out, stop = self.approve("long-2", self.day(7))
        self.assertIn("the office's records do not clear this episode", stop)
        self.assertIn("gate: Grace Hopper approved round 1; the render here is round 2", out)
        self.send(g, "long")
        self.assertEqual(self.parts.standing(c, g["id"], s)["state"], "open")
        self.assertEqual(self.look(), {}, "part 1 is in, whatever part 2 waits for")
        self.sign(g, "long")
        out, stop = self.approve("long-2", self.day(7))
        self.assertIsNone(stop, out)
        ok = self.cfg("long-2")["approved"]
        self.assertEqual((ok["number"], ok["review"], ok["split"]["verdict"]), ("12", 2, "fresh"))
        self.assertNotIn("cites", ok["guests"][0], "reviewed in full: it stands on its own signature")
        self.assertIsNone(self.stage_it("long-2")[1])
        self.assertEqual(self.look(), {"long-2": ("in", None)})
        self.assertEqual(self.numbers(), {"long-1": "11", "long-2": "12"})

    def test_the_third_part_approved_weeks_later_takes_the_number_after_an_episode_in_between(self):
        """Three parts signed once. The first two are approved a week apart; an episode that has nothing
        to do with them is approved next; the third part is approved after that, with no second signature
        and its proof read again. The numbers are 11, 12, 13 and 14 in that order, the third part is
        refused a date that would put it out before the episode numbered ahead of it, and all four come
        in."""
        c = self.conn
        g = self.guest("Grace Hopper")
        d, (one, two, three) = self.in_parts("long", g, ats=[self.AT, "last question where to start"])
        out, stop = self.approve("long", self.day())
        self.assertIn("long is in 3 parts (long-1, long-2, long-3)", stop)
        self.assertIn(f"part 2  long-2  {self.said(7)}, proposed: the week after part 1", out)
        self.assertIn(f"part 3  long-3  {self.said(14)}, proposed: the week after part 2", out)
        for slug, days in (("long-1", 0), ("long-2", 7)):
            out, stop = self.approve(slug, self.day(days))
            self.assertIsNone(stop, out)
        out, stop = self.approve("long")
        self.assertIn(f"part 3  long-3  {self.said(14)}, proposed: the week after part 2", out)

        self.recording("other")  # the hosts' own, and whole
        self.render("other")
        out, stop = self.approve("other", self.day(16))
        self.assertIsNone(stop, out)
        self.assertIn("episode 13, minted (taken: 10, 11, 12)", out)
        self.assertNotIn("split", self.cfg("other")["approved"])

        signed = c.execute("SELECT COUNT(*) FROM approval").fetchone()[0]
        out, stop = self.approve("long-3", self.day(14))
        self.assertEqual(stop, "error: the order of the parts does not clear long-3: nothing written")
        self.assertIn(f"gate: episode 13 (other) goes out on {self.day(16)}, after {self.day(14)}, and this", out)
        self.assertIn("part would be episode 14: numbers follow the order of release", out)
        self.assertNotIn("approved", self.cfg("long-3"))
        out, stop = self.approve("long-3", self.day(28))
        self.assertIsNone(stop, out)
        self.assertIn("part 3 of 3 of long: an unbroken slice of round 1 of long", out)
        self.assertIn("episode 14, minted (taken: 10, 11, 12, 13)", out)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM approval").fetchone()[0], signed, "no second signature")
        self.assertEqual(
            [self.cfg(s)["approved"]["number"] for s in ("long-1", "long-2", "other", "long-3")],
            ["11", "12", "13", "14"],
        )
        # a host who names the number has said where it goes, and a number in use is still refused
        out, stop = self.approve("long-3", self.day(14), "--number", "13", "--dry-run")
        self.assertIn("episode 13 is other; this is long-3", stop)

        for slug in ("long-1", "long-2", "other", "long-3"):
            out, stop = self.stage_it(slug)
            self.assertIsNone(stop, out)
        self.assertEqual(
            {k: v[0] for k, v in self.look().items()}, dict.fromkeys(("long-1", "long-2", "long-3", "other"), "in")
        )
        self.assertEqual(self.numbers(), {"long-1": "11", "long-2": "12", "other": "13", "long-3": "14"})

    def test_a_part_is_refused_a_release_date_before_the_part_ahead_of_it(self):
        """At `approve`, whichever of the two parts moves; at `stage`, when a date was changed by hand
        after the approval; and at the arrival, when what is staged is out of order with what the ledger
        holds or with what comes in beside it. A part staged before the part ahead of it waits for that
        one, and comes in with it."""
        d, (one, two) = self.in_parts("solo")
        for slug, days in (("solo-1", 0), ("solo-2", 7)):
            out, stop = self.approve(slug, self.day(days))
            self.assertIsNone(stop, out)
        # approve: the part ahead moved past the part behind, and the part behind moved before it
        out, stop = self.approve("solo-1", self.day(8))
        self.assertEqual(stop, "error: the order of the parts does not clear solo-1: nothing written")
        self.assertIn(f"gate: part 2 (solo-2) goes out on {self.day(7)}, before {self.day(8)}, the date of part 1", out)
        out, stop = self.approve("solo-2", self.day(-1))
        self.assertIn(f"gate: part 1 (solo-1) goes out on {self.day()}, after {self.day(-1)}", out)
        self.assertEqual(self.cfg("solo-1")["approved"]["release"], self.day())
        self.assertEqual(self.cfg("solo-2")["approved"]["release"], self.day(7))
        self.assertEqual(self.split.sequence(two, release=self.day()), [], "the same day is not before")
        self.assertEqual(self.split.sequence(d, release=self.day()), [], "not a part")

        # the part behind, staged first: it waits for the part ahead, and a host may bring it in
        self.assertIsNone(self.stage_it("solo-2")[1])
        state, why = self.look()["solo-2"]
        self.assertEqual(state, "waiting")
        self.assertIn("part 1 of solo is not in yet, and a part does not come in before the part ahead of it", why)
        self.assertEqual(self.numbers(), {})
        self.assertIsNone(self.stage_it("solo-1")[1])
        self.assertEqual(self.look(), {"solo-1": ("in", None), "solo-2": ("in", None)})

        # stage: a date changed by hand after the approval
        cfg = self.cfg("solo-1")
        cfg["approved"]["release"] = cfg["release"] = self.day(9)
        (one / "episode.json").write_text(json.dumps(cfg))
        self.render("solo-1")
        out, stop = self.stage_it("solo-1")
        self.assertEqual(stop, "error: the split does not clear solo-1: it stays out of the archive")
        self.assertIn(f"gate: part 2 (solo-2) goes out on {self.day(7)}, before {self.day(9)}", out)

        # the arrival: part 1 staged for a day after part 2's, which the ledger holds
        self.staged_again("solo-1", "2027-02-01T10:00:00", release=self.day(9), date=self.day(9))
        state, why = self.look()["solo-1"]
        self.assertEqual(state, "refused")
        self.assertIn(f"it is part 1 of solo and is for {self.day(9)}, and part 2 (solo-2) is for {self.day(7)}", why)
        self.assertIn("a part is never released before the part ahead of it", why)
        row = self.conn.execute("SELECT release FROM episode WHERE slug='solo-1'").fetchone()
        self.assertEqual(row["release"], self.day(), "the ledger keeps what it had")
        # both moved in one pass, in order: both come in
        self.staged_again("solo-2", "2027-02-01T10:05:00", release=self.day(16), date=self.day(16))
        self.assertEqual(self.look(), {"solo-1": ("in", None), "solo-2": ("in", None)})
        # both in one pass and out of order with each other: neither
        self.staged_again("solo-1", "2027-02-02T10:00:00", release=self.day(30), date=self.day(30))
        self.staged_again("solo-2", "2027-02-02T10:05:00", release=self.day(23), date=self.day(23))
        found = self.look()
        self.assertEqual((found["solo-1"][0], found["solo-2"][0]), ("refused", "refused"))
        # numbers follow the order the parts go out in
        self.staged_again("solo-1", "2027-02-03T10:00:00", release=self.day(9), date=self.day(9))
        self.staged_again("solo-2", "2027-02-03T10:05:00", release=self.day(16), date=self.day(16), number="9")
        found = self.look()
        self.assertEqual(found["solo-1"][0], "refused")
        self.assertIn("it is part 2 of solo as episode 9, and part 1 (solo-1) is episode 11", found["solo-2"][1])

    # ── the recording, once ──
    def test_the_recording_is_planned_and_sent_once_for_all_its_parts(self):
        """Every part names the same objects for the recording, under the recording's own slug; the first
        part staged sends them and leaves a record beside the recording; the next finds the record, asks
        the archive whether each is there, and sends none; every staged record says where the recording
        is. An object gone from the archive, or a track that is not the size recorded, and it goes up
        again."""
        d, (one, two) = self.in_parts("solo")
        tracks = ["sources/solo/tracks/ann.wav", "sources/solo/tracks/bo.wav"]

        def source(part):
            items = self.stage.plan(part, self.cfg(part.name), lambda msg: None)
            return sorted(key for _, key, _, _ in items if key.startswith("sources/"))

        self.assertEqual((source(one), source(two)), (tracks, tracks), "one recording, whichever part names it")
        for slug, days in (("solo-1", 0), ("solo-2", 7)):
            out, stop = self.approve(slug, self.day(days))
            self.assertIsNone(stop, out)
        out, stop = self.tool("stage", "solo-2", "--dry-run")
        self.assertIn("the recording (2 object(s), 0.00 GB) goes to sources/solo/, once for every part of solo", out)

        out, stop = self.stage_it("solo-1")
        self.assertIsNone(stop, out)
        self.assertEqual(sorted(k for k in self.s3.sent if k.startswith("sources/")), tracks)
        kept = json.loads((d / "archived.json").read_text())
        self.assertEqual(
            (kept["slug"], kept["source"]["by"], sorted(kept["source"]["files"])), ("solo", "solo-1", tracks)
        )
        self.assertEqual(kept["source"]["files"][tracks[0]]["bytes"], 100)
        first = json.loads((one / "out" / "staged.json").read_text())
        shas = {key: hashlib.sha256((d / "source" / key.rsplit("/", 1)[1]).read_bytes()).hexdigest() for key in tracks}
        self.assertEqual(first["source"], {"of": "solo", "by": "solo-1", "at": first["at"], "files": shas})

        sent = len(self.s3.sent)
        out, stop = self.stage_it("solo-2")
        self.assertIsNone(stop, out)
        self.assertIn("is in the archive already, under sources/solo/: sent with solo-1 on", out)
        self.assertIn("and not sent again", out)
        self.assertEqual([k for k in self.s3.sent[sent:] if k.startswith("sources/")], [], "not sent again")
        second = json.loads((two / "out" / "staged.json").read_text())
        self.assertEqual(second["source"], first["source"], "and the part says where it is")
        self.assertEqual(sorted(k for k in FakeR2.state["objects"] if k.startswith("sources/")), tracks)
        self.assertEqual(source(two), tracks, "the plan still names it; it is the staging that leaves it out")

        # an object the archive no longer holds as recorded: the recording goes up again
        del FakeR2.state["objects"][tracks[0]]
        sent = len(self.s3.sent)
        out, stop = self.stage_it("solo-2")
        self.assertIsNone(stop, out)
        self.assertIn(f"the archive does not hold {tracks[0]} as archived.json records it", out)
        self.assertEqual([k for k in self.s3.sent[sent:] if k.startswith("sources/")], [tracks[0]])
        # a track that is not the size recorded: the record is not believed
        (d / "source" / "bo.wav").write_bytes(b"\0" * 121)
        cfg = self.cfg("solo-2")
        self.assertIsNone(self.stage.source_kept(two, cfg, self.stage.source_items(two, cfg, lambda msg: None)[0]))

    # ── nobody to carry an approval from ──
    def test_the_hosts_own_recording_goes_out_in_parts_with_no_guest(self):
        """A recording with no guest, split: there is no review and no signature, the proof says so
        ("unreviewed") and stands in nobody's way; each part is approved with its date and its number,
        the recording itself is refused, and the parts are staged and come in."""
        d, (one, two) = self.in_parts("solo")
        self.assertEqual(self.split.proof(one)["verdict"], "unreviewed")
        out, stop = self.approve("solo", self.day())
        self.assertIn("solo is in 2 parts (solo-1, solo-2) and is never approved itself", stop)
        self.assertIn(f"part 2  solo-2  {self.said(7)}, proposed: the week after part 1", out)
        out, stop = self.approve("solo-1", self.day())
        self.assertIsNone(stop, out)
        self.assertIn("part 1 of 2 of solo: ", out)
        self.assertNotIn("gate:", out)
        out, stop = self.approve("solo-2", self.day(7))
        self.assertIsNone(stop, out)
        for k, slug in ((1, "solo-1"), (2, "solo-2")):
            ok = self.cfg(slug)["approved"]
            self.assertEqual((ok["number"], ok["guests"], ok["review"]), (str(10 + k), [], None))
            self.assertEqual(
                {x: v for x, v in ok["split"].items() if x != "checked"},
                {"of": "solo", "part": k, "parts": 2, "round": None, "verdict": "unreviewed"},
            )
            self.assertNotIn("waived", ok)
            out, stop = self.stage_it(slug)
            self.assertIsNone(stop, out)
            self.assertNotIn("gate:", out)
        self.assertEqual(self.look(), {"solo-1": ("in", None), "solo-2": ("in", None)})
        self.assertEqual(self.numbers(), {"solo-1": "11", "solo-2": "12"})
        held = self.conn.execute("SELECT release_json FROM episode WHERE slug='solo-2'").fetchone()[0]
        self.assertEqual(json.loads(held)["split"], {"of": "solo", "part": 2, "parts": 2})
        # the recording itself, staged whole before it was split and still in the archive: not beside its parts
        whole = json.loads(held)
        del whole["split"]
        whole["slug"] = whole["episode"]["slug"] = "solo"
        whole["episode"].update(number="13", guid="g-solo", release=self.day(21), date=self.day(21))
        raw = json.dumps(whole).encode()
        listed = {"episodes/solo/out/release.json": {"sha256": hashlib.sha256(raw).hexdigest(), "state": "put"}}
        record = {"slug": "solo", "at": "2026-12-20T10:00:00", "approved": {}, "media": {}, "archive": listed}
        self.client.put_bytes("episodes/solo/out/release.json", raw, "application/json")
        self.client.put_bytes("episodes/solo/out/staged.json", json.dumps(record).encode(), "application/json")
        state, why = self.look()["solo"]
        self.assertEqual(state, "refused")
        self.assertIn("solo is in parts here (solo-1, solo-2), and a recording does not go out whole beside its", why)
        self.assertEqual(self.numbers(), {"solo-1": "11", "solo-2": "12"})
        # a part cut since it was approved: its deliverables are not the ones approved, as for any episode
        self.made.remove(two, 51.5, 52.0)
        self.render("solo-2")
        out, stop = self.stage_it("solo-2")
        self.assertEqual(stop, "error: the deliverables are not the ones approved: re-run release and approve again")

    def test_a_recording_split_before_any_review_is_reviewed_in_full_and_carries_nothing(self):
        """A guest's recording split before it ever went for review: each part goes for review as itself,
        the guest is shown every part in full and signs once, and each approval cites no approval of the
        whole recording, because there is none. The gates and the arrival ask for none."""
        c = self.conn
        g = self.guest("Grace Hopper")
        gid = g["id"]
        d, (one, two) = self.in_parts("early", g, reviewed=False)
        self.assertFalse((d / "out").exists(), "the recording never went for review")
        self.assertIsNone(self.review.current(c, gid, "early"))
        for k, slug in ((1, "early-1"), (2, "early-2")):
            rev = json.loads((self.work / slug / "out" / "review.json").read_text())
            self.assertEqual(
                (rev["split"]["verdict"], rev["split"]["carries"], rev["split"]["round"]), ("unreviewed", False, None)
            )
            a = json.loads(FakeR2.state["objects"][f"guests/{gid}/episodes/{slug}/approval.json"]["body"])
            self.assertEqual((a["split"]["shown"], a["split"]["verdict"]), ("in full", "unreviewed"))
            self.assertEqual(a["split"]["parent"]["approval"], None)
            out, stop = self.approve(slug, self.day(7 * (k - 1)))
            self.assertIsNone(stop, out)
            self.assertNotIn("gate:", out)
            ok = self.cfg(slug)["approved"]
            self.assertEqual((ok["number"], ok["review"], ok["split"]["verdict"]), (str(10 + k), 1, "unreviewed"))
            self.assertNotIn("cites", ok["guests"][0])
            self.assertNotIn("waived", ok)
            out, stop = self.stage_it(slug)
            self.assertIsNone(stop, out)
        self.assertEqual(self.look(), {"early-1": ("in", None), "early-2": ("in", None)})
        self.assertEqual(self.numbers(), {"early-1": "11", "early-2": "12"})
        out, stop = self.approve("early", self.day())
        self.assertIn("early is in 2 parts (early-1, early-2) and is never approved itself", stop)
        out, stop = self.tool("stage", "early", "--review")
        self.assertIn("early is in 2 parts (early-1, early-2) and is not sent for review again: it is what", stop)
        # a part cut after it was signed is refused like any episode whose edit is not the one reviewed
        self.made.remove(two, 51.5, 52.0)
        out, stop = self.approve("early-2", self.day(7))
        self.assertIn("gate: edl.json is not the one reviewed in round 1", out)
        self.assertIn("the office's records do not clear this episode", stop)

    # ── what the engine will not bring in ──
    def test_a_part_that_cites_what_the_engine_does_not_hold_does_not_arrive(self):
        """The arrival holds a part's approval to the ledger: the approval of the whole recording it
        stands on is one this engine took, of the round cited, and its copy in the archive is the one
        cited. Each failure is a refusal with its reason, looked at again every pass, and the part comes
        in once the records agree. A staged record that does not say it is the part its guest signed is
        refused too."""
        c = self.conn
        g = self.guest("Grace Hopper")
        gid = g["id"]
        d, (one, two) = self.in_parts("long", g)
        for slug, days in (("long-1", 0), ("long-2", 7)):
            self.assertIsNone(self.approve(slug, self.day(days))[1])
        self.assertIsNone(self.stage_it("long-1")[1])
        key = f"guests/{gid}/episodes/long/approval.json"
        held = FakeR2.state["objects"][key]

        # the copy in the archive is not the one cited, then is not there
        FakeR2.state["objects"][key] = {**held, "body": held["body"] + b"\n"}
        state, why = self.look()["long-1"]
        self.assertEqual(state, "refused")
        self.assertIn(
            "Grace Hopper's approval of long in the archive is not the one their approval of long-1 cites", why
        )
        del FakeR2.state["objects"][key]
        state, why = self.look()["long-1"]
        self.assertEqual(state, "refused")
        self.assertIn("approval of long, which their approval of long-1 stands on, is not in the archive", why)
        FakeR2.state["objects"][key] = held

        # the ledger holds no such approval: another engine's, or a ledger restored from before it
        row = dict(c.execute("SELECT * FROM approval WHERE guest=? AND slug='long'", (gid,)).fetchone())
        c.execute("DELETE FROM approval WHERE id=?", (row["id"],))
        state, why = self.look()["long-1"]
        self.assertEqual(state, "refused")
        self.assertIn(
            "approval of long-1 stands on their approval of round 1 of long, and this engine holds no such approval",
            why,
        )
        self.assertEqual(self.numbers(), {})
        shown = self.conn.execute("SELECT state, why FROM arrival WHERE slug='long-1'").fetchone()
        self.assertEqual(
            (shown["state"], shown["why"]), ("refused", why), "said on the Episodes screen as any refusal is"
        )
        # one this engine took, of another record than the one cited
        c.execute(
            f"INSERT INTO approval ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
            [*({**row, "sha256": "0" * 64}).values()],
        )
        state, why = self.look()["long-1"]
        self.assertIn("stands on an approval of round 1 of long that is not the one this engine recorded", why)
        c.execute("UPDATE approval SET sha256=? WHERE id=?", (row["sha256"], row["id"]))

        # the staged record does not say it is that part
        r = json.loads(FakeR2.state["objects"]["episodes/long-1/out/release.json"]["body"])
        self.assertEqual(r["split"], {"of": "long", "part": 1, "parts": 2})
        self.staged_again("long-1", "2027-02-01T10:00:00")
        raw = FakeR2.state["objects"]["episodes/long-1/out/release.json"]["body"]
        bare = json.dumps({k: v for k, v in json.loads(raw).items() if k != "split"}).encode()
        staged = json.loads(FakeR2.state["objects"]["episodes/long-1/out/staged.json"]["body"])
        staged["archive"]["episodes/long-1/out/release.json"]["sha256"] = hashlib.sha256(bare).hexdigest()
        self.client.put_bytes("episodes/long-1/out/release.json", bare, "application/json")
        self.client.put_bytes("episodes/long-1/out/staged.json", json.dumps(staged).encode(), "application/json")
        state, why = self.look()["long-1"]
        self.assertEqual(state, "refused")
        self.assertIn("approved long-1 as part 1 of 2 of long, and the staged record says it is not a part", why)

        # as it was staged: it comes in, and the part behind it after
        self.assertIsNone(self.stage_it("long-1")[1])
        self.assertEqual(self.look(), {"long-1": ("in", None)})
        self.assertIsNone(self.stage_it("long-2")[1])
        self.assertEqual(self.look(), {"long-2": ("in", None)})
        # the check by itself, as the files' publisher makes it with no staged record read
        for slug in ("long-1", "long-2"):
            self.arrive.check_guest(c, self.client, slug, self.cfg(slug)["approved"]["guests"][0])

    def test_a_part_of_a_split_its_guest_refused_does_not_arrive(self):
        """The guest signed both parts; part 2 was cut and sent again, and this time they said the episode
        should go out whole. Part 1, approved and staged on the signature they gave before, is refused at
        the arrival with that reason, until they approve the parts again."""
        c = self.conn
        g = self.guest("Grace Hopper")
        d, (one, two) = self.in_parts("long", g)
        self.assertIsNone(self.approve("long-1", self.day())[1])
        self.assertIsNone(self.stage_it("long-1")[1])
        self.made.remove(two, 51.5, 52.0)
        self.round("long-2")
        self.send(g, "long")
        form = {**self.answers(g, "long"), "whole": "yes", "text": "Put it out whole after all."}
        told = self.parts.refuse(c, g, form, "203.0.113.9", "a phone")
        self.assertTrue(told["whole"])
        state, why = self.look()["long-1"]
        self.assertEqual(state, "refused")
        self.assertIn("Grace Hopper said on ", why)
        self.assertIn("that long should go out whole, and has not approved its parts since", why)
        self.assertEqual(self.numbers(), {})
        with self.assertRaises(self.arrive.Verdict):
            self.arrive.check_guest(c, self.client, "long-1", self.cfg("long-1")["approved"]["guests"][0])
        # sent again and signed: the parts go out after all
        self.send(g, "long")
        self.assertEqual(self.look()["long-1"][0], "refused", "sent again is not signed again")
        self.sign(g, "long")
        self.assertEqual(self.look(), {"long-1": ("in", None)})

    # ── everything that is not a part ──
    def test_an_ordinary_episode_and_one_approved_before_the_gates_go_through_as_before(self):
        """An episode that is neither a part nor a recording in parts: approved with today's rules and
        with a record as `approve` wrote it before any of this (no "split", no "cites"), it has its
        recording under its own slug, no word of a recording elsewhere in its staged record, and it
        arrives. `--release` still defaults to today for it."""
        c = self.conn
        g = self.guest("Grace Hopper")
        gid = g["id"]
        d = self.whole(g, "plain")
        for host in ("James", "Abrar"):
            self.review.approve_as_host(c, g, "plain", host, f"{host.lower()}@agentsee.work", "203.0.113.1", "a desk")
        self.assertIsNone(self.split.family(d))
        self.assertEqual((self.split.gate(d), self.split.sequence(d), self.split.whole_refusal(d)), ([], [], []))
        out, stop = self.approve("plain", None, "--dry-run")
        self.assertIsNone(stop, out)
        self.assertNotIn("part ", out)
        out, stop = self.approve("plain", self.day())
        self.assertIsNone(stop, out)
        ok = self.cfg("plain")["approved"]
        self.assertEqual(
            sorted(ok), ["at", "by", "files", "guests", "hosts", "number", "release", "review"], "the record as it was"
        )
        self.assertEqual(
            sorted(ok["guests"][0]), ["approval", "at", "id", "name", "round", "sha256"], "and each guest's entry"
        )
        self.assertEqual(ok["number"], "11")
        out, stop = self.stage_it("plain")
        self.assertIsNone(stop, out)
        self.assertNotIn("the recording (", out)
        staged = json.loads((d / "out" / "staged.json").read_text())
        self.assertNotIn("source", staged)
        self.assertFalse((d / "archived.json").exists())
        self.assertEqual(
            sorted(k for k in FakeR2.state["objects"] if k.startswith("sources/")),
            ["sources/plain/tracks/ann.wav", "sources/plain/tracks/bo.wav"],
        )
        self.assertEqual(self.look(), {"plain": ("in", None)})
        a = json.loads(FakeR2.state["objects"][f"guests/{gid}/episodes/plain/approval.json"]["body"])
        self.assertNotIn("split", a)
        self.arrive.check_guest(c, self.client, "plain", ok["guests"][0])
        # staged again, sending the recording again as an episode always has
        sent = len(self.s3.sent)
        self.assertIsNone(self.stage_it("plain")[1])
        self.assertEqual(self.s3.sent[sent:], ["episodes/plain/out/staged.json"], "what is there by its hash is left")
        # the hosts' own, with no date given: today, as before
        self.recording("own")
        self.render("own")
        out, stop = self.approve("own")
        self.assertIsNone(stop, out)
        self.assertEqual(self.cfg("own")["approved"]["release"], dt.date.today().isoformat())
        self.assertEqual(self.cfg("own")["approved"]["number"], "12")

    # ── what the review of the gates found ──
    def restaged(self, slug, change=None, gid=None, approval=None, row=True):
        """A staging of `slug` put into the archive by hand, a second later than the last: `change` is
        made to its release record, and `approval` to the guest's approval of it in the archive, which
        the approved record then names by its new hash, as an `approve` that read it would. With `row`,
        the ledger's own copy of what the approval says of the split follows it. What reaches the engine
        when the records under a part are not the ones its pages wrote."""
        c, base = self.conn, f"episodes/{slug}/out/"
        r = json.loads(FakeR2.state["objects"][base + "release.json"]["body"])
        if approval:
            key = f"guests/{gid}/episodes/{slug}/approval.json"
            doc = json.loads(FakeR2.state["objects"][key]["body"])
            approval(doc)
            raw = json.dumps(doc, indent=1).encode()
            self.client.put_bytes(key, raw, "application/json")
            for g in r["episode"]["approved"]["guests"]:
                if g["id"] == gid:
                    g["sha256"] = hashlib.sha256(raw).hexdigest()
            if row:
                c.execute(
                    "UPDATE approval SET split=? WHERE guest=? AND slug=?",
                    (json.dumps(doc["split"]) if doc.get("split") else None, gid, slug),
                )
        if change:
            change(r)
        raw = json.dumps(r).encode()
        s = json.loads(FakeR2.state["objects"][base + "staged.json"]["body"])
        s["at"] = (dt.datetime.fromisoformat(s["at"]) + dt.timedelta(seconds=1)).isoformat(timespec="seconds")
        s["archive"][base + "release.json"] = {"sha256": hashlib.sha256(raw).hexdigest(), "state": "put"}
        self.client.put_bytes(base + "release.json", raw, "application/json")
        self.client.put_bytes(base + "staged.json", json.dumps(s).encode(), "application/json")

    def refused(self, slug):
        """The arrival's reason for refusing `slug` in a pass made now."""
        state, why = self.look()[slug]
        self.assertEqual(state, "refused", why)
        return why

    def test_a_part_already_in_is_held_when_its_guest_says_the_episode_should_go_out_whole(self):
        """Part 1 is in the ledger and its plan confirmed when the guest, asked about part 2 again, says
        the episode should go out whole. The confirmation is taken back there and then, the hosts' mail
        names the part and says so, nothing is taken out of the plan, and no host can confirm it until the
        guest has approved the parts again."""
        c = self.conn
        g = self.guest("Grace Hopper")
        d, (one, two) = self.in_parts("long", g)
        self.assertIsNone(self.approve("long-1", self.day())[1])
        self.assertIsNone(self.stage_it("long-1")[1])
        self.assertEqual(self.look(), {"long-1": ("in", None)})
        self.assertIn("The plan of long-1 is confirmed", self.arrive.confirm(c, "long-1", "james@agentsee.work"))
        planned = c.execute("SELECT COUNT(*) FROM post WHERE episode='long-1'").fetchone()[0]
        self.assertGreater(planned, 0)

        self.made.remove(two, 51.5, 52.0)
        self.round("long-2")
        self.send(g, "long")
        # something is not right, and not the split itself: nothing is held for that
        with unittest.mock.patch.object(self.review, "_mail_hosts") as mailed:
            guests.refused_to_hosts(c, g, {**self.told(g, "long"), "whole": False, "stands": False})
        self.assertNotIn("in the ledger already", mailed.call_args.args[3])
        self.assertIsNotNone(ledger.episode(c, "long-1")["confirmed_at"])
        # the split itself
        form = {**self.answers(g, "long"), "whole": "yes", "text": "Put it out whole after all."}
        told = self.parts.refuse(c, g, form, "203.0.113.9", "a phone")
        with unittest.mock.patch.object(self.review, "_mail_hosts") as mailed:
            guests.refused_to_hosts(c, g, told)
        subject, text = mailed.call_args.args[2:4]
        self.assertEqual(subject, "Grace Hopper would rather it went out whole: long in 2 parts")
        self.assertIn("1 of its parts is in the ledger already, and its plan is held", " ".join(text.split()))
        self.assertIn(
            f"long-1, episode 11 for {self.day()}: its confirmation was taken back; none of its posts is out.",
            " ".join(text.split()),
        )
        self.assertIn("/episodes/long-1", text)
        e = ledger.episode(c, "long-1")
        self.assertIsNone(e["confirmed_at"], "held: the publisher takes none of its posts")
        held = c.execute("SELECT who, detail FROM event WHERE what='confirm:held' AND episode='long-1'").fetchone()
        self.assertEqual(
            (held["who"], json.loads(held["detail"])["why"]), ("engine", "a guest said long should go out whole")
        )
        self.assertEqual(c.execute("SELECT COUNT(*) FROM post WHERE episode='long-1'").fetchone()[0], planned)
        self.assertEqual(self.numbers(), {"long-1": "11"}, "nothing was taken out of the ledger")
        with self.assertRaises(ValueError) as stop:
            self.arrive.confirm(c, "long-1", "abrar@agentsee.work")
        self.assertIn("Grace Hopper said on ", str(stop.exception))
        self.assertIn(
            "that long should go out whole, and has not approved its parts since: the plan of long-1 is not "
            "confirmed until they do",
            str(stop.exception),
        )
        panel = self.arrive.plan_panel(c, ledger.episode(c, "long-1"), "t")
        self.assertIn("that long should go out whole, and has not approved its parts since", panel)
        self.assertNotIn("/episodes/long-1/confirm", panel, "the page says why, and offers no button")
        # the hosts send the parts again and the guest signs: the plan is a host's to confirm once more
        self.parts.send(c, g, "long", "james@agentsee.work", again=True)
        self.sign(g, "long")
        self.assertIn("/episodes/long-1/confirm", self.arrive.plan_panel(c, ledger.episode(c, "long-1"), "t"))
        self.assertIn("The plan of long-1 is confirmed", self.arrive.confirm(c, "long-1", "abrar@agentsee.work"))

    def told(self, g, of):
        """What parts.refuse would hand the hosts' mail for a guest who has just said something."""
        s = self.parts.the_split(self.conn, g["id"], of)
        return {"of": of, "parts": s["n"], "rounds": self.parts.rounds_said(s), "items": [], "text": "Not this."}

    def test_a_part_that_names_no_guest_is_held_to_the_guests_of_its_recording(self):
        """A part is its recording's guest's episode whatever its own episode.json says. On the workstation
        the guests are the part's and the recording's together, so a part that names nobody is refused at
        `approve` and at `stage` until the guest is named, asked and has approved. Where the workstation
        cannot know (the recording's own file names nobody either), the engine does: it has their review
        of the recording, and refuses a part whose approved record leaves them out, before a file of it
        is published."""
        c = self.conn
        g = self.guest("Grace Hopper")
        gid = g["id"]
        d = self.whole(g, "long")
        (one, two), _ = self.made.make(d, self.AT)

        def unname(folder):
            cfg = json.loads((folder / "episode.json").read_text())
            cfg.pop("guests", None)
            cfg["notes"]["guests"] = []
            (folder / "episode.json").write_text(json.dumps(cfg))

        for p in (one, two):
            unname(p)
            self.render(p.name)
        self.assertEqual(self.stage.guest_ids(one, self.cfg("long-1")), [gid])
        self.assertEqual(self.stage.guest_ids(d, self.cfg("long")), [gid], "an episode that is no part: its own")
        out, stop = self.approve("long-1", self.day())
        self.assertEqual(
            stop,
            "error: the office's records do not clear this episode; --despite-guests waives that, and the record says so",
        )
        self.assertIn(
            f"gate: Grace Hopper ({gid}) is a guest of long (long/episode.json) and long-1's episode.json does "
            'not name them: add the id to its "guests", then `episode.py review long-1`',
            out,
        )
        self.assertIn(f"gate: Grace Hopper ({gid}) has not approved", out)
        self.assertNotIn("approved", self.cfg("long-1"))
        # waived at approve, it is still not staged: the guest has approved nothing of it
        out, stop = self.approve("long-1", self.day(), "--despite-guests")
        self.assertIsNone(stop, out)
        self.assertEqual(
            [x["id"] for x in self.cfg("long-1")["approved"]["guests"]], [gid], "and the record names them"
        )
        out, stop = self.stage_it("long-1")
        self.assertEqual(stop, "error: the office's records do not clear this render: it stays off the media host")
        self.assertIn("long-1's episode.json does not name them", out)
        self.assertNotIn("episodes/long-1/out/staged.json", FakeR2.state["objects"])

        # The recording's own file names nobody either, so the workstation passes the parts as the hosts'
        # own. The engine has Grace's review of the recording.
        unname(d)
        for slug, days in (("long-1", 0), ("long-2", 7)):
            unname(self.work / slug)  # the waived approval wrote her into the notes
            cfg = self.cfg(slug)
            cfg.pop("approved", None)
            (self.work / slug / "episode.json").write_text(json.dumps(cfg))
            out, stop = self.approve(slug, self.day(days))
            self.assertIsNone(stop, out)
            self.assertEqual(self.cfg(slug)["approved"]["guests"], [])
        self.assertIsNone(self.stage_it("long-1")[1])
        why = self.refused("long-1")
        self.assertEqual(
            why,
            "Grace Hopper is a guest of long (their review of long is in the ledger), and the approved record of "
            'long-1 names no approval of theirs: name them in its episode.json ("guests"), then approve and stage '
            "it again",
        )
        self.assertEqual(self.numbers(), {})
        # the files' publisher asks the same of the record before it puts a file
        r = json.loads(FakeR2.state["objects"]["episodes/long-1/out/release.json"]["body"])
        with self.assertRaises(self.arrive.Verdict):
            self.arrive.check_record(c, "long-1", r)
        with unittest.mock.patch.object(self.arrive.media, "publish", side_effect=self.arrive.Verdict("no")) as put:
            said = self.arrive.act(c, "publish", "long-1", "tester", client=self.client)
        self.assertIs(put.call_args.kwargs["record"], self.arrive.check_record)
        self.assertEqual(said, "long-1's files were not published: no")
        # and a part of the hosts' own recording, which nobody ever reviewed, owes nobody
        self.arrive.check_record(c, "solo-1", {"split": {"of": "solo", "part": 1, "parts": 2}, "episode": {}})
        self.assertEqual(self.arrive.guests_known(c, "solo"), {})

    def test_a_recording_in_the_ledger_whole_keeps_its_parts_out(self):
        """A recording goes out whole or in parts, never both, and the ledger is asked as well as the pass.
        The recording came in whole, staged before it was split; its parts, staged later, are refused while
        it is there, whatever else is coming in with them."""
        d, (one, two) = self.in_parts("solo")
        for slug, days in (("solo-1", 0), ("solo-2", 7)):
            out, stop = self.approve(slug, self.day(days))
            self.assertIsNone(stop, out)
        # the recording, whole, as a staging from before the split left it in the archive
        self.assertIsNone(self.stage_it("solo-1")[1])
        r = json.loads(FakeR2.state["objects"]["episodes/solo-1/out/release.json"]["body"])
        for k in [k for k in FakeR2.state["objects"] if k.startswith("episodes/solo-1/")]:
            del FakeR2.state["objects"][k]
        del r["split"]
        r["slug"] = r["episode"]["slug"] = "solo"
        r["episode"].update(number="13", guid="g-solo", release=self.day(21), date=self.day(21))
        raw = json.dumps(r).encode()
        listed = {"episodes/solo/out/release.json": {"sha256": hashlib.sha256(raw).hexdigest(), "state": "put"}}
        record = {"slug": "solo", "at": "2026-12-20T10:00:00", "approved": {}, "media": {}, "archive": listed}
        self.client.put_bytes("episodes/solo/out/release.json", raw, "application/json")
        self.client.put_bytes("episodes/solo/out/staged.json", json.dumps(record).encode(), "application/json")
        self.assertEqual(self.look(), {"solo": ("in", None)})

        self.assertIsNone(self.stage_it("solo-1")[1])
        self.assertIsNone(self.stage_it("solo-2")[1])
        found = self.look()
        self.assertEqual(
            {slug: state for slug, (state, _) in found.items()}, {"solo-1": "refused", "solo-2": "refused"}
        )
        for slug in ("solo-1", "solo-2"):
            self.assertIn(
                f"solo is in the ledger whole, as episode 13 for {self.day(21)}, and a recording does not go out "
                "in parts beside itself: set this staging aside",
                found[slug][1],
            )
        self.assertEqual(self.numbers(), {"solo": "13"})

    def test_a_recording_is_taken_out_of_its_parts_unless_one_is_on_its_way_out(self):
        """`split --undo` is the way back: the recording lists no parts again, so it can be cut, reviewed,
        approved and staged as itself. It is refused while a part is with a guest, approved or staged, and
        says which; it removes no folder, and names the ones to remove. The refusals of the whole
        recording name the command."""
        g = self.guest("Grace Hopper")
        d, (one, two) = self.in_parts("long", g)

        def undo(folder):
            said = []
            try:
                self.split.undo(folder, say=said.append)
            except SystemExit as e:
                return "\n".join(said), str(e.code)
            return "\n".join(said), None

        for what in ("approve", "review"):
            self.assertIn("`./tools/episode.py split long --undo`", self.split.whole_refusal(d, what=what)[0])
        # with a guest
        said, stop = undo(d)
        self.assertEqual(stop, "error: long stays in 2 parts: nothing written")
        self.assertIn(f"part 1 (long-1) is out for review, round 1, with 1 guest(s) ({g['id']})", said)
        self.assertIn("part 2 (long-2) is out for review", said)
        self.assertIn("take the parts back from them on the engine", said)
        # approved, then staged
        self.assertIsNone(self.approve("long-1", self.day())[1])
        said, stop = undo(d)
        self.assertIn(f"part 1 (long-1) is approved, as episode 11 for {self.day()}", said)
        self.assertIsNone(self.stage_it("long-1")[1])
        said, stop = undo(d)
        self.assertIn("part 1 (long-1) is staged: it is in the archive, and the engine may have it", said)
        self.assertEqual(self.cfg("long")["parts"], ["long-1", "long-2"], "nothing written")
        self.assertEqual(
            undo(one)[1], "error: long-1 is a part of long: `split long --undo` takes that out of its parts"
        )
        # the folders removed, as each refusal asked: nothing stands in the way, and the recording is itself
        shutil.rmtree(one)
        shutil.rmtree(two)
        self.assertIn("is never approved itself", self.approve("long", self.day(), "--dry-run")[1])
        said, stop = undo(d)
        self.assertIsNone(stop, said)
        self.assertIn("long is one episode again: it was in 2 parts (long-1, long-2), and lists none now", said)
        self.assertNotIn("parts", self.cfg("long"))
        out, stop = self.tool("stage", "long", "--review", "--dry-run")
        self.assertIsNone(stop, out)
        self.assertNotIn("is never approved itself", str(self.approve("long", self.day(), "--dry-run")[1]))
        self.assertIn("long is not in parts: nothing to undo", undo(d)[1])

        # the hosts' own, its parts nobody's yet: taken out as it stands, by the command, the folders left
        d, (one, two) = self.in_parts("solo")
        buf = io.StringIO()
        argv = unittest.mock.patch.object(sys, "argv", ["split", "solo", "--undo"])
        with unittest.mock.patch.object(self.split, "EPISODES", self.work), argv, contextlib.redirect_stdout(buf):
            self.assertEqual(self.split.main(), 0)
        self.assertNotIn("parts", self.cfg("solo"))
        self.assertTrue(one.exists() and two.exists(), "no folder is removed")
        for folder in (one, two):
            self.assertIn(f"{folder} is still there and belongs to nothing: remove it", buf.getvalue())
        with self.assertRaises(SystemExit) as stop:  # and a new split waits for them to go
            self.made.make(d, self.AT)
        self.assertIn("Remove the folders of a split to make it again", str(stop.exception.code))

    def test_an_episode_is_approved_again_after_its_guest_signs_a_new_round(self):
        """`approve` reads the archive as it is now and records what it finds. A guest who signs a new
        round after an approval has changed their approval since `approve` read it: that stops `stage`,
        which must stage what was approved, and is what approving again is for, so it does not stop
        `approve`. For a part, and for an episode that is not one."""
        c = self.conn
        g = self.guest("Grace Hopper")
        d, (one, two) = self.in_parts("long", g)
        for slug, days in (("long-1", 0), ("long-2", 7)):
            out, stop = self.approve(slug, self.day(days))
            self.assertIsNone(stop, out)
        was = self.cfg("long-2")["approved"]["guests"][0]
        self.made.remove(two, 51.5, 52.0)  # the guest asks for a cut in part 2: round 2, sent, signed
        self.round("long-2")
        self.send(g, "long")
        self.sign(g, "long")
        cfg = self.cfg("long-2")
        found = self.stage.guests_of(cfg, self.s3, "archive-test")
        hosts = self.stage.hosts_of(cfg, self.s3, "archive-test")
        line = "Grace Hopper's approval changed since approve read it: approve again"
        self.assertIn(line, self.stage.unapproved(found, two, cfg, hosts), "what stage is told")
        self.assertEqual(self.stage.unapproved(found, two, cfg, hosts, fresh=True), [], "and approve is not")
        self.assertIsNotNone(self.stage_it("long-2")[1], "not staged on the old approval")
        out, stop = self.approve("long-2")
        self.assertIsNone(stop, out)
        now = self.cfg("long-2")["approved"]
        self.assertEqual((now["release"], now["number"], now["review"]), (self.day(7), "12", 2))
        self.assertEqual(now["guests"][0]["round"], 2)
        self.assertNotEqual(now["guests"][0]["sha256"], was["sha256"])
        self.assertNotIn("cites", now["guests"][0], "cut since, so watched in full: it stands on nothing")
        self.assertIsNone(self.stage_it("long-1")[1])
        self.assertIsNone(self.stage_it("long-2")[1])
        self.assertEqual({k: v[0] for k, v in self.look().items()}, {"long-1": "in", "long-2": "in"})
        # an approved record that leaves out a guest the part is held to is not staged either
        bare = {**cfg, "approved": {**cfg["approved"], "guests": []}}
        self.assertIn(
            "Grace Hopper's approval is not among the ones approve recorded: approve again",
            self.stage.unapproved(found, two, bare, hosts),
        )

        # an episode that is not a part
        plain = self.whole(g, "plain")
        for host in ("James", "Abrar"):
            self.review.approve_as_host(c, g, "plain", host, f"{host.lower()}@agentsee.work", "203.0.113.1", "a desk")
        out, stop = self.approve("plain", self.day(14))
        self.assertIsNone(stop, out)
        self.made.remove(plain, 21.5, 22.0)
        self.round("plain")
        form = {"slug": "plain", "round": "2", "name": g["name"], "agree": "yes", "signature": self.png}
        self.review.approve(c, g, form, "203.0.113.9", "a phone")
        for host in ("James", "Abrar"):
            self.review.approve_as_host(c, g, "plain", host, f"{host.lower()}@agentsee.work", "203.0.113.1", "a desk")
        out, stop = self.approve("plain", self.day(14))
        self.assertIsNone(stop, out)
        self.assertEqual(self.cfg("plain")["approved"]["guests"][0]["round"], 2)

    def test_a_part_reviewed_in_full_cites_nothing_and_needs_nothing_of_the_whole_recordings_approval(self):
        """Part 2 was cut after the split, so its guest watched it through and signed it for itself. Its
        approval names the recording and cites no approval of it; the copy of that approval in the archive
        can be gone and part 2 is still approved, staged and brought in. Part 1, unchanged, stands on it
        and cites it. An approval that says "unchanged" and cites nothing is refused at every gate."""
        c = self.conn
        g = self.guest("Grace Hopper")
        gid = g["id"]
        d, (one, two) = self.in_parts("long", g)
        self.made.remove(two, 51.5, 52.0)
        self.round("long-2")
        self.send(g, "long")
        self.sign(g, "long")
        key = f"guests/{gid}/episodes/long/approval.json"

        def signed(slug):
            return json.loads(FakeR2.state["objects"][f"guests/{gid}/episodes/{slug}/approval.json"]["body"])["split"]

        first, second = signed("long-1"), signed("long-2")
        self.assertEqual((first["shown"], first["parent"]["approval"]), ("unchanged", key))
        self.assertEqual(second["shown"], "in full")
        self.assertEqual(
            second["parent"],
            {"slug": "long", "round": 1, "approval": None, "sha256": None, "review": None, "at": None},
        )
        page = c.execute(
            "SELECT html FROM approval WHERE guest=? AND slug='long-2' ORDER BY id DESC", (gid,)
        ).fetchone()["html"]
        self.assertIn("reviewed in full", page)
        self.assertNotIn("The parts are of the episode", page, "the copy of what was signed in full cites nothing")
        page = c.execute("SELECT html FROM approval WHERE guest=? AND slug='long-1'", (gid,)).fetchone()["html"]
        self.assertIn("The parts are of the episode Grace Hopper approved as review round 1", page)
        for slug, days in (("long-1", 0), ("long-2", 7)):
            out, stop = self.approve(slug, self.day(days))
            self.assertIsNone(stop, out)
        self.assertIsNone(self.stage_it("long-1")[1])
        self.assertEqual(self.look(), {"long-1": ("in", None)})
        held = FakeR2.state["objects"].pop(key)  # the whole recording's approval, gone from the archive
        out, stop = self.approve("long-2")
        self.assertIsNone(stop, out)
        out, stop = self.stage_it("long-2")
        self.assertIsNone(stop, out)
        self.assertEqual(self.look(), {"long-2": ("in", None)})
        # even an approval in full that names one, as those signed before this were written, is not held to it
        c.execute("DELETE FROM episode WHERE slug='long-2'")
        c.execute("DELETE FROM arrival WHERE slug='long-2'")
        self.restaged("long-2", gid=gid, approval=lambda a: a["split"]["parent"].update(first["parent"]))
        self.assertEqual(self.look(), {"long-2": ("in", None)})
        FakeR2.state["objects"][key] = held

        # "unchanged", and citing nothing
        c.execute("DELETE FROM episode WHERE slug='long-1'")
        c.execute("DELETE FROM arrival WHERE slug='long-1'")
        self.restaged("long-1", gid=gid, approval=lambda a: a["split"]["parent"].update(approval=None))
        self.assertIn(
            "Grace Hopper was shown long-1 as unchanged from long, and their approval of it cites no approval of "
            "long for that to stand on",
            self.refused("long-1"),
        )
        cfg = self.cfg("long-1")
        found = self.stage.guests_of(cfg, self.s3, "archive-test")
        self.assertIn(
            "stands on their approval of round 1 of long, and cites no approval of theirs in the archive (None)",
            self.stage.cited(found, one, cfg, self.s3, "archive-test")[0],
        )

    def test_no_source_only_lets_a_staging_go_ahead_without_the_recording(self):
        """`--no-source` waives one stop, that the recording is not on this machine to send. It leaves
        nothing out: an episode whose recording is there sends it with the flag as without, and so does a
        part. Without the recording, the staging is refused without the flag and goes ahead with it."""
        d = self.recording("plain")
        self.render("plain")
        out, stop = self.approve("plain", self.day())
        self.assertIsNone(stop, out)
        tracks = ["sources/plain/tracks/ann.wav", "sources/plain/tracks/bo.wav"]
        out, stop = self.stage_it("plain", "--no-source")
        self.assertIsNone(stop, out)
        self.assertEqual(sorted(k for k in self.s3.sent if k.startswith("sources/")), tracks)
        self.assertNotIn("source", json.loads((d / "out" / "staged.json").read_text()), "a part's record only")
        # the recording is not here
        for k in tracks:
            del FakeR2.state["objects"][k]
        (d / "source" / "ann.wav").rename(d / "source" / "ann.away")
        out, stop = self.stage_it("plain")
        self.assertEqual(stop, "error: fix the above, or --no-source to archive without the package")
        sent = len(self.s3.sent)
        out, stop = self.stage_it("plain", "--no-source")
        self.assertIsNone(stop, out)
        self.assertEqual([k for k in self.s3.sent[sent:] if k.startswith("sources/")], [])

        # a part: the flag leaves its recording in, and the record says where it is
        d, (one, two) = self.in_parts("solo")
        self.assertIsNone(self.approve("solo-1", self.day())[1])
        sent = len(self.s3.sent)
        out, stop = self.stage_it("solo-1", "--no-source")
        self.assertIsNone(stop, out)
        tracks = ["sources/solo/tracks/ann.wav", "sources/solo/tracks/bo.wav"]
        self.assertEqual(sorted(k for k in self.s3.sent[sent:] if k.startswith("sources/")), tracks)
        self.assertEqual(sorted(json.loads((one / "out" / "staged.json").read_text())["source"]["files"]), tracks)

    def test_what_a_guests_approval_of_a_part_must_say_before_the_part_is_approved_or_staged(self):
        """`stage.cited`, line by line: the approval is of this part of this recording, made on the page
        for the parts; the part's own review record still says it is an unchanged slice; and the approval
        of the whole recording it cites is of that recording and that round, of the review record the
        part's approval names, rendered from the edit the part was split from."""
        g = self.guest("Grace Hopper")
        gid = g["id"]
        d, (one, two) = self.in_parts("long", g)
        cfg = self.cfg("long-1")
        key = f"guests/{gid}/episodes/long/approval.json"
        on = "Grace Hopper's approval of long-1 stands on their approval of round 1 of long"

        def why(change=None, cfg=cfg):
            found = self.stage.guests_of(cfg, self.s3, "archive-test")
            if change:
                change(found[0]["approval"])
            return self.stage.cited(found, one, cfg, self.s3, "archive-test")

        self.assertEqual(why(), [])
        # of another part, or of no part at all
        self.assertEqual(
            why(lambda a: a["split"].update(part=2)),
            ["Grace Hopper's approval is of part 2 of 2 of long, and long-1 is part 1 of 2 of long"],
        )
        self.assertEqual(
            why(lambda a: a.pop("split")),
            [
                "Grace Hopper's approval of long-1 says nothing of the split: a part is approved on the split's "
                "page, with the other parts"
            ],
        )
        # the part's record no longer says it is an unchanged slice, and that record is the one signed
        record = (one / "out" / "review.json").read_text()
        fresh = json.loads(record)
        fresh["split"]["verdict"] = "fresh"
        (one / "out" / "review.json").write_text(json.dumps(fresh))
        self.assertEqual(
            why(lambda a: a["review"].update(sha256=self.stage.record_sha(fresh))),
            [f"{on}, and the review record of long-1 does not say it is an unchanged slice of that round"],
        )
        (one / "out" / "review.json").write_text(record)
        # the approval it cites names another review record than the one it signed
        self.assertEqual(
            why(lambda a: a["split"]["parent"].update(review="0" * 64)),
            [f"{on}, and {key} is not of the review record their approval of the part names"],
        )
        # the part was split from another edit than the round was rendered from
        other = {**cfg, "split": {**cfg["split"], "edit": "0" * 64}}
        self.assertEqual(
            why(cfg=other), [f"{on}, and that round was rendered from another edit than the one long-1 was split from"]
        )
        # the object cited is an approval of something else: another round of the recording
        held = FakeR2.state["objects"][key]
        theirs = json.loads(held["body"])
        theirs["review"]["round"] = 7
        raw = json.dumps(theirs).encode()
        FakeR2.state["objects"][key] = {**held, "body": raw}
        cites = hashlib.sha256(raw).hexdigest()
        self.assertEqual(
            why(lambda a: a["split"]["parent"].update(sha256=cites)),
            [f"{on}, and {key} is an approval of something else"],
        )
        FakeR2.state["objects"][key] = held
        self.assertEqual(why(), [])

    def test_what_is_left_out_before_a_part_is_what_its_review_showed(self):
        """Part 1 is cut shorter after both parts were signed, so words the round kept are now in no part.
        They come just before part 2, whose review record says nothing was left out there: part 2 is
        refused at `approve` until it is reviewed again with them shown."""
        g = self.guest("Grace Hopper")
        d, (one, two) = self.in_parts("long", g)
        self.assertEqual(self.split.gate(two), [])
        self.assertIsNone(self.approve("long-1", self.day())[1])
        edl = json.loads((one / "edl.json").read_text())
        last = [it for it in edl["items"] if it["type"] == "src"][-1]
        last["t1"] = round(last["t1"] - 1.0, 3)
        sys.modules["eplib"].edl_finalise(edl["items"])
        (one / "edl.json").write_text(json.dumps(edl))
        why = self.split.gate(two)
        self.assertEqual(len(why), 1, why)
        self.assertIn("what is left out of every part just before long-2 is not what its review round 1 showed", why[0])
        self.assertIn("`episode.py review` and ask again", why[0])
        out, stop = self.approve("long-2", self.day(7))
        self.assertIn("gate: what is left out of every part just before long-2", out)
        self.assertIsNotNone(stop)
        self.assertNotIn("approved", self.cfg("long-2"))

    def test_a_part_approved_before_the_gates_of_a_split_is_approved_again(self):
        """An approval of a part that carries no proof (one made before `approve` read it) is not staged."""
        d, (one, two) = self.in_parts("solo")
        out, stop = self.approve("solo-1", self.day())
        self.assertIsNone(stop, out)
        cfg = self.cfg("solo-1")
        del cfg["approved"]["split"]
        (one / "episode.json").write_text(json.dumps(cfg))
        out, stop = self.stage_it("solo-1")
        self.assertEqual(
            stop,
            "error: the approval predates the gates of a split: approve again, so the proof and the order are read",
        )
        self.assertNotIn("episodes/solo-1/out/staged.json", FakeR2.state["objects"])

    def test_the_recording_goes_up_again_when_the_archive_holds_other_bytes_or_another_size(self):
        """The record that a recording is in the archive is this machine's word. The archive is asked of
        each object, by its size and by the hash it carries, before the next part leaves the recording
        out: one that is there with another hash, or at another size, and the recording is sent again."""
        d, (one, two) = self.in_parts("solo")
        for slug, days in (("solo-1", 0), ("solo-2", 7)):
            self.assertIsNone(self.approve(slug, self.day(days))[1])
        self.assertIsNone(self.stage_it("solo-1")[1])
        key = "sources/solo/tracks/ann.wav"
        held = FakeR2.state["objects"][key]
        kept = json.loads((d / "archived.json").read_text())["source"]
        self.assertIsNone(self.stage.source_missing(self.s3, {"archive": "archive-test"}, kept))
        # another hash at the same size: the record is not believed, and the object is put again
        FakeR2.state["objects"][key] = {**held, "meta": {"sha256": "0" * 64}}
        self.assertEqual(self.stage.source_missing(self.s3, {"archive": "archive-test"}, kept), key)
        sent = len(self.s3.sent)
        out, stop = self.stage_it("solo-2")
        self.assertIsNone(stop, out)
        self.assertIn(f"the archive does not hold {key} as archived.json records it", out)
        self.assertEqual([k for k in self.s3.sent[sent:] if k.startswith("sources/")], [key])
        self.assertEqual(FakeR2.state["objects"][key]["meta"], held["meta"])
        # another size under the same hash: not believed either, and said
        FakeR2.state["objects"][key] = {**held, "body": held["body"] + b"\0"}
        self.assertEqual(self.stage.source_missing(self.s3, {"archive": "archive-test"}, kept), key)
        out, stop = self.stage_it("solo-2")
        self.assertIsNone(stop, out)
        self.assertIn(f"the archive does not hold {key} as archived.json records it", out)

    def test_what_the_arrival_holds_a_parts_approval_to(self):
        """`arrive.check_part`, line by line, each through a pass: what the approval in the archive says
        of the split is what this engine recorded; an approval of a part says it is one; and a part shown
        as unchanged from a round of the recording is refused once the recording is at a later round."""
        c = self.conn
        g = self.guest("Grace Hopper")
        gid = g["id"]
        d, (one, two) = self.in_parts("long", g)
        self.assertIsNone(self.approve("long-1", self.day())[1])
        self.assertIsNone(self.stage_it("long-1")[1])
        keys = [f"guests/{gid}/episodes/long-1/approval.json", "episodes/long-1/out/release.json"]
        held = {key: FakeR2.state["objects"][key] for key in keys}
        row = c.execute("SELECT split FROM approval WHERE guest=? AND slug='long-1'", (gid,)).fetchone()["split"]

        def back():
            FakeR2.state["objects"].update(held)
            c.execute("UPDATE approval SET split=? WHERE guest=? AND slug='long-1'", (row, gid))

        # the archive's copy says something else of the split than the ledger's
        self.restaged("long-1", gid=gid, approval=lambda a: a["split"].update(carries=False), row=False)
        self.assertEqual(
            self.refused("long-1"), "Grace Hopper's approval in the archive does not match the one this engine recorded"
        )
        back()
        # an approval of the part that says nothing of the split, in the archive and in the ledger alike
        self.restaged("long-1", gid=gid, approval=lambda a: a.pop("split"))
        self.assertIn(
            "long-1 is one part of a recording, and Grace Hopper's approval of it was not made on the page for the "
            "parts",
            self.refused("long-1"),
        )
        back()
        # as it was signed, and the recording has gone for review again since
        self.restaged("long-1")
        c.execute("UPDATE episode_review SET round=2 WHERE guest=? AND slug='long'", (gid,))
        self.assertIn(
            "Grace Hopper was shown long-1 as unchanged from round 1 of long, and the review of long is at round 2 now",
            self.refused("long-1"),
        )
        c.execute("UPDATE episode_review SET round=1 WHERE guest=? AND slug='long'", (gid,))
        self.assertEqual(self.look(), {"long-1": ("in", None)})

    def test_a_recording_has_one_of_each_part_and_a_host_may_bring_a_part_in_ahead(self):
        """Two stagings that both say they are part 1 of a recording are not both taken. And a part whose
        part ahead is not in waits, until that one comes in or a host brings this one in by name: the
        host's word is for that staging, and the pass that follows takes it."""
        c = self.conn
        d, (one, two) = self.in_parts("solo")
        for slug, days in (("solo-1", 0), ("solo-2", 7)):
            self.assertIsNone(self.approve(slug, self.day(days))[1])
        self.assertIsNone(self.stage_it("solo-2")[1])
        state, why = self.look()["solo-2"]
        self.assertEqual(state, "waiting")
        self.assertIn("part 1 of solo is not in yet, and a part does not come in before the part ahead of it", why)
        self.assertEqual(self.look()["solo-2"][0], "waiting", "every pass, while nothing changes")
        said = self.arrive.act(
            c, "bring", "solo-2", "james@agentsee.work", client=self.client, put=lambda link, value: None,
            env=self.menv, log=lambda s: None,
        )  # fmt: skip
        self.assertIn("solo-2 is in", said)
        self.assertEqual(self.numbers(), {"solo-2": "12"})
        # part 1, staged as it should be and then again saying it is part 2: the ledger has a part 2
        self.assertIsNone(self.stage_it("solo-1")[1])
        self.restaged("solo-1", change=lambda r: r["split"].update(part=2))
        self.assertIn("part 2 of solo is solo-2 already, and a recording has one of each part", self.refused("solo-1"))
        self.assertIsNone(self.stage_it("solo-1")[1])
        self.assertEqual(self.look(), {"solo-1": ("in", None)})


class QcRowsTest(unittest.TestCase):
    """What a render that writes only some of the files keeps of the last one's out/qc.json (AGE-172):
    the rows about the files it does not write, while each is still the file that was measured. On made-up
    files: the renders themselves need ffmpeg and are checked on a real episode."""

    @classmethod
    def setUpClass(cls):
        tools = pathlib.Path(__file__).resolve().parent.parent / "tools"
        spec = importlib.util.spec_from_file_location("eplib", tools / "eplib.py")
        cls.eplib = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.eplib)

    SOUND = {
        "speaker_ann": {"gain_db": 1.2, "speech_seconds": 900.0},
        "speaker_bob": {"gain_db": -0.4, "speech_seconds": 700.0},
        "dialogue_bus": {"lufs": -18.0, "tp": -3.0},
        "dialogue": {"lufs": -16.1, "tp": -1.2, "lra": 5.0},
        "episode_wav": {"lufs": -16.0, "tp": -1.0},
    }
    MP3 = {"episode_mp3": {"lufs": -16.1, "tp": -0.9}, "mp3_chapters": 9}
    VIDEO = {
        "episode_mp4": {"lufs": -16.2, "tp": -1.0},
        "episode_mp4_duration": 1812.4,
        "episode_mp4_dips": [],
        "picture": {"checked": 24, "wrong": []},
        "framing": None,
        "travel": {"cards": 8, "seconds": 2.0, "off": []},
    }
    OTHER = {"slug": "ep9", "rendered": "2027-01-01T10:00:00", "timings": {"dialogue_in": 6.0}, "captions": 412}

    def rendered(self, tmp, rows, names, stamped=True):
        """An out/ folder as a render leaves it: the files, then qc.json with these rows, written last."""
        out = pathlib.Path(tmp)
        for i, name in enumerate(names):
            (out / name).write_bytes(b"x" * (100 + i))
        qc = {**self.OTHER, **rows}
        if stamped:
            qc["files"] = {n: self.eplib.qc_stamp(out / n, qc["rendered"]) for n in names}
        self.eplib.save_json(out / "qc.json", qc)
        return out, qc

    def again(self, path, data=b"another render"):
        """The file written again, at a later moment whatever the clock's grain."""
        was = path.stat().st_mtime_ns
        path.write_bytes(data)
        os.utime(path, ns=(was + 5_000_000_000, was + 5_000_000_000))

    def test_the_rows_of_each_file_are_told_apart(self):
        qc = {**self.OTHER, **self.SOUND, **self.MP3, **self.VIDEO}
        rows = {name: set(self.eplib.qc_rows(qc, name)) for name in self.eplib.QC_ROWS}
        self.assertEqual(rows["episode.wav"], set(self.SOUND), "each speaker's gain goes with the mix")
        self.assertEqual(rows["episode.mp3"], set(self.MP3))
        self.assertEqual(rows["episode.mp4"], set(self.VIDEO))
        self.assertFalse(set(self.OTHER) & set().union(*rows.values()), "timings and the text's rows are no file's")

    def test_a_video_only_run_keeps_what_the_sound_measured(self):
        """The fault: --audio-only, then --video-only, and qc.json had no dialogue, wav, mp3 or gains in it."""
        with tempfile.TemporaryDirectory() as tmp:
            out, was = self.rendered(tmp, {**self.SOUND, **self.MP3}, ["episode.wav", "episode.mp3"])
            rows, stamps, left = self.eplib.qc_kept(was, out, ["episode.wav", "episode.mp3"])
            self.assertEqual(rows, {**self.SOUND, **self.MP3})
            self.assertEqual(stamps, was["files"], "with the stamps they were measured under, not new ones")
            self.assertEqual(stamps["episode.wav"]["measured"], "2027-01-01T10:00:00")
            self.assertEqual(left, [])

    def test_an_audio_only_run_keeps_what_the_picture_measured(self):
        with tempfile.TemporaryDirectory() as tmp:
            names = ["episode.wav", "episode.mp3", "episode.mp4"]
            out, was = self.rendered(tmp, {**self.SOUND, **self.MP3, **self.VIDEO}, names)
            rows, stamps, left = self.eplib.qc_kept(was, out, ["episode.mp4"])
            self.assertEqual(rows, self.VIDEO, "and nothing of the sound, which this run measures itself")
            self.assertEqual(list(stamps), ["episode.mp4"])
            self.assertEqual(left, [])

    def test_a_file_written_again_since_loses_its_rows(self):
        """A stale row must not survive as if fresh: another file of the same name is not the one measured."""
        with tempfile.TemporaryDirectory() as tmp:
            out, was = self.rendered(tmp, {**self.SOUND, **self.MP3}, ["episode.wav", "episode.mp3"])
            self.again(out / "episode.mp3")
            rows, stamps, left = self.eplib.qc_kept(was, out, ["episode.wav", "episode.mp3"])
            self.assertEqual(rows, self.SOUND, "the mix is still the one measured")
            self.assertEqual(list(stamps), ["episode.wav"])
            self.assertEqual(left, [("episode.mp3", "the file has been written again since it was measured")])
            # the same bytes written again are another writing all the same: the stamp is not a hash
            (out / "episode.wav").write_bytes((out / "episode.wav").read_bytes())
            self.again(out / "episode.wav", (out / "episode.wav").read_bytes())
            self.assertEqual(self.eplib.qc_kept(was, out, ["episode.wav"])[0], {})
            # and the same moment with another length is another file too
            out2, was2 = self.rendered(tmp, self.VIDEO, ["episode.mp4"])
            st = (out2 / "episode.mp4").stat()
            (out2 / "episode.mp4").write_bytes(b"longer than it was " * 20)
            os.utime(out2 / "episode.mp4", ns=(st.st_atime_ns, st.st_mtime_ns))
            self.assertEqual(self.eplib.qc_kept(was2, out2, ["episode.mp4"])[0], {})

    def test_a_file_that_is_gone_loses_its_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, was = self.rendered(tmp, {**self.SOUND, **self.MP3}, ["episode.wav", "episode.mp3"])
            (out / "episode.mp3").unlink()
            rows, stamps, left = self.eplib.qc_kept(was, out, ["episode.wav", "episode.mp3"])
            self.assertEqual((rows, list(stamps)), (self.SOUND, ["episode.wav"]))
            self.assertEqual(left, [("episode.mp3", "the file is not there")])

    def test_a_file_with_no_rows_is_nothing_to_keep_or_to_lose(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, was = self.rendered(tmp, self.SOUND, ["episode.wav"])
            self.assertEqual(self.eplib.qc_kept(was, out, ["episode.mp3", "episode.mp4"]), ({}, {}, []))

    def test_a_record_from_before_the_stamps_goes_by_its_own_age(self):
        """A qc.json with no `files` is older than this: a file no newer than it is the one it describes,
        since a render writes qc.json last; a file written after it is not."""
        with tempfile.TemporaryDirectory() as tmp:
            names = ["episode.wav", "episode.mp3"]
            out, was = self.rendered(tmp, {**self.SOUND, **self.MP3}, names, stamped=False)
            self.assertNotIn("files", was)
            at = (out / "qc.json").stat().st_mtime_ns
            for name in names:
                os.utime(out / name, ns=(at - 60_000_000_000, at - 60_000_000_000))
            rows, stamps, left = self.eplib.qc_kept(was, out, names)
            self.assertEqual((rows, left), ({**self.SOUND, **self.MP3}, []))
            st = (out / "episode.wav").stat()
            self.assertEqual(
                stamps["episode.wav"],
                {"bytes": st.st_size, "mtime_ns": st.st_mtime_ns, "measured": "2027-01-01T10:00:00"},
                "stamped now as the file it was taken for, under the render that measured it",
            )
            os.utime(out / "episode.wav", ns=(at + 60_000_000_000, at + 60_000_000_000))
            rows, stamps, left = self.eplib.qc_kept(was, out, names)
            self.assertEqual(rows, self.MP3)
            self.assertEqual(left, [("episode.wav", "the file has been written again since it was measured")])

    def test_assemble_keeps_and_stamps_by_these(self):
        """assemble.py cannot be loaded here (numpy, ffmpeg), so its use of the three is read from its text."""
        text = (pathlib.Path(__file__).resolve().parent.parent / "tools" / "assemble.py").read_text()
        for name in ("qc_kept(was, out,", "qc_stamp(out / name", 'qc["files"] = '):
            self.assertIn(name, text)


class SeamTest(unittest.TestCase):
    """A made seam laid into a part of a split recording (AGE-169), on SplitTest's made-up recording: what
    the edit, the proof, the words, the chapters and the notes make of one. No media: laying the files and
    rendering them need ffmpeg, and are checked on a real part."""

    LINES, STRETCHES, CARDS = SplitTest.LINES, SplitTest.STRETCHES, SplitTest.CARDS
    recording, review, make = SplitTest.recording, SplitTest.review, SplitTest.make

    @classmethod
    def setUpClass(cls):
        # By file, as SplitTest does. seam.py goes in under its own name, which is the name split.py asks for.
        tools = pathlib.Path(__file__).resolve().parent.parent / "tools"

        def load(file, name):
            spec = importlib.util.spec_from_file_location(name, tools / file)
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            cls.addClassCleanup(sys.modules.pop, name, None)
            spec.loader.exec_module(module)
            return module

        cls.eplib = load("eplib.py", "eplib")
        cls.split = load("split.py", "tools_split")
        cls.seam = load("seam.py", "seam")
        cls.release = load("release.py", "tools_release")

    OPEN = {
        "at": "start",
        "name": "seymour-open",
        "audio": "seams/seymour-open.wav",
        "video": None,
        "dur": 12.5,
        "sound": [0.5, 10.5],
        "words": "This is part two. Here is Ann.",
        "cues": None,
        "speaker": "Seymour",
        "generated": True,
        "voice": "A model, a voice",
        "chapter": "Previously",
        "level": "speech",
        "sha256": {"audio": "aa", "video": None},
    }
    CLOSE = {
        "at": "end",
        "name": "seymour-close",
        "audio": "seams/seymour-close.wav",
        "video": "seams/seymour-close.mp4",
        "dur": 8.5,
        "words": "That is part one.",
        "cues": [
            {"w": "That", "t0": 1.0, "t1": 1.2},
            {"w": "is part", "t0": 1.2, "t1": 2.0},
            {"w": "one.", "t0": 2.0, "t1": 2.5},
        ],
        "speaker": "Seymour",
        "generated": True,
        "voice": "A model, a voice",
        "chapter": None,
        "level": "speech",
        "sha256": {"audio": "bb", "video": "cc"},
    }

    def lay(self, part, *records):
        """What `episode.py seam` leaves in a part, without the files: the records, and the edit with them in."""
        edl = json.loads((part / "edl.json").read_text())
        (part / "seams.json").write_text(json.dumps(list(records)))
        (part / "edl.json").write_text(json.dumps(self.seam.into_edl(edl, list(records)), indent=2))
        return json.loads((part / "edl.json").read_text())

    def test_a_seam_goes_only_where_two_parts_join(self):
        """The end of a part that is not the last and the start of one that is not the first, and nowhere
        else: the proof's own rule, asked before anything is copied."""
        refusal = self.seam.refusal
        with tempfile.TemporaryDirectory() as tmp:
            d = self.recording(pathlib.Path(tmp))
            whole = json.loads((d / "episode.json").read_text())
            parts, _ = self.make(d, "first tell us about keys", "now something else entirely")
            one, two, three = (json.loads((p / "episode.json").read_text()) for p in parts)
        self.assertIn("long is not a part of a split recording", refusal("long", whole, "end"))
        self.assertIn("long-1 is part 1 of 3: its start is the start of the recording", refusal("long-1", one, "start"))
        self.assertIn("An opening goes into long-2", refusal("long-1", one, "start"))
        self.assertIn(
            "long-3 is the last part of 3: its end is the end of the recording", refusal("long-3", three, "end")
        )
        for slug, cfg, at in (
            ("long-1", one, "end"),
            ("long-2", two, "start"),
            ("long-2", two, "end"),
            ("long-3", three, "start"),
        ):
            self.assertIsNone(refusal(slug, cfg, at))

    def test_a_seam_is_in_the_edit_first_or_last_and_the_recording_is_as_it_was(self):
        """A seam at the start goes before the first words and one at the end after the last. Every time
        after a seam at the start moves by its length, the chapters with them; the recording's own
        stretches are not touched, so the part is the slice it was, with the seams listed. Laid twice it
        is laid once, and taken out again the edit is the one the split made."""
        seam, split = self.seam, self.split
        with tempfile.TemporaryDirectory() as tmp:
            d = self.recording(pathlib.Path(tmp))
            (one, two, three), _ = self.make(d, "first tell us about keys", "last question where to start")
            was = json.loads((two / "edl.json").read_text())
            now = self.lay(two, self.OPEN, self.CLOSE)
            self.assertEqual([it["type"] for it in now["items"]][:2], ["seam", "src"])
            self.assertEqual([it["type"] for it in now["items"]][-2:], ["src", "seam"])
            first, last = now["items"][0], now["items"][-1]
            self.assertEqual(
                (first["at"], first["out"], first["dur"], first["chapter"]), ("start", 0.0, 12.5, "Previously")
            )
            self.assertEqual((last["at"], last["out"]), ("end", round(was["duration"] + 12.5, 4)))
            self.assertEqual(now["duration"], round(was["duration"] + 12.5 + 8.5, 4))
            self.assertEqual(
                (first["speaker"], first["generated"], first["voice"]), ("Seymour", True, "A model, a voice")
            )
            self.assertEqual(first["sha256"], {"audio": "aa", "video": None})
            self.assertNotIn("cues", last, "the timing stays in seams.json: the edit says what is said, not when")
            body = [it for it in now["items"] if it["type"] != "seam"]
            self.assertEqual(len(body), len(was["items"]))
            for a, b in zip(was["items"], body):
                self.assertEqual({k: v for k, v in a.items() if k != "out"}, {k: v for k, v in b.items() if k != "out"})
                self.assertAlmostEqual(b["out"], a["out"] + 12.5, places=3)
            self.assertEqual(now["chapters"][0]["out"], 0.0)
            for a, b in zip(was["chapters"][1:], now["chapters"][1:]):
                self.assertAlmostEqual(b["out"], a["out"] + 12.5, places=3)
            card = next(it for it in now["items"] if it["type"] == "card")
            self.assertEqual(now["chapters"][1]["out"], card["out"], "a chapter with a card starts where its card does")
            self.assertEqual(split.spans(now["items"]), split.spans(was["items"]))
            p = split.proof(two)
            self.assertEqual((p["verdict"], p["carries"], p["whole"]["complete"]), ("slice", True, True))
            self.assertIsNone(p["differs"], "its fades and its cards are the round's, with a seam at either end")
            self.assertEqual(
                {k: p["pinned"][k] for k in ("links", "manifest", "tracks", "transcript")},
                dict.fromkeys(("links", "manifest", "tracks", "transcript"), True),
            )
            self.assertEqual(
                p["additions"],
                [
                    {
                        "at": "start",
                        "type": "seam",
                        "name": "seymour-open",
                        "seconds": 12.5,
                        "allowed": True,
                        "words": "This is part two. Here is Ann.",
                        "speaker": "Seymour",
                        "generated": True,
                        "voice": "A model, a voice",
                    },
                    {
                        "at": "end",
                        "type": "seam",
                        "name": "seymour-close",
                        "seconds": 8.5,
                        "allowed": True,
                        "words": "That is part one.",
                        "speaker": "Seymour",
                        "generated": True,
                        "voice": "A model, a voice",
                    },
                ],
            )
            self.assertEqual(seam.into_edl(json.loads(json.dumps(now)), [self.OPEN, self.CLOSE]), now)
            # a cut writes the part's edit afresh, with no seam in it, and lays them in again
            self.assertEqual(seam.into_edl(json.loads(json.dumps(was)), seam.load(two)), now)
            only = seam.into_edl(json.loads(json.dumps(now)), [self.CLOSE])
            self.assertEqual(only["items"][0]["type"], "src")
            self.assertEqual(only["chapters"], was["chapters"])
            self.assertEqual(seam.into_edl(json.loads(json.dumps(now)), []), was)
            self.assertEqual(seam.into_edl(json.loads(json.dumps(was)), []), was, "an edit with no seam is left alone")

    def test_the_proof_says_where_in_the_render_a_seam_begins_and_refuses_one_out_of_place(self):
        """`starts` is the second of the part's finished render at which the seam begins, from the
        render's own record, and only while that record holds this very seam. A seam anywhere but where
        two parts join makes the part a fresh edit."""
        split = self.split
        with tempfile.TemporaryDirectory() as tmp:
            d = self.recording(pathlib.Path(tmp))
            (one, two), _ = self.make(d, "now something else entirely")
            now = self.lay(one, self.CLOSE)
            self.assertNotIn("starts", split.proof(one)["additions"][0], "not rendered yet")
            (one / "out").mkdir()
            held = {"at": "end", "name": "seymour-close", "seconds": 8.5, "starts": 6.0 + now["items"][-1]["out"]}
            (one / "out" / "qc.json").write_text(json.dumps({"seams": [{**held, "sha256": self.CLOSE["sha256"]}]}))
            got = split.proof(one)["additions"][0]
            self.assertEqual(got["starts"], 6.0 + now["items"][-1]["out"])
            self.assertEqual(list(got)[:5], ["at", "type", "name", "seconds", "allowed"])
            (one / "out" / "qc.json").write_text(json.dumps({"seams": [{**held, "sha256": {"audio": "other"}}]}))
            self.assertNotIn("starts", split.proof(one)["additions"][0], "the render holds another file")
            lines = split.describe(one)
            self.assertIn(
                "seam at the end: Seymour, 8.5 s, a generated voice (A model, a voice), not in a render yet: "
                "“That is part one.”",
                lines,
            )
            # forced into the middle, or to the start of part one
            items = now["items"]
            (one / "edl.json").write_text(json.dumps(dict(now, items=[*items[:2], items[-1], *items[2:-1]])))
            p = split.proof(one)
            self.assertEqual(
                (p["verdict"], p["additions"][0]["at"], p["additions"][0]["allowed"]), ("fresh", "inside", False)
            )
            self.assertIn("an addition (seam seymour-close) sits at the middle of part 1", p["reason"])
            (one / "edl.json").write_text(json.dumps(dict(now, items=[items[-1], *items[:-1]])))
            p = split.proof(one)
            self.assertEqual(
                (p["verdict"], p["additions"][0]["at"]), ("fresh", "start"), "where it stands, not what it says"
            )
            self.assertIn("NOT at a seam", self.seam.describe(p["additions"][0]))
            # and after the last words of the last part, where the recording itself ends
            self.assertEqual(split.proof(two)["verdict"], "slice")
            self.lay(two, self.CLOSE)
            p = split.proof(two)
            self.assertEqual(
                (p["verdict"], p["additions"][0]["at"], p["additions"][0]["allowed"]), ("fresh", "end", False)
            )
            self.lay(two, self.OPEN)
            self.assertEqual((split.proof(two)["verdict"], split.proof(two)["differs"]), ("slice", None))

    def test_a_seams_words_are_heard_where_it_is_under_its_speakers_name(self):
        """The words of a seam go among the recording's in the time of the render: at their cues when it
        has them, spread over the stretch that has sound when it has not, and named for who says them.
        Every word of the recording after a seam at the start is later by the seam's length, and no other."""
        seam, eplib = self.seam, self.eplib
        with tempfile.TemporaryDirectory() as tmp:
            d = self.recording(pathlib.Path(tmp))
            (one, two), _ = self.make(d, "now something else entirely")
            words = json.loads((d / "transcript" / "words.json").read_text())["words"]
            plain = eplib.map_words(json.loads((two / "edl.json").read_text()), words, shift=6.0)
            edl = self.lay(two, self.OPEN)
            mapped = eplib.map_words(edl, words, shift=6.0)
            self.assertEqual([w["w"] for w in mapped], [w["w"] for w in plain])
            for a, b in zip(plain, mapped):
                self.assertAlmostEqual(b["t0"], a["t0"] + 12.5, places=3)
            said = seam.with_words(mapped, edl, seam.load(two), shift=6.0)
            mine = [w for w in said if w.get("seam") == "seymour-open"]
            self.assertEqual(" ".join(w["w"] for w in mine), "This is part two. Here is Ann.")
            self.assertEqual(said[: len(mine)], mine, "before the first word of the recording")
            self.assertEqual({w["spk"] for w in mine}, {"Seymour"})
            self.assertEqual(mine[0]["t0"], 6.5, "from where the sound starts in the file")
            self.assertLessEqual(mine[-1]["t1"], 6.0 + 10.5 + 0.001)
            self.assertTrue(all(a["t1"] <= b["t0"] + 0.001 for a, b in zip(mine, mine[1:])))
            self.assertGreater(mine[4]["t0"] - mine[3]["t1"], 0.1, "a stop leaves a pause the word does not fill")
            self.assertLess(mine[-1]["t1"], said[len(mine)]["t0"])
            # with cues, at the cues; a cue of two words shares its own stretch
            edl = self.lay(one, self.CLOSE)
            at = 6.0 + edl["items"][-1]["out"]
            got = seam.heard(edl, seam.load(one), shift=6.0)
            self.assertEqual([w["w"] for w in got], ["That", "is", "part", "one."])
            self.assertEqual((got[0]["t0"], got[0]["t1"]), (round(at + 1.0, 3), round(at + 1.2, 3)))
            self.assertEqual((got[1]["t0"], got[2]["t1"]), (round(at + 1.2, 3), round(at + 2.0, 3)))
            self.assertEqual(got[3]["t1"], round(at + 2.5, 3))
            # a seam whose record is gone is still said, from the edit, across its length
            self.assertEqual([w["w"] for w in seam.heard(edl, [], shift=6.0)], ["That", "is", "part", "one."])
            # the transcripts name the speaker
            out = pathlib.Path(tmp)
            mapped = eplib.tidy_words(seam.with_words(eplib.map_words(edl, words, shift=6.0), edl, seam.load(one), 6.0))
            self.release.transcript_files(out, mapped, {"ann": "Ann", "bo": "Bo"}, "Show")
            segs = json.loads((out / "transcript.json").read_text())["segments"]
            self.assertEqual((segs[-1]["speaker"], segs[-1]["body"]), ("Seymour", "That is part one."))
            self.assertEqual(segs[-1]["startTime"], round(at + 1.0, 3))
            self.assertIn("<v Seymour>That is part one.", (out / "transcript.vtt").read_text())
            self.assertEqual(segs[0]["speaker"], "Ann")

    def test_the_seam_after_the_last_words_is_where_the_bed_comes_back(self):
        """assemble.py puts the bed under a seam at the end and nowhere else: an edit that ends on its words
        has none, and a seam at the start is not one."""
        tail = self.seam.tail
        talk = {"type": "src", "out": 21.5, "dur": 100.0}
        opening = {"type": "seam", "at": "start", "name": "o", "out": 0.0, "dur": 21.5}
        close = {"type": "seam", "at": "end", "name": "c", "out": 121.5, "dur": 16.7}
        self.assertIsNone(tail([]))
        self.assertIsNone(tail([talk]))
        self.assertIsNone(tail([opening, talk]))
        self.assertEqual(tail([opening, talk, close]), (121.5, 138.2))
        self.assertEqual(tail([talk, {"type": "card", "out": 100.0, "dur": 3.0}, talk, close]), (121.5, 138.2))

    def test_a_marked_seam_is_a_chapter_and_the_part_still_counts_from_nought(self):
        """With no seam the chapters are what they always were. A seam at the start that is marked takes
        nought, and the part's first chapter begins at its first words; one at the end is marked only when
        it is given a title."""
        marks = self.seam.chapter_marks
        with tempfile.TemporaryDirectory() as tmp:
            d = self.recording(pathlib.Path(tmp))
            (one, two), _ = self.make(d, "first tell us about keys")
            was = json.loads((two / "edl.json").read_text())
            old = [{"title": was["chapters"][0]["title"], "t": 0.0}]
            old += [{"title": c["title"], "t": round(6.0 + c["out"], 3)} for c in was["chapters"][1:]]
            old.append({"title": "Outro", "t": 99.0})
            self.assertEqual(marks(was, "T", 6.0, 99.0), old)
            self.assertEqual(
                marks({"items": [], "chapters": []}, "T", 6.0, 9.0),
                [{"title": "T", "t": 0.0}, {"title": "Outro", "t": 9.0}],
            )
            edl = self.lay(two, self.OPEN, {**self.CLOSE, "chapter": "Next time"})
            got = marks(edl, "T", 6.0, 199.0)
            self.assertEqual(got[0], {"title": "Previously", "t": 0.0})
            self.assertEqual(got[1], {"title": "Keys", "t": 18.5})
            self.assertEqual(got[1]["t"], 6.0 + next(it for it in edl["items"] if it["type"] == "src")["out"])
            self.assertEqual(
                [c["title"] for c in got], ["Previously", "Keys", "Agents", "Starting", "Next time", "Outro"]
            )
            self.assertEqual(got[-2]["t"], round(6.0 + edl["items"][-1]["out"], 3))
            self.assertEqual([c["t"] for c in got], sorted(c["t"] for c in got))
            edl = self.lay(two, {**self.OPEN, "chapter": None}, self.CLOSE)
            got = marks(edl, "T", 6.0, 199.0)
            self.assertEqual([c["title"] for c in got], ["Keys", "Agents", "Starting", "Outro"])
            self.assertEqual(got[0]["t"], 0.0)

    def test_a_clip_is_cut_from_the_recording_alone_and_is_placed_after_the_seam(self):
        """A clip is the recording between two of its seconds, so a seam is never in one; and where its
        first word lands in the episode moves with a seam at the start, by the seam's length."""
        eplib = self.eplib
        with tempfile.TemporaryDirectory() as tmp:
            d = self.recording(pathlib.Path(tmp))
            (one, two), _ = self.make(d, "first tell us about keys")
            words = json.loads((d / "transcript" / "words.json").read_text())["words"]
            was = json.loads((two / "edl.json").read_text())
            edl = self.lay(two, self.OPEN, self.CLOSE)
            src = [it for it in edl["items"] if it["type"] == "src"]
            for t0, t1 in ((31.0, 35.3), (src[0]["t0"], src[0]["t1"] + 12.0), (src[-1]["t0"] - 15.0, src[-1]["t1"])):
                local = eplib.sub_edl(edl, t0, t1)
                self.assertEqual({it["type"] for it in local["items"]}, {"src"})
                self.assertEqual(local, eplib.sub_edl(was, t0, t1), "the clip is the one it was")
            cw = [w for w in words if 31.0 <= w["t0"] < 35.3]
            before = eplib.map_words(was, cw, shift=6.0)
            after = eplib.map_words(edl, cw, shift=6.0)
            self.assertEqual((after[0]["w"], after[-1]["w"]), ("keys", "newer"))
            self.assertAlmostEqual(after[0]["t0"], before[0]["t0"] + 12.5, places=3)
            self.assertAlmostEqual(eplib.src_to_out(edl, cw[0]["t0"]) + 6.0, after[0]["t0"], places=3)

    def test_cues_are_read_from_three_kinds_of_file_and_must_say_the_words(self):
        """Timed words as JSON, or captions as SubRip or WebVTT; and cues that say something other than
        the words the guest is shown are refused, with the place."""
        seam = self.seam
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "a.json").write_text(
                json.dumps([{"w": "Part", "t0": 0.0, "t1": 0.4}, {"word": "two.", "start": 0.4, "end": 0.9}])
            )
            (root / "b.json").write_text(
                json.dumps({"words": [{"text": "Part two.", "t0": 0.25, "t1": 1.0, "guessed": True}]})
            )
            (root / "c.srt").write_text(
                "1\n00:00:00,250 --> 00:00:01,500\nPart\ntwo.\n\n2\n00:00:02,000 --> 00:00:03,000\nHere is Ann.\n"
            )
            (root / "d.vtt").write_text(
                "WEBVTT\n\n00:00.250 --> 00:01.500\n<v Seymour>Part two.\n\n01:02:03.000 --> 01:02:04.5\nHere.\n"
            )
            (root / "e.json").write_text(
                json.dumps([{"w": "two", "t0": 1.0, "t1": 1.5}, {"w": "Part", "t0": 0.0, "t1": 0.4}])
            )
            (root / "f.json").write_text(json.dumps([{"w": "Part", "t0": 1.0}]))
            self.assertEqual(
                seam.read_cues(root / "a.json"),
                [{"w": "Part", "t0": 0.0, "t1": 0.4}, {"w": "two.", "t0": 0.4, "t1": 0.9}],
            )
            self.assertEqual(seam.read_cues(root / "b.json"), [{"w": "Part two.", "t0": 0.25, "t1": 1.0}])
            self.assertEqual(
                seam.read_cues(root / "c.srt"),
                [{"w": "Part two.", "t0": 0.25, "t1": 1.5}, {"w": "Here is Ann.", "t0": 2.0, "t1": 3.0}],
            )
            self.assertEqual(
                seam.read_cues(root / "d.vtt"),
                [{"w": "Part two.", "t0": 0.25, "t1": 1.5}, {"w": "Here.", "t0": 3723.0, "t1": 3724.5}],
            )
            with self.assertRaisesRegex(SystemExit, "e.json: the cue 'Part' .* comes out of order"):
                seam.read_cues(root / "e.json")
            with self.assertRaisesRegex(SystemExit, "f.json: a cue has no times"):
                seam.read_cues(root / "f.json")
            cues = seam.read_cues(root / "c.srt")
        self.assertIsNone(seam.same_words("part two: here is Ann", cues), "case and punctuation aside")
        self.assertEqual(
            seam.same_words("Part two. Here was Ann.", cues),
            "the cues do not say what --words says: at word 4 the words have 'was ann' and the cues 'is ann'",
        )
        self.assertIn("the words have 'nothing more'", seam.same_words("Part two.", cues))
        self.assertEqual(seam.spread("", 0.0, 5.0), [])
        one = seam.spread("Hello", 1.0, 2.0)
        self.assertEqual((one[0]["t0"], one[0]["t1"]), (1.0, 2.0))

    def test_listeners_are_told_when_a_voice_at_a_seam_is_generated(self):
        """One plain sentence, from the seams as the release lists them, in every form of the notes; none
        when no voice is generated."""
        note = self.seam.note
        a, b = (
            {"at": "start", "speaker": "Seymour", "generated": True},
            {"at": "end", "speaker": "Seymour", "generated": True},
        )
        self.assertIsNone(note([]))
        self.assertIsNone(
            note([{"at": "end", "speaker": "James", "generated": False}, {"at": "start", "type": "seam"}])
        )
        self.assertEqual(note([a]), "Seymour's voice at the start of this episode is computer-generated.")
        self.assertEqual(
            note([b, {"at": "start", "generated": False}]),
            "Seymour's voice at the end of this episode is computer-generated.",
        )
        self.assertEqual(
            note([a, b]), "Seymour's voice at the start and the end of this episode is computer-generated."
        )
        show = {
            "name": "Show",
            "site": "https://s",
            "feed_url": "https://s/f",
            "footer": [],
            "youtube": {"title": "{title}"},
        }
        ep = {
            "title": "T",
            "number": None,
            "date": "2027-01-05",
            "duration_hms": "1:00",
            "url": "https://s/t/",
            "summary": "What happened.",
        }
        chapters = [{"hms": f"{i}:00", "title": f"C{i}", "start": i * 60} for i in range(3)]
        plain = self.release.build_notes(ep, show, chapters, [], [], [], lambda msg: None)
        told = self.release.build_notes({**ep, "seam_note": note([b])}, show, chapters, [], [], [], lambda msg: None)
        said = "Seymour's voice at the end of this episode is computer-generated."
        self.assertIn(f"What happened.\n\n{said}\n\n## Chapters", told["markdown"])
        self.assertIn(f"What happened.\n\n{said}\n\nChapters:", told["text"])
        self.assertIn("<p>What happened.</p>\n<p>Seymour&#x27;s voice at the end of this episode is", told["html"])
        self.assertIn(f"What happened.\n\n{said}\n", told["youtube"]["description"])
        for form in ("markdown", "text", "html"):
            self.assertNotIn("generated", plain[form])


class TidyTest(unittest.TestCase):
    """The tidy a transcript goes through (AGE-72), on made-up words: no episode data here."""

    @classmethod
    def setUpClass(cls):
        # By file: engine/ has a release.py of its own, and tools/ is not on the engine's path.
        # eplib goes in sys.modules for as long as release.py's `from eplib import` needs it.
        tools = pathlib.Path(__file__).resolve().parent.parent / "tools"

        def load(file, name):
            spec = importlib.util.spec_from_file_location(name, tools / file)
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            spec.loader.exec_module(module)
            return module

        eplib = load("eplib.py", "eplib")
        cls.addClassCleanup(sys.modules.pop, "eplib", None)
        cls.release = load("release.py", "tools_release")
        cls.addClassCleanup(sys.modules.pop, "tools_release", None)
        cls.tidy = staticmethod(eplib.tidy_words)

    @staticmethod
    def said(text, spk="a", start=0.0, pause_before=()):
        """The words of a line, a third of a second each, with a long pause before any word index named."""
        words, t = [], start
        for i, w in enumerate(text.split()):
            if i in pause_before:
                t += 1.5
            words.append({"w": w, "t0": round(t, 3), "t1": round(t + 0.3, 3), "spk": spk})
            t += 0.33
        return words

    def text(self, words):
        return " ".join(w["w"] for w in self.tidy(words))

    def published(self, words):
        """What the site shows: the cues of transcript.json, run together."""
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp)
            self.release.transcript_files(out, self.tidy(words), {"a": "A", "b": "B"}, "Show")
            return [s["body"] for s in json.loads((out / "transcript.json").read_text())["segments"]]

    def test_a_clips_layout_from_either_export(self):
        """Riverside's timeline put the crop inside Basic Motion until November 2026, and in an effect of
        its own since; both give the same layout, and an audio clip gives none."""
        import xml.etree.ElementTree as ET

        tools = pathlib.Path(__file__).resolve().parent.parent / "tools"
        spec = importlib.util.spec_from_file_location("tools_ingest", tools / "ingest.py")
        ingest_ = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ingest_)

        def param(pid, value):
            return f"<parameter><parameterid>{pid}</parameterid>{value}</parameter>"

        motion = param("scale", "<value>100</value>") + param(
            "center", "<value><horiz>-0.25</horiz><vert>0</vert></value><keyframe><when>0</when></keyframe>"
        )
        sides = ("left", "right", "top", "bottom")
        old = "".join(param(f"{s}crop", f"<value>{v}</value>") for s, v in zip(sides, (25, 25, 0, 0)))
        new = "".join(param(s, f"<value>{v}</value>") for s, v in zip(sides, (25, 25, 0, 0)))
        want = {"scale": 100.0, "centre": -0.25, "crop": [25.0, 25.0, 0.0, 0.0]}
        for xml in (
            f"<clipitem><filter><effect>{motion}{old}</effect></filter></clipitem>",
            f"<clipitem><filter><effect>{motion}</effect></filter><filter><effect>{new}</effect></filter></clipitem>",
        ):
            self.assertEqual(ingest_.clip_layout(ET.fromstring(xml)), want)
        self.assertIsNone(ingest_.clip_layout(ET.fromstring("<clipitem><name>a.wav</name></clipitem>")))

    def test_the_afterword_goes_where_the_summary_goes(self):
        """notes.afterword: a paragraph under the summary in every form of the notes, and nowhere without one."""
        show = {
            "name": "Show",
            "site": "https://s",
            "feed_url": "https://s/f",
            "footer": [],
            "youtube": {"title": "{title} | {show}, episode {number}"},
        }
        ep = {
            "title": "T",
            "number": None,
            "date": "2026-12-10",
            "duration_hms": "1:00",
            "url": "https://s/t/",
            "summary": "What happened.",
        }
        chapters = [{"hms": f"{i}:00", "title": f"C{i}", "start": i * 60} for i in range(3)]
        warned = []
        plain = self.release.build_notes(ep, show, chapters, [], [], [], warned.append)
        told = self.release.build_notes(
            {**ep, "afterword": "Ada forgot one thing & says it here."}, show, chapters, [], [], [], warned.append
        )
        self.assertEqual(warned, [])
        self.assertIn("What happened.\n\nAda forgot one thing & says it here.\n\n## Chapters", told["markdown"])
        self.assertIn("What happened.\n\nAda forgot one thing & says it here.\n\nChapters:", told["text"])
        self.assertIn("<p>What happened.</p>\n<p>Ada forgot one thing &amp; says it here.</p>", told["html"])
        self.assertIn("What happened.\n\nAda forgot one thing & says it here.\n", told["youtube"]["description"])
        for form in ("markdown", "text", "html"):
            self.assertNotIn("forgot", plain[form])
            self.assertEqual(plain[form], told[form].replace(self.afterword_in[form], ""))

    afterword_in = {
        "markdown": "Ada forgot one thing & says it here.\n\n",
        "text": "\nAda forgot one thing & says it here.\n",
        "html": "<p>Ada forgot one thing &amp; says it here.</p>\n",
    }

    def test_a_word_said_whole_then_half_again_is_not_a_stammer(self):
        """Episode 8: "AI cloning voices, voices, um" lost the word and kept a seventh of a second of it. The
        repeat goes when it is half the length or less and the speaker stops after it; a stammer that runs on
        into the sentence, and a repeat as long as the first, lose the first try as before."""
        eplib = sys.modules["eplib"]
        fillers = {"um", "uh"}

        def line(*spans):
            words = [{"w": w, "t0": t0, "t1": t1, "spk": spk} for w, t0, t1, spk in spans]
            return words, [w["w"].lower() for w in words]

        words, toks = line(
            ("cloning", 3.88, 4.18, "s"),
            ("voices", 4.22, 4.62, "s"),
            ("voices", 5.18, 5.32, "s"),
            ("um", 5.34, 5.44, "s"),
            ("yeah", 5.59, 5.85, "j"),
            ("during", 6.36, 6.62, "s"),
        )
        self.assertTrue(eplib.trails_off(words, toks, 1, 2, fillers))
        words, toks = line(("the", 1.0, 1.3, "s"), ("the", 1.4, 1.52, "s"), ("thing", 1.56, 1.9, "s"))
        self.assertFalse(eplib.trails_off(words, toks, 0, 1, fillers), "they went straight on: the first is the try")
        words, toks = line(("quite", 1.0, 1.3, "s"), ("quite", 1.9, 2.2, "s"))
        self.assertFalse(eplib.trails_off(words, toks, 0, 1, fillers), "as long as the first: a second go at it")
        words, toks = line(("I", 1.0, 1.1, "s"), ("I", 1.2, 1.24, "s"))
        self.assertFalse(eplib.trails_off(words, toks, 0, 1, fillers), "too short a first try to call a word")

    def test_a_moment_in_the_render_back_in_the_recording(self):
        """A guest's note gives times in the render they watched; the round's edit says where in the recording
        each is, and the words there are what an edit is written from."""
        eplib = sys.modules["eplib"]
        edit = {
            "items": [
                {"type": "src", "t0": 10.0, "t1": 20.0, "out": 0.0},
                {"type": "card", "dur": 3.0, "out": 10.0},
                {"type": "src", "t0": 50.0, "t1": 60.0, "out": 13.0},
            ]
        }
        self.assertEqual(eplib.out_to_src(edit, 4.0), 14.0)
        self.assertEqual(eplib.out_to_src(edit, 11.0), 50.0, "inside a card: the first word after it")
        self.assertEqual(eplib.out_to_src(edit, 15.5), 52.5)
        self.assertEqual(eplib.out_to_src(edit, 99.0), 60.0)
        for t in (10.0, 14.0, 52.5):
            self.assertEqual(eplib.out_to_src(edit, eplib.src_to_out(edit, t)), t)
        note = "Only a few notes:\nAt 0:48 I said middle. 02:32 maybe remove. 1:02:03 too, and 0:48 again; 3 of 12:5 no"
        self.assertEqual(eplib.moments_in(note), [48, 152, 3723])
        self.assertEqual(eplib.moments_in(""), [])
        words = self.said("one two three", "a", start=50.0) + self.said("four five", "b", start=53.0)
        words += self.said("far away", "a", start=90.0)
        self.assertEqual(eplib.said_around(words, 52.0), [(50.0, "a", "one two three"), (53.0, "b", "four five")])

    # ── a clip's captions where two people talk at once (AGE-172) ──

    @staticmethod
    def together(*lines):
        """Lines that may run over each other, as a transcript holds them: in the order the words began."""
        words = [w for text, spk, start in lines for w in TidyTest.said(text, spk, start=start)]
        return sorted(words, key=lambda w: w["t0"])

    @staticmethod
    def as_before(words):
        """A clip's cues as they were made before clip_cues: the words as they come, cue by cue."""
        eplib = sys.modules["eplib"]
        return eplib.caption_cues(eplib.caption_words(words), max_chars=26, max_lines=2, max_dur=5.0, gap=1.0, fill=0.7)

    def on_screen(self, cues):
        """Every lit word of every cue as (from, to, cue, word), having checked that no two are up at once."""
        eplib = sys.modules["eplib"]
        events = [(a, b, k, cue[i]["w"]) for k, cue in enumerate(cues) for i, a, b in eplib.cue_events(cue)]
        for one, two in zip(events, events[1:]):
            self.assertLessEqual(one[1], two[0], f"{one} is still up when {two} comes on")
            self.assertLessEqual(one[0], two[0])
        return events

    def test_a_clip_with_nobody_talked_over_is_captioned_as_it_always_was(self):
        eplib = sys.modules["eplib"]
        turns = self.together(
            ("literally just saying does not equal rather than", "a", 0.0),
            ("yeah", "b", 3.1),
            ("equals or", "a", 3.6),
            ("yeah", "b", 4.4),
            ("something like that and someone would just come along.", "a", 4.9),
            ("And then what happened to it um in the end?", "b", 9.5),
            ("Nothing. Nothing at all happened for a year", "a", 14.0),
            ("right", "b", 17.2),
            ("and then one day it was gone", "a", 19.0),
        )
        self.assertEqual(eplib.one_at_a_time(turns), turns, "the very words, in the very order")
        self.assertEqual(eplib.clip_cues(turns), self.as_before(turns))
        self.assertEqual(eplib.clip_cues(turns, tidy=True), self.as_before(eplib.tidy_words(turns)))
        self.on_screen(eplib.clip_cues(turns))
        self.assertEqual(eplib.clip_cues([]), [])

    def test_words_said_under_the_speaker_do_not_break_the_speakers_cues(self):
        """Episode 11: "depending on how many you want to remember" with "Lots of entropy, yeah." said
        under it. Word by word the two alternate, and the clip drew a cue for each fragment, one on top of
        another while both were up."""
        eplib = sys.modules["eplib"]
        words = self.together(
            ("just four random words could be five depending on how many you want to remember", "a", 0.0),
            ("lots of entropy yeah", "b", 3.1),
        )
        self.assertGreater(len({w["spk"] for w in words[9:14]}), 1, "the two alternate in the transcript")
        old = self.as_before(words)
        clash = [(x, y) for x, y in zip(old, old[1:]) if y[0]["t0"] < x[-1]["t1"]]
        self.assertTrue(clash, "as it was: cues up at the same time")
        cues = eplib.clip_cues(words)
        self.assertEqual(
            " ".join(w["w"] for cue in cues for w in cue),
            "just four random words could be five depending on how many you want to remember",
            "the speaker's sentence whole, and the words said wholly under it left out",
        )
        self.assertEqual({w["spk"] for cue in cues for w in cue}, {"a"})
        self.assertEqual(len(self.on_screen(cues)), 15, "every word lit in its turn, none over another")
        self.assertTrue(all("lit" not in w for cue in cues for w in cue), "and no time of theirs touched")

    def test_a_line_begun_over_the_speakers_last_words_keeps_all_its_words(self):
        """Episode 11: "are we using MVC" with "We need to put it in the backlog" begun over "using MVC".
        The fragments "We need" and "MVC" looked like interjections and were dropped, so the captions read
        "are we using" and "to put it in the backlog"."""
        eplib = sys.modules["eplib"]
        words = self.together(
            ("conversation with someone about are we using MVC", "a", 0.0),
            ("we need to put it in the backlog okay", "b", 2.0),
            ("what design patterns are we using", "a", 5.1),
        )
        was = " ".join(w["w"] for cue in self.as_before(words) for w in cue)
        self.assertNotIn("MVC", was, "as it was")
        self.assertNotIn("we need", was)
        cues = eplib.clip_cues(words)
        self.assertEqual(
            [(cue[0]["spk"], " ".join(w["w"] for w in cue)) for cue in cues],
            [
                ("a", "conversation with someone about are we using MVC"),
                ("b", "we need to put it in the backlog okay"),
                ("a", "what design patterns are we using"),
            ],
        )
        events = self.on_screen(cues)
        # the first cue stays until its last word has been lit a quarter of a second, then gives way
        mvc = next(e for e in events if e[3] == "MVC")
        self.assertEqual((mvc[0], mvc[1]), (2.31, 2.56))
        # and the second comes in then, on the word being said: "we" was said while the first was up
        first = next(e for e in events if e[2] == 1)
        self.assertEqual((first[0], first[3]), (2.56, "need"))
        self.assertEqual([w.get("lit") for w in cues[1]][:3], [False, None, None], "read in the cue, never lit")
        self.assertEqual((cues[0][-1]["t1"], cues[1][0]["t0"]), (2.56, 2.56), "the cue's own times meet there")
        self.assertEqual(cues[2], self.as_before(words)[-1], "a cue nothing overlaps is the one it was")
        # the captions beside the clip are the same cues, tidied: no two of them on screen at once either
        tidy = eplib.clip_cues(words, tidy=True)
        self.assertEqual([c[0]["w"] for c in tidy], ["Conversation", "we", "what"])
        self.assertTrue(all(x[-1]["t1"] <= y[0]["t0"] for x, y in zip(tidy, tidy[1:])))

    def test_of_two_talking_over_each_other_the_one_with_the_floor_is_captioned(self):
        eplib = sys.modules["eplib"]

        def word(w, spk, t0, t1):
            return {"w": w, "spk": spk, "t0": t0, "t1": t1}

        # an interjection that runs on over the start of the speaker's next sentence: each is mostly
        # under the other, the sentence the more so, and it is the interjection that goes
        aside = [word("yeah", "b", 4.4, 4.9), word("precisely", "b", 5.0, 5.6), word("precisely", "b", 5.7, 6.3)]
        words = sorted(
            self.said("the job that I do did not exist when I was your age", "a")
            + aside
            + self.said("so the idea that you", "a", start=4.9)
            + self.said("and the idea that it carries on for a good while yet", "a", start=7.2),
            key=lambda w: w["t0"],
        )
        self.assertEqual(
            " ".join(w["w"] for w in eplib.one_at_a_time(words)),
            "the job that I do did not exist when I was your age so the idea that you "
            "and the idea that it carries on for a good while yet",
        )
        # said in the speaker's pause and not over anybody, the same words are a turn and stay
        clear = [{**w, "t0": w["t0"] + 20, "t1": w["t1"] + 20} for w in aside]
        alone = self.said("the job that I do", "a", start=20.0) + clear + self.said("so it goes", "a", start=27.0)
        self.assertEqual(eplib.one_at_a_time(alone), alone)
        # a stretch talked over for less than most of its length stays, whoever has the floor
        part = self.together(("one two three four five six", "a", 0.0), ("seven eight nine ten", "b", 1.6))
        self.assertEqual(len(eplib.one_at_a_time(part)), 10)

    def test_cues_never_share_the_screen(self):
        eplib = sys.modules["eplib"]
        one, yes, nxt = (
            self.said("one two three four", "a"),
            self.said("yes", "b", start=0.2),
            self.said("next", "a", start=1.5),
        )
        cues = eplib.unlapped([one, yes, nxt])
        self.assertEqual([" ".join(w["w"] for w in c) for c in cues], ["one two three four", "next"])
        self.assertIs(cues[0], one, "a cue that gives way to one with no time left gives way to nothing")
        self.assertIs(cues[1], nxt)
        # the same person's next cue begun a moment early: the first ends where the second begins
        early = self.said("and five", "a", start=1.2)
        cues = eplib.unlapped([one, early])
        self.assertEqual((cues[0][-1]["t1"], cues[1][0]["t0"]), (1.2, 1.2))
        self.assertEqual([e[:2] for e in self.on_screen(cues)][3:5], [(0.99, 1.2), (1.2, 1.53)])
        self.assertEqual(one[-1]["t1"], 1.29, "on copies: the words handed in are not changed")
        self.assertEqual(eplib.unlapped([]), [])

    def test_a_clip_captions_the_speakers_own_words_between_two_interjections(self):
        """Episode 11's clip: "rather than [yeah] equals or [yeah] something like that". The two yeahs are the
        other person's and are not captioned; "equals or" is the speaker's, however short, and is."""
        eplib = sys.modules["eplib"]

        def captioned(*lines):
            words, t = [], 0.0
            for spk, text in lines:
                words += self.said(text, spk, start=t)
                t = words[-1]["t1"] + 0.1
            return " ".join(w["w"] for w in eplib.caption_words(words))

        self.assertEqual(
            captioned(
                ("a", "literally just saying does not equal rather than"),
                ("b", "yeah"),
                ("a", "equals or"),
                ("b", "yeah"),
                ("a", "something like that and someone would just come along"),
            ),
            "literally just saying does not equal rather than equals or something like that and someone would "
            "just come along",
        )
        self.assertEqual(
            captioned(
                ("a", "this is the long sentence I am saying"), ("b", "yeah"), ("a", "and it carries on from there")
            ),
            "this is the long sentence I am saying and it carries on from there",
            "one interjection in a sentence is left out, as before",
        )
        self.assertEqual(
            captioned(("a", "shall we"), ("b", "yeah"), ("a", "right then"), ("b", "go on"), ("a", "okay")),
            "shall we yeah right then go on okay",
            "a quick exchange, nobody holding the floor: every word of it",
        )
        self.assertEqual(
            captioned(
                ("a", "a long sentence that holds the floor here"),
                ("b", "um yeah"),
                ("a", "and on it goes for a while"),
            ),
            "a long sentence that holds the floor here and on it goes for a while",
            "fillers are not captioned",
        )

    def test_the_render_heard_again_at_a_join(self):
        """listen.py's comparison: the words beside a cut are heard, a near spelling counts, small words are not
        judged, and four words in a row of what was cut are the cut still there."""
        eplib = sys.modules["eplib"]
        must = "told you that, Jim, because of the wonderful".split()
        kept = "I haven't actually told you that, Jim, because of the wonderful Sam Thomson from Chelsea".split()
        cut = "I've just incorporated my mum's middle name into my professional name".split()
        heard = "I haven't actually told you that, Jim. Because of the wonderful Sam Thompson from Chelsea".split()
        self.assertEqual(eplib.heard_at(must, kept, cut, heard), ([], False))
        self.assertEqual(eplib.heard_at(["cloning", "voices"], kept, [], "AI cloning. Yeah.".split())[0], ["voices"])
        self.assertEqual(eplib.heard_at(["Thomson"], kept, [], "Sam Thompson".split())[0], [])
        back = heard + "I've just incorporated my mum's middle name".split()
        self.assertTrue(eplib.heard_at(must, kept, cut, back)[1])
        self.assertFalse(eplib.heard_at(must, kept, kept[:6], heard)[1], "the kept words say the same four")

    def test_a_wrapped_cue_keeps_its_case(self):
        """The issue's five: each sat at the start of a cue, and the cue took a capital of its own."""
        for line, pause in (
            ("people are at the moment. But we want to", 4),
            ("my background is sort of started off", 4),
            ("the software development sector for over a decade", 3),
            ("my own startup called GrayDrive where", 3),
            ("really there because that was me", 2),
        ):
            bodies = self.published(self.said(line, pause_before=(pause,)))
            self.assertEqual(len(bodies), 2, "the pause closes a cue")
            self.assertEqual(" ".join(bodies), line[0].upper() + line[1:])

    def test_a_new_speaker_opens_with_a_capital(self):
        words = self.said("that was it", spk="a") + self.said("and then we left", spk="b", start=2.0)
        self.assertEqual(self.published(words), ["That was it", "And then we left"])

    def test_a_name_at_a_cue_start_keeps_its_capital(self):
        """Whisper wrote it in lower case here and with its capital elsewhere; the cue's capital was right."""
        words = self.said("I am working with james on this with James", pause_before=(4,))
        self.assertEqual(self.published(words), ["I am working with", "James on this with James"])

    def test_another_speakers_stop_is_not_carried(self):
        """Someone's "mm-hmm." under a sentence, at any gap: the speaker runs on."""
        for gap in (0.05, 1.4):
            before = self.said("at the", spk="a")
            filler = [{"w": "Mm.", "t0": 0.7, "t1": 0.9, "spk": "b"}]
            after = self.said("moment we", spk="a", start=before[-1]["t1"] + gap)
            self.assertEqual(self.text(before + filler + after), "At the moment we")

    def test_a_real_break_after_a_filler_keeps_its_stop_and_capital(self):
        words = self.said("that was done um. so then we left")
        self.assertEqual(self.text(words), "That was done. So then we left")

    def test_a_kept_stop_keeps_its_capital(self):
        self.assertEqual(self.text(self.said("we left. then it rained")), "We left. Then it rained")

    def test_whispers_capital_on_a_common_word_goes(self):
        self.assertEqual(self.text(self.said("and And so So, because Because")), "And and so so, because because")
        self.assertEqual(
            self.text(self.said("it was SO good")), "It was SO good", "all capitals are not a sentence start"
        )

    def test_a_new_speakers_common_word_keeps_its_capital(self):
        words = self.said("well then", spk="a") + self.said("So we did", spk="b", start=1.0)
        self.assertEqual(self.text(words), "Well then So we did")

    def test_proper_nouns_survive(self):
        line = "we use Claude and Riverside at GradeDrive with Linear and Python in London on Monday for AI"
        self.assertEqual(self.text(self.said(line)), line[0].upper() + line[1:])
        self.assertEqual(self.published(self.said(line, pause_before=(4,)))[-1].split()[0], "Riverside")

    def test_i_is_capitalised(self):
        self.assertEqual(self.text(self.said("so i think i've seen it")), "So I think I've seen it")

    def test_times_and_words_stand(self):
        words = self.said("that was um. done uh with And it") + [{"w": "Mm.", "t0": 9.0, "t1": 9.1, "spk": "b"}]
        given = json.loads(json.dumps(words))
        got = self.tidy(words)
        self.assertEqual(words, given, "a pure function of its input")
        kept = [w for w in given if w["w"].strip(".") not in ("um", "uh", "Mm")]
        self.assertEqual([(w["t0"], w["t1"], w["spk"]) for w in got], [(w["t0"], w["t1"], w["spk"]) for w in kept])


class VoiceRoundsTest(unittest.TestCase):
    """The listening rounds for Seymour's voice on the site (tools/voicerounds.py, AGE-173): every sound a
    round names is in public/ and is what a page plays. No audio is made and nothing is written."""

    @classmethod
    def setUpClass(cls):
        root = pathlib.Path(__file__).resolve().parent.parent
        spec = importlib.util.spec_from_file_location("tools_voicerounds", root / "tools" / "voicerounds.py")
        cls.vr = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.vr)

    def test_every_sound_a_round_names_is_on_the_site(self):
        names = self.vr.samples()
        self.assertGreater(len(names), 0)
        missing = [n for n in names if not (self.vr.SOUNDS / f"{n}.mp3").is_file()]
        self.assertEqual(missing, [], "run tools/voicerounds.py --audio and commit what it makes")
        unused = sorted(p.stem for p in self.vr.SOUNDS.glob("*.mp3") if p.stem not in names)
        self.assertEqual(unused, [], "a sound in public/ that no round plays")

    def test_each_round_page_plays_its_sounds_and_no_others(self):
        for r in self.vr.ROUNDS:
            page = (self.vr.PAGES / r["slug"] / "index.html").read_text(encoding="utf-8")
            want = sorted(
                name
                for sec in r["sections"]
                for g in sec.get("sets", ())
                for x in g["samples"]
                for _, name, _ in x["plays"]
            )
            got = sorted(re.findall(r'<source src="/media/audio/seymour-voice/([^"]+)\.mp3"', page))
            self.assertEqual(got, want, f"{r['slug']}: run tools/voicerounds.py and commit what it writes")

    def test_a_player_fetches_nothing_until_pressed_and_no_page_carries_script_of_its_own(self):
        for r in self.vr.ROUNDS:
            page = (self.vr.PAGES / r["slug"] / "index.html").read_text(encoding="utf-8")
            self.assertEqual(page.count("<audio "), page.count('<audio controls preload="none">'))
            self.assertNotIn("style=", page.split("</head>", 1)[1])
            self.assertEqual(re.findall(r"<script[^>]*>", page), ['<script src="/assets/eye.js" defer>'])


if __name__ == "__main__":
    unittest.main(verbosity=1)
