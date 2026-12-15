"""Запуск сбора по выбранному источнику."""

import argparse
from urllib.error import HTTPError, URLError

from materials_pipeline import cli


def main(argv=None):
    selector = argparse.ArgumentParser(add_help=False, allow_abbrev=False)
    sources = ["all", "technonicol", "domlenta", "normative"]
    selector.add_argument("--source", choices=sources, default="all")
    selected, remaining = selector.parse_known_args(argv)
    if selected.source != "technonicol":
        command = {"all": "run", "domlenta": "retailer-page", "normative": "normative-page"}[
            selected.source
        ]
        label = {
            "all": "полный сбор всех настроенных источников",
            "domlenta": "Дом Лента: одна страница категории",
            "normative": "Нормативы: поиск PDF на одной странице",
        }[selected.source]
        print("Режим: " + label, flush=True)
        return cli.main([command] + remaining)
    return cli.catalogue_main(remaining)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (HTTPError, URLError, ValueError) as exc:
        raise SystemExit("Ошибка: " + str(exc))
