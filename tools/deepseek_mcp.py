#!/usr/bin/env python3
"""
deepseek_mcp.py - MCP Server providing DeepSeek Cloud Reasoning to local Strata / D.L. AI / Ray.

Exposes:
- deepseek_reason: the newest DeepSeek Flash model (falling back step by step to older ones), optional web search
- deepseek_delegate: Parallel background subagent reasoning query

Standard library only (2026-12-06): it ran on the system python3 through the `openai` package, and a system update
left pydantic and pydantic-core out of step, so the server stopped at its first import and every DeepSeek call of the
day failed.  The API is plain HTTPS + JSON; urllib speaks it.

`deepseek_mcp.py --check`: is the key set and does DeepSeek answer with a usable balance (GET /user/balance, free)?
One line, exit code 0 or 1.  Ray's session daemon runs it at start and every few hours (dl_advisor.health_check).
"""

import json
import os
import random
import re
import socket
import sys
import time
import urllib.error
import urllib.request


def resolve_api_key():
    """Only the key D.L. AI hands this server (mcp.json env_from_secrets, from ~/.config/dl-ai/secrets.env)."""
    return os.environ.get("DEEPSEEK_API_KEY", "").strip()


# Model choice (2026-11-14): the newest Flash model the account lists, then older ones, step by step, so an outage or a
# retired id never ends the call.  The /models list is cached for a day; without it the built-in ladder is used.
LADDER = ["deepseek-flash", "deepseek-v4-pro", "deepseek-chat"]
MODEL_CACHE = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"), "dl-ai",
                           "deepseek-models.json")
WEB_TOOLS = [{"type": "deepseek_web_search"}, {"type": "deepseek_read_url"}]
# The openai client's own defaults, which this server used until 2026-12-06: two more tries after a connection error
# or a 408 / 409 / 429 / 5xx answer, waiting what Retry-After says (at most a minute) or 0.5 s, 1 s, ... 8 s.
MAX_RETRIES = 2
RETRY_STATUS = {408, 409, 429}


class ApiError(Exception):
    """An HTTP error from DeepSeek (status_code set) or a failed connection (status_code None).  The text keeps the
    code and DeepSeek's message, "Error code: 402 - Insufficient Balance", as the openai client's did: the helper
    (dl_advisor.DEAD_END) and _retry_with_next read it."""

    def __init__(self, status_code, message: str):
        self.status_code = status_code
        super().__init__(f"Error code: {status_code} - {message}" if status_code else message)


def _error_message(body: bytes) -> str:
    try:
        data = json.loads(body.decode("utf-8", "replace"))
    except ValueError:
        return body.decode("utf-8", "replace").strip()[:300] or "no message"
    err = data.get("error") if isinstance(data, dict) else None
    if isinstance(err, dict) and err.get("message"):
        return str(err["message"])[:300]
    if isinstance(data, dict) and data.get("message"):
        return str(data["message"])[:300]
    return json.dumps(data)[:300]


class Api:
    """DeepSeek's OpenAI-compatible HTTP API (https://api.deepseek.com, or DEEPSEEK_BASE_URL)."""

    def __init__(self, api_key: str, base_url: str = "", timeout: float = 300, retries: int = MAX_RETRIES):
        self.key = api_key
        self.base = (base_url or os.environ.get("DEEPSEEK_BASE_URL") or "https://api.deepseek.com").rstrip("/")
        self.timeout = timeout
        self.retries = retries

    def request(self, method: str, path: str, body: dict | None = None) -> dict:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Authorization": f"Bearer {self.key}", "Accept": "application/json",
                   "User-Agent": "deepseek-mcp/1.1"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        start = time.monotonic()
        attempt = 0
        while True:
            req = urllib.request.Request(self.base + path, data=data, headers=headers, method=method)
            wait = None
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    raw = resp.read()
                try:
                    return json.loads(raw.decode("utf-8"))
                except ValueError:
                    raise ApiError(None, f"DeepSeek sent an answer that is not JSON: {raw[:200]!r}") from None
            except urllib.error.HTTPError as e:
                err = ApiError(e.code, _error_message(e.read() or b""))
                if e.code not in RETRY_STATUS and e.code < 500:
                    raise err from None
                try:
                    wait = float(e.headers.get("Retry-After")) if e.headers.get("Retry-After") is not None else None
                except (TypeError, ValueError):
                    wait = None
                if wait is not None and not 0 <= wait <= 60:
                    wait = None
            except (socket.timeout, TimeoutError):
                # a read that ran out of time is not tried again: the reply would come too late for the caller
                raise ApiError(None, f"Request timed out after {self.timeout:.0f} s") from None
            except urllib.error.URLError as e:
                err = ApiError(None, f"Connection error: {e.reason}")
            except OSError as e:
                err = ApiError(None, f"Connection error: {e}")
            if attempt >= self.retries:
                raise err
            if wait is None:
                wait = min(8.0, 0.5 * 2 ** attempt) * (1 - 0.25 * random.random())
            if time.monotonic() - start + wait > self.timeout:
                raise err
            time.sleep(wait)
            attempt += 1

    def models(self) -> list:
        data = self.request("GET", "/models")
        return sorted(str(m.get("id")) for m in data.get("data") or [] if isinstance(m, dict) and m.get("id"))

    def chat(self, body: dict) -> dict:
        return self.request("POST", "/chat/completions", body)


