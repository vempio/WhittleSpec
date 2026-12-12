# WhittleSpec Reference: Architecture model

What a project's architecture model holds, and how it is kept true to the code. Which skills load
this chapter is recorded once, in `ws._meta/SKILL.md` § Chapter routing.

A project may keep a model of its components and the relations between them. Plans state their
change against it, and a check compares it with the code, so a diagram drawn from the model never
has to guess a relation. A project that keeps no model skips all of this.

## What the model holds

- **Components**, each listing the code it covers: files, or folders ending in `/`, relative to
  the project root. A file belongs to the component with the most specific entry, so one component
  can cover a package while another covers a subfolder of it. Two components listing the same
  entry is an error in the model.
- **Relations** of two kinds. An `imports` relation says some file of one component imports a
  file of the other, and the check compares it with the code. Any other kind, such as `flow` for
  data passing through files on disk or over the network, says what the code cannot show, and
  stays a matter of review. A relation that is read from prose rather than from the code names in
  its description where it was read.
- **Everything about one component**: its nouns, ports, states, the facts it owns and the rules
  that bind only it, in its description, with file and symbol names. A reference to another
  component is written `[[id]]`, the component's full id.

The project's architecture document keeps only what spans the whole system: placement rules,
failure directions, how processes meet, vocabulary. It holds no per-component table and no code
path, and it names components as `[[id]]`, so nothing is said in both places and the check finds
a reference a renamed component left behind.

## Building a first model

1. Bind the model with its code folders, and let the check list every file as uncovered and every
   cross-component import as missing; that list is the raw material.
2. Group files into components along the nouns the architecture document already names, about
   one component per noun; a component boundary every task crosses is too fine, one no task
   crosses is too coarse.
3. Draw the grouping as the path one unit of work takes through the components, and have the
   user review it there before anything moves.
4. Write the import relations the check lists, and add each data flow the prose describes, naming
   its source.
5. Move every per-component fact from the architecture document into its component's description
   in one short step, rewrite what stays as `[[id]]` references, repoint the documents that cited
   a moved section, and commit at once: other sessions may be editing the same document.

## Plans

<!-- WS:IF-CONFIGURED architecture-model -->
With a model bound, a plan states its change against the model in an `## Architecture change`
table instead of a free-text components table: one row per change, `| added, changed or removed
| element | what and why |`, the element named exactly as in the model, a component by its full
id (`bench.rack`) and a relation as `source -[kind]-> target`. An added component names the
code it will cover after its id, `` `bench.new` (src/bench/new.py) ``, and the task that builds it
copies that list into the model. The *what and why* becomes the box's subtitle, so about eight
words.

`ws-arch.py diagram <spec-dir>`, run from the project root, prints the plan's *how it works*
diagram: the changed components, the ends of every added or removed relation, and their direct
neighbours up to about twelve boxes, grouped by where they live, with every relation between them
and the plan's added and removed relations labelled. It refuses a table whose names don't fit the
model: a changed or removed element the model lacks, an added one it already has, or a relation
end that is neither. Once the tasks exist, it is run again: each box then names every `Touches:`
entry inside its component, and the status colours the box by the least finished of them.
<!-- /WS -->

## The check

<!-- WS:IF-CONFIGURED architecture-model -->
Whether the project keeps a model, and where, is a binding: `ws-binding get architecture-model`,
with `Model:`, `Code:` and `Command:` lines beneath it, and an optional `Rules:` line naming the
architecture document (`ws._meta/binding-setup.md`). With a model
bound, `ws-arch.py check`, beside this chapter, run from the project root, validates the model
with its tool, reads every Python file under the code folders that git tracks or would track, and
names four kinds of difference: an import between two components the model doesn't connect,
with the importing file and line; an `imports` relation nothing imports any more; a code file no
component covers; an `[[id]]` reference, in the architecture document or a description, to a
component the model doesn't have. An import counts when it resolves to a code file, wherever it sits in the file;
importing a module never counts as importing its parent package.

Its exit code says what it found: 0 the model and the code agree, 1 they differ, 2 the model
itself is invalid and nothing was compared, 3 the model was not checked (no binding, or the tool
unavailable, or the bound architecture document missing). "Not checked" is never reported as agreement. Unbound or `none`: no model is kept.
<!-- /WS -->

## The gate

<!-- WS:IF-CONFIGURED architecture-model -->
A task that changes how components connect changes the model in its own commits, so the model
always describes the code as it is now. At the completion gate, the task's own files are the
`files` list of `ws-trace.py <spec> --task <N>`: what the commits carrying its `Task:` trailer
changed since its start. The gate therefore runs after the task's work is committed, and other
sessions' uncommitted edits never count. `ws-arch.py check --files <those files>` marks each
difference as caused by them or not: a missing relation one of them imports through; a stale
relation whose source component one of them belongs to; an uncovered file among them; a broken
reference when one of them is the architecture document or a model file. It exits 1 only for a
caused difference; the task then adds the relation, removes the stale one, gives the file a
component or fixes the reference, in a commit of its own, and runs the gate again. Differences
other files cause belong to other work: they are listed, and never stop this task.
`ws-status.py` carries the same differences for the spec's diagrams, split into those the spec's
tasks caused and the rest.
<!-- /WS -->
