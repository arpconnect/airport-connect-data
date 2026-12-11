#!/usr/bin/env python3
"""
Teste la capture brute du temps réel (tools/pipeline/siri_capture.py), sans réseau : réponse gardée telle quelle,
échec noté, arrêt au premier 429, limite de requêtes par minute.

    python3 tests/test_siri_capture.py
"""

from __future__ import annotations

import io
import json
import sys
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "pipeline"))
import siri_capture as sc  # noqa: E402

failures, passed = [], 0


def check(name, got, expected):
    global passed
    if got == expected:
        passed += 1
    else:
        failures.append(f"{name}\n    obtenu  : {got!r}\n    attendu : {expected!r}")


VISIT = {"MonitoredVehicleJourney": {"LineRef": {"value": "STIF:Line::C01200:"},
                                     "MonitoredCall": {"ExpectedDepartureTime": "2026-12-07T18:20:00.000Z",
                                                       "AimedDepartureTime": "2026-12-07T18:25:00.000Z"}}}
BODY = json.dumps({"Siri": {"ServiceDelivery": {"ResponseTimestamp": "2026-12-07T18:21:00.000Z",
                                                "StopMonitoringDelivery": [{"MonitoredStopVisit": [VISIT]}]}}})


class Clock:
    def __init__(self):
        self.t = 1_000.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


def opener_with(answers):
    seq = iter(answers)

    def opener(req, timeout=30):
        code = next(seq)
        if code != 200:
            raise urllib.error.HTTPError(req.full_url, code, "x", {}, None)

        class R(io.BytesIO):
            status = 200

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        return R(BODY.encode("utf-8"))
    return opener


clock = Clock()
out = io.StringIO()
stats = sc.capture(["IDFM:37487", "IDFM:7862"], "https://proxy", 1, 30, out, clock=clock, sleep=clock.sleep,
                   opener=opener_with([200, 503, 200, 200]))
rows = [json.loads(line) for line in out.getvalue().splitlines()]
check("deux lectures de deux quais", (stats["polls"], stats["requests"], stats["errors"], len(rows)), (2, 4, 1, 4))
check("réponse gardée telle quelle", (rows[0]["response_ts"], rows[0]["visits"]), ("2026-12-07T18:21:00.000Z", [VISIT]))
check("échec noté, sans passages", (rows[1]["http"], "visits" in rows[1]), (503, False))

clock = Clock()
out = io.StringIO()
stats = sc.capture(["IDFM:37487", "IDFM:7862"], "https://proxy", 5, 30, out, clock=clock, sleep=clock.sleep,
                   opener=opener_with([200, 429, 200, 200] + [200] * 20))
check("un 429 : série arrêtée, attente forcée de 2 min, puis reprise",
      (stats["rate_limited"], stats["rate_limited_waits"], stats["requests"] > 4), (False, 1, True))
clock = Clock()
stats = sc.capture(["IDFM:37487", "IDFM:7862"], "https://proxy", 60, 30, io.StringIO(), clock=clock, sleep=clock.sleep,
                   opener=opener_with([429] * 5))
check("cinq 429 de suite : capture arrêtée", (stats["rate_limited"], stats["rate_limited_waits"], stats["requests"]), (True, 4, 5))

clock = Clock()
out = io.StringIO()
stats = sc.capture(["IDFM:37487"], "https://proxy", 300, 30, out, clock=clock, sleep=clock.sleep,
                   opener=opener_with([200] * 10), until=1_000.0 + 95)
check("date de fin avant la durée : arrêt à la date de fin", stats["polls"], 4)
check("date de fin en heure de Paris", sc.until_arg("2026-12-10T01:00"), 1796860800.0)
check("date de fin avec décalage", sc.until_arg("2026-12-10T00:00:00+00:00"), 1796860800.0)

LINE_BODY = json.dumps({"Siri": {"ServiceDelivery": {"ResponseTimestamp": "2026-12-11T18:21:00.000Z",
                                                     "EstimatedTimetableDelivery": [{"x": 1}]}}})


def line_opener(req, timeout=30):
    class R(io.BytesIO):
        status = 200
        headers = {"X-RateLimit-Remaining": "999", "Content-Type": "application/json"}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    check("requête ligne : chemin et LineRef", req.full_url,
          "https://proxy/requete-ligne?LineRef=STIF%3ALine%3A%3AC01299%3A")
    return R(LINE_BODY.encode("utf-8"))


clock = Clock()
out = io.StringIO()
sc.capture(["LINE:C01299"], "https://proxy", 0.4, 30, out, clock=clock, sleep=clock.sleep, opener=line_opener)
row = json.loads(out.getvalue().splitlines()[0])
check("requête ligne : réponse gardée entière, en-têtes de quota", (row["line"], row["response_ts"],
      row["delivery"]["EstimatedTimetableDelivery"], row["headers"]),
      ("C01299", "2026-12-11T18:21:00.000Z", [{"x": 1}], {"x-ratelimit-remaining": "999"}))
check("cibles : quais et lignes", sc.quais_arg("IDFM:1,LINE:C01299"), ["IDFM:1", "LINE:C01299"])
try:
    sc.quais_arg("LINE:../x")
    check("ligne mal formée refusée", False, True)
except Exception:
    check("ligne mal formée refusée", True, True)

try:
    sc.capture([f"IDFM:{i}" for i in range(60)], "https://proxy", 1, 30, io.StringIO())
    check("plus de 100 requêtes par minute refusées", False, True)
except ValueError:
    check("plus de 100 requêtes par minute refusées", True, True)

for f in failures:
    print("ÉCHEC", f)
print(f"{passed} contrôles conformes, {len(failures)} échec(s)")
sys.exit(1 if failures else 0)
