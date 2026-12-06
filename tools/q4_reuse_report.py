#!/usr/bin/env python3
"""How much of each prompt the engine read again, from the server's log (strata-server's journal).

Per request: each pass (a request is two when the thinking budget wraps up), with the prompt's tokens, how many the
engine reused, how many it read and how long that took; then totals per day.  The `done:` line names the reused
tokens of each pass ("reused 29000/29120 + 30150/30200 prompt tokens", from 2026-12-06).  Older lines have only
the prompt progress, so there the reused count is estimated from the first progress line (marked ~) and requests
whose reading took under a second show none.  The wrap-up's pass printed no progress there: its pause (the
seconds from "thinking budget reached" to the next line) is shown instead, and a long one was a re-read.

    tools/q4_reuse_report.py                      # today, from journalctl --user -u strata-server
    tools/q4_reuse_report.py --since 2026-12-06 --until 2026-12-07
    tools/q4_reuse_report.py --file server.log    # a saved log (journalctl -o short-iso), or - for stdin
    tools/q4_reuse_report.py --totals             # only the totals per day
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from dataclasses import dataclass, field

STAMP = re.compile(r"^(\d{4}-\d{2}-\d{2})T(\d{2}:\d{2}:\d{2})")
READING = re.compile(r"\[strata\] reading the prompt: ([\d,]+) of ([\d,]+) tokens, (\d+) s so far")
BUDGET = re.compile(r"\[strata\] thinking budget reached")
MAKING = re.compile(r"\[strata\] (?:thinking|answering|writing a tool call[^:]*): (\d+) of")
DONE = re.compile(r"\[strata\] done: (\d+) tokens in (\d+) s .*?\((\w+), cancel=(\w+)\)"
                  r"(?:.*?, reused ([\d/ +]+) prompt tokens)?")
FULL = 0.9            # a pass that read this share of a prompt of FULL_MIN tokens or more read it all again
FULL_MIN = 4096
CHUNK = 1024          # the prompt chunk of the engines on this PC (their progress lines), when a pass shows no whole one


def num(s: str) -> int:
    return int(s.replace(",", ""))


@dataclass
class Leg:
    prompt: int = 0
    reused: int | None = None
    estimated: bool = False
    read_s: int = 0
    pause_s: int | None = None                    # old logs: the silence after the budget line
    marks: list = field(default_factory=list)      # (done-so-far, of) from the progress lines

    def settle(self):
        if self.marks and not self.prompt:
            self.prompt = self.marks[-1][1]
        if self.reused is None and self.marks:
            # the first line comes after one chunk; the last chunk can be short, so a whole one sets the size
            first = self.marks[0][0]
            steps = [b[0] - a[0] for a, b in zip(self.marks, self.marks[1:]) if b[0] < b[1]]
            step = max(steps, default=CHUNK)
            self.reused, self.estimated = max(0, first - step), True

    @property
    def read(self) -> int | None:
        return None if self.reused is None else max(0, self.prompt - self.reused)

    @property
    def full(self) -> bool:
        return self.read is not None and self.prompt >= FULL_MIN and self.read >= FULL * self.prompt


@dataclass
class Request:
    day: str
    at: str
    legs: list
    tokens: int = 0
    seconds: int = 0
    finish: str = ""


def seconds(at: str) -> int:
    h, m, s = map(int, at.split(":"))
    return h * 3600 + m * 60 + s


def parse(lines) -> list[Request]:
    out, legs, last_of, budget_at, stuck = [], [Leg()], None, None, None
    for line in lines:
        m = STAMP.match(line)
        day, at = (m.group(1), m.group(2)) if m else ("?", "?")
        k = MAKING.search(line)
        if budget_at is not None and at != "?" and (k or DONE.search(line)):
            # the server repeats its count while the engine is silent: the pause ends when the count moves
            if k and stuck is None:
                stuck = int(k.group(1))
            elif not k or int(k.group(1)) != stuck:
                legs[-1].pause_s = (seconds(at) - budget_at) % 86400
                budget_at = None
        r = READING.search(line)
        if r:
            done, of, s = num(r.group(1)), num(r.group(2)), int(r.group(3))
            leg = legs[-1]
            if leg.marks and (of != last_of or s < leg.read_s):       # a pass of its own (the wrap-up's re-read)
                legs.append(Leg())
                leg = legs[-1]
            leg.marks.append((done, of))
            leg.read_s, last_of = s, of
            continue
        if BUDGET.search(line):
            legs.append(Leg())
            last_of = None
            budget_at, stuck = (seconds(at) if at != "?" else None), None
            continue
        d = DONE.search(line)
        if not d:
            continue
        if d.group(5):                                                   # the exact counts, one per pass
            read_s = {x.marks[-1][1]: x.read_s for x in legs if x.marks}     # each pass's progress, by its prompt
            legs = [Leg(prompt=prompt, reused=reused, read_s=read_s.get(prompt, 0))
                    for reused, prompt in (tuple(map(int, p.split("/"))) for p in d.group(5).split("+"))]
        for leg in legs:
            leg.settle()
        out.append(Request(day, at, [x for x in legs if x.prompt or x.marks or x.reused is not None
                                     or x.pause_s is not None],
                           int(d.group(1)), int(d.group(2)), d.group(3)))
        legs, last_of, budget_at = [Leg()], None, None
    return out


def fmt_leg(leg: Leg) -> str:
    if leg.reused is None and leg.pause_s is not None:
        return f"wrap-up pass, paused {leg.pause_s} s" + ("  PROBABLE RE-READ" if leg.pause_s >= 5 else "")
    if leg.reused is None:
        return f"prompt {leg.prompt:,}, reused ?, read {leg.read_s} s"
    t = "~" if leg.estimated else ""
    full = "  FULL RE-READ" if leg.full else ""
    return f"prompt {leg.prompt:,}, reused {t}{leg.reused:,}, read {t}{leg.read:,} in {leg.read_s} s{full}"


def report(reqs: list[Request], totals_only: bool = False) -> str:
    lines, days = [], {}
    for q in reqs:
        d = days.setdefault(q.day, {"requests": 0, "passes": 0, "prompt": 0, "read": 0, "read_s": 0, "full": 0,
                                    "full_s": 0, "second_pass_reads": 0, "paused": 0, "paused_s": 0})
        d["requests"] += 1
        for i, leg in enumerate(q.legs):
            d["passes"] += 1
            d["prompt"] += leg.prompt
            d["read"] += leg.read or 0
            d["read_s"] += leg.read_s
            if leg.pause_s is not None and leg.pause_s >= 5:
                d["paused"] += 1
                d["paused_s"] += leg.pause_s
            if leg.full:
                d["full"] += 1
                d["full_s"] += leg.read_s
                d["second_pass_reads"] += i > 0
        if not totals_only:
            legs = "; ".join(fmt_leg(x) for x in q.legs) or "nothing read"
            lines.append(f"{q.day} {q.at}  {q.tokens:>6} tokens {q.seconds:>4} s ({q.finish})  {legs}")
    if lines:
        lines.append("")
    for day, d in days.items():
        lines.append(f"{day}: {d['requests']} requests, {d['passes']} passes; prompts {d['prompt']:,} tokens, read "
                     f"{d['read']:,} ({d['read_s']} s); {d['full']} full re-reads ({d['full_s']} s), "
                     f"{d['second_pass_reads']} of them inside a reply"
                     + (f"; {d['paused']} wrap-up pauses of 5 s or more ({d['paused_s']} s)" if d["paused"] else ""))
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--since", default="today")
    ap.add_argument("--until")
    ap.add_argument("--unit", default="strata-server")
    ap.add_argument("--file", help="a saved log (journalctl -o short-iso), - for stdin")
    ap.add_argument("--totals", action="store_true", help="only the totals per day")
    a = ap.parse_args(argv)
    if a.file:
        src = sys.stdin if a.file == "-" else open(a.file, encoding="utf-8", errors="replace")
        text = src.read()
    else:
        cmd = ["journalctl", "--user", "-u", a.unit, "-o", "short-iso", "--no-pager", "--since", a.since]
        if a.until:
            cmd += ["--until", a.until]
        text = subprocess.run(cmd, capture_output=True, text=True, errors="replace").stdout
    print(report(parse(text.splitlines()), a.totals))
    return 0


if __name__ == "__main__":
    sys.exit(main())
