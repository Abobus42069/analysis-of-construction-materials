"""Загрузка документов и запись связей с материалами."""

from pathlib import Path

from .core import atomic_json, identity, read_json
from .documents import download, ingest


def collect_documents(
    report_path, root, max_documents=10, refresh=False, progress=None, *, downloader=None
):
    report = read_json(report_path)
    errors, ids = [], []
    for material in report["materials"]:
        for entry in material.get("documents", [])[:max_documents]:
            try:
                if progress:
                    progress("Документ производителя: " + entry["url"])
                data, retrieval = (downloader or download)(
                    entry["url"], root, "technonicol", refresh=refresh
                )
                doc = ingest(
                    data,
                    root,
                    entry["url"],
                    metadata={
                        "title": entry["title"],
                        "document_type": entry.get("document_type"),
                        "source_role": "manufacturer",
                    },
                    retrieval=retrieval,
                    progress=progress,
                )
                entry.update(download_status="saved", document_id=doc["id"])
                # A shared instruction can reference multiple materials, without overwriting associations.
                link_id = identity(material["material_id"], doc["id"])
                atomic_json(
                    Path(root) / "links" / (link_id + ".json"),
                    {
                        "id": link_id,
                        "material_id": material["material_id"],
                        "document_id": doc["id"],
                        "relation": "linked_by_manufacturer",
                        "review_status": "unreviewed",
                        "evidence": entry.get("evidence"),
                    },
                )
                ids.append(doc["id"])
            except Exception as exc:
                entry.update(download_status="error", error=type(exc).__name__ + ": " + str(exc))
                errors.append({"url": entry["url"], "error": entry["error"]})
    atomic_json(report_path, report)
    result = {"document_ids": sorted(set(ids)), "errors": errors}
    atomic_json(Path(root) / "manufacturer_documents_report.json", result)
    return result
