"""Tests for skills/ws._meta/ws-trace.py, the report linking a spec's criteria to the tests citing them.

Each test builds a throwaway project with a spec and test files, runs the script on it, and reads the
JSON it prints. Run directly (`python3 build/ws_trace_test.py`) or through `make ws-test`, which runs
the `build/ws-trace.test.sh` wrapper.
"""
import json
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "skills" / "ws._meta" / "ws-trace.py"


def requirements(*criteria):
    """A requirements.md whose criteria section holds the given lines, as /ws.1-requirements writes it."""
    body = "\n".join(f"- {c}" for c in criteria)
    return f"# Feature: demo\n\n## Decisions\n\nNone open.\n\n---\n\n## Context\n\n### Acceptance criteria\n\n{body}\n\n### Out of scope\n\n- Nothing.\n"


def tasks(*entries):
    """A tasks.md with one task per (number, delivers) pair; delivers None leaves the line out."""
    out = ["# Tasks: demo", ""]
    for n, delivers in entries:
        out += [f"### Task {n} [autonomous]: Task {n}", "", "- [ ] **Goal**: something observable"]
        if delivers is not None:
            out.append(f"- **Delivers**: {delivers}")
        out += ["- **Touches**: src/a.py", ""]
    return "\n".join(out)


class Project:
    """A throwaway git repository with specs and test files."""

    def __init__(self, files):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        for name, text in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            # Fixtures write citations as 'CITE:' so this file doesn't cite made-up specs itself.
            path.write_text(textwrap.dedent(text).replace("CITE:", "AC:"))
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        subprocess.run(["git", "add", "-A"], cwd=self.root, check=True)

    def run(self, spec, *args):
        r = subprocess.run([sys.executable, str(SCRIPT), str(self.root / spec), *args], cwd=self.root, capture_output=True, text=True)
        return r

    def report(self, spec="specs/demo-spec"):
        r = self.run(spec)
        if r.returncode != 0:
            raise AssertionError(f"exit {r.returncode}: {r.stderr}")
        return json.loads(r.stdout)

    def close(self):
        self._tmp.cleanup()


def criterion(report, cid):
    return next(c for c in report["criteria"] if c["id"] == cid)


def gaps(report, kind):
    return [g for g in report["gaps"] if g["kind"] == kind]


class ProjectCase(unittest.TestCase):
    def project(self, files):
        p = Project(files)
        self.addCleanup(p.close)
        return p


class Criteria(ProjectCase):
    """Reading a spec's criteria from requirements.md."""

    def test_each_numbered_criterion_is_listed_with_its_number(self):
        """AC: traceability AC-1 (criteria start 'AC-n:')

        Boundaries: only the numbers and order; citations are tested separately.
        """
        # Arrange: a spec whose criteria are AC-1, AC-2 and AC-3, as /ws.1-requirements writes them
        # Act: report on the spec
        # Assert: three criteria, AC-1 to AC-3, in the order written, none removed or demo
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: Given a, then b.", "AC-2: Given c, then d.", "AC-3: Given e, then f.")})
        r = p.report()
        self.assertEqual([c["id"] for c in r["criteria"]], ["AC-1", "AC-2", "AC-3"])
        self.assertFalse(any(c["removed"] or c["demo"] for c in r["criteria"]))

    def test_a_criterion_wrapped_over_indented_lines_is_read_whole(self):
        """A long criterion is wrapped onto indented continuation lines; its text is all of them."""
        # Arrange: AC-1 wrapped over three lines, then AC-2 on one line
        # Act: report on the spec, and list its criteria for a retrofit
        # Assert: AC-1's text joins the three lines with single spaces; AC-2 is unaffected
        p = self.project({"specs/demo-spec/requirements.md": requirements(
            "AC-1: Given a model, When the agent builds\n  the first one, Then every component lists\n  the files it covers.",
            "AC-2: Given c, then d.")})
        r = p.report()
        self.assertEqual([c["text"] for c in r["criteria"]],
                         ["Given a model, When the agent builds the first one, Then every component lists the files it covers.",
                          "Given c, then d."])
        self.assertEqual(gaps(r, "unparsable"), [])

    def test_criteria_under_subheadings_of_the_criteria_section_are_listed(self):
        """A long criteria section is often grouped under its own subheadings; they don't end it."""
        # Arrange: '## Acceptance criteria' holding AC-1, then '### Reporting' holding AC-2,
        #          then the sibling '## Out of scope' holding a bullet
        # Act: report on the spec, and list its criteria for a retrofit
        # Assert: AC-1 and AC-2 both times; the out-of-scope bullet is neither listed nor unparsable
        text = ("# Feature: demo\n\n## Acceptance criteria\n\n- AC-1: Given a, then b.\n\n"
                "### Reporting\n\n- AC-2: Given c, then d.\n\n## Out of scope\n\n- Nothing.\n")
        p = self.project({"specs/demo-spec/requirements.md": text})
        r = p.report()
        self.assertEqual([c["id"] for c in r["criteria"]], ["AC-1", "AC-2"])
        self.assertEqual(gaps(r, "unparsable"), [])
        listed = json.loads(p.run("specs/demo-spec", "--retrofit").stdout)["retrofit"]["criteria"]
        self.assertEqual([c["id"] for c in listed], ["AC-1", "AC-2"])

    def test_a_removed_criterion_is_listed_as_removed(self):
        """AC: traceability AC-1 ('AC-n: (removed) ...' keeps its number)"""
        # Arrange: a spec where AC-2 was dropped and kept as 'AC-2: (removed) ...'
        # Act: report on the spec
        # Assert: AC-2 is listed and marked removed; it is not reported as uncited
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: Given a, then b.", "AC-2: (removed) Given c, then d.")})
        r = p.report()
        self.assertTrue(criterion(r, "AC-2")["removed"])
        self.assertNotIn("AC-2", [g["detail"].get("criterion") for g in gaps(r, "uncited")])

    def test_a_criterion_marked_demo_is_listed_as_demo(self):
        """AC: traceability AC-1 ('(demo)' marks a criterion no test can prove)"""
        # Arrange: a spec with 'AC-3 (demo): ...', proven by watching hardware
        # Act: report on the spec
        # Assert: AC-3 is marked demo; with no citing test it is still not reported as uncited
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-3 (demo): Given the rig, then the LED blinks.")})
        r = p.report()
        self.assertTrue(criterion(r, "AC-3")["demo"])
        self.assertEqual(gaps(r, "uncited"), [])

    def test_a_number_used_twice_is_reported(self):
        """Two criteria sharing a number make every citation of it ambiguous."""
        # Arrange: a spec where a hand edit left two criteria numbered AC-2
        # Act: report on the spec
        # Assert: a gap names AC-2 as used twice
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: Given a, then b.", "AC-2: Given c, then d.", "AC-2: Given e, then f.")})
        r = p.report()
        self.assertEqual([g["detail"]["criterion"] for g in gaps(r, "duplicate-criterion")], ["AC-2"])

    def test_an_unnumbered_bullet_among_the_criteria_is_reported_not_skipped(self):
        """Hand edits must surface, never silently drop a criterion."""
        # Arrange: a criteria section with one bullet written the old way, 'Given ..., then ...'
        # Act: report on the spec
        # Assert: a gap quotes that bullet as unparsable; the numbered ones are still listed
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: Given a, then b.", "Given c, then d.")})
        r = p.report()
        self.assertEqual([c["id"] for c in r["criteria"]], ["AC-1"])
        self.assertEqual([g["detail"]["text"] for g in gaps(r, "unparsable")], ["- Given c, then d."])

