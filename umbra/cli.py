"""Umbra Solver CLI."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import time
from pathlib import Path

from . import __version__, report, selftest
from .dispatcher import detect_url, solve_target
from .jars import JarStore
from .models import ChallengeType, Provider, SolveOptions, SolveResult
from .util import as_bool, as_float, kind_from, options_from, parse_proxy


def _options(args) -> SolveOptions:
    data = {k: v for k, v in vars(args).items() if v is not None}
    return options_from(data)


def add_solve_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--headless", action="store_true")
    p.add_argument("--timeout", type=float, default=60)
    p.add_argument("--proxy", help="host:port | user:pass@host:port | http://user:pass@host:port")
    p.add_argument("--profile")
    p.add_argument("--user-agent")
    p.add_argument("--engine", choices=["auto", "patchright", "playwright"], default="auto")
    p.add_argument("--clicks", type=int, default=12)
    p.add_argument("--no-verify", action="store_true")
    p.add_argument("--no-audio", action="store_true", help="disable local reCAPTCHA audio solving")
    p.add_argument("--audio-attempts", type=int, default=3)
    p.add_argument("--sitekey")
    p.add_argument("--action")
    p.add_argument("--type", dest="kind", help="v2|v2_invisible|v3|enterprise|enterprise_v2|enterprise_v3")
    p.add_argument("--chromium-path")
    p.add_argument("--ignore-https-errors", action="store_true")
    p.add_argument("--keep-open", action="store_true")
    p.add_argument("--save", action="store_true", help="persist a jar on success")
    p.add_argument("--cookies-out", help="write jar JSON to this path")
    p.add_argument("--json", action="store_true")
    p.add_argument("--json-out", help="write the result JSON to a file (clean, no logs)")


def _solve(args, solver: str) -> int:
    opts = _options(args)
    if args.no_verify:
        opts.verify = False
    if args.no_audio:
        opts.audio_enabled = False
    started = time.time()
    result = solve_target(
        args.url,
        opts,
        solver=solver,
        kind=kind_from(getattr(args, "kind", None)),
        sitekey=args.sitekey,
        action=args.action,
    )
    result.elapsed = result.elapsed or (time.time() - started)

    if args.save and result.success:
        result.jar_id = JarStore().save(result)
    if args.cookies_out and result.success:
        jar = {
            "url": result.url,
            "provider": result.provider.value,
            "solved_at": result.solved_at,
            "user_agent": result.user_agent,
            "cookies": result.cookies,
            "token": result.token,
            "token_type": result.token_type,
        }
        Path(args.cookies_out).write_text(json.dumps(jar, indent=2), encoding="utf-8")

    if args.json:
        payload = json.dumps(result.to_dict(), indent=2)
        print(payload)
        if getattr(args, "json_out", None):
            Path(args.json_out).write_text(payload, encoding="utf-8")
    else:
        report.print_result(result)
        if getattr(args, "json_out", None):
            Path(args.json_out).write_text(json.dumps(result.to_dict(), indent=2), encoding="utf-8")
        if result.jar_id:
            print(f"  jar file     data/jars/{result.jar_id}.json")
    return 0 if result.success else 1


def cmd_detect(args) -> int:
    opts = _options(args)
    det = detect_url(args.url, opts)
    if args.json:
        print(json.dumps({"ok": det.status is not None, "target": args.url,
                          "challenge": det.to_dict()}, indent=2))
    else:
        print(f"\n{args.url}")
        report.print_detection(det)
    return 0 if det.status is not None else 2


def cmd_solve(args) -> int:
    return _solve(args, "auto")


def cmd_cloudflare(args) -> int:
    return _solve(args, "cloudflare")


def cmd_recaptcha(args) -> int:
    return _solve(args, "recaptcha")


def cmd_hcaptcha(args) -> int:
    return _solve(args, "hcaptcha")


def cmd_serve(args) -> int:
    from .server import run

    run(args.host, args.port, args.reload)
    return 0


def cmd_jar(args) -> int:
    store = JarStore()
    if args.jar_action == "list":
        jars = store.list()
        if args.json:
            print(json.dumps(jars, indent=2))
            return 0
        print(f"{'ID':<14}{'PROVIDER':<12}{'TYPE':<34}{'VERIFIED':<9}URL")
        print("-" * 110)
        for j in jars:
            print(f"{j['id']:<14}{str(j['provider']):<12}{str(j['type']):<34}"
                  f"{str(j['verified']):<9}{j['url']}")
        return 0
    if args.jar_action == "show":
        print(json.dumps(store.load(args.id), indent=2))
        return 0
    if args.jar_action == "delete":
        removed = store.delete(args.id)
        print("deleted" if removed else "not found")
        return 0 if removed else 1
    if args.jar_action == "check":
        result = store.check(args.id, _options(args))
        if args.json:
            print(json.dumps(result.to_dict(), indent=2))
        else:
            report.print_result(result)
        return 0 if result.success else 1
    return 2


def cmd_batch(args) -> int:
    urls = [line.strip() for line in Path(args.file).read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.strip().startswith("#")]
    if not urls:
        print("no URLs in file", file=sys.stderr)
        return 2

    from concurrent.futures import ThreadPoolExecutor

    from .browser import DEFAULT_PROFILE

    base = _options(args).profile_dir or str(DEFAULT_PROFILE)
    workers = max(1, args.concurrency)

    def work(item):
        index, url = item
        try:
            opts = _options(args)
            opts.profile_dir = f"{base}-w{index % workers}"
            res = solve_target(url, opts, solver=args.solver)
            return res
        except Exception as exc:
            return SolveResult(url=url, success=False, error=str(exc))

    with ThreadPoolExecutor(max_workers=workers) as pool:
        results = list(pool.map(work, list(enumerate(urls))))

    if args.json:
        print(report.to_json(results))
    else:
        report.print_batch(results)

    if args.out:
        count = report.write_jsonl(results, args.out)
        print(f"\nwrote {count} rows -> {args.out}")
    return 0 if all(r.success for r in results) else 1


def cmd_selftest(args) -> int:
    ok, rows = selftest.run(verbose=not args.json)
    if args.json:
        print(json.dumps({"ok": ok, "cases": rows}, indent=2))
    else:
        print(f"\nfixture detection: {'PASS' if ok else 'FAIL'} ({len(rows)} cases)")

    live_ok = True
    if args.live:
        for url in args.live:
            result = solve_target(url, _options(args), solver=args.solver)
            live_ok = live_ok and result.success
            if args.json:
                print(json.dumps(result.to_dict(), indent=2))
            else:
                report.print_result(result)
    return 0 if (ok and live_ok) else 1


def cmd_doctor(args) -> int:
    checks: list[tuple[str, bool, str]] = []

    for module in ("playwright", "patchright", "starlette", "uvicorn", "vosk"):
        try:
            __import__(module)
            checks.append((module, True, "installed"))
        except Exception:
            required = module in ("playwright", "starlette", "uvicorn")
            checks.append((module, not required, "optional" if not required else "pip install " + module))

    import shutil

    checks.append(("ffmpeg", shutil.which("ffmpeg") is not None, "needed for reCAPTCHA audio"))
    cache = Path.home() / ".cache" / "ms-playwright"
    browsers = list(cache.glob("chromium-*")) if cache.exists() else []
    checks.append(("chromium", bool(browsers), str(browsers[-1]) if browsers else "playwright install chromium"))

    model = Path(os.environ.get("UMBRA_VOSK_MODEL", Path.home() / ".cache/umbra/vosk-model-small-en-us-0.15"))
    checks.append(("vosk model", model.exists(), str(model)))

    print()
    for name, ok, detail in checks:
        mark = report._color("OK  ", "\033[32m") if ok else report._color("MISS", "\033[33m")
        print(f"[{mark}] {name:<14} {detail}")
    print("\nCloudflare needs playwright + chromium. reCAPTCHA audio needs ffmpeg + vosk + model.")
    core = {"playwright", "starlette", "uvicorn", "chromium"}
    return 0 if all(ok for name, ok, _ in checks if name in core) else 1


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="umbra-solver",
        description="Umbra Solver: local Cloudflare / reCAPTCHA / hCaptcha solver + API.",
    )
    p.add_argument("--version", action="version", version=f"umbra-solver {__version__}")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="command", required=True)

    d = sub.add_parser("detect", help="classify the challenge on a URL")
    d.add_argument("url")
    d.add_argument("--proxy")
    d.add_argument("--user-agent")
    d.add_argument("--json", action="store_true")
    d.set_defaults(func=cmd_detect)

    s = sub.add_parser("solve", help="auto-detect and solve")
    s.add_argument("url")
    add_solve_args(s)
    s.set_defaults(func=cmd_solve)

    cf = sub.add_parser("cloudflare", help="solve a Cloudflare challenge")
    cf.add_argument("url")
    add_solve_args(cf)
    cf.set_defaults(func=cmd_cloudflare)

    rc = sub.add_parser("recaptcha", help="solve Google reCAPTCHA")
    rc.add_argument("url")
    add_solve_args(rc)
    rc.set_defaults(func=cmd_recaptcha)

    hc = sub.add_parser("hcaptcha", help="solve hCaptcha")
    hc.add_argument("url")
    add_solve_args(hc)
    hc.set_defaults(func=cmd_hcaptcha)

    b = sub.add_parser("batch", help="solve a file of URLs")
    b.add_argument("file")
    b.add_argument("--concurrency", type=int, default=2)
    b.add_argument("--solver", default="auto", choices=["auto", "cloudflare", "recaptcha", "hcaptcha"])
    b.add_argument("--out")
    add_solve_args(b)
    b.set_defaults(func=cmd_batch)

    j = sub.add_parser("jar", help="cookie/token jar store")
    j.add_argument("jar_action", choices=["list", "show", "check", "delete"])
    j.add_argument("id", nargs="?")
    j.add_argument("--json", action="store_true")
    j.add_argument("--proxy")
    j.add_argument("--user-agent")
    j.set_defaults(func=cmd_jar)

    srv = sub.add_parser("serve", help="run the HTTP API")
    srv.add_argument("--host", default=None)
    srv.add_argument("--port", type=int, default=None)
    srv.add_argument("--reload", action="store_true")
    srv.set_defaults(func=cmd_serve)

    st = sub.add_parser("selftest", help="fixture tests + optional live URLs")
    st.add_argument("--live", nargs="*", default=[])
    st.add_argument("--solver", default="auto", choices=["auto", "cloudflare", "recaptcha", "hcaptcha"])
    add_solve_args(st)
    st.set_defaults(func=cmd_selftest)

    doc = sub.add_parser("doctor", help="check engines, browsers, models")
    doc.set_defaults(func=cmd_doctor)
    return p


def main(argv: list[str] | None = None) -> int:
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except Exception:
        pass
    args = build_parser().parse_args(argv)
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        format="%(levelname)s %(name)s: %(message)s",
    )
    try:
        return int(args.func(args))
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130
