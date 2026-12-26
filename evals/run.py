"""Run offline intent accuracy evaluations and estimate cost per rescued shipment.

Usage:
    python -m evals.run --file data/conversations.jsonl --out evals/report.md
"""

import argparse
import asyncio
import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from app.agent.extract import extract_intent
from app.config import get_settings


def load_samples(path: Path) -> list[dict[str, Any]]:
    raw = path.read_text(encoding="utf-8").strip()
    if not raw:
        return []
    if path.suffix.lower() == ".jsonl":
        return [json.loads(line) for line in raw.splitlines() if line.strip()]
    data = json.loads(raw)
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        for key in ("samples", "items", "conversations", "data"):
            if isinstance(data.get(key), list):
                return data[key]
    raise ValueError(f"Unsupported eval dataset structure in {path}")


def _extract_sample_fields(sample: dict[str, Any], index: int) -> dict[str, Any]:
    text = str(sample.get("text") or sample.get("message") or "")
    expected = str(sample.get("expected_intent") or sample.get("intent") or "unclear").strip().lower()
    language = str(sample.get("language") or "en").strip().lower()
    reason = str(sample.get("reason_code") or sample.get("reason") or "unknown").strip().lower()
    split = sample.get("split")
    if not split:
        split = "tune" if index < 200 else "holdout"
    return {
        "id": sample.get("id", f"row-{index}"),
        "text": text,
        "expected": expected,
        "language": language,
        "reason": reason,
        "split": str(split),
    }


def _pct(correct: int, total: int) -> float:
    return round((correct / total) * 100.0, 1) if total > 0 else 0.0


async def evaluate_samples(
    samples: list[dict[str, Any]],
    *,
    use_llm: bool = False,
) -> dict[str, Any]:
    settings = get_settings()
    rows: list[dict[str, Any]] = []
    by_lang: dict[str, list[bool]] = defaultdict(list)
    by_reason: dict[str, list[bool]] = defaultdict(list)
    by_split: dict[str, list[bool]] = defaultdict(list)
    failures: list[dict[str, Any]] = []
    total_in_tokens = 0
    total_out_tokens = 0
    rescued = 0

    for idx, raw_sample in enumerate(samples):
        item = _extract_sample_fields(raw_sample, idx)
        if not item["text"]:
            continue
        predicted, usage = await extract_intent(
            item["text"],
            current_language=item["language"],
            reason_flow=item["reason"],
            api_key=settings.anthropic_api_key if use_llm else "",
            model=settings.llm_model,
            allow_llm=use_llm and bool(settings.anthropic_api_key),
        )
        ok = predicted.intent == item["expected"]
        rows.append({**item, "predicted": predicted.intent, "ok": ok, "source": predicted.source})
        by_lang[item["language"]].append(ok)
        by_reason[item["reason"]].append(ok)
        by_split[item["split"]].append(ok)
        total_in_tokens += usage.input_tokens
        total_out_tokens += usage.output_tokens
        if predicted.intent in {"reschedule", "address", "prepaid"} and ok:
            rescued += 1
        if not ok:
            failures.append(
                {
                    "id": item["id"],
                    "language": item["language"],
                    "reason": item["reason"],
                    "expected": item["expected"],
                    "predicted": predicted.intent,
                    "source": predicted.source,
                    "split": item["split"],
                    "text": item["text"][:120],
                }
            )

    total = len(rows)
    correct = sum(1 for r in rows if r["ok"])
    cost_usd = (
        (total_in_tokens / 1_000_000.0) * settings.llm_input_price_per_mtok
        + (total_out_tokens / 1_000_000.0) * settings.llm_output_price_per_mtok
    )
    cost_inr = cost_usd * settings.usd_inr_rate
    cost_per_rescued_inr = (cost_inr / rescued) if rescued > 0 else 0.0

    return {
        "total": total,
        "correct": correct,
        "accuracy": _pct(correct, total),
        "by_split": {k: {"correct": sum(v), "total": len(v), "accuracy": _pct(sum(v), len(v))} for k, v in sorted(by_split.items())},
        "by_language": {k: {"correct": sum(v), "total": len(v), "accuracy": _pct(sum(v), len(v))} for k, v in sorted(by_lang.items())},
        "by_reason": {k: {"correct": sum(v), "total": len(v), "accuracy": _pct(sum(v), len(v))} for k, v in sorted(by_reason.items())},
        "failures": failures[:20],
        "tokens": {"input": total_in_tokens, "output": total_out_tokens},
        "rescued": rescued,
        "cost_inr_total": round(cost_inr, 4),
        "cost_per_rescued_inr": round(cost_per_rescued_inr, 4),
        "pricing_note": (
            f"model={settings.llm_model}, input=${settings.llm_input_price_per_mtok}/Mtok, "
            f"output=${settings.llm_output_price_per_mtok}/Mtok, USD/INR={settings.usd_inr_rate}. "
            "Hosting and messaging fees are excluded."
        ),
    }


