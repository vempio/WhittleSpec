#!/usr/bin/env python3
"""Write the status of a spec's change, for diagrams that colour its items and criteria.

Usage: python3 ws-status.py <spec-dir> [--junit FILE ...] [--out FILE]

Takes criteria, citing tests, delivering tasks and unplanned files from ws-trace.py (beside this
script), test results from JUnit XML files, and prints a JSON status (or writes it to --out and prints
a one-line summary). It never runs tests and never guesses a link: a spec without numbered criteria
gets its tasks' state and a note to number them with /ws.refine.

JUnit files: --junit, else the `Results:` line in WHITTLESPEC.md's Verification section (a path or a
glob, relative to the project root). Each citation belongs to the test it sits in (the nearest Python
test function above it, a C++ TEST_CASE name, or a BDD scenario name); a JUnit case matches when its
name, without a parameter suffix like "[a]", equals the test's name. When cases of that name come from
several classes, only those whose class or file names the citing file count. A test fails if any of
its cases failed, is skipped if all were skipped, and passed otherwise.

Output ("version": 1):
  items     {entry: {key, state, change, tasks [{n, done, says}], plan, files, outside_repo, flags}}
            one per Touches entry. state: planned (only open tasks name it), partial (finished and
            open tasks do), unconfirmed (all finished, but a criterion they deliver isn't passing),
            built. change: from a "(new)" or "(removed)" mark on the entry, else changed.
  criteria  [{id, text, demo, state, tests [{file, line, name, tag, status}], tasks, items, why}]
            state: failing (a citing test failed), passing (one passed, none failed; a demo criterion
            when a finished delivering task records its demo), not run (cited, no result), untested.
            test status: passed, failed, skipped, pending (placeholder), no result, ambiguous.
  results   {files, written, unmatched [{file, line, name, reason}], stale}
            stale: null, or {newer [up to ten files], count}: code or test files changed after the
            oldest results file was written, committed or not (specs and documents don't count)
  unplanned {checked, commits, files {file: ["<commit> <subject>"]}, code, note}
  diagrams  [{title, asked_for, boxes, unknown_boxes [{box, item}], dark_tasks}] from the spec's
            diagrams.md: a '## <title>' section per diagram, an '**Asked for**:' line, a Mermaid block
            whose boxes name their item with '%% item <box>: <Touches entry>' (optionally '(task 2)'
            for part of a file) and process steps their tasks with '%% step <box>: tasks 1, 2';
            unknown_boxes name an item no task lists, dark_tasks the tasks no box shows
  unshown   Touches entries no box of the spec's diagrams shows (empty when no diagram names items)
  architecture  only when WHITTLESPEC.md binds an architecture model: ws-arch.py's check with the
            files this spec's tasks' own commits changed. {state: agree | differ | invalid | not
            checked, caused, differences [{kind, text, caused}], errors, why}
  tasks, neighbours, commit, tests, spec, generated, note

Python 3 standard library only.
"""
import ast
import glob
import importlib.util
import json
import re
import subprocess
import sys
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location("ws_trace", HERE / "ws-trace.py")
trace = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(trace)
_spec = importlib.util.spec_from_file_location("ws_arch", HERE / "ws-arch.py")
arch = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(arch)

CODE_EXT = (".py", ".c", ".h", ".cpp", ".hpp", ".ts", ".tsx", ".js", ".go", ".rs", ".sh")


def fail(message):
    print(f"ws-status: {message}", file=sys.stderr)
    sys.exit(2)


def cited_test(root, file, line):
    """The test a citation belongs to: the nearest test function, TEST_CASE or scenario at or above it."""
    try:
        lines = (root / file).read_text(errors="ignore").splitlines()[:line]
    except OSError:
        return None
    for text in reversed(lines):
        m = (re.match(r"\s*(?:async\s+)?def\s+(test\w*)", text)
             or re.match(r"\s*(?:TEST_CASE|SCENARIO)\s*\(\s*\"([^\"]+)\"", text)
             or re.match(r"\s*(?:Scenario|Scenario Outline):\s*(.+)", text))
        if m:
            return m.group(1).strip()
    return None


