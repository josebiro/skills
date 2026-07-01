# Recall Command Reference

All commands: `python3 ~/.claude/skills/recall/recall.py <command> [options]`

All commands accept `--json` for machine-readable output and `--quiet` to suppress progress.

## Tiered Retrieval Strategy

Use the cheapest tier that answers the question. Most queries resolve at Tier 1.

| Tier | Cost | Command | Returns |
|------|------|---------|---------|
| 1 | ~50 tokens | `files --limit 10` or `sessions --limit 5` | Recently touched files, session summaries |
| 2 | ~200 tokens | `search "term" --days 7` or `lookup --tool X --match "Y"` | FTS matches, cached tool results |
| 3 | ~500 tokens | `show <session-id>` | Full session conversation |

## Commands

### index

Build or incrementally update the session index.

```bash
recall index [--project P] [--quiet]
```

Fast for incremental updates (skips already-indexed sessions). Run before searching if the index seems stale.

### reindex

Force full re-index. Required after schema upgrades (e.g., adding tool_calls table).

```bash
recall reindex [--project P] [--quiet]
```

### search

Full-text search across all indexed session messages. Uses FTS5 with porter stemming ("deploying" matches "deploy").

```bash
recall search "query" [--project P] [--days N] [--limit L] [--json]
```

- `--days N`: Limit to last N days (default: all)
- `--limit L`: Max results (default: 10)
- Returns: session ID, project, branch, timestamp, snippet with highlights (`>>>match<<<`)

### lookup

Look up past tool call results by tool name and/or input parameters. Use this to avoid re-running expensive tool calls.

```bash
recall lookup [--tool TOOL] [--match TEXT] [--days N] [--limit L] [--full] [--json]
```

- `--tool TOOL`: Filter by tool name (e.g., Read, Grep, Glob, WebSearch, WebFetch)
- `--match TEXT`: Match against input parameters (substring match on JSON)
- `--days N`: Limit to last N days (default: 14)
- `--limit L`: Max results (default: 5)
- `--full`: Show full result text (default: truncated to 500 chars)
- Returns: tool name, input params, result text, timestamp, age, session/project

**Best candidates for lookup:**
- `Read` of config files, architecture docs, or stable code
- `Grep` / `Glob` patterns in areas that haven't changed
- `WebSearch` / `WebFetch` for reference material
- Any tool call where re-running costs >100 tokens and staleness is unlikely

**Skip lookup for:**
- `Write`, `Edit`, `Bash` (side-effect tools, no meaningful cached result)
- Files known to have changed since the cached result
- Trivial reads (small configs, single-line lookups)

### tools

Summarize tool usage across sessions. Useful for understanding what exploration has been done.

```bash
recall tools [--days N] [--project P] [--json]
```

Returns: tool name, call count, number of sessions, last used timestamp.

### files

Show recently touched files across sessions.

```bash
recall files [--days N] [--project P] [--limit L] [--json]
```

- `--days N`: Last N days (default: 7)
- `--limit L`: Max files (default: 30)

### sessions

List recent sessions (excludes subagent sessions by default).

```bash
recall sessions [--project P] [--days N] [--branch B] [--limit L] [--json]
```

- `--days N`: Last N days (default: 30)
- `--limit L`: Max sessions (default: 20)

### show

Show full details of a specific session. Session IDs support prefix matching (first 8 chars).

```bash
recall show SESSION_ID [--full] [--json]
```

- `--full`: Show complete message content and files touched (default: truncated to 500 chars)

### stats

Index health and statistics.

```bash
recall stats [--json]
```

Returns: session count, message count, project count, files tracked, token totals, DB size, last indexed time, per-project breakdown.

## Schema

The recall database (`~/.claude/skills/recall/recall.db`) uses SQLite with WAL mode. Key tables:

| Table | Purpose |
|-------|---------|
| `sessions` | Session metadata (project, branch, timestamps, token counts) |
| `messages` | User and assistant message content |
| `messages_fts` | FTS5 virtual table for full-text search |
| `files_touched` | Files accessed per session (Read, Write, Edit, Glob, Grep) |
| `tool_calls` | Tool inputs and results paired (schema v2) |
| `indexed_files` | Tracking which JSONL files have been indexed |

## Notes

- FTS5 uses porter stemming: "deploying" matches "deploy", "configured" matches "configuration"
- Session IDs can be shortened to first 8 characters (prefix match)
- Subagent sessions are indexed but hidden from `sessions` list; they appear in search results
- Tool results are truncated to 10,000 characters in the database
- The index is read-only against Claude Code's JSONL session files (never modifies them)
