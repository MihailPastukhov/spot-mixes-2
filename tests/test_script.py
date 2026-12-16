import sys

import spotify_dna as dna


def test_arguments_used_by_workflows(monkeypatch):
    monkeypatch.setattr(sys, "argv", [
        "spotify_dna.py", "--artist-source", "liked", "--playlist-name", "Mix",
        "--tracks-per-artist", "3", "--max-tracks", "200", "--market", "PL",
        "--min-playlist-age-hours", "0", "--public",
    ])
    args = dna.parse_arguments()
    assert args.artist_source == "liked" and args.public and args.max_tracks == 200


class FakeSpotify:
    def __init__(self, pages):
        self.pages = pages

    def current_user_saved_tracks(self, limit, offset):
        return self.pages[offset // limit]


def test_liked_song_artists_are_unique_across_pages():
    track = lambda *ids: {"track": {"artists": [{"id": i, "name": i.upper()} for i in ids]}}
    spotify = FakeSpotify([
        {"items": [track("a", "b"), track("a"), {"track": None}], "next": "more"},
        {"items": [track("c"), track("b")], "next": None},
    ])
    assert [x["id"] for x in dna.fetch_liked_song_artists(spotify, limit=3)] == ["a", "b", "c"]


class FakeBoth:
    """20 followed artists; Liked Songs cover 5 of them plus 280 others."""

    def current_user_followed_artists(self, limit, after=None):
        items = [{"id": f"f{i}", "name": f"F{i}"} for i in range(20)]
        return {"artists": {"items": items, "cursors": {"after": None}}}

    def current_user_saved_tracks(self, limit, offset):
        ids = [f"f{i}" for i in range(5)] + [f"l{i}" for i in range(280)]
        page = ids[offset:offset + limit]
        items = [{"track": {"artists": [{"id": i, "name": i}]}} for i in page]
        return {"items": items, "next": None if offset + limit >= len(ids) else "x"}


def test_both_source_counts_are_explained(monkeypatch):
    # main() in other tests reconfigures logging, so capture logger.info directly.
    lines = []
    monkeypatch.setattr(dna.logger, "info", lambda msg, *a, **k: lines.append(msg))
    artists = dna.fetch_artists_by_source(FakeBoth(), "both")
    assert len(artists) == 300
    assert "Artists: 20 followed + 285 from Liked Songs - 5 in both = 300 unique" in lines


def test_followed_source_only_fetches_followed():
    artists = dna.fetch_artists_by_source(FakeBoth(), "followed")
    assert len(artists) == 20
