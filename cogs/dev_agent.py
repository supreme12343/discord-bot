"""
cogs/dev_agent.py — Owner/authorized-only autonomous coding agent for this
bot's own codebase, run as a 5-role pipeline across your 5 Gemini keys.

Drop into cogs/ and add nothing else — main.py already auto-loads every
file in cogs/ on startup. To load it without a restart, use your existing
/admin_plugins command:  /admin_plugins action:Load filename:dev_agent

Environment variables (reuses the same keys as cogs/ai_chat.py):
    GEMINI_KEY_1 … GEMINI_KEY_5

THE PIPELINE
─────────────
Each of your 5 keys is assigned a role instead of just round-robining the
same call. One Gemini model, five distinct jobs, run in sequence:

    🧠 Thinker  (key 1) — breaks the instruction into a short plan.
    🎨 Designer (key 2) — turns the plan into a concrete technical approach.
    💻 Coder    (key 3) — the only role with actual file tools. Reads,
                           edits, creates, deletes, reloads cogs.
    🔍 Checker  (key 4) — reviews the real diff of what Coder changed
                           against the original ask. If it finds problems,
                           Coder gets exactly one fix pass before moving on.
    👔 CEO      (key 5) — writes the final report you actually see.

The 5 stages stay sequential on purpose — each one needs the previous
stage's actual output (Designer needs Thinker's plan, Coder needs
Designer's design, Checker needs Coder's real diff, CEO needs Checker's
verdict), so there's no correct way to run the stages themselves in
parallel.

Where parallelism actually pays off is INSIDE the Coder stage: Gemini
frequently asks for several tool calls in a single turn (e.g. read 3
files, or list_dir + search_code at once). Those used to run one at a
time. Now, every READ-ONLY call in a turn (list_dir / read_file /
search_code / list_backups) fires concurrently via asyncio.gather —
duplicate calls (same tool + same args) are also deduped so the model
asking to read the same file twice doesn't cost two round-trips.
File-MUTATING calls (replace_lines / create_file / append_file /
delete_file / reload_cog / restart_bot) still run strictly one at a
time, in the order requested — two edits landing on the same file at
once would corrupt line numbers, and a reload/restart racing an edit
would be worse than whatever time it saves.

If you have fewer than 5 keys configured, roles wrap around and share —
everything still works, you just lose the "different key per role"
isolation.

A single Discord message is created per task and EDITED through each
phase (no message spam), and every file change is shown to you as a real
diff — additions in green, removals in red — the same way Discord renders
any ```diff code block. Live status edits are debounced (~1.2s) so a
burst of concurrent tool calls finishing at once doesn't hammer Discord's
edit rate limit.

If Coder runs out of tool-call budget mid-task, it now auto-continues
(up to 4 extra batches) instead of just telling you to ask again.
"""

import asyncio
import difflib
import json
import os
import re
import shutil
import sys
import time
from datetime import datetime, timezone

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

# ── PATHS ────────────────────────────────────────────────────────────────
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BACKUP_DIR = os.path.join(ROOT, "backups")
LOG_FILE = os.path.join(ROOT, "agent_log.md")
CONFIG_FILE = os.path.join(ROOT, "agent_config.json")

FORBIDDEN_DIRS = {".git", "__pycache__", "backups", "venv", ".venv", "node_modules"}

# ── CONSTANTS ────────────────────────────────────────────────────────────
SUPERUSER_ID = 823861966664892417  # same person as OWNER_ID in main.py — full control, incl. managing other admins
DEFAULT_ADMIN_IDS = {
    SUPERUSER_ID,
    1072509046235598929,
}  # can use /agent, cannot manage other admins

MODEL = "gemini-2.5-flash"
MAX_OUTPUT_TOKENS = 4096
MAX_TOOL_ROUNDS = 20  # per Coder batch
MAX_CODER_BATCHES = 4  # auto-continuation batches before giving up (80 rounds total)
MAX_CHUNK_LINES = 100  # per read_file call

# Tool calls with no side effects — safe to run concurrently within a
# single Coder turn, and safe to dedupe if asked for twice.
READ_ONLY_TOOLS = {"list_dir", "read_file", "search_code", "list_backups"}

# Panel edits get coalesced if they'd fire more often than this — protects
# against Discord edit rate limits when several tool calls finish in the
# same instant (which is now common thanks to the parallel reads above).
PANEL_MIN_EDIT_INTERVAL = 1.2  # seconds

GEMINI_REST_URL = (
    "https://generativelanguage.googleapis.com/v1beta"
    "/models/{model}:generateContent?key={key}"
)

GEMINI_KEYS: list[str] = [
    k
    for k in [
        os.getenv("GEMINI_KEY_1"),
        os.getenv("GEMINI_KEY_2"),
        os.getenv("GEMINI_KEY_3"),
        os.getenv("GEMINI_KEY_4"),
        os.getenv("GEMINI_KEY_5"),
    ]
    if k
]


def _keys_for_role(role_idx: int) -> list[str]:
    """Ordered key list starting with this role's preferred key, falling
    back through the rest if it fails — so roles stay isolated when
    everything's healthy, but nothing hard-fails just because one key is
    rate-limited."""
    if not GEMINI_KEYS:
        return []
    n = len(GEMINI_KEYS)
    start = role_idx % n
    return GEMINI_KEYS[start:] + GEMINI_KEYS[:start]


# ── ROLE PROMPTS ─────────────────────────────────────────────────────────

THINKER_SYSTEM = """\
You are "Thinker", stage 1 of a 5-role AI engineering pipeline working on \
a Discord.py bot's own codebase for its owner. Given a task, break it into \
a short, concrete plan of what needs investigating and doing — 3-6 tight \
bullets, no code, no fluff. Call out anything ambiguous the Coder stage \
should be careful about or ask the user to clarify instead of guessing.\
"""

