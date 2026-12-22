from __future__ import annotations

import sys
import tokenize
from pathlib import Path

ROOTS = (Path("src"), Path("tests"), Path("tools"))
RESET_TOKENS = {tokenize.NEWLINE, tokenize.INDENT, tokenize.DEDENT, tokenize.ENCODING}
SKIP_TOKENS = {tokenize.NL, tokenize.COMMENT, tokenize.ENDMARKER}


def scan_file(path: Path) -> list[str]:
    problems: list[str] = []
    with path.open("rb") as fh:
        tokens = list(tokenize.tokenize(fh.readline))
    at_statement_start = True
    for tok in tokens:
        if tok.type == tokenize.COMMENT:
            problems.append(f"{path}:{tok.start[0]}: comment")
        elif at_statement_start and tok.type in (
            tokenize.STRING,
            getattr(tokenize, "FSTRING_START", -1),
        ):
            problems.append(f"{path}:{tok.start[0]}: standalone string expression")
        if tok.type in RESET_TOKENS:
            at_statement_start = True
        elif tok.type not in SKIP_TOKENS:
            at_statement_start = False
    return problems


def main() -> int:
    problems: list[str] = []
    for root in ROOTS:
        if not root.exists():
            continue
        for path in sorted(root.rglob("*.py")):
            problems.extend(scan_file(path))
    for problem in problems:
        print(problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
