# Documentation

This directory describes the simulator's operating boundary, demo workflow,
cross-stack contract reuse, provenance, and planned integration stages.

## Start here

| Document | Purpose |
|---|---|
| [Demo runbook](demo-runbook.md) | Run, inspect, and verify the P-101/P-102 customer demonstration. |
| [DCS operator plane](dcs-operator-plane.md) | Tag, alarm, historian, SOE, HMI, and no-control boundaries. |
| [Condition assessment](condition-assessment.md) | Observer frame, evidence, uncertainty, abstention, fixtures, and scoring boundary. |
| [Solver modes](solver.md) | Lagged vs instant propagation, tear-stream detection, and Wegstein recycle convergence. |
| [Inside-Out plan](inside-out-solver.md) | Plan for the wide-boiling column solver that closes the assay-column, VDU-validation, and RigorousCDU limitations. |
| [Thermodynamic seam](thermo-seam.md) | Crude assay characterization, provider protocol, ideal Raoult's law model, and its limits. |
| [Architecture](architecture.md) | System, transport, control, evidence, and verification boundaries. |
| [Roadmap](roadmap.md) | Implemented phases, acceptance criteria, and future gates. |
| [Cross-stack reuse](cross-stack-reuse.md) | Commit-pinned internal patterns and intentional non-reuse. |
| [Source provenance](source-provenance.md) | Imported ZIP selection, hashes, baseline verification, and modifications. |

The root [README](../README.md) is the package entry point. `SPEC.md` preserves
the original imported simulator specification, while the documents here govern
the added physical-world demo and integration boundaries.

## Governing limitation

This repository is a simplified synthetic-data and integration-demo substrate.
It is not a rigorous process-design model, safety instrumented system, or live
industrial controller. Only the explicitly approved in-process pump transfer
can change simulator state; there is no external command transport.
