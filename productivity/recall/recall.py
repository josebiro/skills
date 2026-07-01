#!/usr/bin/env python3
"""Session recall for Claude Code conversations.

Indexes past Claude Code JSONL session files into SQLite with FTS5
for fast full-text search and retrieval. Zero external dependencies.

Usage:
    recall index [--project P] [--quiet]
    recall search QUERY [--project P] [--days N] [--limit L]
    recall files [--days N] [--project P] [--limit L]
    recall sessions [--project P] [--days N] [--branch B] [--limit L]
    recall show SESSION_ID [--full]
    recall stats
    recall reindex [--project P]
"""

import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

DEFAULT_DB_PATH = Path.home() / ".claude" / "skills" /"recall" / "recall.db"
CLAUDE_PROJECTS_DIR = Path.home() / ".claude" / "projects"
SCHEMA_VERSION = 2

# Record types we care about
INTERESTING_TYPES = {"user", "assistant"}

# Tool names that touch files
FILE_TOOLS = {"Read", "Write", "Edit", "Glob", "Grep"}

# Fields in tool_use inputs that contain file paths
FILE_PATH_FIELDS = {"file_path", "path", "file", "notebook_path"}


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------

SCHEMA_DDL = """
CREATE TABLE IF NOT EXISTS indexed_files (
    file_path   TEXT PRIMARY KEY,
    mtime       REAL NOT NULL,
    size        INTEGER NOT NULL,
    indexed_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    id                TEXT PRIMARY KEY,
    project_dir       TEXT NOT NULL,
    project_path      TEXT,
    project_name      TEXT,
    branch            TEXT,
    cwd               TEXT,
    start_time        TEXT NOT NULL,
    end_time          TEXT,
    message_count     INTEGER DEFAULT 0,
    user_messages     INTEGER DEFAULT 0,
    assistant_messages INTEGER DEFAULT 0,
    tool_use_count    INTEGER DEFAULT 0,
    tokens_in         INTEGER DEFAULT 0,
    tokens_out        INTEGER DEFAULT 0,
    model             TEXT,
    summary           TEXT,
    is_subagent       INTEGER DEFAULT 0,
    parent_session    TEXT
);

CREATE INDEX IF NOT EXISTS idx_sessions_project ON sessions(project_name);
CREATE INDEX IF NOT EXISTS idx_sessions_start ON sessions(start_time);
CREATE INDEX IF NOT EXISTS idx_sessions_branch ON sessions(branch);

CREATE TABLE IF NOT EXISTS messages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  TEXT NOT NULL,
    role        TEXT NOT NULL,
    content     TEXT NOT NULL,
    timestamp   TEXT,
    tool_names  TEXT,
    tokens_in   INTEGER DEFAULT 0,
    tokens_out  INTEGER DEFAULT 0,
    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id);

CREATE TABLE IF NOT EXISTS files_touched (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  TEXT NOT NULL,
    file_path   TEXT NOT NULL,
    tool_name   TEXT NOT NULL,
    timestamp   TEXT,
    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_files_session ON files_touched(session_id);
CREATE INDEX IF NOT EXISTS idx_files_path ON files_touched(file_path);

CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    content,
    content=messages,
    content_rowid=id,
    tokenize='porter unicode61'
);

CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
    INSERT INTO messages_fts(rowid, content) VALUES (new.id, new.content);
END;

CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, content)
        VALUES('delete', old.id, old.content);
END;

CREATE TABLE IF NOT EXISTS schema_version (
    version     INTEGER PRIMARY KEY,
    applied_at  TEXT NOT NULL
);
"""

SCHEMA_V2_DDL = """
CREATE TABLE IF NOT EXISTS tool_calls (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  TEXT NOT NULL,
    tool_name   TEXT NOT NULL,
    tool_use_id TEXT,
    input_json  TEXT NOT NULL,
    input_hash  TEXT NOT NULL,
    result_text TEXT,
    timestamp   TEXT,
    FOREIGN KEY (session_id) REFERENCES sessions(id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_tool_calls_hash ON tool_calls(input_hash);
CREATE INDEX IF NOT EXISTS idx_tool_calls_name ON tool_calls(tool_name);
CREATE INDEX IF NOT EXISTS idx_tool_calls_session ON tool_calls(session_id);
"""


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------

def get_db(db_path: str = None) -> sqlite3.Connection:
    """Open database, create schema if needed, return connection."""
    path = db_path or str(DEFAULT_DB_PATH)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA busy_timeout=5000")
    ensure_schema(conn)
    return conn


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Create tables if they don't exist."""
    cur = conn.cursor()
    # Check if schema_version table exists
    cur.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_version'"
    )
    if cur.fetchone() is None:
        conn.executescript(SCHEMA_DDL)
        conn.executescript(SCHEMA_V2_DDL)
        conn.execute(
            "INSERT OR IGNORE INTO schema_version VALUES (?, datetime('now'))",
            (SCHEMA_VERSION,),
        )
        conn.commit()
    else:
        # Schema already exists, check version
        cur.execute("SELECT MAX(version) FROM schema_version")
        row = cur.fetchone()
        current = row[0] if row else 0
        if current < 2:
            conn.executescript(SCHEMA_V2_DDL)
            conn.execute(
                "INSERT OR IGNORE INTO schema_version VALUES (2, datetime('now'))",
            )
            conn.commit()


# ---------------------------------------------------------------------------
# JSONL discovery
# ---------------------------------------------------------------------------

