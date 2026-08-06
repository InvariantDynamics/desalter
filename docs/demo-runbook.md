# P-101/P-102 Demo Runbook

## Purpose

The demo shows a typed, stateful physical-world loop without connecting to real
equipment:

```text
P-101 degradation
  -> noisy operational evidence
  -> independent inspection
  -> evidence-linked switchover proposal
  -> optional simulator-only authority decision
  -> atomic P-102 duty transfer
  -> independent recovery readback
  -> offline package verification
```

The default path stops before execution. The approved path requires an explicit
command-line flag and can affect only the in-process simulator.

## Prerequisites

- Python 3.11 or later;
- `uv` installed;
- no NATS, Horizon, TypedWorld, DKM, MIG, PLC, drone, or cloud service.

Install the locked development environment:

```bash
uv sync --extra dev
```

## Proposal-only run

This is the fail-safe default. It creates evidence and a governed proposal but
leaves P-101 as the duty pump.

```bash
uv run python -m refinery_sim run-pump-demo \
  --out runs/pump-proposal

uv run python -m refinery_sim verify-pump-demo \
  --run-dir runs/pump-proposal \
  --report runs/pump-proposal/verification-report.json
```

Expected terminal state: `awaiting_authority_decision`.

## Explicitly approved simulator run

The approval flag creates a simulated shift-supervisor decision. It does not
contact an identity provider, policy service, gateway, or physical controller.

```bash
uv run python -m refinery_sim run-pump-demo \
  --out runs/pump-approved \
  --approve-simulated-switchover

uv run python -m refinery_sim verify-pump-demo \
  --run-dir runs/pump-approved \
  --report runs/pump-approved/verification-report.json
```

Expected terminal state: `recovery_observed`, with P-102 as the sole duty pump.
The result does not claim that P-101 was repaired.

For the approved run and verification in one command:

```bash
make demo
```

## Artifact map

| Artifact | Evidence role |
|---|---|
| `summary.json` | Terminal state, counts, artifact hashes, and explicit safety claims. |
| `observations.jsonl` | Noisy observed and derived operational evidence; no hidden wear truth. |
| `typed-asset-catalog.json` | P-101, P-102, and train interfaces with one atomic guarded transfer. |
| `inspection-proposal.json` | Evidence-seeking observation request. |
| `switchover-proposal.json` | Evidence-linked, approval-required P-102 transfer proposal. |
| `authority-decision.json` | Present only in the explicitly approved path. |
| `execution-receipt.json` | Simulator transition receipt linked to later readback. |
| `evaluation/scenario-config.json` | Exact deterministic configuration, including evaluation-only parameters. |
| `evaluation/ground_truth.parquet` | Hidden simulator truth reserved for evaluation. |
| `verification-report.json` | Optional offline consistency report. |

## What verification proves

The verifier checks artifact SHA-256 values, typed contracts, evidence links,
authority and receipt lineage, the five independent readback measurements,
configured recovery thresholds, relative paths, and ground-truth separation.

It proves internal package consistency. It does not prove who produced the
package. Record the reported `summary_digest` in a trusted external system if a
tamper-evident attestation is required.

## Reruns and validation

Rerunning into the same directory replaces the known demo artifacts. A
proposal-only rerun removes stale generated authority-decision and receipt
files from a previous approved run. Runtime outputs under `runs/` and `outputs/`
are ignored by Git.

Run every repository check before a handoff:

```bash
make validate
```
