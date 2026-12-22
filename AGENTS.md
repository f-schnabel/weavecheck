# Agent instructions

- Be concise in replies and commit messages: short, plain sentences, no filler. Files LF.
- Python 3.14 via `uv`; annotated; Ruff lint/format (120 cols), ty types: `uv run ruff format . ; uv run ruff check . ;
  uv run ty check` (CI runs all three).
- Tests: `uv run pytest`; end-to-end ones use `WEAVECHECK_DW_LIB` (Mule runtime or its weave lib), else download DW.
- Map: `dwl.py` reads DW sources + builds generated scripts; `dw/weavecheck/*.dwl` DW modules on the engine's class
  path (`Describe`: type introspection via `dw::core::Types`; `Decode`: tagged-JSON function args); `values.py` values
  + JSON I/O; `limits.py` metadata keywords; `types.py` type model, intersections, conformance; `formats.py` per-MIME
  limits + generators (edge cases); `encode.py` writers; `engine.py` + `java/Worker.java` persistent DW engine (JSON
  lines); `targets.py` specs and module functions -> checks; `download.py` DW jars from Maven (own POM resolver);
  `check.py` Hypothesis search; `report.py` console, `--save`, JUnit; `cli.py`.
- Speed: never bind generated values as `application/dw` per example (engine compiles each, ~60 ms); use tagged JSON.
- No attribution trailers in commits/PRs.
- DataWeave runtime behavior is the reference: never guess it, run it.
