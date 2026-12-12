"""Tests for skills/ws._meta/ws-status.py, the status of a spec's change that diagrams are coloured from.

Each test builds a throwaway git repository with a spec, test files and JUnit results, runs the script
on it, and reads the JSON it prints. Run directly or through `make ws-test` (`build/ws-status.test.sh`).
"""
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "skills" / "ws._meta" / "ws-status.py"

REQUIREMENTS = """\
# Feature: demo

## Context

### Acceptance criteria

{criteria}

### Out of scope

- Nothing.
"""


def requirements(*criteria):
    return REQUIREMENTS.format(criteria="\n".join(f"- {c}" for c in criteria))


def task(n, delivers, touches, done=False, extra=""):
    """One task entry, as /ws.3-tasks writes it."""
    return textwrap.dedent(f"""\
        ### Task {n} [autonomous]: Task number {n}

        - [{'x' if done else ' '}] **Goal**: something observable
        - **Delivers**: {delivers}
        - **Touches**: {touches}
        """) + extra + "\n"


def junit(*cases):
    """A JUnit file holding (classname, name, outcome) cases; outcome passed, failure, error or skipped."""
    body = []
    for cls, name, outcome in cases:
        inner = "" if outcome == "passed" else f"<{outcome} message='x'/>"
        body.append(f'<testcase classname="{cls}" name="{name}" time="0.1">{inner}</testcase>')
    return f'<?xml version="1.0"?><testsuite name="t" tests="{len(cases)}">{"".join(body)}</testsuite>'


class Project:
    """A throwaway git repository; files given as {path: text}, citations written as CITE: so this file
    doesn't cite the fixtures' made-up spec itself."""

    def __init__(self, files):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "test")
        self.write(files)
        self.commit("start")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True, text=True).stdout.strip()

    def write(self, files):
        for name, text in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(text).replace("CITE:", "AC:"))

    def commit(self, message, files=None):
        if files:
            self.write(files)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "--short", "HEAD")

    def status(self, *args, spec="specs/demo"):
        r = subprocess.run([sys.executable, str(SCRIPT), str(self.root / spec), *args], cwd=self.root, capture_output=True, text=True)
        if r.returncode != 0:
            raise AssertionError(f"exit {r.returncode}: {r.stderr}")
        return json.loads(r.stdout)

    def close(self):
        self._tmp.cleanup()


class Case(unittest.TestCase):
    def project(self, files):
        p = Project(files)
        self.addCleanup(p.close)
        return p


def criterion(st, cid):
    return next(c for c in st["criteria"] if c["id"] == cid)


PY_TEST = """\
def test_one():
    # CITE: demo AC-1
    assert True
"""


class ItemStates(Case):
    """AC-1: an item's state comes from the tasks naming it and the criteria they deliver."""

    def test_items_are_planned_partly_built_unconfirmed_or_built(self):
        # AC: diagrams AC-1
        p = self.project({
            "specs/demo/requirements.md": requirements("AC-1: one", "AC-2: two"),
            "specs/demo/tasks.md": "# Tasks\n\n" + task(1, "AC-1", "src/a.py, src/b.py", done=True)
                                   + task(2, "AC-1", "src/b.py, src/c.py") + task(3, "AC-2", "src/d.py", done=True),
            "src/a.py": "", "src/b.py": "", "src/c.py": "", "src/d.py": "",
            "tests/test_one.py": PY_TEST,
            "out/junit.xml": junit(("tests.test_one", "test_one", "passed")),
        })
        items = p.status("--junit", "out/junit.xml")["items"]
        self.assertEqual(items["src/a.py"]["state"], "built")
        self.assertEqual(items["src/b.py"]["state"], "partial")
        self.assertEqual(items["src/c.py"]["state"], "planned")
        self.assertEqual(items["src/d.py"]["state"], "unconfirmed")  # task 3 finished, AC-2 has no test
        self.assertEqual(items["src/a.py"]["criteria"], ["AC-1"])
        self.assertEqual([t["n"] for t in items["src/b.py"]["tasks"]], [1, 2])

    def test_a_finished_item_whose_criterion_fails_is_unconfirmed(self):
        # AC: diagrams AC-1
        p = self.project({
            "specs/demo/requirements.md": requirements("AC-1: one"),
            "specs/demo/tasks.md": "# Tasks\n\n" + task(1, "AC-1", "src/a.py", done=True),
            "src/a.py": "", "tests/test_one.py": PY_TEST,
            "out/junit.xml": junit(("tests.test_one", "test_one", "failure")),
        })
        st = p.status("--junit", "out/junit.xml")
        self.assertEqual(criterion(st, "AC-1")["state"], "failing")
        self.assertEqual(st["items"]["src/a.py"]["state"], "unconfirmed")

    def test_a_finished_task_naming_a_missing_file_is_flagged(self):
        # AC: diagrams AC-1
        p = self.project({
            "specs/demo/requirements.md": requirements("AC-1: one"),
            "specs/demo/tasks.md": "# Tasks\n\n" + task(1, "AC-1", "src/gone.py, src/dir/", done=True),
            "src/dir/x.py": "",
        })
        items = p.status()["items"]
        self.assertEqual(items["src/gone.py"]["flags"], ["a finished task names it, but no such file exists"])
        self.assertEqual(items["src/dir/"]["files"], ["src/dir/x.py"])
        self.assertEqual(items["src/dir/"]["flags"], [])


