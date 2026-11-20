# Local Train 001 dual-clock capture producer

`refinery_sim.lab.forecast_capture` adds an opt-in local producer around the
existing laboratory. Default hosted/local lab behavior is unchanged: no capture
module is wired into the server or tick loop.

The producer requires pinned published WorldSet/protocol bytes and maps the CDU
sensor tags through the existing WorldSet resource and observation binding. It
reuses the five-field OFS EvidenceScope, not a newly invented project scope. It
records a distinct simulator run ID and never claims that a local sample was
admitted by HSP, TypedWorld or OFS.

Capture obtains the actual simulation clock while holding `LabRuntime.lock`,
commits and reads back a forecast, commits a separate durable receipt, and only
then permits source advancement. Future outcomes are resolved exclusively from
the exact target-time captured sensor sample. Source observations use cached
rows without re-sampling sensors. Canonical advancement is always one simulated
step followed by one capture; UI speed cannot change that observation schedule.

A new dedicated SQLite database verifies WAL and synchronous FULL, requests
macOS fullfsync where supported, and uses immutable event
triggers, scoped uniqueness and a hash chain. It never migrates unrelated data.
Failures after a forecast but before its receipt halt the producer. Orphan
forecasts cannot become outcomes or silently resume; preserve the database and
seek explicit reconciliation. Source gaps, clock resets, conflicting duplicate
coordinates, changed source episode and unknown/primary structural targets fail
closed.

Only `MECHANISM_SMOKE_ONLY`, seed 42 and one train are enabled. No campaign seed
selector, hosted API, control grant, credential, deployment or existing service
restart is added. The evidence class is
`LOCAL_SIMULATOR_ORDERING_NOT_REMOTE_ATTESTED`: application ordering, not trusted
remote time or protection against a privileged local administrator.

Orion owns the temporal model and independent capture audit. The producer calls
a SHA-256-pinned binary of Orion's existing temporal reference via bounded stdio;
it does not copy the model equations. No network or outcome-file access is
provided to that binary. Publication/protocol/model artifact checks precede the
smoke's simulator construction. Source package files remain separately pinned.

Reproduction and the shared v2 wire profile are documented in Orion's
`docs/validation/train001-dual-clock-capture-v2.md`; its
`scripts/research/run_dual_clock_capture_smoke.py` accepts this repository via an
explicit source path. The publication comes from the normal publication owner,
not from a fixture synthesized by this module. Keep capture outputs outside Git.

Validation: focused `pytest tests/test_forecast_capture.py`, then `make validate`.
Tests cover actual future ordering, restart readback, source episode changes,
threaded advancement barriers, reentrant clock mutation, immutable duplicates,
receipt failure/orphans, conflicting samples, source gaps, journal tamper and
unrelated-database refusal. No prospective skill result or primary Horizon
readiness is implied by passing those software checks.

The optional `structural_producer` adapter accepts only an explicitly versioned
Train 001 CDU producer bound to the same scope/run. It adds observed pressure
and the scoped `curvature_mean` and `uncertainty_mean` indices to each source
record, binding the producer checkpoint in the immutable journal header. K15,
K60 and U30 enforce their declared 900/3600/1800-second horizons. The source
producer and checkpoint are owned by Orion's offline research implementation;
they are not vendored here. Such sessions require a fresh journal because the
stateful producer must start at coordinate zero. The seed-42 smoke restriction
remains in place; this is not a campaign-seed bypass or a hosted activation.
