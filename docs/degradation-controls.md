# FCC development source qualification

`refinery_sim.lab.degradation_study` is an opt-in local research adapter over the
existing LabRuntime, FCC and PID loops. It changes no default process equations,
hosted route, credentials, permissions or physical equipment interface.

Development seeds 1201–1212 only. Mechanism mode accepts seed42 only. Calibration
and confirmation IDs are rejected before simulator construction. The paired
cases are healthy aging, zero-dose fault, slow/medium/fast ramped catalyst decay,
benign setpoint change, sensor-only bias and an unrelated-unit fault.

The actual consumed multiplier is `1+20*severity`. The adapter explicitly ramps
this multiplier to2/4/8 over12 hours following a seed-local onset at18/24/30h;
it does not assume that the descriptive `decay_rate_multiplier` label controls
FCC dynamics. Actual k_decay/k_regen, multiplier and the one-step equation
residual are retained in evaluator truth.

Noisy FCC observations, actuator values and the visible controller reference are
passed through a narrow immutable Observation type. Latent activity, latent
conversion, onset, dose and event labels are returned separately and are never
passed to the observer callback. Each simulation advances in canonical1s steps;
callback observation cadence is60s, without resampling sensors.

The functional event is latent conversion below0.80 for600 continuous seconds.
Both onset and confirmation times are recorded. This is a declared demo process
performance criterion, not a safety limit. No confirmed event by the run end is
censored. Slow wear can remain compensated and should not be called a functional
failure solely because a fault object was attached.

The companion Orion source owner supplies the development pilot, statistical
baselines, explicit control register and interpretation report. Geometry-model
training, detector calibration and independent confirmation remain separate
stages. Raw sources and evaluator truth stay outside Git. Run `make validate`.
