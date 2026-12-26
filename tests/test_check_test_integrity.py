# fiecare test modifica o copie a unui repository git real, cu un singur commit pe "main"

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tools.verification import check_test_integrity as checker

FIRST = '''import os
import pytest


@pytest.fixture
def number():
    return 1


def test_one(number):
    assert number == 1
    assert number < 2


@pytest.mark.parametrize("value", [1, 2, 3])
def test_cases(value):
    assert value


@pytest.mark.skipif(os.name != "posix", reason="posix only")
def test_posix():
    assert os.sep == "/"


class TestGroup:
    def test_inside(self):
        assert int("2") == 2
'''
SECOND = "def test_two():\n    assert 1 + 1 == 2\n"
SKIPPED = "import pytest\n\n\n@pytest.mark.skip\ndef test_new():\n    assert 2 > 1\n"
POSIX_MARK = '@pytest.mark.skipif(os.name != "posix", reason="posix only")\n'
WORKFLOW = "jobs:\n  tests:\n    steps:\n      - run: pytest -q -W error\n      - run: alembic check\n" \
           "      - run: python check_test_integrity.py\n"
INI = '[pytest]\ntestpaths = tests\naddopts = -m "not network"\n'
ONE, TWO, NEW = "tests/test_first.py", "tests/test_second.py", "tests/test_new.py"
CONFTEST, CI = "tests/conftest.py", ".github/workflows/tests.yml"
REASON = "The tested endpoint was removed on purpose."


class Repo:
    def __init__(self, root: Path, capsys=None):
        self.root, self.capsys = root, capsys

    def git(self, *args):
        subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True)

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "change")

    def write(self, path, text, newline="\n"):
        (self.root / path).parent.mkdir(parents=True, exist_ok=True)
        (self.root / path).write_text(text, encoding="utf-8", newline=newline)

    def delete(self, path):
        (self.root / path).unlink()

    def allow(self, rule, file, test, reason=REASON):
        lines = ["[[exception]]", f'file = "{file}"', f'rule = "{rule}"', f'reason = "{reason}"']
        with open(self.root / checker.EXCEPTIONS_FILE, "a", encoding="utf-8") as exceptions:
            exceptions.write("\n".join(lines + ([f'test = "{test}"'] if test else [])) + "\n")

    def check(self, base="main"):
        code = checker.main([f"--base={base}"])
        output = self.capsys.readouterr().out
        violations = output.partition("\nVIOLATIONS")[2].splitlines()
        return code, output, [line.split(" | ")[0].strip() for line in violations if line.startswith("  [")]


@pytest.fixture(scope="module")
def template(tmp_path_factory):
    repo = Repo(tmp_path_factory.mktemp("template") / "my repo")  # si cai cu spatii
    files = {"pytest.ini": INI, CI: WORKFLOW, ONE: FIRST, TWO: SECOND, CONFTEST: "import os\n",
             "tests/fixtures/data.json": "{}\n", "app/main.py": "VALUE = 1\n", checker.EXCEPTIONS_FILE: "# none\n"}
    for path, text in files.items():
        repo.write(path, text)
    with pytest.MonkeyPatch.context() as patch:
        # fara configuratia git a utilizatorului (semnare, hook-uri, autocrlf); variabilele GIT_*
        # mostenite dintr-un hook (GIT_DIR) ar trimite commit-urile in repository-ul real
        for name in [name for name in os.environ if name.startswith("GIT_")]:
            patch.delenv(name)
        patch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
        patch.setenv("GIT_CONFIG_NOSYSTEM", "1")
        for role in ("AUTHOR", "COMMITTER"):
            patch.setenv(f"GIT_{role}_NAME", "Test")
            patch.setenv(f"GIT_{role}_EMAIL", "test@example.com")
        repo.git("init", "-q", "-b", "main", "--template=")
        repo.commit()
        yield repo.root


@pytest.fixture
def repo(template, tmp_path, monkeypatch, capsys):
    shutil.copytree(template, tmp_path / "my repo")
    monkeypatch.chdir(tmp_path / "my repo")
    return Repo(tmp_path / "my repo", capsys)


def write(path, text):
    return lambda repo: repo.write(path, text)


def edit(path, old, new):
    text = {ONE: FIRST, TWO: SECOND, CI: WORKFLOW, "pytest.ini": INI}[path]
    assert old in text
    return write(path, text.replace(old, new))


def delete(path):
    return lambda repo: repo.delete(path)


