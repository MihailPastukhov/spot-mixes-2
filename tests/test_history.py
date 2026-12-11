import json
import random

import spotify_dna as dna
from mix_tools import load_history, recent_track_ids, save_history, update_history

DAY = 86400


def test_history_roundtrip_and_pruning(tmp_path):
    path = tmp_path / ".state" / "h.json"
    now = 100 * DAY
    h = update_history({}, ["a", "b", None], now - 8 * DAY, 7)
    h = update_history(h, ["c"], now - 2 * DAY, 7)
    h = update_history(h, ["d"], now, 7)  # 'a','b' are now 8 days old -> dropped
    save_history(str(path), h)
    loaded = load_history(str(path))
    assert set(loaded) == {"c", "d"}
    assert recent_track_ids(loaded, now, 7) == {"c", "d"}
    assert recent_track_ids(loaded, now, 1) == {"d"}


def test_broken_history_is_ignored(tmp_path):
    for content in ["", "not json", "[1,2]", '{"a": "x"}']:
        p = tmp_path / "h.json"
        p.write_text(content)
        assert load_history(str(p)) == {}
    assert load_history(str(tmp_path / "missing.json")) == {}


def track(i, artist="art", popularity=50):
    return {"id": f"t{i}", "uri": f"spotify:track:t{i}", "name": f"T{i}", "duration_ms": 200000,
            "popularity": popularity, "artists": [{"id": artist, "name": "Art"}]}


class FakeSearch:
    def __init__(self, n_tracks, page=10):
        self.all = [track(i) for i in range(n_tracks)]
        self.page, self.calls = page, 0

    def search(self, q, type, market, limit, offset):
        self.calls += 1
        items = self.all[offset:offset + limit]
        return {"tracks": {"items": items, "next": "x" if offset + limit < len(self.all) else None}}


def test_search_avoids_recent_tracks():
    spotify = FakeSearch(30)
    exclude = {f"t{i}" for i in range(10)}  # whole first page was played recently
    for seed in range(20):
        random.seed(seed)
        picked = dna.search_artist_tracks(spotify, {"id": "art", "name": "Art"}, count=3,
                                          exclude_ids=exclude)
        assert len(picked) == 3
        assert not {t["id"] for t in picked} & exclude


def test_search_falls_back_to_repeats_when_nothing_new():
    spotify = FakeSearch(4)
    exclude = {"t0", "t1", "t2"}
    picked = dna.search_artist_tracks(spotify, {"id": "art", "name": "Art"}, count=3, exclude_ids=exclude)
    ids = {t["id"] for t in picked}
    assert len(picked) == 3 and "t3" in ids


def test_search_page_cap_limits_requests():
    spotify = FakeSearch(200)
    exclude = {f"t{i}" for i in range(200)}
    dna.search_artist_tracks(spotify, {"id": "art", "name": "Art"}, count=3, exclude_ids=exclude, max_pages=3)
    assert spotify.calls == 3


def test_search_without_history_is_unchanged():
    spotify = FakeSearch(30)
    picked = dna.search_artist_tracks(spotify, {"id": "art", "name": "Art"}, count=3)
    assert len(picked) == 3 and spotify.calls == 1


class FakePlaylist:
    def playlist_items(self, playlist_id, fields, limit, offset):
        ids = [f"p{i}" for i in range(150)]
        chunk = ids[offset:offset + limit]
        return {"items": [{"track": {"id": i}} for i in chunk] + [{"track": None}],
                "next": "x" if offset + limit < len(ids) else None}


def test_current_playlist_ids():
    ids = dna.fetch_playlist_track_ids(FakePlaylist(), "pl")
    assert len(ids) == 150 and None not in ids