class ChangeMarks(Case):
    """AC-1: an item's kind of change comes from a "(new)" or "(removed)" mark on its Touches entry."""

    def test_marked_entries_are_new_or_removed_and_unmarked_ones_changed(self):
        # AC: diagrams AC-1
        p = self.project({
            "specs/demo/requirements.md": requirements("AC-1: one"),
            "specs/demo/tasks.md": "# Tasks\n\n" + task(1, "AC-1", "src/a.py (new), src/gone.py (removed), src/b.py", done=True),
            "src/a.py": "", "src/b.py": "",
        })
        items = p.status()["items"]
        self.assertEqual({k: v["change"] for k, v in items.items()}, {"src/a.py": "new", "src/gone.py": "removed", "src/b.py": "changed"})
        self.assertEqual(items["src/gone.py"]["flags"], [])  # removed on purpose: its absence is no surprise


class CriterionResults(Case):
    """AC-2: a criterion's state comes from its citing tests' JUnit results, never from a test run."""

    def test_results_come_from_the_junit_case_of_the_citing_test(self):
        # AC: diagrams AC-2
        p = self.project({
            "specs/demo/requirements.md": requirements("AC-1: one", "AC-2: two", "AC-3: three"),
            "tests/test_x.py": """\
                def test_passes():
                    # CITE: demo AC-1
                    pass

                class TestGroup:
                    def test_param(self):
                        # CITE: demo AC-2
                        pass

                def test_never_ran():
                    # CITE: demo AC-3
                    pass
                """,
            "out/junit.xml": junit(("tests.test_x", "test_passes", "passed"),
                                   ("tests.test_x.TestGroup", "test_param[a]", "passed"),
                                   ("tests.test_x.TestGroup", "test_param[b]", "failure")),
        })
        st = p.status("--junit", "out/junit.xml")
        self.assertEqual(criterion(st, "AC-1")["state"], "passing")
        self.assertEqual(criterion(st, "AC-1")["tests"][0]["name"], "test_passes")
        self.assertEqual(criterion(st, "AC-2")["state"], "failing")  # one failing parametrisation fails the test
        self.assertEqual(criterion(st, "AC-3")["state"], "not run")
        self.assertEqual(st["results"]["unmatched"], [{"file": "tests/test_x.py", "line": 11, "name": "test_never_ran",
                                                       "reason": "no JUnit case of this name"}])
        self.assertEqual(st["results"]["files"], ["out/junit.xml"])
        self.assertIsNotNone(st["results"]["written"])

    def test_a_name_shared_by_two_files_matches_by_the_citing_file(self):
        # AC: diagrams AC-2
        p = self.project({
            "specs/demo/requirements.md": requirements("AC-1: one"),
            "tests/test_alpha.py": "def test_same():\n    # CITE: demo AC-1\n    pass\n",
            "tests/test_beta.py": "def test_same():\n    pass\n",
            "out/junit.xml": junit(("tests.test_alpha", "test_same", "passed"), ("tests.test_beta", "test_same", "failure")),
        })
        self.assertEqual(criterion(p.status("--junit", "out/junit.xml"), "AC-1")["state"], "passing")

    def test_without_results_a_cited_criterion_is_not_run_and_an_uncited_one_untested(self):
        # AC: diagrams AC-2
        p = self.project({
            "specs/demo/requirements.md": requirements("AC-1: one", "AC-2: two", "AC-3: three"),
            "tests/test_x.py": """\
                def test_a():
                    # CITE: demo AC-1
                    pass

                @pytest.mark.skip
                def test_b():
                    # CITE: demo AC-2
                    pass
                """,
        })
        st = p.status()
        self.assertEqual(st["tests"], "no test results found")
        self.assertEqual(criterion(st, "AC-1")["state"], "not run")
        self.assertEqual(criterion(st, "AC-2")["tests"][0]["status"], "pending")
        self.assertEqual(criterion(st, "AC-2")["state"], "untested")
        self.assertEqual(criterion(st, "AC-3")["state"], "untested")
        self.assertEqual(st["results"]["unmatched"], [])

    def test_results_are_found_through_the_verification_binding(self):
        # AC: diagrams AC-2
        p = self.project({
            "WHITTLESPEC.md": "## Verification\nBinding: make check\nResults: out/*.xml\n\n## Work ledger\nBinding: local\n",
            "specs/demo/requirements.md": requirements("AC-1: one"),
            "tests/test_x.py": "def test_a():\n    # CITE: demo AC-1\n    pass\n",
            "out/one.xml": junit(("tests.test_x", "test_a", "passed")),
            "out/two.xml": junit(("tests.test_y", "test_other", "passed")),
        })
        st = p.status()
        self.assertEqual(st["results"]["files"], ["out/one.xml", "out/two.xml"])
        self.assertEqual(criterion(st, "AC-1")["state"], "passing")

    def test_cpp_and_scenario_names_match_their_cases(self):
        # AC: diagrams AC-2
        p = self.project({
            "specs/demo/requirements.md": requirements("AC-1: one", "AC-2: two"),
            "tests/order_test.cpp": 'TEST_CASE("an order is accepted") {\n    // CITE: demo AC-1\n}\n',
            "features/order.feature": "Feature: orders\n  Scenario: a late order is refused\n    # CITE: demo AC-2\n    Given x\n",
            "out/junit.xml": junit(("order_test.global", "an order is accepted", "passed"),
                                   ("orders", "a late order is refused", "passed")),
        })
        st = p.status("--junit", "out/junit.xml")
        self.assertEqual([criterion(st, c)["state"] for c in ("AC-1", "AC-2")], ["passing", "passing"])

    def test_a_demo_criterion_passes_once_a_finished_task_records_its_demo(self):
        # AC: diagrams AC-2
        acceptance = "- **Acceptance**:\n  1. AC-1: the light blinks -- **Demo**: power the board, watch the LED.\n"
        p = self.project({
            "specs/demo/requirements.md": requirements("AC-1 (demo): the light blinks", "AC-2 (demo): it beeps"),
            "specs/demo/tasks.md": "# Tasks\n\n" + task(1, "AC-1", "src/a.py", done=True, extra=acceptance)
                                   + task(2, "AC-2", "src/b.py", extra=acceptance.replace("AC-1", "AC-2")),
            "src/a.py": "", "src/b.py": "",
        })
        st = p.status()
        self.assertEqual(criterion(st, "AC-1")["state"], "passing")
        self.assertEqual(criterion(st, "AC-2")["state"], "untested")  # demo written down, task not finished

    def test_a_spec_without_numbered_criteria_gets_a_note(self):
        # AC: diagrams AC-2
        p = self.project({
            "specs/demo/requirements.md": REQUIREMENTS.format(criteria="- Given x, when y, then z"),
            "specs/demo/tasks.md": "# Tasks\n\n" + task(1, "AC-1", "src/a.py", done=True),
            "src/a.py": "",
        })
        st = p.status()
        self.assertEqual(st["criteria"], [])
        self.assertIn("/ws.refine", st["note"])
        self.assertEqual(st["items"]["src/a.py"]["state"], "built")


