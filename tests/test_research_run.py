"""The research runner: plan checks, splitting, and a log that never shows script output."""

import json
import re
from pathlib import Path

import pytest

from scripts import research_run as rr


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
        {"commands": [["good.py"]], "workers": 0},
    ],
)
def test_bad_plans_are_refused(repo, plan):
    write(repo, plan)
    with pytest.raises(ValueError):
        rr.load_plan(repo, "demo")


def test_shards_output_has_no_plan_content(repo, capsys):
    write(repo, {"commands": [["good.py", "SECRET"]] * 9})
    assert rr.main(["shards", "--plan", "demo", "--data-dir", str(repo)]) == 0
    assert capsys.readouterr().out == "shards=[0, 1, 2]\npacks=core\n"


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
