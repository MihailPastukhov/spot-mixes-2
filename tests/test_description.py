import sys
from datetime import datetime

import pytest

import spotify_dna as dna
from mix_tools import build_description, plural_ru


@pytest.mark.parametrize("n,word", [(1, "трек"), (2, "трека"), (4, "трека"), (5, "треков"),
                                    (11, "треков"), (12, "треков"), (21, "трек"), (22, "трека"),
                                    (111, "треков"), (187, "треков"), (200, "треков")])
def test_plural(n, word):
    assert plural_ru(n, "трек", "трека", "треков") == word


def tracks(artists):
    return [{"id": f"t{i}", "artists": [{"id": a}]} for i, a in enumerate(artists)]


def test_description_text():
    text = build_description("liked", tracks(["a", "a", "b"]), datetime(2026, 12, 11, 4, 17))
    assert text == "Обновлено 11.12 · 3 трека · 2 артиста · артисты из любимых треков"


def test_description_fits_spotify_limit():
    assert len(build_description("followed", tracks(["a"] * 999), datetime(2026, 1, 2))) <= 300


class FakeSpotify:
    def __init__(self, fail=False):
        self.fail, self.calls = fail, []

    def playlist_change_details(self, playlist_id, description):
        if self.fail:
            raise RuntimeError("boom")
        self.calls.append((playlist_id, description))


def args(*extra):
    sys.argv = ["spotify_dna.py", "--artist-source", "followed", *extra]
    return dna.parse_arguments()


def test_update_description_writes_to_playlist():
    spotify = FakeSpotify()
    dna.update_description(spotify, {"id": "p1"}, args(), tracks(["a", "b"]))
    assert spotify.calls[0][0] == "p1"
    assert spotify.calls[0][1].startswith("Обновлено ")
    assert "артисты из подписок" in spotify.calls[0][1]


def test_update_description_failure_is_not_fatal():
    dna.update_description(FakeSpotify(fail=True), {"id": "p1"}, args(), tracks(["a"]))


def test_timezone_option():
    assert args("--timezone", "UTC").timezone == "UTC"


def test_bad_timezone_is_not_fatal():
    spotify = FakeSpotify()
    dna.update_description(spotify, {"id": "p1"}, args("--timezone", "Mars/Olympus"), tracks(["a"]))
    assert spotify.calls == []