def discover_sessions(base_dir: str = None, project_filter: str = None) -> list:
    """Walk Claude Code projects directory for JSONL session files."""
    base = Path(base_dir) if base_dir else CLAUDE_PROJECTS_DIR
    if not base.exists():
        return []

    results = []
    for project_dir in sorted(base.iterdir()):
        if not project_dir.is_dir():
            continue

        project_name_raw = project_dir.name
        if project_filter and project_filter.lower() not in project_name_raw.lower():
            continue

        # Top-level session files
        for jsonl_file in project_dir.glob("*.jsonl"):
            session_id = jsonl_file.stem
            stat = jsonl_file.stat()
            results.append({
                "file_path": str(jsonl_file),
                "session_id": session_id,
                "project_dir": project_name_raw,
                "is_subagent": False,
                "parent_session": None,
                "mtime": stat.st_mtime,
                "size": stat.st_size,
            })

        # Subagent session files
        for subagent_file in project_dir.glob("*/subagents/*.jsonl"):
            agent_id = subagent_file.stem
            parent_dir = subagent_file.parent.parent.name  # UUID directory
            stat = subagent_file.stat()
            results.append({
                "file_path": str(subagent_file),
                "session_id": agent_id,
                "project_dir": project_name_raw,
                "is_subagent": True,
                "parent_session": parent_dir,
                "mtime": stat.st_mtime,
                "size": stat.st_size,
            })

    return results


def needs_indexing(conn: sqlite3.Connection, file_path: str,
                   mtime: float, size: int) -> bool:
    """Check if a file needs (re-)indexing based on mtime and size."""
    cur = conn.execute(
        "SELECT mtime, size FROM indexed_files WHERE file_path = ?",
        (file_path,),
    )
    row = cur.fetchone()
    if row is None:
        return True
    return row["mtime"] != mtime or row["size"] != size


# ---------------------------------------------------------------------------
# JSONL parsing
# ---------------------------------------------------------------------------

def extract_project_name(project_dir: str, cwd: str = None) -> str:
    """Derive human-readable project name from directory or cwd."""
    if cwd:
        parts = cwd.rstrip("/").split("/")
        if parts:
            return parts[-1]

    # Decode the encoded project directory name
    # Format: -home-user-path-to-project -> project
    decoded = project_dir.replace("-", "/")
    parts = decoded.rstrip("/").split("/")
    # Filter out empty parts and common prefixes
    meaningful = [p for p in parts if p and p not in ("home", "")]
    if meaningful:
        return meaningful[-1]
    return project_dir


def extract_file_paths_from_tool(tool_name: str, tool_input: dict) -> list:
    """Extract file paths from a tool_use input dict."""
    paths = []
    if not isinstance(tool_input, dict):
        return paths

    for field in FILE_PATH_FIELDS:
        val = tool_input.get(field)
        if val and isinstance(val, str):
            paths.append(val)

    # For Glob, also check pattern
    if tool_name == "Glob":
        pattern = tool_input.get("pattern")
        if pattern and isinstance(pattern, str):
            paths.append(pattern)

    # For Grep, check path field
    if tool_name == "Grep":
        path = tool_input.get("path")
        if path and isinstance(path, str):
            paths.append(path)

    return paths


def extract_user_text(message: dict) -> str:
    """Extract searchable text from a user message."""
    content = message.get("content", "")

    if isinstance(content, str):
        # Skip command-message wrappers, extract actual text
        text = content
        # Remove XML-like tags that are system artifacts
        text = re.sub(r"<command-message>.*?</command-message>", "", text, flags=re.DOTALL)
        text = re.sub(r"<command-name>.*?</command-name>", "", text, flags=re.DOTALL)
        text = re.sub(r"<command-args>", "", text)
        text = re.sub(r"</command-args>", "", text)
        text = re.sub(r"<system-reminder>.*?</system-reminder>", "", text, flags=re.DOTALL)
        text = re.sub(r"<ide_selection>.*?</ide_selection>", "", text, flags=re.DOTALL)
        text = re.sub(r"<ide_opened_file>.*?</ide_opened_file>", "", text, flags=re.DOTALL)
        return text.strip()

    if isinstance(content, list):
        parts = []
        for item in content:
            if isinstance(item, dict):
                if item.get("type") == "text":
                    text = item.get("text", "")
                    # Same cleanup
                    text = re.sub(r"<system-reminder>.*?</system-reminder>", "", text, flags=re.DOTALL)
                    text = re.sub(r"<ide_selection>.*?</ide_selection>", "", text, flags=re.DOTALL)
                    text = re.sub(r"<ide_opened_file>.*?</ide_opened_file>", "", text, flags=re.DOTALL)
                    if text.strip():
                        parts.append(text.strip())
                # Skip tool_result blocks - they're tool output, not user queries
        return "\n".join(parts)

    return ""


def extract_assistant_content(message: dict) -> tuple:
    """Extract text, tool names, and file paths from assistant message.

    Returns (text, tool_names_list, file_paths_list)
    """
    content = message.get("content", [])
    if not isinstance(content, list):
        return str(content), [], []

    text_parts = []
    tool_names = []
    file_paths = []

    for item in content:
        if not isinstance(item, dict):
            continue

        item_type = item.get("type", "")

        if item_type == "text":
            text = item.get("text", "")
            if text.strip():
                text_parts.append(text.strip())

        elif item_type == "tool_use":
            name = item.get("name", "")
            if name:
                tool_names.append(name)
            inp = item.get("input", {})
            paths = extract_file_paths_from_tool(name, inp)
            file_paths.extend([(name, p) for p in paths])

        # Skip 'thinking' blocks - large, internal reasoning

    return "\n".join(text_parts), tool_names, file_paths


def hash_tool_input(tool_name: str, tool_input: dict) -> str:
    """Create a short hash for tool name + input for dedup lookup."""
    canonical = json.dumps({"tool": tool_name, "input": tool_input}, sort_keys=True)
    return hashlib.sha256(canonical.encode()).hexdigest()[:16]


