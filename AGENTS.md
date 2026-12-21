# Agent instructions

- Extremely concise; sacrifice grammar for concision. Files LF.
- Python 3.14 via `uv`; annotated, Ruff lint/format (120 cols): `uv run ruff format . ; uv run ruff check .`.
- Tests: `uv run pytest`; end-to-end ones use `WEAVECHECK_DW_LIB` (Mule runtime or its weave lib), else download DW.
- Map: `dwl.py` reads DW sources + builds generated scripts (type introspection via `dw::core::Types`, tagged-JSON
  decoder for function args); `types.py` type model, values, JSON I/O, conformance; `formats.py` generators (edge
  cases) + encoders per MIME; `engine.py` + `java/Worker.java` persistent DW engine (JSON lines); `targets.py` specs and
  module functions -> checks; `download.py` DW jars from Maven (own POM resolver); `check.py` Hypothesis search;
  `junit.py`; `cli.py`.
- Speed: never bind generated values as `application/dw` per example (engine compiles each, ~60 ms); use tagged JSON.
- No attribution trailers in commits/PRs.
- DataWeave runtime behavior is the reference: never guess it, run it.
