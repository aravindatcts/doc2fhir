"""Record the LLM channel's raw output for each page of a PDF, once per model, so scoring is replayed offline.

Layout: <runs root>/<model slug>[@<tag>]/<pdf stem>/
    meta.json        model, config, backend label, server info, one entry per recording session
    page-NNN.json    raw extractions (as LangExtract returned them, before our grounding), per-call stats
                     (seconds, tokens, raw reply), seconds for the page, or the failure

Recording is resumable: pages that already have a file are skipped, so a run cut off by a session limit
(Kaggle, laptop sleep) continues where it stopped. A failed page is written with `failed` set and is retried
only with `retry_failed=True`.
"""

from __future__ import annotations

import json
import platform
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from doc2fhir_extract import rules
from doc2fhir_extract.llm import CallStat, LangExtractRunner, LLMConfig, RawExtraction, ground_raw_extractions
from doc2fhir_extract.llm_report import page_summary
from doc2fhir_extract.pdf import PageText, load_pdf
from doc2fhir_extract.progress import Progress, format_duration, no_progress
from doc2fhir_extract.reconcile import reconcile_page

RUN_FORMAT = 1


class Runner(Protocol):
    calls: list[CallStat]

    def __call__(self, page_text: str) -> list[RawExtraction]: ...


RunnerFactory = Callable[[LLMConfig], Runner]


def _default_runner(cfg: LLMConfig) -> Runner:
    return LangExtractRunner(cfg)


@dataclass
class PageRecord:
    page: int
    seconds: float
    raws: list[dict[str, Any]] = field(default_factory=list)
    calls: list[dict[str, Any]] = field(default_factory=list)
    failed: str | None = None

    def raw_extractions(self) -> list[RawExtraction]:
        return [RawExtraction(**r) for r in self.raws]

    @staticmethod
    def load(path: Path) -> PageRecord:
        return PageRecord(**json.loads(path.read_text()))


@dataclass
class Run:
    """A recorded run: one model on one PDF."""

    path: Path
    meta: dict[str, Any]
    pages: dict[int, PageRecord]

    @property
    def model(self) -> str:
        return str(self.meta["model"])

    @property
    def name(self) -> str:
        """Run id: model tag, plus @tag when the run was recorded with one."""
        tag = self.meta.get("tag")
        return f"{self.model}@{tag}" if tag else self.model


def model_slug(model: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", model).strip("_")


def run_dir(root: Path, model: str, pdf: Path, tag: str | None = None) -> Path:
    return root / (model_slug(model) + (f"@{model_slug(tag)}" if tag else "")) / pdf.stem


def page_file(out: Path, page: int) -> Path:
    return out / f"page-{page:03d}.json"


def load_run(path: Path) -> Run:
    meta = json.loads((path / "meta.json").read_text())
    pages = {rec.page: rec for rec in (PageRecord.load(f) for f in sorted(path.glob("page-*.json")))}
    return Run(path, meta, pages)


def find_runs(root: Path, pdf: Path) -> list[Run]:
    """Every run under `root` recorded for this PDF (matched by the PDF's file stem)."""
    return [load_run(p.parent) for p in sorted(root.glob(f"*/{pdf.stem}/meta.json"))]


def _http_json(url: str, body: dict[str, Any] | None = None, timeout: int = 10) -> Any:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise ValueError(f"Unsupported URL scheme (expected http/https): {url!r}")
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})  # noqa: S310
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
        return json.loads(resp.read())


def server_info(cfg: LLMConfig) -> dict[str, Any]:
    """What the server says about the model (digest, quantization) and what else it has loaded.

    Raises SystemExit if the model is not available, so a long run never starts against a missing model."""
    if cfg.provider == "openai":
        base = (cfg.base_url or "").rstrip("/")
        try:
            models = _http_json(f"{base}/models")
        except (urllib.error.URLError, OSError) as exc:
            raise SystemExit(f"cannot reach the OpenAI-compatible server at {base}: {exc}") from exc
        ids = [m.get("id") for m in models.get("data", [])]
        if cfg.model not in ids:
            raise SystemExit(f"{cfg.model} is not served at {base} (serving: {ids})")
        return {"provider": "openai", "base_url": base, "served_models": ids}
    url = cfg.ollama_url.rstrip("/")
    try:
        show = _http_json(f"{url}/api/show", {"model": cfg.model})
    except urllib.error.HTTPError as exc:
        raise SystemExit(
            f"{cfg.model} is not available in Ollama at {url}; run: ollama pull {cfg.model}"
        ) from exc
    except (urllib.error.URLError, OSError) as exc:
        raise SystemExit(f"cannot reach Ollama at {url}: {exc}") from exc
    try:
        loaded = [m.get("name") for m in _http_json(f"{url}/api/ps").get("models", [])]
    except (urllib.error.URLError, OSError):
        loaded = None
    return {
        "provider": "ollama",
        "ollama_url": url,
        "details": show.get("details", {}),
        "digest": show.get("digest") or show.get("modified_at"),
        "loaded_at_start": loaded,  # other models in memory skew timings (shared Ollama)
    }


def _write_json(path: Path, data: Any) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
    tmp.replace(path)


