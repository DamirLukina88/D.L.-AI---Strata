# Ray: setup and use

Installing this fork on your own PC, and how to use it from the browser, the terminal and the API.

[← Back to the README](../README.md)

## Install

1. **Install Strata itself** as upstream describes it in [docs/INSTALL.md](INSTALL.md) (on AMD, see also
   [docs/AMD_HIP.md](AMD_HIP.md)). Use `./setup.sh` on Linux and pick the Coder model.

2. **Create the secrets file** `~/.config/dl-ai/secrets.env` (mode 600). Nothing secret is stored in this
   repository:

   ```sh
   STRATA_API_KEY=<a long random string, e.g. python3 -c "import secrets; print(secrets.token_hex(24))">
   EXA_API_KEY=<your Exa key>                 # optional: web search
   CONTEXT7_API_KEY=<your Context7 key>       # optional: library docs
   DEEPSEEK_API_KEY=<your DeepSeek key>       # optional: the DeepSeek helper and the deepseek MCP server
   DEEPL_API_KEY=<your DeepL key>             # optional: translation
   HASS_URL=http://127.0.0.1:8123             # optional: Home Assistant smart home
   HASS_TOKEN=<your Long-Lived Access Token>  # optional: Home Assistant
   STRATA_CF_ACCESS_TEAM=<your Zero Trust team name>
   STRATA_CF_ACCESS_AUD=<the Access application's Audience tag>
   ```

   With a DeepSeek key, `python3 tools/deepseek_mcp.py --check` (the key in its environment) says whether DeepSeek
   answers and what the balance is, and `--models` what the account offers. The session daemon runs the same check
   at start and every 6 hours; `/status` shows its result on the DeepSeek line.

