#!/usr/bin/env python3
"""
Teste les alertes de lignes (D-5, tools/pipeline/line_alerts.py), sans réseau :

1. sur le rapport réel de la base construite le 15 octobre 2026 depuis le GTFS de juin 2026
   (tests/alerts/report-gtfs-2026-06.json) : IDFM y annonçait « EX 100 (future 700) » et « EX 19 (future 7719) »,
   renumérotations effectives le 24 août 2026 (spec R-14) ;
2. sur des rapports fictifs : chaque motif, dédoublonnage, lignes sans identifiant ignorées ;
3. face à une API GitHub simulée : une issue par alerte nouvelle, aucune pour une alerte déjà ouverte.

    python3 tests/test_line_alerts.py
"""

from __future__ import annotations

import io
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "pipeline"))
import line_alerts as la  # noqa: E402

failures, passed = [], 0


def check(name, got, expected):
    global passed
    if got == expected:
        passed += 1
    else:
        failures.append(f"{name}\n    obtenu  : {got!r}\n    attendu : {expected!r}")


# 1. Rapport réel
june = json.loads((ROOT / "tests" / "alerts" / "report-gtfs-2026-06.json").read_text(encoding="utf-8"))
found = la.alerts([june])
check("juin 2026 : deux renumérotations annoncées, rien d'autre", [a["key"] for a in found],
      ["route_renumbering_announced:BUS_EX100", "route_renumbering_announced:BUS_EX19"])
check("juin 2026 : titre", found[0]["title"], "Ligne BUS_EX100 : renumérotation annoncée « EX 100 » → « 700 »")

# 2. Motifs
timetable = {"errors": [{"code": "route_missing", "detail": {"line": "BUS_350", "route_id": "IDFM:C01110"}},
                        {"code": "line_without_trips", "detail": "BUS_351"},
                        {"code": "place_stop_missing", "detail": {"place": "cdg-t1", "stop": "IDFM:1"}}],
             "warnings": [{"code": "route_renamed", "detail": {"line": "BUS_9501", "before": "9501", "now": "1601"}},
                          {"code": "line_service_ends", "detail": {"line": "T9", "last_service_date": "2026-11-01",
                                                                   "operator_last_date": "2026-11-20", "operator": "Keolis"}},
                          {"code": "line_retired", "detail": {"line": "BUS_A01", "before": 120}},
                          {"code": "route_renamed", "detail": {"line": "BUS_9501", "before": "9501", "now": "1601"}}]}
plans = {"errors": [], "warnings": [{"code": "line_name_differs", "detail": {"line": "BUS_9501", "lines_json": "9501",
                                                                             "idfm_referential": "1601"}},
                                    {"code": "plan_old", "detail": {"plan": "BUS_N1", "date": "2021-01-01"}}]}
got = la.alerts([timetable, plans])
check("motifs : une alerte par (ligne, motif), triées, autres codes ignorés", [a["key"] for a in got], [
    "route_missing:BUS_350", "line_without_trips:BUS_351", "line_name_differs:BUS_9501", "route_renamed:BUS_9501",
    "line_service_ends:T9"])
check("fin de service : transporteur et dates dans le corps",
      all(x in got[-1]["body"] for x in ("Keolis", "2026-11-01", "2026-11-20")), True)
check("rapports vides", la.alerts([{"errors": [], "warnings": []}]), [])


