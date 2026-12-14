# Локальный пример без сети

`domlenta_category.txt` содержит вымышленные товары и цены. Это пример формата импортируемого текста, а не снимок магазина. Он позволяет проверить установку без доступа к сайтам или старым выгрузкам.

Из корня репозитория:

```powershell
python parser.py --source domlenta --text examples/domlenta_category.txt --root output/demo/corpus --out output/demo/listings.json
python -m materials_pipeline export-nlp --root output/demo/corpus --out output/demo/nlp.jsonl
```

Результат — три позиции с unmatched и без подтверждённого города/наличия. Не используйте эти цены для закупок. Инструкции полного запуска: [docs/USAGE.md](../docs/USAGE.md).
