"""Advisory comparison of GitHub Actions CI checks against verification commands."""

from __future__ import annotations

from pathlib import Path
import re
import shlex
from typing import Any, Iterable

import yaml

_ENV_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")
_SIMPLE_TOOLS = frozenset({
    "pytest", "ruff", "flake8", "mypy", "bandit", "black", "eslint", "slopslint",
})
# Binaries `npx` runs that are checks in their own right; `playwright` only as `playwright test`.
_NPX_CHECKS = frozenset({"eslint", "jest", "vitest", "mocha", "tsc", "prettier", "playwright"})
# Marks a key that names a script path, matched by position (run directly or by a launcher), not as any word.
SCRIPT = "@script"
_SUBCOMMAND_TOOLS: dict[str, frozenset[str]] = {
    "go": frozenset({"test", "vet"}),
    "cargo": frozenset({"test", "clippy"}),
}
_NODE_PKG_MANAGERS = frozenset({"npm", "pnpm", "yarn"})
_SCRIPT_KEYWORDS = ("test", "check", "lint", "verify")
_ENV_COMMANDS = frozenset({"env", "/usr/bin/env", "/bin/env"})
_ENV_VALUE_FLAGS = frozenset({"-u", "--unset", "-C", "--chdir", "-S", "--split-string"})
_PYTHON = re.compile(r"python(?:3(?:\.\d+)?)?")
_PYTHON_VALUE_FLAGS = frozenset({"-W", "-X", "--check-hash-based-pycs"})
_TIMEOUT_VALUE_FLAGS = frozenset({"-k", "--kill-after", "-s", "--signal"})
_NICE_VALUE_FLAGS = frozenset({"-n", "--adjustment"})
_MAKE_VALUE_FLAGS = frozenset({
    "-C", "-f", "-I", "-o", "-W", "-E",
    "--directory", "--file", "--makefile", "--include-dir", "--old-file", "--what-if", "--eval",
})
_SHELL_OPS = frozenset("|&;><")


def _logical_lines(script: str) -> list[str]:
    lines: list[str] = []
    buf = ""
    for raw in script.splitlines():
        if not buf:
            stripped = raw.lstrip()
            if not stripped or stripped.startswith("#"):
                continue
        if (len(raw) - len(raw.rstrip("\\"))) % 2 == 1:
            buf += raw[:-1]
            continue
        full = (buf + raw).strip()
        buf = ""
        if full and not full.startswith("#"):
            lines.append(full)
    tail = buf.strip()
    if tail and not tail.startswith("#"):
        lines.append(tail)
    return lines


def _tokenize(line: str) -> list[str]:
    tokens: list[str] = []
    buf: list[str] = []
    in_token = False
    quoted = False
    quote: str | None = None
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if quote == "'":
            if ch == "'":
                quote = None
            else:
                buf.append(ch)
        elif quote == '"':
            if ch == '"':
                quote = None
            elif ch == "\\" and i + 1 < n and line[i + 1] in {'"', "\\", "$", "`"}:
                i += 1
                buf.append(line[i])
            else:
                buf.append(ch)
        elif ch == "\\" and i + 1 < n:
            i += 1
            buf.append(line[i])
            in_token = True
            quoted = True
        elif ch in {"'", '"'}:
            quote = ch
            in_token = True
            quoted = True
        elif ch.isspace():
            if in_token:
                tokens.append("".join(buf))
                buf = []
                in_token = False
                quoted = False
        elif ch == "#" and not in_token:
            break
        elif ch in _SHELL_OPS:
            if in_token:
                word = "".join(buf)
                if not (ch in {">", "<"} and not quoted and word.isdigit()):
                    tokens.append(word)
            return tokens
        else:
            buf.append(ch)
            in_token = True
        i += 1
    if in_token:
        tokens.append("".join(buf))
    return tokens


def _skip_wrapper(
    tokens: list[str], index: int, value_flags: frozenset[str], *, consume_arg: bool = False
) -> int:
    index += 1
    while index < len(tokens) and tokens[index].startswith("-"):
        tok = tokens[index]
        if tok == "--":
            index += 1
            break
        index += 2 if tok in value_flags else 1
    if consume_arg and index < len(tokens):
        index += 1
    return index


