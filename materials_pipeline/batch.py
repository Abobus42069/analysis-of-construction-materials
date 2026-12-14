"""One-command, bounded collection. Per-run artifacts prevent stale results after failure."""

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .core import atomic_json, now
from .export import export_nlp
from .normative_search import search_and_collect
from .retailers import DEFAULT_DOMLENTA
from .retailers import collect_page as retailer_page


def add_arguments(parser):
    parser.description = "Единый сбор: одна страница категории каждого магазина/производителя, документы и кандидаты нормативов."
    parser.epilog = "Отдельные режимы: python parser.py --source technonicol; --source domlenta; --source normative."
    parser.add_argument(
        "--out",
        type=Path,
        default=Path("output/combined"),
        help="Base directory; every run gets an isolated subdirectory",
    )
    parser.add_argument(
        "--root",
        type=Path,
        help="Optional corpus base directory; a run-specific subdirectory is created",
    )
    parser.add_argument("--category", default="https://www.tn.ru/catalogue/montazhnye-peny/")
    parser.add_argument("--retailer-url", default=DEFAULT_DOMLENTA)
    parser.add_argument(
        "--limit",
        type=int,
        default=5,
        help="Maximum products per source on the first category page",
    )
    parser.add_argument("--agents", type=int, default=2)
    parser.add_argument("--delay", type=float, default=2)
    parser.add_argument("--timeout", type=float, default=30)
    parser.add_argument("--task-timeout", type=float, default=90)
    parser.add_argument("--attempts", type=int, default=2)
    parser.add_argument(
        "--max-documents", type=int, default=3, help="Manufacturer PDFs per material"
    )
    parser.add_argument(
        "--norm-limit", type=int, default=3, help="Maximum topical normative candidates to download"
    )
    parser.add_argument("--pdf-max-pages", type=int, default=1500)
    parser.add_argument("--query", default="", help="Extra topic words for normative selection")
    parser.add_argument("--requested-city")
    inputs = parser.add_mutually_exclusive_group()
    inputs.add_argument(
        "--domlenta-html", type=Path, help="Explicit local source instead of live retailer request"
    )
    inputs.add_argument(
        "--domlenta-text", type=Path, help="Explicit local source instead of live retailer request"
    )
    parser.add_argument("--refresh", action="store_true")
    return parser


