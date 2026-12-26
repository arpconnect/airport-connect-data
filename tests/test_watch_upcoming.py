#!/usr/bin/env python3
"""
Teste la surveillance des dates d'ouverture des pages « Avant-première » (spec R-135,
tools/pipeline/watch_upcoming.py), sans réseau :

1. lecture du texte d'une page (balises, scripts, entités, espaces insécables, casse) ;
2. sur les pages du 6 décembre 2026 (tests/upcoming/pages-2026-12-06.json ; la page du CDG Express a été retirée de
   data/upcoming.json le 26 décembre 2026) : la page du CDG Express telle que relevée ce jour-là (« The CDG Express line
   is due to open on 28 March 2027 ») ne lève rien ; la même page sans la date lève une alerte ; une page injoignable
   n'en lève pas ; les surveillances de data/upcoming.json sont bien formées ;
3. face à une API GitHub simulée : une issue par date disparue, pas de doublon, refermeture quand la date revient ou
   que la ligne n'est plus surveillée, jamais quand la page est injoignable ni pour les clés des autres alertes.

    python3 tests/test_watch_upcoming.py
"""

from __future__ import annotations

import io
import json
import sys
import urllib.error
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "pipeline"))
import line_alerts as la  # noqa: E402
import watch_upcoming as wu  # noqa: E402

failures, passed = [], 0


def check(name, got, expected):
    global passed
    if got == expected:
        passed += 1
    else:
        failures.append(f"{name}\n    obtenu  : {got!r}\n    attendu : {expected!r}")


# 1. Texte d'une page
check("texte : balises, script, style, entités et espaces",
      wu.page_text("<html><style>p{}</style><script>var d='1 April 2027'</script><p>Due&nbsp;to open on\n"
                   "<b>28</b>  March 2027</p></html>"),
      "due to open on 28 march 2027")

# 2. Données : pages du 6 décembre 2026, puis surveillances du dépôt
doc = json.loads((ROOT / "tests" / "upcoming" / "pages-2026-12-06.json").read_text(encoding="utf-8"))
watched = [p["line"] for p in doc["pages"] if p.get("watch")]
check("pages du 6 décembre : CDG Express est surveillé", "CDG_EXPRESS" in watched, True)
repo_doc = json.loads((ROOT / "data" / "upcoming.json").read_text(encoding="utf-8"))
check("dépôt : la page du CDG Express est retirée (26 décembre 2026)",
      [p["line"] for p in repo_doc["pages"] if p["line"] == "CDG_EXPRESS"], [])
for p in doc["pages"] + repo_doc["pages"]:
    for w in p.get("watch") or []:
        check(f"{p['line']} : adresse https", w["url"].startswith("https://"), True)
        check(f"{p['line']} : au moins un texte attendu", bool(w["expect_any"]), True)
check("dépôt : aucune page surveillée, aucune alerte", wu.alerts(wu.check(repo_doc, lambda u: ""), repo_doc), [])

PAGE_OK = ("<html><body><h1>Departures and timetables</h1><p>The CDG Express line is due to open on "
           "28 March 2027</p></body></html>")
PAGE_MOVED = ("<html><body><h1>Departures and timetables</h1><p>The CDG Express line is due to open in "
              "spring 2027</p></body></html>")


def fetch_with(page):
    def fetch(url):
        if isinstance(page, Exception):
            raise page
        return page
    return fetch


rep = wu.check(doc, fetch_with(PAGE_OK))
check("page du 6 décembre : date trouvée", [(r["line"], r["state"], r["found"]) for r in rep["watch"]],
      [("CDG_EXPRESS", "ok", "28 March 2027")])
check("page du 6 décembre : aucune alerte", wu.alerts(rep, doc), [])

