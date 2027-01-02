"""Governance command handlers (approve, reject, resume, cancel, unlock).

Moved out of ``cli.py`` (backlog #78). ``cli.py`` re-exports every name and these
handlers look shared helpers up on the ``cli`` module at call time, so existing
imports and test monkeypatches of ``cli.<name>`` keep working unchanged.
"""

import argparse


def _cli():
    from howlplane.control_plane import cli
    return cli


def _owner_decision_spec(args: argparse.Namespace, decision: str, flag: str):
    """(decide, error class, titles) for the ``--work-item`` or ``--proposal`` decision."""
    reason = getattr(args, "reason", None)
    if flag == "work-item":
        from howlplane.control_plane.factory.work_item_decision import WorkItemDecisionError, decide_work_item
        try:
            target = str(_cli()._resolve_repo(args))
        except Exception:
            target = None
        return (lambda ledger: decide_work_item(args.state_dir, args.work_item, decision, target_dir=target,
                                                reason=reason, ledger=ledger),
                WorkItemDecisionError,
                ("WORK ITEM REQUEUED", "WORK ITEM REJECTED",
                 "HowlPlane will pick it up again. Governed checks and authority limits still apply."))
    from howlplane.control_plane.factory.proposal_decision import ProposalDecisionError, decide_proposal
    return (lambda ledger: decide_proposal(args.state_dir, args.proposal, decision, reason=reason, ledger=ledger),
            ProposalDecisionError,
            ("PROPOSAL ACCEPTED", "PROPOSAL REJECTED",
             "Recorded as accepted. No repository was created; a later governed bootstrap step acts on it."))


def _run_owner_decision(args: argparse.Namespace, decision: str, flag: str) -> int:
    """Shared body of the ``--work-item`` and ``--proposal`` decisions (one authority path)."""
    from howlplane.control_plane.presentation.errors import OperatorError, OperatorFailure
    from howlplane.control_plane.factory.owner_decision import require_state_dir
    if not getattr(args, "state_dir", None):
        # The current repository normally determines the campaign; --state-dir stays an override.
        from howlplane.control_plane.factory.decision_resolver import discover_campaign
        campaign = discover_campaign(args)
        if campaign is not None:
            args.state_dir = str(campaign.state_dir)
    require_state_dir(args, f"--{flag}", flag.replace("-", " "))
    ledger_file = _cli()._resolve_ledger_file(args)
    ledger = _cli().EvidenceLedger(ledger_file) if ledger_file else None
    decide, error_cls, (approved_title, rejected_title, approved_note) = _owner_decision_spec(args, decision, flag)
    try:
        result = decide(ledger)
    except error_cls as exc:
        raise OperatorFailure(OperatorError(exc.code, str(exc), exc.why, exc.next_action, exc.command))
    if getattr(args, "json", False):
        import json
        print(json.dumps(result, indent=2))
        return 0
    item_id = result.get("work_item_id") or result["proposal_id"]
    print(f"{approved_title if decision == 'approved' else rejected_title}: "
          f"{item_id} ({result['from_state']} -> {result['state']})")
    if decision == "approved":
        print(approved_note)
    if result.get("reason"):
        print(f"Reason: {result['reason']}")
    return 0


def _handle_work_item_decision(args: argparse.Namespace, decision: str) -> int:
    return _run_owner_decision(args, decision, "work-item")


def _handle_proposal_decision(args: argparse.Namespace, decision: str) -> int:
    return _run_owner_decision(args, decision, "proposal")


_NOT_DETERMINED = {"files_added": [], "files_modified": [], "files_deleted": [], "determined": False}


