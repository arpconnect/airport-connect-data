#!/usr/bin/env python3
"""
Teste le relevé de fraîcheur (tools/pipeline/siri_freshness.py), sans réseau : écriture des quais, lecture non partagée
(trois écritures acceptées par PRIM, en alternance), réponse répétée écartée, refus de PRIM expliqué, passages retenus (ligne, classe R-159, horizon de 20 min), rythme de mise
à jour, changements d'annonce, part des lectures avec du neuf, âge vu selon le rythme de relecture, arrêt sur 429.

    python3 tests/test_siri_freshness.py
"""

from __future__ import annotations

import io
import json
import sys
import urllib.parse
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "pipeline"))
import siri_freshness as sf  # noqa: E402

failures, passed = [], 0


def check(name, got, expected):
    global passed
    if got == expected:
        passed += 1
    else:
        failures.append(f"{name} : obtenu {got!r}, attendu {expected!r}")


def iso(t: int) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


T0 = 1_798_822_800                # 1er janvier 2027, 18:00 heure de Paris
QUAI = {"line": "RER_B", "stop_point": "IDFM:monomodalStopPlace:43231", "route_id": "IDFM:C01743"}


def visit(journey, recorded, aimed, expected, line="C01743", ref="STIF:StopArea:SP:43231:"):
    return {"RecordedAtTime": iso(recorded), "MonitoringRef": {"value": ref},
            "MonitoredVehicleJourney": {"LineRef": {"value": f"STIF:Line::{line}:"},
                                        "FramedVehicleJourneyRef": {"DatedVehicleJourneyRef": journey},
                                        "MonitoredCall": {"AimedDepartureTime": iso(aimed), "ExpectedDepartureTime": iso(expected)}}}


def body(now, visits):
    return json.dumps({"Siri": {"ServiceDelivery": {"ResponseTimestamp": iso(now),
                                                    "StopMonitoringDelivery": [{"MonitoredStopVisit": visits}]}}})


# -- quais --------------------------------------------------------------------------------------------------------
check("quai RER", sf.parse_quai("RER_B:IDFM:monomodalStopPlace:43231:IDFM:C01743"), QUAI)
check("quai bus", sf.parse_quai("BUS_350:IDFM:14648:IDFM:C01298"),
      {"line": "BUS_350", "stop_point": "IDFM:14648", "route_id": "IDFM:C01298"})
for bad in ("RER_B", "RER_B:IDFM:43231", "RER_B:stop:1:IDFM:C01743"):
    try:
        sf.parse_quai(bad)
        failures.append(f"quai mal écrit accepté : {bad}")
    except ValueError:
        globals()["passed"] += 1

# -- veille face à un proxy simulé ----------------------------------------------------------------------------------
class Clock:
    def __init__(self):
        self.t = float(T0)

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


clock = Clock()
urls = []