class Citations(ProjectCase):
    """Finding tests that cite a criterion."""

    def test_a_citation_in_a_python_test_links_the_test_to_the_criterion(self):
        """AC: traceability AC-4 (linked through 'AC: <spec> AC-n')"""
        # Arrange: a spec with AC-1, and a Python test whose comment cites criterion 1 of demo-spec
        # Act: report on the spec
        # Assert: AC-1 lists that file and line as a citation, not pending
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: Given a, then b."),
                          "tests/test_a.py": "def test_a():\n    # CITE: demo-spec AC-1 (b follows a)\n    assert True\n"})
        r = p.report()
        self.assertEqual(criterion(r, "AC-1")["citations"], [{"file": "tests/test_a.py", "line": 2, "pending": False}])

    def test_citations_in_c_feature_and_shell_files_are_found_too(self):
        """AC: traceability AC-4 (any non-Markdown file)"""
        # Arrange: one citation each in a C test, a .feature scenario comment and a shell test
        # Act: report on the spec
        # Assert: all three appear, each under its criterion
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x", "AC-2: y", "AC-3: z"),
                          "test/test_x.c": "/* CITE: demo-spec AC-1 */\nvoid test_x(void) {}\n",
                          "features/y.feature": "Feature: y\n  Scenario: y\n    # CITE: demo-spec AC-2\n",
                          "build/z.test.sh": "#!/bin/sh\n# CITE: demo-spec AC-3\n"})
        r = p.report()
        self.assertEqual([c["file"] for c in criterion(r, "AC-1")["citations"]], ["test/test_x.c"])
        self.assertEqual([c["file"] for c in criterion(r, "AC-2")["citations"]], ["features/y.feature"])
        self.assertEqual([c["file"] for c in criterion(r, "AC-3")["citations"]], ["build/z.test.sh"])

    def test_one_citation_can_name_several_criteria(self):
        """AC: traceability AC-4 (a test proving two criteria cites both at once)"""
        # Arrange: a test citing criteria 1 and 3 of demo-spec in one citation
        # Act: report on the spec
        # Assert: the same file and line appear under AC-1 and AC-3
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x", "AC-2: y", "AC-3: z"),
                          "tests/test_a.py": "# CITE: demo-spec AC-1, AC-3\ndef test_a(): pass\n"})
        r = p.report()
        self.assertEqual(len(criterion(r, "AC-1")["citations"]), 1)
        self.assertEqual(criterion(r, "AC-2")["citations"], [])
        self.assertEqual(criterion(r, "AC-3")["citations"], criterion(r, "AC-1")["citations"])

    def test_a_citation_of_another_spec_is_not_linked_to_this_one(self):
        """AC: traceability AC-4 (another spec's criterion stays unlinked)"""
        # Arrange: two specs both with AC-1; a test cites only the other spec's AC-1
        # Act: report on this spec
        # Assert: this spec's AC-1 has no citations and is reported uncited
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x"),
                          "specs/other-spec/requirements.md": requirements("AC-1: y"),
                          "tests/test_a.py": "# CITE: other-spec AC-1\ndef test_a(): pass\n"})
        r = p.report()
        self.assertEqual(criterion(r, "AC-1")["citations"], [])
        self.assertEqual([g["detail"]["criterion"] for g in gaps(r, "uncited")], ["AC-1"])
        self.assertEqual(gaps(r, "unknown-citation"), [])

    def test_old_forms_without_the_spec_name_are_not_linked(self):
        """AC: traceability AC-4 (no other way of linking: 'AC: R-3', 'AC 2')"""
        # Arrange: tests citing in the old forms, 'AC: R-1' and '(AC 1)'
        # Act: report on the spec
        # Assert: AC-1 has no citations; nothing is guessed from the old forms
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x"),
                          "tests/test_a.py": '"""AC: R-1 (x)"""\ndef test_a(): pass  # (AC 1)\n'})
        r = p.report()
        self.assertEqual(criterion(r, "AC-1")["citations"], [])

    def test_files_under_specs_and_markdown_files_are_not_searched(self):
        """Specs and docs quote citations as examples; they are not tests."""
        # Arrange: the citation form quoted in the spec's own plan.md and in a README
        # Act: report on the spec
        # Assert: neither file appears as a citation
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x"),
                          "specs/demo-spec/plan.txt": "tests cite 'CITE: demo-spec AC-1'\n",
                          "README.md": "Cite like this: CITE: demo-spec AC-1\n"})
        r = p.report()
        self.assertEqual(criterion(r, "AC-1")["citations"], [])

    def test_files_git_does_not_track_are_not_searched(self):
        """Virtual environments and build output hold copies and vendored code."""
        # Arrange: a citation in a file git ignores, such as one under .venv/
        # Act: report on the spec
        # Assert: that file does not appear
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x"), ".gitignore": ".venv/\n"})
        (p.root / ".venv").mkdir()
        (p.root / ".venv" / "copy.py").write_text("# CITE: demo-spec AC-1\n")
        r = p.report()
        self.assertEqual(criterion(r, "AC-1")["citations"], [])

    def test_a_citation_on_a_pending_test_is_reported_as_pending(self):
        """An unwritten placeholder proves nothing, even though it cites a criterion."""
        # Arrange: placeholders as /ws.tdd.idea writes them: a Python test skipped by a decorator
        #          two lines above its cited description, and a Jest 'test.todo(...)' with the
        #          citation on the same line
        # Act: report on the spec
        # Assert: both citations are marked pending, and each gets a pending-citation gap
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x", "AC-2: y"),
                          "tests/test_a.py": '@unittest.skip("TODO")\ndef test_a(self):\n    """CITE: demo-spec AC-1 (x)"""\n',
                          "tests/b.test.js": 'test.todo("b holds (CITE: demo-spec AC-2)");\n'})
        r = p.report()
        self.assertTrue(criterion(r, "AC-1")["citations"][0]["pending"])
        self.assertTrue(criterion(r, "AC-2")["citations"][0]["pending"])
        self.assertEqual(sorted(g["detail"]["criterion"] for g in gaps(r, "pending-citation")), ["AC-1", "AC-2"])

    def test_a_skip_marker_further_up_does_not_make_a_citation_pending(self):
        """Only markers on the citation's line or up to three lines above count."""
        # Arrange: a skipped test, then several lines later a real test with a citation
        # Act: report on the spec
        # Assert: the real test's citation is not pending
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x"),
                          "tests/test_a.py": '@unittest.skip("TODO")\ndef test_old(self):\n    pass\n\n\ndef test_a(self):\n    """CITE: demo-spec AC-1 (x)"""\n'})
        r = p.report()
        self.assertFalse(criterion(r, "AC-1")["citations"][0]["pending"])

    def test_a_spec_moved_to_completed_still_resolves(self):
        """Closing a spec moves it; citations of it must keep resolving."""
        # Arrange: a spec under specs/_completed/, and a test citing it by name
        # Act: report on the completed spec, and on an open spec whose tests cite it
        # Assert: the citation is linked in the first report and is not unknown in the second
        p = self.project({"specs/_completed/old-spec/requirements.md": requirements("AC-1: x"),
                          "specs/demo-spec/requirements.md": requirements("AC-1: y"),
                          "tests/test_a.py": "# CITE: old-spec AC-1\n# CITE: demo-spec AC-1\n"})
        self.assertEqual(len(criterion(p.report("specs/_completed/old-spec"), "AC-1")["citations"]), 1)
        self.assertEqual(gaps(p.report(), "unknown-citation"), [])

    def test_a_specs_directory_linked_from_elsewhere_still_searches_this_project(self):
        """Specs may live in another repository, linked in as specs/ (as in WhittleSpec itself)."""
        # Arrange: the spec in a separate directory, linked into the project as specs/, and a
        #          citing test in the project
        # Act: report on the spec through the link
        # Assert: the project's test is found, not the other directory's files
        p = self.project({"tests/test_a.py": "# CITE: demo-spec AC-1\n"})
        elsewhere = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x")})
        (p.root / "specs").symlink_to(elsewhere.root / "specs")
        r = p.report()
        self.assertEqual([c["file"] for c in criterion(r, "AC-1")["citations"]], ["tests/test_a.py"])

    def test_a_criterion_nothing_cites_is_reported_as_uncited(self):
        """The reviewer's main question: what is not proven by any test?"""
        # Arrange: a spec with AC-1 cited and AC-2 not
        # Act: report on the spec
        # Assert: one uncited gap, naming AC-2
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x", "AC-2: y"),
                          "tests/test_a.py": "# CITE: demo-spec AC-1\n"})
        r = p.report()
        self.assertEqual([g["detail"]["criterion"] for g in gaps(r, "uncited")], ["AC-2"])

