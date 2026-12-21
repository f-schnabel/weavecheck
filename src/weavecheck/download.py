"""Fetches DataWeave runtime jars (and their dependencies) from Maven repositories into a local cache, once."""

import hashlib
import os
import re
import sys
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path

DW_VERSION = "2.13.1"  # tested; 2.9.19 too
REPOS = (
    "https://repo.maven.apache.org/maven2",
    "https://repository.mulesoft.org/nexus/content/repositories/releases",
)
ROOTS = tuple(
    f"org.mule.weave:{name}" for name in ("runtime", "core-modules", "java-module", "yaml-module", "ndjson-module")
)
EXTRA = ("com.fasterxml.jackson.core:jackson-databind:2.18.2",)  # used by the worker
NS = re.compile(r"\{.*?\}")


class DownloadError(RuntimeError):
    pass


def cache_dir() -> Path:
    if explicit := os.environ.get("WEAVECHECK_CACHE"):
        return Path(explicit)
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "weavecheck"


def ensure(version: str = DW_VERSION) -> Path:
    """The cached jar folder for a DataWeave version, downloading it first if needed."""
    folder = cache_dir() / f"dw-{version}"
    marker = folder / ".complete"
    roots = [f"{root}:{version}" for root in ROOTS] + list(EXTRA)
    if marker.is_file() and marker.read_text() == "\n".join(roots):
        return folder
    print(f"downloading DataWeave {version} jars into {folder} (once)", file=sys.stderr)
    folder.mkdir(parents=True, exist_ok=True)

    def save(coords: Coords) -> None:
        target = folder / f"{coords.artifact}-{coords.version}.jar"
        if not target.exists():
            target.with_suffix(".part").write_bytes(_fetch_verified(coords.path("jar")))
            target.with_suffix(".part").replace(target)

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(save, resolve(roots)))
    marker.write_text("\n".join(roots))
    return folder


@dataclass(frozen=True)
class Coords:
    group: str
    artifact: str
    version: str

    @staticmethod
    def parse(text: str) -> Coords:
        group, artifact, version = text.split(":")
        return Coords(group, artifact, version)

    @property
    def key(self) -> tuple[str, str]:
        return self.group, self.artifact

    def path(self, ext: str) -> str:
        return f"{self.group.replace('.', '/')}/{self.artifact}/{self.version}/{self.artifact}-{self.version}.{ext}"


@dataclass
class Dep:
    coords: Coords
    scope: str
    optional: bool
    exclusions: frozenset[tuple[str, str]]


@dataclass
class Pom:
    properties: dict[str, str] = field(default_factory=dict)
    managed: dict[tuple[str, str], str] = field(default_factory=dict)
    deps: list[Dep] = field(default_factory=list)
    packaging: str = "jar"


def resolve(roots: list[str]) -> list[Coords]:
    """Runtime jars for the roots, nearest version wins (Maven's rule), honoring scopes, optional and exclusions."""
    chosen: dict[tuple[str, str], Coords] = {}
    queue: deque[tuple[Coords, frozenset[tuple[str, str]]]] = deque((Coords.parse(r), frozenset()) for r in roots)
    while queue:
        coords, excluded = queue.popleft()
        if coords.key in chosen:
            continue
        pom = _pom(coords)
        if pom.packaging == "pom":
            continue
        chosen[coords.key] = coords
        for dep in pom.deps:
            skip = dep.optional or dep.coords.key in excluded or (dep.coords.group, "*") in excluded
            if dep.scope in ("compile", "runtime") and not skip:
                queue.append((dep.coords, excluded | dep.exclusions))
    return list(chosen.values())


@cache
def _pom(coords: Coords) -> Pom:
    root = ET.fromstring(_fetch_verified(coords.path("pom")))
    for el in root.iter():
        el.tag = NS.sub("", el.tag)
    pom = Pom()
    parent = root.find("parent")
    if parent is not None:
        inherited = _pom(Coords(_text(parent, "groupId"), _text(parent, "artifactId"), _text(parent, "version")))
        pom.properties.update(inherited.properties)
        pom.managed.update(inherited.managed)
    group = _text(root, "groupId") or _text(parent, "groupId")
    pom.properties |= {
        "project.groupId": group,
        "project.version": coords.version,
        "project.artifactId": coords.artifact,
        "pom.version": coords.version,
        "version": coords.version,
        "project.parent.version": _text(parent, "version"),
        "parent.version": _text(parent, "version"),
    }
    for prop in root.findall("properties/*"):
        pom.properties[prop.tag] = prop.text.strip() if prop.text else ""
    sub = lambda text: _interpolate(text, pom.properties)  # noqa: E731
    pom.packaging = sub(_text(root, "packaging") or "jar")
    for dep in root.findall("dependencyManagement/dependencies/dependency"):
        g, a, v = sub(_text(dep, "groupId")), sub(_text(dep, "artifactId")), sub(_text(dep, "version"))
        if _text(dep, "scope") == "import" and _text(dep, "type") == "pom":
            pom.managed |= {k: v2 for k, v2 in _pom(Coords(g, a, v)).managed.items() if k not in pom.managed}
        else:
            pom.managed[g, a] = v
    for dep in root.findall("dependencies/dependency"):
        g, a = sub(_text(dep, "groupId")), sub(_text(dep, "artifactId"))
        if _text(dep, "type") not in ("", "jar") or _text(dep, "classifier"):
            continue
        version = sub(_text(dep, "version")) or pom.managed.get((g, a), "")
        if not version:
            raise DownloadError(f"no version for {g}:{a} in {coords.path('pom')}")
        exclusions = frozenset(
            (sub(_text(ex, "groupId")), sub(_text(ex, "artifactId"))) for ex in dep.findall("exclusions/exclusion")
        )
        version = version.strip("[]").split(",")[0]  # pinned range [x] or lower bound
        scope = sub(_text(dep, "scope")) or "compile"
        pom.deps.append(Dep(Coords(g, a, version), scope, sub(_text(dep, "optional")) == "true", exclusions))
    return pom


def _text(el: ET.Element | None, tag: str) -> str:
    found = el.find(tag) if el is not None else None
    return found.text.strip() if found is not None and found.text else ""


def _interpolate(text: str, props: dict[str, str]) -> str:
    for _ in range(10):
        new = re.sub(r"\$\{([^}]+)\}", lambda m: props.get(m[1], m[0]), text)
        if new == text:
            break
        text = new
    return text


def _fetch_verified(path: str) -> bytes:
    """The file from the first repository that has it, checked against its SHA-1."""
    for repo in REPOS:
        try:
            data = _get(f"{repo}/{path}")
        except urllib.error.HTTPError as error:
            if error.code == 404:
                continue
            raise DownloadError(f"{repo}/{path}: HTTP {error.code}") from error
        except urllib.error.URLError as error:
            raise DownloadError(f"{repo}/{path}: {error.reason}") from error
        try:
            expected = _get(f"{repo}/{path}.sha1").decode().split()[0].strip()
        except urllib.error.HTTPError:
            expected = ""
        if expected and hashlib.sha1(data).hexdigest() != expected.lower():
            raise DownloadError(f"{repo}/{path}: checksum mismatch")
        return data
    raise DownloadError(f"not found in any repository: {path}")


def _get(url: str) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": "weavecheck"})
    try:
        response = urllib.request.urlopen(request, timeout=60)
    except urllib.error.HTTPError as error:
        error.close()  # an HTTP error holds the response: unclosed, it warns when collected
        raise
    with response:
        data: bytes = response.read()
        return data
