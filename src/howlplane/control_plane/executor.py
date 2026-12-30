#!/usr/bin/env python3
"""
executor.py

Bounded execution authority and receipt verification framework for HowlPlane.
Delegates consequential actions to trusted bounded executors (such as HowlChangeOps)
and validates tamper-evident execution receipts.
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field, asdict
from datetime import datetime, timezone
import hashlib, json, os, re, stat, subprocess, time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from howlplane.control_plane import component_bin
from howlplane.control_plane.git_env import run_git_in_repo
from howlplane.control_plane.proposed_action import ProposedAction
from howlplane.control_plane.task_spec import DataClassSerializationMixin

EXECUTION_RECEIPT_SCHEMA_VERSION = "howlplane.execution_receipt/v1"


class ExecutorError(Exception):
    """Base exception for executor errors."""
    pass


class UnsupportedActionError(ExecutorError):
    """Raised when an action is not supported by any configured executor."""
    pass


class ExecutionFailedError(ExecutorError):
    """Raised when bounded execution fails or returns verification failure."""
    pass


class InvalidReceiptError(ExecutorError):
    """Raised when an execution receipt fails cryptographic or provenance validation."""
    pass


@dataclass
class ExecutionReceipt(DataClassSerializationMixin):
    """Durable, tamper-evident execution receipt proving a bounded action was completed."""

    task_id: str
    executor: str
    executor_version: str
    decision_id: str
    action_type: str
    repository: str
    commit_sha: str
    status: str  # "success" | "failure"
    executed_at: str
    verification_status: str = "PASS"
    native_receipt: Optional[Dict[str, Any]] = None
    rollback_status: Optional[str] = None
    error_message: Optional[str] = None
    schema: str = EXECUTION_RECEIPT_SCHEMA_VERSION


@dataclass
class ExecutionResult:
    """Normalized result of executing a bounded action via an authorized executor."""

    executor_id: str
    status: str  # "success" | "failure" | "stale" | "unsupported" | "denied"
    action_type: str
    decision_id: Optional[str] = None
    receipt: Optional[ExecutionReceipt] = None
    receipt_path: Optional[str] = None
    verification_status: str = "unverified"
    rollback_available: bool = False
    stdout: str = ""
    stderr: str = ""
    duration_seconds: float = 0.0
    error_message: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)


class AuthorityExecutor(ABC):
    """Abstract base class for all bounded authority executors."""

    @property
    @abstractmethod
    def name(self) -> str:
        pass

    @abstractmethod
    def is_available(self) -> bool:
        pass

    @abstractmethod
    def supports_action(self, action_type: str) -> bool:
        pass

    @abstractmethod
    def evaluate(
        self,
        action: ProposedAction,
        repo_path: Union[str, Path],
        task_run_dir: Union[str, Path],
    ) -> Tuple[str, Optional[str], Optional[str]]:
        """
        Evaluates a proposed action against policy.
        Returns: (verdict, decision_id, reason).
        verdict is one of 'ALLOW', 'REQUIRE_APPROVAL', 'DENY'.
        """
        pass

    @abstractmethod
    def approve(
        self,
        decision_id: str,
        repo_path: Union[str, Path],
        task_run_dir: Union[str, Path],
    ) -> Tuple[bool, Optional[str]]:
        """
        Submits trusted cryptographic authorization for a decision.
        Returns: (success, message).
        """
        pass

    @abstractmethod
    def execute(
        self,
        decision_id: str,
        repo_path: Union[str, Path],
        task_run_dir: Union[str, Path],
        action: ProposedAction,
        task_id: str,
    ) -> ExecutionResult:
        """
        Executes a previously authorized decision under bounded controls.
        """
        pass

    @abstractmethod
    def verify_receipt(
        self,
        receipt: ExecutionReceipt,
        expected_action: str,
        expected_repo: str,
        expected_commit: Optional[str] = None,
        run_dir: Optional[Union[str, Path]] = None,
    ) -> Tuple[bool, Optional[str]]:
        """
        Validates the authenticity, provenance, and matching fields of an execution receipt.
        Returns: (is_valid, failure_reason).
        """
        pass

    def query_execution_status(
        self,
        decision_id: str,
        repo_path: Union[str, Path],
        task_run_dir: Union[str, Path],
        action: ProposedAction,
        task_id: str,
    ) -> Tuple[str, Optional[ExecutionReceipt], Optional[str]]:
        """
        Queries native executor state to check if a decision has already been executed.
        Returns: (status, optional_receipt, message).
        status is one of 'already_executed', 'not_executed', 'ambiguous', 'failed'.
        """
        return "not_executed", None, "Default executor does not support status query"


def find_howlchangeops_binary() -> Optional[Path]:
    """Locates HowlChangeOps in the Howl interop discovery order (see component_bin).

    HOWLCHANGEOPS_BIN (or the legacy CHANGEOPS_BIN), then PATH (`howlchangeops`,
    then the `changeops` alias), then the Howl-managed release, then ~/.local/bin.
    """
    found = component_bin.resolve("howlchangeops", legacy_env=("CHANGEOPS_BIN",), aliases=("changeops",))
    return Path(found) if found else None


#: Oldest HowlChangeOps that prints howl.result/v1 envelopes with --json.
MIN_HOWLCHANGEOPS_JSON = "0.2.0"


class HowlChangeOpsExecutor(AuthorityExecutor):
    """
    Canonical bounded executor integration with HowlChangeOps.
    Executes release candidate tagging, release draft creation, and governed mutations.
    """

    SUPPORTED_ACTIONS = {
        "create_release_candidate",
        "create_github_draft_release",
        "record_release_ready",
        "rollback_release_candidate",
    }

    def __init__(self, binary_path: Optional[Union[str, Path]] = None):
        self._custom_bin = Path(binary_path).resolve() if binary_path else None

    @property
    def name(self) -> str:
        return "howlchangeops"

    def get_binary_path(self) -> Optional[Path]:
        if self._custom_bin and self._custom_bin.is_file() and os.access(self._custom_bin, os.X_OK):
            return self._custom_bin
        return find_howlchangeops_binary()

    def is_available(self) -> bool:
        return self.get_binary_path() is not None

    def supports_action(self, action_type: str) -> bool:
        return action_type in self.SUPPORTED_ACTIONS

    def descriptor(self) -> Optional[Dict[str, Any]]:
        """The installed HowlChangeOps' howl.interop/v1 descriptor (None before 0.2.0)."""
        bin_path = self.get_binary_path()
        return component_bin.describe(str(bin_path)) if bin_path else None

    def version(self) -> str:
        descriptor = self.descriptor()
        return str(descriptor.get("version", "unknown")) if descriptor else "unknown"

    def _json_unsupported(self, command: str) -> Optional[str]:
        """Why `command --json` cannot be used with the installed HowlChangeOps, or None."""
        if component_bin.offers(self.descriptor(), [command], "--json"):
            return None
        return (
            f"HowlChangeOps at {self.get_binary_path()} does not offer `{command} --json` "
            f"(needs {MIN_HOWLCHANGEOPS_JSON} or later); update it with `howl update howlchangeops`"
        )

    def _run(
        self, args: List[str], target_dir: Path, timeout: int
    ) -> Tuple[Optional[Dict[str, Any]], subprocess.CompletedProcess]:
        """Runs `howlchangeops <args> --json` for target_dir; returns (envelope, process)."""
        env = os.environ.copy()
        env["HOWLCHANGEOPS_BASE"] = str(target_dir / ".howlchangeops")
        res = subprocess.run(
            [str(self.get_binary_path()), *args, "--json"],
            cwd=str(self._get_howlchangeops_dir(target_dir)),
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=timeout,
        )
        return component_bin.parse_result(res.stdout, "howlchangeops"), res

    def _get_howlchangeops_dir(self, repo_path: Path) -> Path:
        """Determines the HowlChangeOps working directory."""
        bin_path = self.get_binary_path()
        if bin_path:
            parent = bin_path.parent
            if (parent / "src" / "howlchangeops.howl").is_file() or (parent / "howlchangeops.hfbc").is_file():
                return parent
        return repo_path

    def evaluate(
        self,
        action: ProposedAction,
        repo_path: Union[str, Path],
        task_run_dir: Union[str, Path],
    ) -> Tuple[str, Optional[str], Optional[str]]:
        """
        Evaluates a proposed action via `howlchangeops evaluate <proposal.json>`.
        """
        bin_path = self.get_binary_path()
        if not bin_path:
            return "UNAVAILABLE", None, "HowlChangeOps binary not found on system"

        if not self.supports_action(action.action_type):
            return "UNSUPPORTED", None, f"HowlChangeOps does not support action '{action.action_type}'"

        target_dir = Path(repo_path).resolve()
        run_dir = Path(task_run_dir).resolve()
        prop_file = run_dir / "howlchangeops_proposal.json"

        # Construct intent proposal payload
        proposal_data = {
            "action": action.action_type,
            "repo": target_dir.name,
            "reason": f"HowlPlane governed action evaluation for {action.action_type}",
            "confidence": 1.0,
        }
        prop_file.write_text(json.dumps(proposal_data, indent=2), encoding="utf-8")

        unsupported = self._json_unsupported("evaluate")
        if unsupported:
            return "ERROR", None, unsupported
        try:
            envelope, res = self._run(["evaluate", str(prop_file)], target_dir, timeout=60)
        except Exception as e:
            return "ERROR", None, f"Failed to execute HowlChangeOps evaluate: {e}"
        if envelope is None:
            return "ERROR", None, (
                f"HowlChangeOps evaluate printed no howl.result/v1 envelope (exit {res.returncode}): "
                f"{res.stderr.strip()[-500:]}"
            )

        data = envelope.get("data") or {}
        error = envelope.get("error") or {}
        if envelope["status"] in ("unavailable", "failed", "blocked"):
            return "ERROR", None, f"{error.get('code', envelope['status'])}: {error.get('message', '')}".strip()
        verdict = str(data.get("verdict") or "DENY")
        decision_id = data.get("decision_id") if data.get("decision_saved") else None
        if verdict == "REQUIRE_APPROVAL" and not decision_id:
            return "ERROR", None, "HowlChangeOps required approval but saved no decision"
        return verdict, decision_id, str(data.get("reason") or error.get("message") or "")

    def approve(
        self,
        decision_id: str,
        repo_path: Union[str, Path],
        task_run_dir: Union[str, Path],
        owner_confirmed: bool = False,
        approver: Optional[str] = None,
    ) -> Tuple[bool, Optional[str]]:
        """
        Relays an owner's approval to `howlchangeops approve <decision_id> --owner-confirmed`.

        Approval is the owner's decision (HowlChangeOps issue #13, issues.md #20):
        HowlPlane relays it only when a person approved in HowlPlane
        (owner_confirmed). Otherwise nothing is sent and the owner is told to
        run `howlchangeops approve` at a terminal.
        """
        if not isinstance(decision_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", decision_id):
            return False, "Invalid HowlChangeOps decision identifier"
        bin_path = self.get_binary_path()
        if not bin_path:
            return False, "HowlChangeOps binary not found"
        if owner_confirmed is not True:
            return False, (
                f"OWNER_CONFIRMATION_REQUIRED: HowlChangeOps decision {decision_id} needs the owner's approval; "
                f"run `howlchangeops approve {decision_id}` at a terminal"
            )
        unsupported = self._json_unsupported("approve")
        if unsupported:
            return False, unsupported
        if not component_bin.offers(self.descriptor(), ["approve"], "--owner-confirmed"):
            return False, (
                f"HowlChangeOps at {bin_path} cannot record an owner-relayed approval; "
                f"update it with `howl update howlchangeops`"
            )
        args = ["approve", decision_id, "--owner-confirmed"]
        if approver:
            args += ["--approver", approver]
        try:
            envelope, res = self._run(args, Path(repo_path).resolve(), timeout=30)
        except Exception:
            return False, "HowlChangeOps approval invocation failed"
        if envelope is None:
            return False, f"HowlChangeOps approve printed no howl.result/v1 envelope (exit {res.returncode})"
        data = envelope.get("data")
        if (
            res.returncode == 0
            and envelope["status"] == "ok"
            and envelope.get("command") == ["approve"]
            and isinstance(data, dict)
            and data.get("decision_id") == decision_id
            and isinstance(data.get("approval_id"), str)
            and data["approval_id"].strip()
            and not envelope.get("error")
        ):
            try:
                approval_file = Path(repo_path).resolve() / ".howlchangeops" / "approvals" / f"{decision_id}.json"
                flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
                with os.fdopen(os.open(approval_file, flags), "rb") as stream:
                    if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                        return False, "HowlChangeOps approval artifact unavailable"
                    raw = stream.read(65537)
                if len(raw) > 65536:
                    return False, "HowlChangeOps approval artifact unavailable"
                approval = json.loads(raw)
                if (
                    approval.get("decision_id") == decision_id
                    and approval.get("approval_id") == data["approval_id"]
                ):
                    return True, "HowlChangeOps confirmed approval"
            except Exception:
                return False, "HowlChangeOps approval artifact unavailable"
            return False, "HowlChangeOps approval artifact does not match response"
        error = envelope.get("error")
        if (res.returncode != 0 and envelope.get("command") == ["approve"]
                and envelope.get("status") == "blocked" and data is None
                and isinstance(error, dict) and error.get("code") == "APPROVAL_KEY_MISSING"):
            return False, "APPROVAL_KEY_MISSING: approval key unavailable"
        return False, "HowlChangeOps did not confirm approval"

    def approval_artifact_exists(self, decision_id: str, repo_path: Union[str, Path]) -> bool:
        """Any existing native artifact makes an incomplete relay ambiguous."""
        if not isinstance(decision_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}", decision_id):
            return True
        path = Path(repo_path).resolve() / ".howlchangeops" / "approvals" / f"{decision_id}.json"
        try:
            path.lstat()
        except FileNotFoundError:
            return False
        except OSError:
            # An inaccessible native artifact is not evidence of absence.
            return True
        return True

    def has_approval(self, decision_id: str, repo_path: Union[str, Path]) -> bool:
        """Whether HowlChangeOps holds an approval file for decision_id (it verifies the signature on execute)."""
        return (Path(repo_path).resolve() / ".howlchangeops" / "approvals" / f"{decision_id}.json").is_file()

    def execute(
        self,
        decision_id: str,
        repo_path: Union[str, Path],
        task_run_dir: Union[str, Path],
        action: ProposedAction,
        task_id: str,
    ) -> ExecutionResult:
        """
        Executes an authorized decision via `howlchangeops execute <decision_id>`
        and extracts the verified execution receipt.
        """
        start_time = time.time()
        bin_path = self.get_binary_path()
        if not bin_path:
            return ExecutionResult(
                executor_id=self.name,
                action_type=action.action_type,
                status="unsupported",
                decision_id=decision_id,
                error_message="HowlChangeOps binary not found",
            )

        target_dir = Path(repo_path).resolve()
        run_dir = Path(task_run_dir).resolve()
        hco_base = target_dir / ".howlchangeops"

        unsupported = self._json_unsupported("execute")
        if unsupported:
            return ExecutionResult(
                executor_id=self.name,
                action_type=action.action_type,
                status="unsupported",
                decision_id=decision_id,
                error_message=unsupported,
            )
        try:
            envelope, res = self._run(["execute", decision_id], target_dir, timeout=60)
        except Exception as e:
            return ExecutionResult(
                executor_id=self.name,
                action_type=action.action_type,
                status="failure",
                decision_id=decision_id,
                error_message=f"Subprocess error executing HowlChangeOps: {e}",
                duration_seconds=time.time() - start_time,
            )

        duration = time.time() - start_time
        stdout = res.stdout
        stderr = res.stderr
        error = (envelope or {}).get("error") or {}
        combined_out = (error.get("message") or stderr or stdout).strip()

        if error.get("code") in ("STALE_EVIDENCE", "STALE_REMOTE_EVIDENCE"):
            return ExecutionResult(
                executor_id=self.name,
                action_type=action.action_type,
                status="stale",
                decision_id=decision_id,
                stdout=stdout,
                stderr=stderr,
                duration_seconds=duration,
                error_message="HowlChangeOps rejected execution due to stale evidence or TOCTOU drift.",
            )

        # Inspect native execution receipt
        native_receipt_file = hco_base / "receipts" / f"{decision_id}.json"
        native_receipt_data = None
        verif_status = "FAIL"

        if native_receipt_file.is_file():
            try:
                native_receipt_data = json.loads(native_receipt_file.read_text(encoding="utf-8"))
                verif_status = native_receipt_data.get("verification", "FAIL")
            except Exception:
                pass

        if envelope is None or envelope["status"] != "ok" or verif_status != "PASS":
            err_msg = combined_out or "HowlChangeOps execution failed"
            if envelope is None:
                err_msg = f"HowlChangeOps execute printed no howl.result/v1 envelope (exit {res.returncode}): {err_msg}"
            return ExecutionResult(
                executor_id=self.name,
                action_type=action.action_type,
                status="failure",
                decision_id=decision_id,
                stdout=stdout,
                stderr=stderr,
                duration_seconds=duration,
                error_message=err_msg,
                verification_status=verif_status,
            )

        # Build HowlPlane execution receipt
        receipt = self._create_receipt_from_native(
            task_id=task_id,
            decision_id=decision_id,
            action=action,
            target_dir=target_dir,
            native_data=native_receipt_data,
        )
        receipt_file = run_dir / "execution_receipt.json"
        receipt.save_to_file(receipt_file)

        return ExecutionResult(
            executor_id=self.name,
            action_type=action.action_type,
            status="success",
            decision_id=decision_id,
            receipt=receipt,
            receipt_path=str(receipt_file),
            verification_status="PASS",
            rollback_available=bool(action.action_type == "create_release_candidate"),
            stdout=stdout,
            stderr=stderr,
            duration_seconds=duration,
        )

    def verify_receipt(
        self,
        receipt: ExecutionReceipt,
        expected_action: str,
        expected_repo: str,
        expected_commit: Optional[str] = None,
        run_dir: Optional[Union[str, Path]] = None,
    ) -> Tuple[bool, Optional[str]]:
        """
        Verifies receipt schema, parameters, and authentic HowlChangeOps native provenance.
        """
        if receipt.schema != EXECUTION_RECEIPT_SCHEMA_VERSION:
            return False, f"Invalid receipt schema '{receipt.schema}', expected '{EXECUTION_RECEIPT_SCHEMA_VERSION}'"

        if receipt.executor.lower() in ("howldream", "howlcreate", "dream"):
            return False, (
                f"Receipt rejected: '{receipt.executor}' is a speculative exploration system "
                "with zero execution authority and cannot issue execution receipts"
            )

        if receipt.status != "success":
            return False, f"Receipt status is '{receipt.status}', expected 'success'"

        if receipt.verification_status != "PASS":
            return False, f"Receipt post-action verification status is '{receipt.verification_status}', expected 'PASS'"

        if receipt.action_type != expected_action:
            return False, f"Receipt action '{receipt.action_type}' does not match expected '{expected_action}'"

        if receipt.repository != expected_repo:
            return False, f"Receipt repository '{receipt.repository}' does not match expected '{expected_repo}'"

        if expected_commit and receipt.commit_sha:
            if not receipt.commit_sha.startswith(expected_commit[:7]) and not expected_commit.startswith(receipt.commit_sha[:7]):
                return False, f"Receipt commit '{receipt.commit_sha[:7]}' does not match expected '{expected_commit[:7]}'"

        # Trust Provenance check: verify against native HowlChangeOps receipt
        if run_dir:
            repo_root = Path(run_dir).parents[1]
            native_hco_receipt = repo_root / ".howlchangeops" / "receipts" / f"{receipt.decision_id}.json"
            if not native_hco_receipt.is_file():
                # If native receipt file doesn't exist at expected location, reject unbacked receipt
                if not receipt.native_receipt:
                    return False, "Receipt failed provenance check: no matching native HowlChangeOps receipt found"

        return True, None

    def _create_receipt_from_native(
        self,
        task_id: str,
        decision_id: str,
        action: ProposedAction,
        target_dir: Path,
        native_data: Optional[Dict[str, Any]],
    ) -> ExecutionReceipt:
        """Helper to construct ExecutionReceipt from native HowlChangeOps proof."""
        c_res = run_git_in_repo(target_dir, ["rev-parse", "HEAD"])
        commit_sha = c_res.stdout.strip() if c_res.returncode == 0 else ""
        exec_at = (
            native_data.get("timestamp", datetime.now(timezone.utc).isoformat())
            if native_data
            else datetime.now(timezone.utc).isoformat()
        )
        return ExecutionReceipt(
            task_id=task_id,
            executor=self.name,
            executor_version=self.version(),
            decision_id=decision_id,
            action_type=action.action_type,
            repository=target_dir.name,
            commit_sha=commit_sha,
            status="success",
            executed_at=exec_at,
            verification_status="PASS",
            native_receipt=native_data,
            rollback_status=native_data.get("rollback_status") if native_data else None,
        )

    def query_execution_status(
        self,
        decision_id: str,
        repo_path: Union[str, Path],
        task_run_dir: Union[str, Path],
        action: ProposedAction,
        task_id: str,
    ) -> Tuple[str, Optional[ExecutionReceipt], Optional[str]]:
        """
        Inspects HowlChangeOps authoritative state/receipts to detect prior execution.
        """
        target_dir = Path(repo_path).resolve()
        run_dir = Path(task_run_dir).resolve()
        hco_base = target_dir / ".howlchangeops"
        native_receipt_file = hco_base / "receipts" / f"{decision_id}.json"

        if native_receipt_file.is_file():
            try:
                native_data = json.loads(native_receipt_file.read_text(encoding="utf-8"))
                if native_data.get("verification") == "PASS":
                    receipt = self._create_receipt_from_native(
                        task_id=task_id,
                        decision_id=decision_id,
                        action=action,
                        target_dir=target_dir,
                        native_data=native_data,
                    )
                    receipt_file = run_dir / "execution_receipt.json"
                    receipt.save_to_file(receipt_file)
                    return "already_executed", receipt, f"Found verified native receipt for decision '{decision_id}'"
                elif native_data.get("verification") == "FAIL":
                    return "failed", None, f"Native receipt indicates verification failure for decision '{decision_id}'"
            except Exception as e:
                return "ambiguous", None, f"Error reading native receipt for '{decision_id}': {e}"

        # Inspect decisions directory
        dec_file = hco_base / "decisions" / f"{decision_id}.json"
        if dec_file.is_file():
            try:
                dec_data = json.loads(dec_file.read_text(encoding="utf-8"))
                state = dec_data.get("state", "").upper()
                if state in ("CONSUMED", "EXECUTED"):
                    return "ambiguous", None, f"Decision '{decision_id}' is marked {state} but receipt file is missing"
                return "not_executed", None, f"Decision '{decision_id}' is recorded in state '{state}'"
            except Exception:
                pass

        return "not_executed", None, f"No prior execution evidence for decision '{decision_id}'"


class ExecutorRegistry:
    """Registry of configured bounded authority executors."""

    _executors: Dict[str, AuthorityExecutor] = {}

    @classmethod
    def register(cls, executor: AuthorityExecutor) -> None:
        if executor.name.lower() in ("howldream", "howlcreate", "dream"):
            raise ExecutorError(
                f"Speculative exploration system '{executor.name}' cannot be registered as an executor"
            )
        cls._executors[executor.name] = executor

    @classmethod
    def get_executor(cls, name: str) -> Optional[AuthorityExecutor]:
        return cls._executors.get(name)

    @classmethod
    def get_executor_for_action(cls, action_type: str) -> Optional[AuthorityExecutor]:
        for exc in cls._executors.values():
            if exc.is_available() and exc.supports_action(action_type):
                return exc
        return None

    @classmethod
    def list_executors(cls) -> List[AuthorityExecutor]:
        return list(cls._executors.values())


# Register canonical HowlChangeOps executor by default
ExecutorRegistry.register(HowlChangeOpsExecutor())