def run(args):
    if (
        min(
            args.limit,
            args.agents,
            args.attempts,
            args.max_documents,
            args.norm_limit,
            args.pdf_max_pages,
        )
        < 1
    ):
        raise ValueError("All integer limits must be positive")
    if args.delay < 1 or args.timeout <= 0 or args.task_timeout <= args.timeout:
        raise ValueError("delay >= 1; task-timeout must exceed positive timeout")
    base = args.out.resolve()
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
    folder = base / "runs" / run_id
    folder.mkdir(parents=True, exist_ok=False)
    corpus = (args.root.resolve() / run_id) if args.root else folder / "corpus"
    materials_path = folder / "technonicol" / "materials.json"
    retail_path = folder / "domlenta" / "listings.json"
    report_path = folder / "run_report.json"
    report = {
        "run_id": run_id,
        "started_at": now(),
        "status": "running",
        "phases": {},
        "errors": [],
        "limits": {
            "category_pages_per_source": 1,
            "products_per_source": args.limit,
            "manufacturer_pdfs_per_material": args.max_documents,
            "normative_documents": args.norm_limit,
            "pdf_max_pages": args.pdf_max_pages,
        },
        "outputs": {
            "materials": str(materials_path),
            "retailer": str(retail_path),
            "corpus": str(corpus),
            "normative_search": str(folder / "normatives" / "search.json"),
            "nlp": str(folder / "nlp.jsonl"),
            "report": str(report_path),
        },
    }

    def save():
        atomic_json(report_path, report)
        atomic_json(
            base / "latest.json",
            {
                "run_id": run_id,
                "status": report["status"],
                "report": str(report_path),
                "outputs": report["outputs"],
            },
        )

    def log(message):
        print(message, flush=True)

    def phase(name, title, callback):
        log(title)
        entry = {"status": "running", "started_at": now()}
        report["phases"][name] = entry
        save()
        try:
            result = callback()
            entry["result"] = result
            errors = result.get("errors", []) if isinstance(result, dict) else []
            if isinstance(result, int) and result:
                errors = [{"error": "Stage returned nonzero exit code", "exit_code": result}]
            entry["status"] = "partial" if errors else "complete"
            report["errors"].extend({"phase": name, **error} for error in errors)
        except Exception as exc:
            entry.update(status="failed", error=type(exc).__name__ + ": " + str(exc))
            report["errors"].append({"phase": name, "error": entry["error"]})
        entry["finished_at"] = now()
        save()

    save()
    log("Полный запуск: " + run_id)
    log("Результаты: " + str(folder))

    def catalogue():
        import parser as manufacturer

        return manufacturer.main(
            [
                "--source",
                "technonicol",
                "--category",
                args.category,
                "--max-pages",
                "1",
                "--limit",
                str(args.limit),
                "--agents",
                str(args.agents),
                "--delay",
                str(args.delay),
                "--timeout",
                str(args.timeout),
                "--task-timeout",
                str(args.task_timeout),
                "--attempts",
                str(args.attempts),
                "--out",
                str(materials_path.parent),
            ]
            + (["--refresh"] if args.refresh else [])
        )

    phase("technonicol", "[1/5] ТЕХНОНИКОЛЬ: одна страница категории и карточки", catalogue)
    if not materials_path.exists():
        atomic_json(
            materials_path,
            {
                "schema_version": "2.0",
                "source": "www.tn.ru",
                "category_url": args.category,
                "materials": [],
                "errors": [{"error": "Manufacturer collection failed"}],
            },
        )
    phase(
        "domlenta",
        "[2/5] Дом Лента: одна страница категории",
        lambda: retailer_page(
            args.retailer_url,
            corpus,
            retail_path,
            args.limit,
            args.domlenta_html,
            args.domlenta_text,
            args.refresh,
            args.requested_city,
        ),
    )
    materials = json.loads(materials_path.read_text(encoding="utf-8"))
    if materials.get("materials"):
        from .cli import collect_documents

        phase(
            "manufacturer_documents",
            "[3/5] Документы производителя: загрузка и извлечение текста",
            lambda: collect_documents(
                materials_path, corpus, args.max_documents, args.refresh, progress=log
            ),
        )
    else:
        report["phases"]["manufacturer_documents"] = {
            "status": "skipped",
            "reason": "No collected materials",
        }
        save()
    # Search context comes from this run only. Existing unrelated corpora cannot leak into selection.
    topic_parts = [args.query, materials.get("category_url", "")]
    mentioned = []
    for item in materials.get("materials", []):
        topic_parts.extend(
            [item.get("name", ""), item.get("category", ""), item.get("description") or ""]
        )
        mentioned.extend(ref["designation"] for ref in item.get("regulatory_references", []))
    if retail_path.exists():
        retail = json.loads(retail_path.read_text(encoding="utf-8"))
        topic_parts.extend(item.get("name", "") for item in retail.get("listings", []))
    for path in (corpus / "documents").glob("*.json"):
        doc = json.loads(path.read_text(encoding="utf-8"))
        if doc["kind"] == "manufacturer_document":
            mentioned.extend(ref["designation"] for ref in doc.get("regulatory_references", []))
    phase(
        "normatives",
        "[4/5] Поиск тематических ГОСТ, СП, СанПиН и загрузка PDF",
        lambda: search_and_collect(
            corpus,
            folder / "normatives" / "search.json",
            " ".join(topic_parts),
            mentioned,
            args.norm_limit,
            args.refresh,
            args.pdf_max_pages,
            log,
        ),
    )
    phase(
        "nlp_export",
        "[5/5] Общий экспорт для NLP",
        lambda: {"records": export_nlp(corpus, folder / "nlp.jsonl", materials_path)},
    )
    report["status"] = "partial" if report["errors"] else "complete"
    report["finished_at"] = now()
    save()
    log(
        "Готово"
        + (" с ограничениями" if report["status"] == "partial" else "")
        + ". Отчёт: "
        + str(report_path)
    )
    for name, entry in report["phases"].items():
        log("  " + name + ": " + entry["status"])
    log("NLP: " + str(folder / "nlp.jsonl"))
    log("Указатель последнего запуска: " + str(base / "latest.json"))
    return report
