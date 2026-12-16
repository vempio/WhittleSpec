# WhittleSpec Reference: Diagrams

Which diagrams a spec gets, what goes into them, and how they are reviewed and kept. Which
skills load this chapter is recorded once, in `ws._meta/SKILL.md` § Chapter routing.

A diagram shows a spec's change so that a reviewer spots errors in the spec, and later sees
what is left, without reading every task. It shows factual state, current or planned: every
box stands for a real item -- a file, directory, module, skill section, endpoint -- that
exists or that a task says will exist. A box with no such item is a description, and belongs
in the spec's prose instead.

## Which diagrams each step draws

Draw rather than withhold: the user ignores a diagram that doesn't help, which costs less
than a missing one.

- **Requirements**: when the change alters what an operator does, a process diagram -- one
  line of steps, with what the operator did before and does now inside each changed step,
  not two parallel lanes. When it doesn't, say so in one line instead of drawing an empty one.
- **Plan**: two diagrams, always, each answering one question.
  - *What changes*: every item the tasks' `Touches:` lines name, grouped by where it lives
    (directory, package, repository), with few or no arrows. The status colours these boxes,
    and the task buttons light up what each task delivers.
  - *How it works*: only the parts on the changed path, with arrows for the data and calls
    flowing between them, laid out mostly in one direction. Every arrow is labelled with what
    passes along it ("the judge's reply", "the score record"), so the path reads without the
    spec. In a project that keeps an
    architecture model, it is generated from the model instead of drawn, and its arrows are
    checked against the code (`architecture.md` § Plans).
- **On request**: any diagram the user asks for, at any step. A kind of diagram asked for in
  more than one spec is added to this list at the retro.

## What is drawn and what is derived

The diagram holds only what nothing else holds:

- layout and grouping;
- which item each box is: `%% item <box>: <Touches entry>`, the entry exactly as a task's
  `Touches:` line writes it. A box showing part of a file narrows it with `(task 2)`, and may
  give that part's own change, `(task 3, removed)`;
- the data-flow arrows;
- which tasks deliver a step, in a process diagram or a *how it works* diagram:
  `%% step <box>: tasks 1, 2`;
- an `accDescr { ... }` block: what the reader is looking at, their goal, what the change
  gives them, and whether it shows today's state or a plan, naming the spec.

Every task shows in every diagram of its spec, so pressing a task lights up what it changes:
some box names an item the task's `Touches:` line lists, or a step the task delivers. A *how
it works* box that stands for one item names it like a *what changes* box does; one that
stands for a step several items share names the tasks that deliver it. A task no box shows
is drawn in, or the diagram is missing part of the change.

Everything that moves as the work moves is derived and never written into the diagram: each
item's state, its kind of change (from the `(new)` or `(removed)` mark on its `Touches:`
entry), the criteria with their tests and results, unplanned files, and whether the test
results are stale. They come from the status (§ Status), regenerated each time.

The arrows repeat what the plan says about data flow, and nothing checks that the two agree,
unless the diagram is generated from an architecture model. When a refine changes the plan's
data flow, the *how it works* diagram is redrawn, or regenerated, in the same change.

## Boxes, size and colour

- Each box: a short title, and a subtitle of about eight words. Both are plain words a reader
  understands without having read the spec: no shorthand the spec coined, and no identifier
  (a field, a function, a file name) unless the box is that item. The full description of
  a new or changed box comes from the spec -- the task naming it, the plan's component row --
  and of a decision box from the decision's plain-language paragraph; the viewer shows it on
  hover, but only for a box that names its item, so a box without one carries its meaning in
  its own words. Unchanged boxes are context and get no description unless asked for.
- About twelve boxes in a diagram with arrows. Beyond that, split by question: two readable
  diagrams beat one tangled one. *What changes* has no arrows and shows every item however
  many there are; lay its groups side by side as columns (`flowchart LR`, `direction TB` inside
  each group), or it renders as one thin column.
- Colour only by meaning, with class definitions named `new`, `changed`, `removed`,
  `decision` or `existing`, setting the border only: no fill and no text colour. A fill chosen
  for one background made boxes unreadable on another. The border colours are mid-tones that
  stand out from dark and light backgrounds alike: `new` #2f9e57, `changed` #b8860b, `removed`
  #d0473f and dashed, `decision` #8e5fd0, `existing` #80808a. Shading in a sequence diagram
  uses the same colours at low opacity, so the background shows through.

## Committed form

Diagrams are committed with their spec, in `specs/<feature>/diagrams.md`: one section per
diagram, headed `## <title>`, then `**Asked for**: <the request, in the user's words>`, then
the Mermaid block. The heading keeps the diagram's title unchanged, so a viewer that derives
its identity from the title finds the same diagram again. The file is the record an agent
reopens in the viewer, on another machine or after the viewer's own store is gone; it is not
meant for reading in a Markdown preview, which lays the same source out differently.

## Review

<!-- WS:IF-CONFIGURED diagram-viewer -->
Where the user reviews a diagram is a binding: `ws-binding get diagram-viewer`. With a viewer
bound, draw the diagram there, answer the user's comments on its boxes by revising it, and
write the latest revision back into `diagrams.md` before each approval -- the committed copy
is the record, the viewer's copy is where review happens. Unbound or `none`: write
`diagrams.md` and ask the user to review it in a Markdown preview, keeping each diagram small:
a preview's layout tangles large ones.
<!-- /WS -->

<!-- WS:EXAMPLE flow-viewer -->
With Flow (https://github.com/vempio/flow) bound, the agent draws with its `create_diagram`
and `update_diagram` tools, comments arrive in the session when the user sends them, and the
status for a diagram is the file `.flow/status/<diagram id>.json` in the project.
<!-- /WS -->

## Status

`ws-status.py`, beside this chapter, writes the status a viewer colours a diagram from. Run it
from the project root as `python3 …/ws-status.py specs/<feature> --out <the viewer's status
file>`. It runs no tests: results come from the JUnit files the verification binding's
`Results:` line names.

It also reports where the committed diagrams disagree with the tasks: boxes naming an item no
task lists, listed items no box shows, and, per diagram, tasks no box shows. Fix either the
diagram or the `Touches:` line before asking for approval. Without Python, diagrams stay uncoloured and unchecked; say so.
