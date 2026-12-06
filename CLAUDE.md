# ccport

Single-file, zero-dependency Python CLI. Copies a Claude Code session (user and assistant text only) into pi or opencode. Read the header of `ccport.py` first.

## Files

- `ccport.py`: the whole tool. `read_claude` parses Claude Code, `build_pi` and `build_opencode` write each target.
- `test_ccport.py`: unittest. Run `python3 -m unittest test_ccport.py test_release.py`.
- `release.py`: `./release.py X.Y.Z` sets `__version__`, tags, pushes, and bumps url and sha256 in `Formula/ccport.rb` of the `ekinertac/tap` Homebrew tap. Run it only when asked; it publishes.

## Rules

- Stdlib only. Users install by downloading one file.
- Output format and flags are public: `ccport <pi|opencode> <session>`, `-o`, `--model`. The last stdout line is the command to run, other messages go to stderr. Do not change these without a new flag.
- Every change gets a test. Test the target formats against the real agents too, not only unit tests: `pi --session <file> -p "..."` and `opencode run -s <id> "..."`. Delete test sessions you create in opencode (`opencode session delete <id>`).

## Format sources

The formats are not public APIs. Check them when an agent updates.

- Claude Code: `~/.claude/projects/<dir>/<uuid>.jsonl`. No docs; read a real file. Records of type `user`/`assistant` carry `message`; skip `isMeta`, `isSidechain`, `isCompactSummary`. Many other record types exist (`api-request-blob`, `attachment`, ...) and are ignored.
- pi: `docs/session-format.md` and `docs/message-types.md` in the pi npm package.
- opencode: `packages/opencode/src/cli/cmd/import.ts`, `src/session/index.ts` (Session.Info), `src/session/message-v2.ts` (messages and parts), `src/id/id.ts` (ID scheme). `import` binds the session to the project of its working directory.
