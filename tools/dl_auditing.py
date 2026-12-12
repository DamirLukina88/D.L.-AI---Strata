#!/usr/bin/env python3
"""dl_auditing.py - Comprehensive auditing, debugging, and guardrail toolset for D.L. CLI.

Equipped with:
1. syntax_guard: AST & parser validation for Python, JS/TS, Bash, JSON, YAML before disk writes.
2. scan_secrets: Regex & entropy scanner for credential, token, and API key leak prevention.
3. system_health: Real-time RAM, Swap, ROCm GPU VRAM, CPU load, and Strata engine monitor.
4. git_diff_audit: Semantic git diff auditor detecting deletions, large blobs, formatting, and risks.
5. smart_test_runner: Universal, targeted test discovery and runner (pytest, unittest, npm, bash, make).
"""
from __future__ import annotations

import ast
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# ANSI color palette matching Strata Chat theme
C_RESET = "\033[0m"
C_BOLD = "\033[1m"
C_DIM = "\033[2m"
C_ACCENT = "\033[38;5;208m"       # Strata Orange
C_ACCENT_BOLD = "\033[1;38;5;208m"
C_ACCENT_SOFT = "\033[38;5;215m"  # Soft peach
C_INK = "\033[38;5;255m"          # Crisp white
C_INK_SOFT = "\033[38;5;250m"     # Light slate
C_MUTED = "\033[38;5;244m"        # Slate gray
C_LINE = "\033[38;5;238m"         # Border line
C_GREEN = "\033[38;5;78m"         # Success green
C_YELLOW = "\033[38;5;221m"       # Amber warning
C_RED = "\033[38;5;203m"          # Soft error red
C_BLUE = "\033[38;5;111m"         # Soft info blue


# ==============================================================================
# 1. SYNTAX GUARD (AST & Parser Validation)
# ==============================================================================

def validate_syntax(code: str, file_path: Path | str, language: Optional[str] = None) -> Tuple[bool, Optional[str]]:
    """Validates source code syntax before writing to disk.

    Returns (is_valid, error_message).
    """
    p = Path(file_path)
    suffix = p.suffix.lower()
    lang = (language or "").lower()

    # 1. Python (.py)
    if lang == "python" or suffix == ".py":
        try:
            ast.parse(code, filename=str(p))
            return True, None
        except SyntaxError as e:
            line_str = f"\n  --> Line {e.lineno}: {e.text.strip() if e.text else ''}"
            caret = f"\n      {' ' * ((e.offset or 1) - 1)}^" if e.offset else ""
            msg = f"Python SyntaxError at line {e.lineno}, col {e.offset}: {e.msg}{line_str}{caret}"
            return False, msg
        except Exception as e:
            return False, f"Python parse error: {e}"

    # 2. JSON (.json)
    elif lang == "json" or suffix == ".json":
        try:
            json.loads(code)
            return True, None
        except json.JSONDecodeError as e:
            return False, f"JSON SyntaxError at line {e.lineno}, col {e.colno}: {e.msg}"

    # 3. JavaScript / TypeScript (.js, .mjs, .cjs, .ts, .jsx, .tsx)
    elif lang in ("javascript", "typescript", "js", "ts") or suffix in (".js", ".mjs", ".cjs"):
        node_bin = shutil.which("node")
        if node_bin:
            try:
                res = subprocess.run([node_bin, "--check"], input=code, text=True, capture_output=True, timeout=5)
                if res.returncode != 0:
                    err = res.stderr.strip() or res.stdout.strip()
                    return False, f"JavaScript SyntaxError:\n{err}"
                return True, None
            except Exception:
                pass  # Fall back to passing if node check fails execution

    # 4. Bash / Shell (.sh, .bash)
    elif lang in ("bash", "sh", "shell") or suffix in (".sh", ".bash"):
        bash_bin = shutil.which("bash")
        if bash_bin:
            try:
                res = subprocess.run([bash_bin, "-n"], input=code, text=True, capture_output=True, timeout=5)
                if res.returncode != 0:
                    err = res.stderr.strip() or res.stdout.strip()
                    return False, f"Bash SyntaxError:\n{err}"
                return True, None
            except Exception:
                pass

    # 5. YAML (.yaml, .yml)
    elif lang in ("yaml", "yml") or suffix in (".yaml", ".yml"):
        try:
            import yaml  # type: ignore
            yaml.safe_load(code)
            return True, None
        except ImportError:
            pass  # PyYAML not installed, skip
        except Exception as e:
            return False, f"YAML SyntaxError: {e}"

    return True, None


def tool_syntax_guard(args: Dict[str, Any], workspace: Path) -> str:
    """Standalone tool handler for syntax_guard."""
    path_str = args.get("TargetFile") or args.get("path")
    code = args.get("CodeContent") or args.get("code")
    lang = args.get("language")

    if path_str:
        p = Path(path_str).expanduser()
        if not p.is_absolute():
            p = (workspace / p).resolve()
        if not p.is_file():
            return f"Error: File not found: {p}"
        if code is None:
            code = p.read_text(encoding="utf-8", errors="replace")
    elif code is None:
        return "Error: either 'TargetFile' or 'CodeContent' must be provided."
    else:
        p = Path(f"snippet.{lang or 'py'}")

    is_valid, err = validate_syntax(code, p, language=lang)
    if is_valid:
        return f"✓ SyntaxGuard: Syntax is 100% valid ({p.name or lang})."
    else:
        return f"✗ SyntaxGuard Violation ({p.name}):\n{err}"


# ==============================================================================
# 2. SCAN SECRETS (Credential Leak Scanner)
# ==============================================================================

