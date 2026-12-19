# Interactive refinery laboratory

Current result: live refinery intake and topology are verified in staging.
The RunPod recovery and correlated model-artifact probe also passed; see the
final recovery section. Earlier sections retain the initial inspection state.

Run from the refinery-simulation checkout:

```sh
uv run python -m desalter.lab.server --trains 64 --speed 10
```

Open http://127.0.0.1:8766/. The session starts paused. Run/Pause, single-step,
1–60 simulation seconds per tick, per-train signal inspection, search, manual
actuator values, return to automatic control, scenario severity, bounded event
history and scan export are implemented against the existing Python models.

The Cut Sheet view at http://127.0.0.1:8766/sheet is an editorial reading of the
same scan data: a live despatch headline, one lead figure with its sparkline,
a banded process envelope, per-unit meter readings, a response trend, standing
orders for disturbances, and the command journal. Both pages share the same
loopback API and per-session command token; the Cut Sheet adds no new control
surface.

The default configuration creates 64 independent replicas of the existing
14-unit refinery, for 896 unit instances, 4,800 unique measured/control tags,
and 1,152 writable simulated actuator values. These replicas provide scale;
they do not imply a higher-fidelity plant model. The maximum is 128 trains.
The explicit-Euler time step stays at one second at every display speed.

Scenarios cover baseline, charge pump trip, coil fouling, FCC valve stiction,
furnace sensor drift, feed-meter bias, supply curtailment, catalyst decay, and
utility loss. Each selection replaces lab-injected faults across all trains.
Normal operation removes injected faults without resetting accumulated state.
Fault selection and severity are experiment-control metadata, not operational
evidence. The lab does not serialize hidden wear or other fault ground truth
as sensor measurements.

Manual actuator changes suspend matching PID loops until returned to automatic
control. Bounds are taken from existing loop output limits where defined;
other bounds are explicit demonstration ranges. They are not plant safety limits.
Only actuator mappings provided by the unit models are writable.

The laboratory server binds only loopback. Host, Origin and a per-session token
protect the local command route. It does not enable CORS or expose credentials.
There is no physical equipment or remote control transport. Sensor reads are
cached per scan; viewing the page does not advance the dynamics or random state.
History is bounded to 180 first-train scans and 120 command events.

## Remote integration status, November 18, 2026

Direct authenticated Fly and RunPod inspection confirmed:

- `fly-ofs-runtime-staging`: one started machine, passing readiness.
- `fly-horizon-ops-staging`: started, passing health checks.
- `fly-orion-api-prod`: machine stopped. The checked-in OFS protected Horizon
  reader targets this application's private port 8090.
- `fly-runpod-horizon-bridge-prod`: started but unavailable. Its actual health
  response reported a full 512-item queue, stale work approximately 19 hours
  old, and approximately 497,000 rejected queue items at inspection time.
- RunPod endpoint `z1hcckcvr7cs4m` (`runpod-horizon-inference-core-prod`): management
  and runtime health APIs responded. Health reported 640 queued jobs and zero
  ready, running, initializing or idle workers. No jobs were submitted here.
- The logged-in Computer session identifies `tenant-invariant-internal` and
  staging, but the UI reported incomplete operational-source verification.

These are time-stamped observations, not permanent account or service state.
The installed RunPod CLI still calls the old management hostname. A read-only
Python request to current `https://api.runpod.io/v2/serverless` worked using the
existing operator credential without changing it. Credentials were not printed,
placed in the UI, or copied into this repository.

The lab intentionally reports zero accepted remotely and a disconnected feed.
A browser link to Computer is not ingestion, an admission is not inference,
and a started machine is not a verified end-to-end connection.

## Activation work remaining

1. Restore the appropriate Orion read/ingest service and verify its deployed
   image, routes, tenant binding and storage before enrolling a producer.
2. Diagnose why the existing RunPod endpoint has queued work but no workers.
   Repair the worker or bridge only after an explicit production-change approval;
   preserve evidence of queued work and do not silently purge jobs.
3. Enroll an isolated refinery simulator HSP producer in the internal staging
   tenant. Keep its token server-side. The existing Orion route is
   `POST /hsp/v1/sensors/{id}/ingest`; it expects `hsp.v1` envelopes and
   returns an `IngestAck` with accepted, sensor ID and exact sequence.
4. Introduce a bounded, configurable producer cadence with persisted sequence,
   exact-byte retries, batch-size limits and backpressure. Keep synthetic source,
   run ID, train, measurement time, units and scenario provenance explicit.
