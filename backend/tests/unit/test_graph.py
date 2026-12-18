import pytest

from app.services.graph import Edge, ImportRef, PathIndex, extract_imports, resolve_imports


def refs(path: str, text: str) -> list[ImportRef]:
    return extract_imports(path, text)


def edges(path: str, text: str, *others: str) -> list[Edge]:
    index = PathIndex([path, *others])
    return resolve_imports(path, extract_imports(path, text), index)


def targets(found: list[Edge]) -> set[str]:
    return {e.target_path for e in found if e.target_path}


def externals(found: list[Edge]) -> set[str]:
    return {e.external_pkg for e in found if e.external_pkg}


# ---- extraction ------------------------------------------------------------------------


def test_python_import_forms() -> None:
    source = (
        "import os\n"
        "import a.b as ab, c\n"
        "from x.y import z, w as v\n"
        "from . import sibling\n"
        "from ..up import thing\n"
        "from .rel.mod import name\n"
        "from pkg import *\n"
        "from __future__ import annotations\n"
        "def f():\n    import inner\n"
    )
    assert refs("m.py", source) == [
        ImportRef("os"),
        ImportRef("a.b"),
        ImportRef("c"),
        ImportRef("x.y", 0, ("z", "w")),
        ImportRef("", 1, ("sibling",)),
        ImportRef("up", 2, ("thing",)),
        ImportRef("rel.mod", 1, ("name",)),
        ImportRef("pkg", 0, ()),
        ImportRef("inner"),
    ]


def test_javascript_import_forms() -> None:
    source = (
        "import a from './a';\n"
        "import { b } from '../b.js';\n"
        "import type { T } from 'pkg/types';\n"
        "export * from './re';\n"
        "export { x } from './re2';\n"
        "const c = require('./c');\n"
        "const lazy = () => import('./lazy');\n"
        "import './side-effect';\n"
        "const notAnImport = foo('./nope');\n"
    )
    assert [r.spec for r in refs("src/m.ts", source)] == [
        "./a",
        "../b.js",
        "pkg/types",
        "./re",
        "./re2",
        "./c",
        "./lazy",
        "./side-effect",
    ]


def test_tsx_and_jsx_imports() -> None:
    assert [
        r.spec for r in refs("A.tsx", "import B from './B';\nexport const A = () => <B />;\n")
    ] == ["./B"]
    assert [r.spec for r in refs("A.jsx", "import B from './B';\n")] == ["./B"]


def test_go_imports() -> None:
    source = (
        'package main\n\nimport (\n\t"fmt"\n\t"github.com/org/repo/pkg/util"\n)\n\nimport "os"\n'
    )
    assert [r.spec for r in refs("main.go", source)] == [
        "fmt",
        "github.com/org/repo/pkg/util",
        "os",
    ]


def test_java_imports() -> None:
    source = (
        "package a;\n"
        "import java.util.List;\n"
        "import static org.junit.Assert.assertEquals;\n"
        "import com.acme.util.*;\n"
        "class A {}\n"
    )
    assert [r.spec for r in refs("A.java", source)] == [
        "java.util.List",
        "org.junit.Assert.assertEquals",
        "com.acme.util.*",
    ]


def test_unparsed_languages_have_no_imports() -> None:
    assert refs("notes.md", "import os\n") == []


def test_duplicates_are_dropped() -> None:
    assert refs("m.py", "import os\nimport os\n") == [ImportRef("os")]


# ---- Python resolution -----------------------------------------------------------------


def test_python_absolute_import_of_a_repo_module() -> None:
    found = edges("app/main.py", "from app.core import config\n", "app/core/config.py")
    assert targets(found) == {"app/core/config.py"}


def test_python_package_import_resolves_to_init() -> None:
    found = edges("main.py", "import app.core\n", "app/__init__.py", "app/core/__init__.py")
    assert targets(found) == {"app/core/__init__.py"}


def test_python_import_of_a_module_attribute_resolves_to_the_module() -> None:
    found = edges("main.py", "import app.util.helper_fn\n", "app/util.py")
    assert targets(found) == {"app/util.py"}


def test_python_from_package_import_of_a_submodule_links_the_submodule_only() -> None:
    files = ("app/__init__.py", "app/utils.py", "app/other.py")
    found = edges("main.py", "from app import utils\n", *files)
    assert targets(found) == {"app/utils.py"}


def test_python_from_package_import_of_a_name_and_a_submodule_keeps_the_package() -> None:
    files = ("app/__init__.py", "app/utils.py")
    found = edges("main.py", "from app import utils, VERSION\n", *files)
    assert targets(found) == {"app/__init__.py", "app/utils.py"}
    assert targets(edges("main.py", "from app import VERSION\n", *files)) == {"app/__init__.py"}
    assert targets(edges("main.py", "from app import *\n", *files)) == {"app/__init__.py"}


def test_python_src_layout_and_nested_roots() -> None:
    assert targets(edges("src/app/a.py", "import app.b\n", "src/app/b.py")) == {"src/app/b.py"}
    assert targets(edges("backend/app/a.py", "import app.b\n", "backend/app/b.py")) == {
        "backend/app/b.py"
    }


def test_python_stdlib_and_third_party_are_external() -> None:
    found = edges("m.py", "import os.path\nimport requests\nfrom flask import Flask\n")
    assert externals(found) == {"os", "requests", "flask"}
    assert targets(found) == set()


def test_python_a_local_file_does_not_shadow_unrelated_imports() -> None:
    # utils/json.py must not satisfy `import json` in an unrelated folder.
    found = edges("other/m.py", "import json\n", "utils/json.py")
    assert externals(found) == {"json"}


