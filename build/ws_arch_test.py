"""Tests for skills/ws._meta/ws-arch.py, the check that a project's architecture model matches its code.

Each test builds a throwaway git repository with Python code under src/, a WHITTLESPEC.md binding the
model, and a stand-in for LikeC4: a small script answering `validate --json` and `export json` with
output in the shape real LikeC4 1.61.1 printed (captured 2026-12-10). One test runs the real LikeC4
and is skipped only when npx is missing. Run directly or through `make ws-test`
(`build/ws-arch.test.sh`).
"""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SCRIPT = REPO / "skills" / "ws._meta" / "ws-arch.py"
LIKEC4 = "npx -y likec4@1.61.1"

FAKE_LIKEC4 = '''\
import json, shutil, sys
from pathlib import Path
state = json.loads((Path(__file__).parent / "fake-likec4.json").read_text())
args = sys.argv[1:]
if args[0] == "validate":
    print(json.dumps(state["validate"]))
    sys.exit(0 if state["validate"]["valid"] else 1)
if args[0] == "export":
    Path(args[args.index("-o") + 1]).write_text(json.dumps(state["export"]))
    sys.exit(0)
sys.exit(9)
'''

BINDING = """\
## Verification
Binding: make test

## Architecture model
Binding: likec4
Model: context/architecture/
Code: src/
Command: {command}
"""

CODE = {
    "src/runner/__init__.py": "",
    "src/runner/main.py": "from evaluator import score\nimport os\n",
    "src/evaluator/__init__.py": "",
    "src/evaluator/score.py": "import json\n",
    "src/evaluator/cards/__init__.py": "",
    "src/evaluator/cards/kinds.py": "from ..score import x\n",
    "context/architecture/model.c4": "// stands in for the real model\n",
}


def component(cid, code):
    return {"id": cid, "kind": "component", "title": cid, "metadata": {"code": code}}


def relation(rid, source, target, kind="imports"):
    return {"id": rid, "title": "", "source": {"model": source}, "target": {"model": target}, "kind": kind}


def export(components, relations=()):
    return {"elements": {c["id"]: c for c in components}, "relations": {r["id"]: r for r in relations}}


VALID = {"valid": True, "errors": [], "warnings": []}

AGREEING = export(
    [component("runner", ["src/runner/"]), component("evaluator", ["src/evaluator/"])],
    [relation("r1", "runner", "evaluator")],
)


class Project:
    """A throwaway git repository with the fake LikeC4 bound as the model's command."""

    def __init__(self, files=None, model=AGREEING, validate=VALID, command=None):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.git("init", "-q")
        self.git("config", "user.email", "test@example.invalid")
        self.git("config", "user.name", "test")
        self.write({**CODE, **(files or {})})
        self.write({"fake-likec4.py": FAKE_LIKEC4,
                    "WHITTLESPEC.md": BINDING.format(command=command or f"{sys.executable} fake-likec4.py")})
        self.model(model, validate)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "start")

    def git(self, *args):
        return subprocess.run(["git", *args], cwd=self.root, check=True, capture_output=True, text=True).stdout

    def write(self, files):
        for name, text in files.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(text))

    def model(self, model, validate=VALID):
        (self.root / "fake-likec4.json").write_text(json.dumps({"validate": validate, "export": model}))

    def check(self, *args):
        """(exit code, JSON report) of `ws-arch.py check --json`."""
        r = subprocess.run([sys.executable, str(SCRIPT), "check", "--json", *args], cwd=self.root,
                           capture_output=True, text=True)
        try:
            return r.returncode, json.loads(r.stdout)
        except json.JSONDecodeError:
            raise AssertionError(f"exit {r.returncode}, no JSON: {r.stdout!r} {r.stderr!r}")

    def text(self):
        r = subprocess.run([sys.executable, str(SCRIPT), "check"], cwd=self.root, capture_output=True, text=True)
        return r.returncode, r.stdout + r.stderr

    def close(self):
        self._tmp.cleanup()


class Case(unittest.TestCase):
    def project(self, **kw):
        p = Project(**kw)
        self.addCleanup(p.close)
        return p


