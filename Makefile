.PHONY: compile contracts demo condition-demo dcs-demo test validate smoke

compile:
	uv run python -m compileall -q desalter tests

contracts:
	uv run --extra dev python -m desalter export-contracts --out schemas

test:
	uv run --extra dev pytest -q

demo:
	uv run python -m desalter run-pump-demo --out outputs/pump-demo --approve-simulated-switchover
	uv run python -m desalter verify-pump-demo --run-dir outputs/pump-demo --report outputs/pump-demo/verification-report.json

condition-demo: demo
	uv run python -m desalter build-condition-demo --run-dir outputs/pump-demo --out outputs/pump-condition

dcs-demo: condition-demo
	uv run python -m desalter build-dcs-demo --run-dir outputs/pump-demo --out outputs/pump-dcs

smoke:
	uv run python -m desalter validate-config desalter/scenarios/normal_72h.yaml
	uv run python -m desalter export-contracts --out schemas --check
	uv run python -m desalter export-world --scenario desalter/scenarios/normal_72h.yaml --out outputs/refinery-world.json
	$(MAKE) dcs-demo

validate: compile test smoke