def results_files(root, explicit):
    """JUnit files from --junit, else from the Results line of WHITTLESPEC.md's Verification section."""
    patterns = explicit
    if not patterns:
        binding = root / "WHITTLESPEC.md"
        if binding.is_file():
            section = re.search(r"^## Verification\s*$(.*?)(?=^## |\Z)", binding.read_text(), re.M | re.S)
            line = section and re.search(r"^Results:\s*(.+?)\s*$", section.group(1), re.M)
            patterns = [line.group(1).strip("`")] if line else []
    files = []
    for p in patterns:
        hits = sorted(glob.glob(str(root / p))) or ([str(root / p)] if (root / p).is_file() else [])
        files += [Path(h) for h in hits]
    return files


def read_junit(files):
    """{test name without parameter suffix: [(classname, file attribute, status)]}"""
    cases = {}
    for f in files:
        try:
            tree = ET.parse(f)
        except (ET.ParseError, OSError):
            continue
        for case in tree.getroot().iter("testcase"):
            name = re.sub(r"\[.*\]$", "", case.get("name", "")).strip()
            status = ("failed" if case.find("failure") is not None or case.find("error") is not None
                      else "skipped" if case.find("skipped") is not None else "passed")
            cases.setdefault(name, []).append((case.get("classname", ""), case.get("file", ""), status))
    return cases


def test_result(cases, name, file):
    """(status, reason) for the cited test `name` in `file`; reason is set when no single test matched."""
    found = cases.get(name, [])
    if not found:
        return "no result", "no JUnit case of this name"
    if len({c[0] for c in found}) > 1:
        stem = Path(file).stem
        found = [c for c in found if stem in c[0] or (c[1] and Path(c[1]).stem == stem)]
        if not found:
            return "no result", "cases of this name exist, none from this file"
        if len({c[0] for c in found}) > 1:
            return "ambiguous", "cases of this name in several classes of this file"
    statuses = [c[2] for c in found]
    if "failed" in statuses:
        return "failed", None
    if all(s == "skipped" for s in statuses):
        return "skipped", None
    return "passed", None


def stale(root, tracked, files):
    """{newer: [up to ten files], count} for code and test files changed since the oldest results file
    was written, whether committed or not; None when nothing changed. Specs and documents don't count.
    A file deleted in the working tree counts when its directory changed since; one deleted in a
    commit, when the commit is newer."""
    if not files:
        return None
    written = min(f.stat().st_mtime for f in files)
    counts = lambda f: f.endswith(CODE_EXT + (".feature",)) and not f.startswith("specs/")
    newer = set()
    for f in filter(counts, tracked):
        path = root / f
        if path.exists():
            if path.stat().st_mtime > written:
                newer.add(f)
        elif not path.parent.exists() or path.parent.stat().st_mtime > written:
            newer.add(f)
    log = trace.git(root, "log", f"--since=@{int(written)}", "--diff-filter=D", "--name-only", "--format=") or ""
    newer |= {f for f in log.split("\n") if f and counts(f) and not (root / f).exists()}
    return {"newer": sorted(newer)[:10], "count": len(newer)} if newer else None


ITEM_LINE = re.compile(r"^\s*%%\s*item\s+([\w-]+)\s*:\s*(.+?)\s*$", re.M)
PART = re.compile(r"\s*\([^)]*\)$")  # "(task 2)" or "(task 3, removed)": the box shows part of the file
STEP_LINE = re.compile(r"^\s*%%\s*step\s+[\w-]+\s*:\s*tasks?\s+([\d,\s]+?)\s*$", re.M)


def committed_diagrams(spec_dir, entries, touches=None):
    """([{title, asked_for, boxes, unknown_boxes [{box, item}], dark_tasks}], [Touches entries no box shows])
    from the spec's diagrams.md: one diagram per '## <title>' section with an '**Asked for**:' line and a
    Mermaid block. A box names its item with '%% item <box>: <Touches entry>'; boxes without such a
    line are context and unchecked. Entries no box shows count only when some diagram names items.
    dark_tasks: tasks no box of the diagram shows, from touches {task number: its Touches entries}; a
    box narrowed with '(task 2)' shows only the tasks it names, a '%% step <box>: tasks 1, 2' line those."""
    path = spec_dir / "diagrams.md"
    if not path.is_file():
        return [], []
    diagrams, shown = [], set()
    for section in re.split(r"^## ", path.read_text(), flags=re.M)[1:]:
        title, _, body = section.partition("\n")
        asked = re.search(r"^\*\*Asked for\*\*:\s*(.+?)\s*$", body, re.M)
        block = re.search(r"^```mermaid\s*\n(.*?)^```", body, re.M | re.S)
        source = block.group(1) if block else ""
        lines = list(ITEM_LINE.finditer(source))
        boxes = [(m.group(1), PART.sub("", m.group(2))) for m in lines]
        shown |= {item for _, item in boxes}
        lit = {int(n) for m in STEP_LINE.finditer(source) for n in re.findall(r"\d+", m.group(1))}
        for m in lines:
            item, part = PART.sub("", m.group(2)), PART.search(m.group(2))
            named = {int(n) for n in re.findall(r"\d+", part.group(0))} if part else None
            lit |= {k for k, entries_of in (touches or {}).items() if item in entries_of and (named is None or k in named)}
        diagrams.append({"title": title.strip(), "asked_for": asked.group(1) if asked else None, "boxes": len(boxes),
                         "unknown_boxes": [{"box": b, "item": i} for b, i in boxes if i not in entries],
                         "dark_tasks": sorted(k for k in (touches or {}) if k not in lit)})
    unshown = [e for e in entries if e not in shown] if shown else []
    return diagrams, unshown


