"""A persistent DataWeave engine: `java/Worker.java` on the jars of a DataWeave runtime, one JSON line per call."""

import base64
import contextlib
import json
import os
import queue
import re
import shutil
import subprocess
import tempfile
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Self

from weavecheck import download, dwl
from weavecheck.values import read_json, to_json

WORKER = Path(__file__).with_name("java") / "Worker.java"
NEEDS_JDK = "weavecheck needs a JDK 17+ (JAVA_HOME or PATH)"
type Status = Literal["OK", "COMPILE", "RUNTIME", "TIMEOUT"]


@dataclass(frozen=True)
class Input:
    name: str
    mime: str
    data: bytes
    properties: tuple[tuple[str, str], ...] = ()  # reader properties


@dataclass(frozen=True)
class Result:
    status: Status
    mime: str = ""
    data: bytes = b""
    error: str = ""

    @property
    def ok(self) -> bool:
        return self.status == "OK"

    def describe(self) -> str:
        if not self.ok:
            return f"{self.status}: {_shortened(self.error)}"
        text = self.data.decode("utf-8", errors="replace")
        if self.mime == "application/json":
            with contextlib.suppress(ValueError):
                text = to_json(read_json(text))  # compact, numbers exact
        return f"{self.mime}: {text if len(text) <= 400 else text[:397] + '...'}"


SNIPPET = re.compile(r"^\d+\| ")


def _shortened(error: str) -> str:
    """An engine error's first lines, then the source line it points at (with its `^^^` marker, if any)."""
    lines = [line.rstrip() for line in error.splitlines()]
    at = next((i for i, line in enumerate(lines) if SNIPPET.match(line)), len(lines))
    head = [line for line in lines[:at] if line.strip()]
    shown = head[:6] + (["..."] if len(head) > 6 else [])
    if at < len(lines):
        marker = lines[at + 1 : at + 2]
        shown += [lines[at], *(m for m in marker if m.strip().startswith("^"))]
    return "\n".join(shown)


class EngineError(RuntimeError):
    pass


def find_lib(path: str | None, version: str = download.DW_VERSION) -> Path:
    """The folder of DataWeave jars: given, from `WEAVECHECK_DW_LIB` (a Mule runtime or its weave lib), else
    downloaded once into the cache."""
    given = path or os.environ.get("WEAVECHECK_DW_LIB")
    if not given:
        try:
            return download.ensure(version)
        except download.DownloadError as error:
            raise EngineError(f"{error}; or pass --dw-lib / set WEAVECHECK_DW_LIB") from error
    folder = Path(given)
    if any(folder.glob("runtime-2*.jar")):
        return folder
    libs = sorted(folder.glob("services/mule-service-weave-*/lib"))
    if not libs:
        raise EngineError(f"No DataWeave runtime jars in {folder}")
    return libs[-1]


def _java_problem(java: str) -> str | None:
    """Why `java` cannot run the worker (it compiles `Worker.java`), or None if it is a JDK 17+."""
    try:
        listed = subprocess.run([java, "--list-modules"], capture_output=True, text=True, timeout=30, check=False)
    except OSError:
        return f"cannot run {java}"
    except subprocess.TimeoutExpired:
        return None
    modules = dict(re.findall(r"^([\w.]+)@(\d+)", listed.stdout, re.MULTILINE))
    if "java.base" not in modules:  # Java 8 has no modules
        return f"{java} is older than 17 or broken"
    if int(modules["java.base"]) < 17:
        return f"{java} is Java {modules['java.base']}"
    return None if "jdk.compiler" in modules else f"{java} is a JRE, without the compiler"


class Engine:
    """Evaluates scripts in one JVM; restarts it after a timeout."""

    def __init__(self, lib: Path, modules: list[Path] | None = None, timeout: float = 10.0) -> None:
        self.lib = lib
        self.modules = modules or []
        self.timeout = timeout
        self.process: subprocess.Popen[str] | None = None
        self.tmp: Path | None = None  # the worker's java.io.tmpdir: DataWeave spills large outputs there
        self.lines: queue.Queue[str | None] = queue.Queue()

    def __enter__(self) -> Self:
        self._start()
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _start(self) -> None:
        java_home = os.environ.get("JAVA_HOME")
        java = str(Path(java_home, "bin", "java")) if java_home else shutil.which("java") or "java"
        self.tmp = Path(tempfile.mkdtemp(prefix="weavecheck-"))
        command = [
            java,
            "-Duser.language=en",
            "-Duser.country=US",
            "-Dfile.encoding=UTF-8",
            f"-Djava.io.tmpdir={self.tmp}",
            "-cp",
            os.pathsep.join([str(self.lib / "*"), str(dwl.MODULES), *map(str, self.modules)]),
            str(WORKER),
        ]
        try:
            self.process = subprocess.Popen(
                command,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
            )
        except OSError as error:
            self.close()
            raise EngineError(f"{NEEDS_JDK}: cannot run {java}") from error
        self.lines = queue.Queue()
        threading.Thread(target=self._pump, args=(self.process, self.lines), daemon=True).start()
        ready = self._read(timeout=120)
        if ready is None or json.loads(ready).get("status") != "READY":
            self.close()
            if problem := _java_problem(java):
                raise EngineError(f"{NEEDS_JDK}: {problem}")
            raise EngineError(f"DataWeave worker failed to start on {self.lib}")

    @staticmethod
    def _pump(process: subprocess.Popen[str], lines: queue.Queue[str | None]) -> None:
        assert process.stdout is not None
        with process.stdout:  # closed at the end: the worker exited or was killed
            for line in process.stdout:
                lines.put(line)
        lines.put(None)

    def _read(self, timeout: float) -> str | None:
        try:
            return self.lines.get(timeout=timeout)
        except queue.Empty:
            return None

    def close(self) -> None:
        if self.process is not None:
            self.process.kill()
            self.process.wait()
            if self.process.stdin is not None:
                with contextlib.suppress(OSError):  # unsent input: the pipe is broken
                    self.process.stdin.close()
            self.process = None
        if self.tmp is not None:  # spill files of killed (timed out) evaluations stay otherwise: GBs for huge outputs
            shutil.rmtree(self.tmp, ignore_errors=True)
            self.tmp = None

    def run(self, script: str, inputs: list[Input]) -> Result:
        if self.process is None:
            self._start()
        assert self.process is not None and self.process.stdin is not None
        request = {
            "script": script,
            "inputs": [
                {
                    "name": i.name,
                    "mime": i.mime,
                    "data": base64.b64encode(i.data).decode("ascii"),
                    "properties": dict(i.properties),
                }
                for i in inputs
            ],
        }
        self.process.stdin.write(json.dumps(request) + "\n")
        self.process.stdin.flush()
        line = self._read(self.timeout)
        if line is None:
            self.close()  # a hung or dead engine: the next call starts a fresh one
            return Result("TIMEOUT", error=f"no result within {self.timeout:g} s")
        response = json.loads(line)
        return Result(
            response["status"],
            response.get("mime", ""),
            base64.b64decode(response.get("data", "")),
            response.get("error", ""),
        )

    def as_json(self, result: Result) -> Result:
        """An OK result rewritten as JSON, for comparisons and type checks independent of the output format."""
        if not result.ok or result.mime == "application/json":
            return result
        script = "%dw 2.0\noutput application/json\n---\nout"
        return self.run(script, [Input("out", result.mime, result.data)])