# 3. API simulée
class FakeApi:
    def __init__(self, open_bodies):
        self.open_bodies, self.created, self.calls = open_bodies, [], []

    def __call__(self, req, timeout=30):
        self.calls.append((req.get_method(), req.full_url))
        check(f"en-tête d'authentification ({req.get_method()})", req.get_header("Authorization"), "Bearer jeton")
        if req.get_method() == "GET":
            body = [{"number": i + 1, "body": b} for i, b in enumerate(self.open_bodies)]
        else:
            payload = json.loads(req.data.decode("utf-8"))
            self.created.append(payload)
            body = {"number": 100 + len(self.created)}

        class R(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        return R(json.dumps(body).encode("utf-8"))


api = FakeApi([f"Déjà signalé.\n\n{la.KEY_PREFIX}route_missing:BUS_350 -->", "issue sans clé"])
opened = la.publish(got, la.GitHub("arpconnect/airport-connect-data", "jeton", opener=api))
check("API : alerte déjà ouverte non republiée", [a["key"] for a in opened], [a["key"] for a in got[1:]])
check("API : numéros des issues créées", [a["number"] for a in opened], [101, 102, 103, 104])
check("API : étiquette et clé dans le corps",
      all(c["labels"] == [la.LABEL] and f"{la.KEY_PREFIX}{k} -->" in c["body"] for c, k in zip(api.created, [a["key"] for a in opened])),
      True)
check("API : lecture des issues ouvertes de l'étiquette", api.calls[0],
      ("GET", "https://api.github.com/repos/arpconnect/airport-connect-data/issues?state=open&labels=alerte-ligne&per_page=100&page=1"))

# 4. Alertes refermées d'elles-mêmes : seulement « fin de service », seulement après une base construite jusqu'au bout
bodies = [f"x\n\n{la.KEY_PREFIX}line_service_ends:T11 -->", f"x\n\n{la.KEY_PREFIX}line_service_ends:T9 -->",
          f"x\n\n{la.KEY_PREFIX}route_missing:BUS_350 -->"]
api = FakeApi(bodies)
closed = la.resolve(got, [{"built": True, "errors": [], "warnings": []}], la.GitHub("o/r", "jeton", opener=api))
check("refermée : la fin de service du T11 n'est plus signalée (celle du T9 l'est encore, route_missing reste)", closed,
      ["line_service_ends:T11"])
check("refermée : un commentaire puis la fermeture de l'issue n° 1", [(m, u.rsplit("/issues/", 1)[1]) for m, u in api.calls[1:]],
      [("POST", "1/comments"), ("PATCH", "1")])
check("refermée : état « closed »", api.created[-1].get("state"), "closed")
api = FakeApi(bodies)
# 4 bis. Ligne à venir publiée dans le GTFS : une alerte qui dit comment la basculer
pub = {"errors": [], "warnings": [{"code": "future_line_published", "detail": {
    "line": "METRO_18", "route_id": "IDFM:C02833", "short_name": "18", "long_name": "18", "color": "00A092", "trips": 1200}}]}
got4 = la.alerts([pub])
check("ligne à venir publiée : une alerte", [a["key"] for a in got4], ["future_line_published:METRO_18"])
check("ligne à venir publiée : marche à suivre", all(x in got4[0]["body"] for x in ("IDFM:C02833", "idfm_route_id", "active")), True)

# 5. Nom d'arrêt corrigé : IDFM a changé le nom ; refermée d'elle-même une fois la correction retirée
stale = {"errors": [], "warnings": [{"code": "stop_name_override_stale", "detail": {
    "stop": "IDFM:34198", "line": "IDFM:34198", "expected": "CDG T1 - RoissyBus (Niveau Arrivées - Porte 32)",
    "now": "CDG T1 (Niveau Arrivées - Porte 32)", "name": "CDG T1 - Porte 32 (arrivées)"}}]}
got5 = la.alerts([stale])
check("nom corrigé : une alerte par quai", [a["key"] for a in got5], ["stop_name_override_stale:IDFM:34198"])
check("nom corrigé : ancien et nouveau noms dans le corps",
      all(x in got5[0]["body"] for x in ("CDG T1 (Niveau Arrivées - Porte 32)", "stop_name_overrides")), True)
api5 = FakeApi([f"x\n\n{la.KEY_PREFIX}stop_name_override_stale:IDFM:34198 -->"])
check("nom corrigé : refermée quand la correction n'est plus signalée",
      la.resolve([], [{"built": True, "errors": [], "warnings": []}], la.GitHub("o/r", "jeton", opener=api5)),
      ["stop_name_override_stale:IDFM:34198"])
api = FakeApi(bodies)
check("non refermée sans base construite jusqu'au bout",
      la.resolve([], [{"built": False, "errors": [], "warnings": []}], la.GitHub("o/r", "jeton", opener=api)), [])
check("non refermée : aucun appel", api.calls, [])

# 5 bis. Jours sans trajet (R-171, 2 décembre 2026) : alerte simple, ou blocage qui la remplace ; refermées d'elles-mêmes
days = {"built": True, "errors": [], "warnings": [{"code": "line_days_missing", "detail": {
    "line": "BUS_350", "dates": ["2026-12-15", "2026-12-16"]}}]}
got6 = la.alerts([days])
check("jours sans trajet : une alerte, premier jour et nombre d'autres dans le titre",
      [(a["key"], a["title"]) for a in got6],
      [("line_days_missing:BUS_350", "Ligne BUS_350 : aucun trajet le 2026-12-15 et 1 autre(s) jour(s)")])
blocked = {"built": True, "errors": [{"code": "line_day_missing", "detail": {"line": "BUS_350", "date": "2026-12-03",
                                                                                "trips_before": 212}}],
           "warnings": days["warnings"]}
got7 = la.alerts([blocked])
check("jour sans trajet bloquant : l'alerte de blocage seule", [a["key"] for a in got7], ["line_day_missing:BUS_350"])
check("jour sans trajet bloquant : date, trajets de la base en ligne et base gardée dans le corps",
      all(x in got7[0]["body"] for x in ("2026-12-03", "212", "garde la base en ligne")), True)
api7 = FakeApi([f"x\n\n{la.KEY_PREFIX}line_days_missing:BUS_350 -->", f"x\n\n{la.KEY_PREFIX}line_day_missing:BUS_9 -->"])
check("blocage : l'alerte des jours sans trajet de la même ligne reste ouverte, celle d'un blocage levé se referme",
      la.resolve(got7, [blocked], la.GitHub("o/r", "jeton", opener=api7)), ["line_day_missing:BUS_9"])
api8 = FakeApi([f"x\n\n{la.KEY_PREFIX}line_days_missing:BUS_350 -->"])
check("jours sans trajet : refermée quand plus aucun trou n'est signalé",
      la.resolve([], [{"built": True, "errors": [], "warnings": []}], la.GitHub("o/r", "jeton", opener=api8)),
      ["line_days_missing:BUS_350"])

# 5 ter. Ligne datée pas encore publiée (R-14, 5 décembre 2026) : alerte à 3 jours ou moins, refermée d'elle-même
def waiting(days_left):
    return {"built": True, "errors": [], "warnings": [{"code": "line_not_yet_published", "detail": {
        "line": "BUS_7813", "route_id": "IDFM:C02893", "service_from": "2027-01-04", "days_left": days_left}}]}
check("ligne datée pas encore publiée, à 7 jours : pas d'alerte", la.alerts([waiting(7)]), [])
got9 = la.alerts([waiting(3)])
check("ligne datée pas encore publiée, à 3 jours : une alerte datée",
      [(a["key"], a["title"]) for a in got9],
      [("line_not_yet_published:BUS_7813", "Ligne BUS_7813 : pas encore publiée par IDFM, mise en service le 2027-01-04")])
check("ligne datée pas encore publiée : blocage à venir annoncé dans le corps", "route_missing" in got9[0]["body"], True)
api9 = FakeApi([f"x\n\n{la.KEY_PREFIX}line_not_yet_published:BUS_7813 -->"])
check("ligne datée publiée : alerte refermée",
      la.resolve([], [{"built": True, "errors": [], "warnings": []}], la.GitHub("o/r", "jeton", opener=api9)),
      ["line_not_yet_published:BUS_7813"])

# 5 quater. Succession en suspens (28 décembre 2026) : alerte dès le jour du relais, refermée d'elle-même
suspended = {"built": True, "errors": [], "warnings": [{"code": "line_succession_suspended", "detail": {
    "line": "BUS_5154", "successor": "BUS_7813", "successor_route_id": "IDFM:C02893", "from": "2027-01-04", "kept": True}}]}
got10 = la.alerts([suspended])
check("succession en suspens : une alerte, titre",
      [(a["key"], a["title"]) for a in got10],
      [("line_succession_suspended:BUS_5154", "Lignes BUS_5154 et BUS_7813 en suspens : BUS_7813 pas encore publiée par IDFM")])
check("succession en suspens : publication non bloquée annoncée", "La publication des horaires continue" in got10[0]["body"], True)
interim = {"built": True, "errors": [], "warnings": [{"code": "line_succession_suspended", "detail": {
    "line": "BUS_5154", "successor": "BUS_7813", "successor_route_id": "IDFM:C02893", "from": "2027-01-04", "kept": True,
    "interim": True}}]}
got11 = la.alerts([interim])
check("intérim (2 janvier 2027) : même clé, titre et texte de l'intérim",
      ([(a["key"], a["title"]) for a in got11], "reste en service" in got11[0]["body"]),
      ([("line_succession_suspended:BUS_5154", "Ligne BUS_7813 en suspens, BUS_5154 maintenue : BUS_7813 pas encore publiée par IDFM")], True))
api10 = FakeApi([f"x\n\n{la.KEY_PREFIX}line_succession_suspended:BUS_5154 -->"])
check("succession en suspens : refermée quand la remplaçante est publiée",
      la.resolve([], [{"built": True, "errors": [], "warnings": []}], la.GitHub("o/r", "jeton", opener=api10)),
      ["line_succession_suspended:BUS_5154"])

# 5. Panne de la chaîne : une issue au premier échec, refermée au premier succès
api = FakeApi([])
gh = la.GitHub("o/r", "jeton", opener=api)
check("panne : issue ouverte au premier échec", la.pipeline_status("timetable", "failure", "https://run/1", gh), "opened")
check("panne : titre et clé", (api.created[0]["title"], f"{la.KEY_PREFIX}pipeline_failure:timetable -->" in api.created[0]["body"]),
      ("Publication des horaires en panne", True))
api = FakeApi([f"x\n\n{la.KEY_PREFIX}pipeline_failure:timetable -->"])
gh = la.GitHub("o/r", "jeton", opener=api)
check("panne : pas de doublon tant que l'issue est ouverte", la.pipeline_status("timetable", "failure", "", gh), "unchanged")
check("panne : l'échec des plans a sa propre issue", la.pipeline_status("plans", "failure", "", gh), "opened")
check("panne : refermée au premier succès", la.pipeline_status("timetable", "success", "https://run/2", gh), "closed")
check("panne : un succès sans issue ouverte ne fait rien", la.pipeline_status("plans", "success", "", la.GitHub("o/r", "jeton", opener=FakeApi([]))), "unchanged")
check("panne : un traitement annulé ne change rien", la.pipeline_status("timetable", "cancelled", "", gh), "unchanged")

for f in failures:
    print("ÉCHEC", f)
print(f"{passed} contrôles conformes, {len(failures)} échec(s)")
sys.exit(1 if failures else 0)
