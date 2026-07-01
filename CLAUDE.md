# CLAUDE.md

Conventions for this repo. Read this before adding, moving, or editing a skill.

## What this repo is

A small, curated collection of Claude Code skills I wrote and use, kept
general-purpose so anyone can drop one into their own setup. Skills that are
adaptations of someone else's work, or that are coupled to private/proprietary
systems, do not belong here.

## Layout

Skills are grouped into three bucket folders:

- `engineering/` — skills for code work
- `productivity/` — general (non-code) workflow tools
- `personal/` — skills tied to personal/individual use rather than a team

Each skill is a folder containing a `SKILL.md` plus any bundled resources it
needs (scripts, reference docs, templates) alongside it. The folder name matches
the skill's `name:` in `SKILL.md`.

No other buckets exist yet. Add `misc/`, `in-progress/`, or `deprecated/` only
when something actually needs one (don't create empty structure).

## Invocation type

Each skill is either **user-invoked** or **model-invocable**, read from its
`SKILL.md` frontmatter:

- `disable-model-invocation: true` → **user-invoked** (only a human triggers it)
- otherwise → **model-invocable** (the model may trigger it, and a human can too)

## Self-containment rule (hard requirement)

A published skill must stand on its own for a stranger with a vanilla Claude Code
setup. It must NOT reference:

- private/unpublished skills by name (e.g. a `/build` or `/dispatch` pipeline
  that isn't in this repo) — reference only skills that live here;
- machine paths specific to one person's setup (e.g. `~/knowledge-base`,
  `/home/<user>/...`). Standard Claude Code paths that exist for everyone
  (`~/.claude/projects`, `~/.claude/skills`) are fine;
- proprietary product, system, or internal-repo names.

To check quickly:

```sh
grep -rniE 'beads|polaris|revelara|relynce|gastown|knowledge-base|/home/' \
  engineering productivity personal
```

That grep should return nothing.

## Adding or changing a skill

1. Put the skill folder in the right bucket; ensure it has a `SKILL.md`.
2. Satisfy the self-containment rule (run the grep above).
3. Add it to the top-level `README.md` and to that bucket's `README.md`, linking
   the skill name to its `SKILL.md`.
4. When you rename or remove a skill, update both READMEs so they never point at
   something that isn't there.

## Deliberately out of scope

No plugin manifest (`.claude-plugin/plugin.json`), no generated docs site, no
install script. This is a curated reference repo, not a packaged product. Those
can be added later if the collection grows enough to warrant them.
