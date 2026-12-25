"""Unit tests for advisory CI workflow coverage checks."""

from pathlib import Path

import pytest
import yaml

from howlplane.control_plane.ci_coverage import uncovered_ci_checks


pytestmark = pytest.mark.unit


def _workflow(root: Path, name: str, runs: list[str]) -> Path:
    path = root / ".github" / "workflows" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = {"jobs": {"ci": {"steps": [{"run": script} for script in runs]}}}
    path.write_text(yaml.safe_dump(doc), encoding="utf-8")
    return path


def test_pytest_covered_and_case_sensitive(tmp_path):
    _workflow(tmp_path, "test.yml", ["pytest tests/ -q"])
    assert uncovered_ci_checks(tmp_path, [["python3", "-m", "pytest", "-q"]]) == []
    assert uncovered_ci_checks(tmp_path, [["PYTEST", "-q"]]) == ["pytest"]


def test_make_target_requires_matching_command_and_target(tmp_path):
    _workflow(tmp_path, "ci.yml", ["make test-fast", "make -j 4"])
    assert uncovered_ci_checks(tmp_path, []) == ["make", "make test-fast"]
    assert uncovered_ci_checks(tmp_path, [["make", "test-fast"]]) == []
    assert uncovered_ci_checks(tmp_path, [["make", "docs"]]) == ["make test-fast"]
    assert uncovered_ci_checks(tmp_path, [["make", "docs"], ["echo", "test-fast"]]) == ["make test-fast"]


def test_slopslint_and_other_tools_detected_and_deduplicated(tmp_path):
    _workflow(tmp_path, "hygiene.yml", [
        "slopslint check --classify --enforce\nslopslint ratchet origin/main",
        "\n".join([
            "go test ./...", "go vet ./...", "cargo clippy", "ruff check .",
            "flake8 src/", "mypy src/", "bandit -r src/", "black --check .",
            "eslint .", "npx playwright test", "node verify.js",
            "pnpm test", "yarn run typecheck",
        ]),
    ])
    expected = [
        "bandit", "black", "cargo clippy", "eslint", "flake8", "go test", "go vet",
        "mypy", "node verify.js", "npx playwright", "pnpm test", "ruff", "slopslint", "yarn run typecheck",
    ]
    assert uncovered_ci_checks(tmp_path, []) == expected
    assert "slopslint" not in uncovered_ci_checks(
        tmp_path, [["/home/user/.local/bin/slopslint", "check", "--classify", "--enforce"]],
    )


def test_shell_script_path_check_and_coverage(tmp_path):
    _workflow(tmp_path, "e2e.yml", [
        "bash scripts/browser_test.sh",
        "sh -euo pipefail scripts/verify_release.sh",
        "bash ./test",
        "bash scripts/build_docs.sh",
        "bash -c 'echo hello'",
    ])
    assert uncovered_ci_checks(tmp_path, []) == [
        "bash ./test",
        "bash scripts/browser_test.sh",
        "sh scripts/verify_release.sh",
    ]
    assert uncovered_ci_checks(tmp_path, [["./scripts/browser_test.sh"], ["pytest"]]) == [
        "bash ./test",
        "sh scripts/verify_release.sh",
    ]
    assert uncovered_ci_checks(
        tmp_path, [["./scripts/browser_test.sh"], ["bash", "./test"], ["sh", "scripts/verify_release.sh"]],
    ) == []


def test_shell_punctuation_and_quoting_handled_cleanly(tmp_path):
    _workflow(tmp_path, "punct.yml", [
        "pytest; echo done",
        "make test-fast; echo done",
        "make lint&&echo ok",
        "ruff check .|tee ruff.log",
        "make 2>&1",
        'bash "scripts/check;1.sh"; echo done',
        'FOO="a;b" mypy src/',
        "bash -c 'pytest; echo hi'",
        'flake8 src/; echo "unclosed',
    ])
    assert uncovered_ci_checks(tmp_path, []) == [
        "bash scripts/check;1.sh",
        "flake8",
        "make",
        "make lint",
        "make test-fast",
        "mypy",
        "pytest",
        "ruff",
    ]
    assert uncovered_ci_checks(tmp_path, [["make", "test-fast"]]) == [
        "bash scripts/check;1.sh",
        "flake8",
        "make lint",
        "mypy",
        "pytest",
        "ruff",
    ]