def plan_purposes(spec_dir):
    """{name in a plan table's first column, backticks removed: its second column}"""
    rows = {}
    plan = spec_dir / "plan.md"
    if plan.is_file():
        for line in plan.read_text().splitlines():
            m = re.match(r"^\|\s*`?([^|`]+?)`?(?:\s*\(new\))?\s*\|\s*(.+?)\s*\|", line)
            if m and m.group(1).strip() not in ("Component", "Risk") and not set(m.group(1)) <= set("- "):
                rows[m.group(1).strip()] = m.group(2).strip()
    return rows


def task_titles(delivered):
    titles = {}
    for key, t in delivered.items():
        m = re.search(rf"^### Task {re.escape(t['number'])}\b[^:\n]*:\s*(.*)$", t["file"].read_text(), re.M)
        titles[key] = m.group(1).strip() if m else ""
    return titles


def import_graph(root, tracked):
    """Python import edges between tracked modules: {file: set(files it imports)}, resolved against src/
    when the repository has one, else against its root."""
    base = "src/" if any(f.startswith("src/") for f in tracked) else ""
    pyfiles = [f for f in tracked if f.endswith(".py") and f.startswith(base) and not re.search(r"(^|/)tests?/", f)]
    by_mod = {}
    for f in pyfiles:
        mod = f[len(base):-3].replace("/", ".")
        by_mod[mod[:-9] if mod.endswith(".__init__") else mod] = f
    edges = {}
    for f in pyfiles:
        try:
            tree = ast.parse((root / f).read_text(errors="ignore"))
        except (SyntaxError, OSError, ValueError):
            continue
        pkg = f[len(base):-3].replace("/", ".").rsplit(".", 1)[0]
        targets = set()
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                if node.level:
                    up = pkg.split(".")[: len(pkg.split(".")) - node.level + 1]
                    mod = ".".join(up + ([mod] if mod else []))
                names = [mod] + [f"{mod}.{a.name}" for a in node.names]
            for n in names:
                while n and n not in by_mod:
                    n = n.rpartition(".")[0]
                if n and by_mod[n] != f:
                    targets.add(by_mod[n])
        edges[f] = targets
    return edges


def neighbours(root, tracked, affected):
    """Unchanged modules importing, or imported by, the affected files; the twelve most connected."""
    links = {}
    for f, targets in import_graph(root, tracked).items():
        if f in affected:
            for t in targets - affected:
                links.setdefault(t, {"uses": set(), "used_by": set()})["used_by"].add(f)
        else:
            for t in targets & affected:
                links.setdefault(f, {"uses": set(), "used_by": set()})["uses"].add(t)
    links = {f: v for f, v in links.items() if not f.endswith("__init__.py")}  # connect to everything, say nothing
    ranked = sorted(links.items(), key=lambda kv: -(len(kv[1]["uses"]) + len(kv[1]["used_by"])))
    return {"shown": [{"file": f, "uses": sorted(v["uses"]), "used_by": sorted(v["used_by"])} for f, v in ranked[:12]],
            "total": len(links)}


def shown(path, root):
    """A path relative to the project root when it lies inside it, else as given."""
    return str(path.relative_to(root)) if path.is_relative_to(root) else str(path)


def architecture(root, spec, delivered):
    """The architecture check with the files this spec's tasks changed; None when no model is bound."""
    if not arch.bound(root):
        return None
    files = sorted({f for k, t in delivered.items() for f in trace.own_files(root, spec, k, t)["files"]})
    try:
        report = arch.check(root, files)
    except arch.NotChecked as e:
        return {"state": "not checked", "why": str(e)}
    except arch.Invalid as e:
        return {"state": "invalid", "errors": e.errors}
    return {"state": report["state"], "caused": report["caused"], "differences": arch.described(report)}