class Delivery(ProjectCase):
    """Which tasks deliver each criterion, from the Delivers lines in tasks.md."""

    def test_each_criterion_lists_the_tasks_delivering_it(self):
        """AC: traceability AC-2 (a task's Delivers line names its criteria)"""
        # Arrange: three criteria; task 1 delivers AC-1 and AC-2, task 2 delivers AC-2 and AC-3
        # Act: report on the spec
        # Assert: AC-1 is delivered by task 1, AC-2 by tasks 1 and 2, AC-3 by task 2
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x", "AC-2: y", "AC-3: z"),
                          "specs/demo-spec/tasks.md": tasks((1, "AC-1, AC-2"), (2, "AC-2, AC-3"))})
        r = p.report()
        self.assertEqual([criterion(r, c)["tasks"] for c in ("AC-1", "AC-2", "AC-3")], [[1], [1, 2], [2]])
        self.assertEqual(gaps(r, "undelivered"), [])

    def test_a_criterion_no_task_delivers_is_reported(self):
        """AC: traceability AC-2 (a criterion in no Delivers line is reported before sign-off)"""
        # Arrange: two criteria, and tasks that only deliver the first
        # Act: report on the spec
        # Assert: one undelivered gap, naming AC-2
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x", "AC-2: y"),
                          "specs/demo-spec/tasks.md": tasks((1, "AC-1"))})
        self.assertEqual([g["detail"]["criterion"] for g in gaps(p.report(), "undelivered")], ["AC-2"])

    def test_a_removed_criterion_needs_no_task(self):
        """A dropped criterion is history; no task should deliver it."""
        # Arrange: AC-2 removed, and tasks delivering only AC-1
        # Act: report on the spec
        # Assert: no undelivered gap
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x", "AC-2: (removed) y"),
                          "specs/demo-spec/tasks.md": tasks((1, "AC-1"))})
        self.assertEqual(gaps(p.report(), "undelivered"), [])

    def test_a_task_without_a_delivers_line_is_reported(self):
        """A missing line must not quietly drop the task out of the coverage."""
        # Arrange: task 1 delivers AC-1; task 2 has no Delivers line
        # Act: report on the spec
        # Assert: a gap names task 2 as delivering nothing it says
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x"),
                          "specs/demo-spec/tasks.md": tasks((1, "AC-1"), (2, None))})
        self.assertEqual([g["detail"]["task"] for g in gaps(p.report(), "no-delivers-line")], [2])

    def test_a_delivers_line_naming_a_missing_criterion_is_reported(self):
        """A typo in a Delivers line would otherwise leave the real criterion undelivered unnoticed."""
        # Arrange: task 1 claims to deliver AC-7 of a spec with only AC-1
        # Act: report on the spec
        # Assert: a gap names task 1 and AC-7
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x"),
                          "specs/demo-spec/tasks.md": tasks((1, "AC-1, AC-7"))})
        self.assertEqual([g["detail"] for g in gaps(p.report(), "unknown-delivered")], [{"task": 1, "criterion": "AC-7"}])

    def test_before_tasks_exist_nothing_is_reported_undelivered(self):
        """Right after requirements are written there is no task file yet; that is not a gap."""
        # Arrange: a spec with criteria and no tasks.md
        # Act: report on the spec
        # Assert: no undelivered gap, and every criterion's task list is empty
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x")})
        r = p.report()
        self.assertEqual(gaps(r, "undelivered"), [])
        self.assertEqual(criterion(r, "AC-1")["tasks"], [])


GATE_TASKS = """# Tasks: demo

### Task 1 [pair]: Cited

- [x] **Goal**: something
- **Delivers**: AC-1
- **Acceptance**:
  1. AC-1 holds -- **Demo**: run it, see it

### Task 2 [checkpoint]: Shown on the rig

- [ ] **Goal**: something
- **Delivers**: AC-2, AC-1
- **Acceptance**:
  1. AC-2: variants report their verdicts on the rig
     -- **Demo**: on rig trio 2, run `bench cell variants`; the serial log shows each verdict

### Task 3 [autonomous]: Demo not written down

- [ ] **Goal**: something
- **Delivers**: AC-2
- **Acceptance**:
  1. The board does it -- **Demo**: flash it, watch

### Task 4 [autonomous]: Demo left empty

- [ ] **Goal**: something
- **Delivers**: AC-2
- **Acceptance**:
  1. AC-2 on the rig -- **Demo**:

### Task 5 [autonomous]: Not tested yet

- [ ] **Goal**: something
- **Delivers**: AC-3

### Task 6 [autonomous]: No Delivers line

- [ ] **Goal**: something
"""


