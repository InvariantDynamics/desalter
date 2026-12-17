"""Command-line interface (SPEC §7).

    python -m desalter run --scenario scenarios/normal_72h.yaml --out runs/normal/
    python -m desalter run --scenario scenarios/fault_campaign.yaml \
        --duration 259200 --dt 1.0 --out runs/faults/
    python -m desalter list-units
    python -m desalter validate-config --scenario scenarios/fault_campaign.yaml
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import UTC, datetime
from pathlib import Path

# Unit types provided by desalter.units (SPEC §2/§4). Listed here so the
# CLI works even before the units subpackage is importable.
KNOWN_UNIT_TYPES = [
    "CrudeUnit", "FluidCatCracker", "Hydrocracker", "DelayedCoker",
    "Hydrotreater", "NaphthaReformer", "SulfurBlock", "SteamCracker",
    "AromaticsComplex", "Polymerizer", "FlowSplitter", "DutyStandbyPumpTrain",
]


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="desalter",
        description="Desalter: open-source refinery and petrochemical simulator for AI world modeling")
    sub = p.add_subparsers(dest="command", required=True)

    run = sub.add_parser("run", help="run a scenario")
    run.add_argument("--scenario", required=True, type=Path,
                     help="path to scenario YAML")
    run.add_argument("--out", required=True, type=Path,
                     help="output directory for the dataset")
    run.add_argument("--duration", type=float, default=None,
                     help="override duration_s")
    run.add_argument("--dt", type=float, default=None, help="override dt")

    pump_demo = sub.add_parser(
        "run-pump-demo",
        help="run the bounded P-101/P-102 incident demonstration",
    )
    pump_demo.add_argument(
        "--scenario",
        type=Path,
        default=Path(__file__).parent / "scenarios" / "pump_incident.yaml",
        help="pump incident scenario YAML",
    )
    pump_demo.add_argument("--out", required=True, type=Path, help="artifact output directory")
    pump_demo.add_argument(
        "--approve-simulated-switchover",
        action="store_true",
        help="issue a local simulated supervisor approval; never contacts external systems",
    )

    verify_pump = sub.add_parser(
        "verify-pump-demo",
        help="verify a pump-demo artifact package offline",
    )
    verify_pump.add_argument(
        "--run-dir",
        required=True,
        type=Path,
        help="pump-demo artifact directory",
    )
    verify_pump.add_argument(
        "--report",
        type=Path,
        default=None,
        help="optional JSON verification report path",
    )

    dcs_demo = sub.add_parser(
        "build-dcs-demo",
        help="build the read-only DCS operator package from a verified pump demo",
    )
    dcs_demo.add_argument(
        "--run-dir",
        required=True,
        type=Path,
        help="verified pump-demo artifact directory",
    )
    dcs_demo.add_argument(
        "--out",
        required=True,
        type=Path,
        help="DCS operator-package output directory",
    )

    condition_demo = sub.add_parser(
        "build-condition-demo",
        help="build deterministic condition assessment and abstention replays",
    )
    condition_demo.add_argument(
        "--run-dir",
        required=True,
        type=Path,
        help="verified pump-demo artifact directory",
    )
    condition_demo.add_argument(
        "--out",
        required=True,
        type=Path,
        help="condition-replay package output directory",
    )

    sub.add_parser("list-units", help="list available unit types")

    vc = sub.add_parser("validate-config", help="validate a scenario YAML")
    vc.add_argument("scenario_pos", nargs="?", type=Path, help="scenario YAML")
    vc.add_argument("--scenario", dest="scenario_opt", type=Path, default=None)

    contracts = sub.add_parser(
        "export-contracts",
        help="write or verify deterministic integration JSON Schemas",
    )
    contracts.add_argument("--out", required=True, type=Path, help="schema output directory")
    contracts.add_argument(
        "--check",
        action="store_true",
        help="fail if the existing schema files are missing or stale",
    )

    world = sub.add_parser(
        "export-world",
        help="export refinery-owned typed physical-asset interfaces for a scenario",
    )
    world.add_argument("--scenario", required=True, type=Path, help="scenario YAML")
    world.add_argument("--out", required=True, type=Path, help="catalog JSON output path")
    world.add_argument("--world-id", default="refinery-demo")
    world.add_argument("--version-id", default="v0.1")
    world.add_argument("--environment", default="simulation")
    return p


def _cmd_run(args: argparse.Namespace) -> int:
    from .scenarios.loader import load_scenario

    config = load_scenario(args.scenario)
    if args.duration is not None:
        config = config.model_copy(update={"duration_s": args.duration})
    if args.dt is not None:
        config = config.model_copy(update={"dt": args.dt})
    config = config.model_copy(update={"out_dir": str(args.out)})

    # Imported lazily: core/ is built against the same contracts.
    from .core.engine import Simulation

    sim = Simulation(config)
    result = sim.run()
    paths = getattr(result, "files", result)
    print(f"run complete; dataset written under {args.out}")
    if isinstance(paths, dict):
        for name, path in paths.items():
            print(f"  {name}: {path}")
    return 0


def _cmd_list_units(_args: argparse.Namespace) -> int:
    print("available unit types:")
    for u in KNOWN_UNIT_TYPES:
        print(f"  {u}")
    return 0


def _cmd_run_pump_demo(args: argparse.Namespace) -> int:
    from .demos.pump_incident import load_pump_incident_config, run_pump_incident
    from .integrations.contracts import AuthorityDecision, AuthorityDecisionValue

    config = load_pump_incident_config(args.scenario)
    authorizer = None
    if args.approve_simulated_switchover:
        def authorize(proposal):
            return AuthorityDecision(
                proposal_id=proposal.proposal_id,
                decision=AuthorityDecisionValue.ALLOW,
                actor_id="simulated-supervisor-1",
                actor_role="refinery-shift-supervisor",
                reasons=("Explicit CLI approval for the local simulator demo.",),
                decided_at=proposal.created_at,
            )

        authorizer = authorize
    result = run_pump_incident(config, args.out, authorizer=authorizer)
    print(
        f"pump demo complete: {result.summary['terminal_state']} "
        f"({result.summary['observation_count']} observations)"
    )
    print(f"  summary: {result.files['summary']}")
    if authorizer is None and result.switchover_proposal is not None:
        print("  no execution performed; switchover proposal is awaiting authority")
    return 0


def _cmd_verify_pump_demo(args: argparse.Namespace) -> int:
    from .demos.verification import verify_pump_demo, write_verification_report

    report = verify_pump_demo(args.run_dir)
    if args.report is not None:
        write_verification_report(args.report, report)
    print(
        f"pump demo verification: {report.status} "
        f"({report.mode}, {report.artifact_count} artifacts, "
        f"{report.observation_count} observations)"
    )
    if report.summary_digest is not None:
        print(f"  summary digest: {report.summary_digest}")
    if args.report is not None:
        print(f"  report: {args.report}")
    for error in report.errors:
        print(f"  INVALID: {error}", file=sys.stderr)
    return 0 if report.status == "valid" else 1


def _cmd_build_dcs_demo(args: argparse.Namespace) -> int:
    from .dcs.pump_adapter import build_pump_dcs_package

    try:
        result = build_pump_dcs_package(args.run_dir, args.out)
    except ValueError as exc:
        print(f"INVALID: {exc}", file=sys.stderr)
        return 1
    print(
        f"DCS operator package complete: {result.manifest.mode} "
        f"({result.manifest.tag_count} tags, "
        f"{result.manifest.snapshot_count} coherent scans, "
        f"{result.manifest.alarm_event_count} alarm events)"
    )
    print(f"  console: {result.files['operator_console']}")
    print(f"  manifest: {result.files['manifest']}")
    print("  boundary: read-only replay; no protocol bridge or process writes")
    return 0


def _cmd_build_condition_demo(args: argparse.Namespace) -> int:
    from .analytics.pump_replay import build_pump_condition_package

    try:
        result = build_pump_condition_package(args.run_dir, args.out)
    except ValueError as exc:
        print(f"INVALID: {exc}", file=sys.stderr)
        return 1
    print(
        f"condition replay complete: {result.manifest.case_count} cases, "
        f"{result.manifest.assessment_count} assessments, "
        f"{result.manifest.passed_evaluation_count} evaluations passed"
    )
    print(f"  evaluation: {result.files['evaluation']}")
    print(f"  manifest: {result.files['manifest']}")
    print("  boundary: read-only inference fixture; zero network or process writes")
    return 0


def _cmd_validate_config(args: argparse.Namespace) -> int:
    from .scenarios.loader import load_scenario

    scenario = args.scenario_opt or args.scenario_pos
    if scenario is None:
        print("INVALID: no scenario given", file=sys.stderr)
        return 2
    args.scenario = scenario
    try:
        config = load_scenario(scenario)
    except Exception as exc:  # pydantic/yaml errors
        print(f"INVALID: {exc}", file=sys.stderr)
        return 1
    unknown = {
        u.get("type") for u in config.units.values()
    } - set(KNOWN_UNIT_TYPES) - {None}
    if unknown:
        print(f"INVALID: unknown unit types {sorted(unknown)}", file=sys.stderr)
        return 1
    print(f"OK: {args.scenario} "
          f"({config.duration_s} s, dt={config.dt}, "
          f"{len(config.units)} units, {len(config.control_loops)} loops, "
          f"{len(config.faults)} faults)")
    return 0


def _cmd_export_contracts(args: argparse.Namespace) -> int:
    from .integrations.schema_export import export_schemas

    try:
        paths = export_schemas(args.out, check=args.check)
    except ValueError as exc:
        print(f"INVALID: {exc}", file=sys.stderr)
        return 1
    action = "verified" if args.check else "wrote"
    print(f"{action} {len(paths)} contract schemas under {args.out}")
    return 0


def _cmd_export_world(args: argparse.Namespace) -> int:
    from .core.engine import Simulation
    from .integrations.adapters import build_simulation_catalog
    from .scenarios.loader import load_scenario

    simulation = Simulation(load_scenario(args.scenario))
    catalog = build_simulation_catalog(
        simulation,
        world_id=args.world_id,
        version_id=args.version_id,
        environment=args.environment,
        generated_at=datetime.now(UTC),
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(catalog.model_dump(mode="json"), indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(
        f"wrote {catalog.interface_count} physical-asset interfaces "
        f"({catalog.operation_count} operations) to {args.out}"
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    if args.command == "run":
        return _cmd_run(args)
    if args.command == "list-units":
        return _cmd_list_units(args)
    if args.command == "run-pump-demo":
        return _cmd_run_pump_demo(args)
    if args.command == "verify-pump-demo":
        return _cmd_verify_pump_demo(args)
    if args.command == "build-dcs-demo":
        return _cmd_build_dcs_demo(args)
    if args.command == "build-condition-demo":
        return _cmd_build_condition_demo(args)
    if args.command == "validate-config":
        return _cmd_validate_config(args)
    if args.command == "export-contracts":
        return _cmd_export_contracts(args)
    if args.command == "export-world":
        return _cmd_export_world(args)
    return 2  # pragma: no cover


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
