#!/usr/bin/env python3
"""Check that a project's architecture model matches its code.

Usage: python3 ws-arch.py check [--json] [--files FILE...]
       python3 ws-arch.py diagram <spec-dir>

Run from the project root. The `## Architecture model` section of WHITTLESPEC.md names the model and
the code it covers:

    Binding: likec4
    Model: context/architecture/        the folder holding the model's files
    Code: src/                          code folders, comma-separated; each is an import root
    Command: npx -y likec4@1.61.1       how to run LikeC4
    Rules: ARCHITECTURE.md              optional: the file of system-wide rules, whose
                                        [[component]] references are checked

The check validates the model (`<Command> validate --json --no-layout <Model>`), exports it
(`<Command> export json -o <file> <Model>`), reads every Python file under the code folders that git
tracks or would track, and compares:

  missing    imports between two components the model connects by no `imports` relation, with the
             importing file, the imported file and the line
  stale      `imports` relations no file's import backs, or whose ends list no code
  uncovered  code files no component covers
  references `[[id]]` references to an element the model lacks, in the rules file (with its line)
             and in element descriptions (LikeC4 itself only warns about those); an id is the
             element's full name, such as `bench.rack`

A component is a model element with `metadata { code [...] }`: files, or folders ending in "/",
relative to the project root. A file belongs to the component with the most specific entry; two
components listing the same entry are a model error. An import counts when it resolves to a code
file: `import a.b` and `from a import b` count a/b.py (or a/b/__init__.py), never the parent package;
relative imports, imports inside functions and under TYPE_CHECKING count; other modules don't.
Relations of other kinds (`flow`, ...) are never compared with the code.

With --files, the files a task changed (relative to the project root), each difference is marked
"caused": true when those files cause it: a missing relation one of them imports through; a stale
relation whose source component one of them belongs to; an uncovered file among them; a broken
reference when one of them is the rules file or lies in the model folder. The check then fails
only on caused differences, and reports the rest.

Exit: 0 model and code agree (with --files: no difference is caused by those files), 1 they differ, 2 the model is invalid (LikeC4 errors, or an entry
claimed twice; nothing compared), 3 not checked (no binding, LikeC4 unavailable). --json prints
{"state": "agree"|"differ"|"invalid"|"not checked", ...}.

diagram prints the Mermaid source of a plan's *how it works* diagram, drawn from the model and the
'## Architecture change' table in <spec-dir>/plan.md. Each row is | added, changed or removed |
`element` | what and why |, the element a component id (`bench.rack`) or a relation
(`bench.cell -[imports]-> bench.rack`); an added component may name its code after it, as
`bench.new` (src/bench/new.py, src/bench/more/), so its box can name the Touches entries it covers. It draws the changed components and their direct
neighbours, up to twelve boxes (neighbours connected to the most changed components first; the
description counts those left out), grouped by their parent element, with every relation between
a changed component and a shown one (none between two unchanged neighbours): imports solid, other
kinds dashed and labelled with their kind, the table's added and removed relations labelled and
coloured so. The importing end of an added or
removed relation counts as changed; its other end is always shown. With a
tasks.md, each box gets a `%% item` line for every Touches entry its component covers. Exit 2 with
the reasons when the table is missing, or names a changed or removed element the model lacks, an
added one it already has, or a relation whose end is neither in the model nor added.

Python 3 standard library only.
"""
import ast
import json
import re
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path


class NotChecked(Exception):
    pass


class Invalid(Exception):
    def __init__(self, errors):
        self.errors = errors


def section(root):
    """The Architecture model section's 'Key: value' lines, or None when there is no such section."""
    record = root / "WHITTLESPEC.md"
    text = record.read_text() if record.is_file() else ""
    found = re.search(r"^## Architecture model\s*$(.*?)(?=^## |\Z)", text, re.M | re.S)
    return dict(re.findall(r"^(Binding|Model|Code|Command|Rules):\s*(.+?)\s*$", found.group(1), re.M)) if found else None


