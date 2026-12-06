# ccport

Continue a Claude Code session in [pi](https://github.com/earendil-works/pi) or [opencode](https://github.com/sst/opencode). ccport copies the conversation text of a Claude Code session into the other agent's session format, so you can pick up where you stopped with a different model.

```
$ ccport opencode 0682b9af-051c-4818-abca-ec3f3ef8a212
154 messages, ~47422 tokens -> opencode session ses_db30801c0ffe8Tp3a1TN3qhq8f
cd /Users/me/Code/game && opencode -s ses_db30801c0ffe8Tp3a1TN3qhq8f
```

## Setup

```
brew install ekinertac/tap/ccport
```

Without Homebrew: download `ccport.py` to a folder on your PATH as `ccport` and make it executable. Needs Python 3.9+. No other dependencies.

## Usage

```
ccport pi <session-id-or-path>
ccport opencode <session-id-or-path> [--model provider/model]
```

The session id is the Claude Code session UUID, the file name under `~/.claude/projects/<project>/`. A path to the `.jsonl` file also works.

- `pi`: writes a session file to `~/.pi/agent/sessions/` and prints the `pi --session` command to open it.
- `opencode`: runs `opencode import` in the session's directory and prints the `opencode -s` command. The model is `--model`, else `model` in `opencode.json`, else the model you used last in opencode.
- `-o FILE`: write the file and stop. For opencode this skips the import.

ccport only reads the Claude Code session. It never changes it.

## What gets copied

Only the user and assistant text. In a long session, tool calls and tool results are most of the file: one 56 MB session held about 45k tokens of text. Without them, the full conversation fits in the new model's context.

Dropped:

- Tool calls and tool results. The new model sees what was said about files and commands, not their contents or output. It can read the files again itself.
- Thinking blocks. Their signatures are only valid for the provider that made them.
- Images. Each becomes the text `[image omitted]`.
- Skill text, system reminders, slash commands and interrupt markers.

Compacted sessions are copied in full. Claude Code keeps the records from before a compaction in the file, and ccport reads all of them.

## Limitations

- The session formats are not public APIs. Tested with Claude Code 2.1, pi 1.5.2 and opencode 1.19. A new version of any of them can break ccport.
- Claude Code subagent (sidechain) messages are skipped.
- The copy is one-way. Nothing goes back to Claude Code.

## Tests

```
python3 -m unittest test_ccport.py
```

## License

MIT
