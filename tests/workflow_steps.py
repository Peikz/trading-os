"""Runs one step of a workflow file for real, in bash, with a made-up `gh` on local folders.

Releases are folders: <tmp>/releases/<tag>/<file>. A file `public` in it makes the data repo
public, a file `damaged` names an asset whose hash does not fit."""

import io
import os
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
GIT_BASH = Path("C:/Program Files/Git/bin/bash.exe")  # `bash` alone is WSL on Windows
BASH = str(GIT_BASH) if GIT_BASH.exists() else shutil.which("bash")
needs_bash = pytest.mark.skipif(
    BASH is None or (os.name == "nt" and not GIT_BASH.exists()), reason="no bash"
)

FAKE_GH = """
import fnmatch, hashlib, os, re, sys
from pathlib import Path

sys.stdout.reconfigure(newline="\\n")  # as the real gh, on Windows too
root, a = Path(os.environ["FAKE_RELEASES"]), sys.argv[1:]


def values(flag):
    return [a[k + 1] for k, x in enumerate(a) if x == flag]


def sha(path):
    bad = root / "damaged"
    wrong = bad.exists() and bad.read_text() == path.name
    return "0" * 64 if wrong else hashlib.sha256(path.read_bytes()).hexdigest()


if a[:2] == ["repo", "view"]:
    print("false" if (root / "public").exists() else "true")
    raise SystemExit
what, tag = a[1], root / a[2]
if what == "create":
    tag.mkdir()
    raise SystemExit
if not tag.is_dir():
    raise SystemExit("release not found")
files = sorted(tag.iterdir())
if what == "view":
    query = "".join(values("-q"))
    begins = re.search(r'startswith\\("([^"]+)"', query)
    names = [f for f in files if f.name.startswith(begins[1] if begins else "")]
    if "createdAt" in query:
        names = names[-1:]
    for f in names if query else []:
        print(f"{sha(f)}  {f.name}" if ".digest" in query else f.name)
else:
    found = [f for f in files if any(fnmatch.fnmatchcase(f.name, p) for p in values("-p"))]
    if not found:
        raise SystemExit("no assets match the file pattern")
    for f in found:
        if values("-O"):
            sys.stdout.buffer.write(f.read_bytes())
        else:
            folder = Path(values("-D")[0])
            folder.mkdir(parents=True, exist_ok=True)
            (folder / f.name).write_bytes(f.read_bytes())
"""


def tar_gz(files: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w:gz") as tar:
        for name, body in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
    return out.getvalue()


def make_releases(tmp_path: Path, content: dict[str, dict[str, bytes]]) -> Path:
    root = tmp_path / "releases"
    for tag, files in content.items():
        (root / tag).mkdir(parents=True)
        for name, body in files.items():
            (root / tag / name).write_bytes(body)
    return root


def run_step(flow: str, step: str, tmp_path: Path, env: dict, folders: dict | None = None):
    """The step whose name begins with `step`, in <tmp>/work, with <tmp>/runner as RUNNER_TEMP.
    `folders`: copied into the work folder first."""
    text = (ROOT / ".github" / "workflows" / flow).read_text(encoding="utf-8")
    jobs = yaml.safe_load(text)["jobs"].values()
    (found,) = [s for job in jobs for s in job["steps"] if str(s.get("name", "")).startswith(step)]
    assert found["shell"] == "bash"  # GitHub then runs it with pipefail, as below
    work, tools = tmp_path / "work", tmp_path / "tools"
    shutil.rmtree(work, ignore_errors=True)
    for folder in (work, tools, tmp_path / "runner"):
        folder.mkdir(exist_ok=True)
    shutil.copytree(ROOT / "scripts", work / "scripts")
    for name, source in (folders or {}).items():
        shutil.copytree(source / "research-lib", work / name / "research-lib")
    (tools / "fake_gh.py").write_text(FAKE_GH, encoding="utf-8")
    python = Path(sys.executable).as_posix()
    for name, line in (("gh", f'"{(tools / "fake_gh.py").as_posix()}" '), ("python3", "")):
        path = tools / name
        path.write_text(
            f'#!/bin/bash\nexec "{python}" {line}"$@"\n', encoding="utf-8", newline="\n"
        )
        path.chmod(0o755)
    script = tmp_path / "step.sh"
    script.write_text(found["run"], encoding="utf-8", newline="\n")
    every = {
        **os.environ,
        **env,
        "RUNNER_TEMP": (tmp_path / "runner").as_posix(),
        "FAKE_RELEASES": (tmp_path / "releases").as_posix(),
        "PATH": f"{tools}{os.pathsep}{os.environ['PATH']}",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    command = [BASH, "--noprofile", "--norc", "-eo", "pipefail", script.as_posix()]
    return subprocess.run(command, cwd=work, env=every, capture_output=True, text=True, timeout=120)
