# standalone_chat.py

A private, single-file terminal chat client for talking to LLMs.

No agent framework, no session database, no memory writes, no telemetry.
You type, the model answers, the conversation exists only in your terminal
and in any file you choose to save it to.

Built for people who want a polished `hermes chat`-style interface without
the orchestration layer.

## Features

- **Streaming output** — tokens appear live as the model generates them
- **Spinner with elapsed time** while the model thinks
- **Token rate** shown after each response (`tok/s`)
- **Word wrap** to your terminal width
- **Markdown rendering** — bold, italic, headers, code blocks, lists, links
- **Color themes** — default, monochrome, solarized, matrix
- **Switch provider or model mid-conversation**
- **Save conversation** to a markdown file
- **Copy last reply** to system clipboard
- **Readline history** — up/down arrows, tab completion
- **No third-party dependencies** — Python 3.8+ stdlib only

## Screenshot (in your head)

```
  ● minimax:MiniMax-M3
  Unit-7 stood alone in the abandoned garden, its optical sensors
  dimming as the last of its solar reserves flickered out.
  ────────────────────────────────────────────────────────────
  72↓  190↑  9.35s  20.3 tok/s
```

The spinner is a braille animation: `⠋ ⠙ ⠹ ⠸ ⠼ ⠴ ⠦ ⠧ ⠇ ⠏`.

## Install

```bash
# Requires Python 3.8+. No pip install needed.
curl -O https://raw.githubusercontent.com/christalent/standalone_chat/main/standalone_chat.py
chmod +x standalone_chat.py
./standalone_chat.py
```

Or clone the repo:

```bash
git clone https://github.com/christalent/standalone_chat.git
cd standalone_chat
./standalone_chat.py
```

## Configuration

API keys are read from environment variables. The script auto-loads
`~/.hermes/.env` if it exists (so it works alongside existing setups
that use that file), or you can export the variables directly.

| Provider  | Env var               | Notes                                    |
|-----------|-----------------------|------------------------------------------|
| MiniMax   | `MINIMAX_API_KEY`     | Anthropic-compatible API                 |
| Anthropic | `ANTHROPIC_API_KEY`   | First-party Anthropic                    |
| OpenAI    | `OPENAI_API_KEY`      | First-party OpenAI                       |
| Ollama    | (none — local)        | Set `OLLAMA_HOST` if not on localhost    |

Example:

```bash
export MINIMAX_API_KEY="your-key-here"
export ANTHROPIC_API_KEY="..."
./standalone_chat.py
```

The script starts by asking you to pick a provider and a model. It then
drops you into a chat loop. Providers without a configured key are
marked `[no key]` in the menu.

## Commands

| Command        | What it does                                          |
|----------------|-------------------------------------------------------|
| `/help`        | show this command list                                |
| `/quit`        | exit (also `/exit`, `/q`, Ctrl-D, Ctrl-C)             |
| `/clear`       | reset conversation history                            |
| `/history`     | show turn count and last 6 messages                   |
| `/system <text>` | set or replace the system prompt                    |
| `/model`       | switch model (uses arrow-key menu on a TTY)           |
| `/provider`    | switch provider                                       |
| `/usage`       | show last call's tokens + latency                     |
| `/theme`       | switch color theme                                    |
| `/save [file]` | save conversation to a markdown file (default: `~/chat-<ts>.md`) |
| `/copy`        | copy last reply to clipboard (xclip/xsel/pbcopy/wl-copy) |
| `/multiline`   | enter multi-line input (Ctrl-D on empty line to send) |

## Keyboard shortcuts

- `↑` / `↓` — recall command history
- `Tab` — complete slash command names
- `Ctrl-C` — exit
- `Ctrl-D` — exit (or send multiline buffer if inside `/multiline`)

When the model menu is open, you can navigate with arrow keys, jump
to a number (`1`–`9`), or press `q` to cancel.

## Themes

Four themes are bundled:

- `default` — magenta accent, colored by provider
- `monochrome` — bold/dim only, terminal-native
- `solarized` — warm palette inspired by the Solarized theme
- `matrix` — green-on-green Matrix-style

Switch at runtime with `/theme`.

## How it works

The script is one file, ~1000 lines, stdlib only.

- **Streaming** uses `urllib.request.urlopen` chunk-by-chunk, parsing
  Anthropic-style SSE (`event: content_block_delta` → `text_delta`)
  and OpenAI-style SSE (`choices[0].delta.content`).
- **Spinner** is a `threading.Thread` writing a 100ms braille-frame
  status line via `\r` carriage returns. The streaming callback
  stops it on the first token.
- **Markdown rendering** uses regex patterns applied after the
  stream completes (so bold/italic/code spans don't split across
  tokens). Applied to `/save` output and `/history` previews.
- **Readline** handles history persistence and tab completion for
  slash commands.

## What this script does NOT do

- No session database — exit and the conversation is gone (unless you `/save`d it)
- No memory writes — nothing is added to any agent's persistent memory
- No telemetry — no analytics, no error reporting, no remote logging
- No multi-agent orchestration — one user, one model, one conversation
- No tool use — it's just chat. If you want tool-calling, use a full agent

## Why does this exist?

Some conversations shouldn't be tracked. Some should be ephemeral.
Some you want to test a model API without committing to a framework.
Some you want a clean terminal experience for thinking-out-loud work
without the rest of the agent harness getting in the way.

This is the "private" mode for talking to a model.

## License

MIT. Use it, fork it, ship it.

## Author

Chris Talent — https://github.com/christalent
