#!/usr/bin/env python3
"""
Alertes de lignes (spec R-14, décision D-5) : chaque renumérotation ou suppression de ligne qu'IDFM annonce ou applique
ouvre une issue dans le dépôt de publication, une seule par ligne et par motif tant qu'elle reste ouverte. GitHub en
avertit les personnes qui suivent le dépôt (courriel, application).

    python3 tools/pipeline/line_alerts.py --report dist/report.json [--report dist-plans/report.json] \\
        [--repo owner/name] [--dry-run]

Motifs lus dans les rapports des traitements quotidiens :

- base d'horaires (`build_timetable.py`) :
  - `route_missing` (erreur) : le code C de la ligne n'existe plus dans le GTFS ;
  - `line_without_trips` (erreur) : la ligne n'a plus aucun trajet ;
  - `route_renamed` : le numéro de la ligne a changé dans le GTFS ;
  - `route_renumbering_announced` : IDFM annonce le futur numéro dans le nom long (« EX 100 (future 700) ») ;
  - `line_service_ends` : la ligne s'arrête 7 jours ou plus avant les autres lignes de son transporteur ;
  - `line_day_missing` (erreur) : la ligne n'a plus aucun trajet aujourd'hui ou demain, alors que la base en ligne en a ;
  - `line_days_missing` : la ligne n'a aucun trajet certains jours où elle roule d'ordinaire ;
  - `line_not_yet_published`, à 3 jours ou moins de son premier jour : une ligne datée (`service_from`, R-14) n'est
    toujours pas dans le GTFS ; le jour venu, sauf succession (ci-dessous), son absence bloquera la publication
    (`route_missing`) ;
  - `line_succession_suspended` : le jour du relais, la remplaçante d'une ligne (`successor`) n'est toujours pas dans le
    GTFS ; les deux lignes sont en suspens dans l'application, sans bloquer la publication ;
- catalogue des plans (`fetch_plans.py`) : `line_name_differs`, le référentiel IDFM nomme la ligne autrement.

Les alertes `line_service_ends`, `line_day_missing`, `line_days_missing`, `line_not_yet_published` et
`line_succession_suspended` se referment d'elles-mêmes, avec un
commentaire, dès qu'une base construite jusqu'au bout ne les signale plus (horaires publiés, GTFS corrigé ou jour
passé) ; les autres motifs demandent une décision et restent ouverts jusqu'à ce qu'une personne les ferme.

Panne de la chaîne (10 novembre 2026) : `--pipeline NOM --status failure|success [--run-url URL]`, dernière étape de
chaque traitement quotidien, ouvre une issue « Publication en panne » au premier échec (une seule tant qu'elle reste
ouverte) et la referme au premier succès. Dix jours de publication bloquée étaient passés inaperçus.

Sans `--repo` ou avec `--dry-run`, les alertes sont seulement affichées. Le jeton vient de `GITHUB_TOKEN`
(droit `issues: write`). Bibliothèque standard uniquement.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

LABEL = "alerte-ligne"
NOT_PUBLISHED_ALERT_DAYS = 3    # ligne datée toujours absente du GTFS à 3 jours ou moins de son premier jour
API = "https://api.github.com"
KEY_PREFIX = "<!-- airport-connect:alerte "


def _line(detail) -> str | None:
    if isinstance(detail, dict):
        return detail.get("line")
    return detail if isinstance(detail, str) else None


def alerts(reports: list) -> list:
    """Alertes à signaler, dans l'ordre (ligne, motif) : clé stable, titre et corps de l'issue."""
    out = {}

    def add(code: str, line: str, title: str, body: str) -> None:
        key = f"{code}:{line}"
        out.setdefault(key, {"key": key, "line": line, "code": code, "title": title, "body": body})

    for rep in reports:
        # Une ligne bloquée pour un jour sans trajet (erreur) n'ouvre pas en plus l'alerte des jours sans trajet.
        blocked = {_line(e.get("detail")) for e in rep.get("errors", []) if e.get("code") == "line_day_missing"}
        for e in rep.get("errors", []):
            line, d = _line(e.get("detail")), e.get("detail")
            if not line:
                continue
            if e["code"] == "route_missing":
                add("route_missing", line, f"Ligne {line} : code C {d.get('route_id')} absent du GTFS d'IDFM",
                    "Le GTFS du jour ne contient plus le code C de cette ligne : suppression, ou nouveau code après une "
                    "refonte. La publication de la base est bloquée jusqu'à la mise à jour de `data/lines.json` "
                    "(nouveau code C, ou retrait de la ligne).")
            elif e["code"] == "line_without_trips":
                add("line_without_trips", line, f"Ligne {line} : plus aucun trajet dans le GTFS d'IDFM",
                    "Le code C existe encore, mais aucun trajet n'est publié : ligne suspendue ou supprimée. La "
                    "publication de la base est bloquée jusqu'à la mise à jour de `data/lines.json`.")
            elif e["code"] == "line_day_missing":
                add("line_day_missing", line, f"Ligne {line} : aucun trajet le {d.get('date')} dans le GTFS d'IDFM",
                    f"Le GTFS du jour ne contient aucun trajet de la ligne le {d.get('date')}, alors que la base en ligne "
                    f"en a {d.get('trips_before')}. La publication est bloquée : l'application garde la base en ligne "
                    "plutôt que d'afficher « Horaires indisponibles ». Vérifier sur le site d'IDFM s'il s'agit d'une "
                    "interruption annoncée (travaux, grève). L'alerte se referme d'elle-même dès qu'une base construite "
                    "ne signale plus le trou : GTFS corrigé, ou jour passé.")
        for w in rep.get("warnings", []):
            d = w.get("detail")
            line = _line(d)
            if not line or not isinstance(d, dict):
                continue
            if w["code"] == "future_line_published":
                add(w["code"], line, f"Ligne {d.get('short_name') or line} : publiée par IDFM dans le GTFS",
                    f"Le GTFS du jour contient la ligne à venir {line} (`{d.get('route_id')}`, « {d.get('long_name')} », "
                    f"couleur #{d.get('color')}) avec {d.get('trips')} trajet(s). Pour qu'elle quitte la simulation (R-131) : "
                    "renseigner `idfm_route_id`, `navitia_line_id` et `gtfs` dans `data/lines.json`, passer son état à "
                    "`active` et la rattacher à ses lieux ; la base suivante la donne en service et l'application bascule "
                    "d'elle-même sur ses horaires réels.")
            elif w["code"] in ("stop_name_override_stale", "stop_name_override_missing"):
                stale = w["code"] == "stop_name_override_stale"
                add(w["code"], d.get("stop"),
                    f"Arrêt {d.get('stop')} : " + ("IDFM a changé son nom" if stale else "absent du GTFS d'IDFM"),
                    (f"Le GTFS du jour nomme ce quai « {d.get('now')} » au lieu de « {d.get('expected')} » : c'est ce nom "
                     "qui s'affiche désormais. Retirer la correction « " + str(d.get("name")) + " » de `data/places.json` "
                     "(`stop_name_overrides`), ou l'adapter si le nom d'IDFM ne convient toujours pas.") if stale else
                    ("Ce quai n'existe plus dans le GTFS du jour : retirer sa correction de nom de `data/places.json` "
                     "(`stop_name_overrides`)."))
            elif w["code"] == "route_renamed":
                add("route_renamed", line, f"Ligne {line} : renumérotée « {d.get('before')} » → « {d.get('now')} »",
                    "Le numéro de la ligne a changé dans le GTFS du jour. L'application affiche déjà le nouveau numéro "
                    "(R-14) ; aligner `data/lines.json` (nom, couleurs, plans) et vérifier ses points de montée.")
            elif w["code"] == "route_renumbering_announced":
                add("route_renumbering_announced", line,
                    f"Ligne {line} : renumérotation annoncée « {d.get('now')} » → « {d.get('future')} »",
                    f"IDFM annonce dans le GTFS le futur numéro de la ligne (« {d.get('future')} »). Préparer "
                    "`data/lines.json` ; l'alerte « renumérotée » suivra le jour du changement.")
            elif w["code"] == "line_service_ends":
                add("line_service_ends", line, f"Ligne {line} : fin de service annoncée le {d.get('last_service_date')}",
                    f"Le dernier trajet publié de la ligne est le {d.get('last_service_date')}, alors que son transporteur "
                    f"({d.get('operator')}) publie des trajets jusqu'au {d.get('operator_last_date')} : suppression ou "
                    "remplacement probable. Vérifier l'annonce d'IDFM avant de retirer ou de remplacer la ligne.")
            elif w["code"] == "line_days_missing" and line not in blocked:
                dates = d.get("dates") or []
                more = f" et {len(dates) - 1} autre(s) jour(s)" if len(dates) > 1 else ""
                add("line_days_missing", line, f"Ligne {line} : aucun trajet le {dates[0] if dates else '?'}{more}",
                    f"Le GTFS du jour ne contient aucun trajet de la ligne le(s) {', '.join(dates)}, alors qu'elle roule "
                    "d'ordinaire ces jours-là (même jour de la semaine ; un férié compte comme un dimanche). "
                    "L'application y affichera « Horaires indisponibles ». Vérifier sur le site d'IDFM s'il s'agit d'une "
                    "interruption annoncée (travaux, grève) ou de données incomplètes. Si le trou touche aujourd'hui ou "
                    "demain alors que la base en ligne a des trajets, la publication est bloquée (alerte distincte). "
                    "L'alerte se referme d'elle-même dès qu'une base construite ne signale plus de trou.")
            elif w["code"] == "line_not_yet_published" and (d.get("days_left") or 0) <= NOT_PUBLISHED_ALERT_DAYS:
                add("line_not_yet_published", line,
                    f"Ligne {line} : pas encore publiée par IDFM, mise en service le {d.get('service_from')}",
                    f"La ligne {line} (`{d.get('route_id')}`) doit être mise en service le {d.get('service_from')} "
                    f"(`service_from` de `data/lines.json`, R-14), mais le GTFS du jour n'en contient aucun trajet. "
                    "Le jour venu, son absence bloquera la publication (`route_missing`), sauf pour la remplaçante "
                    "d'une ligne (`successor`) : les deux lignes passeront alors en suspens dans l'application, sans "
                    "bloquer la publication (`line_succession_suspended`). Vérifier l'annonce d'IDFM : "
                    "date décalée (corriger `service_from`, et `service_until` de la ligne remplacée), ou retard de "
                    "publication. L'alerte se referme d'elle-même dès que la ligne est publiée.")
            elif w["code"] == "line_succession_suspended":
                succ = d.get("successor")
                interim = bool(d.get("interim"))
                add("line_succession_suspended", line,
                    (f"Ligne {succ} en suspens, {line} maintenue : {succ} pas encore publiée par IDFM" if interim
                     else f"Lignes {line} et {succ} en suspens : {succ} pas encore publiée par IDFM"),
                    f"La ligne {succ} (`{d.get('successor_route_id')}`) devait remplacer la {line} à partir du "
                    f"{d.get('from')} (R-14), mais le GTFS du jour n'en contient aucun trajet. "
                    + (f"Intérim (`succession_interim` de la {line}) : la {line} reste en service dans l'application, "
                       f"seule la {succ} est « en suspens » (carte grisée, message d'explication). Prolonger `until` si "
                       f"IDFM prolonge la {line}. " if interim else
                       "Les deux lignes sont « en suspens » dans l'application : cartes, favoris, plans et info trafic "
                       "grisés, fiches et itinéraires indisponibles, avec un message d'explication. ")
                    + "La publication des horaires continue. "
                    + ("" if d.get("kept") else f"IDFM ne publie plus la {line} non plus : elle n'est plus dans la base. ")
                    + "L'alerte se referme d'elle-même dès que la remplaçante est publiée ; si la date a changé, corriger "
                    "`service_from` de la remplaçante et `service_until` de la ligne remplacée.")
            elif w["code"] == "line_name_differs":
                add("line_name_differs", line,
                    f"Ligne {line} : le référentiel IDFM la nomme « {d.get('idfm_referential')} »",
                    f"Le référentiel des plans d'IDFM nomme la ligne « {d.get('idfm_referential')} » et "
                    f"`data/lines.json` « {d.get('lines_json')} » : renumérotation probable, à confirmer sur le GTFS.")
    return [out[k] for k in sorted(out, key=lambda k: (out[k]["line"], out[k]["code"]))]


class GitHub:
    """Appels REST minimaux : issues ouvertes de l'étiquette, création d'une issue."""

    def __init__(self, repo: str, token: str, opener=urllib.request.urlopen):
        self.repo, self.token, self.opener = repo, token, opener

    def _call(self, method: str, path: str, payload=None):
        req = urllib.request.Request(API + path, method=method,
                                     data=None if payload is None else json.dumps(payload).encode("utf-8"))
        req.add_header("Authorization", f"Bearer {self.token}")
        req.add_header("Accept", "application/vnd.github+json")
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        if payload is not None:
            req.add_header("Content-Type", "application/json")
        with self.opener(req, timeout=30) as r:
            return json.loads(r.read().decode("utf-8") or "null")

    def open_issues(self) -> dict:
        """Clé d'alerte → numéro de l'issue ouverte."""
        keys, page = {}, 1
        while True:
            items = self._call("GET", f"/repos/{self.repo}/issues?state=open&labels={LABEL}&per_page=100&page={page}")
            for it in items:
                body = it.get("body") or ""
                if KEY_PREFIX in body:
                    keys[body.split(KEY_PREFIX, 1)[1].split(" -->", 1)[0].strip()] = it["number"]
            if len(items) < 100:
                return keys
            page += 1

    def open_keys(self) -> set:
        return set(self.open_issues())

    def close(self, number: int, comment: str) -> None:
        self._call("POST", f"/repos/{self.repo}/issues/{number}/comments", {"body": comment})
        self._call("PATCH", f"/repos/{self.repo}/issues/{number}", {"state": "closed", "state_reason": "completed"})

    def create(self, a: dict) -> int:
        body = f"{a['body']}\n\n{KEY_PREFIX}{a['key']} -->"
        return self._call("POST", f"/repos/{self.repo}/issues", {"title": a["title"], "body": body, "labels": [LABEL]})["number"]


def publish(found: list, gh: GitHub) -> list:
    """Ouvre une issue par alerte sans issue ouverte de même clé ; rend les alertes ouvertes."""
    known = gh.open_keys()
    opened = []
    for a in found:
        if a["key"] in known:
            continue
        a = {**a, "number": gh.create(a)}
        opened.append(a)
    return opened


PIPELINE_TITLES = {"timetable": "Publication des horaires en panne", "plans": "Publication des plans en panne"}


def pipeline_status(name: str, status: str, run_url: str, gh: GitHub) -> str:
    """Ouvre l'issue de panne du traitement [name] à son premier échec, la referme à son premier succès ; rend
    « opened », « closed » ou « unchanged ». Un traitement annulé ne change rien."""
    key = f"pipeline_failure:{name}"
    number = gh.open_issues().get(key)
    if status == "failure" and number is None:
        title = PIPELINE_TITLES.get(name, f"Traitement {name} en panne")
        body = (f"Le traitement quotidien « {name} » a échoué : rien n'est publié tant qu'il échoue, et la base "
                f"d'horaires publiée n'est valable qu'une trentaine de jours.\n\nPremier échec : {run_url or 'voir Actions'}\n\n"
                "Cette alerte se referme d'elle-même au premier succès.")
        gh.create({"title": title, "body": body, "key": key})
        return "opened"
    if status == "success" and number is not None:
        gh.close(number, f"Le traitement « {name} » a de nouveau réussi : {run_url or 'voir Actions'}. Alerte refermée automatiquement.")
        return "closed"
    return "unchanged"


CLOSE_COMMENTS = {
    "line_service_ends:": "La base d'horaires du jour ne signale plus cette fin de service : le transporteur a publié la "
                          "suite des horaires de la ligne. Alerte refermée automatiquement.",
    "line_day_missing:": "Le GTFS du jour contient de nouveau des trajets de la ligne, ou le jour concerné est passé : "
                         "la publication a repris. Alerte refermée automatiquement.",
    "line_days_missing:": "La base d'horaires du jour ne signale plus de jour sans trajet pour cette ligne (GTFS "
                          "complété, ou jours passés). Alerte refermée automatiquement.",
    "line_not_yet_published:": "La ligne est désormais publiée par IDFM dans le GTFS (ou sa date a été revue) : la base "
                               "d'horaires du jour ne la signale plus. Alerte refermée automatiquement.",
    "line_succession_suspended:": "La ligne remplaçante est désormais publiée par IDFM (ou les dates ont été revues) : les "
                                   "deux lignes ne sont plus en suspens. Alerte refermée automatiquement.",
    "stop_name_override_stale:": "La correction de nom de cet arrêt a été retirée ou adaptée : la base d'horaires du jour "
                                 "ne la signale plus. Alerte refermée automatiquement.",
    "stop_name_override_missing:": "La correction de nom de cet arrêt a été retirée : la base d'horaires du jour ne la "
                                   "signale plus. Alerte refermée automatiquement.",
}
AUTO_CLOSE = tuple(CLOSE_COMMENTS)
CLOSE_COMMENT = CLOSE_COMMENTS["line_service_ends:"]


def resolve(found: list, reports: list, gh: GitHub) -> list:
    """Referme les alertes qui se résolvent d'elles-mêmes (AUTO_CLOSE) et que plus aucun rapport ne signale, à
    condition qu'une base ait été construite jusqu'au bout (« built ») : sans elle, on ne sait rien. Rend les clés
    refermées."""
    if not any(r.get("built") for r in reports):
        return []
    current = {a["key"] for a in found}
    # Une ligne bloquée pour un jour sans trajet garde son alerte des jours sans trajet ouverte (voir alerts).
    current |= {f"line_days_missing:{_line(e.get('detail'))}" for r in reports for e in r.get("errors", [])
                if e.get("code") == "line_day_missing"}
    closed = []
    for key, number in sorted(gh.open_issues().items()):
        if key.startswith(AUTO_CLOSE) and key not in current:
            gh.close(number, next(c for k, c in CLOSE_COMMENTS.items() if key.startswith(k)))
            closed.append(key)
    return closed


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--report", action="append", type=Path, default=[])
    ap.add_argument("--repo")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--pipeline", help="nom du traitement dont on signale l'état (timetable, plans)")
    ap.add_argument("--status", choices=("success", "failure", "cancelled", "skipped"))
    ap.add_argument("--run-url", default="")
    args = ap.parse_args()
    if args.pipeline:
        token = os.environ.get("GITHUB_TOKEN")
        if args.dry_run or not args.repo or not token:
            print(f"traitement {args.pipeline} : {args.status} (affichage seulement)")
            return 0
        try:
            print(f"traitement {args.pipeline} : {args.status}, alerte {pipeline_status(args.pipeline, args.status, args.run_url, GitHub(args.repo, token))}")
        except (urllib.error.URLError, OSError, ValueError) as e:
            print(f"État du traitement non signalé : {e}", file=sys.stderr)
        return 0
    reports = [json.loads(p.read_text(encoding="utf-8")) for p in args.report if p.exists()]
    found = alerts(reports)
    for a in found:
        print(f"alerte {a['key']} : {a['title']}")
    if args.dry_run or not args.repo:
        print(f"{len(found)} alerte(s) de ligne (affichage seulement)")
        return 0
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        print("GITHUB_TOKEN absent : alertes non publiées", file=sys.stderr)
        return 1
    try:
        gh = GitHub(args.repo, token)
        opened = publish(found, gh) if found else []
        closed = resolve(found, reports, gh)
    except (urllib.error.URLError, OSError, ValueError) as e:
        print(f"Alertes non publiées : {e}", file=sys.stderr)
        return 1
    for a in opened:
        print(f"issue #{a['number']} ouverte : {a['title']}")
    for key in closed:
        print(f"alerte refermée : {key}")
    print(f"{len(found)} alerte(s) de ligne, {len(opened)} nouvelle(s) issue(s), {len(closed)} refermée(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