def _leftover_report(target_repo: str, task_id: str):
    """(leftover_changes document, text lines) for the changes a rejected task left.

    Reads the task's baseline.json through capture_delta. Reports only: the
    printed commands are never run. A missing, unreadable or corrupt baseline,
    or a failing ``git status``, gives ``determined: false`` and never "none".
    An unexpected failure (for example an unreadable run directory) propagates
    to the caller's guard.
    """
    import json
    import shlex
    from pathlib import Path
    from howlplane.control_plane.git_baseline import GitBaseline, _iter_porcelain_records, _run_git_cmd, capture_delta

    root = Path(target_repo).resolve()
    baseline_file = _cli().HumanLifecycleManager.get_run_dir(root, task_id) / "baseline.json"
    undetermined = (dict(_NOT_DETERMINED), ["The changes this task left in the working tree could not be determined."])
    if not baseline_file.exists():
        return undetermined
    try:
        # Bytes that are not UTF-8 are a corrupt baseline like bad JSON
        # (UnicodeDecodeError is a ValueError), not a failed listing.
        baseline = GitBaseline.from_dict(json.loads(baseline_file.read_text(encoding="utf-8")))
    except (ValueError, TypeError, AttributeError):
        return undetermined
    status = _run_git_cmd(root, ["status", "--porcelain=v1", "-z"])
    if status.returncode != 0:
        return undetermined
    delta = capture_delta(root, baseline)
    untracked = {path for code, path, _ in _iter_porcelain_records(status.stdout or "") if code.startswith("??")}
    public = {"files_added": list(delta.files_added), "files_modified": list(delta.files_modified),
              "files_deleted": list(delta.files_deleted), "determined": True}
    staged_added = [p for p in delta.files_added if p not in untracked]
    new_untracked = [p for p in delta.files_added if p in untracked]
    listing = ([("added", p) for p in staged_added] + [("untracked", p) for p in new_untracked]
               + [("modified", p) for p in delta.files_modified] + [("deleted", p) for p in delta.files_deleted])
    if not listing:
        return public, ["No changes left in the working tree."]
    git = f"git -C {shlex.quote(str(root))} --literal-pathspecs"
    lines = ["", "Changes left in the working tree (not discarded):"]
    lines += [f"  {kind + ':':<11}{shlex.quote(path)}" for kind, path in listing]
    lines.append("To discard exactly these changes (printed, not run):")
    tracked = list(delta.files_modified) + list(delta.files_deleted) + staged_added
    if tracked:
        lines.append(f"  {git} restore --staged --worktree -- {' '.join(shlex.quote(p) for p in tracked)}")
    if new_untracked:
        flag = "-fd" if any(p.endswith("/") for p in new_untracked) else "-f"
        lines.append(f"  {git} clean {flag} -- {' '.join(shlex.quote(p) for p in new_untracked)}")
    return public, lines


def _report_already_closed(exc, as_json: bool) -> None:
    record = exc.existing
    if as_json:
        import json
        recorded = record.to_dict() if record else {}
        print(json.dumps({**recorded, "task_id": exc.task_id, "state": exc.state, "already_closed": True}, indent=2))
        return

    print("=" * 60)
    print(f"HOWLPLANE — TASK ALREADY CLOSED: {exc.task_id}")
    print("=" * 60)
    print(f"State:              {exc.state.upper()}")
    if record:
        print(f"Recorded decision:  {record.decision.upper()}")
        print(f"Timestamp:          {record.timestamp}")
    else:
        print("Recorded decision:  none recorded")
    print("Nothing was changed.")
    print("=" * 60)


