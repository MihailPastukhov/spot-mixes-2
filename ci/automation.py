"""
GitHub Actions helpers for spot-mixes: Spotify token handling, re-login and
health checks. Standard library only, so it runs on any runner without setup.

Every command works for the owner (MEMBER empty) or for a family member
(MEMBER=anna). Each person has their own token secret:
SPOTIFY_TOKEN_CACHE for the owner, SPOTIFY_TOKEN_CACHE_ANNA for anna.

Commands (run from the repository root):
    restore         token secret -> ~/.spotify-dna-cache (validated)
    save            write a rotated refresh token / login info back (needs GH_PAT)
    relogin         no REDIRECT_URL: open an issue with the login link
                    with REDIRECT_URL:  exchange the code and store a new token
    health          warn (issues + email) before any Spotify login or GH_PAT expires
    report-failure  open/update an issue for a failed mix run
    report-success  close the failure issue for a mix
    family-matrix   write the family members to $GITHUB_OUTPUT as a job matrix
"""

import base64
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

# Spotify: refresh tokens expire 6 months after the user authorized the app.
LOGIN_LIFETIME_DAYS = 182
WARN_DAYS = 30
NOTIFY_DAYS = {30, 14, 7, 3, 2, 1}

CACHE = Path.home() / ".spotify-dna-cache"
LOGIN_MISSING = Path.home() / ".spotify-login-missing"
ORIG = Path.home() / ".spotify-dna-cache.orig"
REDIRECT_URI = "http://127.0.0.1:8888/callback"
SECRET_PREFIX = "SPOTIFY_TOKEN_CACHE"
FAMILY_FILE = Path("family.json")
MEMBER_ID = re.compile(r"^[a-z][a-z0-9_]{0,19}$")
SOURCES = ("liked", "followed", "both")

REPO = os.environ.get("GITHUB_REPOSITORY", "")
OWNER = os.environ.get("GITHUB_REPOSITORY_OWNER", "")
SERVER = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
API = os.environ.get("GITHUB_API_URL", "https://api.github.com")
REPO_URL = f"{SERVER}/{REPO}"
RELOGIN_URL = f"{REPO_URL}/actions/workflows/relogin.yml"
PAT_URL = "https://github.com/settings/personal-access-tokens/new"
DASHBOARD_URL = "https://developer.spotify.com/dashboard"


# ---------------------------------------------------------------- utilities

def log(msg):
    print(msg, flush=True)


def error(msg):
    print(f"::error::{msg}", flush=True)


def warning(msg):
    print(f"::warning::{msg}", flush=True)


def mask(value):
    if value:
        print(f"::add-mask::{value}", flush=True)


def now():
    return int(time.time())


