.PHONY: compile contracts demo condition-demo dcs-demo test validate smoke

compile:
	uv run python -m compileall -q refinery_sim tests

contracts:
	uv run --extra dev python -m refinery_sim export-contracts --out schemas

test:
	uv run --extra dev pytest -q

demo:
	uv run python -m refinery_sim run-pump-demo --out outputs/pump-demo --approve-simulated-switchover
	uv run python -m refinery_sim verify-pump-demo --run-dir outputs/pump-demo --report outputs/pump-demo/verification-report.json

condition-demo: demo
	uv run python -m refinery_sim build-condition-demo --run-dir outputs/pump-demo --out outputs/pump-condition

dcs-demo: condition-demo
	uv run python -m refinery_sim build-dcs-demo --run-dir outputs/pump-demo --out outputs/pump-dcs

smoke:
	uv run python -m refinery_sim validate-config refinery_sim/scenarios/normal_72h.yaml
	uv run python -m refinery_sim export-contracts --out schemas --check
	uv run python -m refinery_sim export-world --scenario refinery_sim/scenarios/normal_72h.yaml --out outputs/refinery-world.json
	$(MAKE) dcs-demo

validate: compile test smoke
