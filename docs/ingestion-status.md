# Ingestion implementation status

## Implemented scope

A synchronous clone-and-scan workflow is available through:

`reposcope.ingestion.pipeline.clone_and_scan_repository`

It:

1. Clones into a new destination inside a supplied trusted workspace.
2. Uses Git shallow depth 1 and per-command hook suppression.
3. Runs the existing scanner on the cloned repository.
4. Returns the repository path and scanned-file records.

The scanner records relative paths, absolute paths, extensions,
SHA-256 content hashes, and byte counts for supported files.

## Validation

The integration tests exercise:

- A real local clone followed by real file scanning.
- Shallow history and source/clone HEAD agreement.
- Known hashes, byte counts, sorted paths, and excluded files.
- Clone failure preventing scanning.
- Scan failure preserving the completed clone.

Run from `backend`:

```powershell
python -m pytest tests/integration/test_ingestion_pipeline.py -v
```

Record the actual result and platform after running the tests.
Do not describe unexecuted tests as passed.

## Ownership and lifecycle

- Clone failures use the clone module's cleanup handling.
- Successful clones remain on disk.
- A scan exception raises PipelineError and retains the clone.
- The caller/operator owns retention and later cleanup.
- The workspace must be service-controlled and private.
- Filesystem checks are not an atomic defense against concurrent
  directory replacement.

## End-to-end application workflow

The synchronous clone-and-scan function above is also used by the production
registration path through the PostgreSQL-backed ingestion queue. `POST /api/repos`
validates and canonicalizes the GitHub URL, creates or reuses the
repository record, and enqueues an ingestion job. The worker claims the job,
clones the repository, prepares the Python index, and atomically publishes the
snapshot, files, symbols, chunks, and edges. Search, Q&A, and PR analysis only
read published snapshots.

The queue and worker require a configured PostgreSQL database and a private
service workspace. The local synchronous workflow remains useful for isolated
tests; it is not itself a replacement for the queued application path.

Still outside this workflow are non-Python language parsing, production
deployment operations, and the historical 30-PR impact evaluation dataset.

## Milestone wording

Minimal synchronous clone-to-scan workflow and its queued application
integration are implemented. The integration tests cover the clone/scan
workflow and the staging queue/publishing boundaries; deployment-specific
verification still depends on the configured database and service runtime.
