# Cross-stack reuse ledger

The Resonance workspace was inspected read-only before the repository was
created. The integration code adapts small contract patterns and keeps adjacent
services external; it does not vendor their applications.

| Source and inspected revision | Adopted pattern | Boundary |
|---|---|---|
| `typed-world-platform` at `6e25c9518dc5` | Resource/interface operations, safety class, policy action, deterministic interface hash | Refinery uses its own `physical_asset` class until TypedWorld gains a canonical physical-resource taxonomy. |
| `horizon-sensor-package` at `91773488846a` | `hsp.v1` telemetry envelope and `hsp.observer_handoff.v1` transition | HSP remains the ingestion owner. |
| `Orion-platform` at `28b7cef61470` | `Observation.v1`, confidence, provenance, observer subject taxonomy | Horizon remains the normalization and inference owner. |
| `fieldmind` at `14258db63ccb` | Frozen Pydantic records, deterministic JSON hashes/event IDs, dense-payload rejection, `Nats-Msg-Id` deduplication design | ROS, rover, and live NATS runtime code are not imported. |
| `distributed-knowledge-mesh` at `cc107f4ff077` | Lowercase `dkm.observation.*` event hierarchy | Model-specific topology-update code is not reused. |
| `model-interface-gateway` at `ce06de0a3338` | Idempotency keys, deadlines, capability invocation, acknowledgements | No MIG invocation exists in this initial slice. |
| `structural-observability-algorithms` at `698c8f8632f4` | Future `MeshRecord` input and canonical output adapter concept | Remains an external, pinned analytical consumer. |
| `reliability-instrumentation` at `c6365e55b3ab` | Certification, evidence, and abstention ownership | Remains external; this simulator makes no certification claim. |

## Intentional non-reuse

- `rover` is an older duplicate of the FieldMind schema/NATS surface.
- The DKM Python publisher broadly handles stream-creation errors and lacks the
  message-ID deduplication pattern required here.
- DKM `topology_update` fields are model-training specific rather than refinery
  observations.
- DKM `MeshFrameV1` is deferred because the JSON Schema uses `timestamp_ms`
  while the protobuf uses `event_time_ms`; a wire authority must be selected.
- TypedWorld's current resource-class and protocol enums are IT-centric, so
  process equipment is not coerced into `application`, `data`, or
  `control-plane`.
- Vehicle commands, HSP action requests, MIG execution, and live UAV or
  industrial control are outside the MVP.

## Provenance and licensing

Most inspected internal repositories do not expose a clear root source license;
some are explicitly private. This repository therefore records paths and
revisions, adapts only bounded internal patterns, and does not declare a public
license. Public redistribution or extraction requires an explicit licensing
decision and a fresh dependency/provenance audit.
