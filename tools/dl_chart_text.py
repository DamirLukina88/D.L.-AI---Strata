"""dl_chart_text.py - the charts in Ray's answers, for a terminal.

Ray writes the numbers of a chart as JSON in a ```chart block, and leaves their sum to the page that draws it
(CHART_RULE in dl_prompt.py, serve/web/app-12-chart.js).  A terminal shows the same numbers as a small table with bars,
and the sum.  Everything else passes through as it comes, word by word; only a line that may become the start of such a
block waits until that is decided.

    shown = ChartText()
    write(shown.feed(piece)) ... write(shown.end())
"""
from __future__ import annotations

import json
import math
import re
from decimal import Decimal

BAR = 24            # the longest bar, in letters
LABEL = 28          # the longest label; a longer one is cut


def _text(x, most: int = LABEL) -> str:
    s = " ".join(str(x).split()) if isinstance(x, (str, int, float)) and not isinstance(x, bool) else ""
    s = "".join(c for c in s if c.isprintable())                  # no escape sequences from the model in the terminal
    return s if len(s) <= most else s[:most - 1] + "…"


def _number(x):
    """A value of the chart as Decimal, None for a gap; ValueError when it is no number."""
    if x is None or (isinstance(x, str) and not x.strip()):
        return None
    if isinstance(x, bool) or not isinstance(x, (int, float, str)) or not math.isfinite(float(x)) or abs(float(x)) >= 1e15:
        raise ValueError("not a number")
    return Decimal(str(x).strip())


def _say(d: Decimal | None) -> str:
    if d is None:
        return "–"
    s = f"{d:,f}"
    return s.rstrip("0").rstrip(".") if "." in s else s


def chart_lines(body: str) -> list[str] | None:
    """The lines for the chart in `body`; None when it is none (the page shows such a block as it is, too)."""
    try:
        d = json.loads(body)
        if not isinstance(d["labels"], list) or not isinstance(d["series"], list) or not all(isinstance(s["values"], list) for s in d["series"]):
            return None
        labels = [_text(x) for x in d["labels"]]
        series = [(_text(s.get("name"), 16), [_number(v) for v in s["values"]]) for s in d["series"]]
    except (ValueError, TypeError, KeyError, AttributeError, ArithmeticError, RecursionError):
        return None
    if not labels or not series or any(len(v) != len(labels) or all(x is None for x in v) for _, v in series):
        return None
    sums = [sum((x for x in v if x is not None), Decimal(0)) for _, v in series]
    one = series[0][1] if len(series) == 1 else None
    whole = sums[0] if d.get("type") == "pie" and one and sums[0] > 0 and all(x is not None and x >= 0 for x in one) else None
    rows = [(label, [_say(v[i]) for _, v in series]) for i, label in enumerate(labels)]
    if d.get("total") is True or whole:
        rows.append(("Total", [_say(s) for s in sums]))
    if one is None:
        rows.insert(0, ("", [name or f"Series {n}" for n, (name, _) in enumerate(series, 1)]))
    first = max(len(label) for label, _ in rows)
    wide = [max(len(cells[n]) for _, cells in rows) for n in range(len(series))]
    unit = _text(d.get("unit"), 30)
    out = [(_text(d.get("title"), 160) or "Chart") + (f" ({unit})" if unit else "")]
    top = max((x for x in one if x is not None), default=Decimal(0)) if one and all(x is None or x >= 0 for x in one) else Decimal(0)
    for i, (label, cells) in enumerate(rows):
        line = f"  {label:<{first}}  " + "  ".join(f"{c:>{w}}" for c, w in zip(cells, wide))
        if one and i < len(one) and one[i] is not None:
            if whole:
                line += f"  {float(one[i] / whole * 100):5.1f}%"
            if top > 0 and one[i] > 0:
                line += "  " + "█" * max(1, round(float(one[i] / top) * BAR))
        out.append(line)
    return out


class ChartText:
    """Ray's answer on its way to a terminal, piece by piece."""
    OPEN = "```chart"

    def __init__(self):
        self.line = ""                    # the line that is arriving, while it may still become the start of a chart
        self.passing = False              # the rest of this line is no start: it goes out as it comes
        self.block: list[str] | None = None        # the lines of a chart, without its first and last

    def _may_open(self, line: str) -> bool:
        s = line.lstrip(" \t").lower()
        return self.OPEN.startswith(s) or (s.startswith(self.OPEN) and s[len(self.OPEN)] in " \t" and "`" not in s[3:])

    def feed(self, text: str) -> str:
        out = []
        for part in re.findall(r"[^\n]*\n|[^\n]+", text):
            whole = part.endswith("\n")
            if self.passing:
                out.append(part)
                self.passing = not whole
                continue
            self.line += part
            if self.block is not None:
                if whole:
                    if self.line.strip() == "```":
                        out.append(self._close(self.line))
                    else:
                        self.block.append(self.line)
                    self.line = ""
            elif whole:
                if self._may_open(self.line.rstrip()) and self.line.strip().lower().startswith(self.OPEN):
                    self.head, self.block = self.line, []
                else:
                    out.append(self.line)
                self.line = ""
            elif not self._may_open(self.line):
                out.append(self.line)
                self.line, self.passing = "", True
        return "".join(out)

    def _close(self, last: str) -> str:
        lines, body = chart_lines("".join(self.block)), self.head + "".join(self.block) + last
        self.block = None
        return "\n".join(lines) + "\n" if lines else body

    def end(self) -> str:
        """What is left when the answer ends, also of a chart whose end is missing."""
        rest, self.line, self.passing = self.line, "", False
        if self.block is None:
            return rest
        if rest.strip() != "```":
            self.block.append(rest)
            rest = ""
        return self._close(rest).rstrip("\n")