def _strip_prefixes(tokens: list[str]) -> list[str]:
    index = 0
    while index < len(tokens):
        tok = tokens[index]
        if _ENV_ASSIGN.match(tok):
            if tok.count("$(") > tok.count(")") or tok.count("`") % 2 == 1:
                return []
            index += 1
        elif tok in _ENV_COMMANDS:
            index = _skip_wrapper(tokens, index, _ENV_VALUE_FLAGS)
        elif tok == "timeout":
            index = _skip_wrapper(tokens, index, _TIMEOUT_VALUE_FLAGS, consume_arg=True)
        elif tok == "nice":
            index = _skip_wrapper(tokens, index, _NICE_VALUE_FLAGS)
        else:
            break
    return tokens[index:]


def _is_python(tool: str) -> bool:
    return _PYTHON.fullmatch(tool) is not None


def _python_target(args: list[str]) -> tuple[str | None, str | None]:
    it = iter(args)
    for tok in it:
        if tok == "--":
            return (None, next(it, None) or None)
        if tok == "-":
            return (None, None)
        if not tok.startswith("-"):
            return (None, tok)
        if tok in _PYTHON_VALUE_FLAGS:
            next(it, None)
        elif tok.startswith(("--", "-W", "-X")):
            continue
        else:
            before_m, sep, attached = tok.partition("m")
            if "c" in before_m:
                return (None, None)
            if sep:
                return (attached or next(it, None), None)
    return (None, None)


def _make_target(args: list[str]) -> str | None:
    skip_next = False
    for i, tok in enumerate(args):
        if skip_next:
            skip_next = False
            continue
        if tok in _MAKE_VALUE_FLAGS or (tok == "-j" and i + 1 < len(args) and args[i + 1].isdigit()):
            skip_next = True
            continue
        if not tok.startswith("-") and "=" not in tok:
            return tok
    return None


def _shell_script(args: list[str]) -> str | None:
    it = iter(args)
    for tok in it:
        if tok == "--":
            return next(it, None) or None
        if tok.startswith(("-", "+")):
            if not tok.startswith("--") and "c" in tok:
                return None
            if not tok.startswith("--") and tok.endswith("o"):
                next(it, None)
            continue
        return tok
    return None


def _launched_script(tool: str, args: list[str]) -> str | None:
    if _is_python(tool):
        return _python_target(args)[1]
    if tool in {"bash", "sh"}:
        return _shell_script(args)
    if tool == "node":
        return next((tok for tok in args if not tok.startswith("-")), None)
    return None


def _keyword_script(label: str, script: str) -> tuple[str, tuple[str, ...]] | None:
    """A script counts as a check when its file name says so (test, check, lint, verify), not an installer."""
    base = Path(script).name.lower()
    if "install" in base or not any(word in base for word in _SCRIPT_KEYWORDS):
        return None
    return (label, (SCRIPT, _normalize_path(script)))


def _normalize_path(word: str) -> str:
    """`./scripts/test.sh` and `scripts/test.sh` name one file."""
    while word.startswith("./"):
        word = word[2:]
    return word


def _parse_node_manager(tool: str, args: list[str]) -> tuple[str, tuple[str, ...]] | None:
    if not args:
        return None
    if args[0] == "test":
        return (f"{tool} test", (tool, "test"))
    if args[0] == "run":
        script = next((tok for tok in args[1:] if not tok.startswith("-")), None)
        # `npm run build` is not a check; `npm run lint` and `npm run test:e2e` are.
        if script and "install" not in script and any(word in script for word in _SCRIPT_KEYWORDS):
            return (f"{tool} run {script}", (tool, "run", script))
    return None


def _parse_npx(args: list[str]) -> tuple[str, tuple[str, ...]] | None:
    words = [tok for tok in args if not tok.startswith("-")]
    if not words or words[0] not in _NPX_CHECKS or "install" in words[1:]:
        return None
    if words[0] == "playwright" and "test" not in words[1:]:
        return None
    return (f"npx {words[0]}", (words[0],))


def _parse_check(tokens: list[str]) -> tuple[str, tuple[str, ...]] | None:
    if not tokens:
        return None
    tool = Path(tokens[0]).name
    args = tokens[1:]
    if _is_python(tool):
        mod, script = _python_target(args)
        if script and script.endswith(".py"):
            # `python3 tests/browser_test.py`: the HowlNotes browser layer that session fd23fc16 missed.
            return _keyword_script(f"{tool} {script}", script)
        return (mod, (mod,)) if mod in _SIMPLE_TOOLS else None
    if tool in _SIMPLE_TOOLS:
        return (tool, (tool,))
    if tool in _SUBCOMMAND_TOOLS:
        if args and args[0] in _SUBCOMMAND_TOOLS[tool]:
            return (f"{tool} {args[0]}", (tool, args[0]))
        return None
    if tool in _NODE_PKG_MANAGERS:
        return _parse_node_manager(tool, args)
    if tool == "npx":
        return _parse_npx(args)
    if tool == "make":
        target = _make_target(args)
        return (f"make {target}", ("make", target)) if target else ("make", ("make",))
    script = _launched_script(tool, args)
    if script:
        return _keyword_script(f"{tool} {script}", script)
    if "/" in tokens[0]:
        # A script run directly, for example `./scripts/test.sh`.
        return _keyword_script(tokens[0], tokens[0])
    return None


