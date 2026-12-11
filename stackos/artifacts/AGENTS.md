# Artifacts Agent Notes

Read with the [root guide](../../AGENTS.md),
[resources and artifacts](../../docs/resources-and-artifacts.md),
[security contract](../../docs/security.md), and
[local runtime ownership notes](../local_runtime/AGENTS.md).

## Responsibility & Ownership Map

`stackos/artifacts/` owns managed file storage boundaries, safe upload/download
streaming, active-content header scrubbing, JSON path selection, and secret
redaction:

- [`files.py`](files.py) owns project-namespaced generated-asset path resolution
  (`generated_output_path`, `generated_file_path`), bounded multipart upload
  streaming, SHA-256 verification, atomic persistence, and authenticated download
  resolution.
- [`download_headers.py`](download_headers.py) owns active-content media-type
  sanitization (`UNSAFE_DOWNLOAD_CONTENT_TYPES`, `sanitize_download_media_type`,
  `sanitize_download_disposition`, `safe_download_headers`), shared by both
  server downloads and `local_runtime/server_session.py`.
- [`json_path.py`](json_path.py) owns safe bounded JSONPath selection for
  `artifact.read` and `executionContext.artifact.read`.
- [`redaction.py`](redaction.py) owns secret redaction (`redact_secrets`) before
  persisting or displaying artifact/action-output metadata.

## Invariants & Non-Goals

- References never grant arbitrary filesystem access: `generated_file_path` must
  reject path traversal, symlinks/aliases escaping the managed root, private
  staging roots, and cross-project file adoption.
- Online/server-mode files must live under `projects/<project_id>/...` so every
  read and write enforces durable project isolation.
- Uploads enforce strict byte, header, part-count, JSON-depth, and content-length
  caps while streaming; clean up temporary files on failure or abort.
- Download responses must always apply `X-Content-Type-Options: nosniff`,
  `Content-Security-Policy: sandbox`, `Referrer-Policy: no-referrer`, and safe
  `Content-Disposition` / media-type headers.

## Focused Verification

- [`tests/unit/test_file_uploads.py`](../../tests/unit/test_file_uploads.py)
- [`tests/unit/test_file_downloads.py`](../../tests/unit/test_file_downloads.py)
- [`tests/unit/test_artifact_json_path.py`](../../tests/unit/test_artifact_json_path.py)
- [`tests/unit/test_artifact_redaction.py`](../../tests/unit/test_artifact_redaction.py)
- [`tests/integration/test_routes/test_private_file_upload.py`](../../tests/integration/test_routes/test_private_file_upload.py)
- [`tests/integration/test_routes/test_private_files.py`](../../tests/integration/test_routes/test_private_files.py)