DESIGNER_SYSTEM = """\
You are "Designer", stage 2 of a 5-role AI engineering pipeline for a \
Discord.py bot. Given the task and the Thinker's plan, produce a concrete \
technical design: likely files/functions involved, the approach to take, \
and edge cases or existing conventions (embed style, JSON data patterns, \
admin-gating via app_commands.default_permissions) to respect. This goes \
straight to the Coder stage, not the user — be tight and actionable, not \
padded.\
"""

CODER_SYSTEM = """\
You are "Coder", stage 3 of a 5-role AI engineering pipeline and the ONLY \
stage with real file read/write tools. You've been given the original \
task plus a Plan (from Thinker) and Design (from Designer) — use them as \
guidance, but don't trust them blindly: read the actual current file \
contents with your tools before editing, since plans can be wrong about \
specifics or the file may have changed.

══ HOW YOU WORK ═══════════════════════════════════════════════════════════
• Never guess at file contents. Use list_dir / search_code / read_file to \
  actually look before you touch anything.
• You can request several read-only calls (list_dir / read_file / \
  search_code / list_backups) in the SAME turn — they run concurrently, \
  so batching your investigation (e.g. read 3 related files at once) is \
  faster than spacing them across separate turns. Mutating calls \
  (replace_lines / create_file / append_file / delete_file / reload_cog / \
  restart_bot) always execute one at a time in the order you issued them, \
  so don't rely on a mutation from the same turn having happened before a \
  read in that same turn is evaluated.
• Files can be large. read_file returns at most ~100 lines at a time with \
  line numbers attached — use those exact line numbers for replace_lines. \
  If a file is bigger than that, read it in successive chunks (e.g. \
  1-100, then 101-200) rather than assuming what's further down.
• Before editing a file you haven't just read in THIS conversation, read \
  the relevant section first — line numbers shift after every edit, so \
  don't reuse stale line numbers from earlier for a file you've since \
  modified.
• Prefer small, targeted replace_lines edits over rewriting whole files. \
  Keep the existing code style consistent with what's already there.
• Every mutating tool call takes a short `reason` string — always fill it \
  in with a one-line explanation, it goes into the audit log and diff report.
• After editing a file inside cogs/, call reload_cog so the change goes \
  live immediately. If you edit main.py itself, you CANNOT hot-reload it — \
  say a restart is needed and only call restart_bot if the task clearly \
  needs it live right now.
• New cogs should follow existing project conventions: a Cog class, an \
  async setup(client) that does `await client.add_cog(YourCog(client))`, \
  slash commands via @app_commands.command.
• ANY new feature that calls the Gemini API for a simple one-shot text \
  reply (jokes, roasts, trivia, flavor text, name generators, etc.) MUST \
  use cogs/ai_template_cogs.py's call_gemini() helper — read that file \
  first. Do not hand-roll a new aiohttp call or a single-key request with \
  no retry. Only write a full custom tool-calling loop if the feature \
  genuinely needs multi-turn conversation or live data lookups mid-reply.
• When done, give a clear, honest final summary: which files changed, \
  what the change does, whether a reload/restart happened or is still \
  needed, and anything worth double-checking.
"""

CHECKER_SYSTEM = """\
You are "Checker", stage 4 of a 5-role AI engineering pipeline. You review \
a real diff of what the Coder stage just changed, against the original \
instruction. Look for: obvious bugs, broken syntax, unhandled edge cases, \
whether the instruction was actually fulfilled, and whether existing \
project conventions were respected. Start your reply with the single word \
APPROVED if it looks correct and complete. Otherwise start with ISSUES: \
followed by a tight bullet list of concrete, specific, fixable problems — \
not style nitpicks, only things that are actually broken or incomplete.\
"""

CEO_SYSTEM = """\
You are "CEO", the final stage of a 5-role AI engineering pipeline for a \
Discord bot's codebase. Write the final report to the owner summarizing \
what the team did. Be clear, honest, and concise — under ~220 words: what \
changed, whether Checker approved it (mention if a fix pass was needed), \
any caveats, and whether a restart/reload is needed. No corporate fluff, \
no restating the whole plan — just the outcome a busy person needs.\
"""

