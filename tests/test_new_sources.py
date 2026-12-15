import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from materials_pipeline.export import export_nlp
from materials_pipeline.linked_documents import (
    DEFAULT_GOST_PAGE,
    discover_pdfs,
)
from materials_pipeline.linked_documents import collect_page as normative_page
from materials_pipeline.retailers import (
    DEFAULT_DOMLENTA,
    collect_page,
    parse_html,
    parse_text,
    price_value,
)


def product_html():
    value = {
        "@context": "https://schema.org",
        "@type": "ItemList",
        "itemListElement": [
            {
                "@type": "ListItem",
                "item": {
                    "@type": "Product",
                    "name": "СИНТЕТИЧЕСКАЯ грунтовка 5 л",
                    "sku": "test-sku",
                    "url": "/product/test/",
                    "offers": {"@type": "Offer", "price": "1099.50", "priceCurrency": "RUB"},
                    "additionalProperty": [{"name": "Основание", "value": "бетон"}],
                },
            }
        ],
    }
    return (
        '<!doctype html><html><meta charset="utf-8"><h1>Грунтовки</h1><script type="application/ld+json">'
        + json.dumps(value, ensure_ascii=False)
        + "</script><main>Тестовая страница продавца</main></html>"
    ).encode()


class RetailerTests(unittest.TestCase):
    def test_jsonld_retailer_provenance_no_guessed_location_or_material(self):
        title, rows = parse_html(product_html(), DEFAULT_DOMLENTA)
        self.assertEqual(title, "Грунтовки")
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["price"], "1099.50")
        self.assertEqual(row["currency"], "RUB")
        self.assertEqual(row["retailer_sku"], "test-sku")
        self.assertEqual(row["source_role"], "retailer")
        self.assertIsNone(row["city"])
        self.assertIsNone(row["manufacturer_material_id"])
        self.assertEqual(row["matching_status"], "unmatched")
        self.assertEqual(row["claims"][0]["value"], "бетон")

    def test_domlenta_discount_and_regular_card(self):
        data = """<html><h1>Грунтовки</h1>
        <div data-ym-id="product-card" itemscope itemtype="http://schema.org/Product">
          <a itemprop="url" href="/product/primer/1/"></a>
          <div itemprop="offers" itemscope itemtype="https://schema.org/Offer">
            <div class="styles_badge__abc"><div>26&nbsp;шт</div></div>
            <a class="x styles_productCard_title__xyz">Состав 1,9 кг</a>
            <div class="styles_price__cost__abc" content="1&nbsp;829">1 829 ₽/шт</div>
            <div class="styles_discountBadge__abc">15%</div>
            <div itemprop="price" content="1&nbsp;549"><span>1 549</span><span> ₽/шт</span></div>
          </div>
        </div>
        <div class="styles_productCard__changed">
          <a class="styles_productCard_title__new" href="/product/test/">Состав 5 л</a>
          <div itemprop="price">690,50 ₽/шт</div>
        </div></html>""".encode()
        title, rows = parse_html(data, DEFAULT_DOMLENTA)
        self.assertEqual(title, "Грунтовки")
        discounted, regular = rows
        self.assertEqual(discounted["price"], "1549")
        self.assertEqual(discounted["previous_price"], "1829")
        self.assertEqual(discounted["product_url"], "https://domlenta.ru/product/primer/1/")
        self.assertEqual(discounted["discount_raw"], "15%")
        self.assertEqual(discounted["stock_raw"], "26 шт")
        self.assertEqual(discounted["pack_size_raw"], "1,9 кг")
        self.assertEqual(discounted["availability"], "unknown")
        self.assertEqual(regular["price"], "690.50")
        self.assertEqual(regular["currency"], "RUB")
        self.assertEqual(regular["sale_unit"], "шт")
        self.assertIsNone(regular["previous_price"])

    def test_domlenta_never_substitutes_crossed_out_price(self):
        for prices in ["", '<div itemprop="price">100 ₽</div><div itemprop="price">200 ₽</div>']:
            with self.subTest(prices=prices):
                card = f"""<div data-ym-id="product-card">
                    <a class="styles_productCard_title__abc">Грунтовка</a>
                    <div class="styles_price__cost__abc" content="990">990 ₽</div>
                    {prices}</div>"""
                _, rows = parse_html((card + card).encode(), DEFAULT_DOMLENTA)
                self.assertEqual(len(rows), 1)
                self.assertIsNone(rows[0]["price"])

    def test_microdata(self):
        data = b'<html><h1>Category</h1><div itemscope itemtype="https://schema.org/Product"><b itemprop="name">Test primer</b><meta itemprop="price" content="1500.25"><meta itemprop="priceCurrency" content="RUB"></div></html>'
        rows = parse_html(data, DEFAULT_DOMLENTA)[1]
        self.assertEqual(rows[0]["price"], "1500.25")

    def test_text_copy_price_and_stock_not_confused(self):
        data = "Грунтовка ТЕСТ 5 л\n1\u00a0079₽\n1 279\n-15%\nдо 5 шт\nГрунтовка ДРУГАЯ 1 л\n379₽\n449\n".encode()
        rows = parse_text(data, DEFAULT_DOMLENTA)[1]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["price"], "1079")
        self.assertEqual(rows[1]["price"], "379")
        self.assertIsNone(rows[0]["observed_at"])
        self.assertIsNone(rows[0]["product_url"])
        for row in rows:
            origin = row["evidence"]
            self.assertEqual(
                data.decode()[origin["start_char"] : origin["end_char"]], origin["quote"]
            )

    def test_wrong_host_path_and_challenge_are_rejected(self):
        for url in ["https://example.org/catalog/test/", "https://domlenta.ru/admin/"]:
            with self.assertRaises(ValueError):
                parse_html(product_html(), url)
        with self.assertRaises(ValueError):
            parse_html(b"<html><h1>Service unavailable</h1></html>", DEFAULT_DOMLENTA)
        self.assertIsNone(price_value("от 100"))
        self.assertIsNone(price_value("-15%"))

    def test_multiple_offers_are_not_selected_arbitrarily(self):
        data = product_html().decode()
        data = data.replace(
            '"offers": {"@type": "Offer", "price": "1099.50", "priceCurrency": "RUB"}',
            '"offers": [{"price":"100"},{"price":"200"}]',
        )
        rows = parse_html(data.encode(), DEFAULT_DOMLENTA)[1]
        self.assertIsNone(rows[0]["price"])

    def test_text_import_corpus_and_export_are_not_manufacturer_data(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.txt"
            source.write_text("Грунтовка ТЕСТ 5 л\n1 079₽", encoding="utf-8")
            result = collect_page(
                DEFAULT_DOMLENTA,
                root / "corpus",
                root / "listings.json",
                text_path=source,
                requested_city="Москва",
            )
            report = json.loads((root / "listings.json").read_text(encoding="utf-8"))
            self.assertEqual(result["listings"], 1)
            self.assertIsNone(report["listings"][0]["city"])
            self.assertEqual(report["listings"][0]["requested_city"], "Москва")
            output = root / "out.jsonl"
            export_nlp(root / "corpus", output)
            rows = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]
            self.assertTrue(any(x.get("kind") == "retailer_page" for x in rows))
            self.assertFalse(any(x.get("kind") == "manufacturer_document" for x in rows))

    def test_http_failure_preserves_diagnostics(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "listings.json"
            with patch(
                "materials_pipeline.retailers.download",
                side_effect=HTTPError(DEFAULT_DOMLENTA, 503, "Unavailable", {}, None),
            ):
                result = collect_page(DEFAULT_DOMLENTA, directory, out)
            self.assertTrue(result["errors"])
            self.assertEqual(result["listings"], [])
            self.assertTrue(out.exists())


class NormativePageTests(unittest.TestCase):
    def test_relative_query_pdf_dedup_and_foreign_host(self):
        data = '<html><h1>ГОСТ 30244-94</h1><a href="/cloud/test.pdf?v=1">PDF</a><div data-href="/cloud/test.pdf?v=1">Duplicate</div><a href="https://evil.org/test.pdf">Foreign</a><a href="/other/">Other page</a></html>'.encode()
        title, links = discover_pdfs(data, DEFAULT_GOST_PAGE, "technonicol")
        self.assertEqual(len(links), 2)
        self.assertEqual(links[0]["access_status"], "allowed")
        self.assertEqual(links[1]["access_status"], "outside_source")
        self.assertEqual(
            len(discover_pdfs(data, DEFAULT_GOST_PAGE, "technonicol", "NO_MATCH")[1]), 0
        )

    def test_link_download_preserves_origin_and_unverified_edition(self):
        data = '<html><h1>ГОСТ 30244-94</h1><a href="/cloud/test.pdf">Download</a></html>'.encode()
        with tempfile.TemporaryDirectory() as directory:
            fake = {
                "id": "doc",
                "pages": [{"text": "example"}],
                "quality_issues": ["full_text_and_edition_not_verified"],
            }
            with (
                patch(
                    "materials_pipeline.linked_documents.download",
                    side_effect=[(data, {}), (b"%PDF-test", {})],
                ) as fetch,
                patch("materials_pipeline.linked_documents.ingest", return_value=fake) as save,
            ):
                result = normative_page(
                    DEFAULT_GOST_PAGE, "technonicol", directory, Path(directory) / "report.json"
                )
                self.assertEqual(fetch.call_count, 2)
                self.assertEqual(result["pages_visited"], 1)
                self.assertEqual(result["documents"][0]["pages"], 1)
                metadata = save.call_args.args[4]
                self.assertEqual(metadata["designation"], "ГОСТ 30244-94")
                self.assertEqual(metadata["source_role"], "manufacturer_hosted_copy")
                self.assertIsNone(metadata["edition"])

    def test_no_pdf_and_html_instead_of_pdf_fail_explicitly(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch(
                "materials_pipeline.linked_documents.download",
                return_value=(b"<html><h1>No PDF</h1></html>", {}),
            ):
                result = normative_page(
                    DEFAULT_GOST_PAGE, "technonicol", directory, Path(directory) / "report.json"
                )
                self.assertTrue(result["errors"])
                self.assertEqual(result["documents"], [])
            page = b'<html><h1>Example</h1><a href="/cloud/a.pdf">PDF</a></html>'
            with patch(
                "materials_pipeline.linked_documents.download",
                side_effect=[(page, {}), (b"<html>Access denied</html>", {})],
            ):
                result = normative_page(
                    DEFAULT_GOST_PAGE, "technonicol", directory, Path(directory) / "report.json"
                )
                self.assertTrue(result["errors"])
                self.assertEqual(result["documents"], [])