class CompletionGate(ProjectCase):
    """`--task N`: whether task N may be marked complete."""

    def gate_project(self, test_file="# CITE: demo-spec AC-1\ndef test_a(): pass\n"):
        return self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x", "AC-2 (demo): the rig shows it", "AC-3: z"),
                             "specs/demo-spec/tasks.md": GATE_TASKS,
                             "tests/test_a.py": test_file})

    def test_a_task_whose_criteria_are_cited_may_complete(self):
        """AC: traceability AC-7 (a criterion with a passing citing test does not block)"""
        # Arrange: task 1 delivers AC-1, which a real test cites
        # Act: ask the gate about task 1
        # Assert: exit 0, nothing blocking, and the report holds only AC-1
        r = self.gate_project().run("specs/demo-spec", "--task", "1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual((out["task"]["id"], out["task"]["blocking"]), (1, []))
        self.assertEqual([c["id"] for c in out["criteria"]], ["AC-1"])

    def test_a_criterion_without_a_citing_test_blocks(self):
        """AC: traceability AC-7 (refused while a delivered criterion has no citing test)"""
        # Arrange: task 5 delivers AC-3, which nothing cites
        # Act: ask the gate about task 5
        # Assert: exit 1, and the blocking list names AC-3 and why
        r = self.gate_project().run("specs/demo-spec", "--task", "5")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(json.loads(r.stdout)["task"]["blocking"], [{"criterion": "AC-3", "reason": "no citing test"}])

    def test_a_citation_on_a_placeholder_test_blocks(self):
        """AC: traceability AC-7 (a pending citation is not a passing test)"""
        # Arrange: the only test citing AC-1 is still a skipped placeholder
        # Act: ask the gate about task 1
        # Assert: exit 1, AC-1 blocks because its only citing test is a placeholder
        p = self.gate_project('@unittest.skip("TODO")\ndef test_a(self):\n    """CITE: demo-spec AC-1"""\n')
        r = p.run("specs/demo-spec", "--task", "1")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(json.loads(r.stdout)["task"]["blocking"], [{"criterion": "AC-1", "reason": "only placeholder tests cite it"}])

    def test_a_demo_criterion_with_its_demo_written_down_does_not_block(self):
        """AC: traceability AC-7 (a demo criterion passes on the task's recorded demo)"""
        # Arrange: task 2 delivers AC-2, a demo criterion, and an acceptance item names AC-2 with a
        #          filled-in demo; it also delivers AC-1, cited by a test an earlier task wrote
        # Act: ask the gate about task 2
        # Assert: exit 0
        r = self.gate_project().run("specs/demo-spec", "--task", "2")
        self.assertEqual(r.returncode, 0, r.stdout)

    def test_a_demo_criterion_no_acceptance_item_names_blocks(self):
        """AC: traceability AC-7 (one unrelated demo must not cover a demo criterion)"""
        # Arrange: task 3 delivers AC-2 and has a demo, but no acceptance item names AC-2
        # Act: ask the gate about task 3
        # Assert: exit 1, AC-2 blocks for lack of a recorded demo
        r = self.gate_project().run("specs/demo-spec", "--task", "3")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(json.loads(r.stdout)["task"]["blocking"], [{"criterion": "AC-2", "reason": "no recorded demo"}])

    def test_a_demo_criterion_with_an_empty_demo_blocks(self):
        """AC: traceability AC-7 (naming the criterion is not enough; the demo must say something)"""
        # Arrange: task 4's acceptance item names AC-2 but its demo is empty
        # Act: ask the gate about task 4
        # Assert: exit 1, AC-2 blocks for lack of a recorded demo
        r = self.gate_project().run("specs/demo-spec", "--task", "4")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(json.loads(r.stdout)["task"]["blocking"], [{"criterion": "AC-2", "reason": "no recorded demo"}])

    def test_a_task_without_a_delivers_line_cannot_be_checked(self):
        """A task naming no criteria must not pass the gate by default."""
        # Arrange: task 6 has no Delivers line
        # Act: ask the gate about task 6
        # Assert: exit 2 with a message naming the missing line
        r = self.gate_project().run("specs/demo-spec", "--task", "6")
        self.assertEqual(r.returncode, 2)
        self.assertIn("Delivers", r.stderr)

    def test_an_unknown_task_cannot_be_checked(self):
        """A mistyped task number must fail loudly."""
        # Arrange: the task file has tasks 1 to 6
        # Act: ask the gate about task 9
        # Assert: exit 2 with a message naming task 9
        r = self.gate_project().run("specs/demo-spec", "--task", "9")
        self.assertEqual(r.returncode, 2)
        self.assertIn("9", r.stderr)


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()


def commit(root, files, message):
    """Write files and commit them; returns the commit's identifier."""
    for name, text in files.items():
        path = Path(root) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        git(root, "add", name)
    git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", message)
    return git(root, "rev-parse", "HEAD")


def task_entry(n, done, touches, extra=""):
    box = "x" if done else " "
    return f"### Task {n} [autonomous]: Task {n}\n\n- [{box}] **Goal**: something\n- **Delivers**: AC-1\n- **Touches**: {touches}\n{extra}\n"


class UnplannedFiles(ProjectCase):
    """Files a finished task's commits changed that its Touches line never named."""

    def history(self):
        """A project where task 1 ran over two commits: the first also changed an unplanned file."""
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x"),
                          "specs/demo-spec/tasks.md": "# Tasks\n\n" + task_entry(1, False, "src/a.py")})
        start = commit(p.root, {"README.txt": "base\n"}, "base")
        commit(p.root, {"src/a.py": "a = 1\n", "src/stray.py": "x = 1\n"}, "first half")
        tasks = "# Tasks\n\n" + task_entry(1, True, "src/a.py", f"- **Started at**: {start}")
        commit(p.root, {"src/a.py": "a = 2\n", "specs/demo-spec/tasks.md": tasks}, "second half, task ticked")
        return p

    def test_a_file_an_earlier_commit_of_the_task_changed_is_reported(self):
        """AC: traceability AC-6 (every commit from the recorded start to the ticking commit counts)"""
        # Arrange: task 1 started at the base commit, then two commits; the first also changed
        #          src/stray.py, which its Touches line doesn't name; the second ticked the task
        # Act: report on the spec
        # Assert: one unplanned gap for task 1 naming src/stray.py and the commit "first half";
        #         src/a.py and the spec's own tasks.md are not reported
        r = self.history().report()
        unplanned = gaps(r, "unplanned")
        self.assertEqual([(g["detail"]["task"], g["detail"]["file"]) for g in unplanned], [(1, "src/stray.py")])
        self.assertEqual([c["subject"] for c in unplanned[0]["detail"]["commits"]], ["first half"])

    def test_a_task_without_a_recorded_start_is_reported_uncheckable(self):
        """AC: traceability AC-6 (no recorded start: say it could not be checked, never guess)"""
        # Arrange: a finished task with no Started at line
        # Act: report on the spec
        # Assert: an unplanned-unchecked gap for that task, and no unplanned gap
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x")})
        commit(p.root, {"specs/demo-spec/tasks.md": "# Tasks\n\n" + task_entry(1, True, "src/a.py"), "src/b.py": "b\n"}, "done")
        r = p.report()
        self.assertEqual([g["detail"]["task"] for g in gaps(r, "unplanned-unchecked")], [1])
        self.assertEqual(gaps(r, "unplanned"), [])

    def test_a_marked_touches_entry_still_names_its_file(self):
        """AC: diagrams AC-3 (a "(new)" or "(removed)" mark on a Touches entry is not part of the path)"""
        # Arrange: task 1's Touches line marks src/a.py as new and src/old.py as removed; its commits
        #          change both
        # Act: report on the spec
        # Assert: no unplanned gap
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x"),
                          "specs/demo-spec/tasks.md": "# Tasks\n\n" + task_entry(1, False, "src/a.py (new), src/old.py (removed)"),
                          "src/old.py": "o\n"})
        start = commit(p.root, {"README.txt": "base\n"}, "base")
        git(p.root, "rm", "-q", "src/old.py")
        tasks = "# Tasks\n\n" + task_entry(1, True, "src/a.py (new), src/old.py (removed)", f"- **Started at**: {start}")
        commit(p.root, {"src/a.py": "a = 1\n", "specs/demo-spec/tasks.md": tasks}, "task ticked")
        self.assertEqual(gaps(p.report(), "unplanned"), [])

    def test_open_tasks_are_not_checked(self):
        """An open task has no finishing commit yet; that is not a gap."""
        # Arrange: one open task with a recorded start
        # Act: report on the spec
        # Assert: neither unplanned nor unplanned-unchecked gaps
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x")})
        start = commit(p.root, {"README.txt": "base\n"}, "base")
        commit(p.root, {"specs/demo-spec/tasks.md": "# Tasks\n\n" + task_entry(1, False, "src/a.py", f"- **Started at**: {start}")}, "started")
        r = p.report()
        self.assertEqual(gaps(r, "unplanned") + gaps(r, "unplanned-unchecked"), [])

    def interleaved(self, trailers):
        """Task 1 (Touches src/a.py) started at base; three commits land before it is ticked.

        Its own commit changes src/a.py and src/stray.py; another task's commit changes src/a.py and
        src/theirs.py; a commit with no trailer changes only src/unrelated.py. With trailers, task 1's
        commits end in 'Task: demo-spec 1' and the other's in 'Task: other-spec 2'.
        """
        own, theirs = ("\n\nTask: demo-spec 1", "\n\nTask: other-spec 2") if trailers else ("", "")
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x"),
                          "specs/demo-spec/tasks.md": "# Tasks\n\n" + task_entry(1, False, "src/a.py")})
        start = commit(p.root, {"README.txt": "base\n"}, "base")
        commit(p.root, {"src/a.py": "a = 1\n", "src/stray.py": "x\n"}, "task 1 work" + own)
        commit(p.root, {"src/a.py": "a = 2\n", "src/theirs.py": "t\n"}, "other task's work" + theirs)
        commit(p.root, {"src/unrelated.py": "u\n"}, "untracked work")
        tasks = "# Tasks\n\n" + task_entry(1, True, "src/a.py", f"- **Started at**: {start}")
        commit(p.root, {"specs/demo-spec/tasks.md": tasks}, "task 1 ticked" + own)
        return p

    def test_with_task_trailers_only_the_tasks_own_commits_count(self):
        """Commits carry 'Task: <spec> <task>' so parallel sessions on one branch don't leak into each other's checks."""
        # Arrange: interleaved history with trailers
        # Act: report on the spec
        # Assert: the only unplanned file is src/stray.py from task 1's own commit; the other task's
        #         src/theirs.py and the untrailered src/unrelated.py are not reported
        r = self.interleaved(trailers=True).report()
        self.assertEqual([g["detail"]["file"] for g in gaps(r, "unplanned")], ["src/stray.py"])

    def test_without_trailers_a_commit_counts_when_it_changed_a_named_file(self):
        """Fallback for history without trailers: a commit that changed none of the task's files is other work."""
        # Arrange: the same interleaved history without trailers
        # Act: report on the spec
        # Assert: src/stray.py and src/theirs.py are reported (their commits changed src/a.py);
        #         src/unrelated.py is not (its commit changed no file task 1 names)
        r = self.interleaved(trailers=False).report()
        self.assertEqual(sorted(g["detail"]["file"] for g in gaps(r, "unplanned")), ["src/stray.py", "src/theirs.py"])

    def test_directories_and_python_modules_in_touches_count_as_planned(self):
        """AC: traceability AC-3 (Touches entries: paths, directories ending in '/', dotted modules)"""
        # Arrange: a task touching 'docs/', the module 'bench.variants' and the file 'Makefile';
        #          its commits change docs/x.txt, src/bench/variants.py and Makefile
        # Act: report on the spec
        # Assert: no unplanned gap
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x")})
        start = commit(p.root, {"src/bench/__init__.py": "", "README.txt": "base\n"}, "base")
        tasks = "# Tasks\n\n" + task_entry(1, True, "docs/, bench.variants, Makefile", f"- **Started at**: {start}")
        commit(p.root, {"docs/x.txt": "x\n", "src/bench/variants.py": "v\n", "Makefile": "all:\n", "specs/demo-spec/tasks.md": tasks}, "done")
        self.assertEqual(gaps(p.report(), "unplanned"), [])

    def test_spec_and_code_in_separate_repositories_use_the_commit_line(self):
        """AC: traceability AC-6 (where the task file lives in another repository, the Commit line names the finish)"""
        # Arrange: specs/ linked in from a second repository; the code repository has a start
        #          commit and a task commit that also changes an unplanned file; the task names both
        # Act: report on the spec
        # Assert: the unplanned file is reported for the task
        p = self.project({})
        start = commit(p.root, {"README.txt": "base\n"}, "base")
        finish = commit(p.root, {"src/a.py": "a\n", "src/stray.py": "s\n"}, "the task's work")
        specs = self.project({})
        tasks = "# Tasks\n\n" + task_entry(1, True, "src/a.py", f"- **Started at**: {start}\n- **Commit**: {finish}")
        commit(specs.root, {"specs/demo-spec/requirements.md": requirements("AC-1: x"), "specs/demo-spec/tasks.md": tasks}, "spec")
        (p.root / "specs").symlink_to(specs.root / "specs")
        r = p.report()
        self.assertEqual([g["detail"]["file"] for g in gaps(r, "unplanned")], ["src/stray.py"])

    def test_separate_repositories_without_a_commit_line_are_uncheckable(self):
        """AC: traceability AC-6 (the ticking commit lives in the wrong repository; don't use it)"""
        # Arrange: as above, but the finished task has no Commit line
        # Act: report on the spec
        # Assert: an unplanned-unchecked gap for the task
        p = self.project({})
        start = commit(p.root, {"README.txt": "base\n"}, "base")
        specs = self.project({})
        tasks = "# Tasks\n\n" + task_entry(1, True, "src/a.py", f"- **Started at**: {start}")
        commit(specs.root, {"specs/demo-spec/requirements.md": requirements("AC-1: x"), "specs/demo-spec/tasks.md": tasks}, "spec")
        (p.root / "specs").symlink_to(specs.root / "specs")
        self.assertEqual([g["detail"]["task"] for g in gaps(p.report(), "unplanned-unchecked")], [1])


