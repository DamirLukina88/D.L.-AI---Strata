#!/usr/bin/env python3
"""rfc_mcp.py - Free IETF RFC internet standards MCP server."""
import sys
import json
import urllib.error
import urllib.parse
import urllib.request
import re

# A number ("9113", "RFC 9113", "rfc-9113"); anything else is words from a title.  Until 2026-12-08 every non-digit
# was stripped, so "HTTP/2" fetched RFC 2 (a 1969 memo) and was shown as the answer.
NUMBER = re.compile(r"\s*(?:rfc)?\s*[-#]?\s*(\d{1,5})\s*", re.I)
LEVELS = {"ps": "Proposed Standard", "ds": "Draft Standard", "std": "Internet Standard", "bcp": "Best Current Practice",
          "inf": "Informational", "exp": "Experimental", "hist": "Historic", "unkn": "Unknown"}


def fetch_rfc(rfc_num: str) -> str:
    m = NUMBER.fullmatch(str(rfc_num or ""))
    if not m:
        return search_rfc(str(rfc_num or ""))
    num = str(int(m.group(1)))
    try:
        url = f"https://www.rfc-editor.org/rfc/rfc{num}.txt"
        req = urllib.request.Request(url, headers={"User-Agent": "DL-AI-Strata/1.0"})
        with urllib.request.urlopen(req, timeout=12) as r:
            text = r.read(8000).decode("utf-8", errors="ignore")
        
        url_doc = f"https://datatracker.ietf.org/doc/html/rfc{num}"
        return f"## IETF RFC {num}\n**Official Spec:** {url_doc}\n\n```text\n{text[:3500]}\n...\n```\n*(Text truncated to first 3,500 characters. View full specification at {url_doc})*"
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return f"RFC {num} not found."
        return f"RFC HTTP Error: {e}"
    except Exception as e:
        return f"RFC fetch error: {e}"


def search_rfc(words: str, limit: int = 10) -> str:
    """RFCs whose title contains these words (the IETF datatracker), newest first."""
    words = words.strip()
    if not words:
        return "RFC error: give an RFC number (9110, 'RFC 7540') or words from its title ('HTTP/2')."
    try:
        q = urllib.parse.urlencode({"format": "json", "type__slug": "rfc", "title__icontains": words,
                                    "limit": 50})
        req = urllib.request.Request(f"https://datatracker.ietf.org/api/v1/doc/document/?{q}",
                                     headers={"User-Agent": "DL-AI-Strata/1.0"})
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read().decode("utf-8"))
    except Exception as e:
        return f"RFC search error: {e}"
    docs = [o for o in data.get("objects") or [] if o.get("rfc_number")]
    if not docs:
        return f"No RFC has '{words}' in its title. Try other words, or give the RFC number."
    docs.sort(key=lambda o: -int(o["rfc_number"]))
    lines = [f"RFCs with '{words}' in the title ({len(docs)}, newest first; call rfc_lookup with a number to read one):"]
    for o in docs[:limit]:
        level = LEVELS.get(str(o.get("std_level") or "").rstrip("/").rsplit("/", 1)[-1], "")
        lines.append(f"- RFC {o['rfc_number']}: {o.get('title', '').strip()}" + (f" ({level})" if level else ""))
    if len(docs) > limit:
        lines.append(f"... and {len(docs) - limit} more; use more words to narrow it.")
    return "\n".join(lines)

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
        m, mid = req.get("method"), req.get("id")
        if m == "initialize":
            res = {"jsonrpc": "2.0", "id": mid, "result": {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}}, "serverInfo": {"name": "rfc-mcp", "version": "1.0.0"}}}
        elif m == "tools/list":
            tools = [{
                "name": "rfc_lookup",
                "description": "Fetch official IETF RFC protocol standards and internet specifications (e.g. HTTP, WebSockets, TLS).",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "number": {"type": "string", "description": "RFC number (9110, 'RFC 7540') or words from its title ('HTTP/2', 'WebSocket') to list the matching RFCs"}
                    },
                    "required": ["number"]
                }
            }]
            res = {"jsonrpc": "2.0", "id": mid, "result": {"tools": tools}}
        elif m == "tools/call":
            params = req.get("params", {})
            args = params.get("arguments", {})
            text = fetch_rfc(args.get("number", ""))
            res = {"jsonrpc": "2.0", "id": mid, "result": {"content": [{"type": "text", "text": text}]}}
        else:
            res = {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": "Method not found"}}
        _reply(req, res)

if __name__ == "__main__":
    main()