def bound(root):
    """Whether WHITTLESPEC.md binds an architecture model (a section whose Binding isn't none)."""
    lines = section(root)
    return lines is not None and lines.get("Binding", "none").strip("`") != "none"


def binding(root):
    """{Model, Code, Command, Rules} from WHITTLESPEC.md's Architecture model section."""
    lines = section(root)
    if lines is None:
        raise NotChecked("no '## Architecture model' section in WHITTLESPEC.md")
    if lines.get("Binding", "none").strip("`") == "none":
        raise NotChecked("the architecture model is bound to none")
    for key in ("Model", "Code", "Command"):
        if key not in lines:
            raise NotChecked(f"the Architecture model section has no '{key}:' line")
    return {"model": lines["Model"].strip("`"), "code": [c.strip(" `") for c in lines["Code"].split(",") if c.strip(" `")],
            "command": shlex.split(lines["Command"].strip("`")),
            "rules": lines["Rules"].strip("`") if "Rules" in lines else None}


def likec4(root, cfg, *args):
    try:
        return subprocess.run([*cfg["command"], *args], cwd=root, capture_output=True, text=True, timeout=300)
    except (FileNotFoundError, PermissionError) as e:
        raise NotChecked(f"cannot run {' '.join(cfg['command'])}: {e}")
    except subprocess.TimeoutExpired:
        raise NotChecked(f"{' '.join(cfg['command'])} did not answer within 300 seconds")


def load_model(root, cfg):
    """The exported model, after LikeC4 has validated it."""
    r = likec4(root, cfg, "validate", "--json", "--no-layout", cfg["model"])
    try:
        verdict = json.loads(r.stdout)
    except json.JSONDecodeError:
        raise NotChecked(f"{' '.join(cfg['command'])} validate printed no report (exit {r.returncode}): "
                         f"{(r.stderr or r.stdout).strip()[-300:]}")
    if not verdict.get("valid"):
        raise Invalid([{"message": e.get("message"), "file": e.get("file"), "line": e.get("line")}
                       for e in verdict.get("errors", [])])
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "model.json"
        r = likec4(root, cfg, "export", "json", "-o", str(out), cfg["model"])
        if r.returncode != 0 or not out.is_file():
            raise NotChecked(f"{' '.join(cfg['command'])} export failed (exit {r.returncode}): "
                             f"{(r.stderr or r.stdout).strip()[-300:]}")
        return json.loads(out.read_text())


def components(model):
    """{entry: component id}, every entry a file or a folder ending in '/'."""
    claims = {}
    for eid, element in model.get("elements", {}).items():
        code = (element.get("metadata") or {}).get("code")
        for entry in [code] if isinstance(code, str) else code or []:
            entry = entry.strip().lstrip("./") if entry.strip() not in (".", "./") else ""
            if entry in claims and claims[entry] != eid:
                raise Invalid([{"message": f"'{entry}' is listed by both {claims[entry]} and {eid}", "file": None,
                                "line": None}])
            claims[entry] = eid
    return claims


def owner(path, claims):
    best = None
    for entry, eid in claims.items():
        hit = path == entry or (entry.endswith("/") and path.startswith(entry)) or entry == ""
        if hit and (best is None or len(entry) > len(best[0])):
            best = (entry, eid)
    return best and best[1]


def code_files(root, folders):
    """Python files under the code folders that git tracks or would track."""
    r = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard", "--", *folders],
                       cwd=root, capture_output=True, text=True)
    if r.returncode != 0:
        raise NotChecked(f"git ls-files failed: {r.stderr.strip()}")
    return sorted({f for f in r.stdout.splitlines() if f.endswith(".py") and (root / f).is_file()})


