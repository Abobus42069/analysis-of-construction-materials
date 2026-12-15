"""Bounded topical search in configured source pages; no legal applicability inference."""

import json
import re
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from lxml import html

from .core import atomic_json, clean, digest, evidence, identity, references
from .documents import SOURCE_HOSTS, checked_url, download
from .linked_documents import collect_page
from .profiles import FOAM

INDEX = "https://nav.tn.ru/documents/regulatory/"


def canonical(text):
    return re.sub(r"\s+", "", text).casefold().replace("—", "-").replace("–", "-")


def infer_topics(text):
    result = {"construction"}
    if FOAM.search(text):
        result.add("foam")
    for key, pattern in [
        ("insulation", r"пенополистирол|утепл|теплоизол|минеральн|каменн.*ват"),
        ("primers", r"грунтов|краск|лакокрас|кле[йя]"),
        ("fire", r"горюч|пожар"),
        ("hygiene", r"санитар|гигиен"),
    ]:
        if re.search(pattern, text, re.I):
            result.add(key)
    return sorted(result)


def discover_candidates(data, url):
    checked_url(url, SOURCE_HOSTS["technonicol"])
    tree = html.fromstring(data, parser=html.HTMLParser(encoding="utf-8"))
    found = {}
    for node in tree.xpath("//a[@href]"):
        title = clean(node.text_content())
        link = urljoin(url, node.get("href"))
        if not title or not urlsplit(link).path.startswith("/documents/regulatory/ast_"):
            continue
        try:
            checked_url(link, SOURCE_HOSTS["technonicol"])
        except ValueError:
            continue
        origin = evidence(url, digest(data), tree.getroottree().getpath(node), title)
        refs = references(title, origin)
        if not refs:
            continue
        designation = refs[0]["designation"]
        found.setdefault(
            link,
            {
                "designation": designation,
                "title": title,
                "url": link,
                "document_type": "СанПиН"
                if designation.casefold().startswith("санпин")
                else "ГОСТ"
                if designation.startswith("ГОСТ")
                else "СП",
                "discovery_method": "source_index_link",
                "evidence": origin,
                "topics": infer_topics(title),
                "priority": 0,
            },
        )
    return list(found.values())


def rank_candidates(items, topics, mentioned):
    mentions = {canonical(x) for x in mentioned}
    out = []
    for raw in items:
        item = dict(raw)
        overlap = set(topics) & set(item.get("topics", []))
        exact = canonical(item.get("designation", "")) in mentions
        score = (100 if exact else 0) + 3 * len(overlap) + item.get("priority", 0)
        if not overlap and not exact:
            continue
        item.update(
            candidate_id=identity(item["url"]),
            score=score,
            relation="topical_candidate",
            review_status="needs_review",
            applicability="not_assessed",
            reasons=(
                [{"kind": "explicit_reference", "designation": item["designation"]}]
                if exact
                else []
            )
            + [{"kind": "topic_overlap", "topics": sorted(overlap)}],
            source_role="manufacturer_hosted_copy",
            download_status="not_selected",
        )
        out.append(item)
    return sorted(out, key=lambda x: (-x["score"], x["url"]))


def select_candidates(ranked, limit):
    # Cover different document types before adding more of the same type.
    selected = []
    types = set()
    for item in ranked:
        if len(selected) >= limit:
            break
        if item["document_type"] not in types:
            selected.append(item)
            types.add(item["document_type"])
    for item in ranked:
        if len(selected) >= limit:
            break
        if item not in selected:
            selected.append(item)
    return selected


def search_and_collect(
    root,
    out,
    topic_text,
    mentioned=(),
    max_documents=3,
    refresh=False,
    max_pages=1500,
    progress=None,
    *,
    downloader=None,
):
    if max_documents < 1 or max_pages < 1:
        raise ValueError("Document and page limits must be positive")
    root, out = Path(root), Path(out)
    topics = infer_topics(topic_text)
    seeds = json.loads(Path(__file__).with_name("normative_seeds.json").read_text(encoding="utf-8"))
    for item in seeds:
        item["discovery_method"] = "configured_topic_seed"
    items = {item["url"]: item for item in seeds}
    search_errors = []
    try:
        if progress:
            progress("Поиск нормативов: чтение страницы библиотеки")
        data, retrieval = (downloader or download)(
            INDEX, root, "technonicol", refresh=refresh, max_bytes=8 * 1024 * 1024
        )
        for item in discover_candidates(data, INDEX):
            if item["url"] not in items:
                items[item["url"]] = item
    except Exception as exc:
        search_errors.append({"url": INDEX, "error": type(exc).__name__ + ": " + str(exc)})
    ranked = rank_candidates(list(items.values()), topics, mentioned)
    selected = select_candidates(ranked, max_documents)
    report = {
        "topics": topics,
        "mentioned_designations": sorted(set(mentioned)),
        "search_scope": [INDEX],
        "selection_policy": "topic/reference match, diversity of types; not legal suitability",
        "candidates": ranked,
        "search_errors": search_errors,
        "documents": [],
        "errors": [],
        "unresolved_references": [
            x
            for x in sorted(set(mentioned))
            if canonical(x) not in {canonical(c["designation"]) for c in ranked}
        ],
        "normative_status": "unverified",
        "mandatory_status": "not_assessed",
    }
    atomic_json(out, report)
    for number, item in enumerate(selected, 1):
        if progress:
            progress(f"Норматив {number}/{len(selected)}: {item['designation']}")
        item["download_status"] = "started"
        atomic_json(out, report)
        try:
            result = collect_page(
                item["url"],
                "technonicol",
                root,
                out.parent / (item["candidate_id"] + ".json"),
                max_documents=1,
                refresh=refresh,
                max_pages=max_pages,
                progress=progress,
                downloader=downloader,
            )
            item["document_ids"] = [d["document_id"] for d in result["documents"]]
            item["download_status"] = "saved" if result["documents"] else "error"
            report["documents"].extend(result["documents"])
            report["errors"].extend(result["errors"])
        except Exception as exc:
            item["download_status"] = "error"
            report["errors"].append(
                {"url": item["url"], "error": type(exc).__name__ + ": " + str(exc)}
            )
        atomic_json(out, report)
    report["errors"].extend(search_errors)
    atomic_json(out, report)
    return report
