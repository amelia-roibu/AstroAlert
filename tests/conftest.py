# pytest incarca acest fisier inaintea modulelor de test, deci inainte ca
# aplicatia sa fie importata. Aici redirectionam baza de date a aplicatiei
# catre un fisier temporar, ca niciun test sa nu poata scrie in astroalert.db.

import os
import shutil
import tempfile
from pathlib import Path

_TEST_DB_DIR = Path(tempfile.mkdtemp(prefix="astroalert-tests-"))
os.environ["DATABASE_URL"] = f"sqlite:///{(_TEST_DB_DIR / 'app_under_test.db').as_posix()}"

# un .env local cu login-ul de dezvoltare activ nu trebuie sa schimbe rezultatele testelor
# (o variabila goala are prioritate fata de .env)
for _name in ("APP_ENV", "DEV_IDENTITY_PASSWORD", "AUTH_ISSUER", "AUTH_AUDIENCE", "AUTH_JWKS_URL",
              "WEB_ORIGIN"):
    os.environ[_name] = ""


# emailurile scrise de teste nu ajung in proiect
os.environ["EMAIL_OUTPUT_DIR"] = str(_TEST_DB_DIR / "emails")
for _name in ("EMAIL_SENDER", "EMAIL_FROM", "UNSUBSCRIBE_URL"):
    os.environ[_name] = ""
# doar pentru teste
os.environ["UNSUBSCRIBE_SECRET"] = "test-only-unsubscribe-secret-0123456789"


def pytest_sessionfinish(session, exitstatus):
    from app.database.connection import engine

    # pe Windows fisierul SQLite nu poate fi sters cat timp are conexiuni deschise
    engine.dispose()
    shutil.rmtree(_TEST_DB_DIR, ignore_errors=True)