def module_map(files, folders):
    """{dotted module: file}, each code folder an import root."""
    modules = {}
    for f in files:
        for folder in folders:
            prefix = folder.rstrip("/") + "/" if folder.strip("./") else ""
            if f.startswith(prefix):
                parts = f[len(prefix):-3].split("/")
                if parts[-1] == "__init__":
                    parts = parts[:-1]
                if parts:
                    modules[".".join(parts)] = f
                break
    return modules


def imports(root, path, modules):
    """[(line, imported file)] for every import of `path` that resolves to a code file."""
    try:
        tree = ast.parse((root / path).read_text(), filename=path)
    except (SyntaxError, UnicodeDecodeError, ValueError):
        return []
    own = next((m for m, f in modules.items() if f == path), None)
    package = own if path.endswith("__init__.py") else (own.rpartition(".")[0] if own else "")
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in modules:
                    found.append((node.lineno, modules[alias.name]))
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package.split(".") if package else []
                if node.level - 1 > len(base):
                    continue
                base = base[:len(base) - (node.level - 1)]
                stem = ".".join([*base, node.module] if node.module else base)
            else:
                stem = node.module or ""
            for alias in node.names:
                target = f"{stem}.{alias.name}" if stem else alias.name
                if target in modules:
                    found.append((node.lineno, modules[target]))
                elif stem in modules:
                    found.append((node.lineno, modules[stem]))
    return found


LINK = re.compile(r"\[\[([^\]\s]+)\]\]")


def references(root, cfg, model):
    """`[[id]]` references to elements the model lacks: rules file first, then descriptions."""
    known = set(model.get("elements", {}))
    found = []
    if cfg["rules"]:
        rules = root / cfg["rules"]
        if not rules.is_file():
            raise NotChecked(f"the rules file {cfg['rules']} named in WHITTLESPEC.md does not exist")
        for n, line in enumerate(rules.read_text().splitlines(), 1):
            found += [{"in": cfg["rules"], "line": n, "reference": r} for r in LINK.findall(line) if r not in known]
    for eid, element in sorted(model.get("elements", {}).items()):
        md = (element.get("description") or {}).get("md", "") if isinstance(element.get("description"), dict) \
            else element.get("description") or ""
        found += [{"in": eid, "reference": r} for r in LINK.findall(md) if r not in known]
    return found


def check(root, changed=None):
    cfg = binding(root)
    model = load_model(root, cfg)
    claims = components(model)
    files = code_files(root, cfg["code"])
    modules = module_map(files, cfg["code"])
    found = {}
    for f in files:
        source = owner(f, claims)
        if not source:
            continue
        for line, target_file in imports(root, f, modules):
            target = owner(target_file, claims)
            if target and target != source:
                found.setdefault((source, target), []).append({"file": f, "imports": target_file, "line": line})
    with_code = set(claims.values())
    declared, stale = set(), []
    for r in model.get("relations", {}).values():
        if r.get("kind") != "imports":
            continue
        pair = (r["source"].get("model"), r["target"].get("model"))
        if pair[0] not in with_code or pair[1] not in with_code:
            stale.append({"from": pair[0], "to": pair[1], "why": "an end lists no code"})
        elif pair not in found:
            stale.append({"from": pair[0], "to": pair[1], "why": "no file imports it"})
        declared.add(pair)
    missing = [{"from": s, "to": t, "files": sorted(fs, key=lambda x: (x["file"], x["line"]))}
               for (s, t), fs in sorted(found.items()) if (s, t) not in declared]
    uncovered = [{"file": f} for f in files if not owner(f, claims)]
    refs = references(root, cfg, model)
    state = "differ" if missing or stale or uncovered or refs else "agree"
    report = {"state": state, "missing": missing, "stale": stale, "uncovered": uncovered, "references": refs,
              "components": len(with_code), "files": len(files)}
    if changed is not None:
        mark(report, set(changed), claims, cfg)
    return report