class Resp(io.BytesIO):
    status = 200
    headers = {"x-airportconnect-cache": "PRIM"}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def opener(req, timeout=None):
    urls.append(req.full_url)
    now = int(clock())
    k = (now - T0) // 10
    # Course A enregistrée toutes les 20 s, annonce repoussée de 30 s à la 3e lecture ; B mesurée mais hors horizon ;
    # C d'une autre ligne ; D « ancienne » (prévue = annoncée, enregistrement vieux) : écartées.
    rec_a = T0 + 20 * (k // 2) - 5
    exp_a = T0 + 600 + (30 if k >= 2 else 0)
    visits = [visit("A", rec_a, T0 + 600, exp_a),
              visit("B", now - 3, T0 + 3600, T0 + 3660),
              visit("C", now - 3, T0 + 300, T0 + 330, line="C01742"),
              visit("D", T0 - 7200, T0 + 400, T0 + 400)]
    return Resp(body(now, visits).encode())


run = sf.watch([QUAI], "https://proxy.test/", minutes=1, clock=clock, sleep=clock.sleep, opener=opener)
check("lectures", run["requests"], 6)
check("sans échec", (run["errors"], run["rate_limited"]), (0, False))
queries = [urllib.parse.urlparse(u).query for u in urls]
check("trois écritures, chacune toutes les 30 s", (len(set(queries[:3])), queries[:3] == queries[3:6]), (3, True))
check("référence du quai partout", {tuple(urllib.parse.parse_qs(q)["MonitoringRef"]) for q in queries}, {("STIF:StopArea:SP:43231:",)})
check("filtre de la ligne relevée", {tuple(urllib.parse.parse_qs(q).get("LineRef", [])) for q in queries}, {(), ("STIF:Line::C01743:",)})
check("aucun paramètre inconnu de PRIM", {k for q in queries for k in urllib.parse.parse_qs(q)}, {"MonitoringRef", "LineRef"})
check("provenance", run["origins"], {"PRIM": 6})
check("passages retenus", {j for _, seen in run["reads"][QUAI["stop_point"]] for j in seen}, {"A"})

a = sf.analyse(run["reads"][QUAI["stop_point"]])
check("rythme de mise à jour", (a["update_interval_s"]["n"], a["update_interval_s"]["median"]), (2, 20))
check("part des lectures avec du neuf", a["fresh_share"], 0.4)
check("âge à la lecture", (a["age_at_read_s"]["p10"], a["age_at_read_s"]["max"]), (5, 15))
check("âge vu à 10 s", a["mean_age_seen_s"]["10"], 15)
check("âge vu à 30 s", a["mean_age_seen_s"]["30"], 25)
check("un seul changement d'annonce : pas d'intervalle", a["announcement_change_s"], {"n": 0})

rep = sf.report([QUAI], run)
md = sf.markdown(rep)
check("synthèse", ("RER_B" in md, "40 %" in md, "20 s" in md), (True, True, True))

# -- réponse partagée répétée, refus de PRIM ----------------------------------------------------------------------
clock3 = Clock()
frozen = body(T0, [visit("A", T0 - 5, T0 + 600, T0 + 630)])


def same(req, timeout=None):
    return Resp(frozen.encode())


run3 = sf.watch([QUAI], "https://proxy.test", 0.5, clock=clock3, sleep=clock3.sleep, opener=same)
# Réponse plus ancienne que la précédente (autre écriture encore partagée) : écartée, pas de fausse mise à jour.
clock4 = Clock()
seq = [body(T0, [visit("A", T0 - 5, T0 + 600, T0 + 630)]), body(T0 - 20, [visit("A", T0 - 45, T0 + 600, T0 + 630)]),
       body(T0 + 20, [visit("A", T0 + 15, T0 + 600, T0 + 630)])]


def older(req, timeout=None):
    return Resp(seq.pop(0).encode())


run4 = sf.watch([QUAI], "https://proxy.test", 0.5, clock=clock4, sleep=clock4.sleep, opener=older)
a4 = sf.analyse(run4["reads"][QUAI["stop_point"]])
check("réponse plus ancienne écartée", (run4["repeats"], a4["update_interval_s"]["n"], a4["update_interval_s"]["median"]), (1, 1, 20))
check("réponse répétée non comptée", (run3["requests"], run3["repeats"], len(run3["reads"][QUAI["stop_point"]])), (3, 2, 1))

refused = json.dumps({"Siri": {"ServiceDelivery": {"ResponseTimestamp": iso(T0), "StopMonitoringDelivery": [
    {"ErrorCondition": {"ErrorInformation": {"ErrorText": "Trop de paramètres renseignés"}}}]}}})
check("raison d'un refus de PRIM", "Trop de paramètres" in sf.why(refused), True)

# -- arrêt sur 429 --------------------------------------------------------------------------------------------------
import urllib.error  # noqa: E402


def limited(req, timeout=None):
    raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, None)


clock2 = Clock()
run2 = sf.watch([QUAI, dict(QUAI, stop_point="IDFM:14648")], "https://proxy.test", 30, clock=clock2, sleep=clock2.sleep, opener=limited)
check("arrêt au premier 429", (run2["requests"], run2["rate_limited"]), (1, True))

# -- sonde : disparition d'une course par rapport à l'heure annoncée (départ réel) ----------------------------------
clock4 = Clock()
STATION = "IDFM:monomodalStopPlace:43231"


def departing(req, timeout=None):
    # Course A annoncée à T0 + 30 (théorique T0), encore listée jusqu'à T0 + 45, disparue ensuite.
    now = int(clock4())
    visits = [visit("A", now - 2, T0, T0 + 30)] if now < T0 + 50 else []
    return Resp(body(now, visits).encode())


run4 = sf.probe([STATION], "IDFM:C01743", "https://proxy.test", 2, clock=clock4, sleep=clock4.sleep, opener=departing,
                interval=15)
t4 = sf.probe_report([STATION], run4)["timing"]
check("sonde : relecture à l'intervalle donné", run4["requests"], 8)
check("sonde : course encore listée après l'heure annoncée", (t4["listed_after_expected_s"]["n"], t4["listed_after_expected_s"]["max"]), (1, 15))
check("sonde : disparition", (t4["disappearance"]["n"], t4["disappearance"]["gone_after_expected_median"],
                              t4["disappearance"]["last_seen_vs_expected_median"]), (1, 30, 15))
check("sonde : annoncée ≠ théorique", t4["expected_equals_aimed"], {"n": 4, "equal": 0})
check("sonde : trace de la disparition", [r["read_minus_expected_s"] for r in t4["traces"][0]["reads"]], [-30, -15, 0, 15])
check("sonde : champ VehicleAtStop absent", t4["vehicle_at_stop"], {"absent": 4})

if failures:
    print("\n".join(failures))
    print(f"{len(failures)} échec(s), {passed} réussi(s)")
    sys.exit(1)
print(f"{passed} vérifications réussies")