def _record_page(runner: Runner, page: PageText) -> PageRecord:
    calls_before = len(runner.calls)
    t0 = time.perf_counter()
    try:
        raws = runner(page.text)
    except Exception as exc:  # noqa: BLE001 - recorded as a failed page; the run goes on
        return PageRecord(
            page.page_number,
            round(time.perf_counter() - t0, 2),
            calls=[asdict(c) for c in runner.calls[calls_before:]],
            failed=f"{type(exc).__name__}: {str(exc)[:300]}",
        )
    return PageRecord(
        page.page_number,
        round(time.perf_counter() - t0, 2),
        raws=[asdict(r) for r in raws],
        calls=[asdict(c) for c in runner.calls[calls_before:]],
    )


def record(
    pdf: Path,
    cfg: LLMConfig,
    *,
    root: Path,
    pages: Sequence[int] | None = None,
    workers: int = 1,
    tag: str | None = None,
    backend: str = "",
    retry_failed: bool = False,
    make_runner: RunnerFactory = _default_runner,
    check_server: bool = True,
    say: Progress = no_progress,
) -> Path:
    """Record the model's raw output for each page. Returns the run directory."""
    loaded = load_pdf(pdf)
    out = run_dir(root, cfg.model, pdf, tag)
    out.mkdir(parents=True, exist_ok=True)
    info = server_info(cfg) if check_server else {}

    meta_path = out / "meta.json"
    meta: dict[str, Any] = (
        json.loads(meta_path.read_text())
        if meta_path.exists()
        else {
            "format": RUN_FORMAT,
            "model": cfg.model,
            "tag": tag,
            "pdf": pdf.name,
            "document_id": loaded.source.document_id,
            "page_count": len(loaded.pages),
            "config": asdict(cfg),
            "sessions": [],
        }
    )
    if meta["document_id"] != loaded.source.document_id:
        raise SystemExit(f"{out} was recorded from a different PDF (document_id differs); use another --tag")
    meta["sessions"].append(
        {
            "started": datetime.now(UTC).isoformat(timespec="seconds"),
            "backend": backend,
            "host": f"{platform.system()} {platform.machine()}",
            "workers": workers,
            "server": info,
        }
    )
    _write_json(meta_path, meta)

    by_number = {p.page_number: p for p in loaded.pages}
    missing = [n for n in pages or [] if n not in by_number]
    if missing:
        raise SystemExit(f"{pdf.name} has {len(loaded.pages)} pages; no page {missing}")
    wanted = [by_number[n] for n in pages] if pages else list(loaded.pages)

    def done(n: int) -> bool:
        f = page_file(out, n)
        return f.exists() and not (retry_failed and PageRecord.load(f).failed)

    todo = [p for p in wanted if p.has_text_layer and p.text.strip() and not done(p.page_number)]
    say(
        f"{cfg.model} on {pdf.name}: {len(todo)} pages to record"
        + (f" ({len(wanted) - len(todo)} already done or without text)" if len(todo) < len(wanted) else "")
        + (f", {workers} at a time" if workers > 1 else "")
    )

    local = threading.local()
    runners: list[Runner] = []
    lock = threading.Lock()
    t_start = time.perf_counter()
    finished = 0

    def work(page: PageText) -> None:
        nonlocal finished
        runner = getattr(local, "runner", None)
        if runner is None:
            runner = make_runner(cfg)
            local.runner = runner
            with lock:
                runners.append(runner)
        rec = _record_page(runner, page)
        _write_json(page_file(out, page.page_number), asdict(rec))
        with lock:
            finished += 1
            head = f"page {page.page_number} ({finished}/{len(todo)}): {format_duration(rec.seconds)}"
            if rec.failed:
                say(f"{head}, FAILED {rec.failed}")
                return
            raws = rec.raw_extractions()
            llm_f, llm_i = ground_raw_extractions(document_id=loaded.source.document_id, page=page, raws=raws)
            rule_f, _ = rules.extract_page(document_id=loaded.source.document_id, page=page)
            lost = sum(1 for c in rec.calls if not c["parsed"])
            say(head + (f", {lost} of {len(rec.calls)} calls lost" if lost else ""))
            for line in page_summary(raws, llm_f, llm_i, reconcile_page(rule_f, llm_f)):
                say(line)

    try:
        if workers <= 1:
            for page in todo:
                work(page)
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                list(pool.map(work, todo))
    finally:
        unload = getattr(runners[0], "unload", None) if runners else None
        if cfg.unload_after and callable(unload):
            say(f"unloading {cfg.model}")
            try:
                unload()
            except Exception as exc:  # noqa: BLE001 - recording is saved; unloading is best effort
                say(f"could not unload {cfg.model}: {exc}")
    say(f"recorded {finished} pages in {format_duration(time.perf_counter() - t_start)} -> {out}")
    return out


def determinism(a: Run, b: Run) -> dict[str, Any]:
    """Pages recorded in both runs, and those whose raw extractions differ (temperature 0 should agree)."""
    common = sorted(set(a.pages) & set(b.pages))
    differ = [
        n
        for n in common
        if sorted(json.dumps(r, sort_keys=True) for r in a.pages[n].raws)
        != sorted(json.dumps(r, sort_keys=True) for r in b.pages[n].raws)
    ]
    return {"pages_compared": common, "pages_differing": differ}
