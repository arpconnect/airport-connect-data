#!/usr/bin/env python3
"""
Teste le relevé de la requête ligne (tools/pipeline/line_request_survey.py), sans réseau : lecture d'une réponse
EstimatedTimetable construite (courses d'une autre ligne écartées, règle R-159, arrivée seule au terminus), description
de couverture, suivi d'une course d'arrêt en arrêt (arrêt passé, course disparue, écarts par délai et par arrêts), et
veille face à un proxy simulé (horloge simulée, arrêt sur 429).

    python3 tests/test_line_request_survey.py
"""

from __future__ import annotations

import io
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "pipeline"))
import line_request_survey as lr  # noqa: E402

failures, passed = [], 0


def check(name, got, expected):
    global passed
    if got == expected:
        passed += 1
    else:
        failures.append(f"{name}\n    obtenu  : {got!r}\n    attendu : {expected!r}")


T0 = 1_798_800_000
ROUTE = "IDFM:C01743"


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


def call(stop, aimed, expected, status=None, arrival_only=False):
    c = {"StopPointRef": {"value": f"STIF:StopArea:SP:{stop}:"}, "Order": stop}
    if arrival_only:
        c["AimedArrivalTime"], c["ExpectedArrivalTime"] = iso(aimed), iso(expected)
    else:
        c["AimedDepartureTime"] = iso(aimed)
        if expected is not None:
            c["ExpectedDepartureTime"] = iso(expected)
    if status:
        c["DepartureStatus"] = status
    return c


def journey(jid, calls, route=ROUTE, recorded=None, dest="Aéroport CDG 2"):
    return {"LineRef": {"value": f"STIF:Line::{route.split(':')[-1]}:"}, "DirectionRef": {"value": "A"},
            "DatedVehicleJourneyRef": {"value": jid}, "DestinationName": [{"value": dest}],
            "RecordedAtTime": iso(recorded if recorded is not None else T0 - 3600),
            "EstimatedCalls": {"EstimatedCall": calls}}


def document(now, journeys):
    return json.dumps({"Siri": {"ServiceDelivery": {"ResponseTimestamp": iso(now), "EstimatedTimetableDelivery": [
        {"EstimatedJourneyVersionFrame": [{"EstimatedVehicleJourney": journeys}]}]}}})


# 1. Lecture
doc = document(T0, [
    journey("J1", [call(1, T0 + 60, T0 + 120), call(2, T0 + 300, T0 + 300), call(3, T0 + 600, T0 + 600, arrival_only=True)]),
    journey("J2", [call(1, T0 + 900, T0 + 900)], recorded=T0 - 60),
    journey("J3", [call(1, T0 + 900, None, status="noReport")]),
    journey("X", [call(1, T0, T0)], route="IDFM:C99999"),
])
p = lr.parse(doc, ROUTE)
check("autre ligne écartée", p["other_lines"], 1)
check("trois courses de la ligne", [j["id"] for j in p["journeys"]], ["J1", "J2", "J3"])
check("R-159 : écart mesuré, égal et ancien théorique", [c["measured"] for c in p["journeys"][0]["calls"]], [True, False, False])
check("arrivée seule au terminus lue", p["journeys"][0]["calls"][2]["expected"], T0 + 600)
check("R-159 : égal mais enregistré il y a 1 min", p["journeys"][1]["calls"][0]["measured"], True)
check("noReport : pas mesuré", p["journeys"][2]["calls"][0]["measured"], False)
check("terminus", p["journeys"][0]["destination"], "Aéroport CDG 2")
check("JSON illisible", lr.parse("<html>", ROUTE)["error"], "JSON illisible")
check("autre livraison", lr.parse(json.dumps({"Siri": {"ServiceDelivery": {"StopMonitoringDelivery": []}}}), ROUTE)["error"],
      "pas d'EstimatedTimetableDelivery (StopMonitoringDelivery)")

# 2. Description de couverture
d = lr.describe(200, doc.encode(), 0.42, ROUTE)
check("couverture : courses", d["journeys"], 3)
check("couverture : arrêts par course", d["calls_per_journey"], [1, 1, 3])
check("couverture : annoncés autrement que prévu", d["calls_differ"], 1)
check("couverture : références de gare", d["stop_refs"], ["SP"])
check("couverture : horizon", d["horizon_min"], 15)
check("couverture : HTTP 404", lr.describe(404, b"not found", 0.1, ROUTE)["error"], "not found")

# 3. Suivi : la course J1 passe l'arrêt 1 puis l'arrêt 2 ; J9 disparaît sans rien apprendre.
tr = lr.Tracker()
for i in range(20):
    now = T0 + 30 * i
    calls = []
    if now < T0 + 310:                      # arrêt 1, départ annoncé T0+300 (mesuré, écart à l'heure prévue)
        calls.append(call(1, T0 + 240, T0 + 300 if i < 5 else T0 + 310))
    calls.append(call(2, T0 + 540, T0 + 600))    # arrêt 2 toujours en tête ensuite
    js = [journey("J1", calls, recorded=now - 20)]
    if i < 3:
        js.append(journey("J9", [call(5, T0 + 100, T0 + 130)]))
    tr.feed(lr.parse(document(now, js), ROUTE), now)
st = tr.stats()
check("suivi : un arrêt passé (la course disparue n'apprend rien)", st["passed_stops"], 1)
check("suivi : départ retenu = dernière annonce", tr.passed[0][2], T0 + 310)
check("suivi : écart 1 min avant (annonce T0+310 lue à T0+240/T0+270)", st["by_lead"]["60"]["median_abs_s"], 0)
check("suivi : écart 5 min avant (annonce T0+300 lue vers T0+0)", st["by_lead"]["300"]["median_abs_s"], 10)
check("suivi : un arrêt d'avance", st["by_stops_ahead"]["1"]["n"] > 0, True)
check("suivi : course placée après le premier arrêt passé", 0 < st["placed_share"] < 1, True)
check("suivi : course disparue oubliée", "J9" in tr.seen, False)

# 4. Veille face à un proxy simulé : horloge simulée, 429 à la troisième requête.
class Clock:
    def __init__(self):
        self.t = T0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


clock = Clock()
count = {"n": 0}


class Resp(io.BytesIO):
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def opener(req, timeout=None):
    count["n"] += 1
    if count["n"] == 3:
        import urllib.error
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(b""))
    check("requête : LineRef de la ligne", "LineRef=STIF%3ALine%3A%3AC01743%3A" in req.full_url, True)
    return Resp(document(int(clock()), [journey("J1", [call(1, int(clock()) + 60, int(clock()) + 60)])]).encode())


rep = lr.track("https://proxy.example", ["RER_B"], 10, opener=opener, clock=clock, sleep=clock.sleep)
check("veille : arrêtée au premier 429", (rep["rate_limited"], rep["requests"]), (True, 3))
check("veille : taille relevée", rep["lines"]["RER_B"]["median_bytes"] > 0, True)
check("veille : ligne inconnue ignorée", list(lr.track("https://p", ["INCONNUE"], 0, opener=opener, clock=clock,
                                                       sleep=clock.sleep)["lines"]), [])
check("rapports lisibles", ("| RER_B |" in lr.track_md(rep), "# Requête ligne" in lr.coverage_md(
    {"at": T0, "lines": {"RER_B": {"route_id": ROUTE, **d}}})), (True, True))

if failures:
    print(f"{len(failures)} échec(s), {passed} réussi(s)")
    print("\n".join(failures))
    sys.exit(1)
print(f"test_line_request_survey : {passed} vérifications réussies")
