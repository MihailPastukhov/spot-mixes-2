import asyncio
import sys
from collections import Counter

import pytest

import spotify_dna as dna
from fake_spotify import FakeSpotify


@pytest.fixture
def account(monkeypatch, tmp_path):
    fake = FakeSpotify()
    monkeypatch.setattr(dna.spotipy, "Spotify", lambda **kw: fake)
    monkeypatch.setattr(dna, "SpotifyOAuth", lambda **kw: None)
    for var in ("SPOTIPY_CLIENT_ID", "SPOTIPY_CLIENT_SECRET", "SPOTIPY_REDIRECT_URI"):
        monkeypatch.setenv(var, "x")
    fake.tmp = tmp_path
    return fake


def run(monkeypatch, *args):
    monkeypatch.setattr(sys, "argv", ["spotify_dna.py", "--playlist-name", "Mix", "--quiet", *args])
    asyncio.run(dna.main())


def consecutive_same_artist(ids):
    artist = lambda i: i.split("_")[0]
    return sum(artist(a) == artist(b) for a, b in zip(ids, ids[1:]))


def test_builds_playlist_with_good_order_and_description(account, monkeypatch):
    run(monkeypatch, "--tracks-per-artist", "3", "--max-tracks", "60")
    ids = account.playlist_track_ids()
    assert len(ids) == 60 and len(set(ids)) == 60
    assert consecutive_same_artist(ids) == 0
    assert max(Counter(i.split("_")[0] for i in ids).values()) <= 3
    desc = next(iter(account.descriptions.values()))
    assert desc.startswith("Обновлено ") and "60 треков" in desc and "20 артистов" in desc


def test_no_repeats_for_a_week(account, monkeypatch):
    history = str(account.tmp / ".state" / "history.json")
    seen = []
    for day in range(5):
        run(monkeypatch, "--tracks-per-artist", "1", "--max-tracks", "30",
            "--history-file", history, "--history-days", "7")
        seen.append(set(account.playlist_track_ids()))
    # 30 artists x 25 tracks: plenty of fresh material, so no day repeats any earlier day
    for d in range(1, 5):
        assert not seen[d] & set().union(*seen[:d]), f"day {d} repeated tracks"


def test_without_history_still_avoids_yesterday(account, monkeypatch):
    run(monkeypatch, "--tracks-per-artist", "2", "--max-tracks", "40")
    first = set(account.playlist_track_ids())
    run(monkeypatch, "--tracks-per-artist", "2", "--max-tracks", "40")
    assert not first & set(account.playlist_track_ids())


def test_albums_mode_with_budget_and_history(account, monkeypatch):
    state = account.tmp / ".state"
    common = ["--track-source", "albums", "--album-cache-file", str(state / "albums.json"),
              "--album-fetch-budget", "10", "--history-file", str(state / "h.json"),
              "--tracks-per-artist", "2", "--max-tracks", "40"]
    days = []
    for _ in range(3):
        run(monkeypatch, *common)
        ids = account.playlist_track_ids()
        assert len(ids) == 40 and consecutive_same_artist(ids) == 0
        days.append(set(ids))
    assert not days[1] & days[0] and not days[2] & (days[0] | days[1])
    assert account.calls["artist_albums"] <= 30  # budget 10 per run


def test_request_budget_builds_smaller_mix_instead_of_failing(account, monkeypatch):
    dna.api_request_counts.clear()
    run(monkeypatch, "--tracks-per-artist", "2", "--max-tracks", "60", "--max-requests", "25")
    ids = account.playlist_track_ids()
    assert 0 < len(ids) < 60
    assert dna.total_api_requests() <= 25 + 2  # budget + in-flight artist
    assert next(iter(account.descriptions.values())).startswith("Обновлено ")


def test_tiny_request_budget_rejected(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["x", "--max-requests", "5"])
    with pytest.raises(SystemExit):
        asyncio.run(dna.main())
