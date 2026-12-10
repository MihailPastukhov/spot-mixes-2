"""
GitHub Actions helpers for spot-mixes: Spotify token handling, re-login and
health checks. Standard library only, so it runs on any runner without setup.

Commands (run from the repository root):
    restore         SPOTIFY_TOKEN_CACHE secret -> ~/.spotify-dna-cache (validated)
    save            write a rotated refresh token back to the secret (needs GH_PAT)
    relogin         no REDIRECT_URL: open an issue with the login link
                    with REDIRECT_URL:  exchange the code and store a new token
    health          warn (issues + email) before the Spotify login or GH_PAT expire
    report-failure  open/update an issue for a failed mix run
    report-success  close the failure issue for a mix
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
ORIG = Path.home() / ".spotify-dna-cache.orig"
REDIRECT_URI = "http://127.0.0.1:8888/callback"
SECRET_NAME = "SPOTIFY_TOKEN_CACHE"

REPO = os.environ.get("GITHUB_REPOSITORY", "")
OWNER = os.environ.get("GITHUB_REPOSITORY_OWNER", "")
SERVER = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
API = os.environ.get("GITHUB_API_URL", "https://api.github.com")
REPO_URL = f"{SERVER}/{REPO}"
RELOGIN_URL = f"{REPO_URL}/actions/workflows/relogin.yml"
PAT_URL = "https://github.com/settings/personal-access-tokens/new"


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
    text = Path("spotify_dna.py").read_text(encoding="utf-8")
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


def set_secret(value):
    """Stores SPOTIFY_TOKEN_CACHE using GH_PAT. Returns True on success."""
    pat = os.environ.get("GH_PAT", "").strip()
    if not pat:
        return False
    result = subprocess.run(
        ["gh", "secret", "set", SECRET_NAME, "--repo", REPO],
        input=value, text=True, capture_output=True,
        env={**os.environ, "GH_TOKEN": pat},
    )
    if result.returncode != 0:
        error(f"Could not update {SECRET_NAME} with GH_PAT: {result.stderr.strip()}")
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
    if issue is None:
        status, _, data = gh("POST", f"/repos/{REPO}/issues", {
            "title": title,
            "body": f"{mention}\n\n{body}\n\n{_marker(key)}",
        })
        if status >= 300:
            error(f"Could not create issue '{title}': {status} {data}")
        else:
            log(f"Opened issue: {data.get('html_url')}")
        return
    gh("PATCH", f"/repos/{REPO}/issues/{issue['number']}", {
        "title": title, "body": f"{mention}\n\n{body}\n\n{_marker(key)}",
    })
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


def relogin_instructions():
    return (
        "### Как обновить вход (с телефона, ~1 минута)\n\n"
        f"1. Откройте ссылку и нажмите «Согласен»:\n   **[Войти в Spotify]({authorize_url()})**\n"
        "2. Страница после этого **не откроется** — так и должно быть. "
        "Скопируйте **весь адрес** из адресной строки (`http://127.0.0.1:8888/callback?code=...`).\n"
        f"3. Откройте **[Re-login to Spotify]({RELOGIN_URL})** → **Run workflow**, "
        "вставьте адрес в поле и запустите.\n\n"
        "Адрес действует несколько минут — если шаг 3 упадёт с `invalid_grant`, начните с шага 1.\n"
        "Задача закроется сама, когда вход обновится."
    )


# ---------------------------------------------------------------- commands

def cmd_restore():
    raw = os.environ.get("TOKEN_CACHE", "")
    if not raw.strip():
        error(f"Secret {SECRET_NAME} is missing. See README → Настройка.")
        return 1
    try:
        tok = load_token(raw)
    except Exception as e:
        error(f"{SECRET_NAME} is not valid JSON ({e}). Run the 'Re-login to Spotify' workflow.")
        return 1
    mask(tok.get("access_token"))
    mask(tok.get("refresh_token"))
    if not tok.get("refresh_token"):
        error(f"{SECRET_NAME} has no refresh_token. Run the 'Re-login to Spotify' workflow.")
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
    orig = load_token(ORIG.read_text())
    cur = load_token(CACHE.read_text())
    mask(cur.get("access_token"))
    mask(cur.get("refresh_token"))

    rotated = cur.get("refresh_token") and cur.get("refresh_token") != orig.get("refresh_token")
    backfill = not orig.get("authorized_at")
    if not rotated and not backfill:
        log("Token unchanged; secret left as is.")
        return 0

    # spotipy drops unknown keys when it refreshes; carry the login date over.
    cur["authorized_at"] = orig.get("authorized_at") or now()
    if not cur.get("refresh_token"):
        cur["refresh_token"] = orig["refresh_token"]

    if set_secret(json.dumps(cur)):
        log("Saved " + ("rotated refresh token" if rotated else "login date") + f" to {SECRET_NAME}.")
        return 0
    if rotated:
        error("Spotify issued a new refresh token but GH_PAT is missing or invalid, so it was "
              "not saved. The next run will likely fail. Add GH_PAT (see README).")
        return 1
    warning("GH_PAT is not set, so the login date was not recorded. See README.")
    return 0


def cmd_relogin():
    url = os.environ.get("REDIRECT_URL", "").strip()
    if not os.environ.get("SPOTIPY_CLIENT_ID", "").strip():
        error("Secret SPOTIPY_CLIENT_ID is missing.")
        return 1
    if not url:
        upsert_issue(
            "spotify-login-link",
            "Spotify: ссылка для обновления входа",
            relogin_instructions(),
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
        detail = data.get("error_description") or data.get("error") if isinstance(data, dict) else data
        error(f"Spotify refused the code ({status}: {detail}). The address is single-use and "
              "expires within minutes — get a fresh one and run again.")
        return 1
    mask(data.get("access_token"))
    mask(data.get("refresh_token"))

    missing = required_scopes() - set(str(data.get("scope", "")).split())
    if missing:
        error(f"Login is missing permissions: {' '.join(sorted(missing))}. Use the link from the issue.")
        return 1

    data["expires_at"] = now() + int(data.get("expires_in", 3600))
    data["authorized_at"] = now()
    if not set_secret(json.dumps(data)):
        error("Could not save the new login: GH_PAT is missing or invalid (see README).")
        return 1

    until = fmt_date(now() + LOGIN_LIFETIME_DAYS * 86400)
    log(f"New Spotify login saved. Valid until about {until}.")
    for key in ("spotify-login", "spotify-login-link"):
        close_issue(key, f"✅ Вход обновлён. Следующий раз — примерно до **{until}**.")
    close_issue("mix-failed-liked", "✅ Вход обновлён — следующая сборка должна пройти.")
    close_issue("mix-failed-followed", "✅ Вход обновлён — следующая сборка должна пройти.")
    return 0


def check_spotify_login():
    raw = os.environ.get("TOKEN_CACHE", "")
    try:
        tok = load_token(raw)
    except Exception:
        upsert_issue("spotify-login", "Spotify: вход не настроен или повреждён",
                     f"Секрет `{SECRET_NAME}` пустой или повреждён.\n\n" + relogin_instructions())
        return
    left = days_left(tok)
    if left is None:
        log("Login date not recorded yet (it is set after the next successful mix run with GH_PAT).")
        return
    until = fmt_date(int(tok["authorized_at"]) + LOGIN_LIFETIME_DAYS * 86400)
    log(f"Spotify login: ~{left} day(s) left (until ~{until}).")
    if left > WARN_DAYS:
        close_issue("spotify-login", "✅ Вход действителен, напоминание закрыто.")
        return
    if left <= 0:
        title = "Spotify: вход истёк — плейлисты не обновляются"
        comment = "Вход истёк. Обновите его по инструкции выше."
    else:
        title = f"Spotify: вход истекает через {left} дн. (до {until})"
        comment = f"Осталось {left} дн." if left in NOTIFY_DAYS else None
    body = (f"Spotify требует повторного входа раз в 6 месяцев. "
            f"Текущий вход действует примерно до **{until}**.\n\n" + relogin_instructions())
    upsert_issue("spotify-login", title, body, comment=comment)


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
    check_spotify_login()
    check_pat()
    return 0


def cmd_report_failure():
    source = os.environ.get("ARTIST_SOURCE", "mix")
    name = os.environ.get("PLAYLIST_NAME", "mix")
    run_url = f"{REPO_URL}/actions/runs/{os.environ.get('GITHUB_RUN_ID', '')}"
    log_text = Path("run.log").read_text(errors="replace") if Path("run.log").exists() else ""
    if "invalid_grant" in log_text or "invalid_client" in log_text:
        reason = "Spotify не принял вход (истёк или отозван)."
        fix = relogin_instructions()
    elif "429" in log_text or "rate limit" in log_text.lower() or "QUOTA_EXCEEDED" in log_text:
        reason = "Spotify временно ограничил запросы."
        fix = "Обычно проходит само — автоматический повтор будет через несколько часов."
    else:
        reason = "Неизвестная ошибка."
        fix = f"Подробности в [логе запуска]({run_url})."
    upsert_issue(
        f"mix-failed-{source}",
        f"Не обновился плейлист «{name}»",
        f"**Причина:** {reason}\n\n{fix}\n\n[Лог последнего запуска]({run_url}). "
        "Плейлист остался в прежнем виде — слушать его можно.",
        comment=f"Снова ошибка: {reason} [Лог]({run_url})",
    )
    return 0


def cmd_report_success():
    source = os.environ.get("ARTIST_SOURCE", "mix")
    close_issue(f"mix-failed-{source}", "✅ Плейлист снова обновился.")
    return 0


COMMANDS = {
    "restore": cmd_restore,
    "save": cmd_save,
    "relogin": cmd_relogin,
    "health": cmd_health,
    "report-failure": cmd_report_failure,
    "report-success": cmd_report_success,
}

if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in COMMANDS:
        sys.exit(f"usage: automation.py {{{'|'.join(COMMANDS)}}}")
    sys.exit(COMMANDS[sys.argv[1]]())
