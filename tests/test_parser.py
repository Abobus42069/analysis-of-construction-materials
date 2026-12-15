import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path

from materials_pipeline import catalogue

HTML = """<html><h1>Тестовый материал</h1><div class="tn-product-text">Описание</div>
<div class="tn-product-tabs"><div class="tn-product-tabs-box"><table>
<tr><td>Наименование показателя</td><td>Ед. изм.</td><td>Критерий</td><td>Значение</td></tr>
<tr><td>Адгезия</td><td>МПа</td><td>не менее</td><td>0,5</td></tr></table>
<a href="/upload/test.pdf">Технический лист</a></div></div></html>""".encode()


def crash_once_worker(connection, config):
    while True:
        task = connection.recv()
        if task is None:
            return
        marker = config.out / "already_crashed"
        try:
            with marker.open("x") as f:
                f.write("first attempt")
        except FileExistsError:
            connection.send(("ok", catalogue.parse_product(HTML, task[0], task[1])))
        else:
            os._exit(7)  # Настоящая авария процесса, без отправки результата.


class ParsingTests(unittest.TestCase):
    def test_preserves_units_comparator_and_document(self):
        result = catalogue.parse_product(HTML, "https://www.tn.ru/catalogue/a/b/", "Смеси")
        self.assertEqual(result["characteristics"][0]["Критерий"], "не менее")
        self.assertEqual(result["characteristics"][0]["Значение"], "0,5")
        self.assertEqual(result["documents"][0]["url"], "https://www.tn.ru/upload/test.pdf")
        self.assertIsNone(result["price"])

    def test_rejects_page_without_characteristics(self):
        with self.assertRaises(ValueError):
            catalogue.parse_product(
                b"<h1>Access denied</h1>", "https://www.tn.ru/catalogue/a/b/", "Тест"
            )

    def test_rejects_external_domain(self):
        with self.assertRaises(ValueError):
            catalogue.allowed_url("https://example.org/catalogue/test/")

    def test_worker_reads_cached_card_with_catalogue_config(self):
        with tempfile.TemporaryDirectory() as directory:
            config = catalogue.CatalogueConfig(
                catalogue.DEFAULT_CATEGORY, Path(directory), agents=1
            )
            config.cache.mkdir()
            product = config.category + "example/"
            page = f'<h1>Пены</h1><a class="tn-product-title" href="{product}">Товар</a>'
            for url, data in [(config.category, page.encode()), (product, HTML)]:
                key = hashlib.sha256(url.encode()).hexdigest()
                (config.cache / f"{key}.html").write_bytes(data)
            self.assertEqual(catalogue.CatalogueCollector(config).collect(), 0)
            report = json.loads((config.out / "materials.json").read_text(encoding="utf8"))
            self.assertEqual(report["materials"][0]["url"], product)
            self.assertTrue(report["materials"][0]["from_cache"])

    def test_reassigns_after_process_crash(self):
        original = catalogue.worker
        catalogue.worker = crash_once_worker
        try:
            with tempfile.TemporaryDirectory() as directory:
                folder = Path(directory)
                config = catalogue.CatalogueConfig(
                    catalogue.DEFAULT_CATEGORY, folder, timeout=5, task_timeout=15
                )
                report = {"category_url": catalogue.DEFAULT_CATEGORY, "materials": [], "errors": []}
                catalogue.collect_products(
                    ["https://www.tn.ru/catalogue/a/b/", "https://www.tn.ru/catalogue/a/c/"],
                    "Смеси",
                    config,
                    report,
                    folder,
                )
                self.assertEqual(len(report["materials"]), 2)
                self.assertEqual(report["errors"], [])
                self.assertTrue((folder / "materials.json").exists())
        finally:
            catalogue.worker = original


if __name__ == "__main__":
    unittest.main()
