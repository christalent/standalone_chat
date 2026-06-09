#!/usr/bin/env python3
"""
standalone_chat.py — private CLI chat with a polished terminal feel.

No Hermes, no session logging, no memory writes. Just you and the model.

Features:
  • Streaming token output (SSE for Anthropic-style, chunked for OpenAI)
  • Markdown rendering (bold, italic, headers, code, lists, links)
  • ANSI color, boxes, prompt theming
  • Arrow-key menus (readline + raw tty)
  • /help, /model, /provider, /system, /clear, /history, /usage, /save, /copy, /multiline
  • Switch provider or model mid-conversation
  • Command history (↑/↓) and tab completion
  • /theme to switch color schemes
"""
import os
import sys
import json
import time
import atexit
import re
import readline
import urllib.request
import urllib.error
import termios
import tty
import select
import shutil

# ── LOAD API KEYS FROM ~/.hermes/.env ──────────────────────────────────────────
_hermes_env = os.path.expanduser("~/.hermes/.env")
if os.path.exists(_hermes_env):
    with open(_hermes_env) as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, _, v = line.partition("=")
                if v and k not in os.environ:
                    os.environ[k] = v

# ── ANSI HELPERS ──────────────────────────────────────────────────────────────
class C:
    RESET   = "\033[0m"
    BOLD    = "\033[1m"
    DIM     = "\033[2m"
    ITAL    = "\033[3m"
    UNDR    = "\033[4m"
    RED     = "\033[31m"
    GRN     = "\033[32m"
    YEL     = "\033[33m"
    BLU     = "\033[34m"
    MAG     = "\033[35m"
    CYN     = "\033[36m"
    WHT     = "\033[37m"
    BRED    = "\033[91m"
    BGRN    = "\033[92m"
    BYEL    = "\033[93m"
    BBLU    = "\033[94m"
    BMAG    = "\033[95m"
    BCYN    = "\033[96m"
    GRAY    = "\033[90m"

    # Backgrounds
    BG_BLU  = "\033[44m"
    BG_GRY  = "\033[100m"

def fg(n): return f"\033[38;5;{n}m"
def bg(n): return f"\033[48;5;{n}m"

# Themes — switchable at runtime via /theme
THEMES = {
    "default": {
        "user":   C.BGRN + C.BOLD,
        "model":  C.BBLU + C.BOLD,
        "label":  C.BOLD + C.BCYN,
        "dim":    C.GRAY,
        "rule":   C.GRAY,
        "accent": C.BCYN,
        "err":    C.RED,
        "ok":     C.BGRN,
        "rule_char": "─",
    },
    "monochrome": {
        "user":   C.BOLD,
        "model":  C.DIM + C.BOLD,
        "label":  C.BOLD,
        "dim":    C.DIM,
        "rule":   C.DIM,
        "accent": C.BOLD,
        "err":    C.BOLD,
        "ok":     C.BOLD,
        "rule_char": "─",
    },
    "solarized": {
        "user":   fg(33) + C.BOLD,    # orange
        "model":  fg(39) + C.BOLD,    # blue
        "label":  fg(136) + C.BOLD,   # yellow
        "dim":    fg(240),
        "rule":   fg(240),
        "accent": fg(136),
        "err":    fg(160),
        "ok":     fg(64),
        "rule_char": "─",
    },
    "matrix": {
        "user":   fg(82) + C.BOLD,
        "model":  fg(46) + C.BOLD,
        "label":  fg(118) + C.BOLD,
        "dim":    fg(22),
        "rule":   fg(22),
        "accent": fg(46),
        "err":    fg(196),
        "ok":     fg(46),
        "rule_char": "─",
    },
}

# Initialize theme to default
T = THEMES["default"]
THEME_NAMES = list(THEMES.keys())

NO_COLOR = not sys.stdout.isatty() or os.environ.get("NO_COLOR")
if NO_COLOR:
    for attr in dir(C):
        if not attr.startswith("_") and isinstance(getattr(C, attr), str):
            setattr(C, attr, "")
    fg = lambda n: ""
    bg = lambda n: ""
    # Keep rule_char as the literal character — it's not a color escape
    T = dict(THEMES["default"])
    for k in T:
        if k != "rule_char":
            T[k] = ""

def c(color, text):
    return f"{color}{text}{C.RESET}"

