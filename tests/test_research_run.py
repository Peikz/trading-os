"""The research runner: plan checks, splitting, and a log that never shows script output."""

import json
import re
from pathlib import Path

import pytest

from scripts import research_run as rr
from tests.workflow_steps import make_releases, needs_bash, run_step, tar_gz


@pytest.fixture
def repo(tmp_path):
    lib = tmp_path / "research-lib"
    (lib / "plans").mkdir(parents=True)
    (lib / "good.py").write_text(
        "import os, pathlib, sys\n"
        "print('SECRET', sys.argv[1])\n"
        "pathlib.Path(os.environ['RL_OUT'], sys.argv[1] + '.txt').write_text('x')\n"
    )
    (lib / "bad.py").write_text("raise ValueError('SECRET')\n")
    return tmp_path


def write(repo, plan, name="demo"):
    (repo / "research-lib" / "plans" / f"{name}.json").write_text(json.dumps(plan))


def test_shard_count():
    assert rr.shard_count(1, 4) == 1
    assert rr.shard_count(8, 4) == 2
    assert rr.shard_count(9, 4) == 3
    assert rr.shard_count(1000, 4) == rr.MAX_SHARDS


def test_every_command_runs_exactly_once():
    commands = [[f"c{n}.py"] for n in range(11)]
    seen = [n for s in range(3) for n, _ in rr.shard_commands(commands, s, 3)]
    assert sorted(seen) == list(range(11))


@pytest.mark.parametrize("name", ["../x", "A", "", "a b", "x.json"])
def test_plan_name_is_checked(repo, name):
    with pytest.raises(ValueError, match="plan name"):
        rr.load_plan(repo, name)


@pytest.mark.parametrize(
    "plan",
    [
        {"commands": []},
        {"commands": ["good.py"]},
        {"commands": [["good.py", 1]]},
        {"commands": [["missing.py"]]},
        {"commands": [["../good.py"]]},
        {"commands": [["good.py"]], "packs": ["other"]},
        {"commands": [["good.py"]], "packs": ["bars30-*"]},
        {"commands": [["good.py"]], "packs": ["bars30-2016 core"]},
        {"commands": [["good.py"]], "packs": ["minutes"]},
        {"commands": [["good.py"]], "packs": ["minutes-20161"]},
        {"commands": [["good.py"]], "packs": ["rebuild-2016"]},
        {"commands": [["good.py"]], "packs": [["core"]]},
        {"commands": [["good.py"]], "packs": ["run-demo"]},
        {"commands": [["good.py"]], "packs": ["run-../x-123456789"]},
        {"commands": [["good.py"]], "workers": 0},
        {"commands": [["good.py"]], "workers": 1, "command_packs": ["minutes-2016"]},
        {"commands": [["good.py"]], "workers": 1, "command_packs": [["other"]]},
        {"commands": [["good.py"]] * 2, "workers": 1, "command_packs": [["core"]]},
        {"commands": [["good.py"]], "workers": 2, "command_packs": [["core"]]},
        {"commands": [["good.py"]] * 16, "workers": 1, "command_packs": [["core"]] * 16},
    ],
)
def test_bad_plans_are_refused(repo, plan):
    write(repo, plan)
    with pytest.raises(ValueError):
        rr.load_plan(repo, "demo")


def test_shards_output_has_no_plan_content(repo, capsys):
    write(repo, {"commands": [["good.py", "SECRET"]] * 9})
    assert rr.main(["shards", "--plan", "demo", "--data-dir", str(repo)]) == 0
    assert capsys.readouterr().out == "shards=[0, 1, 2]\n"


def test_run_writes_results_and_keeps_output_private(repo, tmp_path, capsys):
    write(repo, {"commands": [["good.py", "a"], ["bad.py"], ["good.py", "b"]]})
    out = tmp_path / "out"
    code = rr.main(["run", "--plan", "demo", "--data-dir", str(repo), "--out", str(out)])
    public = capsys.readouterr()
    assert code == 1
    assert (out / "a.txt").exists() and (out / "b.txt").exists()
    assert "SECRET" in (out / "logs" / "0000.log").read_text()
    assert "exit 1" in (out / "logs" / "0001.log").read_text()
    assert "SECRET" not in public.out + public.err
    assert "good.py" not in public.out
    assert "3 commands, 1 failed" in public.out


def test_a_year_of_30_minute_bars_is_a_pack(repo):
    write(repo, {"packs": ["core", "bars30-2016", "bars30-2026"], "commands": [["good.py", "a"]]})
    assert rr.load_plan(repo, "demo")["packs"] == ["core", "bars30-2016", "bars30-2026"]


def test_the_rebuild_packs_and_a_year_of_minute_bars(repo):
    packs = ["core", "grid", "ext", "rebuild", "delisted", "minutes-2016", "minutes-2026"]
    write(repo, {"packs": packs, "commands": [["good.py", "a"]]})
    assert rr.load_plan(repo, "demo")["packs"] == packs


def test_every_year_pack_has_a_download_of_its_own_in_the_workflow():
    """Else the workflow would look for a `minutes-2016.tar` that does not exist."""
    root = Path(rr.__file__).resolve().parents[1]
    flow = (root / ".github" / "workflows" / "research-run.yml").read_text(encoding="utf-8")
    for kind, release in (("bars30", "open-minutes"), ("minutes", "intraday-minutes")):
        assert re.search(rf"{kind}-\*\).*\n\s+gh release download {release} ", flow)


