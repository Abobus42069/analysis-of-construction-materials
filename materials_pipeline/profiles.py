"""Правила классификации по названиям материалов."""

import re

FOAM = re.compile(r"\b(?:пен[аыуе]|пеной|пенами|пенах)\b", re.I)
INSULATION = re.compile(
    r"\b(?:минеральн\w*\s+(?:ват|изоляц|теплоизоляц|плит)\w*|каменн\w*\s+ват\w*|технолайт\w*)\b",
    re.I,
)


def detect_profile(name: str, category: str) -> str | None:
    for label in (name, category):
        if INSULATION.search(label):
            return "mineral_insulation"
        if FOAM.search(label):
            return "mounting_foam"
    return None