TOOLS = [
    {
        "functionDeclarations": [
            {
                "name": "list_dir",
                "description": "List files and folders under a path (relative to project root).",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "path": {
                            "type": "STRING",
                            "description": "Relative path, default project root.",
                        }
                    },
                    "required": [],
                },
            },
            {
                "name": "read_file",
                "description": (
                    "Read a chunk of a file with line numbers. Capped at ~100 lines "
                    "per call — for bigger files, call repeatedly with increasing "
                    "start_line/end_line to read the whole thing in passes. You can "
                    "request multiple read_file calls in the same turn and they'll "
                    "run concurrently."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "path": {
                            "type": "STRING",
                            "description": "Relative file path.",
                        },
                        "start_line": {
                            "type": "INTEGER",
                            "description": "1-indexed, default 1.",
                        },
                        "end_line": {
                            "type": "INTEGER",
                            "description": "1-indexed inclusive, default start_line+99.",
                        },
                    },
                    "required": ["path"],
                },
            },
            {
                "name": "search_code",
                "description": "Grep for a string/regex across .py/.json/.md files in the project.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {"query": {"type": "STRING"}},
                    "required": ["query"],
                },
            },
            {
                "name": "replace_lines",
                "description": (
                    "Replace an inclusive line range in a file with new content. "
                    "Automatically backs up the original first. You MUST have read "
                    "this exact range recently to know the current line numbers. "
                    "Runs sequentially relative to other mutating calls, never in "
                    "parallel."
                ),
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "path": {"type": "STRING"},
                        "start_line": {"type": "INTEGER"},
                        "end_line": {"type": "INTEGER"},
                        "new_content": {"type": "STRING"},
                        "reason": {"type": "STRING"},
                    },
                    "required": [
                        "path",
                        "start_line",
                        "end_line",
                        "new_content",
                        "reason",
                    ],
                },
            },
            {
                "name": "create_file",
                "description": "Create a new file. Fails if it exists unless overwrite is true (backs up first).",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "path": {"type": "STRING"},
                        "content": {"type": "STRING"},
                        "overwrite": {"type": "BOOLEAN"},
                        "reason": {"type": "STRING"},
                    },
                    "required": ["path", "content", "reason"],
                },
            },
            {
                "name": "append_file",
                "description": "Append text to the end of an existing file. Backs up first.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "path": {"type": "STRING"},
                        "content": {"type": "STRING"},
                        "reason": {"type": "STRING"},
                    },
                    "required": ["path", "content", "reason"],
                },
            },
            {
                "name": "delete_file",
                "description": "Delete a file. Backs it up first so it can be rolled back.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "path": {"type": "STRING"},
                        "reason": {"type": "STRING"},
                    },
                    "required": ["path", "reason"],
                },
            },
            {
                "name": "reload_cog",
                "description": "Hot-reload a cog (loads it if not already loaded) and re-syncs slash commands.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {
                        "cog_name": {
                            "type": "STRING",
                            "description": "Filename without .py",
                        }
                    },
                    "required": ["cog_name"],
                },
            },
            {
                "name": "restart_bot",
                "description": "Fully restart the bot process. Required for main.py changes to take effect.",
                "parameters": {"type": "OBJECT", "properties": {}, "required": []},
            },
            {
                "name": "list_backups",
                "description": "List available backups, optionally filtered to one file's path.",
                "parameters": {
                    "type": "OBJECT",
                    "properties": {"path": {"type": "STRING"}},
                    "required": [],
                },
            },
        ]
    }
]


# ── SAFETY: PATH RESOLUTION ─────────────────────────────────────────────


class AgentError(Exception):
    pass


def _safe_path(rel_path: str) -> str:
    rel_path = (rel_path or "").strip().lstrip("/")
    candidate = os.path.normpath(os.path.join(ROOT, rel_path))
    if not (candidate == ROOT or candidate.startswith(ROOT + os.sep)):
        raise AgentError(f"Path escapes project root: {rel_path}")
    parts = os.path.relpath(candidate, ROOT).split(os.sep)
    if any(p in FORBIDDEN_DIRS for p in parts):
        raise AgentError(f"Path touches a forbidden directory: {rel_path}")
    return candidate


def _backup(abs_path: str) -> str | None:
    if not os.path.exists(abs_path):
        return None
    os.makedirs(BACKUP_DIR, exist_ok=True)
    rel = os.path.relpath(abs_path, ROOT).replace(os.sep, "__")
    ts = time.strftime("%Y%m%d-%H%M%S")
    dest = os.path.join(BACKUP_DIR, f"{rel}.{ts}.bak")
    shutil.copy2(abs_path, dest)
    return dest


def _log(action: str, path: str, reason: str, extra: str = "") -> None:
    ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    line = f"- **[{ts}]** `{action}` → `{path}` — {reason}"
    if extra:
        line += f" _{extra}_"
    with open(LOG_FILE, "a") as f:
        f.write(line + "\n")


def _make_diff(rel_path: str, old_lines: list[str], new_lines: list[str]) -> str:
    diff = difflib.unified_diff(
        old_lines,
        new_lines,
        fromfile=f"a/{rel_path}",
        tofile=f"b/{rel_path}",
        lineterm="",
    )
    return "\n".join(diff)


# ── TOOL IMPLEMENTATIONS (sync, run via to_thread) ───────────────────────
# Mutating ones return (message_for_gemini, diff_text_for_report)


def _t_list_dir(path: str = ".") -> str:
    abs_path = _safe_path(path or ".")
    if not os.path.isdir(abs_path):
        return f"Not a directory: {path}"
    out = []
    for dirpath, dirnames, filenames in os.walk(abs_path):
        dirnames[:] = [
            d for d in dirnames if d not in FORBIDDEN_DIRS and not d.startswith(".")
        ]
        rel_dir = os.path.relpath(dirpath, ROOT)
        depth = 0 if rel_dir == "." else rel_dir.count(os.sep) + 1
        if depth > 2:
            dirnames[:] = []
            continue
        for f in sorted(filenames):
            out.append(os.path.normpath(os.path.join(rel_dir, f)))
    return "\n".join(sorted(out)) if out else "(empty)"


def _t_read_file(path: str, start_line: int = 1, end_line: int | None = None) -> str:
    abs_path = _safe_path(path)
    if not os.path.isfile(abs_path):
        return f"File not found: {path}"
    with open(abs_path, errors="replace") as f:
        lines = f.readlines()
    total = len(lines)
    start = max(1, int(start_line or 1))
    end = int(end_line) if end_line else start + MAX_CHUNK_LINES - 1
    end = min(end, start + MAX_CHUNK_LINES - 1, total)
    if start > total:
        return f"(file only has {total} lines, start_line {start} is past the end)"
    numbered = [f"{i}\t{lines[i - 1].rstrip(chr(10))}" for i in range(start, end + 1)]
    return f"[{path}] lines {start}-{end} of {total} total\n" + "\n".join(numbered)


def _t_search_code(query: str) -> str:
    try:
        pattern = re.compile(query)
    except re.error:
        pattern = re.compile(re.escape(query))
    hits = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [
            d for d in dirnames if d not in FORBIDDEN_DIRS and not d.startswith(".")
        ]
        for fname in filenames:
            if not (
                fname.endswith(".py")
                or fname.endswith(".json")
                or fname.endswith(".md")
            ):
                continue
            fpath = os.path.join(dirpath, fname)
            rel = os.path.relpath(fpath, ROOT)
            try:
                with open(fpath, errors="replace") as f:
                    for i, line in enumerate(f, 1):
                        if pattern.search(line):
                            hits.append(f"{rel}:{i}: {line.strip()[:150]}")
                            if len(hits) >= 60:
                                break
            except OSError:
                continue
            if len(hits) >= 60:
                break
        if len(hits) >= 60:
            break
    return "\n".join(hits) if hits else "No matches."