class TaskFiles(ProjectCase):
    """`--task N` lists the files the task's own commits changed, for the architecture check in the gate."""

    def in_flight(self, started=True):
        """Task 1, in flight since base: its own commits change src/a.py and src/b.py; another task's commit changes src/theirs.py."""
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x"),
                          "specs/demo-spec/tasks.md": "# Tasks\n\n" + task_entry(1, False, "src/a.py"),
                          "tests/test_a.py": "# CITE: demo-spec AC-1\ndef test_a(): pass\n"})
        start = commit(p.root, {"README.txt": "base\n"}, "base")
        extra = f"- **Started at**: {start}" if started else "- **Notes**: started without recording it"
        commit(p.root, {"specs/demo-spec/tasks.md": "# Tasks\n\n" + task_entry(1, False, "src/a.py", extra)}, "task 1 started")
        commit(p.root, {"src/a.py": "a\n"}, "task 1 work\n\nTask: demo-spec 1")
        commit(p.root, {"src/theirs.py": "t\n"}, "other work\n\nTask: other-spec 2")
        commit(p.root, {"src/b.py": "b\n", "src/a.py": "a2\n"}, "more task 1 work\n\nTask: demo-spec 1")
        return p

    def test_the_gate_lists_the_files_the_tasks_own_commits_changed(self):
        # AC: architecture AC-10
        r = self.in_flight().run("specs/demo-spec", "--task", "1")
        self.assertEqual(json.loads(r.stdout)["task"]["files"], ["src/a.py", "src/b.py"])

    def test_without_a_recorded_start_no_files_are_listed_and_the_report_says_why(self):
        # AC: architecture AC-10
        out = json.loads(self.in_flight(started=False).run("specs/demo-spec", "--task", "1").stdout)
        self.assertEqual(out["task"]["files"], [])
        self.assertIn("Started at", out["task"]["files_note"])