def _iter_run_scripts(doc: Any) -> Iterable[str]:
    if not isinstance(doc, dict):
        return
    jobs = doc.get("jobs")
    if not isinstance(jobs, dict):
        return
    for job in jobs.values():
        steps = job.get("steps") if isinstance(job, dict) else None
        if not isinstance(steps, list):
            continue
        for step in steps:
            if isinstance(step, dict) and isinstance(step.get("run"), str):
                yield step["run"]


def _is_workflow_file(entry: Path) -> bool:
    try:
        return entry.suffix in {".yml", ".yaml"} and entry.is_file()
    except OSError:
        return False


def _workflow_files(repo: Path) -> list[Path]:
    try:
        workflows_dir = Path(repo) / ".github" / "workflows"
        if not workflows_dir.is_dir():
            return []
        files = [entry for entry in workflows_dir.iterdir() if _is_workflow_file(entry)]
        return sorted(files, key=lambda item: item.name)
    except OSError:
        return []


def _file_checks(path: Path) -> list[tuple[str, tuple[str, ...]]]:
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
        found: list[tuple[str, tuple[str, ...]]] = []
        for script in _iter_run_scripts(doc):
            for line in _logical_lines(script):
                parsed = _parse_check(_strip_prefixes(_tokenize(line)))
                if parsed is not None:
                    found.append(parsed)
        return found
    except Exception:
        return []


def _segments(command: list[str]) -> list[list[str]]:
    """Split a verify argv into simple commands, expanding shell scripts such as `bash -c 'a && b'`.

    Words are compared exactly, so `make test-fast` does not cover CI's `make test`, and a one-string
    `bash -c` script is read as the commands it runs rather than as one word containing every name.
    """
    segments: list[list[str]] = [[]]
    for token in command:
        if not isinstance(token, str):
            continue
        if any(ch.isspace() for ch in token) or any(op in token for op in ("&&", "||", ";", "|")):
            try:
                lexer = shlex.shlex(token, posix=True, punctuation_chars=True)
                lexer.whitespace_split = True
                words = list(lexer)
            except ValueError:
                words = token.split()
            segments.append([])
            for word in words:
                if word and set(word) <= set("|&;()<>"):
                    segments.append([])
                else:
                    segments[-1].append(word)
            segments.append([])
        else:
            segments[-1].append(token)
    return [segment for segment in segments if segment]


def _runs_script(segment: list[str], path: str) -> bool:
    """True when the segment runs `path` directly or through a launcher such as `bash` or `python3`."""
    words = _strip_prefixes(segment)
    if not words:
        return False
    if _normalize_path(words[0]) == path:
        return True
    script = _launched_script(Path(words[0]).name, words[1:])
    return script is not None and _normalize_path(script) == path


def _has_in_order(words: list[str], keys: tuple[str, ...]) -> bool:
    remaining = iter(words)
    return all(any(word == key or Path(word).name == key for word in remaining) for key in keys)


def _is_covered(keys: tuple[str, ...], verify_commands: list[list[str]]) -> bool:
    for command in verify_commands:
        for segment in _segments(list(command)):
            if keys and keys[0] == SCRIPT:
                if _runs_script(segment, keys[1]):
                    return True
            elif _has_in_order(segment, keys):
                return True
    return False


def uncovered_ci_checks(repo: Path, verify_commands: list[list[str]]) -> list[str]:
    """Return sorted labels for CI checks in `.github/workflows` not matched by `verify_commands`."""
    try:
        commands = [list(cmd) for cmd in (verify_commands or []) if isinstance(cmd, (list, tuple))]
        checks: dict[str, tuple[str, ...]] = {}
        for path in _workflow_files(repo):
            for label, keys in _file_checks(path):
                checks[label] = keys
        # Workflow text can hold lone surrogates (YAML "\\uD83D"); escape them so printing a label never raises.
        return sorted(label.encode("utf-8", "backslashreplace").decode("utf-8")
                      for label, keys in checks.items() if not _is_covered(keys, commands))
    except Exception:
        return []
