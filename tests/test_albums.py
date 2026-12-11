import asyncio
import random
import sys
import threading

import pytest

import spotify_dna as dna
from fake_spotify import FakeSpotify


def choose(fake, artist, budget, cache, exclude=None, count=3):
    return dna.choose_random_artist_tracks(
        fake, artist, count=count, market="PL", album_attempts=3, track_source="albums",
        search_results=10, album_cache=cache, album_cache_lock=threading.Lock(),
        album_cache_ttl_days=30, album_cache_stats={"hits": 0, "misses": 0},
        exclude_ids=exclude, album_fetch_budget=budget)


def test_budget_caps_album_list_requests_and_falls_back_to_search():
    fake = FakeSpotify(n_artists=10)
    budget, cache = {"left": 4}, {}
    results = [choose(fake, a, budget, cache) for a in fake.artists]
    assert fake.calls["artist_albums"] == 4
    assert budget["left"] == 0
    assert fake.calls["search"] >= 6          # the other artists used search
    assert all(len(r) == 3 for r in results)  # nobody came back empty


def test_cache_warms_up_over_runs():
    fake = FakeSpotify(n_artists=10)
    cache = {}
    for _ in range(3):
        for a in fake.artists:
            choose(fake, a, {"left": 4}, cache)
    assert len(cache) == 10
    before = fake.calls["artist_albums"]
    for a in fake.artists:
        choose(fake, a, {"left": 4}, cache)
    assert fake.calls["artist_albums"] == before  # all hits now


def test_albums_skip_recent_and_top_up_from_search():
    fake = FakeSpotify(n_artists=1, tracks_per_artist=8, albums_per_artist=4)
    artist = fake.artists[0]
    recent = {t["id"] for t in fake.catalog[artist["id"]][:6]}
    random.seed(1)
    picked = choose(fake, artist, None, {}, exclude=recent, count=2)
    assert len(picked) == 2 and not {t["id"] for t in picked} & recent


def test_negative_budget_rejected(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["x", "--album-fetch-budget", "-1"])
    with pytest.raises(SystemExit):
        asyncio.run(dna.main())
