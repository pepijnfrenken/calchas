from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from ffkb.config import ConfigError, Policy, load_policy
from ffkb.decide.lineup import decide_lineup
from ffkb.decide.trade import evaluate_trade, scan_trades
from ffkb.decide.waiver import decide_waivers
from ffkb.decide.weekly import run_weekly
from ffkb.domain.field_results import replay_field_results
from ffkb.domain.models import Recommendation
from ffkb.domain.playoffs import transactions_disabled
from ffkb.eval.backtest import run_backtest
from ffkb.ingest.field_results import parse_field_replay
from ffkb.ingest.freshness import validate_snapshot
from ffkb.ingest.http import HttpxClient
from ffkb.ingest.nfl_results import NflFieldReplayBuild, build_nfl_field_replay
from ffkb.ingest.providers.results import NflResultsBundle, load_nfl_results
from ffkb.ingest.replay_contract import parse_replay
from ffkb.ingest.snapshot import SnapshotStore, parse_datetime
from ffkb.ledger import build_scorecard, settle, sync_ledger
from ffkb.model.calibrate import CalibrationRow, calibrate
from ffkb.model.distribution import DistributionModel
from ffkb.report.artifacts import (
    artifact_directory,
    make_manifest,
    write_blocked,
    write_decisions,
    write_manifest,
    write_report,
)
from ffkb.report.field_results import render_field_results
from ffkb.report.markdown import render_weekly_report
from ffkb.report.nfl_results import render_nfl_field_replay
from ffkb.report.replay import render_replay


def _add_decision_args(parser: Any) -> None:
    parser.add_argument("--snapshot-id", required=True)
    parser.add_argument("--as-of", default=None)
    parser.add_argument("--seed", type=int, default=None)
    parser.add_argument("--sims", type=int, default=None)
    parser.add_argument("--out", default="runs")
    parser.add_argument("--model", default=None)


def _positive_season(value: str) -> int:
    try:
        season = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("season must be a positive integer") from exc
    if season <= 0:
        raise argparse.ArgumentTypeError("season must be a positive integer")
    return season


