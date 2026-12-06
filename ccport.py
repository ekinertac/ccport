#!/usr/bin/env python3
"""ccport: copy a Claude Code session into a pi session, so pi can continue it.

Responsibility: read a Claude Code transcript (~/.claude/projects/<dir>/<uuid>.jsonl)
and write a pi v3 session file (~/.pi/agent/sessions/--<cwd>--/<ts>_<uuid>.jsonl)
that holds only the user and assistant text of the conversation.

Why text only: tool calls and tool results are ~95% of a long Claude Code
transcript (a 56 MB file held ~45k tokens of text). Dropping them lets the full
conversation fit in the new model's context. Thinking blocks are dropped too,
because their signatures are only valid for the provider that made them.

Constraints:
- Claude Code compaction leaves the pre-compaction records in the file, so a
  linear read gives the full history; the compact summary itself is skipped.
- Consecutive same-role messages are merged, because many providers reject two
  user or two assistant messages in a row.
- Zero dependencies. Tests: test_ccport.py. pi format: pi docs/session-format.md.
"""

import argparse
import glob
import json
import os
import re
import sys
import uuid
from datetime import datetime, timezone

CLAUDE_PROJECTS = os.path.expanduser("~/.claude/projects")
PI_SESSIONS = os.path.expanduser("~/.pi/agent/sessions")

REMINDER_RE = re.compile(r"<system-reminder>.*?</system-reminder>", re.S)
# User records the harness writes, not the person: slash commands, their output, interrupts.
HARNESS_PREFIXES = ("<command-name>", "<command-message>", "<local-command-", "[Request interrupted")

ZERO_USAGE = {
    "input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0, "totalTokens": 0,
    "cost": {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0, "total": 0},
}


def find_session(arg):
    """Accept a path or a session id; an id is looked up under ~/.claude/projects."""
    if os.path.isfile(arg):
        return arg
    hits = glob.glob(os.path.join(CLAUDE_PROJECTS, "*", arg + ".jsonl"))
    if not hits:
        sys.exit(f"ccport: no session file for {arg!r}")
    return hits[0]


def text_of(content):
    if isinstance(content, str):
        return content
    parts = []
    for b in content:
        if b.get("type") == "text":
            parts.append(b.get("text", ""))
        elif b.get("type") == "image":
            parts.append("[image omitted]")
    return "\n".join(parts)


def read_claude(lines):
    """Return (turns, cwd, title, model). turns = [(role, text, iso_timestamp)], merged by role."""
    turns, cwd, title, model = [], None, None, None
    for line in lines:
        line = line.strip()
        if not line:
            continue
        d = json.loads(line)
        if d.get("type") == "custom-title":
            title = d.get("customTitle") or title
            continue
        if d.get("type") not in ("user", "assistant"):
            continue
        if d.get("isMeta") or d.get("isSidechain") or d.get("isCompactSummary"):
            continue
        cwd = d.get("cwd") or cwd
        msg = d.get("message") or {}
        if d["type"] == "assistant" and msg.get("model") and msg["model"] != "<synthetic>":
            model = msg["model"]
        text = REMINDER_RE.sub("", text_of(msg.get("content", ""))).strip()
        if not text or (d["type"] == "user" and text.startswith(HARNESS_PREFIXES)):
            continue
        ts = d.get("timestamp") or datetime.now(timezone.utc).isoformat()
        if turns and turns[-1][0] == d["type"]:
            role, prev, _ = turns[-1]
            turns[-1] = (role, prev + "\n\n" + text, ts)
        else:
            turns.append((d["type"], text, ts))
    return turns, cwd, title, model


def to_ms(iso):
    return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp() * 1000)


def build_pi(turns, cwd, title, model, session_id, now_iso):
    """Return the pi session as a list of dicts, one per JSONL line."""
    out = [{"type": "session", "version": 3, "id": session_id, "timestamp": now_iso, "cwd": cwd}]
    parent = None
    for i, (role, text, ts) in enumerate(turns):
        eid = f"{i:08x}"
        if role == "user":
            m = {"role": "user", "content": [{"type": "text", "text": text}], "timestamp": to_ms(ts)}
        else:
            m = {"role": "assistant", "content": [{"type": "text", "text": text}],
                 "api": "anthropic-messages", "provider": "anthropic", "model": model or "unknown",
                 "usage": ZERO_USAGE, "stopReason": "stop", "timestamp": to_ms(ts)}
        out.append({"type": "message", "id": eid, "parentId": parent, "timestamp": ts, "message": m})
        parent = eid
    if title:
        out.append({"type": "session_info", "id": f"{len(turns):08x}", "parentId": parent,
                    "timestamp": now_iso, "name": title})
    return out


def pi_dir_for(cwd):
    # pi: drop the leading separator, replace / \ : with -, wrap in --.
    return "--" + re.sub(r"[/\\:]", "-", cwd.lstrip("/\\")) + "--"


def main(argv=None):
    p = argparse.ArgumentParser(description="Copy a Claude Code session into a pi session (text only).")
    p.add_argument("session", help="Claude Code session id or .jsonl path")
    p.add_argument("-o", "--out", help="write here instead of ~/.pi/agent/sessions")
    a = p.parse_args(argv)

    src = find_session(a.session)
    with open(src) as f:
        turns, cwd, title, model = read_claude(f)
    if not turns:
        sys.exit(f"ccport: no user or assistant text in {src}")
    cwd = cwd or os.getcwd()

    now = datetime.now(timezone.utc)
    now_iso = now.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    sid = str(uuid.uuid4())
    entries = build_pi(turns, cwd, title, model, sid, now_iso)

    out = a.out or os.path.join(PI_SESSIONS, pi_dir_for(cwd),
                                now_iso.replace(":", "-").replace(".", "-") + f"_{sid}.jsonl")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w") as f:
        for e in entries:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")

    chars = sum(len(t) for _, t, _ in turns)
    print(f"{len(turns)} messages, ~{chars // 4} tokens -> {out}", file=sys.stderr)
    print(f"cd {cwd} && pi --session {out}")


if __name__ == "__main__":
    main()
