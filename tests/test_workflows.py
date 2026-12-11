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


def test_mix_schedules_do_not_overlap():
    times = []
    for file in [*MIXES, "family.yml"]:
        wf = load(file)
        # PyYAML reads the 'on' key as True
        times += [c["cron"] for c in wf[True]["schedule"]]
    assert len(times) == len(set(times))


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
