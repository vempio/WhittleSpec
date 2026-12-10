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
  stays a matter of review.

## The check

<!-- WS:IF-CONFIGURED architecture-model -->
Whether the project keeps a model, and where, is a binding: `ws-binding get architecture-model`,
with `Model:`, `Code:` and `Command:` lines beneath it (`ws._meta/binding-setup.md`). With a model
bound, `ws-arch.py check`, beside this chapter, run from the project root, validates the model
with its tool, reads every Python file under the code folders that git tracks or would track, and
names three kinds of difference: an import between two components the model doesn't connect,
with the importing file and line; an `imports` relation nothing imports any more; a code file no
component covers. An import counts when it resolves to a code file, wherever it sits in the file;
importing a module never counts as importing its parent package.

Its exit code says what it found: 0 the model and the code agree, 1 they differ, 2 the model
itself is invalid and nothing was compared, 3 the model was not checked (no binding, or the tool
unavailable). "Not checked" is never reported as agreement. Unbound or `none`: no model is kept.
<!-- /WS -->
