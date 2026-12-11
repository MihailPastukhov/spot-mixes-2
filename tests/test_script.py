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