3. **Run the server and the session daemon as user services.** `tools/systemd/strata-server.service` runs the
   server (it reads the secrets file with `EnvironmentFile=%h/.config/dl-ai/secrets.env`; `strata.sh` start, stop,
   restart and logs go through it once installed; `STRATA_REMEMBER_MODEL=1` makes it start with the model picked last
   in the web app's menu, saved in `~/.local/state/strata/last-model.json`). Set the paths in both units to your checkout, then install them
   (the server's the same way as the session daemon's):

   ```sh
   cp tools/systemd/dl-ai-sessiond.service ~/.config/systemd/user/
   systemctl --user daemon-reload
   systemctl --user enable --now dl-ai-sessiond
   ```

   The template runs the daemon with the checkout's Python (`.venv`). Both units should carry `OOMPolicy=continue`
   and an `OOMScoreAdjust` (the engine's higher than the daemon's, so the kernel ends the engine first). 

3a. **Ray's settings per model.** Ray's `DL_*` settings (the thinking-level router, the edit-first watchdog's
   rounds, lean thinking, result caps, the DeepSeek helper ...) are read per model, so tuning one model leaves the
   others as they are. Copy the examples:

   ```bash
   mkdir -p ~/.config/dl-ai/models && cp -n tools/model-profiles/*.json ~/.config/dl-ai/models/
   ```

   `_default.json` holds settings for every model (`DL_MCP_ROUTER_MODE=rules`, `DL_ADVISOR=1`,
   `DL_ADVISOR_HELPER=antigravity,claude,deepseek`: the helper asks Google's `agy` first, then Anthropic's `claude`,
   both signed in by the user, and DeepSeek when both fail; `DL_ADVISOR_AUDITOR=claude`: Claude Opus audits Plan
   Mode's plan review and, once it passes, the final review);
   `<model name>.json` (the name the server's `/health` reports) goes over it. The Qwen profiles carry the values Ray
   was tuned with: `DL_EFFORT_ROUTER_MODE=hybrid` (rules first, then a Model2Vec classifier; `rules` without it),
   `DL_NUDGE_AT` 12, `DL_PATCH_AT` 18, lean thinking with 2 high rounds, 8000-character reads. Qwen4's adds
   settings that keep the top of the prompt the same for a whole conversation. Its template writes the thinking level
   and the tool list at the top of the prompt, and its engine reuses a cached prompt only while the next one extends
   it, so a change there made it read the whole conversation again (6 of 11 requests on 2026-12-06, 20-31K tokens,
   30-45 s each):
   - `DL_EFFORT_STICKY=1` with `DL_EFFORT_OFF_AT_END=1`: thinking off keeps the conversation's level as the first
     sentence and ends only the prompt with the template's off form (`chat_template_kwargs`
     `{"thinking_off_at_end": true}`, which the server takes for Qwen4 only), so small talk answers at once. A
     conversation starts at `DL_EFFORT_START` (low). A higher pick raises the level (one re-read); a lower one goes
     back down while the conversation is under `DL_EFFORT_DOWN_MAX_TOKENS` (8192, a few seconds to read again) and
     past that keeps the higher level with the lower pick's thinking budget. `DL_EFFORT_STICKY=1` alone keeps the
     level from going down and sends thinking off as a 256-token budget.
   - `DL_MCP_FIXED` (weather, homeassistant, phone, exa, fetch: the servers Ray called most), on from a
     conversation's start in that order and never turned off or pushed out by the tool cap; `DL_MCP_AUTO_ROUTE=0`
     (a message's words turn no server on; Ray's `mcp` tool and a prompt from the phone still do);
     `DL_MCP_IDLE_TURNS=0` (no server is turned off within a conversation, the browser's idle timer included).
   - `DL_SYSTEM_PROMPT_FROZEN=1`: the system prompt is built once per conversation and kept with the saved session; a
     new memory page, an AGENTS.md edit or a ticked plan line reaches Ray as a short `<memory_update>` note at the
     end of his next message. A mode, workspace or persona change, a compaction and a handoff build it again.

   - `DL_CONTEXT_TARGET=40000`: Qwen4 runs with a 131,072-token context, and a compaction or handoff keeps at most
     this many tokens (without it, 60% of the limit: 69K tokens, 90-120 s to read again). The limit is the context
     less `DL_CONTEXT_RESERVE` (16,000, kept for the reply and the handoff brief).
   - `DL_THINKING_BUDGET=16384`: one thinking budget for every level, in place of 1024 / 2048 / 4096. Qwen4 keeps its
     thinking in the conversation, and a round cut at its budget ends with the server's wrap-up sentence; later rounds
     copied that and filled their thinking with "hmm" until the cut came again (2026-12-06). `0` means no budget
     (the server's own limit). The coder keeps the tiers.

   `tools/q4_reuse_report.py` reads the server's log and shows, per request, how much of each prompt was reused and
   read again, with totals per day. A model with no file
   of its own gets the code's defaults plus `_default.json`. Ray checks the served model at the start of every
   request, so a model swap or an edited file takes effect on the next one; `/status` names the profile in use. An
   environment variable (a `DL_*` line in the unit, or one set for a test or benchmark) still goes over both files.

3b. **The shared memory store (optional, recommended).** Ray, Claude Code and Antigravity share one jj-versioned
   Markdown store. Install [jj](https://github.com/jj-vcs/jj), create a folder for it, write
   `~/.config/dl-ai/memory.json` as `{"root": "<that folder>"}` (optional keys: `jj_bin`, `max_digest_chars`) and run
   `python3 tools/dl_memory.py init --root <that folder>`. Without a store Ray falls back to the per-project
   `wiki/` folder. `RAY_MEMORY_DIR=off` turns the store off.

4. **Remote access (optional).** Create a Cloudflare Tunnel to `http://localhost:8080` with QUIC protocol. Add an Access application
   for its hostname, with a Bypass policy for `/v1/*` if API clients connect from outside. Copy the application's
   **Audience (AUD) tag** into `STRATA_CF_ACCESS_AUD`.

5. **Install the secret-scanning commit hook** in your clone:

   ```sh
   ln -sf ../../tools/pre-commit-scan-secrets.py .git/hooks/pre-commit
   ```

## Using it

- **Browser:** open the app (`http://127.0.0.1:8080` locally, or your tunnel hostname).
  - **Code:** Ray, the shared coding agent, with voice typing, read-aloud TTS, and workspace files (*Attach* adds an
    `@path` reference to the prompt). **Sessions** opens the saved conversations, and **New** starts a new one (the
    current one is saved). From 1,200 px wide, Code and Monitor or About sit side by side with a draggable divider.
  - **Monitor:** real-time GPU, VRAM, RAM, and KV cache monitoring.
- **Terminal:** run `python3 tools/dl_cli.py --attach` to join the shared session, and `/detach` to leave it
  running.
- **Commands** (in either client):

  | Command | What it does |
  | :--- | :--- |
  | `/plan`, `/act` | switch between plan mode and act mode |
  | `/yolo` | turn approvals off and enable infinite continuation |
  | `/continue` | continue execution of multi-turn assistant plans |
  | `/planfile <path>\|off` | attach a plan file the agent works from and ticks (`PLAN.md`) |
  | `/effort none\|low\|medium\|high\|auto` | this session's reasoning effort (`auto`, the default, picks per turn and escalates on tool failures; `/effort default` is auto) |
  | `/cd <path>` | change the project folder |
  | `/status`, `/health` | engine status, hardware health |
  | `/mcp`, `/mcp on\|off <server>` | list the MCP servers, turn one on or off |
  | `/mcp trust\|ask <server>` | stop or resume a server's approval card for this session (e.g. DeepSeek) |
  | `/speak` | read the latest assistant message aloud (the web app only) |
  | `/exa <query>`, `/context7 <library>` | web search, library docs |
  | `/diff`, `/secrets`, `/test` | review the diff, scan for secrets, run tests |
  | `/memory [search\|history\|diff\|undo\|lint\|digest\|backup] ...` | the shared memory store (`/wiki` is an alias) |
  | `/remember [global\|project] <fact>`, `/recall <words>` | save a fact to the store, search it |
  | `/handoff` | write the handoff brief now and reset the conversation to it |
  | `/schedule` | list, add or remove scheduled jobs |
  | `/save` | save the chat as Markdown |
  | `/clear`, `/new` | start a new conversation; the current one is saved (a prompt 10 minutes after the last turn does this by itself) |
  | `/sessions [words]` | saved conversations, newest first; words search titles and messages |
  | `/resume N`, `/delete N` | bring a saved conversation back, or remove it from the list |
  | `/rename [N] <title>` | name this conversation, or saved conversation N |
  | `/prompts` | this conversation's prompts, numbered |
  | `/queue [rm N\|clear]` | list or remove messages queued while Ray is working |
  | `/edit N <text>`, `/rewind N`, `/branch N [text]` | replace prompt N, go back to before it, or branch from before it |
  | `!<command>` | run a shell command |

- **API:** the server speaks the OpenAI and Anthropic APIs on `/v1` (`/v1/chat/completions`, `/v1/audio/transcriptions`). Send the key as `Authorization: Bearer`.

## Security

- **No secrets in the repository.** Keys live in `~/.config/dl-ai/secrets.env`, and the pre-commit hook blocks a
  commit that contains one. It also blocks added lines that carry this machine's home path, the folder the checkout
  sits in, or the profile's email address; it reads those at run time, so the hook names none of them.
- **What goes online.** The model and its thinking stay on the PC. Tools that use online services send those services
  what a task needs: web search, Proton Mail, Proton Drive, DeepL, DeepSeek, and lookups such as weather or
  Wikipedia. DeepSeek, which gets your text for cloud reasoning, asks on a card before every call unless you typed
  `/mcp trust deepseek` for the session.
- **Browser requests** need a valid Cloudflare Access token (signature, issuer, audience and expiry are checked)
  or the API key. Keys are never accepted in URLs.
- **The session daemon** listens only on a Unix socket in your runtime directory (mode 600).
- **Workspace file access** is confined to the workspace directory.


## Running the tests

`tools/run_tests.sh` runs every suite of this fork the way each needs it (no GPU, model or running server needed):
the server tests, the tools tests one module at a time, and the web app's Node tests; `--android` adds the Android
app's unit tests and lint. It prints one line per suite. The engine's C++ tests are ctest (see
[AMD_HIP.md](AMD_HIP.md)).
