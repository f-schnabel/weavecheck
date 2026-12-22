"""Errors for a missing or unsuitable Java; fake `java` scripts, no DataWeave jars."""

import os
from pathlib import Path

import pytest

from weavecheck.engine import Engine, EngineError


@pytest.mark.skipif(os.name == "nt", reason="fake java is a shell script")
@pytest.mark.parametrize(
    ("modules", "message"),
    [
        (None, "needs a JDK 17.*cannot run"),
        ("", "needs a JDK 17.*older than 17 or broken"),
        ("java.base@11.0.2 jdk.compiler@11.0.2", "needs a JDK 17.*is Java 11"),
        ("java.base@21.0.1", "needs a JDK 17.*is a JRE"),
        ("java.base@21 jdk.compiler@21", "worker failed to start"),  # Java is fine: not blamed
    ],
)
def test_unsuitable_java(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, modules: str | None, message: str) -> None:
    if modules is not None:
        java = tmp_path / "bin" / "java"
        java.parent.mkdir()
        java.write_text(f"#!/bin/sh\n[ \"$1\" = --list-modules ] && printf '%s\\n' {modules}\nexit 1\n")
        java.chmod(0o755)
    monkeypatch.setenv("JAVA_HOME", str(tmp_path))
    with pytest.raises(EngineError, match=message):
        Engine(tmp_path)._start()
