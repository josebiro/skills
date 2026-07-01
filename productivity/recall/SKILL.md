---
name: recall
description: Search past Claude Code sessions for context, decisions, and cached tool results. Use PROACTIVELY before exploring code areas that were likely worked on before, when starting tasks in familiar codebases, when the user references past work, and to avoid redundant tool calls by looking up past Read/Grep/Glob/WebSearch results. Also use when asked "what did I do", "have I worked on X", or "check history".
---

# Session Recall

Search past sessions to reuse context, avoid duplicate work, and retrieve prior decisions.

## When to Use

Invoke recall **proactively** when:

- **Starting a task** in code that was likely worked on before - check past approaches and decisions
- **About to search or explore** an area previously searched - look up past results first
- **User references past work** - "what did I do", "have I done this before", "what was that approach"
- **Encountering a familiar pattern** - check if it was already discussed or solved
- **Before re-reading large files** or running expensive searches done in a recent session

## When NOT to Use

Skip recall when:

- The task is clearly new (greenfield feature, new repo, first time in this area)
- The user gave complete, unambiguous instructions - no context gap to fill
- You are mid-implementation and the current session has all needed context
- The operation is trivial (single small edit, quick one-off grep)

## Quick Commands

```bash
# Search past sessions by topic
python3 ~/.claude/skills/recall/recall.py search "circuit breaker" --limit 5 --json

# Look up cached tool results (avoids re-running the same tool)
python3 ~/.claude/skills/recall/recall.py lookup --tool Read --match "/path/to/file" --json
python3 ~/.claude/skills/recall/recall.py lookup --tool Grep --match "pattern" --days 7 --json

# Recent sessions and files
python3 ~/.claude/skills/recall/recall.py sessions --days 7 --json
python3 ~/.claude/skills/recall/recall.py files --days 7 --json

# Tool usage summary (what tools were called, how often)
python3 ~/.claude/skills/recall/recall.py tools --days 7 --json

# Full session details
python3 ~/.claude/skills/recall/recall.py show SESSION_ID --json
```

## Workflows

### Cache-first: avoid redundant tool calls

1. Before an expensive Read, Grep, Glob, or WebSearch, run:
   `recall lookup --tool <ToolName> --match "<key input>" --days 7 --json`
2. If a recent result exists and the target hasn't changed significantly, use the cached context
3. If the result is old (>7 days) or the codebase has changed, re-run the tool
4. **Do not cache-check** for: Write, Edit, Bash (side effects), or trivial reads

### Starting a task in a familiar area

1. `recall search "<area or topic>" --limit 3 --json`
2. Review snippets for relevant decisions, approaches, or gotchas
3. If a session looks relevant, `recall show <id> --json` for full context
4. Proceed informed by past work

### Rebuilding the index

Run if results seem stale or empty: `python3 ~/.claude/skills/recall/recall.py index --quiet`

After a schema upgrade (new tool_calls table), run: `python3 ~/.claude/skills/recall/recall.py reindex --quiet`

See [REFERENCE.md](REFERENCE.md) for full command documentation and all flags.
