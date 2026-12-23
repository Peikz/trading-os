"""Run a research plan from the private data repo on GitHub Actions (research-run.yml).

A plan is `research-lib/plans/<name>.json` in trading-os-data:

    {"packs": ["core"], "workers": 4, "commands": [["cloud_check.py", "2016-21", "0", "25"], ...]}

- packs: input archives on the private `research-inputs` release (core, grid, ext, rebuild);
  `delisted`: the daily bars of the release `bars-alpaca-delisted`, into delisted/;
  `minutes-2016` ... : one year of the intraday study's minute bars, straight from the private
  `intraday-minutes` release (0.3 to 1.2 GB a year), into minutes/, and with the pack `delisted`
  also that year's delisted stocks, which must have been fetched to the end;
  `second`: with a `minutes-` pack also that year of the second fetch (second_minutes.py);
  `run-<plan>-<run number>`: the results of an earlier run, into runs/<plan>/; and
  `bars30-2016` ... `bars30-2099`: one year of 30-minute bars, straight from the monthly files of
  the private `open-minutes` release (about 235 MB a year), into bars30/
- command_packs (optional): one list of packs per command, on top of `packs`. Each command then
  gets a machine of its own ("workers": 1, at most 15 commands), which loads only its own packs:
  a plan whose inputs do not fit on one machine (14 GB free) is split, for example by year
- workers: commands run at the same time on one machine (default 4, use fewer for big memory)
- commands: a script in research-lib and its arguments; it writes its results to $RL_OUT

`shards` splits the commands over machines, `packs` names one shard's packs, `run` runs it. This
code runs in a public repo, so it prints counts and states only: script names, arguments and
everything the scripts print go to the private log files in the output folder.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

MAX_SHARDS = 15
PACKS = ("core", "grid", "ext", "rebuild", "delisted", "second")
_YEAR_PACK = re.compile(r"(bars30|minutes)-20[0-9]{2}")
_RUN_PACK = re.compile(r"run-[a-z0-9][a-z0-9-]{0,60}-[0-9]{6,20}")
_PLAN = re.compile(r"[a-z0-9][a-z0-9-]{0,60}")
_SCRIPT = re.compile(r"[A-Za-z0-9_]+\.py")


def known_pack(pack: Any) -> bool:
    if not isinstance(pack, str):
        return False
    return pack in PACKS or any(p.fullmatch(pack) for p in (_YEAR_PACK, _RUN_PACK))


def known_packs(packs: Any) -> bool:
    return isinstance(packs, list) and all(map(known_pack, packs))


def load_plan(data_repo: Path, name: str) -> dict[str, Any]:
    """The checked plan. Errors never quote its content (public log)."""
    if not _PLAN.fullmatch(name):
        raise ValueError("plan name: lower-case letters, digits and dashes only")
    lib = data_repo / "research-lib"
    path = lib / "plans" / f"{name}.json"
    if not path.is_file():
        raise ValueError("plan not found in the data repo")
    plan = json.loads(path.read_text(encoding="utf-8"))
    commands = plan.get("commands")
    if not isinstance(commands, list) or not commands:
        raise ValueError("plan has no commands")
    for n, command in enumerate(commands):
        if not isinstance(command, list) or not command:
            raise ValueError(f"command {n} is not a list")
        if not all(isinstance(part, str) for part in command):
            raise ValueError(f"command {n} has a part that is not text")
        if not _SCRIPT.fullmatch(command[0]) or not (lib / command[0]).is_file():
            raise ValueError(f"command {n}: no such script in research-lib")
    packs = plan.get("packs", ["core"])
    if not known_packs(packs):
        raise ValueError("unknown input pack")
    workers = plan.get("workers", 4)
    if not isinstance(workers, int) or not 1 <= workers <= 8:
        raise ValueError("workers must be 1 to 8")
    own = plan.get("command_packs", [[] for _ in commands])
    if not isinstance(own, list) or len(own) != len(commands) or not all(map(known_packs, own)):
        raise ValueError("command_packs must hold one list of known packs per command")
    if "command_packs" in plan and (workers != 1 or len(commands) > MAX_SHARDS):
        raise ValueError(f"command_packs needs workers 1 and at most {MAX_SHARDS} commands")
    return {"commands": commands, "packs": packs, "workers": workers, "command_packs": own}


def shard_packs(plan: dict[str, Any], shard: int, shards: int) -> list[str]:
    """The packs one machine needs: the plan's and those of its own commands, each once."""
    own = [
        p
        for n, _ in shard_commands(plan["commands"], shard, shards)
        for p in plan["command_packs"][n]
    ]
    return list(dict.fromkeys([*plan["packs"], *own]))


def shard_count(commands: int, workers: int) -> int:
    """Machines needed so each runs about one round of `workers`, at most MAX_SHARDS."""
    return min(MAX_SHARDS, -(-commands // workers))


def shard_commands(commands: list[list[str]], shard: int, shards: int) -> list[tuple[int, list]]:
    """Every `shards`-th command, with its number in the plan."""
    return [(n, c) for n, c in enumerate(commands) if n % shards == shard]


def run_shard(data_repo: Path, plan: dict[str, Any], shard: int, shards: int, out: Path) -> int:
    """Run one shard's commands; returns how many failed."""
    lib = (data_repo / "research-lib").resolve()
    out = out.resolve()
    logs = out / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    todo = shard_commands(plan["commands"], shard, shards)

    def one(item: tuple[int, list[str]]) -> bool:
        n, command = item
        started = time.time()
        env = {**os.environ, "RL_OUT": str(out), "PYTHONIOENCODING": "utf-8"}
        with (logs / f"{n:04d}.log").open("w", encoding="utf-8") as log:
            log.write(json.dumps(command) + "\n")
            log.flush()
            code = subprocess.run(
                [sys.executable, "-B", str(lib / command[0]), *command[1:]],
                cwd=lib,
                env=env,
                stdout=log,
                stderr=subprocess.STDOUT,
                check=False,
            ).returncode
            log.write(f"\nexit {code}\n")
        state = "ok" if code == 0 else "FAILED"
        print(f"command {n}: {state}, {time.time() - started:.0f} s", flush=True)
        return code == 0

    with ThreadPoolExecutor(plan["workers"]) as pool:
        results = list(pool.map(one, todo))
    failed = results.count(False)
    print(f"shard {shard}: {len(results)} commands, {failed} failed", flush=True)
    return failed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["shards", "packs", "run"])
    parser.add_argument("--plan", required=True)
    parser.add_argument("--data-dir", type=Path, required=True)
    parser.add_argument("--shard", type=int, default=0)
    parser.add_argument("--out", type=Path, default=Path("out"))
    args = parser.parse_args(argv)
    try:
        plan = load_plan(args.data_dir, args.plan)
    except json.JSONDecodeError:
        print("research run: the plan is not valid JSON")
        return 1
    except ValueError as exc:
        print(f"research run: {exc}")
        return 1
    shards = shard_count(len(plan["commands"]), plan["workers"])
    if args.action == "shards":
        print(f"shards={json.dumps(list(range(shards)))}")
        return 0
    if not 0 <= args.shard < shards:
        print("research run: no such shard")
        return 1
    if args.action == "packs":
        print(" ".join(shard_packs(plan, args.shard, shards)))
        return 0
    return 1 if run_shard(args.data_dir, plan, args.shard, shards, args.out) else 0


if __name__ == "__main__":
    sys.exit(main())
