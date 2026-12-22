# weavecheck

Property-based testing for [DataWeave](https://docs.mulesoft.com/dataweave/latest/). weavecheck generates inputs from
DataWeave types, runs your scripts and module functions on a real DataWeave engine, and shrinks every failure to a
minimal input (via [Hypothesis](https://hypothesis.works)).

This [DataWeave spec](examples/orders-xml/transform.spec.dwl) checks that
[`transform.dwl`](examples/orders-xml/transform.dwl) produces one JSON row per XML order and preserves the order IDs.

```dataweave
%dw 2.0
import * from types::Orders
// weavecheck generates this XML input
input payload: OrdersXml application/xml
---
// rows is the output of transform.dwl
(rows: OrderRows) -> {
    "one row per order": sizeOf(rows) == sizeOf(payload.orders.*order default []),
    "ids kept": (rows map $.id) == ((payload.orders.*order default []) map ($.id as Number))
}
```

weavecheck generates XML from [`OrdersXml`](examples/orders-xml/types/Orders.dwl) and finds a crash with just one order.

```console
$ uvx weavecheck examples/orders-xml/transform.spec.dwl
examples/orders-xml/transform.spec.dwl
  FAIL  runs without errors
        RUNTIME: You called the function 'map' with these arguments:
          1: Object ({id: "0",customer: null})
        minimal input:
          payload (application/xml):
            <orders><order><id>0</id><customer></customer></order></orders>
```

With one `<order>`, `payload.orders.order` gives `map` an object. The [fixed script](examples/orders-xml/fixed.dwl)
uses `payload.orders.*order default []` to get an array for any number of orders.

Status: alpha. Not affiliated with or endorsed by MuleSoft or Salesforce.

## Requirements

- [uv](https://docs.astral.sh/uv/)
- Java 17+ (a JDK, not just a JRE), from `JAVA_HOME` or `PATH`

`uvx` gets Python if needed, and weavecheck downloads the DataWeave runtime on first run
([details](#dataweave-runtime)).

## Run

Run `uvx weavecheck MyModule.dwl` in your project to use the [PyPI release](https://pypi.org/project/weavecheck/).
To try the bundled examples, run these commands from the repository root.

```sh
uvx weavecheck examples/orders-xml               # all specs in a folder
uvx weavecheck examples/modules/Strings.dwl      # every typed function of a module
uvx weavecheck examples/refactor/new.spec.dwl --against examples/refactor/old.dwl
```

For unreleased features, use `uv run weavecheck` from the repository root.

| Option | Meaning |
|---|---|
| `-n`, `--examples N` | generated inputs per search (default 200); a target with k failing checks runs up to k+1 searches |
| `--seed N` / `--seed random` | random seed (default 0: every run tries the same inputs, so CI is reproducible) |
| `--against OLD` | old script; its output is the spec body's second argument |
| `--save DIR` | write each counterexample's inputs (and `values.json`, `reason.txt`) to files |
| `--junit FILE` | JUnit XML report for CI: a test suite per target, a test case per check |
| `--dw-lib DIR` / `--dw-version V` | own DataWeave jars / version to download (default 2.13.1) |
| `--modules DIR` | extra import root; the nearest `src/main/resources`, else the file's folder, is one already |
| `--timeout S` | seconds per evaluation (default 10); a hung engine is restarted |

Exit code: 0 all checks hold, 1 a check failed, 2 spec or engine error.

### DataWeave runtime

weavecheck does not ship the DataWeave jars: they are under MuleSoft's license, not an open-source one. On first run it
downloads DataWeave 2.13.1 (`--dw-version` for another) and its dependencies from MuleSoft's public Maven repository
and Maven Central into `~/.cache/weavecheck` (`WEAVECHECK_CACHE`), checking SHA-1 sums.

To use your own jars, set `--dw-lib` or `WEAVECHECK_DW_LIB` to a Mule 4 runtime folder or its
`services/mule-service-weave-*/lib`. Tested with DataWeave 2.9.19 and 2.13.1.

## Specs

Put `x.spec.dwl` next to the script `x.dwl` it tests. In the example above, weavecheck passes the generated
`payload` to `transform.dwl`, checks its output against `OrderRows`, then passes that output to the spec as `rows`.

- Each `input` directive declares a name, type and [input format](#input-formats). Put reader properties after
  the MIME type.
- No `output` directive needed: weavecheck ignores one.
- Body: a function returning an object of named checks; each must be `true`. Parameters count by position, names are
  free: the script's output, then (optional) the `--against` script's output, e.g. `(x, old) -> {same: x == old}`.
- Always checked: the script runs without errors, and its output conforms to the first parameter's type.
- `var assume`: a condition on the inputs; inputs where it is false are skipped (neither tested nor shrunk to). For
  rules across inputs, e.g. `var assume = (payload.checkIn as Date) < (payload.checkOut as Date)`
  ([example](examples/stays/nights.spec.dwl)). Restrict single values with [type metadata](#restricting-values)
  instead: it generates only valid values, where `assume` discards invalid ones. weavecheck reports an `assume` that
  fails to evaluate, and one that is false for every generated input.
- No script next to the spec (or a module there): the body takes no parameters and checks whatever it calls, e.g.
  `() -> {idempotent: slug(slug(s)) == slug(s)}`.

The engine reads the types (`dw::core::Types`), so specs use full DataWeave type syntax and import types from your
modules. A script cannot export its types; put shared ones in a module that both import.

### Input formats

Use `uv run weavecheck` from this checkout for the new formats. The PyPI 0.1.0 release supports the first four.

| MIME type | Generated input |
|---|---|
| `application/json` | JSON values |
| `application/xml` | An object with one root element |
| `application/csv` | An array of objects with named scalar columns |
| `application/dw` | DataWeave values, including dates, ranges and attributes |
| `application/java` | Native Java maps, lists, strings, numbers, booleans and nulls, saved as JSON |
| `text/plain` | A UTF-8 string |
| `application/octet-stream` | Raw `Binary` bytes, displayed as base64 and saved as `.bin` |
| `application/x-www-form-urlencoded` | An object with scalar fields. Use `tag*: String` for repeated keys. The reader returns strings. |
| `multipart/form-data` | An object with named parts. Strings become text, binary values become octet streams, other values become JSON. |
| `application/yaml` | A flow-style YAML document |
| `application/x-ndjson` | An `Array<T>` with one JSON value per line |

Aliases include `text/xml`, `text/csv`, `application/x-csv`, `text/json`, `application/x-json`, `application/*+json`,
`application/*+xml`, `text/yaml`, `text/x-yaml`, `application/x-yaml` and `application/ndjson`.
Java and YAML inputs require unique keys. Java inputs use JSON-compatible values, with dates and binary data
represented as strings. With `--dw-lib`, include the DataWeave YAML and NDJSON modules to use those readers.
The automatic download includes both.

For multipart requests, declare the fields by name. DataWeave exposes each part's headers and content under `parts`.

```dataweave
%dw 2.0
input payload: {note: String, file: Binary} multipart/form-data
---
() -> {
    "text field": payload.parts.note.content is String,
    "file upload": payload.parts.file.content is Binary
}
```

You can also declare the full shape, e.g. `{parts: {file: {content: Binary}}}`. The encoder supplies the headers.

## Modules without specs

`uvx weavecheck Module.dwl` calls each public function with arguments generated from its parameter types and checks that
it runs and returns its declared type. Type parameters get their upper bound (`T <: Number`: numbers), else any
value; so do untyped parameters. Each overload is a target of its own (dispatch picks it by the arguments' types).
Functions with function-typed parameters are skipped with a note.

### Expected errors

Automatic module checks report any uncaught error as a failure, including a deliberate `fail()`. If certain inputs
are outside the function's contract, restrict them with [type metadata](#restricting-values) or a spec's `var assume`.

If rejection is part of the contract, test it explicitly. Suppose `Orders.dwl` defines
`quantity(n: Number)` to return `n` for nonnegative numbers and call `fail("negative quantity")` otherwise.
Use [`try`](https://docs.mulesoft.com/dataweave/latest/dw-runtime-functions-try) to check both outcomes in
`Orders.spec.dwl`. Run `uvx weavecheck Orders.spec.dwl`.

```dataweave
%dw 2.0
import try from dw::Runtime
import quantity from Orders
input n: Number application/json
var attempt = try(() -> quantity(n))
---
() -> {
    "quantity": if (attempt.success)
        n >= 0 and attempt.result == n
    else
        n < 0 and attempt.error.kind == "UserException" and attempt.error.message == "negative quantity"
}
```

Call the function inside the spec. If a paired script throws, weavecheck reports the error before the spec body runs.

## What gets generated

| Type | Values |
|---|---|
| `String` | random Unicode (also long), plus edge cases: `""`, blanks, `"0"`, `"007"`, `"1e3"`, `"true"`, `"null"`, `"NaN"`, newlines, quotes, `<`, `&amp;`, `$(x)`, emoji, zero-width and RTL characters |
| `Number` | integers of any size, doubles, exact decimals; `0.1`, `-0.0`, `1E+400`, `1E-400`, 30-digit decimals, 2^63 |
| `Boolean`, `Null`, literals, unions | as declared |
| `Date`, `DateTime`, `LocalDateTime`, `Time`, `LocalTime` | years 1–9999, leap days, offsets from -12:00 to +14:00 including +05:45 |
| `Period`, `TimeZone`, `Binary`, `Range` | ISO periods (with time parts), offsets and zone ids, bytes, `a to b` |
| `Array<T>` | 0–6 items (XML: repeated elements, so one item reads as an object) |
| `{a: T, b?: U}` | `b` present or absent; extra keys only through `_` |
| `{_: T}` / `{_?: T}` | 1–3 / 0–3 keys of any name (JSON: also `""`, `" "`, `"$"`) |
| `{k*: T}` | the key repeated 1–3 times |
| `{k @(id: Number): T}` | XML attributes (and DataWeave values); JSON has none |
| `ns#key` | XML namespaces |
| recursive types | depth-limited trees |
| `Any` | JSON-like values (XML: text and elements; `application/dw`: also dates) |
| `Object` | any object |

NaN and Infinity do not exist in DataWeave: numbers are exact decimals, so weavecheck tests huge and very precise
numbers instead. Outputs are read with exact decimals too.

Output checks are deep (every array item, every key); the engine's own `is` and parameter checks look at arrays
shallowly. Not checked on outputs: attributes, closed (`{| |}`) and ordered (`{- -}`) objects.

### Restricting values

Type metadata with JSON Schema keywords restricts generated values and is checked on outputs
([example](examples/modules/Pricing.dwl)):

```dataweave
type Cents = Number {minimum: 0, multipleOf: 1}
type Currency = String {pattern: "^[A-Z]{3}\$"}
fun share(amount: Cents, people: Number {minimum: 1, maximum: 50}): Cents = floor(amount / people)
```

| Type | Keywords |
|---|---|
| `Number` | `minimum`, `maximum`, `exclusiveMinimum`, `exclusiveMaximum`, `multipleOf` |
| `String` | `minLength`, `maxLength` (UTF-16 units, as `sizeOf`), `pattern` |
| `Array<T>` | `minItems`, `maxItems` |

- `pattern` is unanchored and `$` is the end of the text, as in JSON Schema. Escape `$` in DataWeave strings (`\$`).
  Patterns Python cannot read (e.g. `\p{Alpha}`) skip the target with a note.
- Generated values still include edge cases (bounds, `"007"`, `1E+400`...) that satisfy the keywords.
- DataWeave ignores this metadata in calls and dispatch, but `5 is Cents` is `false` (`is` compares metadata).
- Other metadata (`format`, `class`...) is ignored. Intersections apply both sides' keywords.

## Side effects and reproducibility

Use deterministic scripts, functions and specs. weavecheck runs many inputs while searching and shrinking, and
caches results for identical scripts and inputs. A file write or API call can happen many times, while a cached
result can hide changes to external state.

- `read()` parses a string or binary value. `write()` returns serialized data. Neither requires file access.
- Prefer fixed fixtures over live `readUrl()` calls. Pass timestamps and IDs as inputs instead of calling
  `now()` or `uuid()` inside the function under test.

## Security

Run weavecheck only on code you trust. Specs, scripts and modules can call Java and read files.

## Tests

`uv run pytest` (end-to-end tests download DataWeave on first run, or use `WEAVECHECK_DW_LIB`).

## Next

- Inputs typed from RAML/OAS/JSON Schema/XSD; more formats (flat files, Excel).
- Arguments for function-typed parameters.
- Compare outputs across DataWeave versions; Mule flows via MUnit.

## License

[MIT](LICENSE)