5. Verify source readback in the actual logged-in Computer/Horizon session,
   then verify the Fly-to-RunPod derived result and provenance separately.
   Show generated, accepted, projected and inferred counters separately.
6. Publish the laboratory/launcher only after local review and explicit approval.

This change does not alter Fly, RunPod, Cloudflare, credentials, deployments,
remote queues, or the existing pinned connected-UI package.

Validation: `uv run --extra dev pytest -q tests/test_refinery_lab.py` and
`make validate`. Browser acceptance includes running and pausing dynamics,
searching a real actuator, applying a bounded manual value, restoring automatic
control, applying a process fault and inspecting the event journal.

## Prepared HSP sender

The optional sender is implemented but has not been activated against cloud
services. It uses the existing refinery HSP envelope builder and the exact
Orion sensor-ingest route/header. Supply an already enrolled sensor identity
and token through `REFINERY_HSP_SENSOR_ID` and `REFINERY_HSP_SENSOR_TOKEN`, then
start the server with `--feed`. Never put the token into a command line or UI.

The sender permits only the known Orion HTTPS origin, refuses redirects,
checks exact intake receipt identity/sequence, and sends at most 100 values
per two-second tick while the simulator is running. Rotate through the scan
in bounded batches. Sequence, intake counts, cursor and exact pending bytes
are atomically persisted under `outputs/lab/hsp-feed-state.json`, with no
credential saved there. An uncertain intake retries the identical bytes, up
to three attempts, then halts for operator review. A new process with the same
sensor resumes the stored sequence. Only one lab process may own a given
sensor/state file. Lab scan export is independent of intake.

Receipts count accepted values, not unique tags, projected observations or
completed inference. The current sender is an initial low-rate integration
surface; higher throughput requires measured receiver capacity, backpressure,
and an explicitly chosen campaign budget. It deliberately does not fan out
4,800 individual GPU jobs per scan.

## Live connection activated — November 18, 2026

With explicit user approval, the existing Orion machine was started and its
readiness verified. A previously absent HSP bootstrap credential was configured
as a strong Fly secret. Existing product-session, signed-read and tenant
boundaries were retained. Two internal staging HSP producers were enrolled:
one for telemetry and one for the synthetic declared topology.

The Orion app has no resolving public hostname. The local producer therefore
uses `flyctl proxy 18090:8090 -a fly-orion-api-prod`, with the sender explicitly
allowing that exact loopback target. This is an authenticated Fly private tunnel,
not a newly exposed public ingest service. The optional environment variable
`REFINERY_HSP_ORIGIN=http://127.0.0.1:18090` selects that route. All other arbitrary
origins remain rejected.

Telemetry intake was verified using matching HSP receipts and the protected
sensor-catalog readback. All 64 topology envelopes were accepted. The topology
contains 1,024 entities (896 model units and 128 feed sources) and 1,344 declared
process-stream edges. The real logged-in Computer/Horizon Assets view was
verified displaying all 1,024 refinery entities with HSP provenance. These are
synthetic model entities and measurements, not observations of a physical plant.
The full graph read returned 1,344 edges. The map displays a focused subset;
the Assets catalog exposes the complete imported entity set.

The sender defaults to 100 values per two-second batch. `--feed-interval` accepts
0.1–60 seconds for explicit throughput configuration. Receiver/model capacity
still governs actual sustained rate; do not treat a configured rate as measured
throughput. Pausing the lab pauses new batch generation/delivery, apart from an
already in-flight request.

RunPod account inspection reported a negative balance of approximately $0.06,
zero allocated workers and 640 queued jobs. A user credit top-up is required
before GPU recovery can be verified. No billing settings, payments, worker
configuration, or queued jobs were changed. The saturated existing bridge was
not restarted merely to erase its queue/health evidence. The shell's separate
OFS operational-source verification banner also remains unresolved; Horizon's
refinery sensor/entity/edge readback was independently verified.

The live sender and tunnel are session processes on this workstation. Their
operator credential files are mode 0600 under the task's `work/` directory and
are not checked into Git or exposed to the browser. The server launcher reads
those files into the process environment without putting tokens in its command
line. These local session files are not a hosted deployment or managed daemon.

## RunPod credit recovery — November 18, 2026

The user added $100. A fresh account read reported $99.9412557622 and two
running workers. The old RunPod backlog drained without job deletion. The
background `fly-dkm-edge-agent-prod` source was verified publishing one scanline
per second. Its existing active machine `2872e41b097d38` was updated to
`PUBLISH_INTERVAL_SECONDS=10.0`; the owning source configuration was changed in
`aws-infra/runtime/fly/dkm-edge-agent/fly.prod.toml` and validated. This reduces
background inference demand without reducing the refinery HSP tag catalog.
The change retains existing images, credentials, subscriptions and permissions.