class UnknownCitations(ProjectCase):
    """Citations naming something that does not exist."""

    def test_a_citation_of_a_missing_criterion_number_is_reported(self):
        """AC: traceability AC-5 (unknown criterion)"""
        # Arrange: a spec with AC-1 to AC-3, and a test citing AC-9 of it
        # Act: report on the spec
        # Assert: an unknown-citation gap naming the file, line and AC-9
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x", "AC-2: y", "AC-3: z"),
                          "tests/test_a.py": "\n# CITE: demo-spec AC-9\n"})
        r = p.report()
        self.assertEqual([g["detail"] for g in gaps(r, "unknown-citation")], [{"file": "tests/test_a.py", "line": 2, "spec": "demo-spec", "criterion": "AC-9"}])

    def test_a_citation_of_a_missing_spec_is_reported(self):
        """AC: traceability AC-5 (unknown spec)"""
        # Arrange: a test citing a spec name no directory under specs/ or specs/_completed/ has
        # Act: report on any spec of the project
        # Assert: an unknown-citation gap naming the file, line and the missing spec
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x"),
                          "tests/test_a.py": "# CITE: no-such-spec AC-1\n"})
        r = p.report()
        self.assertEqual([g["detail"] for g in gaps(r, "unknown-citation")], [{"file": "tests/test_a.py", "line": 1, "spec": "no-such-spec", "criterion": "AC-1"}])

    def test_a_citation_of_a_removed_criterion_is_reported(self):
        """A test still citing a dropped criterion proves something nobody asked for."""
        # Arrange: AC-2 marked removed, and a test still citing it
        # Act: report on the spec
        # Assert: a gap names the citation of a removed criterion
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x", "AC-2: (removed) y"),
                          "tests/test_a.py": "# CITE: demo-spec AC-2\n"})
        r = p.report()
        self.assertEqual([g["detail"]["criterion"] for g in gaps(r, "removed-citation")], ["AC-2"])

class Report(ProjectCase):
    """The command itself."""

    def test_output_is_json_with_spec_criteria_and_gaps(self):
        """The contract every reader relies on: the skills, the agent and the diagram status script."""
        # Arrange: a small spec with one cited criterion
        # Act: report on the spec
        # Assert: exit 0; the output parses as JSON with 'spec', 'criteria' and 'gaps', and each
        #         criterion has id, demo, removed, tasks and citations with file, line and pending
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x"), "tests/test_a.py": "# CITE: demo-spec AC-1\n"})
        r = p.run("specs/demo-spec")
        self.assertEqual(r.returncode, 0, r.stderr)
        out = json.loads(r.stdout)
        self.assertEqual(out["spec"], "demo-spec")
        self.assertEqual(set(out), {"spec", "criteria", "gaps"})
        self.assertEqual(set(out["criteria"][0]), {"id", "text", "demo", "removed", "tasks", "citations"})
        self.assertEqual(set(out["criteria"][0]["citations"][0]), {"file", "line", "pending"})

    def test_a_directory_without_requirements_fails_with_a_message(self):
        """A wrong path must fail loudly, not report an empty spec."""
        # Arrange: a directory with no requirements.md
        # Act: report on it
        # Assert: a non-zero exit other than 1 (1 is reserved for the gate) and a message naming the file
        p = self.project({"specs/empty-spec/seed.md": "# Seed\n"})
        r = p.run("specs/empty-spec")
        self.assertEqual(r.returncode, 2)
        self.assertIn("requirements.md", r.stderr)

PROSE_TOUCHES = "`a.py` (new: `discover`, `load`); `README.md`; `util.py` (both copies)"


