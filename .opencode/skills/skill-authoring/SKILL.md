---
name: skill-authoring
description: >
  Author or revise an opencode skill under `.opencode/skills/<name>/SKILL.md`.
  Use when the operator asks to write a skill, create a skill, update skill
  rules, or when a skill is not recognized by the runtime. Covers the mandatory
  YAML frontmatter (`name` matching the directory, non-empty `description`),
  the structure template, registration in the `AGENTS.md` skill index, and the
  scaffold/check helper script that enforces `SKL-001` and `REF-001`.
---

# Skill Authoring

A skill is loaded by the opencode runtime only when discovery succeeds:
`.opencode/skills/<name>/SKILL.md` must exist, start with YAML frontmatter
delimited by `---`, and parse as a mapping with string `name` (equal to the
directory name) and string `description`. A single colon-space inside an
unquoted plain scalar makes the YAML invalid and the runtime silently skips the
skill; fold long descriptions with `>` or quote them.

Enforced by `SKL-001` (`scripts/checks/skills.py`) and `REF-001`
(`scripts/checks/references.py`) in the commit gate.

## When to use

Load this skill when creating a new skill, restructuring an existing one, or
debugging why a skill is missing from the runtime's available skills.

Do not load it for ordinary task execution that merely uses an already
committed skill.

## Structure template

```markdown
---
name: <kebab-case-name>
description: >
  <What the skill does, when to load it, trigger phrases, mandatory actions.>
---

# <Title>

<One short paragraph: purpose and the contract the agent follows.>

## When to use

<Triggers and explicit non-goals.>

## Boundary

In scope: <what this skill owns>.
Out of scope: <what belongs to another skill or workflow>.

## Workflow

1. <First concrete step.>
2. <Next step with the evidence required.>

## Helper scripts

<Scripts under `scripts/`, exact command lines, exit codes.>

## Rules

- <Hard constraints, each tied to its SSOT.>

## Verification

<Deterministic check to run before claiming the task is done.>
```

Required layout:

```
.opencode/skills/<name>/
├── SKILL.md        # mandatory; frontmatter + instructions
└── scripts/        # optional helper scripts, referenced from SKILL.md
```

## Helper script

Run from the repository root:

```bash
# Create a correctly structured skill and register it in the AGENTS.md index.
.venv/bin/python .opencode/skills/skill-authoring/scripts/skill_tool.py new <name> \
  --description "<what it does and when to load it>"

# Validate SKL-001 and the AGENTS.md index (all skills, or named ones).
.venv/bin/python .opencode/skills/skill-authoring/scripts/skill_tool.py check
.venv/bin/python .opencode/skills/skill-authoring/scripts/skill_tool.py check <name>
```

`new` refuses an existing skill or non-kebab-case name, writes the template,
and appends an index entry to `AGENTS.md`. `check` exits 0 when every skill
passes `SKL-001` and the `REF-001` skill-index check, 1 on findings, 2 on usage
errors.

## Rules

- The frontmatter `name` must be kebab-case and equal the directory name.
- Use `description: >` for multi-word descriptions; never leave `: ` inside an
  unquoted plain scalar.
- Keep `description` explicit about when to load and when not to.
- Every skill directory must be listed in the `AGENTS.md` skill index.
- Cite only existing repository paths; verify with `skill_tool.py check`.