def _handle_decision(args: argparse.Namespace, decision: str) -> int:
    import json
    from howlplane.control_plane.human_boundary import ReconciliationRequiredError, TaskAlreadyClosedError
    from howlplane.control_plane.presentation.errors import OperatorError, OperatorFailure
    targets = [getattr(args, name, None) for name in ("task_id", "work_item", "proposal")]
    if sum(1 for target in targets if target) != 1:
        raise OperatorFailure(OperatorError(
            "DECISION_TARGET_REQUIRED", "Say what to decide on: howlplane approve ID.",
            "A decision applies to one task, one parked work item, or one repository proposal, named by its id.",
            "See what is waiting and copy the exact command.", "howlplane status"))
    if getattr(args, "task_id", None):
        from howlplane.control_plane.factory import decision_resolver
        target = decision_resolver.resolve_decision_target(args)
        if target is not None:
            decision_resolver.apply_target(args, target)
    if getattr(args, "work_item", None):
        return _cli()._handle_work_item_decision(args, decision)
    if getattr(args, "proposal", None):
        return _cli()._handle_proposal_decision(args, decision)
    target_repo = str(_cli()._resolve_repo(args))
    ledger_file = _cli()._resolve_ledger_file(args)
    ledger = _cli().EvidenceLedger(ledger_file) if ledger_file else None
    kwargs = {}
    if decision == "approved":
        import getpass
        import sys
        # A terminal alone provides no confirmation. The explicit flag is a
        # cooperative attestation, as is an affirmative interactive response.
        confirmed = getattr(args, "owner_confirmed", False) is True
        if not confirmed and sys.stdin.isatty():
            try:
                print(f"Confirm approval of task {args.task_id} (type yes): ", end="", file=sys.stderr, flush=True)
                confirmed = input("").strip() == "yes"
            except EOFError:
                confirmed = False
            if not confirmed:
                if getattr(args, "json", False):
                    print(json.dumps({"task_id": args.task_id, "decision": "pending",
                                      "relay_status": "unconfirmed",
                                      "authorization_guarantee": "cooperative_confirmation_only"}))
                else:
                    print("Approval confirmation declined.")
                return 1
        kwargs = {
            "owner_confirmed": confirmed,
            "approver": getpass.getuser(),
        }
        fn = _cli().HumanLifecycleManager.approve
    else:
        fn = _cli().HumanLifecycleManager.reject
    try:
        record = fn(
            target_repo=target_repo,
            task_id=args.task_id,
            reason=getattr(args, "reason", None),
            operator_source="cli",
            ledger=ledger,
            **kwargs,
        )
    except ReconciliationRequiredError as exc:
        if getattr(args, "json", False):
            print(json.dumps({"task_id": args.task_id, "decision": "pending",
                              "reconciliation_required": True, "error": str(exc)}))
        else:
            print(str(exc))
        return 1
    except TaskAlreadyClosedError as exc:
        _report_already_closed(exc, getattr(args, "json", False))
        return 0
    if decision == "approved" and not _cli().HumanLifecycleManager.approval_effective(record):
        if getattr(args, "json", False):
            print(record.to_json())
        else:
            print(f"APPROVAL INCOMPLETE: {record.relay_status}. {record.relay_error or ''}")
            print("Review the relay outcome and explicitly retry approval.")
        return 1
    leftover = None
    if decision == "rejected":
        # Only after the rejection is recorded; nothing in here may change the outcome.
        try:
            leftover = _leftover_report(target_repo, args.task_id)
        except Exception:
            leftover = None
    if getattr(args, "json", False):
        if decision == "rejected":
            public = leftover[0] if leftover else dict(_NOT_DETERMINED)
            print(json.dumps({**record.to_dict(), "leftover_changes": public}, indent=2))
        else:
            print(record.to_json())
    else:
        title = "TASK AUTHORIZED" if decision == "approved" else "TASK REJECTED"
        print("=" * 60)
        print(f"HOWLPLANE — {title}: {record.task_id}")
        print("=" * 60)
        print(f"Task:               {record.task_id}")
        print(f"Decision:           {decision.upper()}")
        print(f"Timestamp:          {record.timestamp}")
        if record.reason:
            print(f"Reason:             {record.reason}")
        if decision == "approved":
            print(f"Authorization:      {record.authorization_guarantee or 'legacy confirmation'}")
            print(f"Relay:              {record.relay_status}")
            print("")
            print("Next Action:")
            print(f"  howlplane resume {record.task_id}")
        else:
            print("Terminal state:     FAILED (Rejected)")
        print("=" * 60)
        if decision == "rejected":
            print("\n".join(leftover[1]) if leftover else "The leftover changes could not be listed.")
    return 0


def cmd_approve(args: argparse.Namespace) -> int:
    return _cli()._handle_decision(args, "approved")