def test_python_relative_imports() -> None:
    files = ("pkg/__init__.py", "pkg/a.py", "pkg/b.py", "pkg/sub/__init__.py", "pkg/sub/c.py")
    assert targets(edges("pkg/a.py", "from . import b\n", *files)) == {"pkg/b.py"}
    assert targets(edges("pkg/a.py", "from .b import x\n", *files)) == {"pkg/b.py"}
    assert targets(edges("pkg/sub/c.py", "from .. import b\n", *files)) == {"pkg/b.py"}
    assert targets(edges("pkg/sub/c.py", "from ..a import f\n", *files)) == {"pkg/a.py"}
    assert targets(edges("pkg/a.py", "from .sub import c\n", *files)) == {
        "pkg/sub/__init__.py",
        "pkg/sub/c.py",
    }
    assert targets(edges("pkg/a.py", "from . import missing\n", *files)) == {"pkg/__init__.py"}


def test_python_unresolved_relative_imports_are_skipped() -> None:
    assert edges("pkg/a.py", "from .nope import x\n", "pkg/a.py") == []
    assert edges("a.py", "from .. import x\n") == []  # above the repo root
    assert edges("pkg/a.py", "from ...x import y\n", "pkg/a.py") == []


def test_circular_imports_produce_edges_both_ways() -> None:
    files = ("pkg/__init__.py", "pkg/a.py", "pkg/b.py")
    assert targets(edges("pkg/a.py", "from pkg import b\n", *files)) >= {"pkg/b.py"}
    assert targets(edges("pkg/b.py", "from pkg import a\n", *files)) >= {"pkg/a.py"}


def test_self_import_is_not_an_edge() -> None:
    assert edges("a.py", "import a\n") == []


def test_edges_are_deduplicated() -> None:
    found = edges("m.py", "import os\nimport os.path\nimport a\nimport a\n", "a.py")
    assert len(found) == len(set(found))


# ---- JavaScript and TypeScript resolution ----------------------------------------------


@pytest.mark.parametrize(
    ("spec", "files", "expected"),
    [
        ("./b", ["src/b.ts"], "src/b.ts"),
        ("./b", ["src/b.tsx"], "src/b.tsx"),
        ("./b", ["src/b.js"], "src/b.js"),
        ("./b.ts", ["src/b.ts"], "src/b.ts"),
        ("./b.js", ["src/b.ts"], "src/b.ts"),  # TypeScript ESM style
        ("./b.js", ["src/b.js", "src/b.ts"], "src/b.js"),
        ("./b.json", ["src/b.json"], "src/b.json"),
        ("./dir", ["src/dir/index.ts"], "src/dir/index.ts"),
        ("./dir/", ["src/dir/index.js"], "src/dir/index.js"),
        ("../lib/x", ["lib/x.ts"], "lib/x.ts"),
        ("../lib", ["lib/index.tsx"], "lib/index.tsx"),
        (".", ["src/index.ts"], "src/index.ts"),
        ("./b", ["src/b/index.ts", "src/b.ts"], "src/b.ts"),  # file beats folder
    ],
)
def test_js_relative_resolution(spec: str, files: list[str], expected: str) -> None:
    found = edges("src/a.ts", f"import x from '{spec}';\n", *files)
    assert targets(found) == {expected}


def test_js_parent_of_root_index() -> None:
    assert targets(edges("src/a.ts", "import x from '..';\n", "index.ts")) == {"index.ts"}


def test_js_unresolved_relative_is_skipped() -> None:
    assert edges("src/a.ts", "import x from './missing';\n") == []
    assert edges("a.ts", "import x from '../outside';\n") == []


def test_js_packages_are_external() -> None:
    source = (
        "import a from 'react';\n"
        "import b from 'lodash/fp';\n"
        "import c from '@scope/pkg/deep/file';\n"
        "import d from 'node:fs';\n"
        "import e from 'fs';\n"
    )
    assert externals(edges("a.ts", source)) == {"react", "lodash", "@scope/pkg", "fs"}


def test_js_aliases_and_urls_are_neither_internal_nor_external() -> None:
    source = "import a from '@/lib/x';\nimport b from '~/y';\nimport c from 'https://cdn/x.js';\n"
    assert edges("a.ts", source) == []


# ---- Java and Go -----------------------------------------------------------------------


def test_java_resolves_to_a_repo_file_by_package_path() -> None:
    files = ("src/main/java/com/acme/util/Strings.java", "src/main/java/com/acme/App.java")
    found = edges("src/main/java/com/acme/App.java", "import com.acme.util.Strings;\n", *files)
    assert targets(found) == {"src/main/java/com/acme/util/Strings.java"}


def test_java_static_import_resolves_to_the_class() -> None:
    files = ("src/com/acme/Util.java", "src/com/acme/App.java")
    found = edges("src/com/acme/App.java", "import static com.acme.Util.helper;\n", *files)
    assert targets(found) == {"src/com/acme/Util.java"}


def test_java_external_packages() -> None:
    found = edges("A.java", "import java.util.List;\nimport org.springframework.web.Foo;\n")
    assert externals(found) == {"java.util", "org.springframework"}


def test_java_similar_names_do_not_match() -> None:
    found = edges("A.java", "import com.acme.Strings;\n", "other/org/Strings.java")
    assert targets(found) == set()
    assert externals(found) == {"com.acme"}


def test_go_imports_are_external() -> None:
    found = edges(
        "main.go", 'package main\nimport (\n"fmt"\n"github.com/org/repo/pkg/util"\n"net/http"\n)\n'
    )
    assert externals(found) == {"fmt", "github.com/org/repo", "net/http"}