def _version_key(mid: str):
    """Newest first: higher version numbers and later date suffixes sort first ('deepseek-v4.1-flash-1017' over
    'deepseek-v4-flash'); the plain alias 'deepseek-flash' after dated ids of the same family."""
    nums = [int(n) for n in re.findall(r"\d+", mid)]
    return (nums or [0]) + [0] * (6 - len(nums))


def model_ladder(api, wanted: str = "auto") -> list:
    """The models to try in order.  'auto' (or a Flash name): every Flash model the account lists, newest first, then
    the alias deepseek-flash, then deepseek-v4-pro and deepseek-chat.  Another name: that one, then the ladder."""
    listed = []
    try:
        st = os.stat(MODEL_CACHE)
        if time.time() - st.st_mtime < 86400:
            with open(MODEL_CACHE) as f:
                listed = json.load(f)
    except (OSError, ValueError):
        pass
    if not listed:
        try:
            listed = api.models()
            os.makedirs(os.path.dirname(MODEL_CACHE), exist_ok=True)
            with open(MODEL_CACHE, "w") as f:
                json.dump(listed, f)
        except Exception:
            listed = []
    flash = sorted((m for m in listed if "flash" in m.lower()), key=_version_key, reverse=True)
    out = []
    if wanted and wanted not in ("auto", "deepseek-flash"):
        out.append(wanted)
    for m in flash + LADDER:
        if m not in out and (not listed or m in listed):     # only models the account offers, once it is known
            out.append(m)
    return out


def _retry_with_next(err: Exception) -> bool:
    """Availability problems step down to the next model; a bad key or an empty balance does not (no model helps)."""
    code = getattr(err, "status_code", None)
    text = str(err).lower()
    if code in (401, 402, 403) or "insufficient balance" in text or "authentication" in text:
        return False
    return True


def handle_query(prompt: str, model: str = "auto", max_tokens: int = 8192, system: str = "",
                 web: bool = False, include_thinking: bool = True, timeout: float = 300) -> str:
    api_key = resolve_api_key()
    if not api_key:
        return "Error: DEEPSEEK_API_KEY is not set in ~/.config/dl-ai/secrets.env."

    api = Api(api_key, timeout=timeout)
    messages = ([{"role": "system", "content": system}] if system else []) + [{"role": "user", "content": prompt}]
    extra = {"thinking": {"type": "enabled"}}
    if web:
        extra["tools"] = WEB_TOOLS
    tried = []
    for m in model_ladder(api, model):
        try:
            resp = api.chat({"model": m, "messages": messages, "max_tokens": max_tokens, **extra})
            choice = (resp.get("choices") or [{}])[0]
            msg = choice.get("message") or {}
            content = (msg.get("content") or "").strip()
            if not content:
                raise RuntimeError("empty reply")
            out = ""
            if include_thinking and msg.get("reasoning_content"):
                out += f"<think>\n{msg['reasoning_content']}\n</think>\n\n"
            out += content
            if choice.get("finish_reason") == "length":      # the thinking used up the budget; say so, not a silent stub
                out += f"\n\n[cut off: the reply reached max_tokens ({max_tokens})]"
            note = f"\n\n[model: {m}" + (f"; after {', '.join(tried)} failed" if tried else "") + "]"
            return out + note
        except Exception as e:
            tried.append(f"{m} ({str(e)[:80]})")
            if not _retry_with_next(e):
                return f"DeepSeek API Error: {e}"
    return "DeepSeek API Error: every model failed: " + "; ".join(tried)


def check(timeout: float = 15) -> tuple:
    """(ok, one line): the key is set and DeepSeek answers with a usable balance.  GET /user/balance costs nothing."""
    api_key = resolve_api_key()
    if not api_key:
        return False, "DEEPSEEK_API_KEY is not set in ~/.config/dl-ai/secrets.env"
    try:
        data = Api(api_key, timeout=timeout, retries=1).request("GET", "/user/balance")
    except ApiError as e:
        return False, f"DeepSeek did not answer: {e}"
    infos = [i for i in data.get("balance_infos") or [] if isinstance(i, dict)]
    money = ", ".join(f"{i.get('total_balance')} {i.get('currency')}" for i in infos) or "no balance listed"
    if data.get("is_available") is False:
        return False, f"the DeepSeek balance cannot be used ({money}); top it up at platform.deepseek.com"
    return True, f"ready, balance {money}"