rep_moved = wu.check(doc, fetch_with(PAGE_MOVED))
moved = wu.alerts(rep_moved, doc)
check("date disparue : une alerte", [a["key"] for a in moved], ["upcoming_date_missing:CDG_EXPRESS"])
check("date disparue : le corps cite la date et l'adresse",
      ("2027-03-28" in moved[0]["body"], "cdgexpress.com" in moved[0]["body"], "data/upcoming.json" in moved[0]["body"]),
      (True, True, True))

rep_down = wu.check(doc, fetch_with(urllib.error.HTTPError("u", 403, "Forbidden", {}, None)))
check("page injoignable (403) : notée, sans alerte",
      ([r["state"] for r in rep_down["watch"]], wu.alerts(rep_down, doc)), (["unreachable"], []))
rep_timeout = wu.check(doc, fetch_with(TimeoutError("timed out")))
check("délai dépassé : noté comme injoignable", [r["state"] for r in rep_timeout["watch"]], ["unreachable"])

two = {"pages": [{"line": "X", "opening": {"date": "2027-01-01"},
                  "watch": [{"url": "https://a", "expect_any": ["1 January 2027"]},
                            {"url": "https://b", "expect_any": ["1er janvier 2027"]}]}]}
pages = {"https://a": "<p>1 January 2027</p>", "https://b": "<p>courant 2027</p>"}
got = wu.alerts(wu.check(two, lambda u: pages[u]), two)
check("deux pages surveillées, une sans la date : une seule alerte", [a["key"] for a in got], ["upcoming_date_missing:X"])


# 3. API simulée
class FakeApi:
    def __init__(self, open_bodies):
        self.open_bodies, self.created, self.closed = open_bodies, [], []

    def __call__(self, req, timeout=30):
        method = req.get_method()
        if method == "GET":
            body = [{"number": i + 1, "body": b} for i, b in enumerate(self.open_bodies)]
        else:
            payload = json.loads(req.data.decode("utf-8"))
            if method == "PATCH":
                self.closed.append(int(req.full_url.rsplit("/", 1)[1]))
            elif req.full_url.endswith("/issues"):
                self.created.append(payload)
            body = {"number": 100 + len(self.created)}

        class R(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        return R(json.dumps(body).encode("utf-8"))


key = f"{la.KEY_PREFIX}upcoming_date_missing:CDG_EXPRESS -->"
other = f"{la.KEY_PREFIX}line_not_yet_published:BUS_7813 -->"
gone = f"{la.KEY_PREFIX}upcoming_date_missing:METRO_15 -->"

api = FakeApi([other])
opened = la.publish(moved, la.GitHub("o/r", "jeton", opener=api))
check("API : une issue créée, étiquetée et clé en pied",
      (len(opened), api.created[0]["labels"], key in api.created[0]["body"]), (1, ["alerte-ligne"], True))

api = FakeApi([key])
check("API : pas de doublon", la.publish(moved, la.GitHub("o/r", "jeton", opener=api)), [])
check("API : date toujours absente, l'issue reste ouverte",
      wu.resolve(moved, rep_moved, la.GitHub("o/r", "jeton", opener=api)), [])

api = FakeApi([other, key, gone])
check("API : date revenue, issue refermée ; ligne plus surveillée, refermée ; autres alertes intactes",
      wu.resolve([], rep, la.GitHub("o/r", "jeton", opener=api)),
      ["upcoming_date_missing:CDG_EXPRESS", "upcoming_date_missing:METRO_15"])
check("API : numéros refermés", sorted(api.closed), [2, 3])

api = FakeApi([key])
check("API : page injoignable, l'issue reste ouverte", wu.resolve([], rep_down, la.GitHub("o/r", "jeton", opener=api)), [])
check("clé hors des refermetures de la base d'horaires", any("upcoming_date_missing:".startswith(k) or
      k.startswith("upcoming_date_missing") for k in la.AUTO_CLOSE), False)

for f in failures:
    print("ÉCHEC", f)
print(f"{passed} contrôles conformes, {len(failures)} échec(s)")
sys.exit(1 if failures else 0)
