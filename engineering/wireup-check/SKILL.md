---
name: wireup-check
description: Verify that recently changed code is actually wired into the runtime. Greps for orphan exports, unregistered routes, undefined-but-defined feature flags, unread DB columns, unimported components, unread env vars. Runs staticcheck/deadcode/unused on changed packages. Use as a hard gate after implementation, before commit. Trigger when user mentions "wireup check", "is this wired up", "find orphan code", "dead code check", or as part of your implementation workflow.
---

# Wire-up Check

Verify that newly written code is actually called from the runtime. This is the single most effective gate against the "tests pass but feature does nothing" failure mode.

## When to run this

- After implementation, before `git commit`
- As a mandatory hard gate in your implementation workflow
- Manually any time you suspect dead code: "did I actually wire this up?"
- Before declaring an issue done

## Quick start

```
/wireup-check                      # check current diff vs origin/main
/wireup-check --base=develop       # check current diff vs origin/develop
/wireup-check --staged             # check only staged changes
```

## What it checks

### 1. Orphan exported symbols (Go)

For every new exported function, type, or method in the diff:
- Grep for non-test call sites across the whole repo
- Zero non-test usages = orphan = dead code unless it's a documented public API

### 2. Unregistered HTTP handlers

For every new HTTP handler function:
- Verify the handler is registered in the router (e.g., `internal/api/routes.go`, `cmd/server/main.go`, or wherever the project registers routes)
- Verify the route path appears in tests OR is reachable via curl

### 3. Unread database columns

For every new column in a migration:
- Grep production code (non-test, non-migration) for SELECT/INSERT/UPDATE referencing the column
- A column with no production read AND no production write is dead schema

### 4. Unchecked feature flags

For every new flag definition:
- Grep for the flag's check site in production code
- A flag with no `if flag.Enabled(...)` branch does nothing

### 5. Unimported frontend components/modules

For every new exported component or module in `frontend/`:
- Grep for `import` statements referencing it
- Zero imports = orphan

### 6. Unread environment variables

For every new env var key in `config.yaml`, k8s manifests, or `.env.example`:
- Grep for `os.Getenv("<KEY>")` or equivalent in Go code
- Verify the struct field that receives it has a non-test read site

### 7. Static analysis sweep

Run language-specific dead-code detectors over changed packages:
- Go: `staticcheck`, `unused`, `deadcode` (if available; skip if not installed)
- TypeScript: `tsc --noUnusedLocals --noUnusedParameters` plus `eslint --rule no-unused-vars`
- Python: `vulture` (if installed)

## Workflow

### Step 1: Identify changed files

```bash
BASE="${BASE:-origin/main}"
CHANGED=$(git diff --name-only "$BASE"...HEAD)
```

If `--staged`, use `git diff --cached --name-only` instead.

If no changes vs base, exit with "no changes to check."

### Step 2: Detect new exported symbols

For Go:
```bash
git diff "$BASE"...HEAD -- '*.go' | \
  grep -E '^\+(func [A-Z]|type [A-Z]|var [A-Z]|const [A-Z])' | \
  grep -v '_test.go'
```

Extract symbol names. For each one, run:
```bash
SYM="<name>"
HITS=$(grep -rn --include='*.go' "$SYM" . | grep -v '_test.go' | grep -v 'func '"$SYM" | wc -l)
```

If `HITS == 0` for an exported symbol that isn't a documented public API, flag as orphan.

### Step 3: Detect HTTP handler registration

For each new handler function (matched by signature like `func.*(w http.ResponseWriter, r *http.Request)` or framework equivalent):
- Grep for the function name in router files
- Flag if not registered

Common router locations to check (adapt to project):
- `internal/api/routes.go`
- `cmd/server/main.go`
- `internal/api/server.go`
- `internal/router/*.go`

### Step 4: Database column checks

For each new column in migrations under `internal/database/migrations/` (or project equivalent):
- Extract column name
- Grep production Go code for the column name in SQL strings
- Flag if no SELECT site OR no INSERT/UPDATE site (need both for the column to be functional)