class Agreement(Case):
    """AC-2: when model and code agree, the check reports no difference."""

    def test_agreeing_model_reports_nothing(self):
        # AC: architecture AC-2
        p = self.project()
        code, report = p.check()
        self.assertEqual(code, 0, report)
        self.assertEqual(report["state"], "agree")
        self.assertEqual((report["missing"], report["stale"], report["uncovered"], report["references"]), ([], [], [], []))

    def test_standard_library_third_party_and_own_component_imports_are_not_connections(self):
        # AC: architecture AC-2
        # main.py imports os, kinds.py imports from its own component; neither needs a relation.
        p = self.project(files={"src/runner/extra.py": "import requests\nfrom runner import main\n"})
        code, report = p.check()
        self.assertEqual((code, report["missing"]), (0, []))


class MissingConnection(Case):
    """AC-3: an import between components the model doesn't connect names both and the importing file."""

    def test_import_without_relation_names_both_components_and_the_file(self):
        # AC: architecture AC-3
        p = self.project(files={"src/evaluator/score.py": "import json\nfrom runner.main import run\n"})
        code, report = p.check()
        self.assertEqual(code, 1)
        self.assertEqual(report["state"], "differ")
        self.assertEqual(report["missing"], [{"from": "evaluator", "to": "runner", "files": [
            {"file": "src/evaluator/score.py", "imports": "src/runner/main.py", "line": 2}]}])

    def test_relative_imports_and_imports_inside_functions_count(self):
        # AC: architecture AC-3
        p = self.project(files={
            "src/evaluator/cards/kinds.py": "from ...runner import main\n",
            "src/evaluator/score.py": "def late():\n    import runner.main\n",
        })
        code, report = p.check()
        files = {f["file"] for m in report["missing"] for f in m["files"]}
        self.assertEqual(files, {"src/evaluator/cards/kinds.py", "src/evaluator/score.py"})

    def test_importing_a_module_counts_only_that_module_not_its_package(self):
        # AC: architecture AC-3
        # runner/__init__.py is claimed by a third component; importing runner.main must not touch it.
        model = export([component("runner", ["src/runner/main.py"]), component("pkg", ["src/runner/__init__.py"]),
                        component("evaluator", ["src/evaluator/"])], [relation("r1", "runner", "evaluator")])
        p = self.project(model=model, files={"src/evaluator/score.py": "import runner.main\n"})
        _, report = p.check()
        self.assertEqual([(m["from"], m["to"]) for m in report["missing"]], [("evaluator", "runner")])

    def test_from_package_import_module_resolves_to_the_module(self):
        # AC: architecture AC-3
        p = self.project(files={"src/evaluator/score.py": "from runner import main\n"})
        _, report = p.check()
        self.assertEqual(report["missing"][0]["files"][0]["imports"], "src/runner/main.py")

    def test_type_checking_imports_count(self):
        # AC: architecture AC-3
        p = self.project(files={"src/evaluator/score.py":
                                "from typing import TYPE_CHECKING\nif TYPE_CHECKING:\n    from runner.main import Run\n"})
        _, report = p.check()
        self.assertEqual([(m["from"], m["to"]) for m in report["missing"]], [("evaluator", "runner")])


class StaleRelation(Case):
    """AC-4: an import relation the code no longer has is named."""

    def test_relation_without_any_import_is_stale(self):
        # AC: architecture AC-4
        p = self.project(files={"src/runner/main.py": "import os\n"})
        code, report = p.check()
        self.assertEqual(code, 1)
        self.assertEqual(report["stale"], [{"from": "runner", "to": "evaluator", "why": "no file imports it"}])

    def test_relation_between_elements_without_code_is_stale(self):
        # AC: architecture AC-4
        model = export([{"id": "system", "kind": "system", "title": "s"},
                        component("system.runner", ["src/runner/"]), component("system.evaluator", ["src/evaluator/"]),
                        {"id": "other", "kind": "system", "title": "o"}],
                       [relation("r1", "system.runner", "system.evaluator"), relation("r2", "system", "other")])
        p = self.project(model=model)
        _, report = p.check()
        self.assertEqual(report["stale"], [{"from": "system", "to": "other", "why": "an end lists no code"}])


