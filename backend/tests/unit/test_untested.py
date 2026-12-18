import pytest

from app.analysis.untested import MAX_FOLDERS, find_untested_folders, is_test_path

File = tuple[str, str | None, int]


def py(path: str, loc: int = 10) -> File:
    return (path, "python", loc)


def ts(path: str, loc: int = 10) -> File:
    return (path, "typescript", loc)


def untested(files: list[File]) -> dict[str, tuple[int, int]]:
    return {f.folder: (f.source_files, f.loc) for f in find_untested_folders(files)}


# ---- what counts as a test -------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "tests/x.py",
        "app/tests/helpers.py",
        "src/__tests__/a.ts",
        "spec/a.js",
        "test_service.py",
        "app/service_test.py",
        "app/service_test.go",
        "conftest.py",
        "web/a.test.ts",
        "web/a.spec.tsx",
        "web/a.test.mjs",
        "src/UserServiceTest.java",
        "src/UserServiceTests.java",
        "src/TestUserService.java",
        "e2e/login.ts",
    ],
)
def test_test_paths(path: str) -> None:
    assert is_test_path(path)


@pytest.mark.parametrize(
    "path",
    [
        "app/service.py",
        "app/latest.py",
        "app/contest.py",
        "src/Latest.java",
        "src/Contest.java",
        "web/testimonials.ts",
        "web/attestation.js",
        "app/testing_utils_notes.py",
        "internal/protest/a.go",
    ],
)
def test_names_that_merely_contain_test_are_not_tests(path: str) -> None:
    assert not is_test_path(path)


# ---- folders ---------------------------------------------------------------------------


def test_a_folder_without_any_test_is_flagged() -> None:
    assert untested([py("app/a.py", 30), py("app/b.py", 20)]) == {"app": (2, 50)}


def test_a_test_with_a_matching_name_covers_the_folder_wherever_it_lives() -> None:
    files = [py("app/service.py"), py("app/other.py"), py("tests/test_service.py")]
    assert untested(files) == {}


def test_a_test_for_another_file_does_not_cover_a_folder() -> None:
    files = [py("app/service.py"), py("web/render.py"), py("tests/test_service.py")]
    assert untested(files) == {"web": (1, 10)}


@pytest.mark.parametrize(
    ("source", "test"),
    [
        ("app/user_service.py", "tests/test_user_service.py"),
        ("app/user_service.py", "tests/user_service_test.py"),
        ("app/user_service.py", "tests/unit/test_userservice.py"),
        ("web/UserService.ts", "web/UserService.test.ts"),
        ("web/user-service.ts", "web/__tests__/user-service.spec.ts"),
        ("pkg/db.go", "pkg/db_test.go"),
        ("src/UserService.java", "test/UserServiceTest.java"),
        ("src/UserService.java", "test/TestUserService.java"),
    ],
)
def test_matching_conventions(source: str, test: str) -> None:
    language = {"py": "python", "ts": "typescript", "go": "go", "java": "java"}
    files = [
        (source, language[source.rsplit(".", 1)[1]], 10),
        (test, language[test.rsplit(".", 1)[1]], 5),
    ]
    assert untested(files) == {}


def test_colocated_tests_cover_their_folder() -> None:
    assert untested([py("app/a.py"), py("app/b.py"), py("app/test_zzz.py")]) == {}
    assert untested([ts("web/a.ts"), ts("web/__tests__/whatever.test.ts")]) == {}
    assert untested([py("app/a.py"), py("app/tests/test_other.py")]) == {}


def test_a_test_folder_only_covers_the_folder_it_is_in() -> None:
    files = [py("app/a.py"), py("web/b.py"), py("web/tests/test_x.py")]
    assert untested(files) == {"app": (1, 10)}


def test_root_files() -> None:
    assert untested([py("main.py", 5)]) == {"(root)": (1, 5)}
    assert untested([py("main.py", 5), py("test_main.py", 5)]) == {}
    # A tests/ folder at the top is the tests folder of the root, whatever its tests are named.
    assert untested([py("main.py", 5), py("tests/test_other.py", 5)]) == {}


def test_files_that_are_not_source_are_ignored() -> None:
    files: list[File] = [
        ("README.md", "markdown", 50),
        ("config.json", "json", 50),
        ("app/__init__.py", "python", 5),
        ("app/empty.py", "python", 0),
        ("setup.py", "python", 20),
        ("web/types.d.ts", "typescript", 20),
        ("web/vite.config.ts", "typescript", 20),
        ("web/unknown.xyz", None, 20),
    ]
    assert untested(files) == {}


@pytest.mark.parametrize(
    "folder",
    ["docs", "examples", "scripts", "migrations", "alembic/versions", "fixtures", "vendor"],
)
def test_folders_nobody_tests_are_skipped(folder: str) -> None:
    assert untested([py(f"{folder}/a.py", 100)]) == {}
    assert untested([py(f"app/{folder}/a.py", 100)]) == {}


def test_a_name_collision_across_folders_covers_both() -> None:
    # Known limit of a name-based heuristic: it cannot tell which service.py was tested.
    files = [py("a/service.py"), py("b/service.py"), py("tests/test_service.py")]
    assert untested(files) == {}


def test_ordering_cap_and_determinism() -> None:
    files = [py("small/a.py", 5), py("big/a.py", 500), py("mid/a.py", 50), py("also_mid/a.py", 50)]
    result = find_untested_folders(files)
    assert [f.folder for f in result] == ["big", "also_mid", "mid", "small"]
    assert [f.folder for f in find_untested_folders(list(reversed(files)))] == [
        f.folder for f in result
    ]

    many = [py(f"pkg{i:03d}/a.py", 10) for i in range(MAX_FOLDERS + 30)]
    assert len(find_untested_folders(many)) == MAX_FOLDERS


def test_empty_input() -> None:
    assert find_untested_folders([]) == []
    assert find_untested_folders(iter([])) == []
