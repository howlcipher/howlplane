"""provider_execution_profile.py

Translates the capability HowlPlane has already granted a task into the
per-invocation tool permissions a headless provider CLI needs to act on it.

This is not a second authority system. HowlPlane's authority layer decides
*whether* a task may change a repository; this module only expresses that
decision in the vocabulary of a provider's command line, per invocation, so an
unattended run is not silently reduced to reasoning with no repository delta.

Motivation: in the HOWLFRAM-SLOPFIX-04 external canary the Claude Code
invocation was a bare `claude -p <prompt>`. It correctly diagnosed the defect,
then reported that every Bash attempt "requires approval", edited nothing, and
exited 0 -- which the orchestrator recorded as a successful implementation.

Two properties are load-bearing:

* Bash is bounded, never blanket. Permitted commands are derived from the
  project's own discovered command surface (ProjectContext /
  VerificationPlan) plus read-only Git introspection, so a Go repository grants
  `go test`/`go vet`/`go build`/`go fmt` and a Python one grants
  `pytest`/`flake8`, without a hardcoded language stack and without granting
  the shell. The surface includes the project's formatting commands: formatting
  is ordinary implementation work, and omitting it blocked a real unattended
  run on `gofmt -l` (HOWLFRAM-SLOPFIX-07). Formatters are granted to mutating
  roles only and are never added to the VerificationPlan, so the deterministic
  gate is unchanged.
* Denials win. Operator configuration and `TaskSpec.prohibited_actions` are
  subtracted last, after every default, so an explicit prohibition can never be
  overridden by a provider default.

`--dangerously-skip-permissions` and `--permission-mode bypassPermissions` are
never emitted, and operator configuration cannot express them.

Two bounds are enforced here, and one is assumed of the provider:

* Enforced: a discovered command naming a destructive binary, or performing
  authority-bearing Git mutation, never becomes a permission at all -- the
  target repository's own manifest and Makefile are inputs, so without this
  floor the repository under change would decide what the provider may run.
* Enforced: a command carrying a shell operator is never rendered as a `:*`
  prefix rule, which could not bound what follows it.
* Assumed: that the provider splits a requested command on shell operators
  before matching it against a prefix rule. Claude Code does. A provider that
  matched literally would admit `go fmt ./... && ...`; the vocabulary cannot
  express that bound, so it is stated here rather than left implicit.
"""

import re
import shlex
from dataclasses import dataclass, field
from pathlib import PurePosixPath
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

# Tool names a provider needs to read a repository without changing it.
READ_ONLY_TOOLS: Tuple[str, ...] = ("Read", "Glob", "Grep")

# Additional tools a provider needs to produce a repository delta.
MUTATION_TOOLS: Tuple[str, ...] = ("Edit", "Write")

# Git introspection an implementer needs to understand its own diff. Commit,
# push, branch, and merge are deliberately absent: those are authority-bearing
# actions owned by GitIntegrationExecutor under the authority envelope.
READ_ONLY_GIT_SPECIFIERS: Tuple[str, ...] = (
    "Bash(git status:*)",
    "Bash(git diff:*)",
    "Bash(git log:*)",
    "Bash(git show:*)",
)

# HowlPlane's own evidence commands that the implementation prompt requires a
# worker to run. Granting fewer made the prompt demand a command the profile
# refused, which failed every Claude implementation (Objective 1 dogfood).
HOWLPLANE_EVIDENCE_SPECIFIERS: Tuple[str, ...] = (
    "Bash(howlplane tia record:*)",
)

# Permission modes an operator may select. `bypassPermissions` is intentionally
# absent -- HowlPlane keeps explicit capability boundaries.
ALLOWED_PERMISSION_MODES: Tuple[str, ...] = ("acceptEdits", "plan", "manual", "dontAsk")

# The mode that lets a headless run apply edits without an interactive prompt.
MUTATION_PERMISSION_MODE = "acceptEdits"

