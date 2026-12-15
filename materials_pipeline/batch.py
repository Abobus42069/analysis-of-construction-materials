"""One-command, bounded collection. Per-run artifacts prevent stale results after failure."""

import uuid
from datetime import datetime, timezone
from functools import partial
from pathlib import Path

from .catalogue import DEFAULT_CATEGORY, CatalogueCollector, CatalogueConfig
from .core import SCHEMA_VERSION, atomic_json, now, read_json
from .documents import download
from .export import export_nlp
from .manufacturer_documents import collect_documents
from .network import request_with_retry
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
    parser.add_argument("--category", default=DEFAULT_CATEGORY)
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
    return CollectionRun(args).execute()


def log(message):
    print(message, flush=True)


class CollectionRun:
    """Пути, отчёт и состояние этапов одного запуска."""

    def __init__(self, args):
        self.args = args
        self.downloader = partial(
            request_with_retry,
            download,
            attempts=args.attempts,
            timeout=args.timeout,
            delay=args.delay,
        )
        self.base = args.out.resolve()
        self.run_id = (
            datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid.uuid4().hex[:8]
        )
        self.folder = self.base / "runs" / self.run_id
        self.folder.mkdir(parents=True, exist_ok=False)
        self.corpus = (args.root.resolve() / self.run_id) if args.root else self.folder / "corpus"
        self.materials_path = self.folder / "technonicol" / "materials.json"
        self.retail_path = self.folder / "domlenta" / "listings.json"
        self.report_path = self.folder / "run_report.json"
        self.report = {
            "run_id": self.run_id,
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
                "materials": str(self.materials_path),
                "retailer": str(self.retail_path),
                "corpus": str(self.corpus),
                "normative_search": str(self.folder / "normatives" / "search.json"),
                "nlp": str(self.folder / "nlp.jsonl"),
                "report": str(self.report_path),
            },
        }

    def save(self):
        atomic_json(self.report_path, self.report)
        atomic_json(
            self.base / "latest.json",
            {
                "run_id": self.run_id,
                "status": self.report["status"],
                "report": str(self.report_path),
                "outputs": self.report["outputs"],
            },
        )

    def phase(self, name, title, callback):
        log(title)
        entry = {"status": "running", "started_at": now()}
        self.report["phases"][name] = entry
        self.save()
        try:
            result = callback()
            entry["result"] = result
            errors = result.get("errors", []) if isinstance(result, dict) else []
            if isinstance(result, int) and result:
                errors = [{"error": "Stage returned nonzero exit code", "exit_code": result}]
            entry["status"] = "partial" if errors else "complete"
            self.report["errors"].extend({"phase": name, **error} for error in errors)
        except Exception as exc:
            entry.update(status="failed", error=type(exc).__name__ + ": " + str(exc))
            self.report["errors"].append({"phase": name, "error": entry["error"]})
        entry["finished_at"] = now()
        self.save()

    def execute(self):
        args = self.args
        self.save()
        log("Полный запуск: " + self.run_id)
        log("Результаты: " + str(self.folder))

        catalogue = CatalogueCollector(
            CatalogueConfig.from_args(args, out=self.materials_path.parent, max_pages=1)
        )
        self.phase(
            "technonicol",
            "[1/5] ТЕХНОНИКОЛЬ: одна страница категории и карточки",
            catalogue.collect,
        )
        if not self.materials_path.exists():
            atomic_json(
                self.materials_path,
                {
                    "schema_version": SCHEMA_VERSION,
                    "source": "www.tn.ru",
                    "category_url": args.category,
                    "materials": [],
                    "errors": [
                        {
                            "url": args.category,
                            "error": self.report["phases"]["technonicol"].get(
                                "error", "Manufacturer collection failed"
                            ),
                        }
                    ],
                },
            )
        self.phase(
            "domlenta",
            "[2/5] Дом Лента: одна страница категории",
            lambda: retailer_page(
                args.retailer_url,
                self.corpus,
                self.retail_path,
                args.limit,
                args.domlenta_html,
                args.domlenta_text,
                args.refresh,
                args.requested_city,
                downloader=self.downloader,
            ),
        )
        materials = read_json(self.materials_path)
        if materials.get("materials"):
            self.phase(
                "manufacturer_documents",
                "[3/5] Документы производителя: загрузка и извлечение текста",
                lambda: collect_documents(
                    self.materials_path,
                    self.corpus,
                    args.max_documents,
                    args.refresh,
                    progress=log,
                    downloader=self.downloader,
                ),
            )
        else:
            self.report["phases"]["manufacturer_documents"] = {
                "status": "skipped",
                "reason": "No collected materials",
            }
            self.save()
        self.phase(
            "normatives",
            "[4/5] Поиск тематических ГОСТ, СП, СанПиН и загрузка PDF",
            lambda: collect_normatives(
                args, materials, self.retail_path, self.corpus, self.folder, self.downloader
            ),
        )
        self.phase(
            "nlp_export",
            "[5/5] Общий экспорт для NLP",
            lambda: {
                "records": export_nlp(self.corpus, self.folder / "nlp.jsonl", self.materials_path)
            },
        )
        self.report["status"] = "partial" if self.report["errors"] else "complete"
        self.report["finished_at"] = now()
        self.save()
        log(
            "Готово"
            + (" с ограничениями" if self.report["status"] == "partial" else "")
            + ". Отчёт: "
            + str(self.report_path)
        )
        for name, entry in self.report["phases"].items():
            log("  " + name + ": " + entry["status"])
        for error in self.report["errors"]:
            log(f"  {error['phase']} {error.get('url', '')} — {error.get('error', 'Ошибка')}")
        count = self.report["phases"]["nlp_export"].get("result", {}).get("records")
        if count is not None:
            log(f"NLP: {count} записей. {self.folder / 'nlp.jsonl'}")
            if not count:
                log("Выгрузка пуста. Проверьте ошибки источников перед запуском NLP.")
        log("Указатель последнего запуска: " + str(self.base / "latest.json"))
        return self.report


def collect_normatives(args, materials, retail_path, corpus, folder, downloader):
    # Search context comes from this run only. Existing unrelated corpora cannot leak into selection.
    topic_parts = [args.query, materials.get("category_url", "")]
    mentioned = []
    for item in materials.get("materials", []):
        topic_parts.extend(
            [item.get("name", ""), item.get("category", ""), item.get("description") or ""]
        )
        mentioned.extend(ref["designation"] for ref in item.get("regulatory_references", []))
    if retail_path.exists():
        retail = read_json(retail_path)
        topic_parts.extend(item.get("name", "") for item in retail.get("listings", []))
    for path in (corpus / "documents").glob("*.json"):
        doc = read_json(path)
        if doc["kind"] == "manufacturer_document":
            mentioned.extend(ref["designation"] for ref in doc.get("regulatory_references", []))
    return search_and_collect(
        corpus,
        folder / "normatives" / "search.json",
        " ".join(topic_parts),
        mentioned,
        args.norm_limit,
        args.refresh,
        args.pdf_max_pages,
        log,
        downloader=downloader,
    )
