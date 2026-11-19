# Source provenance

## Imported artifact

- Source filename: `Petrochemical Refinery AI Simulation.zip`
- SHA-256: `0409a78e5bfe4104b0aea33d1380c96cb5d38b4ab8dff2b5d5a352e5b4010a5d`
- Imported on: 2026-08-05
- Canonical payload selected: nested `refinery_sim.tar.gz`

The ZIP also contained two loose project copies that omitted the simulation
subpackages and sample data. They were not imported. Generated
`refinery_sim.egg-info` metadata and local virtual environments were also
excluded. The original build plan is preserved at
`docs/provenance/original-build-plan.md`.

## Baseline verification

Before import, the tarball was extracted into an isolated work directory and
tested with CPython 3.13.14 through `uv`:

```text
74 passed in 17.47s
```

That result verifies the supplied test suite only. It does not establish process
design fidelity, production readiness, safety integrity, or equivalence to a
real refinery.

After the Phase 1 pump slice was added, `make validate` completed with 106 tests
passing, both bundled datasets validated, 14 generated contract schemas checked,
a 14-interface/55-operation full-refinery catalog exported, and the approved
simulator-only pump scenario reached an evidence-backed recovery readback.

After the read-only DCS operator slice was added, `make validate` completed with
113 tests passing, both bundled datasets validated, 23 generated contract
schemas checked, the same 14-interface/55-operation refinery catalog exported,
and an approved verified pump run projected into 17 tags, 80 coherent scans,
five alarms, historian/SOE artifacts, and the static operator console.

After the evidence-aware condition slice was added, `make validate` completed
with 118 tests passing, 32 generated contract schemas checked, the same
14-interface/55-operation refinery catalog exported, and the approved pump run
produced four deterministic cases, 320 assessments, three appropriate
abstentions, and four passing offline evaluations before rebuilding the DCS
console with the condition overlay.

## Changes after import

- Added a repository-specific safety and validation guide.
- Added deterministic refinery-owned integration contracts and JSON Schemas.
- Added HSP-to-Horizon observation adapters and compact DKM-addressed metadata.
- Added typed physical-asset catalog and proposal-only operation semantics.
- Added cross-stack provenance, architecture, roadmap, and contract tests.
- Added a deterministic, flow-conserving P-101/P-102 pump train.
- Added hidden bearing-wear, seal-damage, and cavitation truth separated from
  noisy operational and independent inspection observations.
- Added evidence-linked inspection and atomic switchover proposals, fail-closed
  local authority checks, idempotent simulator execution, and later readback.
- Added deterministic offline package verification with hash, schema, evidence,
  authority, readback, threshold, and truth-separation checks.
- Added a deterministic read-only DCS projection with typed tag/alarm contracts,
  coherent operational scans, alarm lifecycle, historian, sequence of events,
  governed-state display, and self-contained operator replay console.
- Added a deterministic evidence-aware condition fixture with one explicit
  observer frame, four replay cases, source-linked assessments, calibrated
  abstention states, offline truth scoring, and a read-only DCS overlay.
- Added reproducible `uv` and `make` validation commands.

The original simulator core, scenarios, tests, and bundled datasets were
preserved except for packaging/documentation corrections made in this new
repository.