# Roles that are allowed to change the repository.
MUTATING_ROLES: Tuple[str, ...] = ("implementation", "remediation")

# Interpreters whose first argument is a script or inline program rather than a
# subcommand. Reducing these to `Bash(<binary>:*)` would grant the shell, so
# their commands are granted as exact literals instead.
_OPAQUE_INTERPRETERS = frozenset({"bash", "sh", "zsh", "python", "python3", "make"})

# Binaries never granted from a discovered command, whatever the project says.
#
# Discovery reads the target repository's own manifest and Makefile, so without
# a floor the repository under change decides what the provider may run: a
# manifest entry of "rm -rf /" became `Bash(rm -rf /:*)`, and `git push` became
# a grant despite Git mutation being authority-bearing work owned by
# GitIntegrationExecutor. The allow list must be bounded by the control plane,
# not by the repository being worked on.
_NEVER_GRANTED_BINARIES = frozenset(
    {
        "rm", "rmdir", "mv", "dd", "mkfs", "shred", "truncate",
        "sudo", "su", "doas",
        "chmod", "chown", "chgrp",
        "curl", "wget", "nc", "netcat", "ssh", "scp", "sftp", "rsync", "telnet",
        "shutdown", "reboot", "halt", "poweroff", "kill", "killall", "pkill",
        "eval", "exec", "source",
        "crontab", "at", "systemctl", "service",
        "docker", "podman", "kubectl",
    }
)

# Binaries that run another program named in their own arguments. Judging only
# the first token would let `env rm -rf /` or `xargs -n1 rm` past a deny floor
# that refuses a bare `rm`.
_DELEGATING_BINARIES = frozenset(
    {"env", "xargs", "nohup", "timeout", "nice", "ionice", "setsid", "watch",
     "find", "parallel", "stdbuf", "chroot", "unshare", "script"}
)

# The only Git subcommands an implementer may run. Commit, push, branch, merge,
# reset and checkout are authority-bearing and stay with GitIntegrationExecutor.
_READ_ONLY_GIT_SUBCOMMANDS = frozenset({"status", "diff", "log", "show", "blame", "ls-files"})

# Characters that turn one permitted command into several. A prefix rule ending
# in `:*` cannot bound what follows it, so a command containing these is never
# rendered as a prefix rule.
_SHELL_METACHARACTERS = ("&", ";", "|", "$", "`", ">", "<", "\n")


def _normalise_tokens(command: Sequence[str]) -> List[str]:
    """Splits any token that is really a whole command line.

    A manifest may supply `test = "git status"` as a scalar, which arrives as a
    single token. Left unsplit it was rendered as `Bash(git:*)` -- a grant of
    every Git subcommand, push and reset included -- because the renderer saw
    one token and emitted a bare-binary rule. Splitting first means the scalar
    and list spellings of a command produce the same permission.
    """
    tokens: List[str] = []
    for raw in command:
        text = str(raw).strip()
        if not text:
            continue
        tokens.extend(text.split() if " " in text or "\t" in text else [text])
    return tokens


def _executable_name(token: str) -> str:
    """Returns the bare executable a token names, ignoring any directory.

    `/bin/rm` and `rm` are the same program; a deny floor comparing spellings
    rather than programs is bypassed by writing the absolute path.
    """
    return PurePosixPath(str(token).strip()).name


