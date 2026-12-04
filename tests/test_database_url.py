from pathlib import Path

from sqlalchemy.engine import make_url

from app.database.connection import default_database_url

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def test_default_database_is_in_the_project_root(tmp_path, monkeypatch):
    # pornim "din alt folder": baza implicita trebuie sa ramana cea din proiect
    monkeypatch.chdir(tmp_path)

    database_file = Path(make_url(default_database_url()).database)

    assert database_file.is_absolute()
    assert database_file.resolve() == (PROJECT_ROOT / "astroalert.db").resolve()
