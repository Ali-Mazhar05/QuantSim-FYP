"""A-FR-18 (kit K2): ``scripts/new-service.sh`` generates a runnable service in one command.

The script runs for real, in a throwaway folder holding a copy of the files it reads and
edits (the template, the compose file, ``ci/components.conf``). ``git`` is stubbed to name
that folder as the repository root, and ``uv`` and ``uvx`` are stubbed out so the script
neither relocks the workspace nor needs the network. The generated package is then
imported from its own folder and its app factory, configured from ``QS_*`` environment
variables only, answers ``/api/<name>/health`` with 200.

It needs a POSIX bash (with sed, awk and find), so it is skipped on Windows unless
``QS_SCAFFOLD_BASH`` names a bash to use (Git Bash, for example). Linux CI always runs it.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
NAME = "scaffoldcheck"
PACKAGE = f"qs_{NAME}"
PLACEHOLDERS = ("__pkg__", "__dist__", "__Title__", "__Class__", "__NAME__", "__name__")
COPIED = (
    "scripts/new-service.sh",
    "scripts/service-template",
    "deploy/compose/docker-compose.yml",
    "ci/components.conf",
)
STUBS = {
    "git": '#!/bin/sh\n[ "$1 $2" = "rev-parse --show-toplevel" ] && pwd\n',
    "uv": "#!/bin/sh\nexit 0\n",
    "uvx": "#!/bin/sh\nexit 0\n",
}


def _bash() -> str | None:
    configured = os.environ.get("QS_SCAFFOLD_BASH")
    if configured:
        return configured
    if os.name == "nt":  # bash.exe on Windows is often WSL, which cannot see this venv
        return None
    return shutil.which("bash")


BASH = _bash()

pytestmark = pytest.mark.skipif(BASH is None, reason="needs a POSIX bash (set QS_SCAFFOLD_BASH)")


def _scratch_repo(root: Path) -> Path:
    """A folder with the files the scaffold reads and edits, and a ``bin`` of stand-ins
    for git, uv and uvx."""
    repo = root / "repo"
    for relative in COPIED:
        source, target = REPO / relative, repo / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        if source.is_dir():
            shutil.copytree(source, target)
        else:
            shutil.copy2(source, target)
    stubs = root / "bin"
    stubs.mkdir()
    for tool, script in STUBS.items():
        stub = stubs / tool
        stub.write_text(script, newline="\n")
        stub.chmod(0o755)
    return repo


@pytest.fixture(scope="module")
def generated(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("scaffold")
    repo = _scratch_repo(root)
    env = {**os.environ, "PATH": f"{root / 'bin'}{os.pathsep}{os.environ.get('PATH', '')}"}
    assert BASH is not None
    result = subprocess.run(  # noqa: S603 - the repository's own script
        [BASH, "scripts/new-service.sh", NAME, "--no-secrets"],
        cwd=repo,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert f"created services/{NAME}" in result.stdout
    return repo


def test_the_scaffold_generates_the_service_files(generated: Path) -> None:
    service = generated / "services" / NAME
    for relative in (
        "pyproject.toml",
        "Dockerfile",
        "alembic.ini",
        "README.md",
        f"migrations/versions/0001_{NAME}_base.py",
        f"src/{PACKAGE}/__init__.py",
        f"src/{PACKAGE}/main.py",
        f"src/{PACKAGE}/api.py",
        f"src/{PACKAGE}/jobs.py",
        f"src/{PACKAGE}/models.py",
        f"src/{PACKAGE}/settings.py",
        f"src/{PACKAGE}/cli.py",
        "tests/test_service.py",
    ):
        assert (service / relative).is_file(), relative
    assert not (service / "compose.part.yml").exists()
    for path in service.rglob("*"):
        if path.is_file():
            text = path.read_text(encoding="utf-8")
            for placeholder in PLACEHOLDERS:
                assert placeholder not in text, f"{placeholder} left in {path}"
            assert all(p not in str(path) for p in PLACEHOLDERS), path
    assert f'name = "qs-{NAME}"' in (service / "pyproject.toml").read_text(encoding="utf-8")


def test_the_scaffold_wires_the_service_in(generated: Path) -> None:
    components = (generated / "ci/components.conf").read_text(encoding="utf-8")
    assert any(line.split()[:2] == [NAME, "service"] for line in components.splitlines() if line)
    compose = (generated / "deploy/compose/docker-compose.yml").read_text(encoding="utf-8")
    assert f"/api/{NAME}" in compose
    assert f"{NAME.upper()}_DB_PASSWORD" in compose
    assert f"create {NAME} " in compose


def test_the_generated_service_answers_health(generated: Path) -> None:
    """Imports the generated package from its own folder in a fresh interpreter and serves
    ``/health`` through the uvicorn app factory (``create``), configured from the
    environment only."""
    probe = (
        "import json\n"
        "from fastapi.testclient import TestClient\n"
        f"from {PACKAGE}.main import create\n"
        f"from {PACKAGE}.cli import main\n"
        "with TestClient(create()) as client:\n"
        f"    response = client.get('/api/{NAME}/health')\n"
        "print(json.dumps({'status': response.status_code, 'body': response.json()}))\n"
    )
    env = {
        **os.environ,
        "PYTHONPATH": str(generated / "services" / NAME / "src"),
        "QS_DATABASE_URL": "postgresql+asyncpg://unused:unused@127.0.0.1:1/unused",
        "QS_REDIS_URL": "redis://127.0.0.1:1/0",
        "QS_AUTH_JWKS_URL": "http://127.0.0.1:1/jwks.json",
        "QS_CONTENT_HASH": "scaffold-check",
    }
    result = subprocess.run(  # noqa: S603 - this interpreter, our own probe
        [sys.executable, "-c", probe],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    answer = json.loads(result.stdout.strip().splitlines()[-1])
    assert answer["status"] == 200, answer
    assert answer["body"]["content_hash"] == "scaffold-check"
