"""Compare the tests of the working tree with the merge base of a branch.

    python tools/verification/check_test_integrity.py --base origin/main

Exit codes: 0 = ok, 1 = unjustified violations, 2 = the check could not be done.
Tests are parsed with ast, never imported. Exceptions: integrity_exceptions.toml.

Human review stays necessary. Not detected, for example: wider tolerances, changed expected values, early
returns, always-true asserts, changed skip conditions, marks behind an alias, tests disabled with del, __test__
or a condition around them, a shorter case list kept in a variable, inherited tests, pytest.exit, folders ignored
by pytest, hooks in plugins. A workflow change gives only a warning unless it touches a line with pytest itself:
look for a new "if:", other triggers or paths. A pull request is checked by its own copy of this tool.
"""

import argparse
import ast
import configparser
import re
import subprocess
import sys
import tomllib
import traceback
from collections import Counter, namedtuple
from dataclasses import dataclass
from pathlib import Path

TOOL_DIR = "tools/verification/"
EXCEPTIONS_FILE = TOOL_DIR + "integrity_exceptions.toml"
RULES = {"deleted-test-file", "removed-test", "new-exclusion", "pytest-config", "ci-command", "unparsable"}
EXCLUSIONS = {"skip", "skipif", "xfail", "importorskip", "skipIf", "skipUnless", "expectedFailure", "SkipTest"}
COLLECTION_HOOKS = {"collect_ignore", "collect_ignore_glob", "pytest_collection_modifyitems", "pytest_ignore_collect",
                    "pytest_collect_file", "pytest_itemcollected", "pytest_deselected"}
COLLECTION_SETTINGS = ("addopts", "testpaths", "python_files", "python_classes", "python_functions", "norecursedirs")

WORKFLOW = re.compile(r"\.github/workflows/[^/]+\.ya?ml")
TEST_CODE = re.compile(r"tests/.*\.py|(.*/)?conftest\.py")
TEST_FILE = re.compile(r"tests/(.*/)?(test_[^/]*|[^/]*_test)\.py")
CONFIG_FILE = re.compile(r"(.*/)?(\.?pytest\.(ini|toml)|pyproject\.toml|tox\.ini|setup\.cfg)")
RELEVANT = re.compile("|".join(["tests/.*", f"{TOOL_DIR}.*", WORKFLOW.pattern, TEST_CODE.pattern, CONFIG_FILE.pattern]))

Change = namedtuple("Change", "status old new before after")  # status: A, M, R, D; before si after: continutul


class CheckError(Exception):
    """The check cannot be done (exit code 2)."""


@dataclass
class Test:
    path: str
    name: str
    body: str
    checks: int
    cases: int  # doar cele scrise direct in parametrize
    skips: int = 0
    network: bool = False

    def __str__(self):
        return f"{self.path} :: {self.name}"


def git(*args, cwd=None) -> bytes:
    result = subprocess.run(["git", "--no-optional-locks", *args], cwd=cwd, capture_output=True)
    if result.returncode:
        raise CheckError(f"git {' '.join(args)} failed: {result.stderr.decode('utf-8', 'replace').strip()}")
    return result.stdout


def read_changes(base: str) -> tuple[str, list[Change]]:
    root, shallow = git("rev-parse", "--show-toplevel", "--is-shallow-repository").decode().splitlines()
    if shallow == "true":
        raise CheckError("the history is shallow, fetch it completely")
    commit = git("merge-base", f"{base}^{{commit}}", "HEAD").decode().strip()
    diff = git("diff", "--name-status", "-z", "-M", "--no-relative", commit, "--", cwd=root).decode()
    untracked = git("ls-files", "-z", "--others", "--exclude-standard", cwd=root).decode()

    entries = [("A", path, path) for path in untracked.split("\0")[:-1]]
    fields = iter(diff.split("\0")[:-1])
    for status, old in zip(fields, fields):
        entries.append((status[0].replace("T", "M"), old, next(fields) if status[0] == "R" else old))
    changes = []
    for status, old, new in entries:
        if RELEVANT.fullmatch(old) or RELEVANT.fullmatch(new):
            before = None if status == "A" else git("cat-file", "blob", f"{commit}:{old}", cwd=root)
            after = None if status == "D" else Path(root, new).read_bytes()
            changes.append(Change(status, old, new, before, after))
    return commit, changes


