"""Thittam evaluation CLI. No model or database imports until explicitly requested."""
import argparse
import os
import sys
from pathlib import Path
from llm_provider import PROVIDERS

from evaluation.adapter import Pipeline, application
from evaluation.dataset_builder import (COUNTS, DATASET, REPORTS, ROOT, build, read,
                                        review, save, validate)
from evaluation.evaluator import assess, run, protect
from evaluation.report_generator import fmt, report, table


def show(i, count, row):
    print(f"\n[{i}/{count}] {row['category']} ({row['review_status']})")
    if row["outcome"] != "SKIPPED":
        print("Question:", row["question"], "\nExpected:", row["expected_answer"])
        print("Actual:", row["actual"].get("answer", "N/A"))
        for k in ("precision", "recall", "answer_correctness", "source_accuracy"):
            print(f"{k:22} {fmt(row['metrics'].get(k))}")
        print("Response seconds:", fmt(row["actual"].get("total_time")))
    print(row["outcome"], row["reason"], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--rescore", type=Path, metavar="RESULTS.json",
                       help="Score saved responses offline without changing their checkpoint")
    for flag in ("build-dataset", "validate-dataset", "review", "offline", "live", "report"):
        group.add_argument("--" + flag, action="store_true")
    for flag in ("streaming", "resume", "include-pending", "cache", "force"):
        parser.add_argument("--" + flag, action="store_true")
    parser.add_argument("--category", choices=COUNTS)
    parser.add_argument("--provider", choices=PROVIDERS, default="auto")
    parser.add_argument("--checkpoint-name", help="Use a separate named checkpoint, including on resume")
    parser.add_argument("--limit", type=int)
    parser.add_argument("--delay", type=float, default=None)
    parser.add_argument("--retries", type=int, default=2)
    args = parser.parse_args()
    if args.streaming and not args.live:
        parser.error("Streaming requires --live")
    if (args.limit is not None and args.limit < 1 or not 0 <= args.retries <= 10
            or args.delay is not None and not 0 <= args.delay <= 86400):
        parser.error("Use positive limit, retries 0-10 and nonnegative finite delay up to 86400")
    os.chdir(ROOT)
    print("=" * 60, "THITTAM - GRAPH RAG EVALUATION", "=" * 60, sep="\n")
    if args.build_dataset:
        proposed = build()
        if DATASET.exists() and read(DATASET) != proposed and not args.force:
            parser.error("Existing dataset differs. Back up reviews before using --force.")
        save(DATASET, proposed)
        print("Built 50 pending references:", DATASET)
        return
    if args.rescore:
        data = read(args.rescore)
        data = dict(data, rows=[assess(row) for row in data["rows"]],
                    rescored_from=args.rescore.name)
        print("Offline rescore of", args.rescore.name, "(no API calls)")
    elif args.report:
        files = sorted(REPORTS.glob("evaluation_results_*.json"))
        if not files:
            parser.error("No saved results yet")
        data = read(files[-1])
    else:
        cases = read(DATASET)
        validate(cases)
        print("Dataset size:", len(cases), "Reviewed:", sum(c["review_status"] == "approved" for c in cases))
        if args.validate_dataset:
            print("Dataset valid.")
            return
        if args.review:
            return review(cases, DATASET)
        if args.category:
            cases = [c for c in cases if c["category"] == args.category]
        if not args.include_pending:
            cases.sort(key=lambda c: c["review_status"] != "approved")
        cases = cases[:args.limit]
        mode = "offline-fixture" if args.offline else ("live-streaming" if args.streaming else "live")
        print("Mode:", mode, "Provisional cases enabled:", args.include_pending)
        provider = "offline" if args.offline else args.provider
        print("Provider policy:", provider)
        checkpoint = args.checkpoint_name
        if args.live:
            checkpoint = provider + ("_" + checkpoint if checkpoint else "")
        options = dict(include_pending=args.include_pending, resume=args.resume,
                       checkpoint_name=checkpoint,
                       cache=args.cache, retries=args.retries, show=show,
                       delay=args.delay if args.delay is not None else (1 if args.live else 0))
        if not args.include_pending and all(c["review_status"] == "pending" for c in cases):
            print("No reviewed cases. Use --review or --include-pending for provisional checks.")
            model = "not loaded"
            rows = run(cases, None, REPORTS, mode, model, **options)
        else:
            with application(args.offline) as modules:
                pipeline = Pipeline(modules, args.offline, args.streaming, args.provider)
                model = pipeline.model
                print("Model:", model)
                rows = run(cases, pipeline, REPORTS, mode, model, **options)
        data = dict(mode=mode, model=model, provider=provider, rows=rows)
    protect(data)
    path = report(REPORTS, data)
    print("\nFINAL EVALUATION SUMMARY", data["mode"])
    for status in ("approved", "pending"):
        subset = [r for r in data["rows"] if r["review_status"] == status]
        if subset:
            print(status if status == "approved" else "pending / provisional")
            print(table(subset))
    print("Reports saved:", path)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        main()
    except KeyboardInterrupt:
        print("Cancelled.")
    except Exception as exc:
        sys.exit(f"Evaluation stopped ({type(exc).__name__}). Check dataset, options and configuration.")
