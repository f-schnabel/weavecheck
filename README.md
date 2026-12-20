# weavecheck

Property-based testing for DataWeave scripts. weavecheck generates inputs from a declared type, runs the script on a
real DataWeave engine, and shrinks every failure to a minimal input (via [Hypothesis](https://hypothesis.works)).

Status: prototype.

## Run

Needs Java 17+ and the jars of a DataWeave runtime: a Mule runtime folder, or its
`services/mule-service-weave-*/lib`.

```sh
uv sync
uv run weavecheck examples/orders-xml/transform.toml --dw-lib PATH/TO/mule-runtime
# or set WEAVECHECK_DW_LIB once; --examples N, --seed N, --save DIR (counterexample inputs as files)
```

Exit code: 0 all properties hold, 1 a property failed, 2 spec or engine error.

## Specs

A TOML file next to the script; see the docstring of `src/weavecheck/spec.py`. Properties checked:

- **runs without errors** on every valid input (unless `allow_errors = true`)
- **output conforms** to `[output] type` (output read as JSON, whatever its format)
- **same output as `against`**: a refactored script against the old one
- **`[[property]]`**: DataWeave expressions over the inputs and `out` that must be `true`

Types use DataWeave syntax: `String`, `Number`, `Boolean`, `Null`, `Any`, `Object`, `Date`, `DateTime`,
`LocalDateTime`, `Time`, `Array<T>`, `{k: T, k?: T}`, `{| closed |}`, unions, literals, `[types]` aliases.
Inputs: `application/json`, `application/xml` (arrays become repeated elements), `application/csv`.

## Example

`examples/orders-xml/transform.dwl` maps `payload.orders.order` and passes a hand-written test with two orders.
weavecheck finds, in seconds:

```text
  FAIL  runs without errors
        RUNTIME: You called the function 'map' with these arguments:
          1: Object ({id: "0",customer: null})
        minimal input:
          payload (application/xml):
            <orders><order><id>0</id><customer></customer></order></orders>
  FAIL  output conforms to its type
        $: expected Array<{id: Number, customer: String}>, got null
        minimal input:
            <orders></orders>
```

## Tests

`uv run pytest`; the end-to-end tests run only with `WEAVECHECK_DW_LIB` set.

## Next

- Inputs typed from the script itself or from RAML/OAS/JSON Schema/XSD, instead of the spec.
- XML attributes and namespaces, more formats (YAML, flat file), reader properties.
- Run against several DataWeave versions to compare their results.
- Mule flows: generated payloads through MUnit.