def status(spec_dir, junit=None):
    root = trace.project_root(spec_dir)
    r = subprocess.run([sys.executable, str(HERE / "ws-trace.py"), str(spec_dir)], capture_output=True, text=True)
    if r.returncode != 0:
        fail(r.stderr.strip() or f"ws-trace.py exited {r.returncode}")
    report = json.loads(r.stdout)
    delivered = trace.read_tasks(spec_dir) or {}
    tracked = (trace.git(root, "ls-files") or "").split("\n")
    titles = task_titles(delivered)
    purposes = plan_purposes(spec_dir)

    files = results_files(root, junit)
    cases = read_junit(files)
    unmatched = []
    criteria = []
    for c in report["criteria"]:
        if c["removed"]:
            continue
        tests = []
        for x in c["citations"]:
            name = cited_test(root, x["file"], x["line"])
            if x["pending"]:
                st, reason = "pending", None
            elif name is None:
                st, reason = "no result", "no test found above the citation"
            elif not files:
                st, reason = "no result", None
            else:
                st, reason = test_result(cases, name, x["file"])
            if reason and files:
                unmatched.append({"file": x["file"], "line": x["line"], "name": name, "reason": reason})
            tests.append({"file": x["file"], "line": x["line"], "name": name or f"{x['file']}:{x['line']}",
                          "tag": f"AC: {report['spec']} {c['id']}", "status": st})
        st = [t["status"] for t in tests]
        demo_shown = c["demo"] and any(delivered[k]["done"] and c["id"] in delivered[k]["demos"] for k in c["tasks"] if k in delivered)
        state = ("failing" if "failed" in st else "passing" if "passed" in st or demo_shown
                 else "not run" if any(s in ("no result", "ambiguous") for s in st) else "untested")
        criteria.append({"id": c["id"], "text": c["text"], "demo": c["demo"], "state": state, "tests": tests,
                         "tasks": [{"n": k, "done": delivered[k]["done"]} for k in c["tasks"] if k in delivered]})
    by_id = {c["id"]: c for c in criteria}

    items = {}
    for key, t in delivered.items():
        marks = t.get("touch_marks", {})
        for entry in t["touches"]:
            item = items.setdefault(entry, {"key": entry, "tasks": [], "change": "changed", "criteria": set()})
            item["tasks"].append({"n": key, "done": t["done"], "says": titles.get(key, "")})
            if marks.get(entry):
                item["change"] = marks[entry]
            item["criteria"] |= {cid for cid in (t["delivers"] or []) if cid in by_id}
    for entry, item in items.items():
        done = [x for x in item["tasks"] if x["done"]]
        state = "partial" if done and len(done) < len(item["tasks"]) else "built" if done else "planned"
        if state == "built" and any(by_id[cid]["state"] != "passing" for cid in item["criteria"]):
            state = "unconfirmed"
        item["state"] = state
        item["outside_repo"] = entry.startswith(("~", "/"))
        paths, prefixes = trace.planned(root, [entry])
        item["files"] = sorted({f for f in tracked if f in paths or any(f.startswith(p) for p in prefixes)})
        item["plan"] = purposes.get(entry) or purposes.get(Path(entry.rstrip("/")).name)
        item["flags"] = []
        if done and not item["files"] and not item["outside_repo"] and item["change"] != "removed":
            item["flags"].append("a finished task names it, but no such file exists")
        item["criteria"] = sorted(item["criteria"], key=lambda cid: int(cid.split("-")[1]))
    for c in criteria:
        c["items"] = sorted(k for k, v in items.items() if c["id"] in v["criteria"])
        c["why"] = {k: [f"named by task {', '.join(str(x['n']) for x in items[k]['tasks'])}, which delivers it"] for k in c["items"]}

    gaps = [g for g in report["gaps"] if g["kind"] in ("unplanned", "unplanned-unchecked")]
    finished = [k for k, t in delivered.items() if t["done"]]
    unchecked = {g["detail"]["task"] for g in gaps if g["kind"] == "unplanned-unchecked"}
    checked = [k for k in finished if k not in unchecked]
    unplanned = {}
    for g in gaps:
        if g["kind"] == "unplanned":
            unplanned.setdefault(g["detail"]["file"], []).extend(f"{x['id'][:9]} {x['subject']}" for x in g["detail"]["commits"])
    item_roots = {f.split("/")[0] for v in items.values() for f in v["files"] if f.endswith(CODE_EXT) and "/" in f}
    code = sorted(f for f in unplanned if f.endswith(CODE_EXT) and f.split("/")[0] in item_roots
                  and not re.search(r"(^|/)tests?/|(^|/)test_[^/]*$", f) and (root / f).exists())
    if checked:
        note = f"files changed by the commits of {len(checked)} finished task(s) that their Touches lines don't name"
        if unchecked:
            note += f"; not checked for task(s) {', '.join(str(k) for k in sorted(unchecked, key=str))}: no recorded start or finishing commit"
    else:
        note = "not checked: no finished task has a recorded start and finishing commit" if finished else "no finished task yet"

    affected = {f for v in items.values() for f in v["files"] if f.endswith(".py")} | set(code)
    head = (trace.git(root, "rev-parse", "--short", "HEAD") or "").strip()
    dirty = bool((trace.git(root, "status", "--porcelain", "--untracked-files=no") or "").strip())
    written = max((f.stat().st_mtime for f in files), default=None)
    out = {
        "version": 1,
        "spec": shown(spec_dir, root),
        "commit": head + ("+uncommitted changes" if dirty else ""),
        "generated": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "tests": (f"from {', '.join(shown(f, root) for f in files)}" if files else "no test results found"),
        "results": {"files": [shown(f, root) for f in files],
                    "written": datetime.fromtimestamp(written, timezone.utc).isoformat(timespec="seconds") if written else None,
                    "unmatched": unmatched,
                    "stale": stale(root, tracked, files)},
        "tasks": [{"n": k, "title": titles.get(k, ""), "done": t["done"], "items": list(t["touches"])} for k, t in delivered.items()],
        "items": items,
        "criteria": criteria,
        "unplanned": {"checked": bool(checked), "commits": len(checked), "files": unplanned, "code": code, "note": note},
        "neighbours": neighbours(root, tracked, affected),
    }
    out["diagrams"], out["unshown"] = committed_diagrams(spec_dir, list(items), {k: set(t["touches"]) for k, t in delivered.items()})
    model = architecture(root, report["spec"], delivered)
    if model is not None:
        out["architecture"] = model
    if not report["criteria"]:
        out["note"] = "this spec's criteria aren't numbered yet, so no test is linked to one; /ws.refine numbers them"
    return out


