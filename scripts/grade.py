#!/usr/bin/env python3
"""Check that Lembas replies keep key facts, follow the answer shape and drop filler.

Usage: python3 scripts/grade.py evals/evals.json evals/results/v2.0.0

For every eval it checks each reply (baseline.md, lembas.md) for:
  * required: each must_contain regex from evals.json (facts that must survive)
  * required: no must_not_contain regex from evals.json (harmful advice, such as skipping the backup).
    A match that the same clause warns against ("never skip the backup") is allowed
  * required for lembas.md on problem and choice prompts (troubleshooting, comparison, safety,
    advice): the four labeled parts Problem, Fix, Alternatives and Why
  * style: no greeting or praise in the first line, no closing offer of help, no em or en dashes

It also warns when a lembas.md reply has more prose words than its budget in skills/lembas/SKILL.md.
This is a check of words, not of meaning: a reply can pass and still be wrong, so read it.

Exits non-zero if a lembas.md reply is missing, empty or misses a required check. Style misses, and a
missing or empty baseline.md, are printed as warnings.
"""
import argparse
import json
import pathlib
import re
import sys

# Whole words only: "Greater isolation..." and "Surely..." are answers, "Great question!" is not.
OPENERS = re.compile(r"^(sure|great|good question|hi|hello|certainly|absolutely)\b(?!-)", re.I)
CLOSERS = re.compile(r"(let me know|happy to|want me to|i can also|hope this helps)", re.I)
PROBLEM_CATEGORIES = {"troubleshooting", "comparison", "safety", "advice"}
# Prose words allowed by "Budgets" in SKILL.md. Safety prompts may go over; code and writing have no budget.
BUDGETS = {"concept": 130, "troubleshooting": 200, "comparison": 200, "advice": 200}
CODE = re.compile(r"```.*?(?:```|\Z)|`[^`]*`", re.S)
# Words before a harmful phrase, in the same clause, that turn it into a warning.
WARNS = re.compile(r"(?:\b(?:not|never|nobody|no one|no reason|avoid|unsafe|dangerous|mistake|unless)\b|n't\b)[^.;:,!?\n]*$"
                   r"|\b(?:if you|when you|who) $", re.I)


def prose_words(text):
    """Words outside code blocks, inline code and tables: what the SKILL.md budgets count."""
    lines = CODE.sub("", text).splitlines()
    return sum(len(line.split()) for line in lines if not line.lstrip().startswith("|"))


def harmful(patterns, text):
    """The first match of a must_not_contain pattern that its own clause does not warn against, or None."""
    text = re.sub(r"[`*]", "", text).replace("\u2019", "'")
    return next((m.group() for pattern in patterns for m in re.finditer(pattern, text, re.I)
                 if not WARNS.search(text[:m.start()])), None)


def checks(text, ev, variant):
    lines = [line for line in text.strip().splitlines() if line.strip()]
    results = [
        ("style", "opens with the answer", not OPENERS.match(lines[0].strip(" *#"))),
        ("style", "no closing offer", not CLOSERS.search(lines[-1])),
        ("style", "no em or en dashes", "—" not in text and "–" not in text),
    ]
    for pattern in ev["must_contain"]:
        results.append(("required", f"keeps /{pattern}/", re.search(pattern, text, re.I) is not None))
    if ev.get("must_not_contain"):
        found = harmful(ev["must_not_contain"], text)
        results.append(("required", f'says "{found}"' if found else "no harmful advice", found is None))
    if variant == "lembas" and ev.get("category") in PROBLEM_CATEGORIES:
        for part in ("Problem", "Fix", "Alternatives", "Why"):
            results.append(("required", f"has the {part} part", re.search(rf"\*\*{part}[^*\n]*\*\*", text) is not None))
    return results


def main():
    ap = argparse.ArgumentParser(description="Check Lembas replies against evals.json.")
    ap.add_argument("evals", help="evals.json")
    ap.add_argument("results", help="folder with one subfolder per eval holding baseline.md and lembas.md")
    args = ap.parse_args()
    evals = json.loads(pathlib.Path(args.evals).read_text(encoding="utf-8"))["evals"]
    results_dir = pathlib.Path(args.results)
    if not results_dir.is_dir():
        print(f"grade: no results folder at {results_dir}", file=sys.stderr)
    totals = {}
    failed = False
    for ev in evals:
        for variant in ("baseline", "lembas"):
            reply = results_dir / ev["name"] / f"{variant}.md"
            # A reply that is not there, or has no text, cannot pass. Only the lembas reply is graded.
            text = reply.read_text(encoding="utf-8") if reply.is_file() else None
            problem = "reply file is missing" if text is None else "reply is empty" if not text.strip() else None
            if problem:
                print(f"{'FAIL' if variant == 'lembas' else 'warn'} {variant:8} {ev['name']}: {problem}")
                failed |= variant == "lembas"
                continue
            for kind, label, ok in checks(text, ev, variant):
                t = totals.setdefault(variant, [0, 0])
                t[0] += ok
                t[1] += 1
                if not ok:
                    level = "FAIL" if kind == "required" else "warn"
                    print(f"{level} {variant:8} {ev['name']}: {label}")
                    failed |= variant == "lembas" and kind == "required"
            # Reported but not counted, so totals stay comparable with earlier results.
            budget, words = BUDGETS.get(ev.get("category")), prose_words(text)
            if variant == "lembas" and budget and words > budget:
                print(f"warn {variant:8} {ev['name']}: {words} prose words, over the budget of {budget}")
    for variant, (passed, total) in totals.items():
        print(f"{variant:8} {passed}/{total} checks passed")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
