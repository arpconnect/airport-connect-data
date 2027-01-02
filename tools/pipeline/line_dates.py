"""
Lignes datées (spec R-14, 5 décembre 2026) : une ligne en service peut porter, dans data/lines.json, son premier jour
annoncé (`service_from`) et son dernier jour annoncé (`service_until`), par exemple la 5154 jusqu'au 3 janvier 2027 et
la 7813, qui la remplace, dès le 4 janvier 2027 (`successor`). Le générateur d'horaires et le catalogue des plans les
prennent en compte d'eux-mêmes à la date du traitement : aucune intervention le jour de la bascule.

- Avant son premier jour, une ligne absente du GTFS (ou sans trajet) n'est pas une erreur : elle attend sa publication
  par IDFM (`line_not_yet_published`, simple avertissement) et n'entre ni dans la base ni dans le catalogue des plans.
  Publiée avant son premier jour, elle entre dans la base avec ses horaires à venir.
- Après son dernier jour, une ligne ne fait plus partie des lignes suivies, qu'IDFM la publie encore ou non.
- Succession en suspens (28 décembre 2026, demande de Julien) : une ligne remplacée (`successor`) dont la remplaçante
  n'est toujours pas publiée par IDFM le jour où elle doit prendre le relais reste suivie (`succession_suspended`), et
  la remplaçante attend sans bloquer la publication (`line_succession_suspended`, alerte) : l'application montre alors
  les deux lignes « en suspens », grisées, sans horaires (clé `line_successions` de `meta`). Tout reprend de soi-même
  dès que la remplaçante est publiée : la ligne remplacée n'est plus suivie, la remplaçante entre dans la base.
- Intérim (2 janvier 2027, décision de Julien) : une ligne remplacée qui porte `succession_interim` (`until` : dernier
  jour assuré cité par les messages) reste en service dans l'application tant que sa remplaçante n'est pas publiée, et
  seule la remplaçante est en suspens, dès la publication de l'intérim (clé `interim_until` de la succession). La chaîne
  garde la ligne remplacée comme pour une succession en suspens.
"""

from __future__ import annotations

import copy
from datetime import date, timedelta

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


def interim_until(line: dict) -> date | None:
    """Intérim (2 janvier 2027) : dernier jour assuré de la ligne remplacée, None sans intérim ou date illisible."""
    v = (line.get("succession_interim") or {}).get("until")
    try:
        return date.fromisoformat(v) if isinstance(v, str) else None
    except ValueError:
        return None


def succession_start(line: dict, by_id: dict) -> date | None:
    """Jour où la remplaçante de [line] doit prendre le relais : son premier jour annoncé, sinon le lendemain du dernier
    jour de [line] ; None sans remplaçante connue."""
    succ = by_id.get(line.get("successor") or "")
    if succ is None:
        return None
    until = service_until(line)
    return service_from(succ) or (until + timedelta(days=1) if until else None)


def successions(lines_doc: dict) -> dict:
    """Clé `line_successions` de `meta` (28 décembre 2026) : pour chaque ligne remplacée, sa remplaçante, le jour du
    relais, les secteurs, les numéros affichés et les lignes Navitia des deux lignes. L'application en déduit la
    suspension des deux lignes quand le jour du relais est venu et que la base ne donne pas la remplaçante en service."""
    by_id = {l["id"]: l for l in lines_doc["lines"]}
    out = {}
    for l in lines_doc["lines"]:
        succ = by_id.get(l.get("successor") or "")
        start = succession_start(l, by_id)
        if succ is None or start is None:
            continue
        pair = (l, succ)
        out[l["id"]] = {
            "successor": succ["id"], "from": start.isoformat(),
            "sectors": sorted({s for x in pair for s in x.get("sectors", [])}),
            "labels": {x["id"]: (x.get("gtfs") or {}).get("short_name") or x["id"] for x in pair},
            "navitia": [x["navitia_line_id"] for x in pair if x.get("navitia_line_id")],
            "navitia_lines": {x["id"]: x["navitia_line_id"] for x in pair if x.get("navitia_line_id")},
        }
        until = interim_until(l)
        if until is not None:
            out[l["id"]]["interim_until"] = until.isoformat()
    return out


def lines_on(lines_doc: dict, today: date, published: set | None = None) -> tuple[dict, list]:
    """Copie du référentiel vue au jour [today] : une ligne en service dont le dernier jour est passé, ou dont le
    premier jour n'est pas arrivé et qu'IDFM ne publie pas encore (code C absent de [published], ou sans trajet),
    passe à l'état `ended` ou `pending` ; elle n'est alors plus « active » pour le générateur ni pour les plans.
    [published] : codes C présents dans le GTFS avec au moins un trajet (None : inconnu, la ligne reste en attente).
    Rend la copie et les avertissements à émettre."""
    doc = copy.deepcopy(lines_doc)
    warnings = []
    by_id = {l["id"]: l for l in doc["lines"]}
    # Succession en suspens : le jour du relais est venu, la remplaçante n'est pas publiée (published connu seulement).
    suspended = {}
    if published is not None:
        for l in doc["lines"]:
            succ = by_id.get(l.get("successor") or "")
            start = succession_start(l, by_id)
            if (l["state"] == "active" and succ is not None and succ["state"] == "active" and start is not None
                    and today >= start and succ["idfm_route_id"] not in published):
                suspended[l["id"]] = succ["id"]
    for l in doc["lines"]:
        if l["state"] != "active":
            continue
        if l["id"] in suspended:
            succ = by_id[suspended[l["id"]]]
            # Gardée tant que sa remplaçante manque ; si IDFM ne la publie plus non plus, elle attend comme elle.
            l["succession_suspended"] = True
            if l["idfm_route_id"] not in published:
                l["state"] = "pending"
            warnings.append(("line_succession_suspended", {
                "line": l["id"], "successor": succ["id"], "successor_route_id": succ["idfm_route_id"],
                "from": succession_start(l, by_id).isoformat(), "kept": l["state"] == "active",
                "interim": interim_until(l) is not None}))
            continue
        if l["id"] in suspended.values():
            l["state"] = "pending"
            continue
        if ended(l, today):
            l["state"] = "ended"
        elif not_started(l, today) and (published is None or l["idfm_route_id"] not in published):
            l["state"] = "pending"
            warnings.append(("line_not_yet_published", {"line": l["id"], "route_id": l["idfm_route_id"],
                                                        "service_from": l["service_from"],
                                                        "days_left": (service_from(l) - today).days}))
    return doc, warnings
