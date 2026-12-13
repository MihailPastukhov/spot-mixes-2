import json
import time

import pytest

import automation as a

SCOPE = ("playlist-modify-private playlist-modify-public playlist-read-collaborative "
         "playlist-read-private user-follow-read user-library-read")
BASE = {"access_token": "A", "refresh_token": "R1", "scope": SCOPE, "token_type": "Bearer"}


class FakeGitHub:
    """Minimal in-memory stand-in for the issues/secrets endpoints."""

    def __init__(self, pat_expiry="2099-01-01 00:00:00 UTC", pat_status=200):
        self.issues, self.events, self.secret = {}, [], None
        self.pat_expiry, self.pat_status = pat_expiry, pat_status

    def gh(self, method, path, data=None, token=None):
        if method == "GET" and "/issues?" in path:
            page = path.rsplit("page=", 1)[1]
            items = [{"number": n, "body": b, "html_url": f"#{n}"} for n, b in self.issues.items()]
            return 200, {}, items if page == "1" else []
        if method == "POST" and path.endswith("/issues"):
            n = max(self.issues, default=0) + 1
            self.issues[n] = data["body"]
            self.events.append(("new", data["title"]))
            return 201, {}, {"html_url": f"#{n}"}
        if method == "POST" and path.endswith("/comments"):
            self.events.append(("comment", data["body"]))
            return 201, {}, {}
        if method == "PATCH":
            n = int(path.rsplit("/", 1)[1])
            if data.get("state") == "closed":
                self.issues.pop(n)
                self.events.append(("close", n))
            else:
                self.issues[n] = data["body"]
                self.events.append(("edit", data["title"]))
            return 200, {}, {}
        if "public-key" in path:
            headers = {"github-authentication-token-expiration": self.pat_expiry} if self.pat_expiry else {}
            return self.pat_status, headers, {}
        return 200, {}, {}

    def set_secret(self, name, value):
        import os
        if not os.environ.get("GH_PAT"):
            return False
        self.secret_name = name
        self.secret = json.loads(value)
        return True


