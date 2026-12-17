"""Command line for validate, deposit, ingest, triage, tune, check, mcp, and serve."""

import argparse
import json
import sys
import time
from pathlib import Path

import yaml
from pydantic import ValidationError

from specgap.check import CheckError, check_linked_specs, git_root
from specgap.config import load_app_config, resolve_path
from specgap.embedder import LexicalEmbedder, make_embedder
from specgap.feedback_store import ingest_feedback, ingest_jsonl, ingest_mapping, load_feedback, save_feedback
from specgap.matcher import Explanation, Matcher
from specgap.models import Feedback, Handoff, Spec
from specgap.registry import RegistryError, active_specs, deposit_spec, load_specs, validate_registry


def main(argv: list[str] | None = None) -> int:
    parser = _parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except (RegistryError, ValidationError, ValueError, FileNotFoundError, yaml.YAMLError) as exc:
        print(exc, file=sys.stderr)
        return 1
    except CheckError as exc:
        print(exc, file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 0


def _parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", type=Path, help="path to specgap.yaml")
    common.add_argument("--specs", help="spec directory, overriding config")
    common.add_argument("--feedback", help="feedback directory, overriding config")

    parser = argparse.ArgumentParser(
        prog="specgap",
        description="Match feedback to deposited specs and route a handoff.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    validate = sub.add_parser("validate", parents=[common], help="validate deposited specs")
    validate.set_defaults(func=cmd_validate)

    deposit = sub.add_parser("deposit", parents=[common], help="deposit a new immutable spec")
    deposit.add_argument("file", type=Path)
    deposit.set_defaults(func=cmd_deposit)

    ingest = sub.add_parser("ingest", parents=[common], help="store a feedback item")
    ingest.add_argument("--text", help="feedback description")
    ingest.add_argument("--file", type=Path, help="one feedback JSON object")
    ingest.add_argument("--jsonl", type=Path, help="JSONL file of feedback objects")
    ingest.add_argument("--watch", type=Path, help="poll a directory for JSON files")
    ingest.add_argument("--url", dest="page_url")
    ingest.add_argument("--viewport")
    ingest.add_argument("--persona")
    ingest.add_argument("--screenshot")
    ingest.add_argument("--context", help="extra text embedded with the description, such as a feature flag")
    ingest.add_argument("--source", choices=("human", "agent"), default="human")
    ingest.add_argument("--agent-id", help="probing agent id, for example accessibility-persona")
    ingest.add_argument("--probe-type", help="sweep, regression, exploratory, visual, or another label")
    ingest.add_argument("--confidence", type=float, help="probe certainty from 0 to 1; not the similarity score")
    ingest.set_defaults(func=cmd_ingest)

    triage = sub.add_parser("triage", parents=[common], help="classify feedback and store handoffs")
    triage.add_argument("--open", action="store_true", help="only status=new (this is the default)")
    triage.add_argument("--all", action="store_true", help="also reclassify items already triaged")
    triage.add_argument("--threshold", type=float)
    triage.add_argument("--verbose", action="store_true", help="print the top acceptance lines and non-goals")
    triage.set_defaults(func=cmd_triage)

    explain = sub.add_parser("explain", parents=[common], help="show why one feedback item scored as it did")
    explain.add_argument("feedback_id")
    explain.set_defaults(func=cmd_explain)

    resolve = sub.add_parser("resolve", parents=[common], help="mark one feedback item resolved")
    resolve.add_argument("feedback_id")
    resolve.set_defaults(func=cmd_resolve)

    demo = sub.add_parser("demo", help="print three handoffs with the offline lexical embedder")
    demo.set_defaults(func=cmd_demo)

    tune = sub.add_parser("tune", parents=[common], help="show the threshold; fitting is not implemented")
    tune.add_argument("--corpus", type=Path)
    tune.set_defaults(func=cmd_tune)

    check = sub.add_parser("check", parents=[common], help="fail when code changes lack a spec link")
    check.add_argument("--base", help="git ref to compare, for example main")
    check.set_defaults(func=cmd_check)

    mcp = sub.add_parser("mcp", parents=[common], help="run the MCP server on stdio")
    mcp.set_defaults(func=cmd_mcp)

    serve = sub.add_parser("serve", parents=[common], help="serve the feedback widget and accept POSTs")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    serve.set_defaults(func=cmd_serve)
    return parser


def cmd_validate(args: argparse.Namespace) -> int:
    _cfg, _base, specs, _feedback = _paths(args)
    errors = validate_registry(specs)
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    loaded = load_specs(specs)
    print(f"ok: {len(loaded)} specs, {len(active_specs(loaded))} active")
    return 0


def cmd_deposit(args: argparse.Namespace) -> int:
    _cfg, _base, specs, _feedback = _paths(args)
    raw = yaml.safe_load(args.file.read_text())
    if not isinstance(raw, dict):
        raise ValueError(f"{args.file} must be a YAML mapping")
    spec = Spec.model_validate(raw)
    path = deposit_spec(specs, spec)
    print(f"deposited {spec.spec_id} -> {path}")
    return 0


def cmd_ingest(args: argparse.Namespace) -> int:
    _cfg, _base, _specs, feedback = _paths(args)
    modes = [args.text, args.file, args.jsonl, args.watch]
    if sum(value is not None for value in modes) != 1:
        raise ValueError("pass exactly one of --text, --file, --jsonl, or --watch")
    if args.watch:
        return _watch(args.watch, feedback)
    if args.jsonl:
        items = ingest_jsonl(feedback, args.jsonl)
        for item in items:
            print(item.feedback_id)
        return 0
    if args.file:
        raw = json.loads(args.file.read_text())
        if not isinstance(raw, dict):
            raise ValueError(f"{args.file} must be a JSON object")
        item = ingest_mapping(feedback, raw)
        print(item.feedback_id)
        return 0
    item = ingest_feedback(
        feedback,
        description=args.text,
        screenshot=_screenshot(args.screenshot),
        page_url=args.page_url,
        viewport=args.viewport,
        persona=args.persona,
        context=args.context,
        source=args.source,
        agent_id=args.agent_id,
        probe_type=args.probe_type,
        confidence=args.confidence,
    )
    print(item.feedback_id)
    return 0


def cmd_triage(args: argparse.Namespace) -> int:
    cfg, _base, specs_dir, feedback_dir = _paths(args)
    items = load_feedback(feedback_dir)
    if args.all:
        items = [item for item in items if item.status != "resolved"]
    else:
        items = [item for item in items if item.status == "new"]
    if not items:
        print("no feedback to triage")
        return 0
    explanations = _explain(cfg, specs_dir, items, args.threshold)
    for item, explanation in zip(items, explanations):
        item.status = "triaged"
        item.handoff = explanation.handoff
        save_feedback(feedback_dir, item)
        print(format_handoff(explanation.handoff, item))
        if args.verbose:
            print(
                format_scores(
                    explanation,
                    threshold=cfg.threshold if args.threshold is None else args.threshold,
                    review_band=cfg.review_band,
                    ambiguity_margin=cfg.ambiguity_margin,
                )
            )
        print()
    return 0


def cmd_explain(args: argparse.Namespace) -> int:
    cfg, _base, specs_dir, feedback_dir = _paths(args)
    item = next(
        (found for found in load_feedback(feedback_dir) if found.feedback_id == args.feedback_id),
        None,
    )
    if item is None:
        raise ValueError(f"unknown feedback {args.feedback_id}")
    explanation = _explain(cfg, specs_dir, [item], None)[0]
    print(format_handoff(explanation.handoff, item))
    print(
        format_scores(
            explanation,
            threshold=cfg.threshold,
            review_band=cfg.review_band,
            ambiguity_margin=cfg.ambiguity_margin,
        )
    )
    return 0


def cmd_resolve(args: argparse.Namespace) -> int:
    _cfg, _base, _specs, feedback_dir = _paths(args)
    item = next(
        (found for found in load_feedback(feedback_dir) if found.feedback_id == args.feedback_id),
        None,
    )
    if item is None:
        raise ValueError(f"unknown feedback {args.feedback_id}")
    item.status = "resolved"
    save_feedback(feedback_dir, item)
    print(f"resolved {item.feedback_id}")
    return 0


def cmd_demo(_args: argparse.Namespace) -> int:
    from datetime import datetime, timezone

    spec = Spec.model_validate(
        {
            "spec_id": "DEMO-1",
            "agent": "design-agent",
            "feature": "CSV export",
            "intent": "Users can download the current list as a CSV.",
            "acceptance_criteria": [
                "Export button is visible when the user has the export permission"
            ],
            "non_goals": ["PDF export"],
            "pages": ["/events"],
            "created_at": datetime(2026, 12, 1, tzinfo=timezone.utc),
            "updated_at": datetime(2026, 12, 1, tzinfo=timezone.utc),
        }
    )
    moment = datetime(2026, 12, 17, tzinfo=timezone.utc)
    notes = [
        ("DEMO-specified", "The export button is not visible when the user has the export permission"),
        ("DEMO-excluded", "I want PDF export"),
        ("DEMO-gap", "The columns look odd"),
    ]
    from specgap.models import Feedback

    items = [
        Feedback(
            feedback_id=feedback_id,
            description=description,
            page_url="https://example.com/events",
            timestamp=moment,
        )
        for feedback_id, description in notes
    ]
    matcher = Matcher(
        [spec],
        LexicalEmbedder(),
        threshold=0.72,
        review_band=0.10,
        ambiguity_margin=0.05,
    )
    for item, explanation in zip(items, matcher.explain_many(items)):
        print(format_handoff(explanation.handoff, item))
        print(
            format_scores(
                explanation,
                threshold=0.72,
                review_band=0.10,
                ambiguity_margin=0.05,
            )
        )
        print()
    print("Demo used the lexical embedder. No model was downloaded.")
    print("Lexical matching misses paraphrases. The shipped corpus uses specgap triage.")
    return 0


def cmd_tune(args: argparse.Namespace) -> int:
    cfg, _base, _specs, _feedback = _paths(args)
    print(f"threshold: {cfg.threshold}")
    print(f"review_band: {cfg.review_band}")
    print(f"ambiguity_margin: {cfg.ambiguity_margin}")
    print(f"embedding: {cfg.embedding.provider} {cfg.embedding.model}")
    if args.corpus:
        rows = sum(1 for line in args.corpus.read_text().splitlines() if line.strip())
        print(f"corpus rows: {rows}")
    print("tune does not fit a threshold yet. Edit specgap.yaml and re-run specgap triage --all.")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    cfg, base, specs_dir, _feedback = _paths(args)
    root = git_root(base)
    try:
        spec_ids = {spec.spec_id for spec in load_specs(specs_dir)}
    except RegistryError as exc:
        print(exc, file=sys.stderr)
        spec_ids = set()
    errors = check_linked_specs(
        root,
        base=args.base,
        code_paths=cfg.ci.code_paths,
        spec_ids=spec_ids,
    )
    if errors:
        print("\n".join(errors), file=sys.stderr)
        return 1
    print("ok: code changes are linked to a spec")
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:
    from specgap.mcp_server import run_stdio

    _cfg, base, specs, feedback = _paths(args)
    run_stdio(base, specs, feedback)
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    from specgap.serve import make_server

    cfg, _base, specs_dir, feedback_dir = _paths(args)
    server = make_server(args.host, args.port, specs_dir, feedback_dir, cfg)
    host, port = server.server_address[:2]
    print(f"SpecGap widget at http://{host}:{port}", file=sys.stderr)
    server.serve_forever()
    return 0


def format_scores(
    explanation: Explanation,
    *,
    threshold: float,
    review_band: float,
    ambiguity_margin: float,
    limit: int = 3,
) -> str:
    handoff = explanation.handoff
    lines = [
        (
            f"  scores: acceptance {handoff.acceptance_score:.3f}, "
            f"non-goal {handoff.non_goal_score:.3f}, intent {handoff.intent_score:.3f}"
        ),
        (
            f"  rule: threshold {threshold:.2f}, review floor {threshold - review_band:.2f}, "
            f"ambiguity margin {ambiguity_margin:.2f}"
        ),
        "  top acceptance:",
    ]
    lines.extend(_rank_lines(explanation.acceptance, limit))
    lines.append("  top non-goals:")
    lines.extend(_rank_lines(explanation.non_goals, limit))
    return "\n".join(lines)


def _rank_lines(rows, limit: int) -> list[str]:
    if not rows:
        return ["    -"]
    return [f"    {row.score:.3f}  {row.spec_id}  {row.text}" for row in rows[:limit]]


def format_handoff(handoff: Handoff, item: Feedback | None = None) -> str:
    lines = [handoff.feedback_id]
    if item is not None and item.source == "agent":
        lines.append(f"  source: agent {item.agent_id or 'unspecified'}")
        if item.probe_type:
            lines.append(f"  probe: {item.probe_type}")
        if item.confidence is not None:
            lines.append(f"  probe confidence: {item.confidence:.2f}")
    sentence = "nearest" if "Nearest sentence, not a decision" in handoff.prompt else "match"
    lines += [
        f"  classification: {handoff.classification}",
        f"  winning_spec: {handoff.winning_spec_id or '-'}",
        f"  {sentence}: {handoff.winning_text or '-'}",
    ]
    if handoff.attached is not None:
        lines.append(f"  also: {handoff.attached.spec_id} {handoff.attached.text}")
    lines += [
        f"  score: {handoff.score:.3f}",
        f"  routed_to: {handoff.routed_to}",
        f"  considered: {', '.join(handoff.considered_specs) or '-'}",
        "  prompt: |",
    ]
    lines.extend(f"    {line}" for line in handoff.prompt.splitlines())
    return "\n".join(lines)


def _explain(cfg, specs_dir: Path, items, threshold: float | None) -> list[Explanation]:
    matcher = Matcher(
        load_specs(specs_dir),
        make_embedder(cfg.embedding.provider, cfg.embedding.model, cfg.embedding.dimensions),
        threshold=cfg.threshold if threshold is None else threshold,
        review_band=cfg.review_band,
        ambiguity_margin=cfg.ambiguity_margin,
    )
    return matcher.explain_many(items)


def _watch(inbox: Path, feedback_dir: Path) -> int:
    inbox.mkdir(parents=True, exist_ok=True)
    done = inbox / "ingested"
    done.mkdir(exist_ok=True)
    print(f"watching {inbox}", file=sys.stderr)
    while True:
        for path in sorted(inbox.glob("*.json")):
            raw = json.loads(path.read_text())
            if not isinstance(raw, dict):
                raise ValueError(f"{path.name} must be a JSON object")
            item = ingest_mapping(feedback_dir, raw)
            target = done / path.name
            if target.exists():
                target = done / f"{path.stem}-{item.feedback_id}{path.suffix}"
            path.rename(target)
            print(item.feedback_id)
        time.sleep(1)


def _screenshot(value: str | None) -> str | None:
    if value is None:
        return None
    path = Path(value)
    if path.is_file():
        return str(path.resolve())
    return value


def _paths(args: argparse.Namespace):
    cfg, base = load_app_config(Path.cwd(), args.config)
    specs = Path(args.specs).resolve() if args.specs else resolve_path(base, cfg.registry.path)
    feedback = (
        Path(args.feedback).resolve() if args.feedback else resolve_path(base, cfg.feedback.path)
    )
    return cfg, base, specs, feedback
