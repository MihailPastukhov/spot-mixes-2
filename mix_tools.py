"""
Pure helpers for building a mix: track ordering, descriptions, history.
Kept free of Spotify calls so they are easy to test.
"""

import random
from collections import defaultdict

OPENER_WINDOW = 10


def primary_artist(track):
    """ID of the track's first artist (falls back to the track ID)."""
    artists = track.get("artists") or []
    return (artists[0].get("id") if artists else None) or track.get("id")


def _spread(tracks, rng):
    """
    Spreads each artist's tracks evenly over the playlist: an artist with n
    tracks lands roughly every 1/n of the way, from a random starting point,
    with a little jitter so the pattern doesn't feel mechanical.
    """
    groups = defaultdict(list)
    for track in tracks:
        groups[primary_artist(track)].append(track)

    keyed = []
    for items in groups.values():
        rng.shuffle(items)
        n = len(items)
        phase = rng.random()
        for i, track in enumerate(items):
            jitter = rng.uniform(-0.15, 0.15)
            keyed.append((((i + phase + jitter) / n) % 1.0, rng.random(), id(track), track))
    keyed.sort(key=lambda k: k[:3])
    return [k[3] for k in keyed]


def _fix_adjacent(order):
    """Moves tracks so the same artist never plays twice in a row (when possible)."""
    order = list(order)
    for i in range(1, len(order)):
        prev, cur = primary_artist(order[i - 1]), primary_artist(order[i])
        if prev != cur:
            continue
        # Prefer pulling a later track in; otherwise borrow an earlier one
        # whose removal doesn't create a new clash where it came from.
        candidates = list(range(i + 1, len(order))) + list(range(i - 2, -1, -1))
        for j in candidates:
            artist = primary_artist(order[j])
            if artist in (prev, cur):
                continue
            if j < i:
                left = primary_artist(order[j - 1]) if j > 0 else None
                right = primary_artist(order[j + 1])
                if left is not None and left == right:
                    continue
                order.insert(i - 1, order.pop(j))
            else:
                order.insert(i, order.pop(j))
            break
    return order


def _has_clash(order, index):
    return index > 0 and primary_artist(order[index - 1]) == primary_artist(order[index])


def _pick_opener(order):
    """
    Starts the mix with the best-known track among the first few, so it opens
    on something familiar. Skipped when popularity is unknown (album tracks).
    """
    window = [(t.get("popularity"), k) for k, t in enumerate(order[:OPENER_WINDOW])]
    window = [(p, k) for p, k in window if isinstance(p, (int, float))]
    for _, k in sorted(window, key=lambda w: -w[0]):
        if k == 0:
            return order
        candidate = [order[k]] + order[:k] + order[k + 1:]
        if not any(_has_clash(candidate, i) for i in range(1, min(len(candidate), k + 2))):
            return candidate
    return order


def arrange_tracks(tracks, rng=None):
    """
    Orders tracks for listening: no artist twice in a row, each artist's
    tracks spread across the playlist, and a familiar track first.
    """
    rng = rng or random.Random()
    if len(tracks) < 2:
        return list(tracks)
    return _pick_opener(_fix_adjacent(_spread(tracks, rng)))


SOURCE_LABELS = {
    "followed": "артисты из подписок",
    "liked": "артисты из любимых треков",
    "both": "подписки и любимые треки",
}


def plural_ru(n, one, few, many):
    """1 трек, 2 трека, 5 треков."""
    if n % 10 == 1 and n % 100 != 11:
        return one
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return few
    return many


def build_description(artist_source, tracks, when):
    """
    E.g. 'Обновлено 11.12 · 187 треков · 62 артиста · артисты из любимых треков'.
    Spotify allows up to 300 characters.
    """
    n_tracks = len(tracks)
    n_artists = len({primary_artist(t) for t in tracks})
    parts = [
        f"Обновлено {when:%d.%m}",
        f"{n_tracks} {plural_ru(n_tracks, 'трек', 'трека', 'треков')}",
        f"{n_artists} {plural_ru(n_artists, 'артист', 'артиста', 'артистов')}",
        SOURCE_LABELS.get(artist_source, artist_source),
    ]
    return " · ".join(parts)[:300]


# ------------------------------------------------------------------ history

def load_history(path):
    """{track_id: unix time it was last put in the playlist}; empty if missing/broken."""
    import json
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return {str(k): float(v) for k, v in data.items()} if isinstance(data, dict) else {}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def recent_track_ids(history, now, days):
    cutoff = now - days * 86400
    return {track_id for track_id, ts in history.items() if ts >= cutoff}


def update_history(history, track_ids, now, days):
    """Drops entries older than `days` and stamps the new tracks with `now`."""
    cutoff = now - days * 86400
    fresh = {k: v for k, v in history.items() if v >= cutoff}
    fresh.update({track_id: now for track_id in track_ids if track_id})
    return fresh


def save_history(path, history):
    import json
    import os
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    tmp = f"{path}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(history, f)
    os.replace(tmp, path)