def fmt_date(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%d.%m.%Y")


def required_scopes():
    """Reads SCOPES from spotify_dna.py so the two never drift apart."""
    text = (Path(__file__).resolve().parent.parent / "spotify_dna.py").read_text(encoding="utf-8")
    block = re.search(r"SCOPES\s*=\s*\((.*?)\)", text, re.S).group(1)
    return set(" ".join(re.findall(r'"([^"]*)"', block)).split())


def load_token(raw):
    tok = json.loads(raw.lstrip("﻿"))
    if not isinstance(tok, dict):
        raise ValueError("not a JSON object")
    return tok


def days_left(tok):
    at = tok.get("authorized_at")
    if not at:
        return None
    return LOGIN_LIFETIME_DAYS - (now() - int(at)) // 86400


# ------------------------------------------------------------------ people

def current_member():
    member = os.environ.get("MEMBER", "").strip().lower()
    if member and not MEMBER_ID.match(member):
        raise SystemExit(f"Bad member id '{member}': use a-z, 0-9, _ (max 20), starting with a letter.")
    return member


def secret_name(member):
    return f"{SECRET_PREFIX}_{member.upper()}" if member else SECRET_PREFIX


def member_from_secret(name):
    """SPOTIFY_TOKEN_CACHE -> '' ; SPOTIFY_TOKEN_CACHE_ANNA -> 'anna'; else None."""
    if name == SECRET_PREFIX:
        return ""
    if name.startswith(SECRET_PREFIX + "_"):
        return name[len(SECRET_PREFIX) + 1:].lower()
    return None


def load_family():
    """[{'id': 'anna', 'name': 'Аня'}, ...] from family.json (empty if absent)."""
    if not FAMILY_FILE.exists():
        return []
    data = json.loads(FAMILY_FILE.read_text(encoding="utf-8"))
    members = []
    for entry in data.get("members", []):
        member_id = str(entry.get("id", "")).strip().lower()
        if not MEMBER_ID.match(member_id):
            raise SystemExit(f"family.json: bad id '{member_id}' (use a-z, 0-9, _).")
        members.append({"id": member_id, "name": entry.get("name") or member_id})
    if len({m["id"] for m in members}) != len(members):
        raise SystemExit("family.json: duplicate ids.")
    return members


def display_name(member):
    if not member:
        return "вы"
    for m in load_family():
        if m["id"] == member:
            return m["name"]
    return member


def all_tokens():
    """{member: raw token JSON} from ALL_SECRETS (toJSON(secrets)) or TOKEN_CACHE."""
    tokens = {}
    raw_all = os.environ.get("ALL_SECRETS", "").strip()
    if raw_all:
        for name, value in json.loads(raw_all).items():
            member = member_from_secret(name.upper())
            if member is not None:
                tokens[member] = value
    elif "TOKEN_CACHE" in os.environ:
        tokens[current_member()] = os.environ["TOKEN_CACHE"]
    return tokens


def issue_key(kind, member, source=None):
    """Issue keys stay as before for the owner, get the member id otherwise."""
    parts = [kind] + ([member] if member else []) + ([source] if source else [])
    return "-".join(parts)


# -------------------------------------------------------------------- http

def http(method, url, token=None, data=None, headers=None, form=False):
    """Returns (status, headers, parsed JSON or text)."""
    hdrs = {"Accept": "application/vnd.github+json", "User-Agent": "spot-mixes"}
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    hdrs.update(headers or {})
    body = None
    if data is not None:
        if form:
            body = urllib.parse.urlencode(data).encode()
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        else:
            body = json.dumps(data).encode()
            hdrs["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=body, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw, status, rh = resp.read(), resp.status, dict(resp.headers)
    except urllib.error.HTTPError as e:
        raw, status, rh = e.read(), e.code, dict(e.headers)
    try:
        payload = json.loads(raw) if raw else None
    except ValueError:
        payload = raw.decode(errors="replace")
    return status, {k.lower(): v for k, v in rh.items()}, payload


def gh(method, path, data=None, token=None):
    return http(method, f"{API}{path}", token or os.environ.get("GITHUB_TOKEN"), data)


def spotify_me(access_token):
    """{'id', 'display_name'} for an access token, or None."""
    status, _, data = http("GET", "https://api.spotify.com/v1/me", access_token,
                           headers={"Accept": "application/json"})
    return data if status == 200 and isinstance(data, dict) and data.get("id") else None


def set_secret(name, value):
    """Stores a token secret using GH_PAT. Returns True on success."""
    pat = os.environ.get("GH_PAT", "").strip()
    if not pat:
        return False
    result = subprocess.run(
        ["gh", "secret", "set", name, "--repo", REPO],
        input=value, text=True, capture_output=True,
        env={**os.environ, "GH_TOKEN": pat},
    )
    if result.returncode != 0:
        error(f"Could not update {name} with GH_PAT: {result.stderr.strip()}")
        return False
    return True


# ------------------------------------------------------------------ issues

def _marker(key):
    return f"<!-- spot-mixes:{key} -->"


def find_issue(key):
    page = 1
    while True:
        status, _, items = gh("GET", f"/repos/{REPO}/issues?state=open&per_page=100&page={page}")
        if status != 200 or not items:
            return None
        for issue in items:
            if _marker(key) in (issue.get("body") or ""):
                return issue
        page += 1


def upsert_issue(key, title, body, comment=None):
    """Creates the issue, or comments on the open one (comments send an email)."""
    mention = f"@{OWNER}" if OWNER else ""
    issue = find_issue(key)
    full_body = f"{mention}\n\n{body}\n\n{_marker(key)}"
    if issue is None:
        status, _, data = gh("POST", f"/repos/{REPO}/issues", {"title": title, "body": full_body})
        if status >= 300:
            error(f"Could not create issue '{title}': {status} {data}")
        else:
            log(f"Opened issue: {data.get('html_url')}")
        return
    gh("PATCH", f"/repos/{REPO}/issues/{issue['number']}", {"title": title, "body": full_body})
    if comment:
        gh("POST", f"/repos/{REPO}/issues/{issue['number']}/comments", {"body": f"{mention} {comment}"})
    log(f"Updated issue: {issue.get('html_url')}")


def close_issue(key, comment):
    issue = find_issue(key)
    if issue is None:
        return
    gh("POST", f"/repos/{REPO}/issues/{issue['number']}/comments", {"body": comment})
    gh("PATCH", f"/repos/{REPO}/issues/{issue['number']}", {"state": "closed"})
    log(f"Closed issue: {issue.get('html_url')}")


def authorize_url():
    client_id = os.environ.get("SPOTIPY_CLIENT_ID", "").strip()
    query = urllib.parse.urlencode({
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": REDIRECT_URI,
        "scope": " ".join(sorted(required_scopes())),
        "show_dialog": "true",
    })
    return f"https://accounts.spotify.com/authorize?{query}"


def relogin_instructions(member=""):
    link = f"**[Войти в Spotify]({authorize_url()})**"
    run = (f"**[Re-login to Spotify]({RELOGIN_URL})** → **Run workflow**"
           + (f", в поле **member** впишите `{member}`" if member else "")
           + ", в поле адреса вставьте адрес и запустите.")
    tail = ("Адрес одноразовый и действует несколько минут — если запуск упадёт с `invalid_grant`, "
            "начните сначала.\nЗадача закроется сама, когда вход обновится.")
    if not member:
        return (
            "### Как обновить вход (с телефона, ~1 минута)\n\n"
            f"1. Откройте ссылку и нажмите «Согласен»:\n   {link}\n"
            "2. Страница после этого **не откроется** — так и должно быть. "
            "Скопируйте **весь адрес** из адресной строки (`http://127.0.0.1:8888/callback?code=...`).\n"
            f"3. Откройте {run}\n\n{tail}"
        )
    name = display_name(member)
    return (
        f"### Как войти за {name} (~2 минуты, вместе с {name})\n\n"
        f"0. Один раз: в [Spotify Dashboard]({DASHBOARD_URL}) → ваше приложение → **Settings → User Management** "
        f"добавьте {name} (имя и email Spotify-аккаунта).\n"
        f"1. Перешлите {name} эту ссылку. Открыть её нужно **на телефоне/в браузере, где {name} вошёл(ла) в свой "
        f"Spotify**, и нажать «Согласен»:\n   {link}\n"
        f"2. Страница **не откроется** — так и должно быть. Пусть {name} скопирует **весь адрес** "
        "из адресной строки и сразу пришлёт вам.\n"
        f"3. Откройте {run}\n\n{tail}"
    )


# ---------------------------------------------------------------- commands

def cmd_restore():
    member = current_member()
    name = secret_name(member)
    raw = os.environ.get("TOKEN_CACHE", "")
    if not raw.strip():
        LOGIN_MISSING.write_text(name)
        error(f"Secret {name} is missing. Run 'Re-login to Spotify'"
              + (f" with member={member}." if member else "."))
        return 1
    try:
        tok = load_token(raw)
    except Exception as e:
        error(f"{name} is not valid JSON ({e}). Run the 'Re-login to Spotify' workflow.")
        return 1
    mask(tok.get("access_token"))
    mask(tok.get("refresh_token"))
    if not tok.get("refresh_token"):
        error(f"{name} has no refresh_token. Run the 'Re-login to Spotify' workflow.")
        return 1
    missing = required_scopes() - set(str(tok.get("scope", "")).split())
    if missing:
        error(f"Login is missing permissions ({' '.join(sorted(missing))}). "
              "Run the 'Re-login to Spotify' workflow.")
        return 1
    tok.setdefault("expires_at", 0)
    CACHE.write_text(json.dumps(tok))
    ORIG.write_text(json.dumps(tok))
    left = days_left(tok)
    if left is None:
        log("Login date unknown yet; it will be recorded after this run.")
    else:
        log(f"Spotify login valid for about {left} more day(s).")
    return 0


def cmd_save():
    if not CACHE.exists() or not ORIG.exists():
        log("Nothing to save.")
        return 0
    member = current_member()
    name = secret_name(member)
    orig = load_token(ORIG.read_text())
    cur = load_token(CACHE.read_text())
    mask(cur.get("access_token"))
    mask(cur.get("refresh_token"))

    rotated = cur.get("refresh_token") and cur.get("refresh_token") != orig.get("refresh_token")
    backfill = not orig.get("authorized_at") or not orig.get("user_id")
    if not rotated and not backfill:
        log("Token unchanged; secret left as is.")
        return 0

    # spotipy drops unknown keys when it refreshes; carry our extras over.
    cur["authorized_at"] = orig.get("authorized_at") or now()
    if not cur.get("refresh_token"):
        cur["refresh_token"] = orig["refresh_token"]
    for key in ("user_id", "display_name"):
        if orig.get(key):
            cur[key] = orig[key]
    if not cur.get("user_id") and cur.get("access_token"):
        me = spotify_me(cur["access_token"])
        if me:
            cur["user_id"], cur["display_name"] = me["id"], me.get("display_name") or me["id"]

    if set_secret(name, json.dumps(cur)):
        log("Saved " + ("rotated refresh token" if rotated else "login info") + f" to {name}.")
        return 0
    if rotated:
        error("Spotify issued a new refresh token but GH_PAT is missing or invalid, so it was "
              "not saved. The next run will likely fail. Add GH_PAT (see README).")
        return 1
    warning("GH_PAT is not set, so login info was not recorded. See README.")
    return 0


def _account_in_use(user_id, member):
    """Name of another person whose token belongs to the same Spotify account, if any."""
    for other, raw in all_tokens().items():
        if other == member:
            continue
        try:
            if load_token(raw).get("user_id") == user_id:
                return display_name(other)
        except Exception:
            continue
    return None


def cmd_relogin():
    member = current_member()
    name = secret_name(member)
    url = os.environ.get("REDIRECT_URL", "").strip()
    if not os.environ.get("SPOTIPY_CLIENT_ID", "").strip():
        error("Secret SPOTIPY_CLIENT_ID is missing.")
        return 1
    if member and member not in {m["id"] for m in load_family()}:
        error(f"'{member}' is not in family.json. Add them there first.")
        return 1
    if not url:
        who = f" — {display_name(member)}" if member else ""
        upsert_issue(
            issue_key("spotify-login-link", member),
            f"Spotify: ссылка для входа{who}",
            relogin_instructions(member),
            comment="Вот ссылка для входа (см. выше).",
        )
        log("Login link posted to an issue; check your email / GitHub notifications.")
        return 0

    match = re.search(r"[?&]code=([^&#\s]+)", url)
    if not match:
        err = re.search(r"[?&]error=([^&#\s]+)", url)
        error(f"Spotify returned an error: {err.group(1)}" if err else
              "No code= found in the address. Paste the whole address from the browser.")
        return 1
    code = urllib.parse.unquote(match.group(1))
    mask(code)

    client_id = os.environ["SPOTIPY_CLIENT_ID"].strip()
    secret = os.environ.get("SPOTIPY_CLIENT_SECRET", "").strip()
    basic = base64.b64encode(f"{client_id}:{secret}".encode()).decode()
    status, _, data = http(
        "POST", "https://accounts.spotify.com/api/token",
        data={"grant_type": "authorization_code", "code": code, "redirect_uri": REDIRECT_URI},
        headers={"Authorization": f"Basic {basic}", "Accept": "application/json"},
        form=True,
    )
    if status != 200 or not isinstance(data, dict) or "refresh_token" not in data:
        detail = (data.get("error_description") or data.get("error")) if isinstance(data, dict) else data
        error(f"Spotify refused the code ({status}: {detail}). The address is single-use and "
              "expires within minutes — get a fresh one and run again.")
        return 1
    mask(data.get("access_token"))
    mask(data.get("refresh_token"))

    missing = required_scopes() - set(str(data.get("scope", "")).split())
    if missing:
        error(f"Login is missing permissions: {' '.join(sorted(missing))}. Use the link from the issue.")
        return 1

    me = spotify_me(data["access_token"])
    if me is None and member:
        error("Spotify didn't say whose account this is. If this is a family member, check they are "
              "added in Spotify Dashboard → User Management, then try again.")
        return 1
    if me:
        data["user_id"], data["display_name"] = me["id"], me.get("display_name") or me["id"]
        clash = _account_in_use(me["id"], member)
        if clash:
            error(f"This is the Spotify account '{data['display_name']}', already used for "
                  f"'{clash}'. Log in with {display_name(member)}'s own account (on their phone).")
            return 1

    data["expires_at"] = now() + int(data.get("expires_in", 3600))
    data["authorized_at"] = now()
    if not set_secret(name, json.dumps(data)):
        error("Could not save the new login: GH_PAT is missing or invalid (see README).")
        return 1

    until = fmt_date(now() + LOGIN_LIFETIME_DAYS * 86400)
    who = data.get("display_name", "?")
    log(f"Saved {name} for Spotify account '{who}'. Valid until about {until}.")
    for key in (issue_key("spotify-login", member), issue_key("spotify-login-link", member)):
        close_issue(key, f"✅ Вход обновлён (аккаунт Spotify: **{who}**). "
                         f"Следующий раз — примерно до **{until}**.")
    for source in SOURCES:
        close_issue(issue_key("mix-failed", member, source),
                    "✅ Вход обновлён — следующая сборка должна пройти.")
    return 0


def check_spotify_login(member, raw):
    key = issue_key("spotify-login", member)
    who = "" if not member else f" ({display_name(member)})"
    try:
        tok = load_token(raw)
    except Exception:
        upsert_issue(key, f"Spotify{who}: вход не настроен или повреждён",
                     f"Секрет `{secret_name(member)}` пустой или повреждён.\n\n"
                     + relogin_instructions(member))
        return
    left = days_left(tok)
    if left is None:
        log(f"{secret_name(member)}: login date not recorded yet (set after the next mix run).")
        return
    until = fmt_date(int(tok["authorized_at"]) + LOGIN_LIFETIME_DAYS * 86400)
    log(f"{secret_name(member)}: ~{left} day(s) left (until ~{until}).")
    if left > WARN_DAYS:
        close_issue(key, "✅ Вход действителен, напоминание закрыто.")
        return
    if left <= 0:
        title = f"Spotify{who}: вход истёк — плейлисты не обновляются"
        comment = "Вход истёк. Обновите его по инструкции выше."
    else:
        title = f"Spotify{who}: вход истекает через {left} дн. (до {until})"
        comment = f"Осталось {left} дн." if left in NOTIFY_DAYS else None
    body = (f"Spotify требует повторного входа раз в 6 месяцев. "
            f"Текущий вход действует примерно до **{until}**.\n\n" + relogin_instructions(member))
    upsert_issue(key, title, body, comment=comment)


def check_family_logins(tokens):
    """Family members listed in family.json but never logged in."""
    for m in load_family():
        key = issue_key("spotify-login", m["id"])
        if m["id"] not in tokens:
            upsert_issue(key, f"Spotify ({m['name']}): нужно войти, чтобы появился микс",
                         f"{m['name']} есть в `family.json`, но ещё не вошёл(ла) в Spotify.\n\n"
                         + relogin_instructions(m["id"]))


def check_pat():
    pat = os.environ.get("GH_PAT", "").strip()
    how = (f"Создайте новый токен: **[Fine-grained token]({PAT_URL})** → Repository access: "
           f"Only select → `{REPO.split('/')[-1]}` → Permissions → **Secrets: Read and write** → "
           f"срок 1 год. Затем обновите секрет `GH_PAT` в "
           f"[настройках]({REPO_URL}/settings/secrets/actions).")
    if not pat:
        upsert_issue("gh-pat", "GitHub: не настроен секрет GH_PAT",
                     "Без `GH_PAT` обновление входа с телефона и автосохранение токена не работают.\n\n" + how)
        return
    status, headers, _ = gh("GET", f"/repos/{REPO}/actions/secrets/public-key", token=pat)
    if status == 401:
        upsert_issue("gh-pat", "GitHub: токен GH_PAT истёк или отозван",
                     "Автоматика не может обновлять вход в Spotify.\n\n" + how,
                     comment="GH_PAT не работает.")
        return
    if status != 200:
        upsert_issue("gh-pat", "GitHub: у GH_PAT нет права менять секреты",
                     f"Проверка вернула {status}.\n\n" + how)
        return
    exp = headers.get("github-authentication-token-expiration")
    if not exp:
        log("GH_PAT: no expiration.")
        close_issue("gh-pat", "✅ GH_PAT в порядке.")
        return
    exp_date = datetime.strptime(exp[:10], "%Y-%m-%d").replace(tzinfo=timezone.utc)
    left = (exp_date - datetime.now(timezone.utc)).days
    log(f"GH_PAT: ~{left} day(s) left (until {exp_date:%d.%m.%Y}).")
    if left > WARN_DAYS:
        close_issue("gh-pat", "✅ GH_PAT в порядке.")
        return
    upsert_issue("gh-pat", f"GitHub: токен GH_PAT истекает через {left} дн.",
                 f"Токен действует до **{exp_date:%d.%m.%Y}**.\n\n" + how,
                 comment=f"Осталось {left} дн." if left in NOTIFY_DAYS else None)


def cmd_health():
    tokens = all_tokens()
    if "" not in tokens:
        tokens[""] = ""  # owner must always have a login
    for member, raw in sorted(tokens.items()):
        check_spotify_login(member, raw)
    check_family_logins(tokens)
    check_pat()
    return 0


def cmd_report_failure():
    member = current_member()
    source = os.environ.get("ARTIST_SOURCE", "mix")
    playlist = os.environ.get("PLAYLIST_NAME", "mix")
    who = f" ({display_name(member)})" if member else ""
    run_url = f"{REPO_URL}/actions/runs/{os.environ.get('GITHUB_RUN_ID', '')}"
    log_text = Path("run.log").read_text(errors="replace") if Path("run.log").exists() else ""
    if LOGIN_MISSING.exists():
        # The login issue (opened by the Health check) already says what to do.
        log(f"{LOGIN_MISSING.read_text()} is missing; not opening a duplicate failure issue.")
        return 0
    lowered = log_text.lower()
    if not log_text:
        reason = "Не удалось восстановить вход в Spotify (сборка даже не началась)."
        fix = relogin_instructions(member)
    elif "invalid_grant" in log_text or "invalid_client" in log_text:
        reason = "Spotify не принял вход (истёк или отозван)."
        fix = relogin_instructions(member)
    elif "quota exceeded" in lowered or "quota_exceeded" in lowered:
        reason = "Закончился суточный лимит запросов Spotify (он общий на все миксы)."
        fix = ("Проходит само: лимит восстанавливается примерно за сутки, следующая попытка — "
               "по расписанию. Если повторяется каждый день, уменьшите `max_tracks` или "
               "`max_requests` в `nightly.yml`.")
    elif "429" in log_text or "rate limit" in lowered:
        reason = "Spotify временно ограничил запросы."
        fix = "Обычно проходит само — автоматический повтор будет через несколько часов."
    elif "403" in log_text and member:
        reason = f"Spotify не пускает аккаунт {display_name(member)} в приложение."
        fix = (f"Проверьте, что {display_name(member)} добавлен(а) в [Spotify Dashboard]({DASHBOARD_URL}) "
               "→ Settings → User Management.")
    else:
        reason = "Неизвестная ошибка."
        fix = f"Подробности в [логе запуска]({run_url})."
    upsert_issue(
        issue_key("mix-failed", member, source),
        f"Не обновился плейлист «{playlist}»{who}",
        f"**Причина:** {reason}\n\n{fix}\n\n[Лог последнего запуска]({run_url}). "
        "Плейлист остался в прежнем виде — слушать его можно.",
        comment=f"Снова ошибка: {reason} [Лог]({run_url})",
    )
    return 0


def cmd_report_success():
    member = current_member()
    source = os.environ.get("ARTIST_SOURCE", "mix")
    close_issue(issue_key("mix-failed", member, source), "✅ Плейлист снова обновился.")
    return 0


def cmd_family_matrix():
    """Writes `matrix` (JSON list of members) and `count` to $GITHUB_OUTPUT."""
    members = load_family()
    only = os.environ.get("ONLY_MEMBER", "").strip().lower()
    if only:
        members = [m for m in members if m["id"] == only]
        if not members:
            error(f"'{only}' is not in family.json.")
            return 1
    out = os.environ.get("GITHUB_OUTPUT")
    lines = f"matrix={json.dumps(members, ensure_ascii=False)}\ncount={len(members)}\n"
    if out:
        with open(out, "a", encoding="utf-8") as f:
            f.write(lines)
    log(lines.strip())
    return 0


COMMANDS = {
    "restore": cmd_restore,
    "save": cmd_save,
    "relogin": cmd_relogin,
    "health": cmd_health,
    "report-failure": cmd_report_failure,
    "report-success": cmd_report_success,
    "family-matrix": cmd_family_matrix,
}

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in COMMANDS:
        sys.exit(f"usage: automation.py {{{'|'.join(COMMANDS)}}}")
    sys.exit(COMMANDS[sys.argv[1]]())