class StaleResults(Case):
    """AC-9: results older than the last change to a code or test file are marked stale."""

    def project_with_results(self):
        p = self.project({
            "specs/demo/requirements.md": requirements("AC-1: one"),
            "src/a.py": "a = 1\n", "src/gone.py": "g = 1\n", "tests/test_x.py": PY_TEST,
            "out/junit.xml": junit(("tests.test_x", "test_one", "passed")),
        })
        old = time.time() - 3600
        for f in p.root.rglob("*"):
            if ".git" not in f.parts:
                os.utime(f, (old - 60, old - 60))  # everything written before the test run...
        os.utime(p.root / "out/junit.xml", (old, old))  # ...which wrote its results an hour ago
        return p

    def test_results_are_current_when_nothing_changed_since(self):
        # AC: diagrams AC-9
        p = self.project_with_results()
        self.assertIsNone(p.status("--junit", "out/junit.xml")["results"]["stale"])

    def test_an_edited_code_file_makes_results_stale(self):
        # AC: diagrams AC-9
        p = self.project_with_results()
        (p.root / "src/a.py").write_text("a = 2\n")  # not committed
        stale = p.status("--junit", "out/junit.xml")["results"]["stale"]
        self.assertEqual(stale["newer"], ["src/a.py"])
        self.assertEqual(stale["count"], 1)

    def test_a_committed_change_to_a_test_makes_results_stale(self):
        # AC: diagrams AC-9
        p = self.project_with_results()
        p.commit("Change a test", {"tests/test_x.py": PY_TEST + "\ndef test_two():\n    pass\n"})
        self.assertEqual(p.status("--junit", "out/junit.xml")["results"]["stale"]["newer"], ["tests/test_x.py"])

    def test_a_deleted_file_makes_results_stale(self):
        # AC: diagrams AC-9
        p = self.project_with_results()
        (p.root / "src/gone.py").unlink()
        self.assertEqual(p.status("--junit", "out/junit.xml")["results"]["stale"]["newer"], ["src/gone.py"])
        p.git("rm", "-q", "--cached", "src/gone.py")
        p.commit("Remove gone")
        self.assertEqual(p.status("--junit", "out/junit.xml")["results"]["stale"]["newer"], ["src/gone.py"])

    def test_spec_and_document_edits_leave_results_current(self):
        # AC: diagrams AC-9
        p = self.project_with_results()
        p.commit("Edit the spec and a doc", {"specs/demo/requirements.md": requirements("AC-1: one, reworded"), "README.md": "hi\n"})
        self.assertIsNone(p.status("--junit", "out/junit.xml")["results"]["stale"])