class Retrofit(ProjectCase):
    """--retrofit: the facts /ws.refine needs to bring a spec with finished work under traceability."""

    def retrofit(self, p, spec="specs/demo-spec"):
        r = p.run(spec, "--retrofit")
        if r.returncode != 0:
            raise AssertionError(f"exit {r.returncode}: {r.stderr}")
        return json.loads(r.stdout)["retrofit"]

    def interleaved(self):
        """Task 1, with a prose Touches line, finished over two commits; another spec's commit lands between them."""
        p = self.project({})
        commit(p.root, {"README.md": "base\n", "src/one/util.py": "", "src/two/util.py": ""}, "base")
        commit(p.root, {"specs/demo-spec/requirements.md": requirements("Given a, then b.", "Given c, then d."),
                        "specs/demo-spec/tasks.md": "# Tasks\n\n" + task_entry(1, False, PROSE_TOUCHES)}, "spec drafted")
        before = commit(p.root, {"docs/other.txt": "other\n"}, "other spec, before task 1")
        commit(p.root, {"src/pkg/a.py": "a = 1\n"}, "task 1, first half")
        commit(p.root, {"src/other.py": "o = 1\n"}, "other spec, during task 1")
        commit(p.root, {"README.md": "other\n", "src/shared.py": "s = 1\n"}, "other spec, on a shared file")
        tasks = "# Tasks\n\n" + task_entry(1, True, PROSE_TOUCHES) + task_entry(2, False, "src/b.py")
        ticked = commit(p.root, {"src/pkg/a.py": "a = 2\n", "specs/demo-spec/tasks.md": tasks}, "task 1, ticked")
        return p, before, ticked

    def task(self, facts, n):
        return next(t for t in facts["tasks"] if t["task"] == n)

    def test_criteria_are_listed_in_order_whether_numbered_or_not(self):
        """AC: retrofit-traceability AC-1 (the criteria to number, in the order written)"""
        # Arrange: a spec whose criteria are written without numbers
        # Act: retrofit facts for the spec
        # Assert: both criteria in order, with their text and no number
        p, _, _ = self.interleaved()
        crit = self.retrofit(p)["criteria"]
        self.assertEqual([(c["id"], c["text"]) for c in crit], [(None, "Given a, then b."), (None, "Given c, then d.")])

    def test_a_finished_task_starts_before_its_first_commit_on_a_named_file(self):
        """AC: retrofit-traceability AC-1 (start = parent of the first commit after the task file's creation that changed a named path)"""
        # Arrange: task 1's first own commit follows another spec's commit, which follows the spec's drafting
        # Act: retrofit facts for the spec
        # Assert: the proposed start is the other spec's commit (the parent of task 1's first own commit),
        #         the finish is the ticking commit, and the commit that set the start is named
        p, before, ticked = self.interleaved()
        t = self.task(self.retrofit(p), 1)
        self.assertEqual(t["start"], before)
        self.assertEqual(t["finish"], ticked)
        self.assertEqual(t["first_own_commit"]["subject"], "task 1, first half")

    def test_commits_changing_unnamed_files_inside_a_finished_tasks_range_are_listed(self):
        """AC: retrofit-traceability AC-3 (commits in the range the unplanned check will report, with their files)"""
        # Arrange: between task 1's commits, one other-spec commit changed only src/other.py, another
        #          changed README.md (which task 1 names) and src/shared.py; no commit has a Task trailer
        # Act: retrofit facts for the spec
        # Assert: only the commit on the shared file is listed, with src/shared.py; the one that changed
        #         no named file is not the task's (the fallback without trailers)
        p, _, _ = self.interleaved()
        other = self.task(self.retrofit(p), 1)["unplanned_commits"]
        self.assertEqual([(c["subject"], c["files"]) for c in other], [("other spec, on a shared file", ["src/shared.py"])])

    def test_a_prose_touches_line_is_resolved_to_repository_paths(self):
        """AC: retrofit-traceability AC-7 (names in a prose Touches line become paths; the rest is listed unresolved)"""
        # Arrange: task 1's Touches line is prose naming a.py (unique, under src/pkg/), README.md (exact),
        #          util.py (two files) and function names
        # Act: retrofit facts for the spec
        # Assert: the line is unreadable; a.py and README.md resolve; util.py is unresolved with both
        #         candidates; the function names are unresolved with none
        p, _, _ = self.interleaved()
        touches = self.task(self.retrofit(p), 1)["touches"]
        self.assertFalse(touches["readable"])
        self.assertEqual(touches["paths"], ["src/pkg/a.py", "README.md"])
        self.assertEqual(touches["unresolved"], [{"name": "discover", "candidates": []}, {"name": "load", "candidates": []},
                                                 {"name": "util.py", "candidates": ["src/one/util.py", "src/two/util.py"]}])

    def test_a_touches_line_wrapped_over_several_lines_is_read_whole(self):
        """Long Touches lines are wrapped, with the continuation indented under the bullet."""
        # Arrange: task 1's Touches names src/a.py, then wraps to src/b.py on an indented line
        # Act: retrofit facts for the spec
        # Assert: readable, with both entries
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x"),
                          "specs/demo-spec/tasks.md": "# Tasks\n\n" + task_entry(1, False, "src/a.py,\n  src/b.py")})
        commit(p.root, {"src/a.py": "a\n", "src/b.py": "b\n"}, "base")
        touches = self.task(self.retrofit(p), 1)["touches"]
        self.assertEqual((touches["readable"], touches["paths"]), (True, ["src/a.py", "src/b.py"]))

    def test_module_and_partial_path_names_resolve_to_the_one_file_they_name(self):
        """Prose Touches lines name Python modules, functions in them, and paths shortened from the left."""
        # Arrange: tracked src/bench/variants.py, src/bench/lifecycle.py, src/ev/blind.py,
        #          src/ev/cards/bme280.py; the line names `bench.variants`,
        #          `bench.lifecycle.prepare_workspace`, `blind`, `cards/bme280` and `nothing.here`
        # Act: retrofit facts for the spec
        # Assert: the first four resolve to those files; nothing.here stays unresolved
        names = "`bench.variants`, `bench.lifecycle.prepare_workspace`, `blind`, `cards/bme280`, `nothing.here` (prose)"
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x"),
                          "specs/demo-spec/tasks.md": "# Tasks\n\n" + task_entry(1, False, names)})
        commit(p.root, {f: "x\n" for f in ("src/bench/variants.py", "src/bench/lifecycle.py", "src/ev/blind.py",
                                           "src/ev/cards/bme280.py")}, "base")
        touches = self.task(self.retrofit(p), 1)["touches"]
        self.assertEqual(touches["paths"], ["src/bench/variants.py", "src/bench/lifecycle.py", "src/ev/blind.py",
                                            "src/ev/cards/bme280.py"])
        self.assertEqual(touches["unresolved"], [{"name": "nothing.here", "candidates": []}])

    def test_a_readable_touches_line_is_kept_as_written(self):
        """AC: retrofit-traceability AC-7 (only a line ws-trace.py cannot read is rewritten)"""
        # Arrange: task 2's Touches line is already 'src/b.py'
        # Act: retrofit facts for the spec
        # Assert: readable, with its entries unchanged and nothing unresolved
        p, _, _ = self.interleaved()
        touches = self.task(self.retrofit(p), 2)["touches"]
        self.assertEqual((touches["readable"], touches["paths"], touches["unresolved"]), (True, ["src/b.py"], []))

    def test_a_touches_line_with_marked_entries_is_readable(self):
        """AC: retrofit-traceability AC-7 (only a line ws-trace.py cannot read is rewritten)"""
        # Arrange: an open task whose Touches line marks one entry "(new)"
        # Act: retrofit facts for the spec
        # Assert: readable, the mark gone from the paths
        p = self.project({"specs/demo-spec/requirements.md": requirements("AC-1: x"),
                          "specs/demo-spec/tasks.md": "# Tasks\n\n" + task_entry(1, False, "src/b.py (new), src/c.py")})
        touches = self.task(self.retrofit(p), 1)["touches"]
        self.assertEqual((touches["readable"], touches["paths"]), (True, ["src/b.py", "src/c.py"]))

    def test_with_task_trailers_the_start_is_before_the_first_commit_naming_the_task(self):
        """AC: retrofit-traceability AC-1 (a Task trailer settles the start; another session's commit on a named file doesn't)"""
        # Arrange: after the task file is created, another session's untrailered commit changes src/a.py,
        #          then task 1's first commit carrying 'Task: demo-spec 1'
        # Act: retrofit facts for the spec
        # Assert: the start is the other session's commit, the parent of task 1's first trailered commit
        p = self.project({})
        commit(p.root, {"specs/demo-spec/requirements.md": requirements("AC-1: x"),
                        "specs/demo-spec/tasks.md": "# Tasks\n\n" + task_entry(1, False, "src/a.py")}, "spec drafted")
        before = commit(p.root, {"src/a.py": "theirs\n"}, "another session")
        commit(p.root, {"src/a.py": "mine\n"}, "task 1 work\n\nTask: demo-spec 1")
        commit(p.root, {"specs/demo-spec/tasks.md": "# Tasks\n\n" + task_entry(1, True, "src/a.py")}, "ticked\n\nTask: demo-spec 1")
        t = self.task(self.retrofit(p), 1)
        self.assertEqual((t["start"], t["first_own_commit"]["subject"]), (before, "task 1 work"))

    def test_an_open_task_gets_no_start(self):
        """An open task's start is written when /ws.4-run picks it up, not retrofitted."""
        # Arrange: task 2 is open
        # Act: retrofit facts for the spec
        # Assert: no start, finish or other commits for it
        p, _, _ = self.interleaved()
        t = self.task(self.retrofit(p), 2)
        self.assertEqual((t["start"], t["finish"], t["unplanned_commits"]), (None, None, []))

    def test_a_recorded_start_is_kept(self):
        """A start already written by /ws.4-run is a fact, not something to propose."""
        # Arrange: a finished task with a Started at line naming the base commit
        # Act: retrofit facts for the spec
        # Assert: the start is the recorded one, and it is marked as recorded
        p = self.project({})
        base = commit(p.root, {"src/a.py": "", "specs/demo-spec/requirements.md": requirements("AC-1: x")}, "base")
        commit(p.root, {"src/a.py": "a\n", "specs/demo-spec/tasks.md": "# Tasks\n\n" + task_entry(1, True, "src/a.py", f"- **Started at**: {base}")}, "done")
        t = self.task(self.retrofit(p), 1)
        self.assertEqual((t["start"], t["start_recorded"]), (base, True))

    def test_prose_citations_are_listed_and_numbered_ones_are_not(self):
        """AC: retrofit-traceability AC-5 (every citation still in prose is listed with its text; numbered ones are left alone)"""
        # Arrange: a test file with a prose citation, another spec's task-local citation and a numbered citation
        # Act: retrofit facts for the spec
        # Assert: the two non-numbered ones are listed with file, line and the comment text; the numbered one is not
        p = self.project({})
        commit(p.root, {"specs/demo-spec/requirements.md": requirements("Given a, then b."),
                        "tests/test_x.py": "# proves it (AC: detection keys off config)\n# AC: T1-AC9\n"
                                           "# CITE: demo-spec AC-1\n".replace("CITE:", "AC:")}, "base")
        cites = self.retrofit(p)["citations"]
        self.assertEqual([(c["file"], c["line"], c["text"]) for c in cites],
                         [("tests/test_x.py", 1, "# proves it (AC: detection keys off config)"), ("tests/test_x.py", 2, "# AC: T1-AC9")])

    def test_binary_files_are_not_searched_for_prose_citations(self):
        """Recorded artefacts (git bundles, compressed data) contain 'AC:' by chance."""
        # Arrange: a tracked binary file whose bytes include 'AC:' and a NUL byte
        # Act: retrofit facts for the spec
        # Assert: no citation is listed
        p = self.project({})
        commit(p.root, {"specs/demo-spec/requirements.md": requirements("AC-1: x")}, "base")
        (p.root / "runs").mkdir()
        (p.root / "runs" / "work.bundle").write_bytes(b"PACK\x00\x01junkAC:\x13more")
        git(p.root, "add", "runs/work.bundle")
        self.assertEqual(self.retrofit(p)["citations"], [])


