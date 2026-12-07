"""Qwen4-35B-A3B's chat protocol, as serve needs it (the template is tests/data/qwen4/chat_template.jinja = tokenizer-compat/chat_template.jinja of the HF repo).

What differs from the Qwen3.8-Flash-Next template serve already knows (checked by tools/qwen4_tok_intake.py against the reference encoder and the owner's BF16
transcripts: every prompt token count equal, 8 turns up to 55,708 tokens):

  * Effort words are `xhigh`, `high`, `low`, `off` (default `high`).  The template writes `Reasoning effort is set to <word>.` as the whole system header and raises on
    anything else: `medium` and `max` are errors, and `enable_thinking=false` with a level other than `off` (or `enable_thinking=true` with `off`) is an error.
    Flash-Next's map sends `high` to `xhigh` and `medium` to `medium`: both are wrong here (`EFFORT` below is the Qwen4 map).
  * Thinking ON ends the generation prompt with `<think>` (no newline), OFF with `<think></think>`.  History turns are `<think>REASONING</think>CONTENT` with no newlines;
    with `reasoning_effort` off and no reasoning the turn is `<think></think>CONTENT`.
  * `preserve_thinking` (default true) keeps the reasoning of earlier turns; false keeps only the reasoning on and after the last user turn.
  * Tool calls are the Qwen3-coder XML serve's OutputParser already reads (`<tool_call>\\n<function=NAME>\\n<parameter=K>\\nV\\n</parameter>\\n</function>\\n</tool_call>`);
    a tool result is its own turn `<|im_start|>tool\\n...\\n<|im_end|>`, not a user turn with `<tool_response>`.
  * Stop ids: <|im_end|> 248046 and <|endoftext|> 248044.  Sampling defaults: thinking temperature 1.0 / top_p 0.95 / top_k 20; non-thinking 0.7 / 0.8 / 20 with presence penalty 1.5.
"""
from __future__ import annotations

SIGNATURE = "Reasoning effort is set to"            # the system header every Qwen4 prompt starts with (template source)
EFFORTS = ("xhigh", "high", "low", "off")
EOS_IDS = (248046, 248044)                          # <|im_end|>, <|endoftext|>
THINK_ID, THINK_END_ID = 248068, 248069
TOOL_CALL_ID, TOOL_CALL_END_ID = 248058, 248059
SAMPLING_THINKING = {"temperature": 1.0, "top_p": 0.95, "top_k": 20, "min_p": 0.0, "presence_penalty": 0.0, "repetition_penalty": 1.0}
SAMPLING_NON_THINKING = {"temperature": 0.7, "top_p": 0.8, "top_k": 20, "min_p": 0.0, "presence_penalty": 1.5, "repetition_penalty": 1.0}

#: chat_template_kwargs {"thinking_off_at_end": true} (this fork, 2026-12-06): the prompt's first sentence keeps the
#: requested level and only its end is the template's off form (`<think></think>`).  The engine reuses a prompt only
#: while the next one extends it, and the first sentence is token 0: a conversation that turns thinking off for one
#: turn and on again read itself from the start twice.  The history needs nothing: a reply without reasoning is
#: `<think></think>CONTENT` at any level.  Never passed to the template.
OFF_AT_END = "thinking_off_at_end"

#: chat_template_kwargs {"prompt_tools": [names]} (this fork, 2026-12-07): only these of the request's tools are written in
#: the system header, in the request's order; every declared tool stays callable (the parser gets them all).  The header
#: is the prompt's start, so a tool turned on mid-conversation changed it and the engine read the whole conversation
#: again; the client shows such a tool at the prompt's end instead (tools/dl_prompt.py conversation_tools).  Absent:
#: every tool, as before.  Never passed to the template.  The Qwen form (the coder) takes it too since 2026-12-07
#: (serve/service.py render_prompt's generic path); these names stay here.
PROMPT_TOOLS = "prompt_tools"

#: a client's word -> the template's `reasoning_effort` (None: thinking off)
EFFORT = {"none": None, "off": None, "minimal": None, "disabled": None, "false": None,
          "low": "low", "medium": "high", "high": "high", "xhigh": "xhigh", "max": "xhigh", "maximum": "xhigh"}


def is_qwen4_template(source: str) -> bool:
    """True for the Qwen4 template: the effort header and the Qwen3-coder tool-call form together."""
    return SIGNATURE in source and "<function={function-name}>" in source


def effort_kwargs(value) -> dict:
    """A client's reasoning effort -> the template kwargs.  Off is `enable_thinking=False` (the template maps it to `off`)."""
    if value is None or value == "":
        return {}
    if value is False:
        return {"enable_thinking": False}
    key = str(value).strip().lower()
    if key not in EFFORT:
        raise ValueError(f"unknown reasoning effort {value!r}: use off, low, high or xhigh")
    level = EFFORT[key]
    return {"enable_thinking": False} if level is None else {"reasoning_effort": level}


def template_kwargs(kwargs: dict) -> dict:
    """Request kwargs (possibly raw `chat_template_kwargs`) made safe for the template: an unknown or conflicting pair would make it raise.
    `reasoning_effort: off` becomes `enable_thinking: False`; `enable_thinking: False` wins over a level; `medium` / `max` are mapped like a client word."""
    out = dict(kwargs or {})
    out.pop(OFF_AT_END, None)
    out.pop(PROMPT_TOOLS, None)
    eff = out.get("reasoning_effort")
    if eff is not None:
        key = str(eff).strip().lower()
        level = EFFORT.get(key, "high")
        if level is None:
            out.pop("reasoning_effort")
            out["enable_thinking"] = False
        else:
            out["reasoning_effort"] = level
    if out.get("enable_thinking") is False:
        out.pop("reasoning_effort", None)
    elif out.get("enable_thinking") is True and out.get("reasoning_effort") == "off":
        out.pop("reasoning_effort")
    return out


def thinking_enabled(kwargs: dict) -> bool:
    """Does the rendered generation prompt end inside `<think>` (the parser then starts in reasoning)?  Off is `enable_thinking=False` or `reasoning_effort='off'`."""
    kw = kwargs or {}
    if kw.get(OFF_AT_END):
        return False
    return kw.get("enable_thinking") is not False and str(kw.get("reasoning_effort")).lower() != "off"


def end_thinking_off(rendered: str, kwargs: dict) -> str:
    """The rendered prompt with thinking off at its end only (OFF_AT_END): `</think>` after the generation prompt's
    `<think>`, as the template's own off form writes it (a control token once encoded).  Anything else is unchanged."""
    if (kwargs or {}).get(OFF_AT_END) and thinking_enabled(template_kwargs(kwargs)) and rendered.endswith("<think>"):
        return rendered + "</think>"
    return rendered


def tool_name(tool) -> str:
    """A request tool's name: the OpenAI form {"type": "function", "function": {"name": ...}} or a bare {"name": ...}."""
    if not isinstance(tool, dict):
        return ""
    fn = tool.get("function")
    return str((fn.get("name") if isinstance(fn, dict) else tool.get("name")) or "")


def header_tools(tools, kwargs: dict):
    """The tools the system header lists (PROMPT_TOOLS): the named ones, in the request's order; all of them without the key."""
    names = (kwargs or {}).get(PROMPT_TOOLS)
    if not isinstance(names, list) or not tools:
        return tools
    keep = {str(n) for n in names}
    return [t for t in tools if tool_name(t) in keep]
