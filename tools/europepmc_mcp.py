#!/usr/bin/env python3
"""
europepmc_mcp.py - MCP Server providing Europe PMC scientific literature search to local Strata / D.L. AI / Ray.

Exposes:
- europepmc_search: Search scientific literature across Europe PMC (open-access)
- europepmc_fulltext: Fetch full text for a given PMCID
"""

import sys
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

# Europe PMC's public REST API (no key).  Until 2026-12-08 this server ran a script from Antigravity's "science" plugin
# (~/.gemini/config/plugins/science/...); the plugin was renamed and then uninstalled, every call failed with "Failed to
# spawn", and Ray worked around it with curl.  Now the API is called here, with the standard library only.
API = "https://www.ebi.ac.uk/europepmc/webservices/rest/"
DOWN = ("Europe PMC error: the service is not answering right now ({why}). Do not retry it in this step; use openalex "
        "or arxiv for papers, or tell the user Europe PMC is down.")
UA = {"User-Agent": "DL-AI-Strata/1.0"}
MAX_RESULTS = 8
MAX_FULLTEXT = 24000            # characters of article text handed to the model


def _get(path: str, params: dict | None = None, timeout: int = 20) -> bytes:
    """One GET; a 5xx answer or a timeout is tried once more (the API answered 503 and timed out now and then on
    2026-12-08, while the next request went through in under a second)."""
    url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
    for attempt in (1, 2):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code < 500 or attempt == 2:
                raise
        except (TimeoutError, urllib.error.URLError):
            if attempt == 2:
                raise
        time.sleep(1.5)
    raise RuntimeError("unreachable")


def search(query: str, limit: int = MAX_RESULTS) -> str:
    query = (query or "").strip()
    if not query:
        return "Europe PMC error: `query` is empty."
    try:
        data = json.loads(_get("search", {"query": query, "format": "json", "pageSize": limit,
                                          "resultType": "core"}))
    except urllib.error.HTTPError as e:
        return DOWN.format(why=f"HTTP {e.code}") if e.code >= 500 else f"Europe PMC error: HTTP {e.code} for the search."
    except (TimeoutError, urllib.error.URLError) as e:
        return DOWN.format(why=str(getattr(e, "reason", e)) or "timeout")
    except Exception as e:
        return f"Europe PMC error: {e}"
    hits = (data.get("resultList") or {}).get("result") or []
    if not hits:
        return f"No Europe PMC results for '{query}'."
    out = [f"Europe PMC: {data.get('hitCount', len(hits))} result(s) for '{query}', showing {len(hits)}:"]
    for h in hits:
        ids = ", ".join(f"{k.upper()} {h[k]}" for k in ("pmid", "pmcid", "doi") if h.get(k))
        oa = "open access, full text with europepmc_fulltext" if h.get("isOpenAccess") == "Y" and h.get("pmcid") \
            else "abstract only"
        abstract = re.sub(r"<[^>]+>", "", h.get("abstractText") or "").strip()
        out.append(f"\n### {h.get('title', '(no title)').strip()}\n- **Authors:** {(h.get('authorString') or '-')[:200]}"
                   f"\n- **Journal / year:** {h.get('journalTitle') or (h.get('journalInfo') or {}).get('journal', {}).get('title') or '-'}"
                   f", {h.get('pubYear', '-')}\n- **IDs:** {ids or '-'} ({oa})"
                   + (f"\n- **Abstract:** {abstract[:600]}{'...' if len(abstract) > 600 else ''}" if abstract else ""))
    return "\n".join(out)


def _text_of(elem) -> str:
    return re.sub(r"\s+", " ", "".join(elem.itertext())).strip()


def fulltext(pmcid: str) -> str:
    pmcid = (pmcid or "").strip().upper()
    if pmcid.isdigit():
        pmcid = "PMC" + pmcid
    if not re.fullmatch(r"PMC\d+", pmcid):
        return "Europe PMC error: `pmcid` must look like PMC1234567 (europepmc_search lists it for open-access papers)."
    try:
        root = ET.fromstring(_get(f"{pmcid}/fullTextXML", timeout=30))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return (f"Europe PMC error: no open-access full text for {pmcid} (only open-access papers have one; "
                    f"use the abstract from europepmc_search).")
        return DOWN.format(why=f"HTTP {e.code}") if e.code >= 500 else f"Europe PMC error: HTTP {e.code} for {pmcid}."
    except (TimeoutError, urllib.error.URLError) as e:
        return DOWN.format(why=str(getattr(e, "reason", e)) or "timeout")
    except Exception as e:
        return f"Europe PMC error: {e}"
    title = root.find(".//article-title")
    parts = [f"## {_text_of(title) if title is not None else pmcid} ({pmcid})"]
    abstract = root.find(".//abstract")
    if abstract is not None:
        parts.append("### Abstract\n" + _text_of(abstract))
    body = root.find(".//body")
    for sec in (body.findall("sec") if body is not None else []):
        head = sec.find("title")
        parts.append(f"### {_text_of(head) if head is not None else 'Section'}\n"
                     + _text_of(sec)[len(_text_of(head)) if head is not None else 0:].strip())
    text = "\n\n".join(parts)
    if len(text) > MAX_FULLTEXT:
        text = text[:MAX_FULLTEXT] + f"\n\n[cut at {MAX_FULLTEXT} of {len(text)} characters]"
    return text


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
                    "serverInfo": {"name": "europepmc-mcp", "version": "1.0.0"}
                }
            }
            _reply(req, res)
        elif method == "tools/list":
            tools = [
                {
                    "name": "europepmc_search",
                    "description": "Search open-access scientific literature on Europe PMC by keyword, query, or DOI.",
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string", "description": "The search query, topic, or DOI"}
                        },
                        "required": ["query"]
                    }
                },
                {
                    "name": "europepmc_fulltext",
                    "description": "Retrieve the full text of an open-access paper from Europe PMC by its PMCID (europepmc_search marks which results have one).",
                    "inputSchema": {
                        "type": "object",
                        "properties": {
                            "pmcid": {"type": "string", "description": "The PMCID (e.g. PMC8142387)"}
                        },
                        "required": ["pmcid"]
                    }
                }
            ]
            res = {"jsonrpc": "2.0", "id": msg_id, "result": {"tools": tools}}
            _reply(req, res)
        elif method == "tools/call":
            params = req.get("params", {})
            name = params.get("name")
            args = params.get("arguments", {})
            if name == "europepmc_search":
                q = args.get("query", "")
                text = search(q)
                res = {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "result": {"content": [{"type": "text", "text": text}]}
                }
            elif name == "europepmc_fulltext":
                pmcid = args.get("pmcid", "")
                text = fulltext(pmcid)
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

if __name__ == "__main__":
    main()
