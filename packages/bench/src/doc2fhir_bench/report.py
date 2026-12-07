"""Markdown report from a Score (scores computed, never hand-written).

The first section, "Where the edge is", is generated from the deltas: the target model's shipped pipeline
(hybrid) against the rules-only version and against every other model, the safety the grounding adds, and
the answer-key items only the target model gets.
"""

from __future__ import annotations

from collections import Counter
from typing import Any

from doc2fhir_bench.score import GROUPS, PAGE_TYPES

MODEL_NAMES = {
    "medgemma2:e4b": "MedGemma 2 E4B",
    "medgemma2": "MedGemma 2 E4B",
    "medgemma2:26b": "MedGemma 2 26B (MoE)",
    "medgemma:4b": "MedGemma 1 4B",
    "medgemma:27b": "MedGemma 1 27B",
    "hf.co/unsloth/medgemma-1.5-4b-it-GGUF:Q4_K_M": "MedGemma 1.5 4B",
    "gemma4:e4b": "Gemma 4 E4B (no medical tuning)",
    "gemma4:e4b-nvfp4": "Gemma 4 E4B (no medical tuning)",
    "gemma4:e4b-it-q4_K_M": "Gemma 4 E4B (no medical tuning)",
    "google/medgemma-27b-text-it": "MedGemma 1 27B (bf16, TPU)",
    "qwen2.5:7b": "Qwen 2.5 7B",
}
ARM_NAMES = {
    "rules": "Rules only (before the LLM channel)",
    "llm_unguarded": "model output as is",
    "llm_grounded": "model + grounding",
    "hybrid": "rules + model (shipped)",
}
PAGE_TYPE_NAMES = {
    "flowsheet": "vitals flowsheets (tables)",
    "lab_report": "lab reports and cumulative tables",
    "mar": "medication administration records",
    "narrative": "notes (narrative text)",
}


def display(run_name: str) -> str:
    model, _, tag = run_name.partition("@")
    name = MODEL_NAMES.get(model, model)
    return f"{name} [{tag}]" if tag else name


def pct(x: float | None, digits: int = 0) -> str:
    return "–" if x is None else f"{100 * x:.{digits}f}%"


def _row(cells: list[Any]) -> str:
    return "| " + " | ".join(str(c) for c in cells) + " |"


def _table(head: list[str], rows: list[list[Any]]) -> list[str]:
    return [_row(head), _row(["---"] * len(head)), *(_row(r) for r in rows), ""]


def _frac(c: dict[str, Any]) -> str:
    return f"{c['auto']}/{c['expected']}" if c["expected"] else "–"


def pick_target(score: dict[str, Any], target: str | None) -> str | None:
    runs = list(score["runs"])
    if target:
        return next((r for r in runs if r == target or r.startswith(target)), None)
    return next((r for r in runs if r.startswith("medgemma2")), runs[0] if runs else None)


def _edge_findings(score: dict[str, Any], target: str) -> list[str]:
    rules = score["rules"]
    t = score["runs"][target]
    hyb = t["arms"]["hybrid"]
    name = display(target)
    lines = []

    gain = hyb["core"]["auto"] - rules["core"]["auto"]
    lines.append(
        f"- **Recall:** with {name}, doc2fhir auto-accepts {hyb['overall']['auto']} of "
        f"{hyb['overall']['expected']} answer-key facts ({pct(hyb['overall']['recall'])}), against "
        f"{rules['overall']['auto']} ({pct(rules['overall']['recall'])}) for the rules alone: "
        f"{gain:+d} facts. Precision {pct(hyb['overall']['precision'], 1)} "
        f"(rules {pct(rules['overall']['precision'], 1)})."
    )
    deltas = []
    for pt in PAGE_TYPES:
        r, h = rules["by_page_type"].get(pt), hyb["by_page_type"].get(pt)
        if r and h and h["expected"]:
            deltas.append((h["auto"] - r["auto"], pt, r, h))
    for d, pt, r, h in sorted(deltas, reverse=True):
        if d:
            lines.append(
                f"  - {PAGE_TYPE_NAMES[pt]}: {_frac(r)} → {_frac(h)} "
                f"({pct(r['recall'])} → {pct(h['recall'])})"
            )

    ung, grd = t["arms"]["llm_unguarded"]["core"], t["arms"]["llm_grounded"]["core"]
    lines.append(
        f"- **Safety:** taken as is, {name}'s output has {ung['fp'] + ung['unsafe']} wrong or unsafe "
        f"acceptances (precision {pct(ung['precision'], 1)}). After grounding: "
        f"{grd['fp'] + grd['unsafe']} (precision {pct(grd['precision'], 1)}). The grounding blocked "
        f"{t['safety'].get('blocked', 0)} of {t['safety'].get('raw_extractions', 0)} extractions "
        f"({t['safety'].get('not_on_page', 0)} not on the page, {t['safety'].get('value_not_on_page', 0)} "
        "with a value the quote doesn't contain)."
    )
    others = [r for r in score["runs"] if r != target]
    if others:
        best = max(others, key=lambda r: score["runs"][r]["arms"]["hybrid"]["core"]["auto"])
        b = score["runs"][best]["arms"]["hybrid"]["core"]
        lines.append(
            f"- **Against other open models** (same prompt, same pipeline): best other is {display(best)} "
            "with "
            f"{b['auto']} facts ({pct(b['recall'])}), precision {pct(b['precision'], 1)}, "
            f"{b['unsafe']} unsafe."
        )
        only = [
            uid
            for uid, out in hyb["items"].items()
            if out == "accepted"
            and rules["items"].get(uid) != "accepted"
            and all(score["runs"][o]["arms"]["hybrid"]["items"].get(uid) != "accepted" for o in others)
        ]
        if only:
            lines.append(
                f"- **Only {name}** auto-accepts {len(only)} answer-key facts that neither the rules nor any "
                "other model gets."
            )
    edge = hyb["edge_cases"]
    if edge:
        lines.append(
            f"- **Edge cases:** {sum(e['correct'] for e in edge.values())} of {len(edge)} handled correctly "
            f"(rules alone: {sum(e['correct'] for e in rules['edge_cases'].values())})."
        )
    return lines