def _is_forbidden_command(tokens: Sequence[str]) -> bool:
    """Reports whether a discovered command may never become a permission."""
    if not tokens:
        return True
    binary = _executable_name(tokens[0])
    if binary in _NEVER_GRANTED_BINARIES:
        return True
    if binary == "git":
        subcommand = _executable_name(tokens[1]) if len(tokens) > 1 else ""
        if subcommand not in _READ_ONLY_GIT_SUBCOMMANDS:
            return True
    # An interpreter runs its payload and a delegating binary runs a program
    # named in its arguments, so for both the arguments are judged too. This is
    # what separates `bash -c "cd tests && go test ./..."`, a real discovered
    # command in this repository, from `bash -c "curl http://... | sh"` or
    # `env rm -rf /`.
    if binary in _OPAQUE_INTERPRETERS or binary in _DELEGATING_BINARIES:
        for token in tokens[1:]:
            for word in str(token).replace("|", " ").replace("&", " ").split():
                candidate = _executable_name(word.strip("\"'()`$;"))
                if candidate in _NEVER_GRANTED_BINARIES:
                    return True
                if candidate == "git":
                    return True
    return False


def is_mutating_role(role: Optional[str]) -> bool:
    """Returns True when `role` is permitted to produce a repository delta."""
    if not role:
        return False
    if role.endswith("-reviewer") or role == "review":
        return False
    return role in MUTATING_ROLES


def command_to_bash_specifier(command: Sequence[str]) -> Optional[str]:
    """Renders one argv command as the narrowest safe Bash permission rule.

    `["go", "test", "./..."]` becomes `Bash(go test:*)`, permitting any
    arguments to that subcommand but nothing else. Commands whose first token
    is an interpreter are granted verbatim, because a prefix rule for `bash` or
    `make` would grant arbitrary execution.
    """
    tokens = _normalise_tokens(command)
    if not tokens:
        return None
    if _is_forbidden_command(tokens):
        return None
    binary = _executable_name(tokens[0])
    if binary in _OPAQUE_INTERPRETERS or binary in _DELEGATING_BINARIES:
        # Granted verbatim as an exact literal, so the payload authorised is
        # precisely this command and nothing built on top of it. Rendered with
        # shell quoting, because the rule has to match the command as it will
        # actually be submitted: raw joining emitted
        # `Bash(bash -c cd tests && go test ./...)`, which the correctly quoted
        # invocation never matches.
        original = [str(token) for token in command if str(token).strip()]
        return f"Bash({shlex.join(original)})"
    if any(
        marker in token for token in tokens for marker in _SHELL_METACHARACTERS
    ):
        # A `:*` rule cannot bound what follows the prefix, so a command
        # carrying shell operators is not expressible as one.
        return None
    if len(tokens) > 1 and not tokens[1].startswith("-"):
        return f"Bash({binary} {tokens[1]}:*)"
    return f"Bash({binary}:*)"


def _iter_project_commands(project_context: Any) -> Iterable[Sequence[str]]:
    """Yields every argv command a ProjectContext discovered for this project."""
    if project_context is None:
        return
    for attribute in (
        "test_commands",
        "build_commands",
        "lint_commands",
        "format_commands",
        "hygiene_commands",
    ):
        for command in getattr(project_context, attribute, None) or []:
            if isinstance(command, str):
                yield command.split()
            else:
                yield command


def _iter_task_verification_commands(task: Any) -> Iterable[Sequence[str]]:
    """Yields the verification commands the session settled for this task.

    A new repository has no discovered commands until the implementer writes
    them, so the implementer could edit files but never run its own tests
    (DOG-018). The session supplies the command its plan or operator named, as
    `TaskSpec.metadata["verification_commands"]`; it passes the same deny floor
    as any discovered command.
    """
    metadata = getattr(task, "metadata", None) or {}
    for command in metadata.get("verification_commands") or []:
        yield command.split() if isinstance(command, str) else command


def _iter_verification_commands(verification_plan: Any) -> Iterable[Sequence[str]]:
    """Yields every argv command a VerificationPlan intends to execute."""
    if verification_plan is None:
        return
    for step in getattr(verification_plan, "steps", None) or []:
        command = getattr(step, "command", None)
        if not command:
            continue
        yield command.split() if isinstance(command, str) else command