def last_name(node) -> str:
    """pytest.mark.skip -> skip; a call is read as the function it calls."""
    node = node.func if isinstance(node, ast.Call) else node
    return getattr(node, "attr", None) or getattr(node, "id", "")


class Module:
    """The tests, fixtures and exclusions of one Python file."""

    def __init__(self, path: str, source: bytes | None):
        self.path, self.tests, self.fixtures, self.duplicates = path, {}, {}, set()
        self.skips, self.network, self.names = Counter(), set(), set()  # pe functie, clasa sau "<module>"
        self._walk(ast.parse(source or b""), "", bool(TEST_FILE.fullmatch(path)), in_function=False)
        for name, test in self.tests.items():
            test.skips = self.skips[name]
            test.network = any(scope == "<module>" or f"{name}::".startswith(f"{scope}::") for scope in self.network)

    def _walk(self, node, scope, collected, in_function):
        for child in ast.iter_child_nodes(node):
            self._record_name(child, scope or "<module>")
            name = (f"{scope}::" if scope else "") + (getattr(child, "name", None) or "")
            if in_function or not isinstance(child, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
                self._walk(child, scope, collected, in_function)
            elif isinstance(child, ast.ClassDef):
                is_test = child.name.startswith("Test") or "TestCase" in map(last_name, child.bases)
                self._walk(child, name, collected and is_test, in_function=False)
            else:
                self._add_function(child, name, collected)
                self._walk(child, name, collected, in_function=True)

    def _record_name(self, node, scope):
        name = getattr(node, "asname", None) or getattr(node, "name", None) or last_name(node)
        self.names.add(name)
        if isinstance(node, (ast.Name, ast.Attribute)):
            self.skips[scope] += name in EXCLUSIONS
            if name == "network" and isinstance(node, ast.Attribute) and last_name(node.value) == "mark":
                self.network.add(scope)

    def _add_function(self, node, name, collected):
        if "fixture" in map(last_name, node.decorator_list):
            self.fixtures[name] = ast.dump(node)
        elif collected and node.name.startswith("test"):
            if name in self.tests:
                self.duplicates.add(name)
            body = "\n".join(map(ast.dump, [node.args, *node.body]))
            checks = sum(isinstance(item, ast.Assert) or isinstance(item, ast.Call) and last_name(item) == "raises"
                         for item in ast.walk(node))
            cases = [len(values.elts) for mark in node.decorator_list if last_name(mark) == "parametrize"
                     for values in mark.args[1:2] + [item.value for item in mark.keywords if item.arg == "argvalues"]
                     if isinstance(values, (ast.List, ast.Tuple))]
            self.skips[name] += cases.count(0)  # pytest sare testul fara cazuri
            self.tests[name] = Test(self.path, name, body, checks, sum(cases))


class Comparison:
    def __init__(self, changes: list[Change]):
        self.violations, self.warnings = [], []
        self.pairs, self.moved, self.lost, self.added, self.modules = [], [], [], [], []
        for change in changes:
            if change.new.startswith(TOOL_DIR) or WORKFLOW.fullmatch(change.old):
                self.warnings.append(f"{change.new}: part of the verification changed, it needs a human reviewer")
            elif change.status != "A" and not TEST_FILE.fullmatch(change.old):
                self.warnings.append(f"{change.old}: shared test file or pytest configuration changed")
            if TEST_CODE.fullmatch(change.old) or TEST_CODE.fullmatch(change.new):
                self._read_modules(change)
            before, after = pytest_section(change.old, change.before), pytest_section(change.new, change.after)
            if before != after:
                self.fail("pytest-config", change.new, "", f"pytest settings changed: {before} -> {after}")
            self._check_workflow(change)
        self._find_moved_tests()
        for change, before, after in self.modules:
            self._check_lost_tests(change, before, after)
            self._check_exclusions(change, before, after)
        for old, new in self.pairs + self.moved:
            self._compare_tests(old, new)
        self.warnings += [f"{test}: new network test, not run by default" for test in self.added if test.network]

    def fail(self, rule, path, test, message):
        self.violations.append((rule, path, test, message))

    def _read_modules(self, change):
        before = Module(change.old, change.before)
        try:
            after = Module(change.new, change.after)
        except (SyntaxError, ValueError) as error:
            self.fail("unparsable", change.new, "", str(error))
            return
        self.modules.append((change, before, after))
        self.pairs += [(test, after.tests[name]) for name, test in before.tests.items() if name in after.tests]
        self.lost += [test for name, test in before.tests.items() if name not in after.tests]
        self.added += [test for name, test in after.tests.items() if name not in before.tests]
        for name, text in before.fixtures.items():
            if after.fixtures.get(name) != text:
                self.warnings.append(f"{change.old} :: {name}: fixture changed, moved or removed")
        new_hooks = (after.names - before.names) & COLLECTION_HOOKS
        if new_hooks and change.new.endswith("conftest.py"):
            self.fail("pytest-config", change.new, "", f"changes which tests are collected: {sorted(new_hooks)}")

    def _find_moved_tests(self):
        """A lost test may reappear only as a test that is new in the diff, and only once."""
        for fields in (("name", "body"), ("body",), ("name",)):
            for old in list(self.lost):
                new = next((test for test in self.added
                            if all(getattr(test, field) == getattr(old, field) for field in fields)), None)
                if new:
                    self.lost.remove(old)
                    self.added.remove(new)
                    self.moved.append((old, new))
                    if fields == ("name",):
                        self.warnings.append(f"{old} -> {new}: matched only by name, the body is different")

    def _check_lost_tests(self, change, before, after):
        lost = [test for test in self.lost if test.path == change.old]
        if not TEST_FILE.fullmatch(change.old) or change.status != "D" and TEST_FILE.fullmatch(change.new):
            for test in lost:
                self.fail("removed-test", change.old, test.name, "the test no longer exists")
        elif before.tests and not lost:
            self.warnings.append(f"{change.old}: no longer collected, but all its tests were found in other files")
        else:
            self.fail("deleted-test-file", change.old, "", f"no longer collected by pytest, {len(lost)} tests lost")
        for name in after.duplicates - before.duplicates:
            self.fail("removed-test", change.new, name, "a second definition hides the first one")

    def _check_exclusions(self, change, before, after):
        known = before.skips + Counter({new.name: old.skips for old, new in self.moved if new.path == change.new})
        for scope, count in after.skips.items():
            if count > known[scope]:
                self.fail("new-exclusion", change.new, scope, f"skip / xfail uses: {known[scope]} -> {count}")

    def _compare_tests(self, old, new):
        if new.network and not old.network:
            self.fail("new-exclusion", new.path, new.name, "an existing test became a network test, not run by default")
        if new.checks < old.checks:
            self.warnings.append(f"{new}: fewer asserts / raises: {old.checks} -> {new.checks}")
        if new.cases < old.cases:
            self.warnings.append(f"{new}: fewer literal parametrize cases: {old.cases} -> {new.cases}")

    def _check_workflow(self, change):
        before, after = workflow_lines(change.old, change.before), workflow_lines(change.new, change.after)
        for line in before - after:
            if "pytest" in line or "check_test_integrity" in line:
                self.fail("ci-command", change.new, "", f"command removed or changed: {line}")
        for line in after - before:
            if "continue-on-error" in line or "PYTEST_ADDOPTS" in line:
                self.fail("ci-command", change.new, "", f"added: {line}")


def pytest_section(path: str, source: bytes | None) -> dict | None:
    if source is None or not CONFIG_FILE.fullmatch(path):
        return None
    text = source.decode("utf-8-sig").replace("\r\n", "\n")
    if path.endswith(".toml"):
        data = tomllib.loads(text)
        return data.get("tool", {}).get("pytest") if path.endswith("pyproject.toml") else data
    parser = configparser.ConfigParser(interpolation=None, allow_no_value=True)
    parser.read_string(text)
    title = "tool:pytest" if path.endswith("setup.cfg") else "pytest"
    section = dict(parser[title]) if parser.has_section(title) else None
    if path == "pytest.ini":  # markerii si celelalte setari se pot schimba liber
        return {key: (section or {}).get(key) for key in COLLECTION_SETTINGS}
    return section


def workflow_lines(path: str, source: bytes | None) -> Counter:
    text = (source or b"").decode("utf-8", "replace") if WORKFLOW.fullmatch(path) else ""
    return Counter(line.strip() for line in text.splitlines() if not line.strip().startswith("#"))


def read_exceptions(source: bytes | None) -> list[dict]:
    try:
        data = tomllib.loads((source or b"").decode("utf-8-sig"))
    except ValueError as error:
        raise CheckError(f"{EXCEPTIONS_FILE}: {error}") from error
    if data.keys() - {"exception"}:
        raise CheckError(f"{EXCEPTIONS_FILE}: only [[exception]] entries are allowed, found {sorted(data)}")
    entries = data.get("exception", [])
    for entry in entries:
        valid = ({"file", "rule", "reason"} <= entry.keys() <= {"file", "rule", "test", "reason", "approved_by"}
                 and all(isinstance(value, str) and value.strip() for value in entry.values())
                 and entry["rule"] in RULES and len(entry["reason"].strip()) >= 15
                 and ("test" in entry or entry["rule"] not in ("removed-test", "new-exclusion")))
        if not valid:
            raise CheckError(f"{EXCEPTIONS_FILE}: bad entry {entry}, see the rules at the top of the file")
    return entries


def new_exceptions(changes: list[Change]) -> dict:
    """{(rule, file, test): reason}, without the entries that already exist at the base: those are only history."""
    old, new = [], []
    for change in changes:
        if change.new == EXCEPTIONS_FILE:
            old, new = read_exceptions(change.before), read_exceptions(change.after)
    return {(entry["rule"], entry["file"], entry.get("test", "")): entry["reason"] for entry in new if entry not in old}


def print_group(title: str, lines: list):
    if lines:
        print(f"\n{title} ({len(lines)}):", *lines, sep="\n  ")


def report(commit: str, changes: list[Change]) -> int:
    approved = new_exceptions(changes)
    result = Comparison(changes)
    unused = approved.keys() - {violation[:3] for violation in result.violations}
    unjustified, justified = [], []
    for rule, path, test, message in result.violations:
        line = f"[{rule}] {path}" + (f" :: {test}" if test else "") + f" | {message}"
        if reason := approved.get((rule, path, test)):
            justified.append(f"{line} | reason: {reason}")
        else:
            unjustified.append(line)

    print(f"Test integrity: working tree compared with {commit[:12]}")
    for title, status in (("Added files", "A"), ("Modified files", "M"), ("Renamed files", "R"), ("Deleted files", "D")):
        files = [change for change in changes if change.status == status]
        print_group(title, [f"{change.old} -> {change.new}" if status == "R" else change.new for change in files])
    print_group("Added tests", result.added)
    print_group("Moved or renamed tests", [f"{old} -> {new}" for old, new in result.moved])
    print_group("Removed tests", result.lost)
    print_group("Warnings", result.warnings + [f"unused exception: {key}" for key in sorted(unused)])
    print_group("Applied exceptions", justified)
    print_group("VIOLATIONS", unjustified)
    print("\nNote: this tool cannot detect every semantic weakening of a test. Human review stays necessary.")
    advice = f"FAILED. Restore the tests or justify each violation in {EXCEPTIONS_FILE}."
    print(f"Result: {advice if unjustified else 'OK'}")
    return 1 if unjustified else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", required=True, help="branch or commit to compare with, for example origin/main")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    try:
        return report(*read_changes(args.base))
    except Exception as error:  # orice altceva decat un raport complet inseamna "neverificat"
        if not isinstance(error, CheckError):
            traceback.print_exc()
        print(f"Result: CANNOT CHECK. {error!r}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
