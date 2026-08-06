# Refinery Simulation Agent Guide

This repository is a simplified industrial simulation and evidence-generation
surface. It is not a process-design package, safety system, or live equipment
controller.

## Invariants

- Keep simulator ground truth separate from observed, noisy, or derived state.
- Treat HSP ingestion, Horizon observations, DKM projection, TypedWorld policy,
  and MIG execution as distinct contracts and ownership boundaries.
- The default integration path is observation and proposal only. The one
  permitted executor is explicitly bounded to the local P-101/P-102 simulator,
  an evidence-linked atomic operation, and a simulated authority decision. Do
  not add live equipment, network command transport, UAV, or autonomous control
  without explicit authorization and a separate safety review.
- Dense imagery, point clouds, and Parquet datasets remain artifacts referenced
  by compact event metadata; never place them directly on NATS subjects.
- Preserve deterministic scenario replay, identifiers, hashes, and JSON Schema
  generation.
- Do not vendor adjacent private repositories. Use pinned adapters and record
  source path, revision, and contract version when reuse is required.

## Validation

Run `make validate` after code or contract changes. For narrow changes, run the
focused test first, followed by the full validation before handoff.

Generated schemas under `schemas/` are checked in and must match the Pydantic
models. Refresh them with `make contracts`.
