"""weavecheck PATH...: property-test DataWeave on generated inputs, on a real DataWeave engine.

PATH is a spec (`x.spec.dwl`), a script with a spec next to it, a module (each typed public function is called with
generated arguments and must return its declared type), or a folder (all specs in it).
"""

import argparse
import json
import random
import sys
import time
from importlib.metadata import version
from pathlib import Path

from weavecheck import dwl, junit
from weavecheck.check import Outcome, check
from weavecheck.download import DW_VERSION
from weavecheck.engine import Engine, EngineError, find_lib
from weavecheck.formats import EXTENSIONS, Format
from weavecheck.junit import Suite
from weavecheck.targets import Runner, SpecError, Target, function_targets, spec_target
from weavecheck.values import plain


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="weavecheck", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("paths", nargs="+", type=Path, help="specs, scripts, modules or folders")
    parser.add_argument("--against", type=Path, help="old script: its output is the spec body's second argument")
    parser.add_argument(
        "-n",
        "--examples",
        type=_positive,
        default=200,
        help="generated inputs per search (default 200); a target with k failing checks runs up to k+1 searches",
    )
    parser.add_argument(
        "--seed", type=_seed, default=0, help="random seed, or `random` (default 0: the same inputs every run)"
    )
    parser.add_argument(
        "--dw-lib", help="DataWeave jars: a Mule runtime folder or its weave service lib (default: download them)"
    )
    parser.add_argument(
        "--dw-version", default=DW_VERSION, help=f"DataWeave version to download (default {DW_VERSION})"
    )
    parser.add_argument("--modules", type=Path, action="append", default=[], help="extra module root (repeatable)")
    parser.add_argument("--timeout", type=float, default=10.0, help="seconds per evaluation (default 10)")
    parser.add_argument("--save", type=Path, help="write each counterexample's inputs into this folder")
    parser.add_argument("--junit", type=Path, help="write a JUnit XML report here (one test case per check)")
    parser.add_argument("--version", action="version", version=f"%(prog)s {version('weavecheck')}")
    args = parser.parse_args(argv)
    if args.seed is None:
        args.seed = random.randrange(2**32)
        print(f"seed {args.seed}")
    suites: list[Suite] = []
    try:
        paths = [found for path in args.paths for found in _expand(path)]
        if args.against and sum(_is_spec(p) for p in paths) != 1:
            raise SpecError("--against needs exactly one spec")
        roots = list(dict.fromkeys([*(p.resolve() for p in args.modules), *(dwl.module_root(p) for p in paths)]))
        with Engine(find_lib(args.dw_lib, args.dw_version), roots, args.timeout) as engine:
            runner = Runner(engine)
            failed = sum(_run(path, runner, args, suites) for path in paths)
    except (SpecError, EngineError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    finally:
        if args.junit:
            junit.write(suites, args.junit)
    print(f"\n{failed} check{'' if failed == 1 else 's'} failed" if failed else "\nall checks hold")
    return 1 if failed else 0


def _is_spec(path: Path) -> bool:
    return path.name.endswith(".spec.dwl")


def _expand(path: Path) -> list[Path]:
    if path.is_dir():
        return sorted(path.rglob("*.spec.dwl"))
    if _is_spec(path) or dwl.Source.read(path).body is None:
        return [path]
    spec = path.with_name(path.stem + ".spec.dwl")
    if not spec.is_file():
        raise SpecError(f"{path} is a script without a spec; write {spec.name} next to it")
    return [spec]


def _positive(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return value


def _seed(text: str) -> int | None:
    return None if text == "random" else int(text)


def _run(path: Path, runner: Runner, args: argparse.Namespace, suites: list[Suite]) -> int:
    targets: list[Target | str]
    if _is_spec(path):
        targets = [spec_target(runner, path, args.against)]
    else:
        targets = list(function_targets(runner, path, dwl.module_root(path)))
    failed = 0
    for target in targets:
        if isinstance(target, str):
            print(f"{target}", file=sys.stderr)
            continue
        print(target.name)
        start = time.monotonic()
        outcomes = check(target, runner, examples=args.examples, seed=args.seed)
        suites.append(Suite(target.name, outcomes, time.monotonic() - start))
        for outcome in outcomes:
            failed += not outcome.passed
            report(outcome)
            if args.save and not outcome.passed:
                save(outcome, args.save / Path(target.name).name.removesuffix(".spec.dwl").replace("::", "."))
    return failed


def report(outcome: Outcome) -> None:
    if outcome.passed:
        print(f"  ok    {outcome.name}")
        return
    print(f"  FAIL  {outcome.name}")
    for line in (outcome.reason or "").splitlines():
        print(f"        {line}")
    if outcome.inputs:
        print("        minimal input:")
    for item in outcome.inputs:
        print(f"          {item.name} ({item.mime}):")
        for line in item.data.decode().splitlines() or [""]:
            print(f"            {line}")
    if outcome.output is not None and outcome.output.ok:
        print(f"        output: {outcome.output.describe()}")


def save(outcome: Outcome, folder: Path) -> None:
    target = folder / ("".join(c if c.isalnum() else "-" for c in outcome.name).strip("-") or "check")
    target.mkdir(parents=True, exist_ok=True)
    for item in outcome.inputs:
        (target / f"{item.name}.{EXTENSIONS.get(Format(item.mime), 'txt')}").write_bytes(item.data)
    (target / "reason.txt").write_text(f"{outcome.reason}\n", encoding="utf-8", newline="\n")
    (target / "values.json").write_text(
        json.dumps(plain(outcome.counterexample), indent=2, ensure_ascii=False), encoding="utf-8", newline="\n"
    )


if __name__ == "__main__":
    sys.exit(main())