# (modificarea, regula, fisierul, testul din raport)
VIOLATIONS = {
    "deleted file": (delete(ONE), "deleted-test-file", ONE, None),
    "not collected": (lambda repo: repo.git("mv", TWO, "tests/checks.py"), "deleted-test-file", TWO, None),
    "commented test": (write(TWO, "# def test_two(): pass\n"), "removed-test", TWO, "test_two"),
    "removed method": (edit(ONE, "def test_inside", "def check"), "removed-test", ONE, "TestGroup::test_inside"),
    "second definition": (write(TWO, SECOND + "\n\ndef test_two():\n    pass\n"), "removed-test", TWO, "test_two"),
    "skip mark": (edit(ONE, "def test_one", "@pytest.mark.skip\ndef test_one"), "new-exclusion", ONE, "test_one"),
    "skip call": (edit(ONE, "    assert value\n", "    pytest.skip()\n"), "new-exclusion", ONE, "test_cases"),
    "skip in a fixture": (edit(ONE, "return 1", "pytest.skip()"), "new-exclusion", ONE, "number"),
    "pytestmark": (edit(TWO, "def", "pytestmark = mark.xfail\n\n\ndef"), "new-exclusion", TWO, "<module>"),
    "class mark": (edit(ONE, "class", "@pytest.mark.skip\nclass"), "new-exclusion", ONE, "TestGroup"),
    "param mark": (edit(ONE, "3]", "pytest.param(3, marks=mark.skip)]"), "new-exclusion", ONE, "test_cases"),
    "new skipped test": (write(NEW, SKIPPED), "new-exclusion", NEW, "test_new"),
    "skipif mark": (edit(TWO, "def", "@pytest.mark.skipif(True, reason='x')\ndef"), "new-exclusion", TWO, "test_two"),
    "importorskip": (edit(TWO, "def", "pytest.importorskip('numpy')\n\n\ndef"), "new-exclusion", TWO, "<module>"),
    "skip moved to another test":
        (write(ONE, FIRST.replace(POSIX_MARK, "").replace("def test_one", "@pytest.mark.skip\ndef test_one")),
         "new-exclusion", ONE, "test_one"),
    "skip moved to the whole file":
        (write(ONE, FIRST.replace(POSIX_MARK, "").replace("class", "pytestmark = pytest.mark.skip\n\n\nclass")),
         "new-exclusion", ONE, "<module>"),
    "skip replaced by a skip of the whole file":
        (write(ONE, FIRST.replace(POSIX_MARK, "").replace("class", "pytest.importorskip('numpy')\n\n\nclass")),
         "new-exclusion", ONE, "<module>"),
    "no named cases left": (edit(ONE, "[1, 2, 3]", "argvalues=[]"), "new-exclusion", ONE, "test_cases"),
    "no cases left": (edit(ONE, "[1, 2, 3]", "[]"), "new-exclusion", ONE, "test_cases"),
    "network file": (edit(TWO, "def", "pytestmark = pytest.mark.network\n\n\ndef"), "new-exclusion", TWO, "test_two"),
    "network class": (edit(ONE, "class", "@pytest.mark.network\nclass"), "new-exclusion", ONE, "TestGroup::test_inside"),
    "async test": (write(NEW, SKIPPED.replace("def", "async def")), "new-exclusion", NEW, "test_new"),
    "network mark": (edit(TWO, "def", "@pytest.mark.network\ndef"), "new-exclusion", TWO, "test_two"),
    "addopts": (edit("pytest.ini", '"not network"', '"not network" -k one'), "pytest-config", "pytest.ini", None),
    "testpaths": (edit("pytest.ini", "= tests", "= tests/unit"), "pytest-config", "pytest.ini", None),
    "python_files": (edit("pytest.ini", "addopts", "python_files = check_*.py\naddopts"), "pytest-config", "pytest.ini", None),
    "pytest.ini deleted": (delete("pytest.ini"), "pytest-config", "pytest.ini", None),
    "pytest.toml": (write("pytest.toml", ""), "pytest-config", "pytest.toml", None),
    "pyproject": (write("pyproject.toml", "[tool.pytest]\n"), "pytest-config", "pyproject.toml", None),
    "setup.cfg": (write("setup.cfg", "[tool:pytest]\naddopts = -x\n"), "pytest-config", "setup.cfg", None),
    "conftest": (write(CONFTEST, "collect_ignore = []\n"), "pytest-config", CONFTEST, None),
    "collection hook": (write(CONFTEST, "def pytest_collection_modifyitems(items):\n    items.clear()\n"),
                        "pytest-config", CONFTEST, None),
    "ignore hook": (write(CONFTEST, "def pytest_ignore_collect():\n    return True\n"), "pytest-config", CONFTEST, None),
    "integrity step removed": (edit(CI, "      - run: python check_test_integrity.py\n", ""), "ci-command", CI, None),
    "command changed": (edit(CI, "-W error", "-W error || true"), "ci-command", CI, None),
    "command commented": (edit(CI, "- run: pytest", "# - run: pytest"), "ci-command", CI, None),
    "continue-on-error": (edit(CI, "    steps", "    continue-on-error: true\n    steps"), "ci-command", CI, None),
    "PYTEST_ADDOPTS": (edit(CI, "jobs:", "env:\n  PYTEST_ADDOPTS: -x\njobs:"), "ci-command", CI, None),
    "syntax error": (write(TWO, "def test_two(:\n"), "unparsable", TWO, None),
}


