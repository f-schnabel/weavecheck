# weavecheck

Property-based testing for DataWeave. weavecheck generates inputs from DataWeave types, runs scripts and module
functions on a real DataWeave engine, and shrinks every failure to a minimal input (via
[Hypothesis](https://hypothesis.works)). Specs are DataWeave too.

Status: prototype.

## Run

Needs Java 17+ and the jars of a DataWeave runtime: a Mule runtime folder, or its
`services/mule-service-weave-*/lib`.

```sh
uv sync
export WEAVECHECK_DW_LIB=PATH/TO/mule-runtime      # or --dw-lib
uv run weavecheck examples/orders-xml               # all specs in a folder
uv run weavecheck examples/modules/Strings.dwl      # every typed function of a module
uv run weavecheck examples/refactor/new.spec.dwl --against examples/refactor/old.dwl
```

Options: `--examples N`, `--seed N`, `--save DIR` (counterexample inputs as files), `--modules DIR` (extra import
root; the nearest `src/main/resources`, else the file's folder, is one already). Exit code: 0 all checks hold,
1 a check failed, 2 spec or engine error.

## Specs

`x.spec.dwl` next to the script `x.dwl` it tests:

```dataweave
%dw 2.0
import * from types::Orders
input payload: OrdersXml application/xml    // generated, passed to x.dwl
output application/json
---
(rows: OrderRows) -> {                      // x.dwl's output; its type is the output contract
    "one row per order": sizeOf(rows) == sizeOf(payload.orders.*order default []),
}
```

- `input` directives: the inputs to generate, their types and MIME types (`application/json`, `application/xml`
  with arrays as repeated elements, `application/csv`; reader properties after the MIME type).
- Body: a function returning an object of named checks, each must be `true`. Parameters count by position, names
  are free: the script's output, then (optional) the `--against` script's output, e.g. `(x, old) -> {same: x == old}`.
- Always checked: the script runs without errors, and its output conforms to the first parameter's type.
- No script next to the spec (or a module there): the body takes no parameters and checks whatever it calls, e.g.
  `() -> {idempotent: slug(slug(s)) == slug(s)}`.

Types are read by the engine (`dw::core::Types`), so specs use full DataWeave type syntax and imported types.

## Modules without specs

`weavecheck Module.dwl` calls each public function with arguments generated from its parameter types (as DataWeave
literals, so dates are real dates) and checks it runs and returns its declared type. Functions with untyped,
function-typed or generic parameters, and overloads, are skipped with a note.

## Tests

`uv run pytest`; the end-to-end tests run only with `WEAVECHECK_DW_LIB` set.

## Next

- Inputs typed from RAML/OAS/JSON Schema/XSD; XML attributes and namespaces; more formats.
- Function arguments for function-typed and generic parameters.
- Compare several DataWeave versions; Mule flows via MUnit.
