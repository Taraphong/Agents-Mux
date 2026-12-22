"""Command line for the local evaluation engine."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any

from core.eval import runner, schema, store
from core.eval.schema import EvalValidationError


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def _status_counts(result: dict[str, Any]) -> str:
    return (
        f"status={result.get('status')} passed={result.get('passed', 0)} "
        f"failed={result.get('failed', 0)} errored={result.get('errored', 0)} "
        f"cases={result.get('cases_run', 0)}/{result.get('cases_total', 0)} "
        f"duration_ms={result.get('duration_ms', 0)}"
    )


def _print_run(result: dict[str, Any]) -> None:
    print(f"Run: {result.get('run_id')}")
    print(
        f"Suite: {result.get('suite_name')} ({result.get('suite_id')}) | "
        f"Provider: {result.get('provider')} | Model: {result.get('model')}"
    )
    print(_status_counts(result))
    usage = result.get("usage") or {}
    if usage:
        print(
            "Usage: "
            + ", ".join(f"{key}={value}" for key, value in sorted(usage.items()))
        )
    for item in result.get("results") or []:
        print(
            f"  [{item.get('status')}] {item.get('id')} ({item.get('latency_ms')} ms)"
        )
        if item.get("error"):
            print(f"    error: {item.get('error')}")
        for check in item.get("checks") or []:
            if not check.get("passed"):
                print(f"    failed {check.get('type')}: {check.get('detail')}")
        judge = item.get("judge")
        if isinstance(judge, dict):
            if judge.get("error"):
                print(f"    judge error: {judge.get('detail') or judge.get('error')}")
            elif not judge.get("passed"):
                print(
                    f"    judge failed: score={judge.get('score')} "
                    f"reason={judge.get('reason')}"
                )
    comparison = result.get("comparison")
    if isinstance(comparison, dict):
        regressions = comparison.get("regressions") or []
        improvements = comparison.get("improvements") or []
        if comparison.get("previous_run_id"):
            print(
                f"Compared with {comparison.get('previous_run_id')}: "
                f"{len(regressions)} regression(s), {len(improvements)} improvement(s)"
            )
            for item in regressions:
                print(
                    f"  regression: {item.get('id')} "
                    f"{item.get('from')} -> {item.get('to')}"
                )


def _cmd_list(args: argparse.Namespace) -> int:
    suites = schema.list_suites()
    if args.json:
        _print_json({"items": suites})
        return 0
    if not suites:
        print("No suites found in evals/suites")
        return 0
    for suite in suites:
        if suite.get("error"):
            print(f"{suite.get('id')}: ERROR {suite.get('error')}")
        else:
            judge = " judge" if suite.get("judge_enabled") else ""
            print(
                f"{suite.get('id')}: {suite.get('name')} "
                f"({suite.get('cases')} case(s){judge})"
            )
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    try:
        suite = schema.load_suite(args.suite)
    except (EvalValidationError, FileNotFoundError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    try:
        result = runner.run_suite(
            suite,
            provider=args.provider,
            model=args.model,
            max_cases=args.max_cases,
        )
    except EvalValidationError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    try:
        result = store.save_run(result)
    except (OSError, ValueError) as exc:
        print(f"Error: could not save the run: {exc}", file=sys.stderr)
        return 2
    if args.json:
        _print_json(result)
    else:
        _print_run(result)
    return 0 if result.get("status") == "passed" else 1


def _cmd_show(args: argparse.Namespace) -> int:
    try:
        result = store.load_run(args.run_id)
    except (FileNotFoundError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        _print_json(result)
    else:
        _print_run(result)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m core.eval",
        description="Run local evaluation suites and inspect saved runs.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    list_parser = subparsers.add_parser("list", help="List suites under evals/suites")
    list_parser.add_argument("--json", action="store_true", help="Print JSON output")
    list_parser.set_defaults(func=_cmd_list)

    run_parser = subparsers.add_parser("run", help="Run one suite")
    run_parser.add_argument(
        "suite", help="Suite name under evals/suites or a path to its JSON file"
    )
    run_parser.add_argument("--provider", help="Override the provider")
    run_parser.add_argument("--model", help="Override the model")
    run_parser.add_argument(
        "--max-cases", type=int, default=None, help="Run only the first N cases"
    )
    run_parser.add_argument("--json", action="store_true", help="Print JSON output")
    run_parser.set_defaults(func=_cmd_run)

    show_parser = subparsers.add_parser("show", help="Show one saved run")
    show_parser.add_argument("run_id", help="Run id from logs/evals")
    show_parser.add_argument("--json", action="store_true", help="Print JSON output")
    show_parser.set_defaults(func=_cmd_show)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