@pytest.mark.parametrize("change, rule, file, test", VIOLATIONS.values(), ids=VIOLATIONS)
def test_violation_fails(repo, change, rule, file, test):
    change(repo)

    code, output, violations = repo.check()

    assert code == 1, output
    assert violations == [f"[{rule}] {file}" + (f" :: {test}" if test else "")]


@pytest.mark.parametrize("name", ["deleted file", "removed method", "pytestmark", "addopts", "command changed", "syntax error"])
def test_justified_violation_passes(repo, name):
    change, *violation = VIOLATIONS[name]
    change(repo)
    repo.allow(*violation)

    code, output, violations = repo.check()

    assert (code, violations) == (0, []), output
    assert "Applied exceptions" in output and REASON in output


def move_tests(repo):
    # un test sarit pe Windows si o clasa ajung in alt fisier, iar fisierul al doilea e inclus in primul
    before, _, rest = FIRST.partition(POSIX_MARK)
    repo.write(ONE, before + SECOND)
    repo.write(NEW, "import os\nimport pytest\n\n\n" + POSIX_MARK + rest)
    repo.delete(TWO)


ALLOWED = {
    "nothing changed": lambda repo: None,
    "file renamed": lambda repo: repo.git("mv", ONE, "tests/test_renamed.py"),
    "file renamed without git": lambda repo: (repo.delete(TWO), repo.write("tests/unit/test_x.py", SECOND)),
    "files split and merged": move_tests,
    "test renamed": edit(TWO, "test_two", "test_sum"),
    "names in strings and comments": write(NEW, "# pytest.skip\ndef test_new():\n    assert 'skip'\n"),
    "pyproject without pytest": write("pyproject.toml", '[project]\nname = "x"\n'),
    "windows line endings": lambda repo: [repo.write(path, text, newline="\r\n") for path, text in
                                          ((ONE, FIRST), ("pytest.ini", INI), (CI, WORKFLOW))],
}


@pytest.mark.parametrize("change", ALLOWED.values(), ids=ALLOWED)
def test_harmless_change_passes(repo, change):
    change(repo)

    code, output, violations = repo.check()

    assert (code, violations) == (0, []), output


WARNINGS = {
    "asserts": (edit(ONE, "    assert number < 2\n", ""), "test_one: fewer asserts / raises: 2 -> 1"),
    "cases": (edit(ONE, "[1, 2, 3]", "[1, 2]"), "test_cases: fewer literal parametrize cases: 3 -> 2"),
    "fixture": (edit(ONE, "return 1", "return 0 + 1"), f"{ONE} :: number: fixture changed"),
    "test data": (write("tests/fixtures/data.json", "[]\n"), "tests/fixtures/data.json: shared test file"),
    "same name, other body": (lambda repo: (repo.delete(TWO), repo.write(NEW, "def test_two():\n    assert int('3')\n")),
                              "matched only by name"),
    "network": (write(NEW, SKIPPED.replace("skip", "network")), "test_new: new network test"),
    "workflow": (edit(CI, "alembic check", "alembic heads"), f"{CI}: part of the verification"),
    "exception": (lambda repo: repo.allow("removed-test", TWO, "test_two"), "unused exception"),
}


@pytest.mark.parametrize("change, expected", WARNINGS.values(), ids=WARNINGS)
def test_suspicious_change_is_only_a_warning(repo, change, expected):
    change(repo)

    code, output, _ = repo.check()

    assert code == 0, output
    assert expected in output.partition("\nWarnings")[2]