def cmd_reject(args: argparse.Namespace) -> int:
    return _cli()._handle_decision(args, "rejected")


def _resume_document(res) -> dict:
    """The result exactly as before, plus the howlplane.work_result/v1 document.

    `resume --json` has always printed the internal result, whose own `schema`
    is howlplane.orchestrator/v1. Overwriting that would silently break a
    strict reader, so the contract `work --json` prints sits under one new key,
    `work_result`, and nothing existing changes.
    """
    from pathlib import Path
    from howlplane.control_plane.presentation.work_result import run_records, work_result_document

    routing = getattr(res, "routing_decision", None)
    roles = list(getattr(routing, "recommended_reviewers", None) or [])
    if not roles:
        roles = sorted({r for c in (res.review_cycles or []) for r in c.reviewer_results})
    document = res.to_dict()
    # Reviews, verification and timing come from what the run directory recorded.
    run_dir = Path(res.run_dir) if getattr(res, "run_dir", None) else None
    document["work_result"] = work_result_document(res, roles, run_records(run_dir))
    return document


def cmd_resume(args: argparse.Namespace) -> int:
    target_repo = str(_cli()._resolve_repo(args))
    ledger_file = _cli()._resolve_ledger_file(args)
    ledger = _cli().EvidenceLedger(ledger_file) if ledger_file else None
    res = _cli().HumanLifecycleManager.resume(
        target_repo=target_repo,
        task_id=args.task_id,
        ledger=ledger,
    )
    if getattr(args, "json", False):
        import json
        print(json.dumps(_resume_document(res), indent=2))
    else:
        print(f"Task '{res.task_id}' RESUMED. Final state: {res.final_state.upper()} (Exit {res.exit_code}).")
    return res.exit_code


def cmd_cancel(args: argparse.Namespace) -> int:
    target_repo = str(_cli()._resolve_repo(args))
    ledger_file = _cli()._resolve_ledger_file(args)
    ledger = _cli().EvidenceLedger(ledger_file) if ledger_file else None
    res = _cli().HumanLifecycleManager.cancel(
        target_repo=target_repo,
        task_id=args.task_id,
        reason=getattr(args, "reason", None),
        ledger=ledger,
    )
    if getattr(args, "json", False):
        import json
        print(json.dumps(res.to_dict(), indent=2))
    else:
        print(f"Task '{res.task_id}' CANCELLED safely. Code changes preserved in working tree.")
    return res.exit_code


def _lock_candidates(repo_dir, task_id):
    """Every lock that could be holding this task back, in reclaim order.

    `ai status` reports the repository lock, so `ai unlock` has to be able to
    act on it. Reclaiming only `.task.lock` meant the command truthfully said
    "nothing to reclaim" while `.git/howlplane.lock` kept the task unrecoverable
    (HOWLFRAM-SLOPFIX-06).
    """
    from howlplane.control_plane.locking import get_repo_lock_path, get_task_lock_path

    return [
        ("task run", get_task_lock_path(repo_dir, task_id)),
        ("repository", get_repo_lock_path(repo_dir)),
    ]


def _lock_relevance(owner: dict, task_id: str):
    """Reports whether a lock belongs to this task, and why not when it does not.

    Deliberately narrow: this is a reclaim path, not a general lock remover. A
    lock written for another task, or for an operation that is not a task's
    repository mutation, is never this command's business.
    """
    if owner.get("task_id") != task_id:
        return False, (
            f"held for task '{owner.get('task_id')}', not '{task_id}'"
        )
    if owner.get("lock_type") not in ("task_run", "repository_mutation"):
        return False, (
            f"lock type '{owner.get('lock_type')}' is not a task-owned lock"
        )
    return True, ""


