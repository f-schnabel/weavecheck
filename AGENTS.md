# Agent instructions

- Extremely concise; sacrifice grammar for concision. Files LF.
- Python 3.14 via `uv`; annotated, Ruff lint/format (120 cols): `uv run ruff format . ; uv run ruff check .`.
- Tests: `uv run pytest`; end-to-end ones need `WEAVECHECK_DW_LIB` (Mule runtime folder or its weave lib).
- Map: `dwl.py` reads DW sources + builds generated scripts (type introspection via `dw::core::Types`);
  `types.py` type model + conformance; `formats.py` generators/encoders per MIME; `engine.py` + `java/Worker.java`
  persistent DW engine (JSON lines); `targets.py` specs and module functions -> checks; `check.py` Hypothesis search;
  `cli.py`.
- DataWeave runtime behavior is the reference: never guess it, run it.
