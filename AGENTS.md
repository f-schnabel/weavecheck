# Agent instructions

- Extremely concise; sacrifice grammar for concision. Windows: PowerShell. Files LF.
- Python 3.14 via `uv`; annotated, Ruff lint/format (120 cols): `uv run ruff format . ; uv run ruff check .`.
- Tests: `uv run pytest`; end-to-end ones need `WEAVECHECK_DW_LIB` (Mule runtime folder or its weave lib).
- Map: `types.py` type syntax + conformance; `formats.py` generators/encoders per MIME; `engine.py` + `java/Worker.java`
  persistent DW engine (JSON lines); `spec.py` TOML specs; `check.py` properties via Hypothesis `find`; `cli.py`.
- DataWeave runtime behavior is the reference: never guess it, run it.