def test_env_prefix_timeout_nice_and_backslash_continuations(tmp_path):
    _workflow(tmp_path, "multi.yml", [
        "PYTHONPATH=. timeout 600 python -m py\\\ntest tests/ -q",
        "FOO=1 nice -n 5 make \\\n  test-fast",
        "npm run \\\n  lint",
        "bash \\\n  scripts/browser_test.sh",
    ])
    assert uncovered_ci_checks(tmp_path, []) == [
        "bash scripts/browser_test.sh",
        "make test-fast",
        "npm run lint",
        "pytest",
    ]
    assert uncovered_ci_checks(
        tmp_path,
        [["bash", "scripts/browser_test.sh"], ["make", "test-fast"], ["npm", "run", "lint"], ["pytest"]],
    ) == []


def test_setup_lines_and_non_checks_ignored(tmp_path):
    _workflow(tmp_path, "setup.yml", [
        "\n".join([
            "# comment line",
            "pip install -r requirements.txt",
            "python -m pip install --upgrade pip",
            "apt-get update && apt-get install -y jq",
            "mkdir -p .slop/tombstones",
            "echo done",
            "git fetch origin main",
            "curl -fsSL https://example.invalid/install.sh",
            "cd /tmp/work",
            "export PATH=$PATH:/usr/local/bin",
            "bash scripts/install_slopslint.sh",
            "go build -o app ./cmd/app",
            "go run ./cmd/tool",
            "if [ -f README ]; then",
            "test -f README",
            "VER=$(echo make test-fast)",
            "npm ci",
            "cargo build",
        ]),
    ])
    assert uncovered_ci_checks(tmp_path, []) == []


def test_malformed_unreadable_and_non_mapping_workflows_skipped(tmp_path, monkeypatch):
    _workflow(tmp_path, "a_good.yml", ["mypy src/"])
    _workflow(tmp_path, "z_good.yml", ["ruff check ."])
    wf_dir = tmp_path / ".github" / "workflows"
    (wf_dir / "bad_timestamp.yml").write_text("date: 2026-02-30\n", encoding="utf-8")
    (wf_dir / "broken.yml").write_text("jobs: [\nunclosed", encoding="utf-8")
    (wf_dir / "binary.yml").write_bytes(b"\xff\xfe\x00\x01")
    (wf_dir / "deep.yml").write_text("[" * 2000 + "]" * 2000, encoding="utf-8")
    (wf_dir / "odd_shapes.yml").write_text(
        yaml.safe_dump({
            "jobs": {
                "a": "not-a-dict",
                "b": {"steps": "not-a-list"},
                "c": {"steps": ["not-a-dict", {"run": 42}, {"run": None}]},
            },
        }),
        encoding="utf-8",
    )
    (wf_dir / "scalar.yml").write_text("just a string\n", encoding="utf-8")
    stat_error = wf_dir / "stat_error.yml"
    stat_error.write_text("jobs: {}\n", encoding="utf-8")

    real_is_file = Path.is_file

    def flaky_is_file(self, *args, **kwargs):
        if self == stat_error:
            raise OSError("simulated stat failure")
        return real_is_file(self, *args, **kwargs)

    monkeypatch.setattr(Path, "is_file", flaky_is_file)
    assert uncovered_ci_checks(tmp_path, []) == ["mypy", "ruff"]