### Step 5: Feature flag checks

For each new flag definition (search for project flag-registry pattern):
- Grep for the flag name in non-flag-definition code
- Flag if zero check sites

### Step 6: Frontend imports

For each new file under `frontend/src/lib/components/` or `frontend/src/routes/`:
- Get the export name
- `grep -rn "import.*$EXPORT" frontend/src/`
- Flag if zero imports (route files are auto-discovered by SvelteKit, treat them as wired by location)

### Step 7: Env var checks

Compare new keys in `config.yaml`, k8s overlays, `.env.example` against `os.Getenv` and config struct reads in Go code.

### Step 8: Static analysis

```bash
# Go (if tools present)
which staticcheck >/dev/null && staticcheck ./...
which deadcode >/dev/null && deadcode ./...

# TypeScript
[ -f frontend/package.json ] && cd frontend && npx tsc --noEmit

# Python
which vulture >/dev/null && vulture .
```

### Step 9: Report

Produce a structured report:

```
WIRE-UP CHECK REPORT
====================

ORPHAN EXPORTED SYMBOLS (zero non-test callers):
  - func NewFooHandler in internal/api/foo.go:42
    → likely needs registration in internal/api/routes.go

UNREGISTERED ROUTES:
  - Handler `GetFoo` exists but no route registers it

UNREAD DB COLUMNS:
  - migrations/045_add_foo.sql adds `foo.bar`, no production SELECT site

UNCHECKED FEATURE FLAGS:
  - flag `foo_enabled` defined in flags/registry.go:15, no IsEnabled check site

UNIMPORTED FRONTEND COMPONENTS:
  - frontend/src/lib/components/FooBadge.svelte: zero imports

UNREAD ENV VARS:
  - FOO_TIMEOUT in config.yaml has no os.Getenv("FOO_TIMEOUT") in Go code

STATIC ANALYSIS:
  - staticcheck: 2 unused functions in internal/risk/
  - deadcode: 1 dead branch in internal/api/handler.go:88

VERDICT: FAIL (3 blockers, 5 warnings)
```

If anything is in the BLOCKER category (orphan exports, unregistered routes, unread DB columns, unchecked flags), exit non-zero.

## Exit criteria (HARD GATE)

This skill exits 0 ONLY when:
- Zero orphan exported symbols
- Zero unregistered HTTP handlers
- Zero unread DB columns (every new column has both a SELECT and INSERT/UPDATE site)
- Zero unchecked feature flags
- Zero unimported frontend components
- Zero unread env vars
- Static analysis tools (if installed) pass

Otherwise exit non-zero with the structured report above.

## How to use the report

If the gate fails, the agent calling this skill must either:
1. **Wire the code** (the usual fix): add the missing route registration, the missing flag check, the missing import, the missing column reader
2. **Document the deferral**: if the wiring genuinely belongs in a later issue, write a tracker note on the current issue and on the downstream issue cross-referencing the deferral
3. **Justify and override**: if a finding is a true false positive (e.g., the symbol IS the public API), add it to the project's `.wireup-allowlist` file with a one-line reason

NEVER close an issue with un-wired code unless option 2 (documented deferral with downstream issue) is in place.

## Allowlist format

A project may keep `.wireup-allowlist` at repo root:

```
# Format: <pattern>  <reason>
internal/api/openapi.gen.go:.*   generated code
cmd/cli/.*Public API             public CLI surface
internal/plugin/.*Hook           plugin hooks called via reflection
```

Skip flagging anything matching an allowlist entry. The reason field is mandatory.

## Why this skill exists

A 16-issue epic shipped with 100% test pass rate and 0% feature functionality because every issue stopped at "tests green" without checking that anything called the new code. Static analysis catches some of this; the project-specific checks (handler registration, flag wiring, column reads, frontend imports) catch the rest. Together they're an objective shell-verifiable predicate the agent runs against itself before declaring done.