def mark(report, changed, claims, cfg):
    """Mark each difference caused or not by the changed files, and count the caused ones."""
    owners = {owner(f, claims) for f in changed}
    model = cfg["model"].rstrip("/") + "/"
    touches_refs = any(f == cfg["rules"] or f.startswith(model) for f in changed)
    for m in report["missing"]:
        m["caused"] = any(f["file"] in changed for f in m["files"])
    for r in report["stale"]:
        r["caused"] = r["from"] in owners
    for u in report["uncovered"]:
        u["caused"] = u["file"] in changed
    for r in report["references"]:
        r["caused"] = touches_refs
    report["caused"] = sum(d["caused"] for kind in ("missing", "stale", "uncovered", "references")
                           for d in report[kind])


def render(report):
    state = report["state"]
    if state == "not checked":
        return f"Architecture model not checked: {report['why']}"
    if state == "invalid":
        lines = ["Architecture model invalid; nothing compared:"]
        lines += [f"  {e.get('file') or ''}{':' + str(e['line']) if e.get('line') else ''} {e['message']}".rstrip()
                  for e in report["errors"]]
        return "\n".join(lines)
    if state == "agree":
        return f"Model and code agree ({report['components']} components, {report['files']} files)."
    if "caused" not in report:
        return "\n".join(["Model and code differ:", *differences(report, lambda d: True)])
    lines = ([f"Model and code differ; {report['caused']} caused by the given files:",
              *differences(report, lambda d: d["caused"])] if report["caused"]
             else ["No difference between model and code is caused by the given files."])
    rest = differences(report, lambda d: not d["caused"])
    if rest:
        lines += ["Elsewhere, not caused by them:", *rest]
    return "\n".join(lines)


def differences(report, keep):
    return [f"  {d['text']}" for d in described(report) if keep(d)]


def described(report):
    """[{kind, text, caused?}] one per difference, in report order: missing, stale, uncovered, references."""
    out = []
    def add(kind, d, text):
        out.append({"kind": kind, "text": text, **({"caused": d["caused"]} if "caused" in d else {})})
    for m in report["missing"]:
        first = m["files"][0]
        more = f" and {len(m['files']) - 1} more" if len(m["files"]) > 1 else ""
        add("missing", m, f"{m['from']} imports {m['to']}, which the model doesn't show: "
                          f"{first['file']}:{first['line']} imports {first['imports']}{more}")
    for s in report["stale"]:
        add("stale", s, f"the model's {s['from']} -[imports]-> {s['to']} is stale: {s['why']}")
    for u in report["uncovered"]:
        add("uncovered", u, f"{u['file']} belongs to no component")
    for r in report["references"]:
        where = f"{r['in']}:{r['line']}" if "line" in r else f"the description of {r['in']}"
        add("references", r, f"{where} refers to [[{r['reference']}]], which the model doesn't have")
    return out


MAX_BOXES = 12
ELEMENT = re.compile(r"^`?([^`(]+?)`?\s*(?:\(([^)]*)\))?$")
RELATION = re.compile(r"^(\S+)\s+-\[(\w+)\]->\s+(\S+)$")
CLASSES = {"new": "stroke:#3fb950,stroke-width:2px", "changed": "stroke:#d4a72c,stroke-width:2px",
           "removed": "stroke:#f85149,stroke-width:2px,stroke-dasharray:4 3", "existing": "stroke:#6a6a72,stroke-width:1px"}
KIND = {"added": "new", "changed": "changed", "removed": "removed"}


def change_table(plan):
    """[(change, element, text)] from the plan's '## Architecture change' table, or None."""
    text = plan.read_text() if plan.is_file() else ""
    found = re.search(r"^## Architecture change\s*$(.*?)(?=^## |\Z)", text, re.M | re.S)
    if not found:
        return None
    rows = []
    for line in found.group(1).splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if not line.strip().startswith("|") or len(cells) != 3 or cells[0].lower() == "change" or set(cells[0]) <= set("-: "):
            continue
        element = ELEMENT.match(cells[1])
        name, code = (element.group(1).strip(), element.group(2)) if element else (cells[1].strip("` "), None)
        rows.append((cells[0], name, [c.strip(" `") for c in code.split(",") if c.strip(" `")] if code else [], cells[2]))
    return rows