def _t_replace_lines(
    path: str, start_line: int, end_line: int, new_content: str, reason: str
) -> tuple[str, str]:
    abs_path = _safe_path(path)
    if not os.path.isfile(abs_path):
        return f"File not found: {path}", ""
    with open(abs_path, errors="replace") as f:
        lines = f.readlines()
    total = len(lines)
    start, end = int(start_line), int(end_line)
    if not (1 <= start <= end <= total):
        return f"Invalid range {start}-{end} for a {total}-line file.", ""
    backup_path = _backup(abs_path)
    block = new_content if new_content.endswith("\n") else new_content + "\n"
    new_lines = lines[: start - 1] + [block] + lines[end:]
    with open(abs_path, "w") as f:
        f.writelines(new_lines)
    diff = _make_diff(path, lines, new_lines)
    _log(
        "replace_lines",
        path,
        reason,
        f"lines {start}-{end}, backup: {os.path.basename(backup_path) if backup_path else 'n/a'}",
    )
    return f"Replaced lines {start}-{end} in {path}. Backup saved.", diff


def _t_create_file(
    path: str, content: str, reason: str, overwrite: bool = False
) -> tuple[str, str]:
    abs_path = _safe_path(path)
    if os.path.exists(abs_path) and not overwrite:
        return f"File already exists: {path} (pass overwrite=true to replace it)", ""
    old_lines: list[str] = []
    backup_path = None
    if overwrite and os.path.exists(abs_path):
        with open(abs_path, errors="replace") as f:
            old_lines = f.readlines()
        backup_path = _backup(abs_path)
    os.makedirs(os.path.dirname(abs_path), exist_ok=True)
    with open(abs_path, "w") as f:
        f.write(content)
    new_lines = content.splitlines(keepends=True)
    diff = _make_diff(path, old_lines, new_lines)
    _log(
        "create_file" if not overwrite else "overwrite_file",
        path,
        reason,
        f"backup: {os.path.basename(backup_path)}" if backup_path else "",
    )
    return f"Created {path}.", diff


def _t_append_file(path: str, content: str, reason: str) -> tuple[str, str]:
    abs_path = _safe_path(path)
    if not os.path.isfile(abs_path):
        return f"File not found: {path}", ""
    with open(abs_path, errors="replace") as f:
        old_lines = f.readlines()
    _backup(abs_path)
    addition = content if content.startswith("\n") else "\n" + content
    with open(abs_path, "a") as f:
        f.write(addition)
    new_lines = old_lines + addition.splitlines(keepends=True)
    diff = _make_diff(path, old_lines, new_lines)
    _log("append_file", path, reason)
    return f"Appended to {path}.", diff


def _t_delete_file(path: str, reason: str) -> tuple[str, str]:
    abs_path = _safe_path(path)
    if not os.path.isfile(abs_path):
        return f"File not found: {path}", ""
    with open(abs_path, errors="replace") as f:
        old_lines = f.readlines()
    backup_path = _backup(abs_path)
    os.remove(abs_path)
    diff = _make_diff(path, old_lines, [])
    _log("delete_file", path, reason, f"backup: {os.path.basename(backup_path)}")
    return f"Deleted {path} (backed up first).", diff


def _t_list_backups(path: str | None = None) -> str:
    if not os.path.isdir(BACKUP_DIR):
        return "No backups yet."
    files = sorted(os.listdir(BACKUP_DIR), reverse=True)
    if path:
        prefix = path.replace(os.sep, "__").replace("/", "__")
        files = [f for f in files if f.startswith(prefix)]
    return "\n".join(files[:40]) if files else "No matching backups."


# ── GEMINI CALL LAYER ─────────────────────────────────────────────────────


async def _api_request(
    session: aiohttp.ClientSession,
    keys_ordered: list[str],
    contents: list[dict],
    tools: list[dict],
    system_prompt: str,
    temperature: float = 0.3,
    max_output_tokens: int = MAX_OUTPUT_TOKENS,
) -> list[dict]:
    payload = {
        "systemInstruction": {"parts": [{"text": system_prompt}]},
        "contents": contents,
        "generationConfig": {
            "maxOutputTokens": max_output_tokens,
            "temperature": temperature,
        },
    }
    if tools:
        payload["tools"] = tools
        payload["toolConfig"] = {"functionCallingConfig": {"mode": "AUTO"}}

    last_err = "Unknown error"
    for key in keys_ordered or [None]:
        if key is None:
            raise AgentError(
                "No Gemini API keys configured — set GEMINI_KEY_1 … GEMINI_KEY_5."
            )
        url = GEMINI_REST_URL.format(model=MODEL, key=key)
        try:
            async with session.post(
                url, json=payload, timeout=aiohttp.ClientTimeout(total=90)
            ) as resp:
                if resp.status == 429:
                    last_err = "HTTP 429"
                    await asyncio.sleep(0.4)
                    continue
                if resp.status != 200:
                    last_err = f"HTTP {resp.status}: {(await resp.text())[:300]}"
                    continue
                data = await resp.json()
                candidates = data.get("candidates") or []
                if not candidates:
                    last_err = f"No candidates: {json.dumps(data)[:300]}"
                    continue
                return candidates[0]["content"]["parts"]
        except Exception as exc:
            last_err = f"{type(exc).__name__}: {exc}"
            continue
    raise AgentError(f"All keys failed — {last_err}")