class Coverage(Case):
    """AC-5: a source file no component covers is named, never skipped."""

    def test_files_no_component_covers_are_named(self):
        # AC: architecture AC-5
        model = export([component("runner", ["src/runner/"]), component("evaluator", ["src/evaluator/score.py"])],
                       [relation("r1", "runner", "evaluator")])
        p = self.project(model=model)
        code, report = p.check()
        self.assertEqual(code, 1)
        self.assertEqual(report["uncovered"], [{"file": f} for f in ["src/evaluator/__init__.py",
                                               "src/evaluator/cards/__init__.py", "src/evaluator/cards/kinds.py"]])

    def test_untracked_files_count_and_ignored_files_do_not(self):
        # AC: architecture AC-5
        p = self.project(files={".gitignore": "src/generated/\n"})
        p.write({"src/loose.py": "", "src/generated/out.py": ""})
        _, report = p.check()
        self.assertEqual(report["uncovered"], [{"file": "src/loose.py"}])

    def test_the_more_specific_folder_wins(self):
        # AC: architecture AC-5
        model = export([component("runner", ["src/runner/"]), component("evaluator", ["src/evaluator/"]),
                        component("cards", ["src/evaluator/cards/"])],
                       [relation("r1", "runner", "evaluator"), relation("r2", "cards", "evaluator")])
        p = self.project(model=model)
        code, report = p.check()
        self.assertEqual((code, report["missing"], report["stale"]), (0, [], []))

    def test_two_components_claiming_the_same_entry_is_a_model_error(self):
        # AC: architecture AC-5
        model = export([component("runner", ["src/runner/"]), component("evaluator", ["src/evaluator/", "src/runner/"])])
        p = self.project(model=model)
        code, report = p.check()
        self.assertEqual(code, 2)
        self.assertEqual(report["state"], "invalid")
        self.assertIn("src/runner/", report["errors"][0]["message"])


class OtherKinds(Case):
    """AC-6: relations of other kinds are never compared with the code."""

    def test_flow_relation_without_import_is_not_reported(self):
        # AC: architecture AC-6
        model = export([component("runner", ["src/runner/"]), component("evaluator", ["src/evaluator/"])],
                       [relation("r1", "runner", "evaluator"), relation("r2", "evaluator", "runner", kind="flow")])
        p = self.project(model=model)
        code, report = p.check()
        self.assertEqual((code, report["stale"]), (0, []))

    def test_a_flow_relation_does_not_stand_in_for_an_import(self):
        # AC: architecture AC-6
        model = export([component("runner", ["src/runner/"]), component("evaluator", ["src/evaluator/"])],
                       [relation("r1", "runner", "evaluator", kind="flow")])
        p = self.project(model=model)
        _, report = p.check()
        self.assertEqual([(m["from"], m["to"]) for m in report["missing"]], [("runner", "evaluator")])


class InvalidModel(Case):
    """AC-7: a model LikeC4 rejects is reported, and nothing is compared."""

    def test_validation_errors_are_reported_and_nothing_compared(self):
        # AC: architecture AC-7
        errors = [{"message": "Could not resolve reference to Referenceable named 'ghost'.",
                   "file": "/x/context/architecture/model.c4", "line": 17}]
        p = self.project(validate={"valid": False, "errors": errors, "warnings": []},
                         files={"src/evaluator/score.py": "from runner import main\n"})
        code, report = p.check()
        self.assertEqual(code, 2)
        self.assertEqual(report["state"], "invalid")
        self.assertEqual(report["errors"][0]["line"], 17)
        self.assertNotIn("missing", report)


class NotChecked(Case):
    """AC-8: without LikeC4 the check says the model was not checked, never that it agrees."""

    def test_missing_command_is_not_checked(self):
        # AC: architecture AC-8
        p = self.project(command="no-such-likec4-command validate")
        code, report = p.check()
        self.assertEqual(code, 3)
        self.assertEqual(report["state"], "not checked")
        self.assertIn("no-such-likec4-command", report["why"])

    def test_command_printing_no_json_is_not_checked(self):
        # AC: architecture AC-8
        p = self.project(command="echo offline")
        code, report = p.check()
        self.assertEqual((code, report["state"]), (3, "not checked"))

    def test_no_binding_is_not_checked(self):
        # AC: architecture AC-8
        p = self.project()
        p.write({"WHITTLESPEC.md": "## Verification\nBinding: make test\n"})
        code, report = p.check()
        self.assertEqual((code, report["state"]), (3, "not checked"))
        self.assertIn("Architecture model", report["why"])

    def test_text_report_says_not_checked(self):
        # AC: architecture AC-8
        p = self.project(command="no-such-likec4-command")
        code, out = p.text()
        self.assertEqual(code, 3)
        self.assertIn("not checked", out)