def test_missing_dirs_file_workflows_and_yaml_extension(tmp_path):
    assert uncovered_ci_checks(tmp_path, []) == []

    as_file = tmp_path / "file_case"
    (as_file / ".github").mkdir(parents=True)
    (as_file / ".github" / "workflows").write_text("not a dir\n", encoding="utf-8")
    assert uncovered_ci_checks(as_file, []) == []

    yaml_case = tmp_path / "yaml_case"
    _workflow(yaml_case, "checks.yaml", ["ruff check ."])
    assert uncovered_ci_checks(yaml_case, []) == ["ruff"]


def test_directly_run_and_python_scripts_are_checks(tmp_path):
    # HowlNotes CI (session fd23fc16): its browser layer is `python3 tests/browser_test.py`, its suite `./scripts/test.sh`.
    _workflow(tmp_path, "ci.yml", [
        "./scripts/bootstrap.sh\n./scripts/test.sh",
        "python3 tests/browser_test.py\npython3 scripts/install_deps.py\npython3 -c 'print(1)'",
        "./test",
    ])
    assert uncovered_ci_checks(tmp_path, [["go", "test", "./..."]]) == [
        "./scripts/test.sh", "./test", "python3 tests/browser_test.py",
    ]
    # The same file named with or without `./` is covered; a bare `./test` is not covered by `pytest`.
    assert uncovered_ci_checks(tmp_path, [["bash", "scripts/test.sh"], ["python3", "tests/browser_test.py"],
                                          ["python3", "-m", "pytest"]]) == ["./test"]


def test_labels_with_lone_surrogates_can_always_be_printed(tmp_path):
    path = tmp_path / ".github" / "workflows" / "ci.yml"
    path.parent.mkdir(parents=True)
    path.write_text('jobs:\n  ci:\n    steps:\n      - run: "npm run test-\\uD83D\\uDE00"\n', encoding="utf-8")
    labels = uncovered_ci_checks(tmp_path, [])
    assert len(labels) == 1 and labels[0].startswith("npm run test-")
    labels[0].encode("utf-8")  # raised UnicodeEncodeError before labels were escaped


def test_words_match_exactly_and_in_order(tmp_path):
    # Review finding: `key in token` let `make test-fast` cover `make test`, and one `bash -c` string cover all.
    _workflow(tmp_path, "ci.yml", ["make test\nmake test-fast\ngo test ./...\n./run_tests.sh"])
    assert uncovered_ci_checks(tmp_path, [["make", "test-fast"]]) == ["./run_tests.sh", "go test", "make test"]
    assert uncovered_ci_checks(tmp_path, [["bash", "-c", "make lint && pytest"]]) == [
        "./run_tests.sh", "go test", "make test", "make test-fast"]
    # The same `bash -c` form covers what it actually runs, and a root script matches with or without `./`.
    assert uncovered_ci_checks(tmp_path, [["bash", "-c", "make test && make test-fast; go test ./..."],
                                          ["bash", "run_tests.sh"]]) == []


def test_node_tool_setup_steps_are_not_checks(tmp_path):
    _workflow(tmp_path, "ci.yml", [
        "npx playwright install --with-deps\nnode --version\nnpm run build\nnpx tsc --noEmit\nnpm run lint",
    ])
    assert uncovered_ci_checks(tmp_path, []) == ["npm run lint", "npx tsc"]


