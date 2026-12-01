"""Terminal reporting."""

from __future__ import annotations

import json
import os
import sys

from .models import Detection, SolveResult

_RESET = "\033[0m"
_BOLD = "\033[1m"
_RED = "\033[31m"
_GREEN = "\033[32m"
_YELLOW = "\033[33m"


def _color(text: str, code: str) -> str:
    if not sys.stdout.isatty() or os.environ.get("NO_COLOR"):
        return text
    return f"{code}{text}{_RESET}"


def _short(text: str, width: int = 46) -> str:
    return text if len(text) <= width else text[: width - 3] + "..."


def print_detection(det: Detection) -> None:
    for key in ("provider", "type", "confidence", "status", "ctype", "sitekey",
                "action", "size", "enterprise", "ray", "is_cloudflare"):
        value = getattr(det, key)
        value = value.value if hasattr(value, "value") else value
        print(f"  {key:<14} {value}")
    if det.evidence:
        print(f"  {'evidence':<14} {'; '.join(det.evidence)}")


def print_result(result: SolveResult) -> None:
    state = _color("SOLVED", _GREEN) if result.success else _color("FAILED", _RED)
    print(f"\n{state}  {result.url}")
    print(f"  provider    {result.provider.value}")
    print(f"  solver      {result.solver}")
    print(f"  method      {result.method or '-'}")
    if result.challenge:
        print(f"  challenge   {result.challenge.type.value}")
    print(f"  status      {result.status}")
    print(f"  verified    {result.verified}")
    print(f"  elapsed     {result.elapsed:.2f}s")
    if result.clearance:
        print(f"  cf_clearance present ({len(result.clearance)} chars)")
    if result.token:
        print(f"  token       {result.token[:32]}...")
        print(f"  token_type  {result.token_type}")
    if result.cookies:
        print(f"  cookies     {', '.join(sorted(result.cookies))}")
    if result.jar_id:
        print(f"  jar_id      {result.jar_id}")
    if result.transcript:
        print(f"  transcript  {_short(result.transcript, 70)}")
    if result.error:
        print(f"  error       {_color(result.error, _YELLOW)}")


def print_batch(results: list[SolveResult]) -> None:
    solved = sum(1 for r in results if r.success)
    print()
    print(f"{'#':<4}{'STATUS':<10}{'PROVIDER':<12}{'TYPE':<34}{'METHOD':<12}{'TIME':<8}URL")
    print("-" * 128)
    for i, r in enumerate(results, 1):
        status = _color("OK", _GREEN) if r.success else _color("FAIL", _RED)
        ctype = r.challenge.type.value if r.challenge else "-"
        print(f"{i:<4}{status:<19}{r.provider.value:<12}{ctype:<34}"
              f"{(r.method or '-'):<12}{r.elapsed:<8.1f}{_short(r.url)}")
        if not r.success and r.error:
            print(f"    {_color(_short(r.error, 110), _YELLOW)}")
    print("-" * 128)
    print(f"{_color('solved', _BOLD)} {solved}/{len(results)} "
          f"({(solved / len(results) * 100) if results else 0:.1f}%)")


def to_json(results: list[SolveResult]) -> str:
    return json.dumps([r.to_dict() for r in results], indent=2)


def write_jsonl(results: list[SolveResult], path: str) -> int:
    with open(path, "w", encoding="utf-8") as fh:
        for r in results:
            fh.write(json.dumps(r.to_dict()) + "\n")
    return len(results)