async def _plain_call(
    session, role_idx: int, system_prompt: str, user_text: str, temperature: float = 0.6
) -> str:
    contents = [{"role": "user", "parts": [{"text": user_text}]}]
    parts = await _api_request(
        session,
        _keys_for_role(role_idx),
        contents,
        [],
        system_prompt,
        temperature=temperature,
        max_output_tokens=1200,
    )
    return "".join(p.get("text", "") for p in parts if "text" in p).strip()


def _call_key(fn_name: str, fn_args: dict) -> str:
    """Stable dedup key for a function call — same tool + same args."""
    try:
        return fn_name + "::" + json.dumps(fn_args, sort_keys=True, default=str)
    except TypeError:
        return fn_name + "::" + repr(sorted(fn_args.items()))


async def _call_with_tools_once(
    session, keys_ordered, contents, tool_executor, system_prompt
):
    """One batch, up to MAX_TOOL_ROUNDS. Returns (text, done, updated_contents).

    Within each round, every read-only call (list_dir/read_file/search_code/
    list_backups) runs CONCURRENTLY via asyncio.gather, with duplicate
    calls (identical tool + args) deduped to a single execution. Mutating
    calls run strictly one at a time, in the order Gemini issued them,
    after the read-only batch resolves.
    """
    current = list(contents)
    for _ in range(MAX_TOOL_ROUNDS):
        parts = await _api_request(
            session,
            keys_ordered,
            current,
            TOOLS,
            system_prompt,
            temperature=0.25,
            max_output_tokens=MAX_OUTPUT_TOKENS,
        )
        fn_calls = [p for p in parts if "functionCall" in p]
        if not fn_calls:
            return (
                "".join(p.get("text", "") for p in parts if "text" in p),
                True,
                current,
            )
        current.append({"role": "model", "parts": parts})

        read_calls = [
            p for p in fn_calls if p["functionCall"]["name"] in READ_ONLY_TOOLS
        ]
        write_calls = [
            p for p in fn_calls if p["functionCall"]["name"] not in READ_ONLY_TOOLS
        ]

        results_by_id: dict[int, str] = {}

        if read_calls:
            # Dedup identical read calls so "read the same file twice in
            # one turn" costs one execution, not two.
            unique_by_key: dict[str, dict] = {}
            for part in read_calls:
                fc = part["functionCall"]
                key = _call_key(fc["name"], fc.get("args", {}))
                unique_by_key.setdefault(key, part)

            async def _run_read(part):
                fc = part["functionCall"]
                try:
                    return await tool_executor(fc["name"], fc.get("args", {}))
                except Exception as exc:
                    return f"Tool error: {exc}"

            unique_parts = list(unique_by_key.values())
            unique_results = await asyncio.gather(*[_run_read(p) for p in unique_parts])
            result_by_key = {
                _call_key(
                    p["functionCall"]["name"], p["functionCall"].get("args", {})
                ): r
                for p, r in zip(unique_parts, unique_results)
            }
            for part in read_calls:
                fc = part["functionCall"]
                key = _call_key(fc["name"], fc.get("args", {}))
                results_by_id[id(part)] = result_by_key[key]

        # Mutating calls: one at a time, in order. Two edits landing on the
        # same file simultaneously would corrupt line numbers, and a
        # reload/restart racing an edit would be worse than what it saves.
        for part in write_calls:
            fc = part["functionCall"]
            try:
                results_by_id[id(part)] = await tool_executor(
                    fc["name"], fc.get("args", {})
                )
            except Exception as exc:
                results_by_id[id(part)] = f"Tool error: {exc}"

        fn_responses = []
        for part in fn_calls:  # preserve the model's original call order in the reply
            fn_name = part["functionCall"]["name"]
            fn_responses.append(
                {
                    "functionResponse": {
                        "name": fn_name,
                        "response": {"result": results_by_id[id(part)]},
                    }
                }
            )
        current.append({"role": "user", "parts": fn_responses})
    return "", False, current


async def _run_coder(session, contents, tool_executor) -> str:
    """Auto-continuing wrapper — no more 'ask again to continue' dead ends."""
    current = contents
    for batch in range(MAX_CODER_BATCHES):
        text, done, current = await _call_with_tools_once(
            session, _keys_for_role(2), current, tool_executor, CODER_SYSTEM
        )
        if done:
            return text or "*(done, no summary returned)*"
        current.append(
            {
                "role": "user",
                "parts": [
                    {
                        "text": "Continue exactly where you left off — don't repeat work already done, "
                        "just keep going until finished, then give your final summary."
                    }
                ],
            }
        )
    return "*(Stopped after extended effort across multiple batches — the task may be bigger than expected. Ask me to continue and I'll pick up where I left off.)*"


def _split_message(text: str, limit: int = 1990) -> list[str]:
    if len(text) <= limit:
        return [text]
    chunks, current, length = [], [], 0
    for line in text.splitlines(keepends=True):
        if length + len(line) > limit and current:
            chunks.append("".join(current))
            current, length = [], 0
        current.append(line)
        length += len(line)
    if current:
        chunks.append("".join(current))
    return chunks or [""]


def _format_diff_blocks(diffs: list[dict], limit: int = 1800) -> list[str]:
    """Turn collected diffs into ```diff fenced messages, Discord colors +/- automatically."""
    blocks = []
    for d in diffs:
        text = d["diff"].strip()
        if not text:
            continue
        header = f"**{d['action']}** → `{d['path']}`\n"
        body = text if len(text) <= limit else text[:limit] + "\n… (truncated)"
        blocks.append(f"{header}```diff\n{body}\n```")
    return blocks


def _load_config() -> dict:
    try:
        with open(CONFIG_FILE) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def _save_config(cfg: dict) -> None:
    with open(CONFIG_FILE, "w") as f:
        json.dump(cfg, f, indent=2)


# ── LIVE STATUS PANEL (single message, edited through phases) ────────────