FENCE = "`" * 3

def diagram(title, asked, *lines):
    """One diagram section of a spec's diagrams.md."""
    body = "\n".join(lines)
    return f"## {title}\n\n**Asked for**: {asked}\n\n{FENCE}mermaid\nflowchart TB\n{body}\n{FENCE}\n\n"


class CommittedDiagrams(Case):
    """AC-4: boxes of a committed diagram are checked against the items the tasks name."""

    def spec(self, diagrams):
        return self.project({
            "specs/demo/requirements.md": requirements("AC-1: one"),
            "specs/demo/tasks.md": "# Tasks\n\n" + task(1, "AC-1", "src/a.py (new), src/b.py") + task(2, "AC-1", "src/c/"),
            "specs/demo/diagrams.md": "# Diagrams: demo\n\n" + diagrams,
            "src/a.py": "", "src/b.py": "", "src/c/x.py": "",
        })

    def test_a_box_naming_an_unlisted_item_and_an_item_without_a_box_are_reported(self):
        # AC: diagrams AC-4
        p = self.spec(diagram("demo: structure", "the plan's structure diagram",
                              '  A["a.py"]', "  %% item A: src/a.py", '  Z["z.py"]', "  %% item Z: src/z.py",
                              '  C["c"]', "  %% item C: src/c/", '  Ctx["existing code"]'))
        st = p.status()
        self.assertEqual(st["diagrams"], [{"title": "demo: structure", "asked_for": "the plan's structure diagram", "boxes": 3,
                                           "unknown_boxes": [{"box": "Z", "item": "src/z.py"}], "dark_tasks": []}])
        self.assertEqual(st["unshown"], ["src/b.py"])

    def test_a_box_showing_part_of_a_file_names_the_file(self):
        # AC: diagrams AC-4
        p = self.spec(diagram("demo: structure", "parts", "  %% item A1: src/a.py (task 1)", "  %% item A2: src/a.py (task 1, removed)",
                              "  %% item B: src/b.py", "  %% item C: src/c/"))
        st = p.status()
        self.assertEqual(st["diagrams"][0]["unknown_boxes"], [])
        self.assertEqual(st["unshown"], [])

    def test_items_shown_in_any_of_the_specs_diagrams_count(self):
        # AC: diagrams AC-4
        p = self.spec(diagram("demo: one", "first", "  %% item A: src/a.py") + diagram("demo: two", "second", "  %% item B: src/b.py")
                      + diagram("demo: steps", "what the operator does", "  %% step S1: task 1"))
        st = p.status()
        self.assertEqual([d["title"] for d in st["diagrams"]], ["demo: one", "demo: two", "demo: steps"])
        self.assertEqual(st["unshown"], ["src/c/"])

    def test_process_diagrams_alone_are_not_checked_for_missing_items(self):
        # AC: diagrams AC-4
        p = self.spec(diagram("demo: steps", "what the operator does", "  %% step S1: task 1"))
        self.assertEqual(p.status()["unshown"], [])

    def test_a_task_no_box_of_a_diagram_shows_is_reported_for_that_diagram(self):
        # AC: diagrams AC-4
        p = self.spec(diagram("demo: one", "first", "  %% item A: src/a.py") + diagram("demo: two", "second", "  %% item C: src/c/"))
        self.assertEqual([d["dark_tasks"] for d in p.status()["diagrams"]], [[2], [1]])

    def test_a_box_showing_part_of_a_file_shows_only_the_tasks_it_names(self):
        # AC: diagrams AC-4
        p = self.project({"specs/demo/requirements.md": requirements("AC-1: one"),
                          "specs/demo/tasks.md": "# Tasks\n\n" + task(1, "AC-1", "src/a.py") + task(2, "AC-1", "src/a.py")
                          + task(3, "AC-1", "src/a.py"),
                          "specs/demo/diagrams.md": "# Diagrams: demo\n\n" + diagram("demo: parts", "parts", "  %% item A1: src/a.py (task 1)",
                                                                                       "  %% item A3: src/a.py (task 3, removed)"),
                          "src/a.py": ""})
        self.assertEqual(p.status()["diagrams"][0]["dark_tasks"], [2])

    def test_a_process_step_shows_the_tasks_it_names(self):
        # AC: diagrams AC-4
        p = self.spec(diagram("demo: steps", "what the operator does", "  %% step S1: tasks 1, 2"))
        self.assertEqual(p.status()["diagrams"][0]["dark_tasks"], [])

    def test_a_diagram_whose_boxes_name_nothing_shows_no_task(self):
        # AC: diagrams AC-4
        p = self.spec(diagram("demo: flow", "how it works", '  A["reads the reply"] --> B["writes the score"]'))
        self.assertEqual(p.status()["diagrams"][0]["dark_tasks"], [1, 2])

    def test_a_spec_without_committed_diagrams_has_none(self):
        # AC: diagrams AC-4
        p = self.project({"specs/demo/requirements.md": requirements("AC-1: one"),
                          "specs/demo/tasks.md": "# Tasks\n\n" + task(1, "AC-1", "src/a.py"), "src/a.py": ""})
        st = p.status()
        self.assertEqual((st["diagrams"], st["unshown"]), ([], []))