An explicitly bounded probe waits for the existing bridge queue to become
fresh and drain below ten items, then submits one nine-cell protobuf patch
derived transparently from observed furnace temperature versus its actuator
setpoint. Existing producer/observer permissions and a unique probe ID bind the
input to refined-field and inversion output events. A matching completed Fly
bridge job with two published outputs is required to attribute the second
result pair to RunPod. No refinery prediction-accuracy, calibrated curvature,
physical causation or GPU-kernel-utilization claim follows from this smoke test.
The worker has GPU hardware allocated, but the inspected request core does not
explicitly establish CUDA tensor/model placement.

The producer cadence can be restored to 1.0 using the same source variable and
Fly machine only when measured downstream capacity supports that rate. The
recovery intentionally preserves historical failure counters and queued work
instead of restarting the bridge to manufacture clean counters.

### Recovery verification result

The existing Fly bridge recovered without a restart. Its final health response
reported `ready`, queue depth zero, no in-flight request, no stale queue and no
current error. RunPod was completing requests again after the user credit top-up.
The active producer cadence and stopped standby configuration both retain the
ten-second interval. `make runtime-prod-check` and the changed Fly configuration
validation passed. No source change was committed or pushed.

Probe `refinery-probe-f2e91904620d` used two actual cached simulator values and
returned four matching protobuf events in 534 ms. The matching Fly bridge log
records RunPod job `sync-660cee97-2d62-4d3e-a4c4-13bc247ad499-u2`, status
`COMPLETED`, 244 ms worker-request latency, zero queue lag, zero retries, two
published outputs and zero publish failures/malformed items. Refined values
matched the CPU path exactly; inversion reconstruction differed by at most
0.0014231440762394985, within the existing 0.005 parity tolerance.

An authenticated OFS-to-Orion timeline read returned HTTP 200,
`source: live_inference`, and two frames with the probe's exact source
timestamp. This establishes that the result reached the InvariantComputer
backend, separately from the RunPod job and event-bus receipts.

This is a bounded execution/connectivity check against existing artifacts.
It is not a validation of refinery prediction accuracy, calibrated physical
curvature, or CUDA kernel placement. The local refinery control panel remains
paused and its existing HSP feed configuration is unchanged. The separate OFS
operational-source verification banner remains outside this recovered model
path. Full evidence is saved in the task outputs as `refinery-gpu-probe.json`,
`refinery-gpu-readback.json`, `refinery-runpod-recovery.json`, and the updated
`refinery-live-connection.json`.

## Hosted staging Laboratory

The hosted runtime (`python -m desalter.lab.hosted`) runs on Fly as
`fly-refinery-lab-staging`, with a persistent volume for HSP sequence and exact
pending-envelope recovery. It starts paused with 64 trains. Process dynamics,
manual modes and journal are held in memory and reset when this service restarts;
HSP sequence state survives restart. This is one shared internal staging session,
not a separate session per browser. Run continues when the window closes; Pause
stops subsequent model steps and publication (an already submitted batch can
finish). No physical equipment is connected.

The InvariantComputer edge installs `/laboratory` in Simulation Laboratory and
mediates `/api/laboratory/state` and `/api/laboratory/command`. Cloudflare Access,
an active OFS product session bound to the internal tenant and staging, and
same-origin CSRF checks are required. The edge supplies the actor identity and a
server-only service bearer. Browser users never receive the service bearer or HSP
sensor token. Commands are limited to the typed simulator contract; actor IDs are
recorded in its journal. The public Fly health route contains no simulator data.

Hosted HSP publication rotates through the 4,800 tags in batches of at most100
values every two seconds while running. Generation speed (1–60 simulated steps
per real tick) and remote acceptance are distinct. Intake acceptance does not
establish Horizon projection or RunPod inference completion. The existing RunPod
path remains separate; the Laboratory trend shows observed simulator response.
A service restart retains the exact pending HSP envelope and retry budget.

Deploy with `flyctl deploy --config deploy/fly.lab.staging.toml --remote-only
--ha=false` from this repository, after provisioning its named volume and
server-side secrets. The edge build uses the current complete staging source
(including Business/Title demos), with an additive launcher, pinned laboratory
assets and an import script that checks the refinery template SHA256. Never
replace the complete staging edge with the older single-host checkout.