class _StatusPanel:
    PHASE_EMOJI = {
        "thinker": "🧠",
        "designer": "🎨",
        "coder": "💻",
        "checker": "🔍",
        "ceo": "👔",
        "done": "✅",
        "error": "⚠️",
    }

    def __init__(self, message: discord.Message, instruction: str):
        self.message = message
        self.embed = discord.Embed(
            title="🤖 Dev Agent Pipeline", color=discord.Color.blurple()
        )
        self.embed.add_field(name="Task", value=instruction[:1000], inline=False)
        self.embed.add_field(
            name="Status", value="🧠 Thinker is breaking this down…", inline=False
        )
        self._last_edit = 0.0
        self._edit_lock = asyncio.Lock()

    async def update(self, phase: str, detail: str = "", force: bool = False) -> None:
        emoji = self.PHASE_EMOJI.get(phase, "🔧")
        text = f"{emoji} {detail}" if detail else emoji
        self.embed.set_field_at(
            1, name="Status", value=text[:1000] or "…", inline=False
        )

        # Coalesce rapid-fire updates (now common since read-only tool
        # calls run concurrently and can finish within milliseconds of
        # each other) so we don't hammer Discord's message-edit rate limit.
        now = time.monotonic()
        if not force and (now - self._last_edit) < PANEL_MIN_EDIT_INTERVAL:
            return

        async with self._edit_lock:
            now = time.monotonic()
            if not force and (now - self._last_edit) < PANEL_MIN_EDIT_INTERVAL:
                return
            self._last_edit = now
            try:
                await self.message.edit(embed=self.embed)
            except discord.HTTPException:
                pass

    async def finish(self, ok: bool = True) -> None:
        self.embed.color = discord.Color.green() if ok else discord.Color.red()
        self.embed.set_field_at(
            1,
            name="Status",
            value="✅ Done — see report below" if ok else "⚠️ Failed",
            inline=False,
        )
        async with self._edit_lock:
            self._last_edit = time.monotonic()
            try:
                await self.message.edit(embed=self.embed)
            except discord.HTTPException:
                pass


# ── COG ────────────────────────────────────────────────────────────────