@pytest.mark.parametrize(
    ("run_line", "expected"),
    [
        ("env PYTHONNOUSERSITE=1 pytest -q", ["pytest"]),
        ("env -u FOO python3 scripts/test_seo.py", ["python3 scripts/test_seo.py"]),
        ("/usr/bin/env python3 -m mypy src/", ["mypy"]),
        ("/bin/env python3.13 -m ruff check .", ["ruff"]),
        ("env -i --chdir sub -- A=1 timeout 60 ruff check .", ["ruff"]),
        ("env --unset=FOO python3.14 -m flake8 src/", ["flake8"]),
        ("python3.12 -m pytest", ["pytest"]),
        ("/opt/venv/bin/python3.12 scripts/test_seo.py", ["python3.12 scripts/test_seo.py"]),
        ("python3 -u scripts/test_seo.py", ["python3 scripts/test_seo.py"]),
        ("python3 -W ignore scripts/test_seo.py", ["python3 scripts/test_seo.py"]),
        ("python3 -X dev scripts/test_seo.py", ["python3 scripts/test_seo.py"]),
        ("python3 -Wignore scripts/test_seo.py", ["python3 scripts/test_seo.py"]),
        ("python3 --check-hash-based-pycs default scripts/test_seo.py", ["python3 scripts/test_seo.py"]),
        ("python3 -- scripts/test_seo.py", ["python3 scripts/test_seo.py"]),
        ("python3 -W ignore -m pytest", ["pytest"]),
        ("python3 -Im pytest", ["pytest"]),
        ("python3 -mblack .", ["black"]),
        ("env", []),
        ("env FOO=1", []),
        ("env -u FOO", []),
        ("./env pytest", []),
        ("python3 - scripts/test_seo.py", []),
        ("python3 -c pass scripts/test_seo.py", []),
        ("python3 -m http.server scripts/test_seo.py", []),
        ("sh -c true scripts/verify.sh", []),
        ("python3-config scripts/test_seo.py", []),
    ],
)
def test_ci_env_versioned_python_and_launcher_flags(
    tmp_path: Path, run_line: str, expected: list[str],
):
    _workflow(tmp_path, "ci.yml", [run_line])
    assert uncovered_ci_checks(tmp_path, []) == expected


@pytest.mark.parametrize(
    ("ci_line", "label", "verify_cmd", "covered"),
    [
        ("python3 scripts/test_seo.py", "python3 scripts/test_seo.py",
         ["env", "-u", "FOO", "python3", "scripts/test_seo.py"], True),
        ("python3 scripts/test_seo.py", "python3 scripts/test_seo.py",
         ["/usr/bin/env", "python3.12", "scripts/test_seo.py"], True),
        ("python3 scripts/test_seo.py", "python3 scripts/test_seo.py",
         ["/opt/venv/bin/python3.12", "scripts/test_seo.py"], True),
        ("python3 scripts/test_seo.py", "python3 scripts/test_seo.py",
         ["python3", "-u", "scripts/test_seo.py"], True),
        ("python3 scripts/test_seo.py", "python3 scripts/test_seo.py",
         ["python3", "-W", "ignore", "scripts/test_seo.py"], True),
        ("python3 scripts/test_seo.py", "python3 scripts/test_seo.py",
         ["python3", "-X", "dev", "scripts/test_seo.py"], True),
        ("python3 scripts/test_seo.py", "python3 scripts/test_seo.py",
         ["env"], False),
        ("python3 scripts/test_seo.py", "python3 scripts/test_seo.py",
         ["python3", "-c", "pass", "scripts/test_seo.py"], False),
        ("python3 scripts/test_seo.py", "python3 scripts/test_seo.py",
         ["python3", "-m", "http.server", "scripts/test_seo.py"], False),
        ("bash scripts/verify.sh", "bash scripts/verify.sh",
         ["sh", "-euo", "pipefail", "scripts/verify.sh"], True),
        ("bash scripts/verify.sh", "bash scripts/verify.sh",
         ["env", "A=1", "bash", "scripts/verify.sh"], True),
        ("bash scripts/verify.sh", "bash scripts/verify.sh",
         ["sh", "-c", "true", "scripts/verify.sh"], False),
        ("pytest -q", "pytest",
         ["env", "PYTHONNOUSERSITE=1", "python3.12", "-m", "pytest", "-q"], True),
    ],
)
def test_verify_env_versioned_python_and_launcher_flags(
    tmp_path: Path, ci_line: str, label: str, verify_cmd: list[str], covered: bool,
):
    _workflow(tmp_path, "ci.yml", [ci_line])
    assert uncovered_ci_checks(tmp_path, []) == [label]
    expected = [] if covered else [label]
    assert uncovered_ci_checks(tmp_path, [verify_cmd]) == expected
