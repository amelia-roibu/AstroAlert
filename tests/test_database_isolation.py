from pathlib import Path

from app.database.connection import engine

PROJECT_ROOT = Path(__file__).resolve().parent.parent
REAL_DATABASE = PROJECT_ROOT / "astroalert.db"


def test_tests_never_use_the_real_database():
    # daca acest test pica, conftest.py nu mai redirectioneaza baza de date
    # si testele ar putea scrie in astroalert.db
    database_file = Path(engine.url.database).resolve()

    assert database_file != REAL_DATABASE.resolve()
    assert database_file.name == "app_under_test.db"
