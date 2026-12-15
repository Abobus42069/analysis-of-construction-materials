"""Discover PDF links on one explicit source page; no recursive crawling."""

from urllib.parse import urljoin, urlsplit

from lxml import html

from .core import atomic_json, clean, digest, evidence, now, references
from .documents import SOURCE_HOSTS, checked_url, download, ingest

DEFAULT_GOST_PAGE = "https://nav.tn.ru/documents/regulatory/ast_gost_30244_94/"


def discover_pdfs(data, url, source, match=None):
    checked_url(url, SOURCE_HOSTS[source])
    tree = html.fromstring(data, parser=html.HTMLParser(encoding="utf-8"))
    heading = clean(" ".join(tree.xpath("//h1//text()")))
    sha = digest(data)
    found = {}
    for node in tree.xpath("//*[@href or @data-href or @src or @data]"):
        for attribute in ["href", "data-href", "src", "data"]:
            raw = node.get(attribute)
            if not raw:
                continue
            link = urljoin(url, raw)
            if not urlsplit(link).path.lower().endswith(".pdf"):
                continue
            title = clean(node.text_content()) or heading
            if match and match.casefold() not in (title + " " + link).casefold():
                continue
            origin = evidence(url, sha, tree.getroottree().getpath(node), title)
            try:
                checked_url(link, SOURCE_HOSTS[source])
                status = "allowed"
                error = None
            except ValueError as exc:
                status = "outside_source"
                error = str(exc)
            found.setdefault(
                link,
                {
                    "url": link,
                    "title": title,
                    "access_status": status,
                    "error": error,
                    "evidence": origin,
                },
            )
    return heading, list(found.values())


def collect_page(
    url,
    source,
    root,
    out,
    match=None,
    max_documents=1,
    refresh=False,
    max_pages=1500,
    progress=None,
    *,
    downloader=None,
):
    if source == "domlenta":
        raise ValueError("Retailer is not a normative source")
    if max_documents < 1:
        raise ValueError("max_documents must be positive")
    data, retrieval = (downloader or download)(
        url, root, source, refresh=refresh, max_bytes=8 * 1024 * 1024
    )
    heading, links = discover_pdfs(data, url, source, match)
    documents = []
    errors = []
    allowed = [link for link in links if link["access_status"] == "allowed"]
    for link in allowed[:max_documents]:
        try:
            if progress:
                progress("Загрузка PDF: " + link["url"])
            raw, meta = (downloader or download)(link["url"], root, source, refresh=refresh)
            if not raw.startswith(b"%PDF-"):
                raise ValueError("Linked response is not a PDF")
            role = "manufacturer_hosted_copy" if source == "technonicol" else "source_hosted_copy"
            refs = references(heading, link["evidence"])
            designation = refs[0]["designation"] if refs else None
            doc = ingest(
                raw,
                root,
                link["url"],
                "normative_document",
                {
                    "title": heading or link["title"],
                    "designation": designation,
                    "origin_page": url,
                    "source_role": role,
                    "edition": None,
                    "discovery_evidence": link["evidence"],
                },
                meta,
                max_pages=max_pages,
                progress=progress,
            )
            link.update(download_status="saved", document_id=doc["id"])
            documents.append(
                {
                    "document_id": doc["id"],
                    "source_url": link["url"],
                    "pages": len(doc["pages"]),
                    "text_characters": sum(len(p["text"]) for p in doc["pages"]),
                    "quality_issues": doc["quality_issues"],
                }
            )
        except Exception as exc:
            link["download_status"] = "error"
            errors.append({"url": link["url"], "error": type(exc).__name__ + ": " + str(exc)})
    if not documents and not errors:
        errors.append(
            {
                "url": url,
                "error": "No allowed matching PDF links found; page is not a full-text normative document",
            }
        )
    report = {
        "origin_page": url,
        "origin_retrieval": retrieval,
        "heading": heading,
        "pages_visited": 1,
        "pdf_candidates": links,
        "documents": documents,
        "errors": errors,
        "finished_at": now(),
        "normative_status": "unverified",
        "mandatory_status": "not_assessed",
    }
    atomic_json(out, report)
    return report