@pytest.fixture
def gh(monkeypatch, tmp_path):
    fake = FakeGitHub()
    monkeypatch.setattr(a, "gh", fake.gh)
    monkeypatch.setattr(a, "set_secret", fake.set_secret)
    monkeypatch.setattr(a, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(a, "ORIG", tmp_path / "orig")
    monkeypatch.setattr(a, "LOGIN_MISSING", tmp_path / "login-missing")
    monkeypatch.setattr(a, "REPO", "me/repo")
    monkeypatch.setattr(a, "OWNER", "me")
    monkeypatch.setenv("SPOTIPY_CLIENT_ID", "cid")
    monkeypatch.setenv("GH_PAT", "pat")
    monkeypatch.delenv("ALL_SECRETS", raising=False)
    monkeypatch.delenv("MEMBER", raising=False)
    monkeypatch.setattr(a, "spotify_me", lambda token: {"id": "owner_id", "display_name": "Owner"})
    monkeypatch.setattr(a, "FAMILY_FILE", tmp_path / "family.json")
    return fake


def test_required_scopes_match_script():
    assert a.required_scopes() == set(SCOPE.split())


@pytest.mark.parametrize("raw", ["", "nope", json.dumps({**BASE, "refresh_token": ""}),
                                 json.dumps({**BASE, "scope": "user-follow-read"})])
def test_restore_rejects_bad_tokens(gh, monkeypatch, raw):
    monkeypatch.setenv("TOKEN_CACHE", raw)
    assert a.cmd_restore() == 1


def test_restore_accepts_bom(gh, monkeypatch):
    monkeypatch.setenv("TOKEN_CACHE", "﻿" + json.dumps(BASE))
    assert a.cmd_restore() == 0
    assert json.loads(a.CACHE.read_text())["expires_at"] == 0


def test_save_backfills_login_date(gh, monkeypatch):
    monkeypatch.setenv("TOKEN_CACHE", json.dumps(BASE))
    a.cmd_restore()
    assert a.cmd_save() == 0
    assert gh.secret["authorized_at"] > 0


def test_save_keeps_login_date_when_token_rotates(gh, monkeypatch):
    monkeypatch.setenv("TOKEN_CACHE", json.dumps({**BASE, "authorized_at": 111}))
    a.cmd_restore()
    # spotipy rewrites the cache on refresh and drops unknown keys
    a.CACHE.write_text(json.dumps({**BASE, "refresh_token": "R2"}))
    assert a.cmd_save() == 0
    assert gh.secret["refresh_token"] == "R2"
    assert gh.secret["authorized_at"] == 111


def test_save_backfills_spotify_account(gh, monkeypatch):
    monkeypatch.setenv("TOKEN_CACHE", json.dumps({**BASE, "authorized_at": 111}))
    a.cmd_restore()
    assert a.cmd_save() == 0
    assert gh.secret["user_id"] == "owner_id" and gh.secret["authorized_at"] == 111


def test_save_unchanged_token_is_noop(gh, monkeypatch):
    monkeypatch.setenv("TOKEN_CACHE", json.dumps({**BASE, "authorized_at": 111, "user_id": "owner_id"}))
    a.cmd_restore()
    assert a.cmd_save() == 0
    assert gh.secret is None


def test_rotated_token_without_pat_fails_loudly(gh, monkeypatch):
    monkeypatch.setenv("TOKEN_CACHE", json.dumps({**BASE, "authorized_at": 111}))
    a.cmd_restore()
    monkeypatch.delenv("GH_PAT")
    a.CACHE.write_text(json.dumps({**BASE, "refresh_token": "R3"}))
    assert a.cmd_save() == 1


def _health_at_age(gh, monkeypatch, days):
    monkeypatch.setenv("TOKEN_CACHE", json.dumps({**BASE, "authorized_at": int(time.time()) - days * 86400}))
    gh.events.clear()
    a.cmd_health()
    return gh.events


def test_health_reminder_timeline(gh, monkeypatch):
    assert _health_at_age(gh, monkeypatch, 10) == []
    assert _health_at_age(gh, monkeypatch, 152)[0][0] == "new"          # 30 days left
    assert [e[0] for e in _health_at_age(gh, monkeypatch, 160)] == ["edit"]  # silent update
    assert [e[0] for e in _health_at_age(gh, monkeypatch, 168)] == ["edit", "comment"]  # 14 days
    events = _health_at_age(gh, monkeypatch, 190)
    assert "истёк" in events[0][1] and events[1][0] == "comment"
    assert [e[0] for e in _health_at_age(gh, monkeypatch, 1)] == ["comment", "close"]  # after re-login


def test_health_flags_expiring_pat(gh, monkeypatch):
    gh.pat_expiry = time.strftime("%Y-%m-%d 00:00:00 UTC", time.gmtime(time.time() + 10 * 86400))
    events = _health_at_age(gh, monkeypatch, 1)
    assert events and "GH_PAT" in events[0][1]


def test_health_flags_missing_pat(gh, monkeypatch):
    monkeypatch.delenv("GH_PAT")
    events = _health_at_age(gh, monkeypatch, 1)
    assert events and "GH_PAT" in events[0][1]


@pytest.mark.parametrize("url", ["garbage", "http://127.0.0.1:8888/callback?error=access_denied"])
def test_relogin_rejects_bad_address(gh, monkeypatch, url):
    monkeypatch.setenv("REDIRECT_URL", url)
    assert a.cmd_relogin() == 1


def test_relogin_without_address_posts_link(gh, monkeypatch):
    monkeypatch.setenv("REDIRECT_URL", "")
    assert a.cmd_relogin() == 0
    body = next(iter(gh.issues.values()))
    assert "accounts.spotify.com/authorize" in body and "show_dialog=true" in body


def test_relogin_exchanges_code(gh, monkeypatch):
    monkeypatch.setenv("REDIRECT_URL", "http://127.0.0.1:8888/callback?code=XYZ")
    seen = {}

    def fake_http(method, url, token=None, data=None, headers=None, form=False):
        seen.update(data)
        return 200, {}, {**BASE, "refresh_token": "NEW", "expires_in": 3600}

    monkeypatch.setattr(a, "http", fake_http)
    assert a.cmd_relogin() == 0
    assert seen["code"] == "XYZ"
    assert gh.secret["refresh_token"] == "NEW" and gh.secret["authorized_at"] > 0
