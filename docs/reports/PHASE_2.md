# Phase 2 Report — Agent, Workspaces, and Patches

**Branch:** `feature/phase-2-tool-execution` · **Date:** 2026-12-30

## 1. Scope

This phase turns RepoPilot from a read-only coding agent into a
proposal-driven coding agent:

```
understand task → retrieve code → create isolated workspace → read files →
generate patch → preview unified diff → validate → wait for user approval →
apply patch → roll back (when safe)
```

The agent may inspect and propose. Approval, application, and rollback are
user-only operations enforced by a default-deny tool policy and a re-checked
`APPROVED` state.

## 2. Delivered modules

| Module | Contents |
| --- | --- |
| `app/workspace/` | Snapshot creation, path safety, listing, reading, lifecycle |
| `app/patch/` | Unified diff, approval workflow, apply, rollback, audit |
| `app/agent/` | Planner, state machine, runtime loop, in-process task service |
| `app/tools/workspace/` | `create_workspace`, `get_workspace`, `list_workspace_files`, `read_workspace_file` |
| `app/tools/patch/` | `create_patch`, `preview_patch`, `validate_patch`, `get_patch_status`, `approve_patch`, `reject_patch`, `apply_patch`, `rollback_patch` |
| `app/api/routes/workspace.py` | Workspace HTTP surface |
| `app/api/routes/patch.py` | Patch HTTP surface |
| `app/cli.py` | `workspace` and `patch` command groups |

## 3. Security and permission model

- **Path safety:** `..`, absolute paths, Windows drive letters, and symlink
  escapes are rejected in a single helper. Sensitive and binary files are
  refused. File count, per-file size, and total size are bounded.
- **Original repository immutability:** patches apply only inside the isolated
  workspace copy; the source repository is never written.
- **Default-deny policy:** the agent is granted `READ` tools plus the two
  non-destructive proposals (`create_workspace`, `create_patch`). `approve_patch`,
  `reject_patch`, `apply_patch`, and `rollback_patch` are denied to the agent and
  are only reachable through the user API/CLI.
- **Approval gate:** `apply` refuses a non-`APPROVED` patch, and `rollback`
  re-checks the post-apply hash before restoring, refusing to overwrite later
  modifications.
- **Atomicity:** apply backs up affected files first; a mid-apply failure
  restores them and marks the patch `FAILED`.

## 4. Patch lifecycle

```
PENDING_APPROVAL → APPROVED → APPLIED → ROLLED_BACK
                 ↘ REJECTED   ↘ FAILED
```

Every transition is audit-logged (`patch_audit_records`).

## 5. Verification

Real temporary repositories, real filesystem workspaces, and real SQLite were
used throughout; core filesystem operations were not mocked.

- **pytest:** 629 passed, 2 skipped (symlink creation unavailable on Windows)
- **coverage:** 93% (threshold 85%)
- **ruff check:** passed
- **ruff format:** passed
- **pip check:** passed
- **HTTP smoke:** passed
- **Repository API smoke:** passed

Covered scenarios include workspace isolation, original-repo immutability, path
traversal, symlink escape, sensitive/binary rejection, size limits,
CREATE/MODIFY/DELETE, multi-file patches, unified diffs, hash conflicts,
double apply/rollback, partial-apply compensation, rollback conflicts,
unapproved apply, agent inability to approve, tool-level permission denial, and
full API/CLI flows. All prior P0/P1/P2 tests remain green.

## 6. Known issues

- Agent task results are in-memory only; they do not survive a process restart.
- Workspace snapshots copy files eagerly rather than using a copy-on-write
  overlay; large repositories therefore incur a full copy per workspace.
- Unified diffs preserve the source files' line endings; on CRLF repositories
  the diff content lines carry `\r\n` while the headers use `\n`.
- Windows symlink-escape tests skip when the environment cannot create symlinks.
- No authentication: the approval workflow gates mutation but does not
  authenticate callers; the API remains loopback-only.
- No code-execution sandbox or test execution is implemented this phase.