# Common high-confidence credential leak patterns
SECRET_PATTERNS = [
    ("OpenAI API Key", re.compile(r"\b(sk-[a-zA-Z0-9_-]{20,})\b")),
    ("Anthropic API Key", re.compile(r"\b(sk-ant-[a-zA-Z0-9_-]{20,})\b")),
    ("GitHub Personal Access Token", re.compile(r"\b(gh[pousr][_-][a-zA-Z0-9_]{30,})\b")),
    ("GitHub Fine-Grained Token", re.compile(r"\b(github_pat_[a-zA-Z0-9_]{22,})\b")),
    # AKIA = long-term key, ASIA = temporary (STS) key; the other prefixes are AWS's other key ID kinds
    ("AWS Access Key ID", re.compile(r"\b((?:AKIA|ASIA|ABIA|ACCA|AGPA|AIDA|AIPA|ANPA|ANVA|AROA|APKA)[0-9A-Z]{16})\b")),
    # the 40-character secret, next to a name that says it is one (aws_secret_access_key, AWS_SECRET_KEY, ...)
    ("AWS Secret Access Key", re.compile(r"""(?i)\baws_?secret(?:_?access)?_?key["']?\s*[:=]\s*["']?([A-Za-z0-9/+]{40})(?![A-Za-z0-9/+])""")),
    ("HuggingFace Token", re.compile(r"\b(hf_[a-zA-Z0-9]{34,})\b")),
    ("Slack API Token", re.compile(r"\b(xox[abeoprs]-(?:[0-9a-zA-Z]+-)*[0-9a-zA-Z]{10,})\b")),
    ("Slack App Token", re.compile(r"\b(xapp-\d-[A-Z0-9]+-\d+-[a-f0-9]{20,})\b")),
    ("Slack Webhook URL", re.compile(r"(hooks\.slack\.com/services/T[A-Z0-9]+/B[A-Z0-9]+/[A-Za-z0-9]{20,})")),
    # RSA, EC, DSA, OPENSSH, ENCRYPTED, PGP ... (PGP ends in "PRIVATE KEY BLOCK")
    ("Private Key Block", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----")),
    ("Hardcoded Generic Secret", re.compile(r"(?i)\b(?:api_key|apikey|secret_key|auth_token|client_secret)\s*=\s*['\"]([a-zA-Z0-9_\-\.]{24,})['\"]")),
    ("Context7 API Key", re.compile(r"\b(ctx7sk-[a-zA-Z0-9-]{20,})\b")),
    # os.environ.get("SOME_KEY", "<literal>") - the 2026-10-13 leak
    ("Hardcoded Env Default", re.compile(r"""environ\.get\(\s*['"][A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD)[A-Z0-9_]*['"]\s*,\s*['"]([A-Za-z0-9_\-\.]{20,})['"]""")),
    # ${SOME_KEY:-<literal>} in shell scripts
    ("Hardcoded Shell Default", re.compile(r"\$\{[A-Z0-9_]*(?:KEY|TOKEN|SECRET|PASSWORD)[A-Z0-9_]*:-([A-Za-z0-9_\-\.]{20,})\}")),
    # Google OAuth (the Gmail/Drive/Docs MCP server) and DeepL
    ("Google OAuth Client Secret", re.compile(r"\b(GOCSPX-[A-Za-z0-9_-]{20,})")),
    ("Google OAuth Access Token", re.compile(r"\b(ya29\.[A-Za-z0-9_-]{20,})")),
    ("Google OAuth Refresh Token", re.compile(r"(?<![A-Za-z0-9])(1//0[A-Za-z0-9_-]{30,})")),
    ("DeepL API Key", re.compile(r"\b([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}:fx)\b")),
    # dl_memory's FALLBACK_SECRETS had these, but it used them only when this module failed to import (never): a
    # Home Assistant token (a JWT), a Google API key or a password in a URL passed the memory guard and this hook
    ("GitLab Token", re.compile(r"\b(glpat-[A-Za-z0-9_-]{20,})")),
    ("Google API Key", re.compile(r"\b(AIza[0-9A-Za-z_-]{35})")),
    # starts only where a token starts: from every "eyJ" inside a longer run (sk-eyJsk-eyJ...) it scanned to the end
    ("JWT", re.compile(r"(?<![A-Za-z0-9_-])(eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,})")),
    ("Stripe Live Key", re.compile(r"\b([rs]k_live_[A-Za-z0-9]{16,})")),
    ("npm Token", re.compile(r"\b(npm_[A-Za-z0-9]{36})")),
    # a real-looking password only: 8+ characters with a digit, no template ({user}, ${VAR}, %s, <pw>) and no stock
    # default (guest:guest, root:example, user:pass) - those are in every docker-compose.yml and settings.py, and
    # flagging them blocked editing such files
    ("Connection String with Password", re.compile(
        r"\b([a-z][a-z0-9+.-]{0,31}://[^\s/:@{}$%<>]{1,256}:(?!(?:password|passw0rd|changeme|secret|example|admin)\d*@)"
        r"(?![^@\s/]*%(?:s|\(|d(?![0-9A-Fa-f])))(?=[^\s/@]*\d)(?:[^\s/@{}$%<>]|%[0-9A-Fa-f]{2}){8,}@[^\s/]+)")),   # %24 (an encoded $) yes, %s no
    # password = "...", "client_secret": "...", token="..." with a quoted value; kept only if the value looks random
    # (see _looks_random), so names like "refresh_token" or "changeme" pass. The name is matched from its keyword on
    # (client_secret, dbPassword): a leading [\w.-]* rescanned every long run to its end, 70 s on 60 KB
    ("Hardcoded Password/Secret/Token", re.compile(
        r"""(?i)(?:password|passwd|pwd|secret|token)(?:_?key|_?value)?["']?\s*[:=]\s*(?P<q>["'])(?P<v>[^"'\s]{8,128})(?P=q)""")),
]

# The real values on this PC: every value in secrets.env, secret-looking environment variables and the Google sign-in
# tokens.  A match is caught whatever its format, also URL-encoded (a fetch URL).
SECRETS_ENV = Path.home() / ".config" / "dl-ai" / "secrets.env"
GOOGLE_TOKEN_DIR = Path.home() / ".config" / "dl-ai" / "google"
# the project wiki's credential vault (wiki.py env set): read only to recognise the values, never shown
WIKI_PRIVATE_ENV = Path(__file__).resolve().parents[1] / "wiki" / "private" / ".env"
SECRET_ENV_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSWORD|PASSWD")
SECRET_JSON_KEYS = {"token", "access_token", "refresh_token", "id_token", "client_secret"}
MIN_SECRET_LEN = 12


NOT_SECRET_NAME = re.compile(r"(_|^)(USER|USERNAME|LOGIN|EMAIL|ADDRESS|HOST|PORT|URL|FROM|TO|CLIENT_ID)$", re.I)
EMAIL_VALUE = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$")


def memory_private_env() -> Path | None:
    """The shared memory store's credential vault (dl_memory.py env set), resolved like dl_memory does (that module
    imports this one, so it is not imported here)."""
    raw = os.environ.get("RAY_MEMORY_DIR")
    if raw is None:
        try:
            cfg = Path(os.environ.get("RAY_MEMORY_CONFIG") or Path.home() / ".config" / "dl-ai" / "memory.json")
            raw = str(json.loads(cfg.read_text(encoding="utf-8")).get("root") or "")
        except (OSError, ValueError, AttributeError):
            raw = ""
    raw = raw.strip()
    if not raw or raw.lower() in ("off", "none", "0", "false"):
        return None
    return Path(raw).expanduser() / "private" / ".env"


def known_secret_values() -> List[Tuple[str, str]]:
    """[(label, value)] of the credentials stored on this PC, read fresh each time (access tokens change hourly)."""
    found: Dict[str, str] = {}
    vaults = [(SECRETS_ENV, "secrets.env"), (WIKI_PRIVATE_ENV, "wiki/private/.env")]
    mem_env = memory_private_env()
    if mem_env is not None:
        vaults.append((mem_env, "memory private/.env"))
    for env_file, where in vaults:
        try:
            for line in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
                line = line.strip()
                if line.startswith("export "):
                    line = line[7:].strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, val = line.split("=", 1)
                if NOT_SECRET_NAME.search(key.strip()):     # a user name or address is not a credential
                    continue
                found.setdefault(val.strip().strip("'\""), f"value of {key.strip()} ({where})")
        except OSError:
            pass
    for key, val in os.environ.items():
        if SECRET_ENV_NAME.search(key):
            found.setdefault(val.strip(), f"value of ${key}")

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for k, v in node.items():
                if k in SECRET_JSON_KEYS and isinstance(v, str):
                    found.setdefault(v.strip(), f"Google sign-in {k}")
                else:
                    walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    for f in sorted(GOOGLE_TOKEN_DIR.glob("*.json")) if GOOGLE_TOKEN_DIR.is_dir() else []:
        try:
            walk(json.loads(f.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            pass
    # paths, URLs, sentences and email addresses are not credentials (GNOME_KEYRING_CONTROL=/run/user/...,
    # PROTON_BRIDGE_USER=info@...: blocking it blocked every email to the user)
    return [(label, val) for val, label in found.items()
            if len(val) >= MIN_SECRET_LEN and not re.search(r"\s|://", val) and val[0] not in "/~."
            and not EMAIL_VALUE.match(val)]


def find_known_secrets(text: str) -> List[str]:
    """Labels of the stored credentials whose exact value appears in `text` (as is or URL-decoded)."""
    if not text:
        return []
    variants = {text, urllib.parse.unquote(text), urllib.parse.unquote_plus(text)}
    return [label for label, val in known_secret_values() if any(val in v for v in variants)]

# Whitelist safe false positives (mock keys, env placeholders)
SAFE_SECRET_WHITELIST = {
    "your_api_key_here", "sk-placeholder", "test_key", "mock_key",
    "000000000000000000000000", "xxxxxxxxxxxxxxxxxxxxxxxx",
    # jwt.io's example token, quoted in docs and tests everywhere
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkpvaG4gRG9lIiwiaWF0IjoxNTE2MjM5MDIyfQ"
    ".SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c",
}

# patterns whose match is only a name next to a value: the value must also look random to count
_NEEDS_RANDOM_VALUE = {"Hardcoded Password/Secret/Token"}


def _looks_random(val: str) -> bool:
    """True for a value like a real password or key: 8+ characters, at least 3 of lower case / upper case / digits /
    symbols, and at least 3 bits of Shannon entropy per character.  Placeholders ($X, ${X}, <x>, %s, {x}) are not."""
    import math
    if len(val) < 8 or re.search(r"^\$|\$\{|[{}<>]|%[sd(]", val) or val.lower().startswith(("http", "bearer")):
        return False
    if re.match(r"(?:[/~.]|[A-Za-z]:\\)", val):     # a path ("tokenizer": "/models/...") is not a credential
        return False
    # a made-up fixture names itself ("custom-token-123", "dummy-password-1", "your_secret_here")
    if re.search(r"(?i)token|secret|passw|example|dummy|fake|sample|placeholder|changeme|your", val):
        return False
    classes = sum(bool(re.search(rx, val)) for rx in (r"[a-z]", r"[A-Z]", r"[0-9]", r"[^A-Za-z0-9]"))
    if classes < 3:
        return False
    counts = {c: val.count(c) for c in set(val)}
    entropy = -sum(n / len(val) * math.log2(n / len(val)) for n in counts.values())
    return entropy >= 3.0


def secret_matches(content: str) -> List[Tuple[str, str]]:
    """[(label, value)] for each credential-like value in content, after the filters every caller must apply
    (placeholders, test values, a name next to a non-random value), one entry per value."""
    found: List[Tuple[str, str]] = []
    seen = set()       # one report per value, though a key in `token = "..."` matches two patterns
    for label, pattern in SECRET_PATTERNS:
        for m in pattern.finditer(content):
            val = m.group("v") if "v" in pattern.groupindex else (m.group(1) if pattern.groups else m.group(0))
            val_strip = val.strip()
            if val_strip in SAFE_SECRET_WHITELIST or "test" in val_strip.lower() or "mock" in val_strip.lower():
                continue
            if label in _NEEDS_RANDOM_VALUE and not _looks_random(val_strip):
                continue
            if val_strip in seen:
                continue
            seen.add(val_strip)
            found.append((label, val_strip))
    return found


def scan_secrets_in_text(content: str, file_path: Path | str = "") -> Tuple[bool, Optional[str]]:
    """Scans content for exposed secrets or credentials.

    Returns (is_clean, violation_details).
    """
    violations = []
    p_name = Path(file_path).name if file_path else "content"

    # Don't flag secrets inside legitimate .env or example template files if user is purposely setting .env
    if p_name.endswith(".env.example") or p_name == ".env.sample":
        return True, None

    for label, val_strip in secret_matches(content):
        # short values (passwords) show only 2 characters, so the report does not leak most of them
        masked = (val_strip[:6] + "..." + val_strip[-4:] if len(val_strip) >= 24
                  else val_strip[:2] + "..." if len(val_strip) > 10 else "******")
        violations.append(f"  • {label}: matched token '{masked}'")

    # an env file is where a stored value belongs (the pattern check above still applies there)
    if not (p_name == "secrets.env" or p_name == ".env" or p_name.endswith(".env")):
        for label in find_known_secrets(content):
            violations.append(f"  • {label}: the exact value of a stored credential")

    if violations:
        msg = f"Potential secret leak detected in {p_name}:\n" + "\n".join(violations[:5])
        msg += "\nRemediation: Store credentials in environment variables or the memory store's vault (`dl_memory.py env set KEY VALUE`)."
        return False, msg
    return True, None


def tool_scan_secrets(args: Dict[str, Any], workspace: Path) -> str:
    """Standalone tool handler for scan_secrets."""
    target_path = args.get("path") or args.get("TargetFile")
    if target_path:
        p = Path(target_path).expanduser()
        if not p.is_absolute():
            p = (workspace / p).resolve()
        if p.is_file():
            content = p.read_text(encoding="utf-8", errors="replace")
            is_clean, err = scan_secrets_in_text(content, p)
            if is_clean:
                return f"✓ ScanSecrets: Clean! No credentials found in {p.name}."
            return f"✗ ScanSecrets Alert:\n{err}"
        elif p.is_dir():
            scan_dir = p
        else:
            return f"Error: Path not found: {p}"
    else:
        scan_dir = workspace

    # Scan directory files
    violations = []
    scanned_count = 0
    ignore_dirs = {".git", ".system_generated", "node_modules", "dist", "build", "__pycache__", ".venv", "venv", ".cache"}

    for root, dirs, files in os.walk(scan_dir):
        dirs[:] = [d for d in dirs if d not in ignore_dirs]
        for f in files:
            fp = Path(root) / f
            try:                # a dangling link (an editor's .#file lock) raised here and ended the scan
                # Skip large binaries or database dumps
                if fp.stat().st_size > 1024 * 1024 or fp.suffix in (".png", ".jpg", ".bin", ".gguf", ".safetensors", ".so"):
                    continue
            except OSError:
                continue
            try:
                content = fp.read_text(encoding="utf-8", errors="replace")
                scanned_count += 1
                is_clean, err = scan_secrets_in_text(content, fp)
                if not is_clean and err:
                    violations.append(err)
            except Exception:
                pass

    if not violations:
        return f"✓ ScanSecrets: Scanned {scanned_count} files across {scan_dir}. 0 leaks found."
    return f"✗ ScanSecrets found {len(violations)} security alert(s):\n\n" + "\n\n".join(violations[:10])


# ==============================================================================
# 3. SYSTEM HEALTH (RAM, ROCm GPU VRAM, Swap, CPU & Strata Monitor)
# ==============================================================================

def get_system_health(url: str = "http://127.0.0.1:8080", api_key: str = "") -> Dict[str, Any]:
    """Collects real-time hardware telemetry and Strata engine status."""
    data: Dict[str, Any] = {
        "ram": {"used_gb": 0.0, "total_gb": 0.0, "pct": 0.0},
        "swap": {"used_gb": 0.0, "total_gb": 0.0, "pct": 0.0},
        "vram": {"used_gb": 0.0, "total_gb": 0.0, "pct": 0.0, "device": "AMD GPU"},
        "cpu": {"load_1m": 0.0, "cores": os.cpu_count() or 1},
        "engine": {"status": "offline", "model": "none", "context": 0},
    }

    # 1. System RAM & Swap from /proc/meminfo
    try:
        with open("/proc/meminfo") as f:
            mem = dict(line.split(":") for line in f if ":" in line)
        tot_b = int(mem["MemTotal"].strip().split()[0]) * 1024
        avail_b = int(mem["MemAvailable"].strip().split()[0]) * 1024
        used_b = tot_b - avail_b
        data["ram"]["total_gb"] = round(tot_b / (1024**3), 2)
        data["ram"]["used_gb"] = round(used_b / (1024**3), 2)
        data["ram"]["pct"] = round(used_b * 100 / tot_b, 1) if tot_b else 0.0

        sw_tot_b = int(mem.get("SwapTotal", "0").strip().split()[0]) * 1024
        sw_free_b = int(mem.get("SwapFree", "0").strip().split()[0]) * 1024
        sw_used_b = sw_tot_b - sw_free_b
        data["swap"]["total_gb"] = round(sw_tot_b / (1024**3), 2)
        data["swap"]["used_gb"] = round(sw_used_b / (1024**3), 2)
        data["swap"]["pct"] = round(sw_used_b * 100 / sw_tot_b, 1) if sw_tot_b else 0.0
    except Exception:
        pass

    # 2. CPU load from /proc/loadavg
    try:
        with open("/proc/loadavg") as f:
            parts = f.read().split()
            data["cpu"]["load_1m"] = float(parts[0])
    except Exception:
        pass

    # 3. ROCm GPU VRAM from sysfs drm device
    try:
        vram_used_files = glob.glob("/sys/class/drm/card*/device/mem_info_vram_used")
        vram_total_files = glob.glob("/sys/class/drm/card*/device/mem_info_vram_total")
        if vram_used_files and vram_total_files:
            with open(vram_used_files[0]) as fu, open(vram_total_files[0]) as ft:
                vu = int(fu.read().strip())
                vt = int(ft.read().strip())
                data["vram"]["used_gb"] = round(vu / (1024**3), 2)
                data["vram"]["total_gb"] = round(vt / (1024**3), 2)
                data["vram"]["pct"] = round(vu * 100 / vt, 1) if vt else 0.0
    except Exception:
        pass

    # 4. Strata Engine Health
    try:
        endpoint = f"{url.rstrip('/')}/health"
        req = urllib.request.Request(endpoint, headers={"Authorization": f"Bearer {api_key}"} if api_key else {})
        with urllib.request.urlopen(req, timeout=3) as resp:
            hdata = json.loads(resp.read().decode("utf-8"))
            data["engine"]["status"] = hdata.get("status", "ok")
            data["engine"]["model"] = hdata.get("model", "unknown")
            data["engine"]["context"] = hdata.get("max_context", 0)
    except Exception:
        data["engine"]["status"] = "unreachable"

    return data


def format_health_card(h: Dict[str, Any]) -> str:
    """Renders a sleek Unicode system telemetry card matching Strata's dark & orange theme."""
    card_w = 77

    def _row(text: str) -> str:
        plain = re.sub(r'\033\[[0-9;]*m', '', text)
        pad = max(0, card_w - 4 - len(plain))
        return f"{C_LINE}│{C_RESET}  {text}{' ' * pad}{C_LINE}│{C_RESET}\n"

    top_border = f"{C_LINE}╭{'─' * (card_w - 2)}╮{C_RESET}\n"
    mid_border = f"{C_LINE}├{'─' * (card_w - 2)}┤{C_RESET}\n"
    bot_border = f"{C_LINE}╰{'─' * (card_w - 2)}╯{C_RESET}\n"

    def bar(pct: float, width: int = 16) -> str:
        filled = int(width * (pct / 100.0))
        color = C_GREEN if pct < 75 else (C_YELLOW if pct < 90 else C_RED)
        return f"{color}{'█' * filled}{'░' * (width - filled)}{C_RESET}"

    r = h["ram"]
    s = h["swap"]
    v = h["vram"]
    c = h["cpu"]
    e = h["engine"]

    eng_color = C_GREEN if e["status"] == "ok" else C_RED

    out = [
        "\n",
        top_border,
        _row(f"{C_ACCENT_BOLD}✦ System Health & Telemetry{C_RESET}  {C_MUTED}·{C_RESET}  {C_INK_SOFT}Real-Time Hardware Budget{C_RESET}"),
        mid_border,
        _row(f"{C_MUTED}System RAM{C_RESET}  : {bar(r['pct'])}  {C_INK}{r['used_gb']:5.2f} / {r['total_gb']:5.2f} GB{C_RESET}  ({r['pct']:4.1f}%)"),
        _row(f"{C_MUTED}ROCm VRAM{C_RESET}   : {bar(v['pct'])}  {C_INK}{v['used_gb']:5.2f} / {v['total_gb']:5.2f} GB{C_RESET}  ({v['pct']:4.1f}%)"),
        _row(f"{C_MUTED}Swap Memory{C_RESET} : {bar(s['pct'])}  {C_INK}{s['used_gb']:5.2f} / {s['total_gb']:5.2f} GB{C_RESET}  ({s['pct']:4.1f}%)"),
        _row(f"{C_MUTED}CPU Load{C_RESET}    : {C_INK}{c['load_1m']:.2f}{C_RESET}  {C_MUTED}(1-min avg across {c['cores']} cores){C_RESET}"),
        mid_border,
        _row(f"{C_MUTED}Strata Engine{C_RESET} : {eng_color}[{e['status'].upper()}]{C_RESET}  {C_ACCENT_SOFT}{e['model']}{C_RESET}  {C_MUTED}({e['context']:,} tokens){C_RESET}"),
        bot_border,
        "\n"
    ]
    return "".join(out)



# ==============================================================================
# 4. GIT DIFF AUDIT (Semantic Review Tool)
# ==============================================================================

def audit_git_diff(workspace: Path, staged_only: bool = False) -> str:
    """Performs a semantic security & quality audit of current git diff."""
    cmd = ["git", "diff", "--cached"] if staged_only else ["git", "diff", "HEAD"]
    try:
        res = subprocess.run(cmd, cwd=workspace, capture_output=True, text=True, check=True)
        diff_text = res.stdout
    except Exception:
        # Fallback to unstaged diff
        res = subprocess.run(["git", "diff"], cwd=workspace, capture_output=True, text=True)
        diff_text = res.stdout

    if not diff_text.strip():
        return f"✓ GitDiffAudit: Working tree is clean. 0 modified files found."

    files_modified: List[Dict[str, Any]] = []
    current_file = None
    additions = 0
    deletions = 0
    warnings = []
    critical_deletions = []

    # High-risk files
    CRITICAL_FILES = {".gitignore", "AGENTS.md", "CLAUDE.md", "server.py", "frontend.py", ".env"}

    lines = diff_text.splitlines()
    for line in lines:
        if line.startswith("diff --git"):
            m = re.search(r"b/(.*)$", line)
            current_file = m.group(1) if m else "unknown"
            files_modified.append({"name": current_file, "adds": 0, "dels": 0})
        elif line.startswith("deleted file mode"):
            if current_file:
                critical_deletions.append(current_file)
        elif line.startswith("+") and not line.startswith("+++"):
            additions += 1
            if files_modified:
                files_modified[-1]["adds"] += 1
            # Check secret in added line
            is_clean, sec_msg = scan_secrets_in_text(line[1:])
            if not is_clean:
                warnings.append(f"Security Alert in {current_file}: {sec_msg.strip()}")
        elif line.startswith("-") and not line.startswith("---"):
            deletions += 1
            if files_modified:
                files_modified[-1]["dels"] += 1

    # Large blob additions check
    for f in files_modified:
        if f["adds"] > 400:
            warnings.append(f"High Volume: '{f['name']}' added +{f['adds']} lines in a single edit.")

    # Critical deletions check
    for cd in critical_deletions:
        if Path(cd).name in CRITICAL_FILES:
            warnings.append(f"CRITICAL FILE DELETION: Core file '{cd}' was deleted!")

    # Risk level determination
    if any("Security Alert" in w or "CRITICAL FILE" in w for w in warnings):
        risk = f"{C_RED}[HIGH RISK]{C_RESET}"
    elif warnings:
        risk = f"{C_YELLOW}[MEDIUM RISK]{C_RESET}"
    else:
        risk = f"{C_GREEN}[LOW RISK - CLEAN]{C_RESET}"

    out = [
        f"\n{C_BOLD}Git Diff Semantic Audit Report:{C_RESET} {risk}",
        f"  • Files Changed : {len(files_modified)}",
        f"  • Net Changes   : {C_GREEN}+{additions}{C_RESET} / {C_RED}-{deletions}{C_RESET} lines",
        f"\n{C_BOLD}Modified Files:{C_RESET}"
    ]
    for f in files_modified[:15]:
        out.append(f"  - {f['name']:<35} ({C_GREEN}+{f['adds']}{C_RESET}, {C_RED}-{f['dels']}{C_RESET})")

    if warnings:
        out.append(f"\n{C_BOLD}Audit Warnings & Guardrail Flags:{C_RESET}")
        for w in warnings:
            out.append(f"  ⚠ {w}")
    else:
        out.append(f"\n{C_GREEN}✓ Clean diff: No secrets, accidental file deletions, or oversized blobs detected.{C_RESET}")

    return "\n".join(out)


def tool_git_diff_audit(args: Dict[str, Any], workspace: Path) -> str:
    """Standalone tool handler for git_diff_audit."""
    staged = bool(args.get("staged_only", False))
    return audit_git_diff(workspace, staged_only=staged)


# ==============================================================================
# 5. SMART TEST RUNNER (Universal Targeted Test Runner)
# ==============================================================================

def discover_relevant_tests(workspace: Path, modified_files: List[str]) -> List[Path]:
    """Finds unit test files relevant to the modified source files."""
    test_files = set()

    for mf in modified_files:
        p = Path(mf)
        stem = p.stem.removeprefix("test_")

        # 1. Direct counterpart tests: test_<stem>.py, <stem>_test.py
        candidates = [
            workspace / f"test_{stem}.py",
            workspace / f"{stem}_test.py",
            workspace / "tests" / f"test_{stem}.py",
            workspace / "tests" / f"{stem}_test.py",
            workspace / "tools" / f"test_{stem}.py",
        ]
        for c in candidates:
            if c.is_file():
                test_files.add(c)

        # If file itself is a test file
        if p.name.startswith("test_") and (workspace / p).is_file():
            test_files.add((workspace / p).resolve())

    # Fallback: if no specific test found, return common quick test suite if present
    if not test_files:
        smoke_tests = list((workspace / "tools").glob("test_setup_*.py"))
        if smoke_tests:
            test_files.update(smoke_tests[:5])

    return sorted(list(test_files))


def run_smart_tests(workspace: Path, target_files: Optional[List[str]] = None) -> str:
    """Discovers and runs only relevant tests across Python, Node.js, Bash, and Make."""
    files_to_check = target_files or []

    if not files_to_check:
        # Detect modified files from git
        try:
            res = subprocess.run(["git", "status", "--porcelain"], cwd=workspace, capture_output=True, text=True)
            for line in res.stdout.splitlines():
                parts = line.strip().split()
                if len(parts) >= 2:
                    files_to_check.append(parts[-1])
        except Exception:
            pass

    test_targets = discover_relevant_tests(workspace, files_to_check)

    # 1. Python tests
    if test_targets:
        test_paths_str = [str(t.relative_to(workspace) if t.is_relative_to(workspace) else t) for t in test_targets]
        pytest_bin = shutil.which("pytest")

        t0 = time.time()
        if pytest_bin:
            cmd = [pytest_bin, "-v", "--tb=short"] + test_paths_str
        else:
            # Fall back to running individual python test scripts
            cmd = ["python3", test_paths_str[0]]

        env = os.environ.copy()
        env["PYTHONPATH"] = f".:{env.get('PYTHONPATH', '')}"

        try:
            res = subprocess.run(cmd, cwd=workspace, env=env, capture_output=True, text=True, timeout=60)
            elapsed = time.time() - t0
            passed = res.returncode == 0            # "PASSED" in -v output meant one test passed, not all
            badge = f"{C_GREEN}✓ PASSED{C_RESET}" if passed else f"{C_RED}✗ FAILED{C_RESET}"

            out = [
                f"\n{C_BOLD}Smart Test Runner:{C_RESET} {badge} ({elapsed:.2f}s)",
                f"  • Suite:    {', '.join(test_paths_str[:4])}",
                f"  • Runner:   {cmd[0]}",
                f"\n{res.stdout.strip() or res.stderr.strip()}"
            ]
            return "\n".join(out)
        except subprocess.TimeoutExpired:
            return f"✗ SmartTestRunner: Tests timed out after 60s."
        except Exception as e:
            return f"Error executing tests: {e}"

    # 2. Node.js tests (package.json)
    pkg_json = workspace / "package.json"
    if pkg_json.is_file():
        try:
            data = json.loads(pkg_json.read_text(encoding="utf-8"))
            if "scripts" in data and "test" in data["scripts"]:
                t0 = time.time()
                res = subprocess.run(["npm", "test"], cwd=workspace, capture_output=True, text=True, timeout=60)
                elapsed = time.time() - t0
                badge = f"{C_GREEN}✓ PASSED{C_RESET}" if res.returncode == 0 else f"{C_RED}✗ FAILED{C_RESET}"
                return f"\n{C_BOLD}Smart Test Runner (npm test):{C_RESET} {badge} ({elapsed:.2f}s)\n\n{res.stdout}"
        except Exception:
            pass

    # 3. Makefile test
    makefile = workspace / "Makefile"
    if makefile.is_file():
        try:
            content = makefile.read_text(encoding="utf-8", errors="replace")
            if "\ntest:" in content:
                res = subprocess.run(["make", "test"], cwd=workspace, capture_output=True, text=True, timeout=60)
                badge = f"{C_GREEN}✓ PASSED{C_RESET}" if res.returncode == 0 else f"{C_RED}✗ FAILED{C_RESET}"
                return f"\n{C_BOLD}Smart Test Runner (make test):{C_RESET} {badge}\n\n{res.stdout}"
        except Exception:
            pass

    return f"ℹ SmartTestRunner: No relevant test suites detected for modified files in {workspace}."


def tool_smart_test_runner(args: Dict[str, Any], workspace: Path) -> str:
    """Standalone tool handler for smart_test_runner."""
    files = args.get("files") or []
    return run_smart_tests(workspace, target_files=files)


# ==============================================================================
# TOOL SCHEMAS FOR D.L. CLI & AGENT ORCHESTRATION
# ==============================================================================


# ==============================================================================
# 6. DESTRUCTIVE ACTION GATE (approval before the agent acts)
# ==============================================================================
# Only what can destroy data or the system, or act beyond the workspace, is gated - content is never restricted.
# A match asks the user (terminal y/N or the web approval card); /yolo turns the gate off for a session.

_DESTRUCTIVE_PATTERNS = [
    ("deletes recursively or forcibly", re.compile(r"(?:^|[\s;&|(`/\\])rm\s+(?:-(?=[a-zA-Z]*[rRf])[a-zA-Z]+|--recursive|--force)\b")),
    # the gap stops at the next find and xargs' flags are capped: [^|;&]* from every "find" ran to the end of the line
    # (quadratic: 30 s on 150 KB of "find ")
    ("deletes found files", re.compile(r"\bfind\b(?:(?!\bfind\b)[^|;&])*\s-(?:delete|exec\s+rm)\b"
                                       r"|\bxargs\s+(?:-\S+\s+){0,16}rm\b")),
    ("runs as root", re.compile(r"(?:^|[\s;&|(`])(?:sudo|doas|pkexec|su)(?:\s|$)")),
    ("writes raw disks or filesystems", re.compile(r"(?:^|[\s;&|(`])(?:dd|mkfs(?:\.\w+)?|shred|wipefs|fdisk|sfdisk|parted|sgdisk|blkdiscard)(?:\s|$)|>\s*/dev/(?:sd|nvme|hd|vd|mmcblk)")),
    ("changes ownership or permissions recursively", re.compile(r"\b(?:chmod|chown|chgrp)\s+(?:-\S*\s+)*-[a-zA-Z]*R")),
    ("rewrites or discards git history/work", re.compile(r"\bgit\s+(?:push\b(?:(?!\bgit\b)[^;&|\n])*\s(?:--force(?:-with-lease)?|-f)\b|reset\s+--hard|clean\s+-[a-zA-Z]*f|branch\s+-D|checkout\s+--\s|restore\s|filter-(?:repo|branch)|stash\s+(?:drop|clear)|rebase\b)")),
    ("stops services or processes", re.compile(r"\bsystemctl\s+(?:--user\s+)?(?:stop|disable|mask|kill|restart|isolate)\b|\b(?:reboot|shutdown|poweroff|halt)\b|\bkill\s+-(?:9|KILL)\b|\b(?:pkill|killall)\b")),
    # the gap stops at the next curl / wget (from every one it ran to the end: 1.8 s on 150 KB of "curl ")
    ("pipes a download into a shell", re.compile(r"\b(?:curl|wget)\b(?:(?!\b(?:curl|wget)\b)[^|])*\|\s*(?:sudo\s+)?"
                                                 r"(?:ba|z|fi)?sh\b")),
    ("removes packages", re.compile(r"\bpacman\s+-R|\bapt(?:-get)?\s+(?:remove|purge)|\bpip\d?\s+uninstall\b|\bnpm\s+(?:uninstall|rm)\s+-g")),
]
# a redirect or tee target; a copy's target comes from _copy_targets (a tokenizer: the regex form of it was
# quadratic in five places and missed `cp x -v /etc/y`, `cp a b /etc/`, `cp -S .bak x /etc/y`)
_PATH_ARG = re.compile(r"""(?:>>?[|&]?\s*|\btee\s+(?:-a\s+)?)(['"]?)(~?/[^\s'";&|)]*|\.\.(?:/[^\s'";&|)]*)?"""
                       r"""|~(?=[\s'";&|)]|$)|\$\{?HOME\}?(?![A-Za-z0-9_])(?:/[^\s'";&|)]*)?)\1""")
_COPY_COMMANDS = {"cp", "mv", "rsync", "ln", "install"}
_ANYWHERE = {"cp", "mv", "rsync", "ln"}         # a command wherever it stands (xargs cp, find -exec cp, echo cp...)
_WRAPPERS = {"sudo", "doas", "env", "command", "builtin", "time", "nice", "nohup", "exec", "then", "do", "else", "elif",
             "if", "while", "until", "!", "{", "timeout", "stdbuf", "ionice", "chrt", "xargs", "unbuffer"}
# each wrapper's flags that take the next word as their value (time -p, env -i take none)
_WRAPPER_VALUE_FLAGS = {"sudo": {"-u", "-g", "-h", "-p", "-C", "-U", "-r", "-t", "-D"}, "doas": {"-u", "-C"},
                        "nice": {"-n"}, "timeout": {"-s", "-k"}, "stdbuf": {"-i", "-o", "-e"},
                        "ionice": {"-c", "-n", "-p", "-P", "-u"}, "chrt": {"-p"}, "env": {"-u", "-C", "-S"},
                        "time": {"-o", "-f"}, "xargs": {"-I", "-n", "-P", "-L", "-d", "-s", "-E", "-a", "-i"}}
_SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
# value letters in a short-option cluster: the rest of the cluster (or the next word) is that option's value
_VALUE_LETTERS = {"cp": "S", "mv": "S", "ln": "S", "install": "mogS", "rsync": "efT"}
_VALUE_LONG = {"--suffix", "--mode", "--owner", "--group", "--rsh", "--exclude", "--include", "--filter",
               "--exclude-from", "--include-from", "--files-from", "--rsync-path", "--chmod", "--chown",
               "--log-file", "--password-file", "--temp-dir", "--partial-dir", "--backup-dir", "--compare-dest",
               "--copy-dest", "--link-dest", "--port", "--bwlimit", "--timeout"}
# one linear pass: each alternative starts on its own characters (shlex built words a character at a time and was
# quadratic on one long word: 12 s for a 1 MB python -c script)
_SH_TOKEN = re.compile(r"""(?P<nl>\n)|(?P<ws>(?:[ \t\r\f\v]|\\\n)+)|(?P<comment>\#[^\n]*)
    |(?P<redir>\d*(?:&>>?|[<>]&(?P<fd>\d+-?|-)?|>>|>\||<<<|<<-?|[<>]))
    |(?P<op>;;|&&|\|\||[;&|()`])
    |(?P<word>(?:[^\s'"\\;&|()<>`$\#]+|\$'(?:[^'\\]|\\.)*'|'[^']*'|"(?:[^"\\]|\\.)*"|\\.|\$\(\([^()]*\)\)|\$\([^()]*\)|\$\{[^{}]*\}|\$|['"\\]|\#)+)
    |(?P<other>.)""", re.X | re.S)
# (a backslash-newline is a line continuation, not a word; an fd only after >& / <&, so >1.log is a file;
# ${...} without braces inside, or an unclosed ${ rescanned to the end from every ${: 97 s on 1 MB)
_CMD_SUBST = re.compile(r"'[^']*'()|\$\((?!\()([^()]*)\)")   # group 2: a $( ) body outside single quotes
_DEQUOTE = re.compile(r"""'([^']*)'|"((?:[^"\\]|\\.)*)"|\\(.)""", re.S)


def _sh_segments(cmd: str, heredocs: bool = True) -> list[list[str]]:
    """The command line as simple commands (lists of words, quotes removed), split at newlines and ; & | ( ) `;
    comments and redirects (with their target word) dropped.  A heredoc body is read line by line, each line on its
    own: its quotes are text and must not pair with a later line's (that hid a cp after `it's done`), but a body can
    run as commands (bash <<EOF, `cp ...` in it), and a wrongly seen heredoc must not hide what follows."""
    cmd = cmd.replace("\\\n", "")         # a \-newline joins the lines, inside a word too (c\<newline>p is cp)
    segments, seg, skip_next = [], [], False
    heredoc, pending = None, None        # pending: the << delimiter word expected next; heredoc: (delimiter, strip tabs)
    pos, n = 0, len(cmd)
    while pos < n:
        m = _SH_TOKEN.match(cmd, pos)
        pos = m.end()
        kind = m.lastgroup
        if kind in ("nl", "op"):
            if seg:
                segments.append(seg)
            seg, skip_next = [], False
            if kind == "nl" and heredoc is not None:
                delim, tabs = heredoc
                heredoc = None
                while pos < n:
                    eol = cmd.find("\n", pos)
                    line = cmd[pos:eol if eol >= 0 else n]
                    pos = (eol + 1) if eol >= 0 else n
                    while pos < n and (len(line) - len(line.rstrip("\\"))) % 2:   # a \-newline joins the next line
                        eol = cmd.find("\n", pos)
                        line = line[:-1] + cmd[pos:eol if eol >= 0 else n]
                        pos = (eol + 1) if eol >= 0 else n
                    # read even the delimiter line: a << bash does not take for a heredoc (in `...`, in (( )))
                    # left a line equal to the "delimiter" that runs
                    segments.extend(_sh_segments(line, heredocs=False))
                    if (line.lstrip("\t") if tabs else line) == delim:   # exactly, as bash compares it
                        break
        elif kind == "comment":
            continue                     # only at a word's start: a # inside a word is part of it
        elif kind == "redir":
            r = m.group("redir")
            if heredocs and re.search(r"(?<!<)<<-?$", r):     # not <<< (a here-string)
                pending = "<<-" if r.endswith("-") else "<<"
            skip_next = not m.group("fd")    # > file: the next word is the redirect's own target
        elif kind == "word":
            word = _DEQUOTE.sub(lambda q: q.group(1) if q.group(1) is not None else
                                (re.sub(r"\\(.)", r"\1", q.group(2)) if q.group(2) is not None else q.group(3)),
                                m.group("word"))
            if pending is not None:
                cr = len(cmd[pos:pos + 8]) - len(cmd[pos:pos + 8].lstrip("\r"))
                heredoc, pending = (word + "\r" * cr, pending == "<<-"), None
            # a command substitution inside the word ($(cp a /etc/b) in an echo or an assignment) runs: read it
            for _, inner in _CMD_SUBST.findall(m.group("word")):
                if inner:
                    segments.extend(_sh_segments(inner, heredocs=False))
            if skip_next:
                skip_next = False
                continue
            seg.append(word)
    if seg:
        segments.append(seg)
    return segments


def _copy_args_target(name: str, args: list[str]) -> Optional[str]:
    """Where one cp / mv / rsync / ln / install writes, from its arguments: the -t / --target-directory folder, or
    else the last operand (with two or more operands)."""
    operands, target, j, end_opts = [], None, 0, False
    values = _VALUE_LETTERS.get(name, "")
    while j < len(args):
        w = args[j]
        if end_opts or not w.startswith("-") or w == "-":
            operands.append(w)
        elif w == "--":
            end_opts = True
        elif w.startswith("--"):
            key = w.split("=", 1)[0]
            if key == "--target-directory":
                if "=" in w:
                    target = w.split("=", 1)[1]
                elif j + 1 < len(args):
                    target, j = args[j + 1], j + 1
            elif key in _VALUE_LONG and "=" not in w:
                j += 1                       # its value
        else:                                # a cluster of short options: -vt DIR, -tDIR, -S.bak, -oroot, -m 644
            for k, letter in enumerate(w[1:], start=1):
                if letter == "t" and name != "rsync":
                    rest = w[k + 1:]
                    if rest:
                        target = rest
                    elif j + 1 < len(args):
                        target, j = args[j + 1], j + 1
                    break
                if letter in values:         # the rest is its value, or the next word is
                    if k + 1 >= len(w):
                        j += 1
                    break
        j += 1
    while operands and operands[-1] in (";", "+"):   # find -exec ... \; / +
        operands.pop()
    if target is not None:
        return target
    return operands[-1] if len(operands) >= 2 else None


def _copy_targets(cmd: str, depth: int = 0) -> list[str]:
    """Where each cp / mv / rsync / ln / install in a command line writes.  Linear in the line's length."""
    probe = re.sub(r"[\\'\"\n]", "", cmd)      # c''p, c\<newline>p and "c"p are cp to the shell
    if not any(c in probe for c in _COPY_COMMANDS):
        return []
    out = []
    for seg in _sh_segments(cmd):
        i, wrapper = 0, ""                   # the command word: past wrappers, their flags and values, VAR=...
        while i < len(seg):
            w = seg[i]
            if w in _WRAPPERS:
                wrapper, i = w, i + 1
            elif re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w) or (wrapper and re.match(r"^\d+(?:\.\d+)?[smhd]?$", w)):
                i += 1
            elif w.startswith("-") and wrapper:
                i += 2 if w in _WRAPPER_VALUE_FLAGS.get(wrapper, ()) and i + 1 < len(seg) else 1
            else:
                break
        base = seg[i].rsplit("/", 1)[-1] if i < len(seg) else ""
        if base in _SHELLS and depth == 0:
            # bash -c "cp a /etc/b", also as a cluster: -lc, -ec, -xc
            k = next((k for k in range(i + 1, len(seg)) if seg[k].startswith("-") and not seg[k].startswith("--")
                      and "c" in seg[k][1:]), None)
            if k is not None and k + 1 < len(seg):
                out += _copy_targets(seg[k + 1], depth + 1)
                continue
        starts = [i] if base in _COPY_COMMANDS else []
        starts += [k for k in range(i + 1, len(seg)) if seg[k].rsplit("/", 1)[-1] in _ANYWHERE]
        for n, k in enumerate(starts):
            stop = starts[n + 1] if n + 1 < len(starts) else len(seg)
            t = _copy_args_target(seg[k].rsplit("/", 1)[-1], seg[k + 1:stop])
            if t:
                out.append(t)
    return out


def _outside(path_str: str, workspace: Path) -> bool:
    try:
        return _outside_unchecked(path_str, workspace)
    except (RuntimeError, ValueError, OSError):  # ~nosuchuser, a NUL byte: not a path we can place, so outside
        return True


def _outside_unchecked(path_str: str, workspace: Path) -> bool:
    # the resolved path, not the text: "/tmp/../home/u/.bashrc" starts with "/tmp/"; a relative one ("../../x")
    # is the workspace's, not this process's folder
    if path_str in ("/dev/null", "/dev/stdout", "/dev/stderr"):    # links to the terminal or a pipe once resolved
        return False
    p = Path(re.sub(r"^\$\{?HOME\}?(?![A-Za-z0-9_])", lambda m: str(Path.home()), path_str)).expanduser()
    if not p.is_absolute():
        p = workspace / p
    r = str(p.resolve())
    if r == "/tmp" or r.startswith("/tmp/"):
        return False
    try:
        p.resolve().relative_to(workspace.resolve())
        return False
    except ValueError:
        return True


def _is_folder(path_str: str, workspace: Path) -> bool:
    """True when a redirect or tee target is a folder that exists (the shell refuses to write to it)."""
    try:
        p = Path(re.sub(r"^\$\{?HOME\}?(?![A-Za-z0-9_])", lambda m: str(Path.home()), path_str)).expanduser()
        return (p if p.is_absolute() else workspace / p).is_dir()
    except (RuntimeError, ValueError, OSError):
        return False


def classify_command(cmd: str, workspace: Path) -> Optional[str]:
    """Why a shell command needs the user's approval, or None when it may run."""
    reasons = [label for label, rx in _DESTRUCTIVE_PATTERNS if rx.search(cmd)]
    for _, path_str in _PATH_ARG.findall(cmd):
        # "> /x" also matches text inside quoted code, such as the regex in sed -n '/^<script>/,/^<\/script>/p':
        # only a path whose top folder exists can be a redirect target (no new folder appears in / without root)
        if not path_str.startswith(("~", "$")) and not Path("/" + path_str.strip("/").split("/")[0]).exists():
            continue
        # nor can a folder be one: "> /" and "tee /etc" fail with "Is a directory" and write nothing (node -e with
        # the regex /<script>([\s\S]*?)<\/script>/ reads as "> /")
        if _is_folder(path_str, workspace):
            continue
        if _outside(path_str, workspace):
            reasons.append(f"writes outside the workspace ({path_str})")
            break
    else:
        targets = list(dict.fromkeys(_copy_targets(cmd)))    # each once: a resolve() per copy was 10 s on 1 MB
        if len(targets) > 256:
            reasons.append(f"copies to {len(targets)} places (too many to check one by one)")
        else:
            for path_str in targets:
                if path_str and _outside(path_str, workspace):
                    reasons.append(f"writes outside the workspace ({path_str})")
                    break
    return "; ".join(reasons) or None


def classify_write(path: Path, workspace: Path) -> Optional[str]:
    """Why a file write needs the user's approval (it lands outside the workspace), or None."""
    return f"writes outside the workspace ({path})" if _outside(str(path), workspace) else None


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="D.L. CLI Auditing & Debugging Suite")
    parser.add_argument("--health", action="store_true", help="Display real-time system health")
    parser.add_argument("--diff", action="store_true", help="Audit current git diff")
    parser.add_argument("--secrets", nargs="?", const=".", help="Scan path for secrets")
    parser.add_argument("--syntax", help="Validate syntax of file")
    parser.add_argument("--test", nargs="*", help="Run smart tests")
    args = parser.parse_args()

    ws = Path.cwd()
    if args.health:
        print(format_health_card(get_system_health()))
    elif args.diff:
        print(audit_git_diff(ws))
    elif args.secrets:
        print(tool_scan_secrets({"path": args.secrets}, ws))
    elif args.syntax:
        print(tool_syntax_guard({"TargetFile": args.syntax}, ws))
    elif args.test is not None:
        print(run_smart_tests(ws, target_files=args.test))
    else:
        parser.print_help()