def _nonnegative_finite(value: str) -> float:
    try:
        age = float(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("max age must be a nonnegative finite number") from exc
    if not math.isfinite(age) or age < 0:
        raise argparse.ArgumentTypeError("max age must be a nonnegative finite number")
    return age


def build_parser() -> Any:
    parser = argparse.ArgumentParser(prog="ffkb")
    parser.add_argument("--root", default=".", help="repository root")
    subparsers = parser.add_subparsers(dest="command", required=True)

    ingest = subparsers.add_parser("ingest")
    ingest.add_argument("--season", type=int, required=True)
    ingest.add_argument("--week", type=int, required=True)
    ingest.add_argument("--as-of", default=None)

    snapshot = subparsers.add_parser("snapshot")
    snapshot_sub = snapshot.add_subparsers(dest="snapshot_command", required=True)
    snapshot_import = snapshot_sub.add_parser("import")
    snapshot_import.add_argument("--from", dest="from_dir", required=True)
    snapshot_import.add_argument("--id", dest="snapshot_id", required=True)
    snapshot_validate = snapshot_sub.add_parser("validate")
    snapshot_validate.add_argument("--id", dest="snapshot_id", required=True)
    snapshot_validate.add_argument("--as-of", default=None)

    calibrate_cmd = subparsers.add_parser("calibrate")
    calibrate_cmd.add_argument("--seasons", type=int, nargs="+", required=True)
    calibrate_cmd.add_argument("--through-week", type=int, required=True)
    calibrate_cmd.add_argument("--out", required=True)
    calibrate_cmd.add_argument("--dataset", default="tests/fixtures/backtest")

    backtest_cmd = subparsers.add_parser("backtest")
    backtest_cmd.add_argument("--dataset", default="tests/fixtures/backtest")
    backtest_cmd.add_argument("--out", default=None)

    weekly = subparsers.add_parser("weekly")
    _add_decision_args(weekly)
    weekly.add_argument("--trade-sims", type=int, default=None)

    lineup = subparsers.add_parser("lineup")
    _add_decision_args(lineup)

    waiver = subparsers.add_parser("waiver")
    _add_decision_args(waiver)

    trade = subparsers.add_parser("trade")
    trade_sub = trade.add_subparsers(dest="trade_command", required=True)
    trade_scan = trade_sub.add_parser("scan")
    _add_decision_args(trade_scan)
    trade_evaluate = trade_sub.add_parser("evaluate")
    _add_decision_args(trade_evaluate)
    trade_evaluate.add_argument("--give", action="append", required=True)
    trade_evaluate.add_argument("--get", action="append", required=True)

    ledger_cmd = subparsers.add_parser("ledger")
    ledger_sub = ledger_cmd.add_subparsers(dest="ledger_command", required=True)
    ledger_sync = ledger_sub.add_parser("sync")
    ledger_sync.add_argument("--run-id", required=True)
    ledger_sync.add_argument("--out", default="runs")
    ledger_sync.add_argument("--ledger", default=None)

    settle_cmd = subparsers.add_parser("settle")
    settle_cmd.add_argument("--season", type=int, required=True)
    settle_cmd.add_argument("--week", type=int, required=True)
    settle_cmd.add_argument("--snapshot-id", required=True)
    settle_cmd.add_argument("--ledger", default=None)

    scorecard_cmd = subparsers.add_parser("scorecard")
    scorecard_cmd.add_argument("--season", type=int, required=True)
    scorecard_cmd.add_argument("--ledger", default="ledger/")
    scorecard_cmd.add_argument("--out", default=None)

    replay_cmd = subparsers.add_parser("playoff-replay")
    replay_cmd.add_argument("--input", required=True)
    replay_cmd.add_argument("--out", required=True)

    field_cmd = subparsers.add_parser("field-replay")
    field_cmd.add_argument("--input", required=True)
    field_cmd.add_argument("--out", required=True)

    nfl_field_replay = subparsers.add_parser("nfl-field-replay")
    nfl_field_replay.add_argument("--schedule")
    nfl_field_replay.add_argument("--teams")
    nfl_field_replay.add_argument("--standings")
    nfl_field_replay.add_argument("--fetch", action="store_true")
    nfl_field_replay.add_argument("--cache-dir")
    nfl_field_replay.add_argument("--max-age-seconds", type=_nonnegative_finite, default=3600.0)
    nfl_field_replay.add_argument("--season", type=_positive_season, required=True)
    nfl_field_replay.add_argument("--out", required=True)
    return parser


def _clean_artifacts(directory: Path) -> None:
    if not directory.exists():
        return
    for name in ("manifest.json", "decisions.json", "report.md", "BLOCKED.md"):
        path = directory / name
        if path.exists():
            path.unlink()


def _resolve_model(root: Path, model_arg: str | None) -> Path:
    if model_arg is None:
        return root / "models" / "distribution_v1.json"
    path = Path(model_arg)
    return path if path.is_absolute() else root / path


def _resolve_out(root: Path, out_arg: str) -> Path:
    path = Path(out_arg)
    return path if path.is_absolute() else root / path


def _parse_ids(values: list[str]) -> list[str]:
    ids: list[str] = []
    for value in values:
        for part in value.split(","):
            cleaned = part.strip()
            if cleaned:
                ids.append(cleaned)
    return ids


def _blocked_points_transaction(
    command: str,
    snapshot: Any,
    run_id: str,
) -> Recommendation:
    snapshot_id = snapshot.manifest.snapshot_id
    if command == "waiver":
        return Recommendation(
            decision_id=f"waiver-{snapshot_id}-w{snapshot.week}",
            kind="waiver",
            status="BLOCKED",
            action="PLAYOFF_POINTS_NO_WAIVERS",
            player_ids=[],
            partner_player_ids=[],
            expected_delta=0.0,
            ci95=(0.0, 0.0),
            rationale=["playoff points format disables waivers"],
            snapshot_id=snapshot_id,
            run_id=run_id,
            evidence={"label": "PLAYOFF_POINTS_NO_WAIVERS"},
        )
    return Recommendation(
        decision_id=f"trade-{snapshot_id}-w{snapshot.week}",
        kind="trade",
        status="BLOCKED",
        action="PLAYOFF_POINTS_NO_TRADES",
        player_ids=[],
        partner_player_ids=[],
        expected_delta=0.0,
        ci95=(0.0, 0.0),
        rationale=["playoff points format disables trades"],
        snapshot_id=snapshot_id,
        run_id=run_id,
        evidence={"label": "PLAYOFF_POINTS_NO_TRADES"},
    )


def _run_single_decision(
    *,
    root: Path,
    policy: Policy,
    command: str,
    snapshot_id: str,
    as_of: datetime,
    seed: int,
    sims: int,
    out_arg: str,
    model_arg: str | None,
    runner: Any,
) -> int:
    store = SnapshotStore(root, policy)
    snapshot = store.load(snapshot_id)
    run_id = f"{command}-{snapshot_id}-s{seed}"
    artifact_dir = artifact_directory(
        _resolve_out(root, out_arg), snapshot.season, snapshot.week, snapshot_id, run_id
    )
    blocked = validate_snapshot(snapshot, as_of, policy)
    if blocked:
        _clean_artifacts(artifact_dir)
        write_blocked(artifact_dir, blocked)
        print(artifact_dir)
        print(f"run_id={run_id}")
        return 2
    blocked_tx = command in ("waiver", "trade-scan", "trade-evaluate") and transactions_disabled(
        snapshot.league.playoff_format
    )
    if blocked_tx:
        result: Recommendation | list[Recommendation] = _blocked_points_transaction(
            command, snapshot, run_id
        )
        resolved_model = None
    else:
        resolved_model = _resolve_model(root, model_arg)
        if not resolved_model.exists():
            raise ConfigError(f"model artifact not found: {resolved_model}")
        model = DistributionModel.from_file(resolved_model)
        result = runner(snapshot, model, as_of, sims, seed, run_id)
    decisions: list[Recommendation] = (
        [result] if isinstance(result, Recommendation) else list(result)
    )
    manifest = make_manifest(
        command=command,
        run_id=run_id,
        root=root,
        snapshot_id=snapshot_id,
        season=snapshot.season,
        week=snapshot.week,
        policy=policy,
        model_artifact_hash=(model.artifact.content_hash if not blocked_tx else ""),
        model_path=str(resolved_model) if not blocked_tx else "",
        seed=seed,
        sims=sims,
        trade_sims=None,
        as_of=as_of,
        decision_count=len(decisions),
    )
    report = render_weekly_report(
        snapshot=snapshot,
        as_of=as_of,
        decisions=decisions,
        manifest=manifest,
        blocked_reasons=[],
    )
    _clean_artifacts(artifact_dir)
    write_manifest(artifact_dir, manifest)
    write_decisions(artifact_dir, decisions)
    write_report(artifact_dir, report)
    print(artifact_dir)
    print(f"run_id={run_id}")
    return 0


def _run_playoff_replay(root: Path, input_arg: str, out_arg: str) -> int:
    input_path = Path(input_arg)
    if not input_path.is_absolute():
        input_path = root / input_path
    try:
        payload = input_path.read_bytes()
    except FileNotFoundError:
        print(f"replay input file not found: {input_path}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"replay input file error: {exc}", file=sys.stderr)
        return 2
    sha256 = hashlib.sha256(payload).hexdigest()
    try:
        _, result = parse_replay(payload.decode("utf-8"))
    except json.JSONDecodeError as exc:
        print(f"malformed replay JSON: {exc}", file=sys.stderr)
        return 2
    except UnicodeDecodeError:
        print("replay input is not valid UTF-8 JSON", file=sys.stderr)
        return 2
    except ValidationError as exc:
        print(f"invalid replay schema: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"invalid replay: {exc}", file=sys.stderr)
        return 2
    text = render_replay(result, sha256)
    try:
        out_path = _resolve_out(root, out_arg)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text)
    except OSError as exc:
        print(f"replay output file error: {exc}", file=sys.stderr)
        return 2
    print(text, end="")
    return 0


def _run_field_replay(root: Path, input_arg: str, out_arg: str) -> int:
    input_path = Path(input_arg)
    if not input_path.is_absolute():
        input_path = root / input_path
    try:
        payload = input_path.read_bytes()
    except FileNotFoundError:
        print(f"field replay input file not found: {input_path}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"field replay input file error: {exc}", file=sys.stderr)
        return 2
    sha256 = hashlib.sha256(payload).hexdigest()
    try:
        replay = parse_field_replay(payload.decode("utf-8"))
    except json.JSONDecodeError as exc:
        print(f"malformed field replay JSON: {exc}", file=sys.stderr)
        return 2
    except UnicodeDecodeError:
        print("field replay input is not valid UTF-8 JSON", file=sys.stderr)
        return 2
    except ValidationError as exc:
        print(f"invalid field replay schema: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        print(f"invalid field replay: {exc}", file=sys.stderr)
        return 2
    try:
        result = replay_field_results(replay)
    except ValueError as exc:
        print(f"invalid field replay: {exc}", file=sys.stderr)
        return 2
    text = render_field_results(result, sha256)
    try:
        out_path = _resolve_out(root, out_arg)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text)
    except OSError as exc:
        print(f"field replay output file error: {exc}", file=sys.stderr)
        return 2
    print(text, end="")
    return 0


def _run_nfl_field_replay(
    root: Path,
    schedule_arg: str | None,
    teams_arg: str | None,
    standings_arg: str | None,
    season: int,
    out_arg: str,
    fetch: bool = False,
    cache_dir: str | None = None,
    max_age_seconds: float = 3600.0,
) -> int:
    inputs = (schedule_arg, teams_arg, standings_arg)
    if fetch:
        if any(inputs):
            print("NFL results file inputs cannot be combined with --fetch", file=sys.stderr)
            return 2
        if not cache_dir:
            print("NFL fetch mode requires --cache-dir", file=sys.stderr)
            return 2
        cache_path = Path(cache_dir)
        if not cache_path.is_absolute():
            cache_path = root / cache_path
        http: HttpxClient | None = None
        fetch_error = False
        try:
            http = HttpxClient()
            validated_build: list[NflFieldReplayBuild] = []

            def validate_bundle(bundle: NflResultsBundle) -> None:
                validated_build.append(
                    build_nfl_field_replay(
                        bundle.schedule_csv, bundle.teams_csv, bundle.standings_csv, season
                    )
                )

            bundle = load_nfl_results(
                season,
                http,
                cache_path,
                datetime.now(UTC),
                max_age_seconds,
                validate_bundle=validate_bundle,
            )
            payload_text = {
                "schedule": bundle.schedule_csv,
                "teams": bundle.teams_csv,
                "standings": bundle.standings_csv,
            }
            hashes = {
                name: hashlib.sha256(value.encode("utf-8")).hexdigest()
                for name, value in payload_text.items()
            }
            text = render_nfl_field_replay(validated_build[0], hashes, bundle.provenance)
        except (OSError, RuntimeError, UnicodeDecodeError, ValueError) as exc:
            print(f"NFL results fetch error: {exc}", file=sys.stderr)
            fetch_error = True
        if http is not None:
            try:
                http.client.close()
            except OSError as exc:
                print(f"NFL results HTTP client close error: {exc}", file=sys.stderr)
                return 2
        if fetch_error:
            return 2
    else:
        if not all(inputs):
            print(
                "offline NFL results mode requires --schedule, --teams, and --standings",
                file=sys.stderr,
            )
            return 2
        payloads: dict[str, bytes] = {}
        for name, argument in zip(("schedule", "teams", "standings"), inputs, strict=True):
            assert argument is not None
            path = Path(argument)
            if not path.is_absolute():
                path = root / path
            try:
                payloads[name] = path.read_bytes()
            except OSError as exc:
                print(f"NFL {name} input file error: {exc}", file=sys.stderr)
                return 2
        hashes = {name: hashlib.sha256(payload).hexdigest() for name, payload in payloads.items()}
        try:
            build = build_nfl_field_replay(
                payloads["schedule"].decode("utf-8"),
                payloads["teams"].decode("utf-8"),
                payloads["standings"].decode("utf-8"),
                season,
            )
            text = render_nfl_field_replay(build, hashes)
        except (UnicodeDecodeError, ValueError) as exc:
            print(f"invalid NFL results input: {exc}", file=sys.stderr)
            return 2
    try:
        out_path = _resolve_out(root, out_arg)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(text, encoding="utf-8")
    except OSError as exc:
        print(f"NFL results output file error: {exc}", file=sys.stderr)
        return 2
    print(text, end="")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    if args.command == "playoff-replay":
        return _run_playoff_replay(root, args.input, args.out)
    if args.command == "field-replay":
        return _run_field_replay(root, args.input, args.out)
    if args.command == "nfl-field-replay":
        return _run_nfl_field_replay(
            root,
            args.schedule,
            args.teams,
            args.standings,
            args.season,
            args.out,
            args.fetch,
            args.cache_dir,
            args.max_age_seconds,
        )
    try:
        policy = load_policy(root / "config" / "policy.toml")
        store = SnapshotStore(root, policy)
    except ConfigError as exc:
        print(f"invalid configuration: {exc}", file=sys.stderr)
        return 3
    try:
        if args.command == "ingest":
            http = HttpxClient()
            manifest = store.ingest(args.season, args.week, None, http)
            print(manifest.snapshot_id)
            if not manifest.complete:
                for reason in manifest.blocked_reasons:
                    print(reason, file=sys.stderr)
                return 1
            return 0
        if args.command == "snapshot" and args.snapshot_command == "import":
            manifest = store.import_dir(Path(args.from_dir), args.snapshot_id)
            print(manifest.snapshot_id)
            return 0
        if args.command == "ledger":
            rows = sync_ledger(root, args.run_id, args.out, args.ledger)
            print(len(rows))
            return 0
        if args.command == "settle":
            events = settle(
                root,
                args.season,
                args.week,
                args.snapshot_id,
                ledger_arg=args.ledger,
                policy=policy,
            )
            print(len(events))
            return 0
        if args.command == "scorecard":
            out_path = args.out or f"reports/scorecard-{args.season}.md"
            text, _has_settled = build_scorecard(root, args.season, args.ledger, out_path)
            print(text, end="")
            return 0
        if args.command == "snapshot" and args.snapshot_command == "validate":
            as_of = parse_datetime(args.as_of) if args.as_of else datetime.now(UTC)
            blocked = store.validate(args.snapshot_id, as_of)
            if blocked:
                for reason in blocked:
                    print(f"{reason.code}: {reason.message}", file=sys.stderr)
                return 2
            print("VALID")
            return 0
        if args.command == "calibrate":
            dataset_dir = Path(args.dataset)
            if not dataset_dir.is_absolute():
                dataset_dir = root / dataset_dir
            payload = json.loads((dataset_dir / "dataset.json").read_text())
            history = [CalibrationRow.model_validate(row) for row in payload.get("history", [])]
            artifact = calibrate(
                history,
                train_seasons=list(args.seasons),
                through_week=int(args.through_week),
                out_path=Path(args.out),
                scoring_settings=payload.get("scoring_settings"),
            )
            print(artifact.content_hash)
            return 0
        if args.command == "backtest":
            dataset_dir = Path(args.dataset)
            if not dataset_dir.is_absolute():
                dataset_dir = root / dataset_dir
            out_path = Path(args.out) if args.out else None
            result = run_backtest(dataset_dir, out_path, policy)
            for gate in result.gates:
                print(f"{'PASS' if gate.passed else 'FAIL'} {gate.name}: {gate.detail}")
            if result.report_path:
                print(result.report_path)
            return 0 if result.passed else 1
        if args.command in ("weekly", "lineup", "waiver", "trade"):
            seed = args.seed if args.seed is not None else policy.defaults.seed
            sims = args.sims if args.sims is not None else policy.defaults.sims
            as_of = parse_datetime(args.as_of) if args.as_of else datetime.now(UTC)
            if args.command == "weekly":
                trade_sims = getattr(args, "trade_sims", None)
                result = run_weekly(
                    args.snapshot_id,
                    as_of,
                    seed,
                    sims,
                    args.out,
                    root=root,
                    policy=policy,
                    model_path=_resolve_model(root, args.model),
                    trade_sims=trade_sims,
                )
                print(result.artifact_dir)
                print(f"run_id={result.run_id}")
                if result.exit_code != 0:
                    for reason in result.blocked_reasons:
                        print(f"{reason.code}: {reason.message}", file=sys.stderr)
                return result.exit_code
            if args.command == "lineup":
                return _run_single_decision(
                    root=root,
                    policy=policy,
                    command="lineup",
                    snapshot_id=args.snapshot_id,
                    as_of=as_of,
                    seed=seed,
                    sims=sims,
                    out_arg=args.out,
                    model_arg=args.model,
                    runner=lambda s, m, a, n, sd, rid: decide_lineup(s, m, a, n, sd, run_id=rid),
                )
            if args.command == "waiver":
                return _run_single_decision(
                    root=root,
                    policy=policy,
                    command="waiver",
                    snapshot_id=args.snapshot_id,
                    as_of=as_of,
                    seed=seed,
                    sims=sims,
                    out_arg=args.out,
                    model_arg=args.model,
                    runner=lambda s, m, a, n, sd, rid: decide_waivers(s, m, a, n, sd, run_id=rid),
                )
            if args.trade_command == "scan":
                return _run_single_decision(
                    root=root,
                    policy=policy,
                    command="trade-scan",
                    snapshot_id=args.snapshot_id,
                    as_of=as_of,
                    seed=seed,
                    sims=sims,
                    out_arg=args.out,
                    model_arg=args.model,
                    runner=lambda s, m, a, n, sd, rid: scan_trades(s, m, a, n, sd, run_id=rid),
                )
            give_ids = _parse_ids(args.give)
            get_ids = _parse_ids(args.get)
            return _run_single_decision(
                root=root,
                policy=policy,
                command="trade-evaluate",
                snapshot_id=args.snapshot_id,
                as_of=as_of,
                seed=seed,
                sims=sims,
                out_arg=args.out,
                model_arg=args.model,
                runner=lambda s, m, a, n, sd, rid: evaluate_trade(
                    s, m, give_ids, get_ids, n, sd, run_id=rid, as_of=a if args.as_of else None
                ),
            )
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    except ConfigError as exc:
        print(f"invalid configuration: {exc}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