def test_each_machine_gets_its_own_year(repo, capsys):
    years = [[f"minutes-{y}"] for y in range(2016, 2027)]
    plan = {"packs": ["core", "delisted"], "workers": 1, "commands": [["good.py", "a"]] * 11}
    write(repo, plan | {"command_packs": years})
    args = ["--plan", "demo", "--data-dir", str(repo)]
    assert rr.main(["shards", *args]) == 0
    assert capsys.readouterr().out == f"shards={list(range(11))}\n"
    for shard, (year,) in enumerate(years):
        assert rr.main(["packs", *args, "--shard", str(shard)]) == 0
        assert capsys.readouterr().out == f"core delisted {year}\n"
    assert rr.main(["packs", *args, "--shard", "11"]) == 1


def test_without_command_packs_every_machine_gets_all(repo, capsys):
    write(repo, {"packs": ["core", "grid"], "commands": [["good.py", "a"]] * 9})
    for shard in range(3):
        rr.main(["packs", "--plan", "demo", "--data-dir", str(repo), "--shard", str(shard)])
        assert capsys.readouterr().out == "core grid\n"


# ------------------------------------------------ the workflow's own download step, on a fake gh


def inputs_step(repo, tmp_path, packs):
    write(repo, {"packs": packs, "commands": [["good.py", "a"]]})
    env = {"PLAN": "demo", "SHARD": "0", "DATA_REPO": "owner/data"}
    return run_step("research-run.yml", "Inputs", tmp_path, env, {"data-repo": repo})


@pytest.fixture
def releases(tmp_path):
    held = {
        "2016-03_1.parquet": b"held",
        "2016-03_1.asked.parquet": b"a",
        "2017-01_1.parquet": b"b",
    }
    gone = {"delisted_2016-03_2.parquet": b"gone", "delisted_2017-01_2.parquet": b"c"}
    return make_releases(
        tmp_path,
        {
            "intraday-minutes": held,
            "intraday-minutes-delisted": gone | {"delisted_done.parquet": b"d"},
            "bars-alpaca-delisted": {"names.parquet": b"n", "delisted_2016.parquet": b"x"},
            "research-runs": {"demo-years-123456789.tar.gz": tar_gz({"./rows.parquet": b"rows"})},
        },
    )


@needs_bash
def test_a_year_of_minutes_with_the_delisted_stocks(repo, tmp_path, releases):
    done = inputs_step(repo, tmp_path, ["delisted", "minutes-2016", "run-demo-years-123456789"])
    assert done.returncode == 0, done.stderr
    inputs = tmp_path / "runner" / "inputs"
    got = {p.relative_to(inputs).as_posix(): p.read_bytes() for p in inputs.rglob("*.parquet")}
    assert got == {
        "minutes/2016-03_1.parquet": b"held",
        "minutes/2016-03_1.asked.parquet": b"a",
        "minutes/2016-03_delisted_2.parquet": b"gone",  # found by the month like the held ones
        "delisted/names.parquet": b"n",
        "delisted/delisted_2016.parquet": b"x",
        "runs/demo-years/rows.parquet": b"rows",
    }
    assert "delisted minute bars checked 1" in done.stdout
    assert re.search(r"free disk after the inputs: [0-9]+G", done.stdout)


@needs_bash
def test_the_held_minutes_alone_stay_alone(repo, tmp_path, releases):
    assert inputs_step(repo, tmp_path, ["minutes-2016"]).returncode == 0
    names = {p.name for p in (tmp_path / "runner" / "inputs" / "minutes").iterdir()}
    assert names == {"2016-03_1.parquet", "2016-03_1.asked.parquet"}


@needs_bash
def test_half_a_fetch_is_refused(repo, tmp_path, releases):
    (releases / "intraday-minutes-delisted" / "delisted_done.parquet").unlink()
    done = inputs_step(repo, tmp_path, ["delisted", "minutes-2016"])
    assert done.returncode == 1 and "not fetched to the end" in done.stdout


@needs_bash
def test_the_second_fetch_comes_with_its_years(repo, tmp_path, releases):
    packs = ["delisted", "second", "minutes-2016"]
    done = inputs_step(repo, tmp_path, packs)
    assert done.returncode == 1 and "second minute bars are not fetched to the end" in done.stdout
    more = {"second_2016-03_3.parquet": b"more", "second_2017-01_3.parquet": b"z"}
    make_releases(tmp_path, {"intraday-minutes-second": more | {"second_done.parquet": b"d"}})
    done = inputs_step(repo, tmp_path, packs)
    assert done.returncode == 0, done.stderr
    names = {p.name for p in (tmp_path / "runner" / "inputs" / "minutes").iterdir()}
    assert names == {
        "2016-03_1.parquet",
        "2016-03_1.asked.parquet",
        "2016-03_delisted_2.parquet",
        "2016-03_second_3.parquet",
    }
    assert "second minute bars checked 1" in done.stdout


@needs_bash
def test_a_damaged_file_is_refused(repo, tmp_path, releases):
    (releases / "damaged").write_text("delisted_2016-03_2.parquet")
    done = inputs_step(repo, tmp_path, ["delisted", "minutes-2016"])
    assert done.returncode == 1 and "delisted minute bars: hash check failed" in done.stdout
