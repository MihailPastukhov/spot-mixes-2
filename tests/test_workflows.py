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
    for file in MIXES:
        wf = load(file)
        # PyYAML reads the 'on' key as True
        times += [c["cron"] for c in wf[True]["schedule"]]
    assert len(times) == len(set(times))


def test_all_workflow_files_parse():
    for f in glob.glob(".github/workflows/*.yml"):
        assert yaml.safe_load(open(f, encoding="utf-8"))