def _reply(req, res):
    """Write one JSON-RPC reply: nothing for a notification, an empty result for ping, and isError on a tool
    result whose text is an error message ("... error: ...")."""
    if "id" not in req:
        return
    if req.get("method") == "ping":
        res = {"jsonrpc": "2.0", "id": req["id"], "result": {}}
    result = res.get("result")
    if req.get("method") == "tools/call" and isinstance(result, dict) and "isError" not in result:
        text = "".join(c.get("text", "") for c in result.get("content", []) if isinstance(c, dict))
        head = text.lstrip().split(":", 1)
        result["isError"] = len(head) == 2 and len(head[0]) <= 45 and any(
            w in head[0].lower() for w in ("error", "failed"))
    sys.stdout.write(json.dumps(res) + "\n")
    sys.stdout.flush()


def main():
    while True:
        line = sys.stdin.readline()
        if not line:
            break
        try:
            req = json.loads(line)
        except Exception:
            continue

        method = req.get("method")
        msg_id = req.get("id")

        if method == "initialize":
            res = {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "deepseek-mcp", "version": "1.1.0"}
                }
            }
            _reply(req, res)
        elif method == "tools/list":
            tools = [
                {
                    "name": "deepseek_reason",
                    "description": "Query DeepSeek cloud reasoning with ultra-high thinking effort (deep mathematical proofs, scientific deduction, and second opinions).",
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "prompt": {"type": "string", "description": "The reasoning or analysis task for DeepSeek."},
                            "model": {"type": "string", "default": "auto",
                                      "description": "auto (default): the newest Flash model, stepping down to older ones if it is unavailable; or a model id"},
                            "system": {"type": "string", "description": "Optional system prompt."},
                            "web": {"type": "boolean", "default": False,
                                    "description": "Let DeepSeek search the web and read URLs (billed per search/fetch)."},
                            "include_thinking": {"type": "boolean", "default": True,
                                                 "description": "Prepend DeepSeek's reasoning in <think> tags."},
                            "max_tokens": {"type": "integer", "default": 8192,
                                           "description": "Most tokens of the reply, its thinking included (up to 65536)."}
                        },
                        "required": ["prompt"]
                    }
                }
            ]
            res = {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": tools}}
            _reply(req, res)
        elif method == "tools/call":
            params = req.get("params", {})
            name = params.get("name")
            args = params.get("arguments", {})
            if name == "deepseek_reason":
                text = handle_query(args.get("prompt", ""), model=args.get("model") or "auto",
                                    system=args.get("system") or "", web=bool(args.get("web")),
                                    include_thinking=args.get("include_thinking", True) is not False,
                                    max_tokens=max(256, min(65536, int(args.get("max_tokens") or 8192))))
                res = {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {"content": [{"type": "text", "text": text}]}
                }
            else:
                res = {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {"code": -32601, "message": f"Method not found: {name}"}
                }
            _reply(req, res)
        else:
            _reply(req, {"jsonrpc": "2.0", "id": msg_id, "error": {"code": -32601, "message": "Method not found"}})


def show_models() -> bool:
    """`--models`: what the account lists now (the day cache refreshed) and the order each kind of call tries."""
    api_key = resolve_api_key()
    if not api_key:
        print("DEEPSEEK_API_KEY is not set in ~/.config/dl-ai/secrets.env")
        return False
    api = Api(api_key, timeout=15, retries=1)
    try:
        listed = api.models()
    except ApiError as e:
        print(f"DeepSeek did not answer: {e}")
        return False
    try:
        os.makedirs(os.path.dirname(MODEL_CACHE), exist_ok=True)
        with open(MODEL_CACHE, "w") as f:
            json.dump(listed, f)
    except OSError:
        pass
    print("listed by the account: " + (", ".join(listed) or "none"))
    print("auto (Flash) tries: " + " -> ".join(model_ladder(api, "auto")))
    print("deepseek-v4-pro (reviews) tries: " + " -> ".join(model_ladder(api, "deepseek-v4-pro")))
    return True


if __name__ == "__main__":
    if "--check" in sys.argv[1:]:
        ok, line = check()
        print(f"DeepSeek: {line}")
        sys.exit(0 if ok else 1)
    if "--models" in sys.argv[1:]:
        sys.exit(0 if show_models() else 1)
    main()