# ── PROVIDERS (real endpoints, real models) ───────────────────────────────────
PROVIDERS = {
    "minimax": {
        "label": "MiniMax (Anthropic-compatible)",
        "short": "minimax",
        "endpoint": "https://api.minimax.io/anthropic/v1/messages",
        "auth_header": "x-api-key",
        "env": "MINIMAX_API_KEY",
        "api_style": "anthropic",
        "stream": True,
        "models": ["MiniMax-M3", "MiniMax-M2.7"],
        "color": C.BMAG,
    },
    "anthropic": {
        "label": "Anthropic",
        "short": "anthropic",
        "endpoint": "https://api.anthropic.com/v1/messages",
        "auth_header": "x-api-key",
        "env": "ANTHROPIC_API_KEY",
        "api_style": "anthropic",
        "stream": True,
        "models": ["claude-3-5-sonnet-20241022", "claude-3-haiku-20240307"],
        "color": C.BYEL,
    },
    "openai": {
        "label": "OpenAI",
        "short": "openai",
        "endpoint": "https://api.openai.com/v1/chat/completions",
        "auth_header": "Authorization",
        "env": "OPENAI_API_KEY",
        "api_style": "openai",
        "stream": True,
        "models": ["gpt-4o", "gpt-4o-mini"],
        "color": C.BGRN,
    },
    "ollama": {
        "label": "Ollama (local)",
        "short": "ollama",
        "endpoint": "http://localhost:11434/v1/chat/completions",
        "auth_header": None,
        "env": None,
        "api_style": "openai",
        "stream": True,
        "models": None,
        "color": C.BCYN,
    },
}

# ── HISTORY FILE ──────────────────────────────────────────────────────────────
HISTORY_FILE = os.path.expanduser("~/.standalone_chat_history")

def setup_readline():
    try:
        readline.read_history_file(HISTORY_FILE)
    except (FileNotFoundError, OSError):
        pass
    readline.set_history_length(1000)
    readline.parse_and_bind("tab: complete")

    def _save_history():
        try:
            readline.write_history_file(HISTORY_FILE)
        except (OSError, IOError):
            pass

    atexit.register(_save_history)

# ── TERMINAL SIZE ─────────────────────────────────────────────────────────────
def term_width(default=80):
    try:
        return min(shutil.get_terminal_size().columns, 120)
    except (OSError, ValueError):
        return default

# ── WORD WRAP ─────────────────────────────────────────────────────────────────
def wrap_text(text, width=None, indent="  "):
    """Wrap a long string to terminal width, preserving paragraph breaks.
    Returns a list of lines ready to print."""
    if width is None:
        width = term_width() - len(indent)
    out = []
    for para in text.split("\n"):
        if not para.strip():
            out.append(indent)
            continue
        current = indent
        for word in para.split(" "):
            if not word:
                continue
            # Hard line breaks within a word
            while len(word) > width:
                if len(current) > len(indent):
                    out.append(current)
                    current = indent
                chunk = word[:width]
                word = word[width:]
                current += chunk
            if len(current) + len(word) + 1 > width:
                out.append(current.rstrip())
                current = indent + word
            else:
                if current == indent:
                    current += word
                else:
                    current += " " + word
        if current.strip():
            out.append(current.rstrip())
        else:
            out.append(indent)
    return out

# ── MARKDOWN RENDERER (simple) ────────────────────────────────────────────────
MD_PATTERNS = [
    # Code blocks ``` ... ```
    (re.compile(r"```(\w*)\n(.*?)```", re.DOTALL),
     lambda m: _render_code_block(m.group(2), m.group(1))),
    # Inline code `...`
    (re.compile(r"`([^`\n]+)`"),
     lambda m: f"{C.BG_GRY}{C.WHT}{m.group(1)}{C.RESET}"),
    # Bold **...**
    (re.compile(r"\*\*([^*\n]+)\*\*"),
     lambda m: f"{C.BOLD}{m.group(1)}{C.RESET}"),
    # Italic *...* (but not inside **)
    (re.compile(r"(?<![*])\*([^*\n]+)\*(?![*])"),
     lambda m: f"{C.ITAL}{m.group(1)}{C.RESET}"),
    # Headers # / ## / ###
    (re.compile(r"^(#{1,6})\s+(.+)$", re.MULTILINE),
     lambda m: f"{C.BOLD}{C.BCYN}{m.group(2)}{C.RESET}"),
    # Bullet lists - or *
    (re.compile(r"^(\s*)([-*])\s+(.+)$", re.MULTILINE),
     lambda m: f"{m.group(1)}{C.BCYN}•{C.RESET} {m.group(3)}"),
    # Numbered lists 1.
    (re.compile(r"^(\s*)(\d+\.)\s+(.+)$", re.MULTILINE),
     lambda m: f"{m.group(1)}{C.BCYN}{m.group(2)}{C.RESET} {m.group(3)}"),
    # Links [text](url) — render text only
    (re.compile(r"\[([^\]]+)\]\(([^)]+)\)"),
     lambda m: f"{C.UNDR}{m.group(1)}{C.RESET}{C.DIM} ({m.group(2)}){C.RESET}"),
]

