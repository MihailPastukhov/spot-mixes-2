import json
import os
import time

import pytest

import automation as a
from test_automation import BASE, FakeGitHub


@pytest.fixture
def fam(monkeypatch, tmp_path):
    fake = FakeGitHub()
    monkeypatch.setattr(a, "gh", fake.gh)
    monkeypatch.setattr(a, "set_secret", fake.set_secret)
    monkeypatch.setattr(a, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(a, "ORIG", tmp_path / "orig")
    monkeypatch.setattr(a, "LOGIN_MISSING", tmp_path / "login-missing")
    monkeypatch.setattr(a, "REPO", "me/repo")
    monkeypatch.setattr(a, "OWNER", "me")
    family = tmp_path / "family.json"
    family.write_text(json.dumps({"members": [{"id": "anna", "name": "Аня"}, {"id": "oleg"}]}))
    monkeypatch.setattr(a, "FAMILY_FILE", family)
    monkeypatch.setenv("SPOTIPY_CLIENT_ID", "cid")
    monkeypatch.setenv("GH_PAT", "pat")
    monkeypatch.delenv("MEMBER", raising=False)
    monkeypatch.delenv("TOKEN_CACHE", raising=False)
    fake.family = family
    return fake


def tok(**extra):
    return json.dumps({**BASE, "authorized_at": int(time.time()), **extra})


def test_secret_names():
    assert a.secret_name("") == "SPOTIFY_TOKEN_CACHE"
    assert a.secret_name("anna") == "SPOTIFY_TOKEN_CACHE_ANNA"
    assert a.member_from_secret("SPOTIFY_TOKEN_CACHE_ANNA") == "anna"
    assert a.member_from_secret("SPOTIFY_TOKEN_CACHE") == ""
    assert a.member_from_secret("GH_PAT") is None


def test_issue_keys_stay_compatible_for_owner():
    assert a.issue_key("mix-failed", "", "liked") == "mix-failed-liked"
    assert a.issue_key("mix-failed", "anna", "both") == "mix-failed-anna-both"


def test_family_names(fam):
    assert a.display_name("anna") == "Аня"
    assert a.display_name("oleg") == "oleg"
    assert a.display_name("") == "вы"


@pytest.mark.parametrize("content", ['{"members":[{"id":"Bad Name"}]}',
                                     '{"members":[{"id":"x"},{"id":"x"}]}'])
def test_family_file_validation(fam, content):
    fam.family.write_text(content)
    with pytest.raises(SystemExit):
        a.load_family()


def test_family_matrix(fam, monkeypatch, tmp_path):
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    assert a.cmd_family_matrix() == 0
    lines = dict(line.split("=", 1) for line in out.read_text().splitlines())
    assert [m["id"] for m in json.loads(lines["matrix"])] == ["anna", "oleg"]
    assert lines["count"] == "2"


def test_family_matrix_single_member(fam, monkeypatch, tmp_path):
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setenv("ONLY_MEMBER", "oleg")
    a.cmd_family_matrix()
    assert '"oleg"' in out.read_text() and "count=1" in out.read_text()
    monkeypatch.setenv("ONLY_MEMBER", "nobody")
    assert a.cmd_family_matrix() == 1


def test_empty_family_gives_no_jobs(fam, monkeypatch, tmp_path):
    fam.family.write_text('{"members": []}')
    out = tmp_path / "out"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    a.cmd_family_matrix()
    assert "count=0" in out.read_text()


def test_member_restore_and_save_use_member_secret(fam, monkeypatch):
    monkeypatch.setenv("MEMBER", "anna")
    monkeypatch.setenv("TOKEN_CACHE", tok(user_id="anna_id"))
    assert a.cmd_restore() == 0
    a.CACHE.write_text(json.dumps({**BASE, "refresh_token": "R2"}))
    assert a.cmd_save() == 0
    assert fam.secret_name == "SPOTIFY_TOKEN_CACHE_ANNA"
    assert fam.secret["user_id"] == "anna_id"


def _relogin(monkeypatch, member, me, secrets):
    monkeypatch.setenv("MEMBER", member)
    monkeypatch.setenv("REDIRECT_URL", "http://127.0.0.1:8888/callback?code=XYZ")
    monkeypatch.setenv("ALL_SECRETS", json.dumps(secrets))
    monkeypatch.setattr(a, "http", lambda *args, **kw: (200, {}, {**BASE, "refresh_token": "NEW"}))
    monkeypatch.setattr(a, "spotify_me", lambda token: me)
    return a.cmd_relogin()


def test_member_relogin_saves_member_secret(fam, monkeypatch):
    rc = _relogin(monkeypatch, "anna", {"id": "anna_id", "display_name": "Anna"},
                  {"SPOTIFY_TOKEN_CACHE": tok(user_id="owner_id"), "GH_PAT": "x"})
    assert rc == 0
    assert fam.secret_name == "SPOTIFY_TOKEN_CACHE_ANNA"
    assert fam.secret["user_id"] == "anna_id" and fam.secret["authorized_at"] > 0


def test_member_relogin_refuses_owners_account(fam, monkeypatch):
    rc = _relogin(monkeypatch, "anna", {"id": "owner_id", "display_name": "Owner"},
                  {"SPOTIFY_TOKEN_CACHE": tok(user_id="owner_id")})
    assert rc == 1 and fam.secret is None


def test_owner_relogin_with_same_account_is_fine(fam, monkeypatch):
    rc = _relogin(monkeypatch, "", {"id": "owner_id", "display_name": "Owner"},
                  {"SPOTIFY_TOKEN_CACHE": tok(user_id="owner_id")})
    assert rc == 0 and fam.secret_name == "SPOTIFY_TOKEN_CACHE"


def test_relogin_unknown_member(fam, monkeypatch):
    assert _relogin(monkeypatch, "nobody", None, {}) == 1


def test_member_link_issue_mentions_user_management(fam, monkeypatch):
    monkeypatch.setenv("MEMBER", "anna")
    monkeypatch.setenv("REDIRECT_URL", "")
    assert a.cmd_relogin() == 0
    body = next(iter(fam.issues.values()))
    assert "User Management" in body and "Аня" in body and "`anna`" in body


def test_health_covers_owner_members_and_missing_logins(fam, monkeypatch):
    old = int(time.time()) - 160 * 86400  # 22 days left
    monkeypatch.setenv("ALL_SECRETS", json.dumps({
        "SPOTIFY_TOKEN_CACHE": tok(),
        "SPOTIFY_TOKEN_CACHE_ANNA": json.dumps({**BASE, "authorized_at": old}),
        "GITHUB_TOKEN": "ghs_x",
    }))
    a.cmd_health()
    titles = [e[1] for e in fam.events if e[0] == "new"]
    assert any("(Аня): вход истекает" in t for t in titles)
    assert any("(oleg): нужно войти" in t for t in titles)
    assert not any(t.startswith("Spotify: ") for t in titles)  # owner is fine


def test_health_flags_missing_owner_login(fam, monkeypatch):
    monkeypatch.setenv("ALL_SECRETS", json.dumps({"GH_PAT": "x"}))
    fam.family.write_text('{"members": []}')
    a.cmd_health()
    assert any("вход не настроен" in e[1] for e in fam.events if e[0] == "new")


def test_failure_report_for_member(fam, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "run.log").write_text("HTTP 403 Forbidden")
    monkeypatch.setenv("MEMBER", "anna")
    monkeypatch.setenv("ARTIST_SOURCE", "both")
    monkeypatch.setenv("PLAYLIST_NAME", "Mix · Both")
    a.cmd_report_failure()
    body = next(iter(fam.issues.values()))
    assert "User Management" in body and "mix-failed-anna-both" in body


def test_quota_failure_is_recognised(fam, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(a, "LOGIN_MISSING", tmp_path / "missing")
    (tmp_path / "run.log").write_text(
        "Spotify Development Mode quota exceeded on GET /v1/artists/{artist_id}/albums (x).")
    monkeypatch.setenv("MEMBER", "anna")
    monkeypatch.setenv("ARTIST_SOURCE", "both")
    a.cmd_report_failure()
    body = next(iter(fam.issues.values()))
    assert "лимит запросов" in body and "Неизвестная" not in body


def test_missing_login_does_not_open_duplicate_issue(fam, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    marker = tmp_path / "missing"
    monkeypatch.setattr(a, "LOGIN_MISSING", marker)
    monkeypatch.setenv("MEMBER", "oleg")
    monkeypatch.setenv("TOKEN_CACHE", "")
    assert a.cmd_restore() == 1 and marker.exists()
    a.cmd_report_failure()
    assert fam.issues == {}


def test_failure_issue_login_link_has_client_id(fam, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(a, "LOGIN_MISSING", tmp_path / "missing")
    (tmp_path / "run.log").write_text("spotipy.oauth2.SpotifyOauthError: invalid_grant")
    monkeypatch.setenv("MEMBER", "anna")
    a.cmd_report_failure()
    assert "client_id=cid" in next(iter(fam.issues.values()))
