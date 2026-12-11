import random
from collections import Counter

import pytest

from mix_tools import arrange_tracks, primary_artist


def make(artist_counts, popularity=None):
    tracks = []
    for artist, n in artist_counts.items():
        for i in range(n):
            t = {"id": f"{artist}{i}", "artists": [{"id": artist}]}
            if popularity is not None:
                t["popularity"] = popularity(artist, i)
            tracks.append(t)
    return tracks


def clashes(order):
    return sum(primary_artist(a) == primary_artist(b) for a, b in zip(order, order[1:]))


@pytest.mark.parametrize("seed", range(30))
def test_no_artist_twice_in_a_row(seed):
    tracks = make({f"a{k}": 3 for k in range(60)})
    order = arrange_tracks(tracks, random.Random(seed))
    assert clashes(order) == 0
    assert Counter(t["id"] for t in order) == Counter(t["id"] for t in tracks)


@pytest.mark.parametrize("seed", range(10))
def test_artist_tracks_are_spread_out(seed):
    order = arrange_tracks(make({f"a{k}": 3 for k in range(60)}), random.Random(seed))
    positions = {}
    for pos, t in enumerate(order):
        positions.setdefault(primary_artist(t), []).append(pos)
    gaps = [b - a for p in positions.values() for a, b in zip(p, p[1:])]
    # 180 tracks, 3 per artist: ideal gap is 60; never bunch up closely
    assert min(gaps) >= 10
    assert sum(gaps) / len(gaps) > 40


def test_uneven_artists():
    order = arrange_tracks(make({"big": 5, "b": 1, "c": 2, "d": 3, "e": 1}), random.Random(1))
    assert clashes(order) == 0


def test_impossible_case_does_not_crash():
    order = arrange_tracks(make({"big": 6, "x": 1}), random.Random(0))
    assert len(order) == 7


def test_opener_is_most_popular_of_first_ten():
    tracks = make({f"a{k}": 2 for k in range(20)}, popularity=lambda a, i: int(a[1:]) * 4 + i)
    order = arrange_tracks(tracks, random.Random(3))
    first_ten = order[:10]
    assert order[0]["popularity"] == max(t["popularity"] for t in first_ten)
    assert clashes(order) == 0


def test_without_popularity_keeps_order_valid():
    order = arrange_tracks(make({f"a{k}": 3 for k in range(10)}), random.Random(5))
    assert clashes(order) == 0


@pytest.mark.parametrize("n", [0, 1])
def test_tiny_inputs(n):
    assert len(arrange_tracks(make({"a": n}))) == n


@pytest.mark.parametrize("seed", range(200))
def test_random_mixes_have_no_clash_when_feasible(seed):
    rng = random.Random(seed)
    counts = {f"a{k}": rng.randint(1, 4) for k in range(rng.randint(3, 40))}
    total, biggest = sum(counts.values()), max(counts.values())
    order = arrange_tracks(make(counts), random.Random(seed))
    assert len(order) == total
    if biggest <= (total + 1) // 2 - 1:  # comfortably feasible
        assert clashes(order) == 0