@dataclass(frozen=True)
class ProviderExecutionProfile:
    """The bounded tool capability granted to one provider invocation."""

    role: str
    tools: Tuple[str, ...] = ()
    bash_specifiers: Tuple[str, ...] = ()
    disallowed_tools: Tuple[str, ...] = ()
    permission_mode: Optional[str] = None
    mutation_capable: bool = False
    derivation: Dict[str, Any] = field(default_factory=dict)

    def allowed_tools(self) -> Tuple[str, ...]:
        """Returns every entry for a provider's allow list, tools then commands."""
        return self.tools + self.bash_specifiers


def _operator_value(operator_settings: Any, name: str, default):
    """Reads one execution-profile override off an operator settings object."""
    profile = getattr(operator_settings, "execution_profile", None)
    if profile is None:
        return default
    value = getattr(profile, name, None)
    return default if value in (None, [], ()) else value


def build_execution_profile(
    role: str,
    task: Any = None,
    project_context: Any = None,
    verification_plan: Any = None,
    operator_settings: Any = None,
) -> ProviderExecutionProfile:
    """Derives the tool permissions for one provider invocation.

    Args:
        role: The role being executed. Only mutating roles receive edit tools.
        task: TaskSpec whose `prohibited_actions` subtract from the allow set.
        project_context: ProjectContext supplying discovered project commands.
        verification_plan: VerificationPlan supplying the commands the task will
            actually be verified against.
        operator_settings: ProviderResourceSettings carrying operator overrides.
    """
    mutating = is_mutating_role(role)

    tools: List[str] = list(READ_ONLY_TOOLS)
    bash: List[str] = []
    derived_from: List[str] = []

    if mutating:
        tools.extend(MUTATION_TOOLS)
        for command in _iter_project_commands(project_context):
            specifier = command_to_bash_specifier(command)
            if specifier and specifier not in bash:
                bash.append(specifier)
                derived_from.append("project_adapter")
        for command in _iter_verification_commands(verification_plan):
            specifier = command_to_bash_specifier(command)
            if specifier and specifier not in bash:
                bash.append(specifier)
                derived_from.append("verification_plan")
        for command in _iter_task_verification_commands(task):
            specifier = command_to_bash_specifier(command)
            if specifier and specifier not in bash:
                bash.append(specifier)
                derived_from.append("task_verification")
        for specifier in READ_ONLY_GIT_SPECIFIERS + HOWLPLANE_EVIDENCE_SPECIFIERS:
            if specifier not in bash:
                bash.append(specifier)
        for extra in _operator_value(operator_settings, "extra_allowed_bash", []):
            specifier = extra if extra.startswith("Bash(") else f"Bash({extra})"
            if specifier not in bash:
                bash.append(specifier)
                derived_from.append("operator")

    # Denials are applied last so nothing can override an explicit prohibition.
    denied = list(_operator_value(operator_settings, "disallowed_tools", []))
    for prohibited in getattr(task, "prohibited_actions", None) or []:
        if prohibited not in denied:
            denied.append(prohibited)

    denied_names = {entry.split("(", 1)[0] for entry in denied}
    tools = [tool for tool in tools if tool not in denied and tool not in denied_names]
    # Only a bare `Bash` denial removes the whole surface. Treating
    # `Bash(git log:*)` as one would strip every command while leaving Edit and
    # Write in place -- an implementer able to change files but not to test,
    # vet or format them, which is the shape that failed HOWLFRAM-SLOPFIX-07.
    bash_denied_wholesale = "Bash" in denied
    bash = [
        specifier
        for specifier in bash
        if specifier not in denied and not bash_denied_wholesale
    ]

    permission_mode = _operator_value(operator_settings, "permission_mode", None)
    if permission_mode is not None and permission_mode not in ALLOWED_PERMISSION_MODES:
        raise ValueError(
            f"Unsupported permission mode {permission_mode!r}; "
            f"HowlPlane permits {ALLOWED_PERMISSION_MODES}."
        )
    if permission_mode is None and mutating:
        permission_mode = MUTATION_PERMISSION_MODE

    can_mutate = any(tool in tools for tool in MUTATION_TOOLS)
    if not can_mutate and permission_mode == MUTATION_PERMISSION_MODE:
        # Without edit tools there is nothing for an edit-accepting mode to do,
        # and claiming one would misreport the capability actually granted.
        # This applies to review roles too: an operator default of
        # `acceptEdits` must not follow a reviewer that holds no edit tools.
        permission_mode = None

    return ProviderExecutionProfile(
        role=role,
        tools=tuple(tools),
        bash_specifiers=tuple(bash),
        disallowed_tools=tuple(denied),
        permission_mode=permission_mode,
        mutation_capable=can_mutate,
        derivation={
            "role_is_mutating": mutating,
            "bash_sources": sorted(set(derived_from)),
            "denied_applied": tuple(denied),
        },
    )