class UnplannedFiles(Case):
    """AC-3: files a finished task's commits changed without naming them come from ws-trace.py."""

    def test_unplanned_files_are_listed_with_their_commits(self):
        # AC: diagrams AC-3
        p = self.project({
            "specs/demo/requirements.md": requirements("AC-1: one"),
            "specs/demo/tasks.md": "# Tasks\n\n" + task(1, "AC-1", "src/a.py"),
            "src/a.py": "",
        })
        start = p.git("rev-parse", "--short", "HEAD")
        p.commit("Add a and a helper", {"src/a.py": "x = 1\n", "src/helper.py": "y = 2\n"})
        tasks_md = p.root / "specs/demo/tasks.md"
        text = tasks_md.read_text().replace("- [ ] **Goal**", "- [x] **Goal**").replace(
            "- **Delivers**", f"- **Started at**: {start}\n- **Delivers**")
        p.commit("Finish task 1", {"specs/demo/tasks.md": text})
        st = p.status()
        self.assertTrue(st["unplanned"]["checked"])
        self.assertEqual(list(st["unplanned"]["files"]), ["src/helper.py"])
        self.assertTrue(st["unplanned"]["files"]["src/helper.py"][0].endswith("Add a and a helper"))
        self.assertEqual(st["unplanned"]["code"], ["src/helper.py"])

    def test_a_finished_task_without_a_recorded_start_is_not_checked(self):
        # AC: diagrams AC-3
        p = self.project({
            "specs/demo/requirements.md": requirements("AC-1: one"),
            "specs/demo/tasks.md": "# Tasks\n\n" + task(1, "AC-1", "src/a.py", done=True),
            "src/a.py": "",
        })
        st = p.status()
        self.assertFalse(st["unplanned"]["checked"])
        self.assertIn("no finished task has a recorded start", st["unplanned"]["note"])