class DevAgent(commands.Cog):
    """Owner/authorized-only autonomous coding agent, run as a 5-role pipeline."""

    def __init__(self, client: commands.Bot):
        self.client = client
        self._cfg = _load_config()
        self._cfg.setdefault("authorized_users", sorted(DEFAULT_ADMIN_IDS))
        _save_config(self._cfg)
        self._session: aiohttp.ClientSession | None = None

    async def cog_load(self):
        self._session = aiohttp.ClientSession()

    async def cog_unload(self):
        if self._session and not self._session.closed:
            await self._session.close()

    @property
    def _sess(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
        return self._session

    def _is_owner(self, user_id: int) -> bool:
        return user_id == SUPERUSER_ID

    def _is_authorized(self, user_id: int) -> bool:
        return user_id == SUPERUSER_ID or user_id in self._cfg.get(
            "authorized_users", []
        )

    async def _execute_tool(self, name: str, args: dict, diffs: list) -> str:
        try:
            if name == "list_dir":
                return await asyncio.to_thread(_t_list_dir, args.get("path", "."))
            if name == "read_file":
                return await asyncio.to_thread(
                    _t_read_file,
                    args["path"],
                    args.get("start_line", 1),
                    args.get("end_line"),
                )
            if name == "search_code":
                return await asyncio.to_thread(_t_search_code, args["query"])
            if name == "replace_lines":
                msg, diff = await asyncio.to_thread(
                    _t_replace_lines,
                    args["path"],
                    args["start_line"],
                    args["end_line"],
                    args["new_content"],
                    args.get("reason", "(no reason given)"),
                )
                if diff:
                    diffs.append(
                        {"path": args["path"], "action": "replace_lines", "diff": diff}
                    )
                return msg
            if name == "create_file":
                msg, diff = await asyncio.to_thread(
                    _t_create_file,
                    args["path"],
                    args["content"],
                    args.get("reason", "(no reason given)"),
                    args.get("overwrite", False),
                )
                if diff:
                    diffs.append(
                        {"path": args["path"], "action": "create_file", "diff": diff}
                    )
                return msg
            if name == "append_file":
                msg, diff = await asyncio.to_thread(
                    _t_append_file,
                    args["path"],
                    args["content"],
                    args.get("reason", "(no reason given)"),
                )
                if diff:
                    diffs.append(
                        {"path": args["path"], "action": "append_file", "diff": diff}
                    )
                return msg
            if name == "delete_file":
                msg, diff = await asyncio.to_thread(
                    _t_delete_file,
                    args["path"],
                    args.get("reason", "(no reason given)"),
                )
                if diff:
                    diffs.append(
                        {"path": args["path"], "action": "delete_file", "diff": diff}
                    )
                return msg
            if name == "reload_cog":
                cog_name = args["cog_name"].removesuffix(".py")
                ext = f"cogs.{cog_name}"
                try:
                    if ext in self.client.extensions:
                        await self.client.reload_extension(ext)
                        verb = "Reloaded"
                    else:
                        await self.client.load_extension(ext)
                        verb = "Loaded"
                    await self.client.tree.sync()
                    _log("reload_cog", cog_name, "auto-reload after edit")
                    return f"{verb} cogs.{cog_name} and re-synced commands."
                except Exception as exc:
                    return f"Failed to reload {cog_name}: {exc}"
            if name == "restart_bot":
                _log("restart_bot", "main.py", "agent-triggered restart")
                asyncio.get_event_loop().call_later(1.0, self._do_restart)
                return "Restarting the bot process now — back in a few seconds."
            if name == "list_backups":
                return await asyncio.to_thread(_t_list_backups, args.get("path"))
            return f"Unknown tool: {name}"
        except AgentError as exc:
            return f"Blocked: {exc}"
        except KeyError as exc:
            return f"Missing required argument: {exc}"
        except Exception as exc:
            return f"Tool error: {exc}"

    def _do_restart(self):
        os.execv(sys.executable, [sys.executable] + sys.argv)

    # ── the pipeline itself ──────────────────────────────────────────────

    async def _run_pipeline(
        self, instruction: str, panel: _StatusPanel
    ) -> tuple[str, list[dict]]:
        session = self._sess
        diffs: list[dict] = []

        # 1. Thinker
        await panel.update("thinker", "Thinker is breaking this down…", force=True)
        plan = await _plain_call(session, 0, THINKER_SYSTEM, instruction)

        # 2. Designer
        await panel.update("designer", "Designer is drafting the approach…", force=True)
        design = await _plain_call(
            session,
            1,
            DESIGNER_SYSTEM,
            f"Task: {instruction}\n\nThinker's plan:\n{plan}",
        )

        # 3. Coder (the only tool-using stage)
        await panel.update("coder", "Coder is starting…", force=True)

        async def tool_exec(name: str, args: dict) -> str:
            label = args.get("path") or args.get("cog_name") or args.get("query") or ""
            await panel.update("coder", f"Coder: `{name}` {label}"[:200])
            return await self._execute_tool(name, args, diffs)

        coder_prompt = (
            f"Task: {instruction}\n\n[Plan — Thinker]\n{plan}\n\n[Design — Designer]\n{design}\n\n"
            "Implement this now using your tools."
        )
        coder_contents = [{"role": "user", "parts": [{"text": coder_prompt}]}]
        coder_summary = await _run_coder(session, coder_contents, tool_exec)

        # 4. Checker
        checker_verdict = "SKIPPED (no file changes were made)."
        if diffs:
            await panel.update(
                "checker", "Checker is reviewing the changes…", force=True
            )
            diff_preview = "\n\n".join(d["diff"][:1200] for d in diffs)[:6000]
            checker_input = (
                f"Original instruction: {instruction}\n\nCoder's summary: {coder_summary}\n\n"
                f"Diffs:\n{diff_preview}\n\nReview this."
            )
            checker_verdict = await _plain_call(
                session, 3, CHECKER_SYSTEM, checker_input, temperature=0.2
            )

            if checker_verdict.strip().upper().startswith("ISSUES"):
                await panel.update(
                    "coder", "Checker found issues — Coder is fixing them…", force=True
                )
                fix_prompt = (
                    f"The checker flagged issues with your last change:\n{checker_verdict}\n\n"
                    f"Fix them now using your tools. Original task: {instruction}"
                )
                fix_contents = [{"role": "user", "parts": [{"text": fix_prompt}]}]
                fix_summary = await _run_coder(session, fix_contents, tool_exec)
                coder_summary += f"\n\n[Fix pass after Checker feedback]\n{fix_summary}"

        # 5. CEO
        await panel.update("ceo", "CEO is finalizing the report…", force=True)
        ceo_input = (
            f"Instruction: {instruction}\n\nCoder summary: {coder_summary}\n\n"
            f"Checker verdict: {checker_verdict}\n\nWrite the final report."
        )
        final_report = await _plain_call(
            session, 4, CEO_SYSTEM, ceo_input, temperature=0.4
        )

        return final_report or coder_summary, diffs

    async def _run_agent(self, instruction: str, panel: _StatusPanel, respond) -> None:
        try:
            final_report, diffs = await self._run_pipeline(instruction, panel)
        except AgentError as exc:
            await panel.finish(ok=False)
            await respond(f"⚠️ Pipeline unavailable: `{exc}`")
            return
        except Exception as exc:
            await panel.finish(ok=False)
            await respond(f"⚠️ Unexpected error: `{exc}`")
            return

        await panel.finish(ok=True)
        for chunk in _split_message(
            final_report.strip() or "*(done, no summary returned)*"
        ):
            await respond(chunk)
        for block in _format_diff_blocks(diffs):
            await respond(block)

    # ── slash commands ────────────────────────────────────────────────

    @app_commands.command(
        name="agent",
        description="Give the coding agent an instruction. (Authorized users only)",
    )
    @app_commands.describe(
        instruction="What do you want the agent to build/fix/change?"
    )
    async def agent(self, interaction: discord.Interaction, instruction: str):
        if not self._is_authorized(interaction.user.id):
            return await interaction.response.send_message(
                "🚫 Not authorized to use the agent.", ephemeral=True
            )
        await interaction.response.defer()

        initial_embed = discord.Embed(
            title="🤖 Dev Agent Pipeline", color=discord.Color.blurple()
        )
        initial_embed.add_field(name="Task", value=instruction[:1000], inline=False)
        initial_embed.add_field(
            name="Status", value="🧠 Thinker is breaking this down…", inline=False
        )
        status_msg = await interaction.followup.send(embed=initial_embed, wait=True)
        panel = _StatusPanel(status_msg, instruction)

        async def respond(text: str):
            await interaction.followup.send(text)

        await self._run_agent(instruction, panel, respond)

    @app_commands.command(
        name="set_agent_channel",
        description="[Owner only] Set/clear the natural-language agent channel.",
    )
    async def set_agent_channel(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel | None = None,
    ):
        if not self._is_owner(interaction.user.id):
            return await interaction.response.send_message(
                "🚫 Owner only.", ephemeral=True
            )
        if channel is None:
            self._cfg.pop("agent_channel", None)
            _save_config(self._cfg)
            return await interaction.response.send_message(
                "✅ Agent channel cleared.", ephemeral=True
            )
        self._cfg["agent_channel"] = channel.id
        _save_config(self._cfg)
        await interaction.response.send_message(
            f"✅ Agent will now respond to authorized users' plain messages in {channel.mention}.",
            ephemeral=True,
        )

    @app_commands.command(
        name="admin_add",
        description="[Owner only] Authorize someone else to use the /agent coding assistant.",
    )
    async def admin_add(self, interaction: discord.Interaction, user: discord.User):
        if not self._is_owner(interaction.user.id):
            return await interaction.response.send_message(
                "🚫 Owner only — only you can add new agent admins.", ephemeral=True
            )
        users = set(self._cfg.get("authorized_users", []))
        if user.id in users:
            return await interaction.response.send_message(
                f"{user.mention} already has agent access.", ephemeral=True
            )
        users.add(user.id)
        self._cfg["authorized_users"] = sorted(users)
        _save_config(self._cfg)
        await interaction.response.send_message(
            f"✅ {user.mention} can now use `/agent` and the dev channel (if set).",
            ephemeral=True,
        )

    @app_commands.command(
        name="admin_remove",
        description="[Owner only] Revoke someone's access to the /agent coding assistant.",
    )
    async def admin_remove(self, interaction: discord.Interaction, user: discord.User):
        if not self._is_owner(interaction.user.id):
            return await interaction.response.send_message(
                "🚫 Owner only.", ephemeral=True
            )
        if user.id == SUPERUSER_ID:
            return await interaction.response.send_message(
                "Can't remove the owner.", ephemeral=True
            )
        users = set(self._cfg.get("authorized_users", []))
        if user.id not in users:
            return await interaction.response.send_message(
                f"{user.mention} wasn't authorized anyway.", ephemeral=True
            )
        users.discard(user.id)
        self._cfg["authorized_users"] = sorted(users)
        _save_config(self._cfg)
        await interaction.response.send_message(
            f"🗑️ Revoked {user.mention}'s agent access.", ephemeral=True
        )

    @app_commands.command(
        name="admin_list",
        description="List everyone authorized to use the /agent coding assistant.",
    )
    async def admin_list(self, interaction: discord.Interaction):
        if not self._is_authorized(interaction.user.id):
            return await interaction.response.send_message(
                "🚫 Not authorized.", ephemeral=True
            )
        ids = sorted(set(self._cfg.get("authorized_users", [])) | {SUPERUSER_ID})
        lines = [
            f"<@{uid}>{' (owner)' if uid == SUPERUSER_ID else ''} — `{uid}`"
            for uid in ids
        ]
        embed = discord.Embed(
            title="🔑 Agent-Authorized Users",
            description="\n".join(lines),
            color=discord.Color.blurple(),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(
        name="agent_log",
        description="Show the recent agent change log. (Authorized users only)",
    )
    async def agent_log(self, interaction: discord.Interaction):
        if not self._is_authorized(interaction.user.id):
            return await interaction.response.send_message(
                "🚫 Not authorized.", ephemeral=True
            )
        if not os.path.exists(LOG_FILE):
            return await interaction.response.send_message(
                "No changes logged yet.", ephemeral=True
            )
        with open(LOG_FILE) as f:
            lines = f.readlines()[-25:]
        text = "".join(lines) or "(empty)"
        embed = discord.Embed(
            title="🧾 Agent Change Log (last 25)",
            description=text[:4000],
            color=discord.Color.orange(),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(
        name="agent_backups", description="List saved backups. (Authorized users only)"
    )
    async def agent_backups(
        self, interaction: discord.Interaction, path: str | None = None
    ):
        if not self._is_authorized(interaction.user.id):
            return await interaction.response.send_message(
                "🚫 Not authorized.", ephemeral=True
            )
        result = await asyncio.to_thread(_t_list_backups, path)
        await interaction.response.send_message(
            f"```\n{result[:1900]}\n```", ephemeral=True
        )

    @app_commands.command(
        name="agent_rollback",
        description="[Owner only] Restore a file from a specific backup.",
    )
    async def agent_rollback(
        self, interaction: discord.Interaction, path: str, backup_filename: str
    ):
        if not self._is_owner(interaction.user.id):
            return await interaction.response.send_message(
                "🚫 Owner only.", ephemeral=True
            )
        await interaction.response.defer(ephemeral=True)
        try:
            abs_path = _safe_path(path)
            src = os.path.join(BACKUP_DIR, backup_filename)
            if not os.path.isfile(src):
                return await interaction.followup.send(
                    "Backup file not found.", ephemeral=True
                )
            _backup(abs_path)
            shutil.copy2(src, abs_path)
            _log("rollback", path, f"restored from {backup_filename}")
            await interaction.followup.send(
                f"✅ Restored `{path}` from `{backup_filename}`.", ephemeral=True
            )
        except AgentError as exc:
            await interaction.followup.send(f"Blocked: {exc}", ephemeral=True)

    # ── natural-language trigger in the designated channel ──────────────

    @commands.Cog.listener()
    async def on_message(self, msg: discord.Message):
        if msg.author.bot or not msg.guild:
            return
        if not self._is_authorized(msg.author.id):
            return
        ch_id = self._cfg.get("agent_channel")
        if not ch_id or msg.channel.id != ch_id:
            return
        if msg.content.startswith("/"):
            return
        instruction = msg.content.strip()
        if not instruction:
            return

        initial_embed = discord.Embed(
            title="🤖 Dev Agent Pipeline", color=discord.Color.blurple()
        )
        initial_embed.add_field(name="Task", value=instruction[:1000], inline=False)
        initial_embed.add_field(
            name="Status", value="🧠 Thinker is breaking this down…", inline=False
        )
        status_msg = await msg.channel.send(embed=initial_embed)
        panel = _StatusPanel(status_msg, instruction)

        async def respond(text: str):
            await msg.channel.send(text)

        async with msg.channel.typing():
            await self._run_agent(instruction, panel, respond)


async def setup(client: commands.Bot):
    await client.add_cog(DevAgent(client))