def box(eid):
    return re.sub(r"\W", "_", eid)


def touches(spec_dir):
    """Every Touches entry of the spec's tasks, marks such as '(new)' removed."""
    tasks = spec_dir / "tasks.md"
    if not tasks.is_file():
        return []
    out = []
    for line in re.findall(r"^- \*\*Touches\*\*:\s*(.+)$", tasks.read_text(), re.M):
        for entry in line.split(","):
            entry = re.sub(r"\s*\((new|removed)\)\s*$", "", entry.strip(" `")).strip(" `")
            if entry and entry not in out:
                out.append(entry)
    return out


def diagram(root, spec_dir):
    cfg = binding(root)
    model = load_model(root, cfg)
    claims = components(model)
    rows = change_table(spec_dir / "plan.md")
    if rows is None:
        raise Invalid([{"message": f"{spec_dir / 'plan.md'} has no '## Architecture change' table", "file": None, "line": None}])
    elements = model.get("elements", {})
    relations = {(r["source"].get("model"), r.get("kind"), r["target"].get("model")) for r in model.get("relations", {}).values()}
    errors, changed, added_rel, removed_rel, texts = [], {}, set(), set(), {}
    for change, element, code, text in rows:
        kind = change.lower()
        if kind not in KIND:
            errors.append(f"'{change}' for {element} is not added, changed or removed")
            continue
        rel = RELATION.match(element.strip())
        if rel:
            triple = (rel.group(1), rel.group(2), rel.group(3))
            if kind == "added" and triple in relations:
                errors.append(f"{element} is added, but the model already has it")
            elif kind in ("changed", "removed") and triple not in relations:
                errors.append(f"{element} is {kind}, but the model doesn't have it")
            (added_rel if kind == "added" else removed_rel if kind == "removed" else set()).add(triple)
            continue
        eid = element.strip()
        if code and kind != "added":
            errors.append(f"{eid} names code, but only an added component does; the model lists the others' code")
        for entry in code:
            claims.setdefault(entry, eid)
        if kind == "added" and eid in elements:
            errors.append(f"{eid} is added, but the model already has it")
        elif kind != "added" and eid not in elements:
            errors.append(f"{eid} is {kind}, but the model doesn't have it")
        changed[eid] = KIND[kind]
        texts[eid] = text
    known = set(elements) | {e for e, k in changed.items() if k == "new"}
    for s, _, t in added_rel:
        for end in (s, t):
            if end not in known:
                errors.append(f"{end}, an end of an added relation, is neither in the model nor added")
    if errors:
        raise Invalid([{"message": e, "file": None, "line": None} for e in errors])

    forced = []
    for s_, kind, t in added_rel | removed_rel:
        changed.setdefault(s_, "changed")  # its code gains or loses the import
        forced.append(t)
    edges = (relations - removed_rel) | added_rel
    links = {}
    for s, _, t in edges | removed_rel:
        for a, b in ((s, t), (t, s)):
            if a in changed and b not in changed:
                links.setdefault(b, set()).add(a)
    ends = [t for t in dict.fromkeys(forced) if t not in changed]
    ranked = [n for n in sorted(links, key=lambda n: (-len(links[n]), n)) if n not in ends]
    room = max(MAX_BOXES - len(changed) - len(ends), 0)
    shown = list(changed) + ends + ranked[:room]
    left_out = len(ranked) - len(ranked[:room])

    title = lambda eid: (elements.get(eid) or {}).get("title") or eid.rpartition(".")[2]
    parent = lambda eid: eid.rpartition(".")[0]
    lines = ["flowchart LR", "  accDescr {",
             f"    What you are looking at: the components the plan of {spec_dir.name} adds, changes or removes in the "
             "architecture model, with the components directly connected to them, grouped by where they live. A solid "
             "arrow is an import, a dashed one data passing another way; the plan's added and removed relations say so "
             "on the arrow." + (f" {left_out} more neighbours are left out to keep it readable." if left_out else ""),
             "",
             f"    Plan for {spec_dir.name}, drawn from the architecture model and the plan's change table.", "  }"]
    covered = {}
    for entry in touches(spec_dir):
        if entry.startswith(("~", "/")):
            continue
        comp = owner(entry, claims) or (owner(entry.rstrip("/") + "/", claims) if entry.endswith("/") else None)
        if comp in shown:
            covered.setdefault(comp, []).append(entry)
    for comp in shown:
        for entry in covered.get(comp, []):
            lines.append(f"  %% item {box(comp)}: {entry}")
    groups = {}
    for eid in shown:
        groups.setdefault(parent(eid), []).append(eid)
    for group, members in groups.items():
        if group:
            lines += [f'  subgraph {box(group)}["{title(group)}"]', "    direction TB"]
        for eid in members:
            sub = f"<br/>{texts[eid]}" if texts.get(eid) else ""
            lines.append(f'    {box(eid)}["<b>{title(eid)}</b>{sub}"]')
        if group:
            lines.append("  end")
    link_styles = {}
    for s, kind, t in sorted(edges | removed_rel):
        if s not in shown or t not in shown or (s not in changed and t not in changed):
            continue
        mark = "added" if (s, kind, t) in added_rel else "removed" if (s, kind, t) in removed_rel else ""
        arrow = "-->" if kind == "imports" else "-.->"
        label = f"{mark}: {kind}" if mark else ("" if kind == "imports" else kind)
        if mark:
            link_styles.setdefault(mark, []).append(sum(1 for x in lines if re.match(r"^  \S+ (-->|-\.->)", x)))
        lines.append(f"  {box(s)} {arrow}|{label}| {box(t)}" if label else f"  {box(s)} {arrow} {box(t)}")
    for mark, idx in link_styles.items():
        colour = CLASSES["new" if mark == "added" else "removed"].split(",")[0]
        lines.append(f"  linkStyle {','.join(map(str, idx))} {colour},stroke-width:2px")
    for name, style in CLASSES.items():
        lines.append(f"  classDef {name} {style}")
    for eid in shown:
        lines.append(f"  class {box(eid)} {changed.get(eid, 'existing')}")
    return "\n".join(lines) + "\n"