class References(Case):
    """AC-11: a `[[component]]` reference to an element the model lacks is named, in the rules file and in descriptions."""

    def rules(self, p, text):
        p.write({"WHITTLESPEC.md": BINDING.format(command=f"{sys.executable} fake-likec4.py") + "Rules: ARCHITECTURE.md\n",
                 "ARCHITECTURE.md": text})

    def test_reference_in_the_rules_file_to_a_missing_component_is_named(self):
        # AC: architecture AC-11
        p = self.project()
        self.rules(p, "# Rules\n\nScores come from [[evaluator]].\nClaims go through [[rack]], never around it.\n")
        code, report = p.check()
        self.assertEqual(code, 1)
        self.assertEqual(report["state"], "differ")
        self.assertEqual(report["references"], [{"in": "ARCHITECTURE.md", "line": 4, "reference": "rack"}])

    def test_references_to_existing_components_report_nothing(self):
        # AC: architecture AC-11
        p = self.project()
        self.rules(p, "Scores come from [[evaluator]]; [[runner]] drives them.\n")
        code, report = p.check()
        self.assertEqual((code, report["references"]), (0, []))

    def test_broken_link_in_a_description_is_named(self):
        # AC: architecture AC-11
        runner = {**component("runner", ["src/runner/"]), "description": {"md": "Hands cells to [[evaluator]] and [[judge]]."}}
        model = export([runner, component("evaluator", ["src/evaluator/"])], [relation("r1", "runner", "evaluator")])
        p = self.project(model=model)
        code, report = p.check()
        self.assertEqual(code, 1)
        self.assertEqual(report["references"], [{"in": "runner", "reference": "judge"}])

    def test_without_a_rules_line_only_descriptions_are_read(self):
        # AC: architecture AC-11
        p = self.project(files={"ARCHITECTURE.md": "See [[nothing]].\n"})
        code, report = p.check()
        self.assertEqual((code, report["references"]), (0, []))

    def test_missing_rules_file_is_not_checked(self):
        # AC: architecture AC-11
        p = self.project()
        p.write({"WHITTLESPEC.md": BINDING.format(command=f"{sys.executable} fake-likec4.py") + "Rules: ARCHITECTURE.md\n"})
        code, report = p.check()
        self.assertEqual((code, report["state"]), (3, "not checked"))
        self.assertIn("ARCHITECTURE.md", report["why"])

    def test_text_report_names_the_reference_and_where(self):
        # AC: architecture AC-11
        p = self.project()
        self.rules(p, "Claims go through [[rack]].\n")
        code, out = p.text()
        self.assertIn("ARCHITECTURE.md:1", out)
        self.assertIn("rack", out)


