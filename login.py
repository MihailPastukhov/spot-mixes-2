# /// script
# dependencies = ["spotipy==2.26.0"]
# ///
"""
One-time Spotify login.

Opens a browser, asks Spotify for the permissions the mixes need, and prints the
token to paste into the SPOTIFY_TOKEN_CACHE secret on GitHub.

    uv run login.py
"""

import os
import sys
from pathlib import Path

from spotipy import Spotify
from spotipy.oauth2 import SpotifyOAuth

from spotify_dna import SCOPES

CACHE = Path.home() / ".spotify-dna-cache"

missing = [v for v in ("SPOTIPY_CLIENT_ID", "SPOTIPY_CLIENT_SECRET") if not os.environ.get(v)]
if missing:
    sys.exit(f"Set {', '.join(missing)} first (see README).")
os.environ.setdefault("SPOTIPY_REDIRECT_URI", "http://127.0.0.1:8888/callback")

if CACHE.exists():
    CACHE.unlink()  # force a fresh login with the current permissions

auth = SpotifyOAuth(scope=SCOPES, cache_path=str(CACHE), open_browser=True, show_dialog=True)
user = Spotify(auth_manager=auth).current_user()

# Record the login date so the Health check can warn before the 6-month expiry.
import json, time
token = json.loads(CACHE.read_text())
token["authorized_at"] = int(time.time())
CACHE.write_text(json.dumps(token))

print(f"\nLogged in as: {user.get('display_name') or user['id']}")
print("\nCopy EVERYTHING between the lines into the GitHub secret SPOTIFY_TOKEN_CACHE:\n")
print("-" * 60)
print(CACHE.read_text())
print("-" * 60)