def _render_code_block(code, lang):
    """Render a fenced code block with a box-drawing frame."""
    lines = code.rstrip("\n").split("\n")
    width = min(max((len(l) for l in lines), default=0) + 4, term_width() - 6)
    header = f"  {C.DIM}┌─ {lang or 'code'} {'─' * max(0, width - len(lang) - 5)}┐{C.RESET}" if lang else \
             f"  {C.DIM}┌{'─' * (width - 2)}┐{C.RESET}"
    out = [header]
    for line in lines:
        if len(line) > width - 4:
            line = line[:width - 7] + "..."
        out.append(f"  {C.DIM}│{C.RESET} {C.WHT}{line.ljust(width - 4)}{C.RESET} {C.DIM}│{C.RESET}")
    out.append(f"  {C.DIM}└{'─' * (width - 2)}┘{C.RESET}")
    return "\n".join(out)

def render_markdown(text):
    """Apply markdown patterns to text. Returns a list of lines (post-wrap)."""
    # Code blocks first to protect their content
    placeholders = []
    def stash(m):
        idx = len(placeholders)
        placeholders.append(_render_code_block(m.group(2), m.group(1)))
        return f"\x00CODE{idx}\x00"
    text = re.sub(r"```(\w*)\n(.*?)```", stash, text, flags=re.DOTALL)
    # Inline patterns
    for pattern, repl in MD_PATTERNS[1:]:  # skip code block (already done)
        text = pattern.sub(repl, text)
    # Restore code blocks
    for idx, block in enumerate(placeholders):
        text = text.replace(f"\x00CODE{idx}\x00", block)
    return text

# ── SPINNER ───────────────────────────────────────────────────────────────────
class Spinner:
    """A simple animated spinner. Context manager: `with Spinner(msg): ...`"""
    FRAMES = ["⠋","⠙","⠹","⠸","⠼","⠴","⠦","⠧","⠇","⠏"]

    def __init__(self, msg="thinking", color=None):
        self.msg = msg
        self.color = color or C.BCYN
        self.t0 = 0
        self.i = 0
        self.running = False
        self.thread = None

    def _spin(self):
        while self.running:
            frame = self.FRAMES[self.i % len(self.FRAMES)]
            elapsed = time.time() - self.t0
            sys.stdout.write(f"\r  {self.color}{frame}{C.RESET} {self.color}{self.msg}{C.RESET}  {C.DIM}{elapsed:5.1f}s{C.RESET} ")
            sys.stdout.flush()
            self.i += 1
            time.sleep(0.1)

    def start(self):
        self.t0 = time.time()
        self.running = True
        import threading
        self.thread = threading.Thread(target=self._spin, daemon=True)
        self.thread.start()

    def stop(self, quiet=False):
        self.running = False
        if self.thread:
            self.thread.join(timeout=0.5)
        elapsed = time.time() - self.t0
        if not quiet:
            sys.stdout.write(f"\r  {C.BGRN}✓{C.RESET} done in {elapsed:.1f}s{' ' * 30}\n")
            sys.stdout.flush()
        else:
            # Just clear the spinner line
            sys.stdout.write("\r" + " " * 60 + "\r")
            sys.stdout.flush()

    def __enter__(self):
        self.start()
        return self

    def __exit__(self, *a):
        self.stop()

# ── FETCHERS ──────────────────────────────────────────────────────────────────
def fetch_ollama_models():
    try:
        req = urllib.request.Request(
            "http://localhost:11434/api/tags",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=3) as r:
            return [m["name"] for m in json.loads(r.read()).get("models", [])]
    except Exception:
        return []

def get_key(provider):
    env = PROVIDERS[provider].get("env")
    if not env:
        return None
    return os.environ.get(env, "").strip()

# ── RAW KEY READER (for arrow-key menus) ──────────────────────────────────────
def read_key():
    """Read a single keypress. Handles arrow keys (escape sequences)."""
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        ch = os.read(fd, 1)
        if ch == b"\x1b":
            r, _, _ = select.select([fd], [], [], 0.05)
            if r:
                ch2 = os.read(fd, 1)
                if ch2 == b"[":
                    ch3 = os.read(fd, 1)
                    return {"A": "up", "B": "down", "C": "right", "D": "left",
                            "H": "home", "F": "end"}.get(ch3.decode(), "esc")
            return "esc"
        if ch == b"\r" or ch == b"\n":
            return "enter"
        if ch == b"\x03":
            raise KeyboardInterrupt
        if ch == b"\x04":
            return "eof"
        return ch.decode("utf-8", errors="replace")
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)

