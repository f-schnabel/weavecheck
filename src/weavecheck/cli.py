"""`weavecheck SPEC.toml...`: property-test DataWeave scripts against generated inputs on a real DataWeave engine."""

import argparse
import json
import sys
from pathlib import Path

from weavecheck.check import Outcome, check
from weavecheck.engine import Engine, EngineError, find_lib
from weavecheck.formats import Format
from weavecheck.spec import SpecError, load

EXTENSIONS = {Format.JSON: "json", Format.XML: "xml", Format.CSV: "csv"}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="weavecheck", description=__doc__)
    parser.add_argument("specs", nargs="+", type=Path, help="property spec files (TOML)")
    parser.add_argument("--examples", type=int, default=200, help="examples per property (default 200)")
    parser.add_argument("--seed", type=int, default=0, help="random seed (default 0)")
    parser.add_argument("--dw-lib", help="DataWeave jars: a Mule runtime folder or its weave service lib")
    parser.add_argument("--timeout", type=float, default=10.0, help="seconds per evaluation (default 10)")
    parser.add_argument("--save", type=Path, help="write each counterexample's inputs into this folder")
    args = parser.parse_args(argv)
    try:
        specs = [load(path) for path in args.specs]
        with Engine(find_lib(args.dw_lib), args.timeout) as engine:
            failed = 0
            for spec in specs:
                print(f"{spec.path}")
                for outcome in check(spec, engine, examples=args.examples, seed=args.seed):
                    failed += not outcome.passed
                    report(outcome)
                    if args.save and not outcome.passed:
                        save(outcome, args.save / spec.path.stem)
    except (SpecError, EngineError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    print(f"\n{failed} propert{'y' if failed == 1 else 'ies'} failed" if failed else "\nall properties hold")
    return 1 if failed else 0


def report(outcome: Outcome) -> None:
    if outcome.passed:
        print(f"  ok    {outcome.name}")
        return
    print(f"  FAIL  {outcome.name}")
    for line in outcome.reason.splitlines():
        print(f"        {line}")
    print("        minimal input:")
    for item in outcome.inputs:
        print(f"          {item.name} ({item.mime}):")
        for line in item.data.decode().splitlines() or [""]:
            print(f"            {line}")
    if outcome.output is not None and outcome.output.ok:
        print(f"        output: {outcome.output.describe()}")


def save(outcome: Outcome, folder: Path) -> None:
    target = folder / "".join(c if c.isalnum() else "-" for c in outcome.name).strip("-")
    target.mkdir(parents=True, exist_ok=True)
    for item in outcome.inputs:
        (target / f"{item.name}.{EXTENSIONS.get(Format(item.mime), 'txt')}").write_bytes(item.data)
    (target / "reason.txt").write_text(outcome.reason + "\n", encoding="utf-8", newline="\n")
    (target / "values.json").write_text(json.dumps(outcome.counterexample, indent=2), encoding="utf-8", newline="\n")


if __name__ == "__main__":
    sys.exit(main())
