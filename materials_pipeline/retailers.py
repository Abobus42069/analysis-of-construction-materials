"""One Dom Lenta category page. Retailer claims never become manufacturer facts."""

import json
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from lxml import html

from .core import atomic_json, clean, digest, evidence, identity, now
from .documents import SOURCE_HOSTS, checked_url, download, ingest

DEFAULT_DOMLENTA = "https://domlenta.ru/catalog/gruntovki-220002252/"


def category_url(url):
    url = checked_url(url, SOURCE_HOSTS["domlenta"])
    if not urlsplit(url).path.startswith("/catalog/"):
        raise ValueError("Expected a Dom Lenta /catalog/ category URL")
    return url


def price_value(raw):
    value = re.sub(r"[\s\u00a0\u202f]", "", str(raw)).replace(",", ".")
    if not re.fullmatch(r"\d+(?:\.\d{1,2})?", value):
        return None
    try:
        result = Decimal(value)
    except InvalidOperation:
        return None
    return format(result, "f") if result > 0 and result.is_finite() else None


def listing(
    name,
    url,
    sha,
    locator,
    quote,
    price=None,
    currency=None,
    sku=None,
    product_url=None,
    claims=None,
):
    name = clean(name)
    key = identity("domlenta", url, product_url or sku or name)
    return {
        "listing_id": key,
        "retailer": "Дом Лента",
        "source_role": "retailer",
        "name": name,
        "retailer_sku": sku,
        "product_url": product_url,
        "category_url": url,
        "price": price,
        "currency": currency,
        "price_kind": "listed_price",
        "city": None,
        "store_id": None,
        "requested_city": None,
        "coordinates": None,
        "observed_at": None,
        "availability": "unknown",
        "vat_included": None,
        "manufacturer_material_id": None,
        "manufacturer_variant_id": None,
        "matching_status": "unmatched",
        "claims": claims or [],
        "evidence": evidence(url, sha, locator, quote),
        "quality_issues": [
            "retailer_claims_unverified",
            "location_not_confirmed",
            "manufacturer_match_required",
        ],
    }


class DomLentaCard:
    """Поля одной карточки каталога. Суффиксы CSS-классов зависят от сборки сайта."""

    def __init__(self, node):
        self.node = node

    def field(self, name):
        items = self.node.xpath(".//*[@itemprop=$name]", name=name)
        if not items:
            return None
        return items[0].get("content") or items[0].get("href") or clean(items[0].text_content())

    def styled(self, prefix):
        return self.node.xpath(
            './/*[contains(concat(" ", normalize-space(@class)), $prefix)]',
            prefix=" styles_" + prefix + "__",
        )

    def parse(self, url: str, sha: str) -> dict | None:
        titles = self.styled("productCard_title")
        name = self.field("name") or (clean(titles[0].text_content()) if titles else None)
        if not name:
            return None
        href = self.field("url") or (titles[0].get("href") if titles else None)
        product_url = None
        if href:
            try:
                product_url = checked_url(urljoin(url, href), SOURCE_HOSTS["domlenta"])
            except ValueError:
                pass

        prices = self.node.xpath('.//*[@itemprop="price"]')
        offers = self.node.xpath('.//*[@itemprop="offers"]')
        ambiguous = len(prices) > 1 or len(offers) > 1
        price_node = prices[0] if len(prices) == 1 and not ambiguous else None
        visible = clean(price_node.text_content()) if price_node is not None else ""
        suffix = re.search(r"₽(?:\s*/\s*([^\s]+))?$", visible)
        raw = self.field("price") if price_node is not None else None
        if suffix and not price_node.get("content"):
            raw = visible[: suffix.start()]
        currency = self.field("priceCurrency") or ("RUB" if suffix else None)
        row = listing(
            name,
            url,
            sha,
            self.node.getroottree().getpath(self.node),
            clean(" ".join(self.node.itertext())),
            price_value(raw),
            currency,
            self.field("sku"),
            product_url,
        )
        if not row["price"]:
            row["quality_issues"].append("multiple_offers" if ambiguous else "price_missing")
        if titles or self.node.get("data-ym-id") == "product-card":
            old = self.styled("price__cost")
            discounts = self.styled("discountBadge")
            stock = [
                clean(x.text_content())
                for x in self.styled("badge")
                if re.fullmatch(r"[\d\s]+шт\.?", clean(x.text_content()), re.I)
            ]
            packs = re.findall(r"(?<![\w.,])\d+(?:[.,]\d+)?\s*(?:мл|л|кг|г)\b", name, re.I)
            row.update(
                sale_unit=suffix.group(1) if suffix else None,
                previous_price=price_value(old[0].get("content"))
                if len(old) == 1 and not ambiguous
                else None,
                discount_raw=clean(discounts[0].text_content())
                if len(discounts) == 1 and not ambiguous
                else None,
                stock_raw=stock[0] if len(stock) == 1 else None,
                pack_size_raw=packs[0] if len(packs) == 1 else None,
            )
        return row