def main(argv):
    args, junit, out = argv[1:], [], None
    if args and args[0] in ("-h", "--help"):
        print(__doc__.strip())
        return
    while "--junit" in args:
        i = args.index("--junit")
        junit.append(args[i + 1])
        del args[i:i + 2]
    if "--out" in args:
        i = args.index("--out")
        out = Path(args[i + 1])
        del args[i:i + 2]
    if len(args) != 1:
        fail("usage: python3 ws-status.py <spec-dir> [--junit FILE ...] [--out FILE]")
    spec_dir = Path(args[0]).absolute()  # not resolve(): specs/ may be a link into another repository
    if not (spec_dir / "requirements.md").is_file():
        fail(f"no requirements.md in {spec_dir}")
    st = status(spec_dir, junit)
    body = json.dumps(st, indent=1, ensure_ascii=False)
    if out is None:
        print(body)
        return
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(body)
    count = lambda state: sum(c["state"] == state for c in st["criteria"])
    print(f"{len(st['items'])} items ({sum(i['state'] == 'partial' for i in st['items'].values())} partly built), "
          f"{len(st['criteria'])} criteria ({count('passing')} passing, {count('failing')} failing, {count('not run')} not run, "
          f"{count('untested')} untested), {len(st['results']['unmatched'])} citations without a single result, "
          + (f"results older than {st['results']['stale']['count']} changed file(s), " if st["results"]["stale"] else "")
          + (f"{len(st['unplanned']['files'])} unplanned files" if st["unplanned"]["checked"] else "unplanned files not checked")
          + (f", {sum(len(d['unknown_boxes']) for d in st['diagrams'])} boxes naming an unlisted item, {len(st['unshown'])} items no box shows"
             f", {sum(len(d['dark_tasks']) for d in st['diagrams'])} tasks a diagram doesn't show" if st["diagrams"] else "")
          + f" -> {out}")


if __name__ == "__main__":
    main(sys.argv)
