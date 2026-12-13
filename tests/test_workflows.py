import glob

import yaml

MIXES = {"liked.yml": "liked", "following.yml": "followed", "both.yml": "both"}


def load(name):
    return yaml.safe_load(open(f".github/workflows/{name}", encoding="utf-8"))


def test_every_mix_uses_shared_build_with_its_source():
    names = set()
    for file, source in MIXES.items():
        wf = load(file)
        job = next(iter(wf["jobs"].values()))
        assert job["uses"] == "./.github/workflows/_build.yml"
        assert job["secrets"] == "inherit"
        assert job["with"]["artist_source"] == source
        assert wf["concurrency"]["group"] == "spotify-api"
        names.add(job["with"]["playlist_name"])
    assert len(names) == len(MIXES), "each mix needs its own playlist name"


def test_only_nightly_and_health_are_scheduled():
    scheduled = {f.rsplit("/", 1)[1] for f in glob.glob(".github/workflows/*.yml") if "schedule" in (yaml.safe_load(open(f, encoding="utf-8"))[True] or {})}
    assert scheduled == {"nightly.yml", "health.yml"}


def test_nightly_order_and_budget():
    wf = load("nightly.yml")
    jobs = wf["jobs"]
    assert jobs["following"]["needs"] == "liked"
    assert set(jobs["family"]["needs"]) == {"following", "members"}
    assert jobs["both"]["needs"] == "family"
    for name in ("following", "family", "both"):
        assert "!cancelled()" in jobs[name]["if"], f"{name} must run even if an earlier mix failed"
    owner = [jobs[j]["with"]["max_requests"] for j in ("liked", "following", "both")]
    family = jobs["family"]["with"]["max_requests"]
    assert sum(owner) + 4 * family <= 1100  # up to 4 members; keep the night near the quota
    assert len(wf[True]["schedule"]) >= 2   # GitHub starts schedules late: retries


def test_manual_workflows_match_nightly_settings():
    nightly = load("nightly.yml")["jobs"]
    pairs = {"liked.yml": "liked", "following.yml": "following", "both.yml": "both", "family.yml": "family"}
    for file, job in pairs.items():
        manual = (load(file)["jobs"].get("mix") or next(iter(load(file)["jobs"].values())))["with"]
        night = nightly[job]["with"]
        for key in ("artist_source", "playlist_name", "max_tracks", "max_requests", "album_fetch_budget"):
            assert manual.get(key) == night.get(key), f"{file}: {key} differs from nightly.yml"


def test_all_workflow_files_parse():
    for f in glob.glob(".github/workflows/*.yml"):
        assert yaml.safe_load(open(f, encoding="utf-8"))


def test_family_workflow_calls_build_per_member():
    wf = load("family.yml")
    mix = wf["jobs"]["mix"]
    assert mix["uses"] == "./.github/workflows/_build.yml"
    assert mix["strategy"]["max-parallel"] == 1
    assert mix["with"]["member"] == "${{ matrix.member.id }}"
    assert "member" in load("_build.yml")[True]["workflow_call"]["inputs"]


def test_member_token_and_cache_are_per_person():
    build = open(".github/workflows/_build.yml", encoding="utf-8").read()
    assert "SPOTIFY_TOKEN_CACHE_{0}" in build
    assert build.count("state-${{ inputs.member || 'me' }}") == 3


def test_family_playlists_are_private_owner_ones_public():
    assert load("family.yml")["jobs"]["mix"]["with"]["public"] is False
    for file in MIXES:
        assert "public" not in next(iter(load(file)["jobs"].values()))["with"]  # default true
    assert load("_build.yml")[True]["workflow_call"]["inputs"]["public"]["default"] is True