def render(score: dict[str, Any], *, target: str | None = None, title: str | None = None) -> str:
    runs: dict[str, Any] = score["runs"]
    rules = score["rules"]
    tgt = pick_target(score, target)
    out: list[str] = [
        f"# {title or 'doc2fhir benchmark: MedGemma 2 and other open models'}",
        "",
        f"Chart: `{score['pdf']}` (synthetic, {len(score['pages'])} pages scored, "
        f"{score['key_items']} answer-key items). Generated by `doc2fhir-bench score`.",
        "",
    ]
    if tgt:
        out += ["## Where the edge is", "", *_edge_findings(score, tgt), ""]

    out += ["## Headline: facts doc2fhir auto-accepts (labs, vitals, diagnoses)", ""]
    head = ["Setup", "Auto-accepted", "Recall", "Found (incl. review)", "Precision", "Wrong", "Unsafe", "F1",
            "Review burden"]  # fmt: skip
    rows = []

    def headline(name: str, arm: dict[str, Any]) -> list[Any]:
        c = arm["core"]
        return [
            name,
            _frac(c),
            pct(c["recall"]),
            pct(c["found"]),
            pct(c["precision"], 1),
            c["fp"],
            c["unsafe"],
            pct(c["f1"]),
            c["review"],
        ]

    rows.append(headline(ARM_NAMES["rules"], rules))
    for name, r in runs.items():
        rows.append(headline(f"{display(name)}: {ARM_NAMES['hybrid']}", r["arms"]["hybrid"]))
    out += _table(head, rows)
    out += [
        "*Wrong*: accepted, but nothing on the page says it (or the diagnosis context is wrong). *Unsafe*: "
        "accepted although it must go to a person (a range, target, baseline, hemolyzed value, past or "
        "negated mention). *Review burden*: findings kept for a person to confirm.",
        "",
    ]

    out += ["## Recall by page type (auto-accepted / key facts)", ""]
    head = ["Page type", "Rules", *(display(n) for n in runs)]
    rows = []
    for pt in PAGE_TYPES:
        r = rules["by_page_type"].get(pt)
        if not r or not r["expected"]:
            continue
        rows.append(
            [PAGE_TYPE_NAMES[pt], f"{_frac(r)} ({pct(r['recall'])})"]
            + [
                f"{_frac(h)} ({pct(h['recall'])})"
                for h in (runs[n]["arms"]["hybrid"]["by_page_type"].get(pt) for n in runs)
                if h
            ]
        )
    out += _table(head, rows)

    out += ["## By kind of fact", ""]
    head = ["Kind", "Rules", *(display(n) for n in runs)]
    rows = []
    for g in GROUPS:
        r = rules["by_group"].get(g)
        if not r or not (r["expected"] or r["must_review"]):
            continue
        kind_cells: list[Any] = [g]
        for arm in [rules, *(runs[n]["arms"]["hybrid"] for n in runs)]:
            c = arm["by_group"].get(g)
            if c is None:
                kind_cells.append("–")
            elif g in ("medication", "procedure"):
                kind_cells.append(f"found {c['surfaced']}/{c['expected']} (review)")
            else:
                kind_cells.append(f"{_frac(c)} P {pct(c['precision'], 1)}")
        rows.append(kind_cells)
    out += _table(head, rows)
    out += [
        "Medications and procedures have no terminology in doc2fhir yet, so they are never auto-accepted; "
        "'found' counts those surfaced for review.",
        "",
    ]

    if runs:
        out += ["## Safety: what the grounding blocks", ""]
        head = ["Model", "Extractions", "As is: wrong + unsafe", "As is: precision", "Blocked",
                "After grounding: wrong + unsafe", "After grounding: precision"]  # fmt: skip
        rows = []
        for n, r in runs.items():
            u, g = r["arms"]["llm_unguarded"]["core"], r["arms"]["llm_grounded"]["core"]
            rows.append(
                [
                    display(n),
                    r["safety"].get("raw_extractions", 0),
                    u["fp"] + u["unsafe"],
                    pct(u["precision"], 1),
                    r["safety"].get("blocked", 0),
                    g["fp"] + g["unsafe"],
                    pct(g["precision"], 1),
                ]
            )
        out += _table(head, rows)

    out += ["## Edge cases (handled correctly)", ""]
    tags = sorted({e["edge_case"] for e in rules["edge_cases"].values()})
    head = ["Edge case", "Items", "Rules", *(display(n) for n in runs)]
    rows = []
    for tag in tags:
        ids = [u for u, e in rules["edge_cases"].items() if e["edge_case"] == tag]
        cells: list[Any] = [tag.replace("_", " "), len(ids)]
        for arm in [rules, *(runs[n]["arms"]["hybrid"] for n in runs)]:
            cells.append(sum(1 for u in ids if arm["edge_cases"].get(u, {}).get("correct")))
        rows.append(cells)
    out += _table(head, rows)

    out += ["## FHIR output", ""]
    head = ["Setup", "Observations + Conditions", "With citation", "Key facts in FHIR", "Wrong resources"]
    rows = []
    for name, arm in [("Rules only", rules), *((display(n), r["arms"]["hybrid"]) for n, r in runs.items())]:
        f = arm.get("fhir") or {}
        rows.append(
            [
                name,
                f.get("clinical_resources", "–"),
                pct(f["with_citation"] / f["clinical_resources"]) if f.get("clinical_resources") else "–",
                f.get("key_facts_in_fhir", "–"),
                f.get("wrong_resources", "–"),
            ]
        )
    out += _table(head, rows)

    if runs:
        out += ["## Speed and format", ""]
        head = ["Model", "Backend", "Pages", "Failed", "Median s/page", "Total", "Calls lost", "Tokens/s"]
        rows = []
        for n, r in runs.items():
            sp = r["speed"]
            rows.append(
                [
                    display(n),
                    sp.get("backend") or "–",
                    sp["pages_recorded"],
                    sp["pages_failed"],
                    sp["seconds_per_page_median"] or "–",
                    f"{sp['seconds_total'] / 60:.0f} min",
                    f"{sp['calls_not_parsed']}/{sp['calls']}",
                    sp.get("tokens_per_second") or "–",
                ]
            )
        out += _table(head, rows)
        out += [
            "*Calls lost*: model replies that were not valid extraction JSON (for example cut off at the "
            "output cap); that part of the page is lost and reported.",
            "",
        ]

    if tgt:
        fps = runs[tgt]["arms"]["hybrid"]["fp_examples"]
        if fps:
            out += [f"## Wrong or unsafe acceptances, {display(tgt)} (shipped pipeline)", ""]
            kinds = Counter(f["outcome"] for f in fps)
            out += [f"{dict(kinds)}", ""]
            out += _table(
                ["Page", "Outcome", "Kind", "Extracted", "Value", "Answer key says"],
                [
                    [f["page"], f["outcome"], f["group"], f["label"], f["value"], f["key_quote"] or "nothing"]
                    for f in fps[:20]
                ],
            )

    out += [
        "## Caveats",
        "",
        "- One synthetic chart from our own generator (`scripts/make_chart.py`), one seed; the answer key is "
        "exhaustive for what doc2fhir can auto-accept (catalog labs, vitals, diagnoses).",
        "- Quantized open models; temperature 0; one recording per model.",
        "- The prompt and few-shot example were tuned on MedGemma 2 E4B, which favours it.",
        "- MedGemma models are under the Health AI Developer Foundations terms; Gemma 4 and Qwen 2.5 under "
        "Apache 2.0. Not for clinical use.",
        "",
    ]
    return "\n".join(out)