# ── ARROW-KEY MENU ────────────────────────────────────────────────────────────
def arrow_menu(title, items, current=None):
    print()
    if title:
        print(f"  {c(C.BOLD + C.BCYN, title)}")
        print(f"  {c(C.GRAY, '─' * max(0, len(title) + 2))}")
    selected = 0
    if current and current in items:
        selected = items.index(current)

    while True:
        for i, item in enumerate(items):
            mark = c(C.BGRN + C.BOLD, "▶ ") if i == selected else "  "
            line = f"{mark}{item}"
            if item == current:
                line += c(C.GRAY, "  (current)")
            print(f"\033[2K  {line}", end="\n")
        print(f"\n  {c(C.GRAY, '↑/↓ to move, enter to select, q to cancel')}", end="\r", flush=True)

        move_up = len(items) + 2
        sys.stdout.write(f"\033[{move_up}A")
        sys.stdout.flush()

        key = read_key()
        if key == "up":
            selected = (selected - 1) % len(items)
        elif key == "down":
            selected = (selected + 1) % len(items)
        elif key == "enter":
            for _ in range(len(items) + 2):
                sys.stdout.write("\033[2K\n")
            sys.stdout.write(f"\033[{len(items) + 2}A")
            sys.stdout.flush()
            return items[selected]
        elif key in ("q", "eof", "esc"):
            for _ in range(len(items) + 2):
                sys.stdout.write("\033[2K\n")
            sys.stdout.write(f"\033[{len(items) + 2}A")
            sys.stdout.flush()
            return None
        elif key.isdigit():
            n = int(key)
            if 1 <= n <= len(items):
                for _ in range(len(items) + 2):
                    sys.stdout.write("\033[2K\n")
                sys.stdout.write(f"\033[{len(items) + 2}A")
                sys.stdout.flush()
                return items[n - 1]

# ── STATIC NUMBERED MENU (fallback for non-tty) ──────────────────────────────
def numbered_menu(title, items, current=None):
    print()
    if title:
        print(f"  {c(C.BOLD + C.BCYN, title)}")
        print(f"  {c(C.GRAY, '─' * max(0, len(title) + 2))}")
    for i, item in enumerate(items, 1):
        suffix = c(C.GRAY, "  (current)") if item == current else ""
        print(f"  {c(C.BCYN, str(i) + '.')} {item}{suffix}")
    print(f"  {c(C.GRAY, '0. Cancel')}")

    while True:
        try:
            choice = input(f"  {c(C.BOLD, 'Pick:')} ").strip()
        except (EOFError, KeyboardInterrupt):
            return None
        if choice == "0" or choice.lower() == "q":
            return None
        if choice.startswith("/"):
            return None
        try:
            idx = int(choice) - 1
            if 0 <= idx < len(items):
                return items[idx]
        except ValueError:
            pass
        print(f"  {c(C.RED, 'Invalid choice.')}")

def menu(title, items, current=None):
    if sys.stdin.isatty():
        return arrow_menu(title, items, current)
    return numbered_menu(title, items, current)

# ── STREAMING + NON-STREAMING API CALL ────────────────────────────────────────
def call_api(provider, model, messages, stream=True, on_token=None):
    """Call the model API. If on_token is set, stream tokens to that callback.
    Returns (text, usage, elapsed)."""
    p = PROVIDERS[provider]
    key = get_key(provider)
    if p.get("env") and not key:
        raise RuntimeError(f"{p['env']} not set")

    headers = {"Content-Type": "application/json", "anthropic-version": "2023-06-01"}
    if p["auth_header"]:
        headers[p["auth_header"]] = f"Bearer {key}" if p["auth_header"] == "Authorization" else key
    if stream:
        headers["Accept"] = "text/event-stream"

    if p["api_style"] == "anthropic":
        system = None
        convo = []
        for m in messages:
            if m["role"] == "system":
                system = m["content"]
            else:
                convo.append(m)
        payload = {"model": model, "max_tokens": 4096, "messages": convo}
        if system:
            payload["system"] = system
    else:
        payload = {"model": model, "messages": messages}
    if stream:
        payload["stream"] = True

    req = urllib.request.Request(
        p["endpoint"], data=json.dumps(payload).encode(),
        headers=headers, method="POST",
    )

    t0 = time.time()
    try:
        response = urllib.request.urlopen(req, timeout=120)
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        # Try to extract a friendly error message
        try:
            err_data = json.loads(body)
            if isinstance(err_data, dict):
                err_info = err_data.get("error", {})
                if isinstance(err_info, dict):
                    msg = err_info.get("message", str(err_info))
                else:
                    msg = str(err_info)
            else:
                msg = body[:200]
        except json.JSONDecodeError:
            msg = body[:200]
        raise RuntimeError(f"HTTP {e.code}: {msg[:300]}")
    elapsed_final = [0.0]

    if stream:
        return _stream_response(response, p["api_style"], t0, on_token, elapsed_final)
    else:
        with response:
            data = json.loads(response.read())
        elapsed = time.time() - t0
        return _parse_response(data, p["api_style"], elapsed)