def parse_html(data, url):
    url = category_url(url)
    sha = digest(data)
    tree = html.fromstring(data, parser=html.HTMLParser(encoding="utf-8"))
    title = clean(" ".join(tree.xpath("//h1//text()")))
    found = []
    for script_index, node in enumerate(tree.xpath('//script[@type="application/ld+json"]')):
        try:
            value = json.loads(node.text or "")
        except ValueError:
            continue
        queue = [(value, "")]
        while queue:
            item, pointer = queue.pop()
            if isinstance(item, list):
                queue.extend((v, pointer + "/" + str(i)) for i, v in enumerate(item))
                continue
            if not isinstance(item, dict):
                continue
            for key, child in item.items():
                if isinstance(child, (list, dict)):
                    queue.append((child, pointer + "/" + key))
            types = item.get("@type", [])
            if types != "Product" and not (isinstance(types, list) and "Product" in types):
                continue
            if not isinstance(item.get("name"), str) or not item["name"].strip():
                continue
            offer = item.get("offers", {})
            # Multiple offers can have different stores/conditions: abstain rather than choose one.
            if not isinstance(offer, dict):
                offer = {}
            product_url = urljoin(url, item["url"]) if isinstance(item.get("url"), str) else None
            claims = item.get("additionalProperty", [])
            found.append(
                listing(
                    item["name"],
                    url,
                    sha,
                    f"jsonld[{script_index}]" + pointer,
                    json.dumps(item, ensure_ascii=False),
                    price_value(offer.get("price")),
                    offer.get("priceCurrency"),
                    item.get("sku"),
                    product_url,
                    claims if isinstance(claims, list) else [],
                )
            )
    nodes = tree.xpath(
        '//*[@data-ym-id="product-card" or (@itemscope and contains(@itemtype,"schema.org/Product"))'
        ' or contains(concat(" ", normalize-space(@class)), " styles_productCard__")]'
    )
    cards = [row for node in nodes if (row := DomLentaCard(node).parse(url, sha))]
    found = cards + found
    unique = {}
    for row in found:
        unique.setdefault(row["listing_id"], row)
    if not unique:
        raise ValueError(
            "No readable product cards found. Page may be blocked, dynamic or use unsupported markup; save browser text and use --text."
        )
    return title, list(unique.values())


def parse_text(data, url):
    """Explicit import of browser-copied rendered text, with no guessed product URLs/SKUs."""
    url = category_url(url)
    sha = digest(data)
    text = data.decode("utf-8-sig")
    rows = list(re.finditer(r"[^\n]+", text))
    found = []
    for i, line in enumerate(rows):
        match = re.fullmatch(r"\s*(\d[\d\s\u00a0\u202f]*(?:[.,]\d{1,2})?)\s*₽\s*", line.group())
        if not match or i == 0:
            continue
        previous = rows[i - 1]
        name = clean(previous.group())
        if len(name) < 6 or "₽" in name or re.search(r"корзин|Image:|^до \d|^L\d+:", name, re.I):
            continue
        price = price_value(match.group(1))
        if not price:
            continue
        quote = text[previous.start() : line.end()]
        row = listing(name, url, sha, "rendered_text:" + str(previous.start()), quote, price, "RUB")
        row["evidence"].update(
            start_char=previous.start(), end_char=line.end(), content_format="text/plain"
        )
        row["quality_issues"].extend(
            ["imported_text_freshness_unknown", "product_url_and_sku_missing"]
        )
        found.append(row)
    if not found:
        raise ValueError("No name followed by a RUB price found in supplied text")
    return "Импортированный текст категории (название не извлечено)", list(
        {x["listing_id"]: x for x in found}.values()
    )


def collect_page(
    url,
    root,
    out,
    limit=5,
    html_path=None,
    text_path=None,
    refresh=False,
    requested_city=None,
    *,
    downloader=None,
):
    if limit < 1:
        raise ValueError("limit must be positive")
    if html_path and text_path:
        raise ValueError("Choose --html or --text")
    url = category_url(url)
    retrieval = None
    if html_path or text_path:
        path = Path(html_path or text_path)
        if path.stat().st_size > 8 * 1024 * 1024:
            raise ValueError("Source exceeds 8 MiB")
        data = path.read_bytes()
        method = "provided_text" if text_path else "provided_html"
    else:
        from urllib.error import HTTPError, URLError

        try:
            data, retrieval = (downloader or download)(
                url, root, "domlenta", refresh=refresh, max_bytes=8 * 1024 * 1024
            )
        except (HTTPError, URLError, TimeoutError, ConnectionError) as exc:
            report = {
                "source_url": url,
                "listings": [],
                "errors": [{"error": type(exc).__name__ + ": " + str(exc)}],
                "acquisition_method": "http",
                "status": "source_unavailable",
                "created_at": now(),
            }
            atomic_json(out, report)
            return report
        method = "http"
    title, rows = parse_text(data, url) if text_path else parse_html(data, url)
    rows = rows[:limit]
    for row in rows:
        row["requested_city"] = requested_city
        row["observed_at"] = retrieval["retrieved_at"] if retrieval else None
    doc = ingest(
        data,
        root,
        url,
        "retailer_page",
        {
            "source_role": "retailer",
            "retailer": "Дом Лента",
            "acquisition_method": method,
            "requested_city": requested_city,
            "origin_status": "http_source" if retrieval else "declared_for_local_import",
        },
        retrieval,
        input_format="text" if text_path else None,
    )
    report = {
        "schema_version": "retailer_listings/1.0",
        "source_url": url,
        "category": title,
        "category_pages_processed": 1,
        "limit": limit,
        "acquisition_method": method,
        "document_id": doc["id"],
        "created_at": now(),
        "source_retrieval": retrieval,
        "listings": rows,
        "notes": [
            "No manufacturer match inferred",
            "No city/store context confirmed",
            "Not ready for confirmed offer comparison",
        ],
    }
    atomic_json(out, report)
    return {
        "listings": len(rows),
        "report": str(out),
        "document_id": doc["id"],
        "acquisition_method": method,
    }