def extract_tool_uses(message: dict) -> list:
    """Extract tool_use blocks from assistant message content.

    Returns list of dicts with id, name, input keys.
    """
    content = message.get("content", [])
    if not isinstance(content, list):
        return []

    uses = []
    for item in content:
        if isinstance(item, dict) and item.get("type") == "tool_use":
            uses.append({
                "id": item.get("id"),
                "name": item.get("name", ""),
                "input": item.get("input", {}),
            })
    return uses


def extract_tool_results(message: dict) -> dict:
    """Extract tool_result blocks from user message content.

    Returns dict mapping tool_use_id to result text (truncated to 10K chars).
    """
    content = message.get("content", "")
    results = {}

    if not isinstance(content, list):
        return results

    for item in content:
        if not isinstance(item, dict):
            continue
        if item.get("type") != "tool_result":
            continue

        use_id = item.get("tool_use_id")
        if not use_id:
            continue

        result_content = item.get("content", "")
        if isinstance(result_content, str):
            result_text = result_content
        elif isinstance(result_content, list):
            parts = []
            for block in result_content:
                if isinstance(block, dict) and block.get("type") == "text":
                    parts.append(block.get("text", ""))
            result_text = "\n".join(parts)
        else:
            result_text = str(result_content)

        results[use_id] = result_text[:10000]

    return results