def _stream_response(response, api_style, t0, on_token, elapsed_final):
    """Read SSE stream from response, calling on_token(text) for each text chunk.
    Returns (full_text, usage, elapsed)."""
    full_text = ""
    usage = {}
    buf = b""
    try:
        for chunk in response:
            buf += chunk
            # Process complete lines
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                line = line.decode("utf-8", errors="replace").rstrip("\r")
                if not line:
                    continue
                if line.startswith("data: "):
                    payload = line[6:].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        evt = json.loads(payload)
                    except json.JSONDecodeError:
                        continue
                    if api_style == "anthropic":
                        evt_type = evt.get("type")
                        if evt_type == "content_block_delta":
                            delta = evt.get("delta", {})
                            if delta.get("type") == "text_delta":
                                text = delta.get("text", "")
                                if text and on_token:
                                    on_token(text)
                                full_text += text
                        elif evt_type == "message_delta":
                            usage = evt.get("usage", usage)
                        elif evt_type == "message_start":
                            msg = evt.get("message", {})
                            usage = msg.get("usage", usage)
                    else:  # openai
                        choices = evt.get("choices", [])
                        if choices:
                            delta = choices[0].get("delta", {})
                            text = delta.get("content", "")
                            if text and on_token:
                                on_token(text)
                            full_text += text
                        if "usage" in evt and evt["usage"]:
                            usage = evt["usage"]
    finally:
        elapsed_final[0] = time.time() - t0
        try:
            response.close()
        except Exception:
            pass

    if not full_text:
        full_text = "(model returned an empty response — try rephrasing or check content filter)"

    return full_text, usage, elapsed_final[0]

def _parse_response(data, api_style, elapsed):
    if api_style == "anthropic":
        blocks = data.get("content") or []
        text = "".join(
            block.get("text", "")
            for block in blocks
            if isinstance(block, dict) and block.get("type") == "text"
        )
        if not text:
            stop = data.get("stop_reason", "unknown")
            if stop == "end_turn":
                text = "(model returned an empty response — try rephrasing or check content filter)"
            else:
                text = f"(no text content; stop_reason={stop})"
        usage = data.get("usage") or {}
    else:
        text = data["choices"][0]["message"]["content"]
        usage = data.get("usage") or {}
    return text, usage, elapsed