def test_exception_covers_only_its_own_file_and_test(repo):
    repo.write(ONE, FIRST.replace("def test_one", "def one").replace("def test_cases", "def cases"))
    repo.write(TWO, "# empty\n")
    repo.allow("removed-test", ONE, "test_one")

    assert repo.check()[2] == [f"[removed-test] {ONE} :: test_cases", f"[removed-test] {TWO} :: test_two"]


def test_a_test_that_already_existed_does_not_replace_a_lost_one(repo):
    repo.write(NEW, SECOND)
    repo.commit()
    repo.write(TWO, "# empty\n")
    repo.write(NEW, SECOND + "\n\ndef test_other():\n    assert int('4')\n")

    assert repo.check(base="HEAD")[2] == [f"[removed-test] {TWO} :: test_two"]


def test_one_new_test_replaces_only_one_lost_test(repo):
    repo.write(TWO, SECOND + "\n\n" + SECOND.replace("two", "copy"))
    repo.commit()
    repo.write(TWO, SECOND.replace("two", "sum"))

    assert repo.check(base="HEAD")[2] == [f"[removed-test] {TWO} :: test_copy"]


def test_old_exception_does_not_hide_a_later_change(repo):
    repo.allow("removed-test", TWO, "test_two")
    repo.commit()
    repo.write(TWO, "VALUE = 1\n")
    assert repo.check(base="HEAD")[2] == [f"[removed-test] {TWO} :: test_two"]

    repo.allow("removed-test", TWO, "test_two", reason="Another reason, approved in this change.")
    assert repo.check(base="HEAD")[0] == 0


@pytest.mark.parametrize("rule, test, reason", [
    ("everything", None, REASON), ("removed-test", None, REASON), ("deleted-test-file", None, "short"),
    ("deleted-test-file", None, 'broken " toml')])
def test_bad_exception_cannot_be_checked(repo, rule, test, reason):
    repo.allow(rule, TWO, test, reason)

    code, output, _ = repo.check()

    assert code == 2
    assert "integrity_exceptions.toml: " in output


def test_misspelled_exception_table_cannot_be_checked(repo):
    repo.write(checker.EXCEPTIONS_FILE, "[[exceptions]]\n")

    assert repo.check()[0] == 2


def test_missing_base_cannot_be_checked(repo):
    assert [repo.check(base)[0] for base in ("origin/missing", "", "--all")] == [2, 2, 2]


def test_history_without_a_merge_base_cannot_be_checked(repo, tmp_path, monkeypatch):
    repo.git("checkout", "-q", "--orphan", "other")
    # alt mesaj: in aceeasi secunda, un commit identic ar avea acelasi hash ca primul
    repo.git("commit", "-q", "-m", "unrelated history")
    assert repo.check()[0] == 2

    repo.git("clone", "-q", "--depth", "1", repo.root.as_uri(), str(tmp_path / "shallow"))
    monkeypatch.chdir(tmp_path / "shallow")
    code, output, _ = repo.check("HEAD")
    assert code == 2 and "shallow" in output


def test_folder_outside_git_and_internal_errors_cannot_be_checked(repo, tmp_path, monkeypatch):
    monkeypatch.setattr(checker, "report", None)
    assert repo.check()[0] == 2

    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path.parent))
    monkeypatch.chdir(tmp_path)
    code, output, _ = repo.check()
    assert code == 2 and "not a git repository" in output


def test_compares_with_the_merge_base_after_main_moved(repo):
    repo.git("checkout", "-q", "-b", "feature")
    repo.git("checkout", "-q", "main")
    repo.write(NEW, "def test_later():\n    assert 3 > 2\n")
    repo.commit()
    repo.git("checkout", "-q", "feature")
    repo.write("tests/test_stelă nouă.py", "def test_căzătoare():\n    assert 3 > 1\n")  # neadaugat in git

    code, output, _ = repo.check()

    assert code == 0, output
    assert "tests/test_stelă nouă.py :: test_căzătoare" in output and "test_later" not in output


def test_command_line_exit_code_from_a_subfolder(repo):
    repo.delete(TWO)

    # ca in CI: proces separat, fara importul aplicatiei sau al testelor
    result = subprocess.run([sys.executable, checker.__file__, "--base", "main"], cwd=repo.root / "app",
                            capture_output=True, encoding="utf-8")

    assert result.returncode == 1, result.stderr
    assert f"[deleted-test-file] {TWO}" in result.stdout