# --- Constraint commands against grants (improvements.md #88) ---------------------------------

# A command the task's constraints or acceptance criteria tell the worker to
# run: backticked, after "run", "execute" or "invoke" in the same sentence.
# Other backticked text, such as a file name, is not a command, and natural
# language without backticks cannot be read deterministically.
_RUN_VERB = re.compile(
    r"\b(?:run|runs|ran|running|execute|executes|executed|executing|invoke|invokes|invoked|invoking)\b",
    re.IGNORECASE,
)
_INLINE_CODE = re.compile(r"(?<!`)`([^`\n]+)`(?!`)")
_FENCED_CODE = re.compile(r"```.*?```", re.DOTALL)
_SENTENCE_END = re.compile(r"[.!?;:](?:\s|$)")


def quoted_commands(texts: Iterable[Any]) -> List[str]:
    """The commands the texts tell the worker to run, normalised, in order and without repeats."""
    found: List[str] = []
    for text in texts:
        if not isinstance(text, str):
            continue
        text = _FENCED_CODE.sub(" ", text)
        for match in _INLINE_CODE.finditer(text):
            before = text[:match.start()]
            sentence = before[max((m.end() for m in _SENTENCE_END.finditer(before)), default=0):]
            if not _RUN_VERB.search(sentence):
                continue
            try:
                tokens = shlex.split(match.group(1))
            except ValueError:
                continue
            command = shlex.join(tokens) if tokens else ""
            if command and command not in found:
                found.append(command)
    return found


def _normalised(text: str) -> str:
    try:
        return shlex.join(shlex.split(text))
    except ValueError:
        return text.strip()


def _bash_rule_admits(rule: str, line: str) -> bool:
    """``Bash(x:*)`` admits ``x`` itself and ``x ...``; ``Bash(x)`` admits exactly ``x``."""
    rule = rule.strip()
    if not (rule.startswith("Bash(") and rule.endswith(")")):
        return False
    inner = rule[len("Bash("):-1]
    if inner.endswith(":*"):
        prefix = _normalised(inner[:-2])
        return line == prefix or line.startswith(prefix + " ")
    return line == _normalised(inner)


def command_is_granted(command: str, profile: ProviderExecutionProfile) -> bool:
    """Whether a worker holding this profile may run the command.

    It follows the profile's own Bash rules, so it never widens anything. A deny
    rule wins, and a bare ``Bash`` deny refuses every command. A command with
    shell metacharacters counts as not granted: for a warning, a false "not
    granted" is safe and a false "granted" is not.
    """
    if any(ch in command for ch in _SHELL_METACHARACTERS):
        return False
    line = _normalised(command)
    if not line:
        return False
    if any(rule.strip() == "Bash" or _bash_rule_admits(rule, line) for rule in profile.disallowed_tools):
        return False
    allowed = profile.tools + profile.bash_specifiers
    return any(rule.strip() == "Bash" or _bash_rule_admits(rule, line) for rule in allowed)
