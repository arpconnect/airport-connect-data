"""
Lignes datées (spec R-14, 5 décembre 2026) : une ligne en service peut porter, dans data/lines.json, son premier jour
annoncé (`service_from`) et son dernier jour annoncé (`service_until`), par exemple la 5154 jusqu'au 3 janvier 2027 et
la 7813, qui la remplace, dès le 4 janvier 2027 (`successor`). Le générateur d'horaires et le catalogue des plans les
prennent en compte d'eux-mêmes à la date du traitement : aucune intervention le jour de la bascule.

- Avant son premier jour, une ligne absente du GTFS (ou sans trajet) n'est pas une erreur : elle attend sa publication
  par IDFM (`line_not_yet_published`, simple avertissement) et n'entre ni dans la base ni dans le catalogue des plans.
  Publiée avant son premier jour, elle entre dans la base avec ses horaires à venir.
- Après son dernier jour, une ligne ne fait plus partie des lignes suivies, qu'IDFM la publie encore ou non.
"""

from __future__ import annotations

import copy
from datetime import date

OUT_OF_SERVICE = ("ended", "pending")   # états donnés par lines_on aux lignes datées hors service ce jour


def _day(line: dict, key: str) -> date | None:
    v = line.get(key)
    return date.fromisoformat(v) if v else None


def service_from(line: dict) -> date | None:
    return _day(line, "service_from")


def service_until(line: dict) -> date | None:
    return _day(line, "service_until")


def ended(line: dict, today: date) -> bool:
    """Ligne dont le dernier jour annoncé est passé."""
    until = service_until(line)
    return until is not None and today > until


def not_started(line: dict, today: date) -> bool:
    """Ligne dont le premier jour annoncé n'est pas encore arrivé."""
    start = service_from(line)
    return start is not None and today < start


def lines_on(lines_doc: dict, today: date, published: set | None = None) -> tuple[dict, list]:
    """Copie du référentiel vue au jour [today] : une ligne en service dont le dernier jour est passé, ou dont le
    premier jour n'est pas arrivé et qu'IDFM ne publie pas encore (code C absent de [published], ou sans trajet),
    passe à l'état `ended` ou `pending` ; elle n'est alors plus « active » pour le générateur ni pour les plans.
    [published] : codes C présents dans le GTFS avec au moins un trajet (None : inconnu, la ligne reste en attente).
    Rend la copie et les avertissements à émettre."""
    doc = copy.deepcopy(lines_doc)
    warnings = []
    for l in doc["lines"]:
        if l["state"] != "active":
            continue
        if ended(l, today):
            l["state"] = "ended"
        elif not_started(l, today) and (published is None or l["idfm_route_id"] not in published):
            l["state"] = "pending"
            warnings.append(("line_not_yet_published", {"line": l["id"], "route_id": l["idfm_route_id"],
                                                        "service_from": l["service_from"],
                                                        "days_left": (service_from(l) - today).days}))
    return doc, warnings
