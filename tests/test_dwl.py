from pathlib import Path

from weavecheck import dwl


def test_reads_spec_directives(tmp_path: Path) -> None:
    path = tmp_path / "x.spec.dwl"
    path.write_text(
        "%dw 2.0\nimport * from types::A\ninput payload: {a: Array<\n  Number>} application/csv separator=';'\n"
        "input other application/json\noutput application/json\nfun f() = 1\n---\n(x) -> {}\n",
        encoding="utf-8",
    )
    source = dwl.Source.read(path)
    assert source.inputs() == [
        dwl.InputDirective("payload", "{a: Array<\n  Number>}", "application/csv", {"separator": ";"}),
        dwl.InputDirective("other", "Any", "application/json", {}),
    ]
    assert source.positioned() == "%dw 2.0\nimport * from types::A\n\n\n\n\nfun f() = 1\n"  # same line numbers
    assert source.body == "\n(x) -> {}\n"


def test_lists_public_functions(tmp_path: Path) -> None:
    path = tmp_path / "M.dwl"
    path.write_text("%dw 2.0\nfun a(x: Number) = x\nprivate fun b() = 1\nfun c() = 1\nfun c(x: String) = x\n")
    assert dwl.Source.read(path).functions() == (["a"], ["c"])
    path.write_text('%dw 2.0\nfun a() = do {\n  fun local() = 1\n  ---\n  "fun s()"\n}\n// fun d()\nfun e() = 1\n')
    assert dwl.Source.read(path).functions() == (["a", "e"], [])


def test_reads_declared_signatures(tmp_path: Path) -> None:
    path = tmp_path / "M.dwl"
    path.write_text(
        "%dw 2.0\nfun id<T, N <: Number>(x: Array<T>, n: N = 1): {a: N} = x\n"
        "fun f(g: (Number) -> String, y, z: {a: Number} = {a: 1}) = y\n"
    )
    source = dwl.Source.read(path)
    assert source.signatures("id") == [
        dwl.Signature([dwl.Param("x", "Array<(Any)>", False), dwl.Param("n", "(Number)", True)], "{a: (Number)}")
    ]
    assert source.signatures("f") == [
        dwl.Signature(
            [
                dwl.Param("g", "(Number) -> String", False),
                dwl.Param("y", None, False),
                dwl.Param("z", "{a: Number}", True),
            ],
            None,
        )
    ]


def test_module_root_is_mule_resources(tmp_path: Path) -> None:
    module = tmp_path / "src/main/resources/lib/text/Strings.dwl"
    module.parent.mkdir(parents=True)
    root = dwl.module_root(module)
    assert root == (tmp_path / "src/main/resources").resolve()
    assert dwl.module_name(module, root) == "lib::text::Strings"
