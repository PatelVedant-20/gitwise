"""Which chunks are embedded and which stay keyword-only. Pure logic, no database."""

import pytest

from app.services.embed_policy import (
    Group,
    group_of,
    is_generated_path,
    is_test_path,
    plan_embedding,
)


@pytest.mark.parametrize(
    "path",
    [
        "tests/test_core.py",
        "src/pkg/tests/helpers.py",
        "test/unit/a.js",
        "app/__tests__/button.tsx",
        "pkg/test_models.py",
        "pkg/models_test.go",
        "web/button.test.tsx",
        "web/button.spec.ts",
        "conftest.py",
        "src/FooTest.java",
        "src/FooTests.cs",
        "spec/models/user_spec.rb",
        "tests.py",
        "e2e/login.ts",
        "pkg/testdata/sample.json",
    ],
)
def test_test_files_are_recognised(path: str) -> None:
    assert is_test_path(path)


@pytest.mark.parametrize(
    "path",
    [
        "src/click/testing.py",  # a module named testing is library code
        "src/latest.py",
        "src/contest.py",
        "src/protest/core.py",
        "docs/testing.md",
        "README.md",
        "src/attest.js",
    ],
)
def test_ordinary_files_are_not_taken_for_tests(path: str) -> None:
    assert not is_test_path(path)


@pytest.mark.parametrize(
    "path",
    [
        "api/service_pb2.py",
        "api/service_pb2_grpc.py",
        "api/service.pb.go",
        "src/generated/client.ts",
        "types/index.d.ts",
        "models.generated.ts",
        "docs/logo.svg",
        "data/rows.csv",
        "notebook.ipynb",
        "__snapshots__/a.snap",
    ],
)
def test_generated_and_data_files_are_recognised(path: str) -> None:
    assert is_generated_path(path)


def test_groups_follow_the_folder_and_extension() -> None:
    assert group_of("src/click/core.py") is Group.SOURCE
    assert group_of("pyproject.toml") is Group.SOURCE
    assert group_of("README.md") is Group.DOCS
    assert group_of("docs/api.rst") is Group.DOCS
    assert group_of("examples/aliases/aliases.py") is Group.EXAMPLES
    assert group_of("docs/examples/demo.py") is Group.EXAMPLES  # the examples folder wins


def chunks(*paths: str) -> list[tuple[int, str]]:
    return [(index, path) for index, path in enumerate(paths, start=1)]


def test_tests_and_generated_files_are_keyword_only_without_any_cap() -> None:
    plan = plan_embedding(chunks("src/a.py", "tests/test_a.py", "api/x_pb2.py", "src/b.py"), cap=0)
    assert plan.keyword_only == (2, 3)
    assert plan.total == 4 and plan.embeddable == 2 and plan.capped == 0


def test_tests_can_be_kept_through_the_setting() -> None:
    plan = plan_embedding(chunks("src/a.py", "tests/test_a.py"), cap=0, skip_tests=False)
    assert plan.keyword_only == ()


def test_a_repository_under_the_cap_is_left_alone() -> None:
    plan = plan_embedding(chunks("src/a.py", "README.md", "examples/e.py"), cap=3)
    assert plan.keyword_only == () and plan.capped == 0


def test_the_cap_keeps_source_then_docs_then_examples() -> None:
    paths = [
        "examples/e.py",  # 1
        "docs/guide.md",  # 2
        "src/a.py",  # 3
        "src/b.py",  # 4
        "README.md",  # 5
        "examples/f.py",  # 6
    ]
    plan = plan_embedding(chunks(*paths), cap=3)
    # Kept: the two source chunks, then the docs chunk nearest the root (README.md).
    assert plan.keyword_only == (1, 2, 6)
    assert plan.capped == 3 and plan.embeddable == 3


def test_within_a_group_shallower_files_come_first_and_a_file_stays_together() -> None:
    plan = plan_embedding(
        [
            (1, "pkg/deep/er/x.py"),
            (2, "pkg/deep/er/x.py"),
            (3, "app.py"),
            (4, "pkg/y.py"),
            (5, "pkg/y.py"),
        ],
        cap=3,
    )
    assert plan.keyword_only == (1, 2)  # the deepest file is the one left out, whole


def test_capped_counts_only_the_cap_not_the_tests() -> None:
    plan = plan_embedding(chunks("tests/test_a.py", "src/a.py", "src/b.py", "src/c.py"), cap=2)
    assert plan.keyword_only == (1, 4)
    assert plan.capped == 1


def test_an_empty_repository_has_an_empty_plan() -> None:
    plan = plan_embedding([], cap=900)
    assert (plan.total, plan.keyword_only, plan.capped) == (0, (), 0)
