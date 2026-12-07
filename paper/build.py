"""Copies the generated numbers and tables into main.tex, the supplement and the response letter.

main.tex contains blocks of the form

    %% BEGIN GENERATED tables/stats.tex
    ...
    %% END GENERATED tables/stats.tex

This script replaces the lines between the markers with the current content of
the named file (relative to paper/). The manuscript therefore compiles on its
own, without separate table files, and re-running the analysis followed by
this script updates every number in it. With --check it changes nothing and
exits with status 1 if any block is out of date, or if the text uses a macro
that numbers.tex does not define.

Usage:  python paper/build.py [--check]
"""

import re
import sys
from pathlib import Path

PAPER = Path(__file__).resolve().parent
MAIN = PAPER / "main.tex"
# The response letter quotes the same generated numbers.
# response_R1.tex is frozen as sent (revision 1); its numbers are not regenerated.
FILES = [MAIN, PAPER / "supplementary.tex", PAPER / "response_R2.tex",
         PAPER / "response_R3.tex", PAPER / "response_R4.tex",
         PAPER / "response_R5.tex"]
BLOCK = re.compile(r"^(%% BEGIN GENERATED (\S+)\n)(.*?)(^%% END GENERATED \2\n)",
                   re.MULTILINE | re.DOTALL)


def build(text: str) -> tuple[str, list[str]]:
    used = []

    def fill(m: re.Match) -> str:
        src = PAPER / m.group(2)
        if not src.exists():
            sys.exit(f"missing generated file: {src}")
        body = src.read_text(encoding="utf-8")
        if not body.endswith("\n"):
            body += "\n"
        used.append(m.group(2))
        return m.group(1) + body + m.group(4)

    return BLOCK.sub(fill, text), used


def undefined_macros(text: str) -> list[str]:
    numbers = PAPER / "tables" / "numbers.tex"
    defined = set(re.findall(r"\\newcommand\{\\([A-Za-z]+)\}", numbers.read_text(encoding="utf-8")))
    body = text.split("\\begin{document}", 1)[1]
    body = re.sub(r"(?<!\\)%.*", "", body)  # ignore comments
    candidates = set(re.findall(r"\\((?:n|m|lo|hi|p|d|g|red|lc|pct|err|mainErr|burst|rateBurst|"
                                r"tenPods|upDelay|podsAtBurst|cycle|first|after|podRatio|cpuMs|"
                                r"batch|nBatch|max|outside|delayOnGrid|periodicPod|burstyPod|cpuPod|minReady|"
                                r"readyFail|restarts|blindMax|warn|open|trough|steady|rate|"
                                r"readyLag|delaySpread|mem|mde|holmAll|qAll|fx|tb|agr|io|priceNode|startupDelay)"
                                r"[A-Z][A-Za-z]*)\b", body))
    return sorted(c for c in candidates if c not in defined)


def main() -> None:
    check = "--check" in sys.argv
    bad = False
    for path in FILES:
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        new, used = build(text)
        missing = undefined_macros(new)
        if missing:
            bad = True
            print(f"{path.name}: macros used but not defined in tables/numbers.tex:")
            print("  " + " ".join("\\" + m for m in missing))
        if check:
            stale = new != text
            bad = bad or stale
            print(f"{path.name}: generated blocks are " + ("OUT OF DATE" if stale else "up to date"))
            continue
        path.write_text(new, encoding="utf-8")
        print(f"{path.name}: filled {len(used)} generated blocks: {', '.join(used)}")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