def main(argv):
    if argv[:1] in (["--help"], ["-h"]):
        print(__doc__)
        return 0
    if argv[:1] == ["diagram"]:
        if len(argv) != 2:
            print(__doc__, file=sys.stderr)
            return 64
        try:
            print(diagram(Path.cwd(), Path(argv[1])), end="")
            return 0
        except NotChecked as e:
            print(f"Architecture model not checked: {e}", file=sys.stderr)
            return 3
        except Invalid as e:
            print("The plan's change table doesn't fit the model:", file=sys.stderr)
            for x in e.errors:
                print(f"  {x['message']}", file=sys.stderr)
            return 2
    args = [a for a in argv if a != "--json"]
    changed = None
    if "--files" in args:
        i = args.index("--files")
        changed, args = args[i + 1:], args[:i]
    if args != ["check"]:
        print(__doc__, file=sys.stderr)
        return 64
    root = Path.cwd()
    try:
        report = check(root, changed)
    except NotChecked as e:
        report = {"state": "not checked", "why": str(e)}
    except Invalid as e:
        report = {"state": "invalid", "errors": e.errors}
    print(json.dumps(report, indent=2) if "--json" in argv else render(report))
    if report["state"] == "differ" and "caused" in report:
        return 1 if report["caused"] else 0
    return {"agree": 0, "differ": 1, "invalid": 2, "not checked": 3}[report["state"]]


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
