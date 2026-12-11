"""An in-memory Spotify account good enough to run spotify_dna.main() end to end."""


class FakeSpotify:
    def __init__(self, n_artists=30, tracks_per_artist=25, albums_per_artist=4):
        self.artists = [{"id": f"a{k}", "name": f"Artist {k}"} for k in range(n_artists)]
        self.catalog = {}   # artist id -> tracks
        self.albums = {}    # artist id -> [album]
        self.album_tracks_by_id = {}
        for a in self.artists:
            tracks = [{
                "id": f"{a['id']}_t{i}", "uri": f"spotify:track:{a['id']}_t{i}",
                "name": f"{a['name']} song {i}", "duration_ms": 180000,
                "popularity": (i * 7) % 100, "artists": [a],
            } for i in range(tracks_per_artist)]
            self.catalog[a["id"]] = tracks
            per = max(1, tracks_per_artist // albums_per_artist)
            self.albums[a["id"]] = []
            for n in range(albums_per_artist):
                album = {"id": f"{a['id']}_al{n}", "name": f"Album {n}"}
                self.albums[a["id"]].append(album)
                # album tracks are "simplified": no popularity
                self.album_tracks_by_id[album["id"]] = [
                    {k: v for k, v in t.items() if k != "popularity"} for t in tracks[n * per:(n + 1) * per]
                ]
        self.playlists = {}
        self.descriptions = {}
        self.calls = {}

    def _count(self, name):
        self.calls[name] = self.calls.get(name, 0) + 1

    # -- user / library
    def current_user(self):
        return {"id": "me", "display_name": "Me"}

    def current_user_followed_artists(self, limit=50, after=None):
        self._count("following")
        return {"artists": {"items": self.artists, "cursors": {"after": None}}}

    def current_user_saved_tracks(self, limit=50, offset=0):
        items = [{"track": self.catalog[a["id"]][0]} for a in self.artists]
        return {"items": items[offset:offset + limit], "next": None if offset + limit >= len(items) else "x"}

    # -- playlists
    def current_user_playlists(self, limit=50, offset=0):
        items = [{"id": pid, "name": p["name"], "owner": {"id": "me"}} for pid, p in self.playlists.items()]
        return {"items": items, "next": None}

    def current_user_playlist_create(self, name, public=False, description=""):
        pid = f"pl{len(self.playlists)}"
        self.playlists[pid] = {"name": name, "tracks": []}
        return {"id": pid, "name": name}

    def playlist_items(self, playlist_id, fields=None, limit=100, offset=0):
        uris = self.playlists[playlist_id]["tracks"]
        chunk = uris[offset:offset + limit]
        items = [{"track": {"id": u.rsplit(":", 1)[1]}, "added_at": "2026-01-01T00:00:00Z"} for u in chunk]
        return {"items": items, "next": None if offset + limit >= len(uris) else "x"}

    def playlist_replace_items(self, playlist_id, items):
        self.playlists[playlist_id]["tracks"] = list(items)

    def playlist_add_items(self, playlist_id, items, position=None):
        self.playlists[playlist_id]["tracks"].extend(items)

    def playlist_change_details(self, playlist_id, description=None, **kw):
        self.descriptions[playlist_id] = description

    # -- catalog
    def search(self, q, type="track", market=None, limit=10, offset=0):
        self._count("search")
        name = q.split('"')[1]
        artist = next(a for a in self.artists if a["name"] == name)
        tracks = self.catalog[artist["id"]]
        return {"tracks": {"items": tracks[offset:offset + limit],
                           "next": None if offset + limit >= len(tracks) else "x"}}

    def artist_albums(self, artist_id, include_groups=None, country=None, limit=10, offset=0):
        self._count("artist_albums")
        return {"items": self.albums[artist_id][offset:offset + limit], "next": None}

    def album_tracks(self, album_id, limit=50, offset=0, market=None):
        self._count("album_tracks")
        return {"items": self.album_tracks_by_id[album_id][offset:offset + limit], "next": None}

    # -- helpers for tests
    def playlist_track_ids(self, name="Mix"):
        p = next(p for p in self.playlists.values() if p["name"] == name)
        return [u.rsplit(":", 1)[1] for u in p["tracks"]]