class Skills(ProjectCase):
    """The skills write the forms the script reads."""

    def test_the_requirements_template_numbers_criteria(self):
        """AC: traceability AC-1 (the template writes 'AC-n:')"""
        # Arrange: the shipped ws.1-requirements and ws.refine skills
        # Act: read their criteria template and refine instructions
        # Assert: the template writes 'AC-n:', and both state next-unused numbering, '(removed)' and '(demo)'
        req = (REPO / "skills" / "ws.1-requirements" / "SKILL.md").read_text()
        refine = (REPO / "skills" / "ws.refine" / "SKILL.md").read_text()
        self.assertIn("- AC-1: Given", req)
        for text in (req, refine):
            for word in ("next unused number", "(removed)", "(demo)"):
                self.assertIn(word, text)

    def test_the_test_skills_cite_criteria_with_the_spec_name(self):
        """AC: traceability AC-4 (the citation form in examples)"""
        # Arrange: the shipped traceability reference and the test-idea and scenario-outline skills
        # Act: read their citation examples
        # Assert: every example uses 'AC: <spec> AC-n'; no old 'AC: R-3' form remains
        for rel in ("ws.tdd._meta/traceability.md", "ws.tdd.idea/SKILL.md", "ws.bdd.outline/SKILL.md"):
            text = (REPO / "skills" / rel).read_text()
            self.assertRegex(text, r"AC: [\w.-]+ AC-\d", rel)
            self.assertNotRegex(text, r"AC: R-\d", rel)

    def test_the_task_skills_write_delivers_lines_and_use_the_report(self):
        """AC: traceability AC-2 (ws.3-tasks writes the line; its coverage check comes from the script)"""
        # Arrange: the shipped task-drafting and refine skills
        # Act: read the task template, the coverage step and the refine instructions
        # Assert: the template has a Delivers line, the coverage step runs ws-trace.py, and refine adds the line
        drafting = (REPO / "skills" / "ws.3-tasks" / "SKILL.md").read_text()
        refine = (REPO / "skills" / "ws.refine" / "SKILL.md").read_text()
        self.assertGreaterEqual(drafting.count("- **Delivers**: AC-"), 2)
        self.assertIn("ws-trace.py", drafting)
        self.assertNotIn("AC COVERAGE", drafting)
        self.assertIn("Delivers:", refine)

    def test_the_completion_gate_runs_the_check_after_verification(self):
        """AC: traceability AC-7 (ws.4-run refuses completion on the script's verdict)"""
        # Arrange: the shipped run skill and the task-drafting template
        # Act: read the completion gate and the acceptance template
        # Assert: the gate runs 'ws-trace.py ... --task' after the verification line, with a fallback
        #         without Python; the template shows an acceptance item naming a demo criterion
        run = (REPO / "skills" / "ws.4-run" / "SKILL.md").read_text()
        drafting = (REPO / "skills" / "ws.3-tasks" / "SKILL.md").read_text()
        self.assertIn("--task", run)
        self.assertLess(run.index("5. Test suite:"), run.index("--task <N>"))
        self.assertIn("Without Python", run)
        self.assertRegex(drafting, r"AC-\d+[^\n]*-- \*\*Demo\*\*")

    def test_the_skills_record_a_tasks_start_and_finish(self):
        """AC: traceability AC-6 (ws.4-run writes the lines the unplanned check reads)"""
        # Arrange: the shipped run and task-drafting skills
        # Act: read the in-progress marking, the completion steps and the Touches template
        # Assert: run writes 'Started at:' when marking in progress and 'Commit:' for separate
        #         repositories; the drafting skill states the Touches form
        run = (REPO / "skills" / "ws.4-run" / "SKILL.md").read_text()
        drafting = (REPO / "skills" / "ws.3-tasks" / "SKILL.md").read_text()
        self.assertTrue("**Started at**:" in run, "ws.4-run doesn't write Started at")
        self.assertTrue("**Commit**:" in run, "ws.4-run doesn't write Commit")
        self.assertTrue("dotted module" in drafting, "ws.3-tasks doesn't state the Touches form")

    def test_refine_retrofits_finished_work_without_asking_and_records_the_evidence(self):
        """AC: retrofit-traceability AC-1, AC-2, AC-4 (ws.refine runs --retrofit, writes settled links, records the rest)"""
        # Arrange: the shipped refine skill
        # Act: read its retrofit step
        # Assert: it runs '--retrofit', writes without asking, leaves ambiguous links unwritten, keeps
        #         the evidence in retrofit-record.md, and reruns the verification binding
        refine = (REPO / "skills" / "ws.refine" / "SKILL.md").read_text()
        for phrase in ("--retrofit", "without asking first", "is not written", "context/retrofit-record.md",
                       "Started at", "citations of other specs stay as they are", "verification binding"):
            self.assertIn(phrase, refine)

    def test_the_run_skill_marks_each_task_commit_with_a_trailer(self):
        """The unplanned check tells a task's commits from parallel sessions' by this trailer."""
        # Arrange: the shipped run skill
        # Act: read its durability block
        # Assert: it prescribes the 'Task: <spec> <task>' trailer for every commit made for a task
        run = (REPO / "skills" / "ws.4-run" / "SKILL.md").read_text()
        self.assertIn("ends its message body with a trailer line `Task: <spec> <task>`", run)

    def test_the_readme_lists_python_as_optional(self):
        """Adopters must know what the check needs and what happens without it."""
        # Arrange: the shipped README
        # Act: read its requirements section
        # Assert: it names Python 3 as optional and says the agent judges links itself without it
        text = (REPO / "README.md").read_text()
        self.assertRegex(text, r"Python 3[^.]*optional")
        self.assertIn("ws-trace.py", text)

if __name__ == "__main__":
    unittest.main()
