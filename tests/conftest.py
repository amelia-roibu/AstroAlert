# pytest incarca acest fisier inaintea modulelor de test, deci inainte ca
# aplicatia sa fie importata. Aici redirectionam baza de date a aplicatiei
# catre un fisier temporar, ca niciun test sa nu poata scrie in astroalert.db.

import os
import shutil
import tempfile
from pathlib import Path

_TEST_DB_DIR = Path(tempfile.mkdtemp(prefix="astroalert-tests-"))
os.environ["DATABASE_URL"] = f"sqlite:///{(_TEST_DB_DIR / 'app_under_test.db').as_posix()}"


def pytest_sessionfinish(session, exitstatus):
    from app.database.connection import engine

    # pe Windows fisierul SQLite nu poate fi sters cat timp are conexiuni deschise
    engine.dispose()
    shutil.rmtree(_TEST_DB_DIR, ignore_errors=True)