class TaskFiles(Case):
    """AC-10: with the task's own files, the check marks which differences they cause and fails only on those."""

    def test_missing_relation_from_a_task_file_is_caused_and_fails(self):
        # AC: architecture AC-10
        p = self.project(files={"src/evaluator/score.py": "from runner import main\n"})
        code, report = p.check("--files", "src/evaluator/score.py")
        self.assertEqual(code, 1)
        self.assertEqual(report["caused"], 1)
        self.assertEqual([(m["from"], m["to"], m["caused"]) for m in report["missing"]], [("evaluator", "runner", True)])

    def test_difference_from_another_file_is_reported_but_passes(self):
        # AC: architecture AC-10
        p = self.project(files={"src/evaluator/score.py": "from runner import main\n"})
        code, report = p.check("--files", "src/runner/main.py")
        self.assertEqual(code, 0)
        self.assertEqual((report["state"], report["caused"]), ("differ", 0))
        self.assertEqual([m["caused"] for m in report["missing"]], [False])

    def test_stale_relation_is_caused_by_a_change_in_its_source_component(self):
        # AC: architecture AC-10
        p = self.project(files={"src/runner/main.py": "import os\n"})
        code, report = p.check("--files", "src/runner/__init__.py")
        self.assertEqual((code, report["stale"][0]["caused"]), (1, True))
        code, report = p.check("--files", "src/evaluator/score.py")
        self.assertEqual((code, report["stale"][0]["caused"]), (0, False))

    def test_uncovered_file_is_caused_only_when_the_task_changed_it(self):
        # AC: architecture AC-10
        p = self.project(files={"src/loose.py": "", "src/other.py": ""})
        code, report = p.check("--files", "src/loose.py")
        self.assertEqual(code, 1)
        self.assertEqual(report["uncovered"], [{"file": "src/loose.py", "caused": True},
                                               {"file": "src/other.py", "caused": False}])

    def test_broken_reference_is_caused_by_a_change_to_the_rules_file_or_the_model(self):
        # AC: architecture AC-11
        # AC: architecture AC-10
        p = self.project()
        p.write({"WHITTLESPEC.md": BINDING.format(command=f"{sys.executable} fake-likec4.py") + "Rules: ARCHITECTURE.md\n",
                 "ARCHITECTURE.md": "Claims go through [[rack]].\n"})
        for changed, caused in (("ARCHITECTURE.md", True), ("context/architecture/model.c4", True), ("src/runner/main.py", False)):
            code, report = p.check("--files", changed)
            self.assertEqual((code, report["references"][0]["caused"]), (int(caused), caused), changed)

    def test_no_files_means_no_task_was_given_and_every_difference_fails(self):
        # AC: architecture AC-10
        p = self.project(files={"src/evaluator/score.py": "from runner import main\n"})
        code, report = p.check("--files")
        self.assertEqual((code, report["caused"]), (0, 0))
        code, report = p.check()
        self.assertEqual(code, 1)
        self.assertNotIn("caused", report)

    def test_text_report_separates_the_tasks_differences_from_the_rest(self):
        # AC: architecture AC-10
        p = self.project(files={"src/evaluator/score.py": "from runner import main\n", "src/loose.py": ""})
        r = subprocess.run([sys.executable, str(SCRIPT), "check", "--files", "src/loose.py"], cwd=p.root,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 1)
        caused, _, elsewhere = r.stdout.partition("Elsewhere")
        self.assertIn("src/loose.py belongs to no component", caused)
        self.assertIn("evaluator imports runner", elsewhere)

    def test_text_report_says_so_when_the_files_cause_nothing(self):
        # AC: architecture AC-10
        p = self.project(files={"src/loose.py": ""})
        r = subprocess.run([sys.executable, str(SCRIPT), "check", "--files", "src/runner/main.py"], cwd=p.root,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        self.assertTrue(r.stdout.startswith("No difference between model and code is caused by the given files."), r.stdout)
        self.assertIn("src/loose.py belongs to no component", r.stdout.partition("Elsewhere")[2])


PLAN = """\
# Plan

## Architecture change

| Change | Element | What and why |
|---|---|---|
{rows}
"""

PLAN_MODEL = export(
    [{"id": "app", "kind": "package", "title": "app"},
     {**component("app.runner", ["src/runner/"]), "title": "Runner"},
     {**component("app.evaluator", ["src/evaluator/"]), "title": "Evaluator"},
     {**component("app.cards", ["src/evaluator/cards/"]), "title": "Cards"},
     {"id": "lone", "kind": "package", "title": "lone"},
     {**component("lone.island", ["src/island/"]), "title": "Island"}],
    [relation("r1", "app.runner", "app.evaluator"), relation("r2", "app.cards", "app.evaluator"),
     relation("r3", "app.evaluator", "app.runner", kind="flow")],
)


class PlanDiagram(Case):
    """AC-9: the plan's change table, drawn from the model with the change marked."""

    def plan(self, rows, tasks=None, model=PLAN_MODEL):
        p = self.project(model=model, files={"src/island/__init__.py": ""})
        files = {"specs/demo/plan.md": PLAN.format(rows="\n".join(rows))}
        if tasks:
            files["specs/demo/tasks.md"] = tasks
        p.write(files)
        return p

    def diagram(self, p):
        r = subprocess.run([sys.executable, str(SCRIPT), "diagram", "specs/demo"], cwd=p.root, capture_output=True, text=True)
        return r.returncode, r.stdout, r.stderr

    def test_changed_components_their_neighbours_and_the_changes_are_drawn(self):
        # AC: architecture AC-9
        p = self.plan(["| changed | `app.evaluator` | scores through the new judge |",
                       "| added | `app.judge` | asks model judges |",
                       "| added | `app.evaluator -[imports]-> app.judge` | evaluator calls it |"])
        code, out, err = self.diagram(p)
        self.assertEqual(code, 0, err)
        self.assertIn('app_evaluator["<b>Evaluator</b><br/>scores through the new judge"]', out)
        self.assertIn('app_judge["<b>judge</b><br/>asks model judges"]', out)
        self.assertIn('app_runner["<b>Runner</b>"]', out)
        self.assertIn('app_cards["<b>Cards</b>"]', out)
        self.assertNotIn("lone_island", out)
        self.assertIn("app_evaluator -->|added: imports| app_judge", out)
        self.assertIn("app_runner --> app_evaluator", out)
        self.assertIn("app_evaluator -.->|flow| app_runner", out)
        self.assertIn("class app_evaluator changed", out)
        self.assertIn("class app_judge new", out)
        arrows = [l for l in out.splitlines() if re.match(r"^  \S+ (-->|-\.->)", l)]
        added = arrows.index("  app_evaluator -->|added: imports| app_judge")
        self.assertIn(f"  linkStyle {added} stroke:#3fb950,stroke-width:2px", out)
        self.assertIn("class app_runner existing", out)

    def test_arrows_between_two_unchanged_neighbours_are_left_out(self):
        # AC: architecture AC-9
        p = self.plan(["| changed | `app.evaluator` | x |"])
        code, out, err = self.diagram(p)
        self.assertEqual(code, 0, err)
        self.assertIn("app_runner --> app_evaluator", out)
        self.assertIn("app_cards --> app_evaluator", out)
        p2 = self.plan(["| changed | `app.cards` | x |"],
                       model=export([component("app.runner", ["src/runner/"]), component("app.evaluator", ["src/evaluator/"]),
                                     component("app.cards", ["src/evaluator/cards/"])],
                                    [relation("r1", "app.runner", "app.evaluator"), relation("r2", "app.cards", "app.evaluator"),
                                     relation("r3", "app.cards", "app.runner")]))
        code, out, err = self.diagram(p2)
        self.assertIn("app_cards --> app_runner", out)
        self.assertNotIn("app_runner --> app_evaluator", out)
        self.assertIn('subgraph app["app"]', out)
        self.assertIn("accDescr {", out)

    def test_a_removed_relation_is_drawn_as_removed(self):
        # AC: architecture AC-9
        p = self.plan(["| removed | `app.cards -[imports]-> app.evaluator` | cards score alone |"])
        code, out, err = self.diagram(p)
        self.assertEqual(code, 0, err)
        self.assertIn("app_cards -->|removed: imports| app_evaluator", out)
        self.assertNotIn("app_cards --> app_evaluator", out)
        self.assertIn("class app_cards changed", out)
        self.assertIn("class app_evaluator existing", out)

    def test_names_the_model_lacks_or_already_has_are_refused(self):
        # AC: architecture AC-9
        cases = {"| changed | `app.judge` | x |": "app.judge",
                 "| added | `app.runner` | x |": "app.runner",
                 "| added | `app.runner -[imports]-> app.ghost` | x |": "app.ghost",
                 "| renamed | `app.runner` | x |": "renamed"}
        for row, named in cases.items():
            code, out, err = self.diagram(self.plan([row]))
            self.assertEqual(code, 2, row)
            self.assertIn(named, err, row)

    def test_a_plan_without_a_change_table_is_refused(self):
        # AC: architecture AC-9
        p = self.plan([])
        p.write({"specs/demo/plan.md": "# Plan\n\nNo table here.\n"})
        code, out, err = self.diagram(p)
        self.assertEqual(code, 2)
        self.assertIn("Architecture change", err)

    def test_neighbours_beyond_twelve_boxes_are_left_out_and_counted(self):
        # AC: architecture AC-9
        comps = [{"id": "app", "kind": "package", "title": "app"}, component("app.hub", ["src/hub/"])]
        rels = []
        for i in range(15):
            comps.append(component(f"app.n{i:02}", [f"src/n{i:02}/"]))
            rels.append(relation(f"r{i}", f"app.n{i:02}", "app.hub"))
        comps.append(component("app.second", ["src/second/"]))
        rels += [relation("s1", "app.n14", "app.second"), relation("s2", "app.n13", "app.second")]
        p = self.plan(["| changed | `app.hub` | x |", "| changed | `app.second` | y |"], model=export(comps, rels))
        code, out, err = self.diagram(p)
        self.assertEqual(code, 0, err)
        boxes = set(re.findall(r"^    (app_\w+)\[", out, re.M))
        self.assertEqual(len(boxes), 12)
        self.assertTrue({"app_hub", "app_second", "app_n13", "app_n14"} <= boxes, boxes)
        self.assertIn("5 more neighbours are left out", out)

    def test_an_added_component_covers_the_code_the_table_names_for_it(self):
        # AC: architecture AC-9
        tasks = ("# Tasks\n\n### Task 1 [autonomous]: x\n\n- [ ] **Goal**: x\n- **Delivers**: AC-1\n"
                 "- **Touches**: src/judge/ask.py (new), src/judge/batch.py (new), src/evaluator/score.py\n")
        p = self.plan(["| added | `app.judge` (src/judge/ask.py, src/judge/batch.py) | asks model judges |",
                       "| added | `app.evaluator -[imports]-> app.judge` | evaluator calls it |"], tasks=tasks)
        code, out, err = self.diagram(p)
        self.assertEqual(code, 0, err)
        items = re.findall(r"^  %% item (\w+): (.+)$", out, re.M)
        self.assertEqual(sorted(items), [("app_evaluator", "src/evaluator/score.py"),
                                         ("app_judge", "src/judge/ask.py"), ("app_judge", "src/judge/batch.py")])
        self.assertIn('app_judge["<b>judge</b><br/>asks model judges"]', out)

    def test_code_named_for_a_component_that_is_not_added_is_refused(self):
        # AC: architecture AC-9
        code, out, err = self.diagram(self.plan(["| changed | `app.runner` (src/runner/new.py) | x |"]))
        self.assertEqual(code, 2)
        self.assertIn("app.runner", err)

    def test_each_box_names_the_touches_entries_its_component_covers(self):
        # AC: architecture AC-9
        tasks = ("# Tasks\n\n### Task 1 [autonomous]: x\n\n- [ ] **Goal**: x\n- **Delivers**: AC-1\n"
                 "- **Touches**: src/evaluator/score.py, src/evaluator/cards/kinds.py (new), src/evaluator/, "
                 "src/island/__init__.py, docs/x.md\n")
        p = self.plan(["| changed | `app.evaluator` | x |"], tasks=tasks)
        code, out, err = self.diagram(p)
        self.assertEqual(code, 0, err)
        items = re.findall(r"^  %% item (\w+): (.+)$", out, re.M)
        self.assertEqual(sorted(items), [("app_cards", "src/evaluator/cards/kinds.py"),
                                         ("app_evaluator", "src/evaluator/"), ("app_evaluator", "src/evaluator/score.py")])


@unittest.skipUnless(shutil.which("npx"), "npx missing: the real LikeC4 cannot run")
class RealLikeC4(Case):
    """The stand-in's shape holds for the real LikeC4: one agreeing model, one import added."""

    MODEL = """\
        specification {
          element component
          relationship imports
          relationship flow
        }
        model {
          runner = component 'Runner' {
            metadata { code 'src/runner/' }
          }
          evaluator = component 'Evaluator' {
            metadata { code 'src/evaluator/' }
          }
          runner -[imports]-> evaluator
        }
        """

    def test_real_likec4_agrees_then_names_a_new_import(self):
        # AC: architecture AC-2
        # AC: architecture AC-3
        p = self.project(command=LIKEC4, files={"context/architecture/model.c4": self.MODEL})
        code, report = p.check()
        self.assertEqual((code, report["state"]), (0, "agree"), report)
        p.write({"src/evaluator/score.py": "from runner import main\n"})
        code, report = p.check()
        self.assertEqual([(m["from"], m["to"]) for m in report["missing"]], [("evaluator", "runner")])


if __name__ == "__main__":
    unittest.main()