def render_report(result: dict[str, Any], source_file: str) -> str:
    lines = [
        "# NDR Rescue Evaluation Report",
        "",
        f"- **Source file:** `{source_file}`",
        f"- **Samples evaluated:** {result['total']}",
        f"- **Overall accuracy:** {result['accuracy']}% ({result['correct']}/{result['total']})",
        f"- **Input / output tokens:** {result['tokens']['input']} / {result['tokens']['output']}",
        f"- **Cost per rescued shipment (₹):** {result['cost_per_rescued_inr']}",
        f"- **Pricing basis:** {result['pricing_note']}",
        "",
        "## Accuracy by Split (tune vs holdout)",
        "",
        "| Split | Correct | Total | Accuracy |",
        "|---|---:|---:|---:|",
    ]
    for split, stats in result["by_split"].items():
        lines.append(f"| {split} | {stats['correct']} | {stats['total']} | {stats['accuracy']}% |")

    lines.extend(["", "## Accuracy by Language", "", "| Language | Correct | Total | Accuracy |", "|---|---:|---:|---:|"])
    for lang, stats in result["by_language"].items():
        lines.append(f"| {lang} | {stats['correct']} | {stats['total']} | {stats['accuracy']}% |")

    lines.extend(["", "## Accuracy by Reason", "", "| Reason | Correct | Total | Accuracy |", "|---|---:|---:|---:|"])
    for reason, stats in result["by_reason"].items():
        lines.append(f"| {reason} | {stats['correct']} | {stats['total']} | {stats['accuracy']}% |")

    lines.extend(["", "## Worst Failures (up to 20)", ""])
    if not result["failures"]:
        lines.append("No failures recorded.")
    else:
        lines.extend(["| ID | Lang | Reason | Expected | Predicted | Text |", "|---|---|---|---|---|---|"])
        for f in result["failures"]:
            safe_text = f["text"].replace("|", "\\|").replace("\n", " ")
            lines.append(
                f"| {f['id']} | {f['language']} | {f['reason']} | {f['expected']} | {f['predicted']} | {safe_text} |"
            )
    lines.append("")
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run NDR Rescue intent evaluations.")
    parser.add_argument("--file", required=True, help="Path to JSON or JSONL evaluation dataset")
    parser.add_argument("--out", default="evals/report.md", help="Output markdown report path")
    parser.add_argument("--use-llm", action="store_true", help="Enable LLM fallback calls")
    args = parser.parse_args()

    src = Path(args.file)
    samples = load_samples(src)
    result = asyncio.run(evaluate_samples(samples, use_llm=args.use_llm))
    report = render_report(result, str(src))
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(report, encoding="utf-8")
    print(f"Wrote eval report to {out_path} ({result['accuracy']}% on {result['total']} samples)")


if __name__ == "__main__":
    main()
