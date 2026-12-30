# Workspace and Patch

This document describes the isolated workspace module, the approval-gated patch
engine, and the apply/rollback semantics.

## 1. Workspace

A workspace is a **copy-on-snapshot** directory derived from an indexed
repository. It lives under `settings.workspace_root/<workspace_id>/`. The
original repository is only ever read; nothing is written back to it.

### Snapshot creation

`WorkspaceService.create(repository_id)`:

1. Resolves the repository root and lists its indexed `RepositoryFile` rows.
2. For each indexed, non-binary, non-sensitive, in-size file, copies the bytes
   into the workspace preserving the relative path.
3. Records an immutable `WorkspaceFile` snapshot row with the SHA-256 hash.
4. Enforces `workspace_max_files` and `workspace_max_total_bytes` (hard limits)
   and `workspace_max_file_bytes` (oversized files are skipped).

### Path safety (`app/workspace/paths.py`)

Every filesystem operation funnels through the same helpers:

- `normalize_relative_path` rejects empty paths, null bytes, absolute paths,
  Windows drive letters, `..` segments, and redundant separators.
- `resolve_workspace_file` resolves the candidate and proves it stays inside the
  workspace root; a symlink pointing outside fails that proof. It also enforces
  regular-file vs. not-exists according to `must_exist`.
- `is_sensitive_relative_path` reuses the repository sensitive-file policy.

### Operations

| Method | Effect |
| --- | --- |
| `create` | snapshot a repository into a new workspace |
| `get` | metadata (no absolute path exposed) |
| `list_files` | current files with live SHA-256 hashes |
| `read_file` | text content of one file |
| `delete` | archive and remove the on-disk directory |

## 2. Patch

A patch is an approval-gated, multi-file change set applied inside a workspace.

### Data model

- `patches`: id, workspace id, status, description, change count, stored diff.
- `patch_file_changes`: operation (`create`/`modify`/`delete`), path, before/after
  SHA-256 hashes, new content.
- `patch_audit_records`: one row per lifecycle transition.

### Lifecycle

```
PENDING_APPROVAL ──approve──▶ APPROVED ──apply──▶ APPLIED ──rollback──▶ ROLLED_BACK
       │                         │
       └────reject──▶ REJECTED   └────failure──▶ FAILED
```

### Creation and validation

`create` computes, per change:

- `before_hash` from the current workspace file (MODIFY/DELETE) or `null`
  (CREATE, which must not already exist).
- `after_hash` from the new content (CREATE/MODIFY) or `null` (DELETE).

It rejects empty patches, duplicate paths, sensitive paths, binary content,
oversized content, and invalid/escaping paths. It renders and stores a standard
unified diff (`difflib`), with `--- a/…` / `+++ b/…` headers and `/dev/null` for
create/delete.

`validate` re-checks the patch against the current workspace without mutating
anything: path safety, sensitive paths, and that MODIFY/DELETE files still hash
to `before_hash` and CREATE targets still do not exist.

### Application (best-effort atomic)

`apply` only runs on an `APPROVED` patch:

1. Re-validate every change; a hash mismatch raises `PatchConflictError`.
2. Back up each affected file into
   `<workspace>/.repopilot/backups/<patch_id>/<path>`.
3. Apply all changes (write/unlink/create).
4. On any mid-apply failure, restore every backup, mark the patch `FAILED`, and
   record the audit — the transaction can then commit the terminal status.

### Rollback

`rollback` only runs on an `APPLIED` patch:

1. Verify the current file still matches the post-apply state (hash equals
   `after_hash` for create/modify; file still absent for delete). A mismatch
   raises `PatchConflictError` and refuses to overwrite later modifications.
2. Restore each file from the backup (or unlink a created file).
3. Mark the patch `ROLLED_BACK` and record the audit.

Repeated apply or rollback is rejected with `PatchStateError`.

## 3. Approval is user-only

The agent proposes; the user approves. The API (`/patches/{id}/approve|apply|
rollback`) and the CLI (`repopilot patch …`) are the only approval paths. The
agent's tool policy denies `approve_patch`, `apply_patch`, and `rollback_patch`,
and `PatchService.apply` re-checks `APPROVED` regardless of the caller.

## 4. Security summary

- `..` traversal, absolute paths, Windows drive letters, and symlink escapes are
  rejected in one place.
- Sensitive and binary files are refused.
- File count, per-file size, and total workspace/patch size are bounded.
- The original repository is never written; patches and rollbacks mutate only the
  workspace copy.
- Every transition is audit-logged with from/to status.

## 5. API and CLI

```
POST /api/v1/workspaces                              create workspace
GET  /api/v1/workspaces/{id}                         metadata
GET  /api/v1/workspaces/{id}/files                   list files + hashes
GET  /api/v1/workspaces/{id}/files/content?path=…    read file

POST /api/v1/patches                                 create pending patch
GET  /api/v1/patches/{id}                            status
GET  /api/v1/patches/{id}/preview                    unified diff
POST /api/v1/patches/{id}/validate                   validate
POST /api/v1/patches/{id}/approve                    approve
POST /api/v1/patches/{id}/reject                     reject
POST /api/v1/patches/{id}/apply                      apply
POST /api/v1/patches/{id}/rollback                   roll back
```

```text
repopilot workspace create --repository-id <id>
repopilot workspace inspect --workspace-id <id>
repopilot workspace files   --workspace-id <id>
repopilot patch preview|validate|approve|apply|rollback --patch-id <id>
```

## 6. Testing and recovery

Applied patches are validated by the test-execution layer: static discovery,
container-only execution, result parsing, failure analysis, and the bounded
recovery loop. See [TEST_EXECUTION.md](TEST_EXECUTION.md) and
[RECOVERY_LOOP.md](RECOVERY_LOOP.md).