# ── CLIPBOARD ─────────────────────────────────────────────────────────────────
def copy_to_clipboard(text):
    """Try to copy text to the system clipboard. Returns True on success."""
    import subprocess
    for cmd in [["xclip", "-selection", "clipboard"],
                ["xsel", "--clipboard", "--input"],
                ["pbcopy"],
                ["wl-copy"]]:
        try:
            p = subprocess.run(cmd, input=text.encode(), timeout=2,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if p.returncode == 0:
                return True
        except (FileNotFoundError, subprocess.TimeoutExpired):
            continue
    return False

# ── BANNER ────────────────────────────────────────────────────────────────────
BANNER = f"""
{c(C.BMAG, '╔══════════════════════════════════════════════════════════╗')}
{c(C.BMAG, '║')}  {c(C.BOLD + C.BCYN, 'standalone_chat')}  {c(C.DIM, '· private · unlogged · streaming')}     {c(C.BMAG, '║')}
{c(C.BMAG, '╚══════════════════════════════════════════════════════════╝')}
"""

HELP_TEXT = f"""
{c(C.BOLD + C.BCYN, 'Commands')}

  {c(C.BGRN, '/help')}            show this help
  {c(C.BGRN, '/quit')}            exit ({c(C.DIM, 'also: /exit, /q, Ctrl-D')})
  {c(C.BGRN, '/clear')}           reset conversation history
  {c(C.BGRN, '/history')}         show turn count and last few exchanges
  {c(C.BGRN, '/system')} {c(C.DIM, '<text>')}    set or replace the system prompt
  {c(C.BGRN, '/model')}            switch model (current: {{{{model}}}})
  {c(C.BGRN, '/provider')}         switch provider (current: {{{{provider}}}})
  {c(C.BGRN, '/usage')}           show last call's token usage + latency
  {c(C.BGRN, '/theme')}            switch color theme
  {c(C.BGRN, '/save')} {c(C.DIM, '[file]')}      save conversation to a markdown file
  {c(C.BGRN, '/copy')}            copy last reply to clipboard
  {c(C.BGRN, '/multiline')}       enter multi-line input (Ctrl-D on empty line to send)

{c(C.BOLD + C.BCYN, 'Tips')}
  • ↑ / ↓ arrows recall command history
  • Tab completes command names
  • Streaming output renders markdown (bold, italic, code blocks, lists, headers)
  • Long responses wrap to your terminal width
  • {c(C.BMAG, '/save')} writes a clean markdown transcript you can share or re-read
  • All conversation stays local — nothing is logged by this script
"""

# ── MAIN ──────────────────────────────────────────────────────────────────────
def prompt_text(provider, model):
    p_color = PROVIDERS[provider]["color"]
    p_short = PROVIDERS[provider]["short"]
    return f"{c(p_color + C.BOLD, p_short)}{c(T['dim'], ':')}{c(T['model'], model)}{c(T['dim'], ' ❯ ')}"

def read_multiline():
    print(f"  {c(T['dim'], 'multiline mode — type, then Ctrl-D on an empty line to send')}")
    lines = []
    while True:
        try:
            line = input(f"  {c(T['dim'], '…')}")
        except EOFError:
            break
        lines.append(line)
    return "\n".join(lines)

def render_response(reply):
    """Render a full reply with markdown + word wrap. Returns list of lines."""
    rendered = render_markdown(reply)
    # Word-wrap, but skip lines that came from a code block (already formatted)
    lines = []
    for line in rendered.split("\n"):
        # Code-block lines have box-drawing characters
        if any(ch in line for ch in "┌┐└┘│"):
            lines.append(line)
        else:
            lines.extend(wrap_text(line))
    return lines

def print_response_streaming(reply, model, p, last_usage, last_elapsed):
    """Print the response, streaming-style: header, content, footer."""
    print()  # newline after spinner cleared
    print(f"  {c(p['color'], '●')} {c(p['color'] + C.BOLD, model)}")
    for line in render_response(reply):
        print(f"  {c(T['dim'], line) if line == '  ' else line}")
    rule = T['rule_char'] * min(term_width() - 4, 60)
    print(f"  {c(T['rule'], rule)}")
    if last_usage:
        inp = last_usage.get("input_tokens", last_usage.get("prompt_tokens", 0))
        out = last_usage.get("output_tokens", last_usage.get("completion_tokens", 0))
        print(f"  {c(T['dim'], f'{inp}↓  {out}↑  {last_elapsed:.2f}s')}")
    print()

def stream_response_to_stdout(reply):
    """Write tokens as they arrive. Used for the live stream callback."""
    sys.stdout.write(reply)
    sys.stdout.flush()

def save_conversation(messages, model, provider, path=None):
    """Save the conversation as a markdown file."""
    if path is None:
        ts = time.strftime("%Y%m%d-%H%M%S")
        path = f"~/chat-{ts}.md"
    path = os.path.expanduser(path)
    try:
        with open(path, "w") as f:
            f.write(f"# Chat with {model} ({provider})\n\n")
            f.write(f"_Saved {time.strftime('%Y-%m-%d %H:%M:%S')}_\n\n")
            for m in messages:
                role = m["role"]
                content = m["content"]
                if role == "system":
                    f.write(f"> **System:** {content}\n\n")
                elif role == "user":
                    f.write(f"## You\n\n{content}\n\n")
                else:
                    f.write(f"## {model}\n\n{content}\n\n")
        return path
    except OSError as e:
        return None

def main():
    setup_readline()

    cmd_names = ["/help", "/quit", "/exit", "/q", "/clear", "/history",
                 "/system", "/model", "/provider", "/usage", "/multiline",
                 "/theme", "/save", "/copy"]
    readline.set_completer(lambda text, state: (
        [c for c in cmd_names if c.startswith(text)] + [None]
    )[state])

    print(BANNER)
    provider_keys = list(PROVIDERS.keys())
    provider_labels = [
        f"{PROVIDERS[k]['label']}{' ' + c(C.GRAY, '[no key]') if PROVIDERS[k].get('env') and not get_key(k) else ''}"
        for k in provider_keys
    ]
    pick = menu("Select provider", provider_labels)
    if pick is None:
        sys.exit("\n  Bye.\n")
    provider = provider_keys[provider_labels.index(pick)]
    p = PROVIDERS[provider]

    models = p["models"]
    if models is None:
        models = fetch_ollama_models()
        if not models:
            sys.exit(f"\n  {c(C.RED, 'Error:')} No Ollama models found. Is `ollama serve` running?\n")
    pick = menu(f"Select model — {c(p['color'] + C.BOLD, p['short'])}", models)
    if pick is None:
        sys.exit("\n  Bye.\n")
    model = pick

    messages = []
    print(f"\n  {c(T['ok'], '→')} Connected to {c(p['color'] + C.BOLD, model)} via {c(p['color'] + C.BOLD, p['short'])}")
    print(f"  {c(T['ok'], '→')} Type {c(C.BGRN, '/help')} for commands\n")

    last_usage = None
    last_elapsed = None
    last_reply = None

    while True:
        try:
            user_input = input(prompt_text(provider, model)).strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break

        if not user_input:
            continue
        if user_input.lower() in ("/quit", "/exit", "/q"):
            break

        # ── COMMANDS ──────────────────────────────────────────────────────────
        if user_input.lower() == "/help":
            print(HELP_TEXT.format(model=model, provider=p["short"]))
            continue

        if user_input.lower() == "/clear":
            messages = []
            print(f"  {c(T['dim'], '[')}conversation cleared{c(T['dim'], ']')}\n")
            continue

        if user_input.lower() == "/history":
            n = sum(1 for m in messages if m["role"] == "user")
            print(f"  {c(T['dim'], 'turns:')} {n}  {c(T['dim'], 'messages:')} {len(messages)}")
            for m in messages[-6:]:
                role = c(C.BGRN, "you") if m["role"] == "user" else c(p['color'], "asst")
                preview = m["content"].split("\n")[0][:60]
                print(f"    {role}  {c(T['dim'], preview)}")
            print()
            continue

        if user_input.lower().startswith("/system"):
            arg = user_input[7:].strip()
            if not arg:
                cur = next((m["content"] for m in messages if m["role"] == "system"), None)
                print(f"  {c(T['dim'], 'current system prompt:')}")
                print(f"    {cur if cur else c(T['dim'], '(none)')}")
            else:
                messages = [m for m in messages if m["role"] != "system"]
                messages.insert(0, {"role": "system", "content": arg})
                print(f"  {c(T['dim'], '[')}system prompt set: {arg[:60]}{'…' if len(arg) > 60 else ''}{c(T['dim'], ']')}\n")
            continue

        if user_input.lower() == "/model":
            current_models = p["models"] or fetch_ollama_models()
            # Sort: most recently used first
            try:
                hist_path = os.path.expanduser("~/.standalone_chat_recent")
                recent = []
                if os.path.exists(hist_path):
                    with open(hist_path) as f:
                        recent = [line.strip() for line in f if line.strip()]
                ordered = [m for m in recent if m in current_models] + \
                          [m for m in current_models if m not in recent]
            except Exception:
                ordered = current_models
            pick = menu("Switch model", ordered, current=model)
            if pick:
                model = pick
                # Update recent
                try:
                    recent = [m for m in recent if m != pick]
                    recent.insert(0, pick)
                    recent = recent[:10]
                    with open(hist_path, "w") as f:
                        f.write("\n".join(recent) + "\n")
                except Exception:
                    pass
                print(f"  {c(T['dim'], '[')}model → {c(p['color'] + C.BOLD, model)}{c(T['dim'], ']')}\n")
            continue

        if user_input.lower() == "/provider":
            labels = [
                f"{PROVIDERS[k]['label']}{' ' + c(C.GRAY, '[no key]') if PROVIDERS[k].get('env') and not get_key(k) else ''}"
                for k in provider_keys
            ]
            pick = menu("Switch provider", labels)
            if pick:
                new_provider = provider_keys[labels.index(pick)]
                new_p = PROVIDERS[new_provider]
                new_models = new_p["models"] or fetch_ollama_models()
                if not new_models:
                    print(f"  {c(C.RED, 'Error:')} no models available for {new_p['short']}\n")
                    continue
                pick_m = menu(f"Pick a model for {new_p['short']}", new_models)
                if pick_m:
                    provider = new_provider
                    p = new_p
                    model = pick_m
                    print(f"  {c(T['dim'], '[')}provider → {c(p['color'] + C.BOLD, p['short'])} {c(T['dim'], '/')} model → {c(p['color'] + C.BOLD, model)}{c(T['dim'], ']')}\n")
                else:
                    print(f"  {c(T['dim'], '[')}provider switch cancelled{c(T['dim'], ']')}\n")
            continue

        if user_input.lower() == "/usage":
            if last_usage:
                inp = last_usage.get("input_tokens", last_usage.get("prompt_tokens", "?"))
                out = last_usage.get("output_tokens", last_usage.get("completion_tokens", "?"))
                timing = f"   {c(T['dim'], f'in {last_elapsed:.2f}s')}" if last_elapsed else ""
                print(f"  {c(T['dim'], 'last call:')} {inp} in / {out} out{timing}\n")
            else:
                print(f"  {c(T['dim'], 'no usage data yet')}\n")
            continue

        if user_input.lower() == "/theme":
            pick = menu("Switch theme", THEME_NAMES, current=_current_theme_name())
            if pick:
                THEMES["default"]  # touch to ensure dict exists
                # Update T in-place
                new_t = THEMES[pick]
                for k, v in new_t.items():
                    T[k] = v
                print(f"  {c(T['ok'], '[')}theme → {pick}{c(T['ok'], ']')}\n")
            continue

        if user_input.lower().startswith("/save"):
            arg = user_input[5:].strip() or None
            if not messages:
                print(f"  {c(C.RED, 'Nothing to save.')}\n")
                continue
            path = save_conversation(messages, model, p["short"], arg)
            if path:
                print(f"  {c(T['ok'], '[')}saved {len(messages)} messages to {path}{c(T['ok'], ']')}\n")
            else:
                print(f"  {c(C.RED, 'save failed')}\n")
            continue

        if user_input.lower() == "/copy":
            if last_reply:
                if copy_to_clipboard(last_reply):
                    print(f"  {c(T['ok'], '[')}copied {len(last_reply)} chars to clipboard{c(T['ok'], ']')}\n")
                else:
                    print(f"  {c(C.RED, 'no clipboard tool (xclip/xsel/pbcopy/wl-copy) found')}\n")
            else:
                print(f"  {c(T['dim'], 'nothing to copy yet')}\n")
            continue

        if user_input.lower() == "/multiline":
            user_input = read_multiline().strip()
            if not user_input:
                continue

        # ── SEND TO MODEL WITH STREAMING ──────────────────────────────────────
        messages.append({"role": "user", "content": user_input})

        # Stream callback: write tokens directly to stdout.
        # First token stops the spinner, prints the model header, then writes tokens.
        spinner_ref = [None]

        def on_token(token):
            if spinner_ref[0] is not None and spinner_ref[0].running:
                # Stop spinner quietly, draw the model header
                spinner_ref[0].stop(quiet=True)
                spinner_ref[0] = None
                sys.stdout.write(f"  {c(p['color'], '●')} {c(p['color'] + C.BOLD, model)}\n")
            sys.stdout.write(token)
            sys.stdout.flush()

        spinner = Spinner(f"thinking — {model}", color=p['color'])
        spinner_ref[0] = spinner
        spinner.start()
        try:
            reply, last_usage, last_elapsed = call_api(
                provider, model, messages, stream=True, on_token=on_token
            )
        except Exception as e:
            spinner.stop(quiet=True)
            spinner_ref[0] = None
            print(f"  {c(C.RED, '✗ error:')} {e}\n")
            messages.pop()
            continue
        # If no tokens came (empty response), stop the spinner but keep the header
        if spinner_ref[0] is not None:
            spinner.stop(quiet=True)
            spinner_ref[0] = None
            sys.stdout.write(f"  {c(p['color'], '●')} {c(p['color'] + C.BOLD, model)}\n")

        # Footer
        rule = T['rule_char'] * min(term_width() - 4, 60)
        print()  # newline before rule
        print(f"  {c(T['rule'], rule)}")
        if last_usage:
            inp = last_usage.get("input_tokens", last_usage.get("prompt_tokens", 0))
            out = last_usage.get("output_tokens", last_usage.get("completion_tokens", 0))
            tps = out / last_elapsed if last_elapsed > 0 else 0
            print(f"  {c(T['dim'], f'{inp}↓  {out}↑  {last_elapsed:.2f}s  {tps:.1f} tok/s')}")
        print()

        last_reply = reply
        messages.append({"role": "assistant", "content": reply})

    print(f"\n  {c(T['dim'], 'bye.')}\n")

def _current_theme_name():
    """Find which theme is currently active in T."""
    for name, theme in THEMES.items():
        if T.get("rule_char") == theme.get("rule_char") and T.get("user") == theme.get("user"):
            return name
    return "default"

if __name__ == "__main__":
    main()
