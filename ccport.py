#!/usr/bin/env python3
"""ccport: copy a Claude Code session into pi or opencode, so that agent can continue it.

Responsibility: read a Claude Code transcript (~/.claude/projects/<dir>/<uuid>.jsonl)
and write the same conversation, user and assistant text only, as:
- pi: a v3 session file in ~/.pi/agent/sessions/--<cwd>--/ (pi docs/session-format.md)
- opencode: an `opencode export`-shaped JSON, loaded with `opencode import`
  (opencode src/cli/cmd/import.ts, src/session/index.ts, src/session/message-v2.ts)

Why text only: tool calls and tool results are ~95% of a long Claude Code
transcript (a 56 MB file held ~45k tokens of text). Dropping them lets the full
conversation fit in the new model's context. Thinking blocks are dropped too,
because their signatures are only valid for the provider that made them.

Constraints:
- Claude Code compaction leaves the pre-compaction records in the file, so a
  linear read gives the full history; the compact summary itself is skipped.
- Consecutive same-role messages are merged, because many providers reject two
  user or two assistant messages in a row.
- `opencode import` binds the session to the project of its working directory,
  so it runs with cwd set to the Claude session's cwd.
- opencode orders messages and parts by ID, so IDs are made with opencode's own
  scheme: 48-bit (ms * 0x1000 + counter) in hex, plus random base62.
- Zero dependencies. Tests: test_ccport.py.
"""

__version__ = "0.1.0"

import argparse
import glob
import json
import os
import random
import re
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timezone

CLAUDE_PROJECTS = os.path.expanduser("~/.claude/projects")
PI_SESSIONS = os.path.expanduser("~/.pi/agent/sessions")
OPENCODE_CONFIG = os.path.expanduser("~/.config/opencode/opencode.json")
OPENCODE_STATE_MODEL = os.path.expanduser("~/.local/state/opencode/model.json")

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


# ---------- pi ----------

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


def port_pi(turns, cwd, title, model, out):
    now_iso = datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    sid = str(uuid.uuid4())
    out = out or os.path.join(PI_SESSIONS, pi_dir_for(cwd),
                              now_iso.replace(":", "-").replace(".", "-") + f"_{sid}.jsonl")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w") as f:
        for e in build_pi(turns, cwd, title, model, sid, now_iso):
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    return out, f"cd {cwd} && pi --session {out}"


# ---------- opencode ----------

class OpencodeIds:
    """opencode Identifier.create: monotonic within one ms, descending IDs bit-inverted."""
    B62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"

    def __init__(self):
        self.last, self.counter = 0, 0

    def make(self, prefix, ms, descending=False):
        if ms != self.last:
            self.last, self.counter = ms, 0
        self.counter += 1
        n = ms * 0x1000 + self.counter
        if descending:
            n = ~n
        n &= (1 << 48) - 1
        return f"{prefix}_{n:012x}" + "".join(random.choice(self.B62) for _ in range(14))


def opencode_model(arg):
    """Model for the imported session: --model, else `model` in opencode.json,
    else the most recent model in opencode's state file (what the TUI would pick)."""
    if arg:
        if "/" not in arg:
            sys.exit("ccport: --model must be provider/model")
        provider, model = arg.split("/", 1)
        return provider, model
    if os.path.isfile(OPENCODE_CONFIG):
        with open(OPENCODE_CONFIG) as f:
            spec = json.load(f).get("model")
        if spec and "/" in spec:
            provider, model = spec.split("/", 1)
            return provider, model
    if os.path.isfile(OPENCODE_STATE_MODEL):
        with open(OPENCODE_STATE_MODEL) as f:
            recent = json.load(f).get("recent") or []
        if recent:
            return recent[0]["providerID"], recent[0]["modelID"]
    sys.exit("ccport: no opencode model found; pass --model provider/model")


def build_opencode(turns, cwd, title, provider, model, version, now_ms):
    """Return the `opencode export` JSON. User and assistant messages alternate."""
    ids = OpencodeIds()
    sid = ids.make("ses", now_ms, descending=True)
    first_ms = to_ms(turns[0][2])
    info = {"id": sid, "slug": "ccport", "projectID": "global", "directory": cwd,
            "title": title or "Imported from Claude Code", "version": version,
            "time": {"created": first_ms, "updated": now_ms}}
    messages, last_user, last_ms = [], None, 0
    for role, text, ts in turns:
        # Keep time strictly ascending, as message IDs are built from it.
        ms = max(to_ms(ts), last_ms + 1)
        last_ms = ms
        mid = ids.make("msg", ms)
        if role == "user":
            m = {"id": mid, "sessionID": sid, "role": "user", "time": {"created": ms},
                 "agent": "build", "model": {"providerID": provider, "modelID": model}}
            last_user = mid
        else:
            if last_user is None:  # opencode needs a user message to parent each assistant one
                continue
            m = {"id": mid, "sessionID": sid, "role": "assistant", "parentID": last_user,
                 "time": {"created": ms, "completed": ms}, "modelID": model, "providerID": provider,
                 "mode": "build", "agent": "build", "path": {"cwd": cwd, "root": cwd}, "cost": 0,
                 "tokens": {"input": 0, "output": 0, "reasoning": 0, "cache": {"read": 0, "write": 0}},
                 "finish": "stop"}
        part = {"id": ids.make("prt", ms), "sessionID": sid, "messageID": mid, "type": "text", "text": text}
        messages.append({"info": m, "parts": [part]})
    return {"info": info, "messages": messages}


def port_opencode(turns, cwd, title, model_arg, out):
    provider, model = opencode_model(model_arg)
    version = subprocess.run(["opencode", "--version"], capture_output=True, text=True).stdout.strip()
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
    data = build_opencode(turns, cwd, title, provider, model, version or "0.0.0", now_ms)
    sid = data["info"]["id"]
    if out:
        with open(out, "w") as f:
            json.dump(data, f, ensure_ascii=False)
        return out, f"cd {cwd} && opencode import {out} && opencode -s {sid}"
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
        json.dump(data, f, ensure_ascii=False)
    try:
        r = subprocess.run(["opencode", "import", f.name], cwd=cwd, capture_output=True, text=True)
    finally:
        os.unlink(f.name)
    if r.returncode != 0 or "Imported session" not in r.stdout:
        sys.exit(f"ccport: opencode import failed:\n{r.stdout}{r.stderr}")
    return f"opencode session {sid}", f"cd {cwd} && opencode -s {sid}"


def main(argv=None):
    p = argparse.ArgumentParser(description="Copy a Claude Code session into pi or opencode (text only).")
    p.add_argument("--version", action="version", version=f"ccport {__version__}")
    p.add_argument("target", choices=["pi", "opencode"], help="agent that continues the session")
    p.add_argument("session", help="Claude Code session id or .jsonl path")
    p.add_argument("-o", "--out", help="write the file here; for opencode this skips the import")
    p.add_argument("--model", help="opencode only: provider/model; default is opencode's configured or last used model")
    a = p.parse_args(argv)

    src = find_session(a.session)
    with open(src) as f:
        turns, cwd, title, model = read_claude(f)
    if not turns:
        sys.exit(f"ccport: no user or assistant text in {src}")
    cwd = cwd or os.getcwd()

    if a.target == "pi":
        where, cmd = port_pi(turns, cwd, title, model, a.out)
    else:
        where, cmd = port_opencode(turns, cwd, title, a.model, a.out)

    chars = sum(len(t) for _, t, _ in turns)
    print(f"{len(turns)} messages, ~{chars // 4} tokens -> {where}", file=sys.stderr)
    print(cmd)


if __name__ == "__main__":
    main()