def parse_session(file_path: str) -> dict:
    """Parse a JSONL session file and extract indexable content."""
    result = {
        "session_id": None,
        "project_dir": "",
        "cwd": "",
        "branch": "",
        "start_time": None,
        "end_time": None,
        "model": None,
        "tokens_in": 0,
        "tokens_out": 0,
        "messages": [],
        "files_touched": [],
        "tool_calls": [],
        "summary": None,
        "user_count": 0,
        "assistant_count": 0,
        "tool_use_count": 0,
    }

    timestamps = []
    pending_tools = {}  # tool_use_id -> {name, input, timestamp}

    try:
        with open(file_path, "r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    record = json.loads(line)
                except (json.JSONDecodeError, ValueError):
                    continue

                record_type = record.get("type", "")
                ts = record.get("timestamp")
                if ts:
                    timestamps.append(ts)

                # Extract session metadata from any record
                if not result["session_id"]:
                    result["session_id"] = record.get("sessionId")
                if not result["cwd"]:
                    result["cwd"] = record.get("cwd", "")
                if not result["branch"]:
                    result["branch"] = record.get("gitBranch", "")

                if record_type == "user":
                    msg = record.get("message", {})
                    if not isinstance(msg, dict):
                        continue
                    if msg.get("role") != "user":
                        continue

                    # Match tool_results with pending tool_uses
                    tool_results = extract_tool_results(msg)
                    for use_id, result_text in tool_results.items():
                        if use_id in pending_tools:
                            pt = pending_tools.pop(use_id)
                            result["tool_calls"].append({
                                "tool_name": pt["name"],
                                "tool_use_id": use_id,
                                "input": pt["input"],
                                "input_hash": hash_tool_input(
                                    pt["name"], pt["input"]
                                ),
                                "result_text": result_text,
                                "timestamp": pt["timestamp"],
                            })

                    text = extract_user_text(msg)
                    if not text:
                        continue

                    result["user_count"] += 1
                    result["messages"].append({
                        "role": "user",
                        "content": text,
                        "timestamp": ts,
                        "tool_names": None,
                        "tokens_in": 0,
                        "tokens_out": 0,
                    })

                    # First meaningful user message becomes the summary
                    if result["summary"] is None and len(text) > 5:
                        result["summary"] = text[:300]

                elif record_type == "assistant":
                    msg = record.get("message", {})
                    if not isinstance(msg, dict):
                        continue

                    # Extract model
                    model = msg.get("model")
                    if model and not result["model"]:
                        result["model"] = model

                    # Extract token usage
                    usage = msg.get("usage", {})
                    if isinstance(usage, dict):
                        tin = usage.get("input_tokens", 0) or 0
                        tout = usage.get("output_tokens", 0) or 0
                        result["tokens_in"] += tin
                        result["tokens_out"] += tout
                    else:
                        tin = tout = 0

                    text, tool_names, file_paths = extract_assistant_content(msg)

                    # Collect tool_uses for pairing with results
                    tool_uses = extract_tool_uses(msg)
                    for tu in tool_uses:
                        if tu["id"]:
                            pending_tools[tu["id"]] = {
                                "name": tu["name"],
                                "input": tu["input"],
                                "timestamp": ts,
                            }

                    result["assistant_count"] += 1
                    result["tool_use_count"] += len(tool_names)

                    if text:
                        result["messages"].append({
                            "role": "assistant",
                            "content": text,
                            "timestamp": ts,
                            "tool_names": ",".join(tool_names) if tool_names else None,
                            "tokens_in": tin,
                            "tokens_out": tout,
                        })

                    for tool_name, path in file_paths:
                        if path and tool_name in FILE_TOOLS:
                            result["files_touched"].append({
                                "file_path": path,
                                "tool_name": tool_name,
                                "timestamp": ts,
                            })

    except (OSError, IOError) as e:
        print(f"  Warning: could not read {file_path}: {e}", file=sys.stderr)
        return result

    if timestamps:
        timestamps.sort()
        result["start_time"] = timestamps[0]
        result["end_time"] = timestamps[-1]
    else:
        # No timestamps found - use epoch as placeholder
        result["start_time"] = "1970-01-01T00:00:00Z"

    return result


# ---------------------------------------------------------------------------
# Indexing
# ---------------------------------------------------------------------------

def index_session(conn: sqlite3.Connection, session_data: dict,
                  file_info: dict) -> None:
    """Insert parsed session data into the database."""
    sid = session_data["session_id"] or file_info["session_id"]
    project_dir = file_info["project_dir"]
    cwd = session_data["cwd"]
    project_name = extract_project_name(project_dir, cwd)

    # Delete existing data for this session (handles re-indexing)
    conn.execute("DELETE FROM files_touched WHERE session_id = ?", (sid,))
    conn.execute("DELETE FROM messages WHERE session_id = ?", (sid,))
    conn.execute("DELETE FROM sessions WHERE id = ?", (sid,))

    # Insert session
    conn.execute(
        """INSERT INTO sessions
           (id, project_dir, project_path, project_name, branch, cwd,
            start_time, end_time, message_count, user_messages,
            assistant_messages, tool_use_count, tokens_in, tokens_out,
            model, summary, is_subagent, parent_session)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (
            sid, project_dir, cwd, project_name,
            session_data["branch"], cwd,
            session_data["start_time"], session_data["end_time"],
            session_data["user_count"] + session_data["assistant_count"],
            session_data["user_count"], session_data["assistant_count"],
            session_data["tool_use_count"],
            session_data["tokens_in"], session_data["tokens_out"],
            session_data["model"], session_data["summary"],
            1 if file_info["is_subagent"] else 0,
            file_info["parent_session"],
        ),
    )

    # Insert messages
    for msg in session_data["messages"]:
        conn.execute(
            """INSERT INTO messages
               (session_id, role, content, timestamp, tool_names,
                tokens_in, tokens_out)
               VALUES (?,?,?,?,?,?,?)""",
            (
                sid, msg["role"], msg["content"], msg["timestamp"],
                msg["tool_names"], msg["tokens_in"], msg["tokens_out"],
            ),
        )

    # Insert files touched
    seen_files = set()
    for ft in session_data["files_touched"]:
        key = (ft["file_path"], ft["tool_name"])
        if key not in seen_files:
            seen_files.add(key)
            conn.execute(
                """INSERT INTO files_touched
                   (session_id, file_path, tool_name, timestamp)
                   VALUES (?,?,?,?)""",
                (sid, ft["file_path"], ft["tool_name"], ft["timestamp"]),
            )

    # Insert tool calls (schema v2)
    conn.execute("DELETE FROM tool_calls WHERE session_id = ?", (sid,))
    for tc in session_data.get("tool_calls", []):
        conn.execute(
            """INSERT INTO tool_calls
               (session_id, tool_name, tool_use_id, input_json, input_hash,
                result_text, timestamp)
               VALUES (?,?,?,?,?,?,?)""",
            (
                sid, tc["tool_name"], tc["tool_use_id"],
                json.dumps(tc["input"], sort_keys=True),
                tc["input_hash"], tc["result_text"], tc["timestamp"],
            ),
        )

    # Update indexed_files tracker
    conn.execute(
        """INSERT OR REPLACE INTO indexed_files
           (file_path, mtime, size, indexed_at)
           VALUES (?,?,?,datetime('now'))""",
        (file_info["file_path"], file_info["mtime"], file_info["size"]),
    )


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

def format_duration(start: str, end: str) -> str:
    """Human-readable duration between two ISO timestamps."""
    if not start or not end:
        return "unknown"
    try:
        t1 = datetime.fromisoformat(start.replace("Z", "+00:00"))
        t2 = datetime.fromisoformat(end.replace("Z", "+00:00"))
        delta = t2 - t1
        minutes = int(delta.total_seconds() / 60)
        if minutes < 1:
            return "<1min"
        if minutes < 60:
            return f"{minutes}min"
        hours = minutes // 60
        mins = minutes % 60
        if mins == 0:
            return f"{hours}h"
        return f"{hours}h {mins}min"
    except (ValueError, TypeError):
        return "unknown"


def format_timestamp(iso_ts: str) -> str:
    """Format ISO timestamp for display."""
    if not iso_ts:
        return "unknown"
    try:
        dt = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
        local = dt.astimezone()
        return local.strftime("%Y-%m-%d %H:%M")
    except (ValueError, TypeError):
        return iso_ts[:16] if len(iso_ts) >= 16 else iso_ts


def short_id(session_id: str) -> str:
    """Truncate session ID for display."""
    return session_id[:8] if session_id else "unknown"


def days_ago_filter(days: int) -> str:
    """Return ISO timestamp for N days ago."""
    dt = datetime.now(timezone.utc) - timedelta(days=days)
    return dt.isoformat()


def output_json(data) -> None:
    """Print data as formatted JSON."""
    print(json.dumps(data, indent=2, default=str))


# ---------------------------------------------------------------------------
# CLI commands
# ---------------------------------------------------------------------------

def cmd_index(args) -> None:
    """Build or update the session index."""
    conn = get_db(args.db)
    quiet = args.quiet

    files = discover_sessions(project_filter=args.project)
    if not files:
        if not quiet:
            print("No session files found.")
        return

    new_count = 0
    updated_count = 0
    skipped_count = 0
    errors = 0

    for file_info in files:
        if needs_indexing(conn, file_info["file_path"],
                         file_info["mtime"], file_info["size"]):
            # Check if this is a re-index
            cur = conn.execute(
                "SELECT 1 FROM indexed_files WHERE file_path = ?",
                (file_info["file_path"],),
            )
            is_update = cur.fetchone() is not None

            if not quiet:
                action = "updating" if is_update else "indexing"
                print(f"  {action} {short_id(file_info['session_id'])} "
                      f"({file_info['size'] // 1024}KB)")

            try:
                session_data = parse_session(file_info["file_path"])
                index_session(conn, session_data, file_info)
                conn.commit()

                if is_update:
                    updated_count += 1
                else:
                    new_count += 1
            except Exception as e:
                errors += 1
                if not quiet:
                    print(f"  error: {e}", file=sys.stderr)
                conn.rollback()
        else:
            skipped_count += 1

    if not quiet:
        parts = []
        if new_count:
            parts.append(f"{new_count} new")
        if updated_count:
            parts.append(f"{updated_count} updated")
        if skipped_count:
            parts.append(f"{skipped_count} unchanged")
        if errors:
            parts.append(f"{errors} errors")
        print(f"Index: {', '.join(parts)}")

    conn.close()


def cmd_search(args) -> None:
    """Full-text search across sessions."""
    conn = get_db(args.db)

    # Build the query
    params = []
    where_clauses = ["messages_fts MATCH ?"]
    params.append(args.query)

    if args.project:
        where_clauses.append("s.project_name = ?")
        params.append(args.project)

    if args.days:
        where_clauses.append("s.start_time >= ?")
        params.append(days_ago_filter(args.days))

    where = " AND ".join(where_clauses)
    limit = args.limit or 10
    params.append(limit)

    sql = f"""
        SELECT m.id, m.session_id, m.role, m.timestamp,
               snippet(messages_fts, 0, '>>>', '<<<', '...', 30) as snippet,
               s.project_name, s.branch, s.start_time, s.end_time,
               s.tool_use_count, s.summary
        FROM messages_fts
        JOIN messages m ON messages_fts.rowid = m.id
        JOIN sessions s ON m.session_id = s.id
        WHERE {where}
        ORDER BY rank
        LIMIT ?
    """

    try:
        rows = conn.execute(sql, params).fetchall()
    except sqlite3.OperationalError as e:
        if "no such table" in str(e):
            print("Index is empty. Run 'recall index' first.", file=sys.stderr)
        else:
            print(f"Search error: {e}", file=sys.stderr)
        conn.close()
        sys.exit(1)

    if args.json:
        results = []
        for row in rows:
            results.append({
                "session_id": row["session_id"],
                "project": row["project_name"],
                "branch": row["branch"],
                "role": row["role"],
                "timestamp": row["timestamp"],
                "snippet": row["snippet"],
                "session_start": row["start_time"],
                "session_duration": format_duration(row["start_time"], row["end_time"]),
                "tools_used": row["tool_use_count"],
            })
        output_json(results)
    else:
        if not rows:
            print(f"No results for '{args.query}'")
        else:
            for i, row in enumerate(rows, 1):
                duration = format_duration(row["start_time"], row["end_time"])
                print(f"\n[{i}] {row['project_name']}/{row['branch'] or '?'}"
                      f"  {format_timestamp(row['timestamp'])}")
                print(f"    Session: {short_id(row['session_id'])}"
                      f" ({duration}, {row['tool_use_count']} tools)")
                # Clean up snippet for display
                snippet = row["snippet"].replace("\n", " ")
                if len(snippet) > 200:
                    snippet = snippet[:200] + "..."
                print(f"    {snippet}")

    conn.close()


def cmd_files(args) -> None:
    """Show recently touched files."""
    conn = get_db(args.db)

    params = []
    where_clauses = ["1=1"]

    if args.project:
        where_clauses.append("s.project_name = ?")
        params.append(args.project)

    days = args.days or 7
    where_clauses.append("ft.timestamp >= ?")
    params.append(days_ago_filter(days))

    where = " AND ".join(where_clauses)
    limit = args.limit or 30
    params.append(limit)

    sql = f"""
        SELECT ft.file_path,
               GROUP_CONCAT(DISTINCT ft.tool_name) as tools,
               MAX(ft.timestamp) as last_touched,
               s.id as session_id, s.project_name, s.summary
        FROM files_touched ft
        JOIN sessions s ON ft.session_id = s.id
        WHERE {where}
        GROUP BY ft.file_path
        ORDER BY last_touched DESC
        LIMIT ?
    """

    rows = conn.execute(sql, params).fetchall()

    if args.json:
        results = []
        for row in rows:
            results.append({
                "file_path": row["file_path"],
                "tools": row["tools"],
                "last_touched": row["last_touched"],
                "session_id": row["session_id"],
                "project": row["project_name"],
            })
        output_json(results)
    else:
        if not rows:
            print(f"No files touched in the last {days} days.")
        else:
            print(f"Files touched in the last {days} days:\n")
            for row in rows:
                ts = format_timestamp(row["last_touched"])
                print(f"  {row['file_path']}")
                print(f"    {ts}  [{row['tools']}]"
                      f"  session:{short_id(row['session_id'])}")

    conn.close()


def cmd_sessions(args) -> None:
    """List recent sessions."""
    conn = get_db(args.db)

    params = []
    where_clauses = ["is_subagent = 0", "message_count > 0"]

    if args.project:
        where_clauses.append("project_name = ?")
        params.append(args.project)

    if args.branch:
        where_clauses.append("branch = ?")
        params.append(args.branch)

    days = args.days or 30
    where_clauses.append("start_time >= ?")
    params.append(days_ago_filter(days))

    where = " AND ".join(where_clauses)
    limit = args.limit or 20
    params.append(limit)

    sql = f"""
        SELECT id, project_name, branch, start_time, end_time,
               message_count, user_messages, tool_use_count,
               tokens_in, tokens_out, model, summary
        FROM sessions
        WHERE {where}
        ORDER BY start_time DESC
        LIMIT ?
    """

    rows = conn.execute(sql, params).fetchall()

    if args.json:
        results = []
        for row in rows:
            results.append({
                "session_id": row["id"],
                "project": row["project_name"],
                "branch": row["branch"],
                "start_time": row["start_time"],
                "duration": format_duration(row["start_time"], row["end_time"]),
                "messages": row["message_count"],
                "user_messages": row["user_messages"],
                "tools_used": row["tool_use_count"],
                "tokens_in": row["tokens_in"],
                "tokens_out": row["tokens_out"],
                "model": row["model"],
                "summary": row["summary"],
            })
        output_json(results)
    else:
        if not rows:
            print(f"No sessions in the last {days} days.")
        else:
            for row in rows:
                duration = format_duration(row["start_time"], row["end_time"])
                ts = format_timestamp(row["start_time"])
                summary = (row["summary"] or "")[:100]
                if len(row["summary"] or "") > 100:
                    summary += "..."

                print(f"\n  {short_id(row['id'])}  {row['project_name']}"
                      f"/{row['branch'] or '?'}  {ts}  ({duration})")
                print(f"    {row['user_messages']} msgs, "
                      f"{row['tool_use_count']} tools, "
                      f"{row['tokens_in']:,}+{row['tokens_out']:,} tokens"
                      f"  [{row['model'] or '?'}]")
                if summary:
                    print(f"    {summary}")

    conn.close()


def cmd_show(args) -> None:
    """Show details of a specific session."""
    conn = get_db(args.db)

    # Find session by prefix match
    cur = conn.execute(
        "SELECT * FROM sessions WHERE id LIKE ? ORDER BY start_time DESC LIMIT 1",
        (args.session_id + "%",),
    )
    session = cur.fetchone()

    if not session:
        print(f"No session found matching '{args.session_id}'", file=sys.stderr)
        conn.close()
        sys.exit(1)

    sid = session["id"]

    # Get messages
    messages = conn.execute(
        "SELECT * FROM messages WHERE session_id = ? ORDER BY timestamp",
        (sid,),
    ).fetchall()

    # Get files touched (if --full)
    files = []
    if args.full:
        files = conn.execute(
            "SELECT * FROM files_touched WHERE session_id = ? ORDER BY timestamp",
            (sid,),
        ).fetchall()

    if args.json:
        result = {
            "session_id": sid,
            "project": session["project_name"],
            "branch": session["branch"],
            "cwd": session["cwd"],
            "start_time": session["start_time"],
            "end_time": session["end_time"],
            "duration": format_duration(session["start_time"], session["end_time"]),
            "model": session["model"],
            "tokens_in": session["tokens_in"],
            "tokens_out": session["tokens_out"],
            "is_subagent": bool(session["is_subagent"]),
            "parent_session": session["parent_session"],
            "messages": [
                {
                    "role": m["role"],
                    "content": m["content"],
                    "timestamp": m["timestamp"],
                    "tools": m["tool_names"],
                }
                for m in messages
            ],
        }
        if args.full:
            result["files_touched"] = [
                {
                    "file_path": f["file_path"],
                    "tool": f["tool_name"],
                    "timestamp": f["timestamp"],
                }
                for f in files
            ]
        output_json(result)
    else:
        duration = format_duration(session["start_time"], session["end_time"])
        print(f"\nSession: {sid}")
        print(f"Project: {session['project_name']} ({session['branch'] or '?'})")
        print(f"Time: {format_timestamp(session['start_time'])} - "
              f"{format_timestamp(session['end_time'])} ({duration})")
        print(f"Model: {session['model'] or '?'}")
        print(f"Tokens: {session['tokens_in']:,} in / "
              f"{session['tokens_out']:,} out")

        if session["is_subagent"]:
            print(f"Subagent of: {short_id(session['parent_session'] or '?')}")

        print(f"\n--- Conversation ({len(messages)} messages) ---\n")

        for msg in messages:
            ts = format_timestamp(msg["timestamp"])
            role = msg["role"].upper()
            content = msg["content"]

            # Truncate very long messages in non-full mode
            if not args.full and len(content) > 500:
                content = content[:500] + "\n  [...truncated, use --full for complete]"

            print(f"[{ts}] {role}:")
            # Indent content
            for line in content.split("\n"):
                print(f"  {line}")

            if msg["tool_names"]:
                print(f"  Tools: {msg['tool_names']}")
            print()

        if args.full and files:
            print(f"--- Files Touched ({len(files)}) ---\n")
            for f in files:
                print(f"  [{f['tool_name']}] {f['file_path']}")

    conn.close()


def cmd_stats(args) -> None:
    """Show index statistics."""
    conn = get_db(args.db)

    stats = {}
    queries = {
        "sessions": "SELECT COUNT(*) FROM sessions WHERE is_subagent=0",
        "subagents": "SELECT COUNT(*) FROM sessions WHERE is_subagent=1",
        "messages": "SELECT COUNT(*) FROM messages",
        "projects": "SELECT COUNT(DISTINCT project_name) FROM sessions",
        "files_tracked": "SELECT COUNT(DISTINCT file_path) FROM files_touched",
        "indexed_files": "SELECT COUNT(*) FROM indexed_files",
        "tokens_in": "SELECT COALESCE(SUM(tokens_in), 0) FROM sessions",
        "tokens_out": "SELECT COALESCE(SUM(tokens_out), 0) FROM sessions",
        "last_indexed": "SELECT MAX(indexed_at) FROM indexed_files",
    }

    for key, sql in queries.items():
        try:
            cur = conn.execute(sql)
            row = cur.fetchone()
            stats[key] = row[0] if row else 0
        except sqlite3.OperationalError:
            stats[key] = 0

    # Database file size
    db_path = args.db or str(DEFAULT_DB_PATH)
    try:
        db_size = os.path.getsize(db_path)
        stats["db_size_mb"] = round(db_size / (1024 * 1024), 1)
    except OSError:
        stats["db_size_mb"] = 0

    # Project breakdown
    try:
        rows = conn.execute(
            """SELECT project_name, COUNT(*) as count,
                      SUM(tokens_in + tokens_out) as tokens
               FROM sessions WHERE is_subagent=0
               GROUP BY project_name ORDER BY count DESC"""
        ).fetchall()
        stats["projects_detail"] = [
            {"name": r["project_name"], "sessions": r["count"],
             "tokens": r["tokens"]}
            for r in rows
        ]
    except sqlite3.OperationalError:
        stats["projects_detail"] = []

    if args.json:
        output_json(stats)
    else:
        print(f"\nRecall Index Statistics")
        print(f"  Sessions: {stats['sessions']} "
              f"(+ {stats['subagents']} subagents)")
        print(f"  Messages: {stats['messages']:,}")
        print(f"  Projects: {stats['projects']}")
        print(f"  Files tracked: {stats['files_tracked']:,}")
        print(f"  JSONL files indexed: {stats['indexed_files']}")
        print(f"  Tokens: {stats['tokens_in']:,} in / "
              f"{stats['tokens_out']:,} out")
        print(f"  Database size: {stats['db_size_mb']} MB")
        print(f"  Last indexed: {stats['last_indexed'] or 'never'}")

        if stats["projects_detail"]:
            print(f"\n  Projects:")
            for p in stats["projects_detail"]:
                tokens = p["tokens"] or 0
                print(f"    {p['name']}: {p['sessions']} sessions, "
                      f"{tokens:,} tokens")

    conn.close()


def format_age(iso_ts: str) -> str:
    """Human-readable age of a timestamp (e.g., '2d ago', '5h ago')."""
    if not iso_ts:
        return "unknown"
    try:
        dt = datetime.fromisoformat(iso_ts.replace("Z", "+00:00"))
        now = datetime.now(timezone.utc)
        delta = now - dt
        days = delta.days
        hours = int(delta.total_seconds() / 3600)
        if days > 30:
            return f"{days // 30}mo ago"
        if days > 0:
            return f"{days}d ago"
        if hours > 0:
            return f"{hours}h ago"
        return "just now"
    except (ValueError, TypeError):
        return "unknown"


def cmd_lookup(args) -> None:
    """Look up past tool call results by tool name and input match."""
    conn = get_db(args.db)

    params = []
    where_clauses = ["1=1"]

    if args.tool:
        where_clauses.append("tc.tool_name = ?")
        params.append(args.tool)

    if args.match:
        where_clauses.append("tc.input_json LIKE ?")
        params.append(f"%{args.match}%")

    days = args.days or 14
    where_clauses.append("tc.timestamp >= ?")
    params.append(days_ago_filter(days))

    where = " AND ".join(where_clauses)
    limit = args.limit or 5
    params.append(limit)

    sql = f"""
        SELECT tc.tool_name, tc.input_json, tc.result_text,
               tc.timestamp, tc.input_hash,
               s.project_name, s.branch, s.id as session_id
        FROM tool_calls tc
        JOIN sessions s ON tc.session_id = s.id
        WHERE {where}
        ORDER BY tc.timestamp DESC
        LIMIT ?
    """

    try:
        rows = conn.execute(sql, params).fetchall()
    except sqlite3.OperationalError as e:
        if "no such table" in str(e):
            print("Tool call index not built yet. Run 'recall reindex' first.",
                  file=sys.stderr)
        else:
            print(f"Lookup error: {e}", file=sys.stderr)
        conn.close()
        sys.exit(1)

    if args.json:
        results = []
        for row in rows:
            result_text = row["result_text"] or ""
            if not getattr(args, "full", False) and len(result_text) > 500:
                result_text = result_text[:500] + "...[truncated, use --full]"
            results.append({
                "tool": row["tool_name"],
                "input": json.loads(row["input_json"]),
                "result": result_text,
                "timestamp": row["timestamp"],
                "age": format_age(row["timestamp"]),
                "session_id": row["session_id"],
                "project": row["project_name"],
                "branch": row["branch"],
            })
        output_json(results)
    else:
        if not rows:
            match_info = f" matching '{args.match}'" if args.match else ""
            tool_info = f" for {args.tool}" if args.tool else ""
            print(f"No tool calls found{tool_info}{match_info}")
        else:
            for i, row in enumerate(rows, 1):
                ts = format_timestamp(row["timestamp"])
                result_text = row["result_text"] or ""
                if not getattr(args, "full", False) and len(result_text) > 200:
                    result_text = result_text[:200] + "..."
                print(f"\n[{i}] {row['tool_name']} @ {ts}")
                print(f"    Input: {row['input_json'][:200]}")
                print(f"    Project: {row['project_name']}"
                      f"/{row['branch'] or '?'}")
                if result_text:
                    print(f"    Result: {result_text}")

    conn.close()


def cmd_tools(args) -> None:
    """Show tool usage summary across sessions."""
    conn = get_db(args.db)

    params = []
    where_clauses = ["1=1"]

    if args.days:
        where_clauses.append("tc.timestamp >= ?")
        params.append(days_ago_filter(args.days))

    if args.project:
        where_clauses.append("s.project_name = ?")
        params.append(args.project)

    where = " AND ".join(where_clauses)

    sql = f"""
        SELECT tc.tool_name, COUNT(*) as call_count,
               MAX(tc.timestamp) as last_used,
               COUNT(DISTINCT tc.session_id) as sessions
        FROM tool_calls tc
        JOIN sessions s ON tc.session_id = s.id
        WHERE {where}
        GROUP BY tc.tool_name
        ORDER BY call_count DESC
    """

    try:
        rows = conn.execute(sql, params).fetchall()
    except sqlite3.OperationalError as e:
        if "no such table" in str(e):
            print("Tool call index not built yet. Run 'recall reindex' first.",
                  file=sys.stderr)
        else:
            print(f"Tools error: {e}", file=sys.stderr)
        conn.close()
        sys.exit(1)

    if args.json:
        results = [
            {
                "tool": row["tool_name"],
                "calls": row["call_count"],
                "sessions": row["sessions"],
                "last_used": row["last_used"],
            }
            for row in rows
        ]
        output_json(results)
    else:
        if not rows:
            print("No tool calls indexed yet.")
        else:
            print("\nTool usage summary:\n")
            for row in rows:
                ts = format_timestamp(row["last_used"])
                print(f"  {row['tool_name']}: {row['call_count']} calls "
                      f"across {row['sessions']} sessions (last: {ts})")

    conn.close()


def cmd_reindex(args) -> None:
    """Force re-index of all files."""
    conn = get_db(args.db)

    if args.project:
        # Delete only matching project data
        conn.execute(
            "DELETE FROM indexed_files WHERE file_path LIKE ?",
            (f"%{args.project}%",),
        )
        conn.execute(
            """DELETE FROM files_touched WHERE session_id IN
               (SELECT id FROM sessions WHERE project_dir LIKE ?)""",
            (f"%{args.project}%",),
        )
        conn.execute(
            """DELETE FROM messages WHERE session_id IN
               (SELECT id FROM sessions WHERE project_dir LIKE ?)""",
            (f"%{args.project}%",),
        )
        conn.execute(
            "DELETE FROM sessions WHERE project_dir LIKE ?",
            (f"%{args.project}%",),
        )
    else:
        conn.execute("DELETE FROM indexed_files")
        conn.execute("DELETE FROM tool_calls")
        conn.execute("DELETE FROM files_touched")
        conn.execute("DELETE FROM messages")
        conn.execute("DELETE FROM sessions")
        # Rebuild FTS
        conn.execute("INSERT INTO messages_fts(messages_fts) VALUES('rebuild')")

    conn.commit()

    if not args.quiet:
        scope = f"project '{args.project}'" if args.project else "all"
        print(f"Cleared index for {scope}. Re-indexing...")

    cmd_index(args)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        prog="recall",
        description="Session recall for Claude Code conversations.",
    )
    parser.add_argument(
        "--db", default=None,
        help=f"Database path (default: {DEFAULT_DB_PATH})",
    )
    parser.add_argument(
        "--json", action="store_true", default=False,
        help="Output as JSON",
    )
    parser.add_argument(
        "--quiet", action="store_true", default=False,
        help="Suppress progress output",
    )

    subparsers = parser.add_subparsers(dest="command", help="Command")

    # Shared arguments added to each subparser
    def add_common_args(p):
        p.add_argument("--db", default=None, help=argparse.SUPPRESS)
        p.add_argument("--json", action="store_true", default=False,
                        help="Output as JSON")
        p.add_argument("--quiet", action="store_true", default=False,
                        help="Suppress progress output")

    # index
    p_index = subparsers.add_parser("index", help="Build/update index")
    p_index.add_argument("--project", help="Filter by project name")
    add_common_args(p_index)

    # search
    p_search = subparsers.add_parser("search", help="Full-text search")
    p_search.add_argument("query", help="Search query")
    p_search.add_argument("--project", help="Filter by project name")
    p_search.add_argument("--days", type=int, help="Limit to last N days")
    p_search.add_argument("--limit", type=int, default=10, help="Max results")
    add_common_args(p_search)

    # files
    p_files = subparsers.add_parser("files", help="Recently touched files")
    p_files.add_argument("--days", type=int, default=7, help="Last N days")
    p_files.add_argument("--project", help="Filter by project name")
    p_files.add_argument("--limit", type=int, default=30, help="Max files")
    add_common_args(p_files)

    # sessions
    p_sessions = subparsers.add_parser("sessions", help="List recent sessions")
    p_sessions.add_argument("--project", help="Filter by project name")
    p_sessions.add_argument("--days", type=int, default=30, help="Last N days")
    p_sessions.add_argument("--branch", help="Filter by git branch")
    p_sessions.add_argument("--limit", type=int, default=20, help="Max sessions")
    add_common_args(p_sessions)

    # show
    p_show = subparsers.add_parser("show", help="Show session details")
    p_show.add_argument("session_id", help="Session ID (prefix match)")
    p_show.add_argument("--full", action="store_true",
                        help="Show full content and files")
    add_common_args(p_show)

    # stats
    p_stats = subparsers.add_parser("stats", help="Index statistics")
    add_common_args(p_stats)

    # lookup
    p_lookup = subparsers.add_parser("lookup", help="Look up past tool results")
    p_lookup.add_argument("--tool", help="Filter by tool name (Read, Grep, etc.)")
    p_lookup.add_argument("--match", help="Match against input parameters")
    p_lookup.add_argument("--days", type=int, default=14, help="Last N days")
    p_lookup.add_argument("--limit", type=int, default=5, help="Max results")
    p_lookup.add_argument("--full", action="store_true",
                          help="Show full result text")
    add_common_args(p_lookup)

    # tools
    p_tools = subparsers.add_parser("tools", help="Tool usage summary")
    p_tools.add_argument("--days", type=int, help="Last N days")
    p_tools.add_argument("--project", help="Filter by project name")
    add_common_args(p_tools)

    # reindex
    p_reindex = subparsers.add_parser("reindex", help="Force full re-index")
    p_reindex.add_argument("--project", help="Filter by project name")
    add_common_args(p_reindex)

    args = parser.parse_args()

    if not args.command:
        parser.print_help()
        sys.exit(1)

    commands = {
        "index": cmd_index,
        "search": cmd_search,
        "files": cmd_files,
        "sessions": cmd_sessions,
        "show": cmd_show,
        "stats": cmd_stats,
        "lookup": cmd_lookup,
        "tools": cmd_tools,
        "reindex": cmd_reindex,
    }

    cmd_func = commands.get(args.command)
    if cmd_func:
        cmd_func(args)
    else:
        parser.print_help()
        sys.exit(1)


if __name__ == "__main__":
    main()