if __name__ == "__main__":
    unittest.main()


class ArchitectureDifferences(Case):
    """AC-10: the status carries the architecture check's differences, marked by whether this spec's tasks caused them."""

    def model_project(self, command=None):
        sys.path.insert(0, str(Path(__file__).parent))
        import ws_arch_test as arch
        p = self.project({**arch.CODE,
                          "fake-likec4.py": arch.FAKE_LIKEC4,
                          "fake-likec4.json": json.dumps({"validate": arch.VALID, "export": arch.AGREEING}),
                          "WHITTLESPEC.md": arch.BINDING.format(command=command or f"{sys.executable} fake-likec4.py"),
                          "specs/demo/requirements.md": requirements("AC-1: x"),
                          "specs/demo/tasks.md": "# Tasks\n\n" + task(1, "AC-1", "src/evaluator/score.py")})
        start = p.git("rev-parse", "--short", "HEAD")
        p.commit("task 1 started", {"specs/demo/tasks.md": "# Tasks\n\n" + task(1, "AC-1", "src/evaluator/score.py",
                                                                                     extra=f"- **Started at**: {start}\n")})
        p.commit("task 1 work\n\nTask: demo 1", {"src/evaluator/score.py": "from runner import main\n"})
        p.commit("other work\n\nTask: other 4", {"src/loose.py": ""})
        return p

    def test_differences_are_marked_caused_by_this_specs_tasks_or_not(self):
        # AC: architecture AC-10
        st = self.model_project().status()
        arch = st["architecture"]
        self.assertEqual((arch["state"], arch["caused"]), ("differ", 1))
        self.assertEqual([(d["caused"], d["text"].split(",")[0]) for d in arch["differences"]],
                         [(True, "evaluator imports runner"), (False, "src/loose.py belongs to no component")])

    def test_a_project_without_a_model_has_no_architecture_entry(self):
        # AC: architecture AC-10
        p = self.project({"specs/demo/requirements.md": requirements("AC-1: x"),
                          "specs/demo/tasks.md": "# Tasks\n\n" + task(1, "AC-1", "src/a.py")})
        self.assertNotIn("architecture", p.status())

    def test_a_model_that_cannot_be_checked_says_so(self):
        # AC: architecture AC-8
        st = self.model_project(command="no-such-likec4").status()
        self.assertEqual(st["architecture"]["state"], "not checked")
        self.assertIn("no-such-likec4", st["architecture"]["why"])

    def test_a_bound_model_missing_a_line_is_not_checked_rather_than_absent(self):
        # AC: architecture AC-8
        p = self.model_project()
        p.write({"WHITTLESPEC.md": "## Architecture model\nBinding: likec4\nModel: context/architecture/\n"})
        st = p.status()
        self.assertEqual(st["architecture"]["state"], "not checked")
        self.assertIn("Code", st["architecture"]["why"])