def cmd_unlock(args: argparse.Namespace) -> int:
    """Reclaims the locks holding a task back, when their owners are gone.

    The one explicit, audited takeover path. `ai resume` deliberately keeps its
    fail-closed behavior, so nothing ever steals a lock implicitly; a person
    asks for this, and the reclamation is recorded (HOWLFRAM-SLOPFIX-05).
    Both the task-run lock and the repository lock are inspected, so what this
    command acts on matches what `ai status` reports (HOWLFRAM-SLOPFIX-06).
    """
    from howlplane.control_plane.locking import (
        LockError,
        classify_lock_owner,
        reclaim_lock,
    )
    from howlplane.control_plane.atomic_io import safe_load_json

    target_repo = str(_cli()._resolve_repo(args))
    ledger_file = _cli()._resolve_ledger_file(args)
    ledger = _cli().EvidenceLedger(ledger_file) if ledger_file else None
    as_json = bool(getattr(args, "json", False))

    def audit(action, result, artifact=None, metadata=None):
        if ledger is None:
            return
        ledger.append_entry(
            _cli().EvidenceEntry(
                task_id=args.task_id,
                agent_id="human_operator",
                action=action,
                command=f"ai unlock {args.task_id}",
                result=result,
                artifact=artifact,
                repository=str(target_repo),
                metadata=metadata or {},
            )
        )

    audit("unlock_requested", "REQUESTED")

    inspected = []
    reclaimed = []
    refusals = []

    for label, lock_path in _cli()._lock_candidates(target_repo, args.task_id):
        if not lock_path.exists():
            continue
        try:
            owner = safe_load_json(lock_path)
        except Exception as err:
            refusals.append(f"{label} lock at '{lock_path}' is unreadable: {err}")
            continue

        relevant, why_not = _cli()._lock_relevance(owner, args.task_id)
        state, reason = classify_lock_owner(
            owner.get("pid", -1),
            owner.get("hostname", ""),
            owner.get("process_create_time", 0.0),
        )
        inspected.append(
            {
                "scope": label,
                "path": str(lock_path),
                "owner_state": state.value,
                "reason": reason,
                "relevant": relevant,
                "pid": owner.get("pid"),
                "hostname": owner.get("hostname"),
                "operation": owner.get("operation"),
                "task_id": owner.get("task_id"),
            }
        )

        if not as_json:
            print(f"{label.capitalize()} lock: {lock_path}")
            print(
                f"  Owner: pid {owner.get('pid')} @ {owner.get('hostname')} "
                f"({owner.get('command')}) -- {state.value}"
            )
            print(f"  {reason}")

        if not relevant:
            msg = f"Refusing to reclaim {label} lock: {why_not}."
            refusals.append(msg)
            if not as_json:
                print(f"  {msg}")
            audit(
                "unlock_refused",
                "NOT_THIS_TASK",
                artifact=str(lock_path),
                metadata={"scope": label, "reason": why_not},
            )
            continue

        try:
            record = reclaim_lock(lock_path)
        except LockError as err:
            refusals.append(str(err))
            if not as_json:
                print(f"  ERROR: {err}")
            audit(
                "unlock_refused",
                state.value,
                artifact=str(lock_path),
                metadata={"scope": label, "reason": str(err)},
            )
            continue

        payload = record.to_dict()
        payload["scope"] = label
        reclaimed.append(payload)
        # Keeps the established ledger vocabulary rather than introducing a
        # second name for the same event.
        audit(
            "stale_lock_reclaimed",
            record.owner_state,
            artifact=record.lock_path,
            metadata=payload,
        )
        if not as_json:
            print(f"  Reclaimed {record.owner_state} {label} lock.")

    if as_json:
        import json
        print(
            json.dumps(
                {
                    "task_id": args.task_id,
                    "inspected": inspected,
                    "reclaimed": reclaimed,
                    "refused": refusals,
                },
                indent=2,
            )
        )

    if not inspected:
        if not as_json:
            print(f"No locks held for '{args.task_id}'. Nothing to reclaim.")
        audit("unlock_requested", "NO_OP")
        return 0

    if reclaimed:
        if not as_json:
            print(f"You can now run: howlplane resume {args.task_id}")
        return 0

    return 1 if refusals else 0
