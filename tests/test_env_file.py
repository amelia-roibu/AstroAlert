# API-ul, joburile si Alembic trebuie sa citeasca aceeasi configurare din .env.
# Testele ruleaza procese separate intr-o copie a proiectului, ca sa nu depinda
# de fisierul .env real si nici de modulele deja importate de pytest.

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_VARIABLES = ("DATABASE_URL", "NASA_API_KEY", "DONKI_BASE_URL", "DONKI_LOOKBACK_DAYS",
                    "AUTH_ISSUER", "AUTH_AUDIENCE", "AUTH_JWKS_URL",
                    "APP_ENV", "DEV_IDENTITY_PASSWORD")

PRINT_API_DATABASE = "import app.main, app.database.connection as c; print(c.engine.url.database)"
COUNT_METEOR_SHOWERS = ("from fastapi.testclient import TestClient; from app.main import app; "
                        "print(TestClient(app).get('/api/meteor-showers?year=2026').json()['total_events'])")


@pytest.fixture
def project_copy(tmp_path):
    root = tmp_path / "project"
    for folder in ("app", "migrations"):
        shutil.copytree(PROJECT_ROOT / folder, root / folder,
                        ignore=shutil.ignore_patterns("__pycache__"))
    for file in ("alembic.ini", ".env.example"):
        shutil.copy(PROJECT_ROOT / file, root / file)
    return root


def run_python(root: Path, *args: str, **variables: str) -> str:
    env = {name: value for name, value in os.environ.items()
           if name not in CONFIG_VARIABLES and name != "PYTHONPATH"}
    result = subprocess.run([sys.executable, *args], cwd=root, env={**env, **variables},
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr
    return result.stdout.strip()


def test_alembic_jobs_and_api_share_the_database_from_the_env_file(project_copy, tmp_path):
    database = tmp_path / "from_env_file.db"
    (project_copy / ".env").write_text(f"DATABASE_URL=sqlite:///{database.as_posix()}\n",
                                       encoding="utf-8")

    # jobul ploilor de meteoriti nu are nevoie de retea
    run_python(project_copy, "-m", "alembic", "upgrade", "head")
    run_python(project_copy, "-m", "app.jobs", "ingest", "meteor-showers")

    assert run_python(project_copy, "-c", COUNT_METEOR_SHOWERS) == "9"
    assert database.exists()
    assert not (project_copy / "astroalert.db").exists()


def test_env_example_uses_the_default_database(project_copy):
    shutil.copy(project_copy / ".env.example", project_copy / ".env")

    database = run_python(project_copy, "-c", PRINT_API_DATABASE)

    assert Path(database).resolve() == (project_copy / "astroalert.db").resolve()


def test_empty_database_url_uses_the_default_database(project_copy):
    (project_copy / ".env").write_text("DATABASE_URL=\n", encoding="utf-8")

    database = run_python(project_copy, "-c", PRINT_API_DATABASE)

    assert Path(database).resolve() == (project_copy / "astroalert.db").resolve()


def test_environment_variable_overrides_the_env_file(project_copy, tmp_path):
    (project_copy / ".env").write_text("DATABASE_URL=sqlite:///ignored.db\n", encoding="utf-8")
    database = (tmp_path / "from_environment.db").as_posix()

    assert run_python(project_copy, "-c", PRINT_API_DATABASE,
                      DATABASE_URL=f"sqlite:///{database}") == database
