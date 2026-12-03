#!/usr/bin/env python3
"""Diagnostic du temps réel d'une ligne suivie (3 décembre 2026, question de Julien sur Orlyval) : ce que publient les
sources accessibles à l'application, à travers le proxy, quai par quai. Lancé par le traitement « diagnostic » du dépôt
public (outil « temps-reel »), d'où le proxy et les portails d'IDFM sont joignables.

    python3 tools/pipeline/inspect_realtime.py --line ORLYVAL --proxy https://…workers.dev

1. Périmètre du temps réel déclaré par IDFM (jeu « perimetre-des-donnees-tr-disponibles-plateforme-idfm ») : lignes
   recherchées en plein texte par code C et par nom.
2. Service « Prochains passages » (SIRI Lite) : une requête par quai de la ligne dans la base publiée, comme
   l'application (R-151) : nombre de passages, lignes citées, et les trois premiers passages de la ligne.
3. Calculateur Navitia : prochains départs de chaque quai, avec la fraîcheur déclarée (`data_freshness`).

Aucune donnée n'est écrite dans le dépôt ; tout est imprimé.
"""
from __future__ import annotations

import argparse
import gzip
import json
import sqlite3
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fetch_plans import Http  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
PERIMETER = ("https://data.iledefrance-mobilites.fr", "perimetre-des-donnees-tr-disponibles-plateforme-idfm")


def monitoring_ref(stop_id: str) -> str:
    n = stop_id.split(":")[-1]
    return f"STIF:StopArea:SP:{n}:" if "monomodalStopPlace" in stop_id else f"STIF:StopPoint:Q:{n}:"


def quays(code: str) -> list:
    manifest = json.loads((ROOT / "published/timetable/manifest.json").read_text(encoding="utf-8"))
    r = Http(timeout=120).get(manifest["file"]["url"])
    if r.status != 200:
        raise IOError(f"base : HTTP {r.status}")
    with tempfile.NamedTemporaryFile(suffix=".sqlite", delete=False) as f:
        f.write(gzip.decompress(r.body))
    con = sqlite3.connect(f.name)
    rows = con.execute("""SELECT DISTINCT sp.gtfs_id, sp.name FROM line l JOIN pattern p ON p.line_id = l.id
        JOIN pattern_stop ps ON ps.pattern_id = p.id JOIN stop_point sp ON sp.id = ps.stop_point_id
        WHERE l.code = ? ORDER BY sp.name, sp.gtfs_id""", (code,)).fetchall()
    print(f"Base {manifest['version']} : {len(rows)} quais pour {code}")
    return rows


def perimeter(http: Http, terms: list) -> None:
    print("\n== 1. Périmètre du temps réel déclaré par IDFM ==")
    portal, dataset = PERIMETER
    for term in terms:
        q = urllib.parse.urlencode({"where": f'"{term}"', "limit": 50})
        r = http.get(f"{portal}/api/explore/v2.1/catalog/datasets/{dataset}/records?{q}")
        if r.status != 200:
            print(f"« {term} » : HTTP {r.status}")
            continue
        doc = json.loads(r.body.decode("utf-8"))
        print(f"« {term} » : {doc.get('total_count')} enregistrement(s)")
        for rec in doc.get("results", [])[:20]:
            print("   ", json.dumps(rec, ensure_ascii=False)[:400])


def siri(http: Http, proxy: str, rows: list, code_c: str) -> None:
    print("\n== 2. Prochains passages (SIRI Lite), à travers le proxy ==")
    for stop_id, name in rows:
        ref = monitoring_ref(stop_id)
        url = f"{proxy.rstrip('/')}/stop-monitoring?" + urllib.parse.urlencode({"MonitoringRef": ref})
        r = http.get(url, {"Accept": "application/json"})
        line = f"{name} ({stop_id}, {ref}) : HTTP {r.status}"
        if r.status != 200:
            print(line); time.sleep(1); continue
        doc = json.loads(r.body.decode("utf-8"))
        delivery = (doc.get("Siri", {}).get("ServiceDelivery", {}).get("StopMonitoringDelivery") or [{}])[0]
        visits = delivery.get("MonitoredStopVisit") or []
        error = delivery.get("ErrorCondition")
        lines = sorted({(v.get("MonitoredVehicleJourney", {}).get("LineRef") or {}).get("value", "?") for v in visits})
        print(f"{line}, {len(visits)} passage(s), lignes {lines}" + (f", erreur {json.dumps(error, ensure_ascii=False)[:200]}" if error else ""))
        mine = [v for v in visits if code_c in json.dumps(v.get("MonitoredVehicleJourney", {}).get("LineRef", ""))]
        for v in mine[:3]:
            call = v.get("MonitoredVehicleJourney", {}).get("MonitoredCall", {})
            print("    ", {k: call.get(k) for k in ("AimedDepartureTime", "ExpectedDepartureTime", "DepartureStatus")},
                  "enregistré", v.get("RecordedAtTime"))
        time.sleep(1)


def navitia(http: Http, proxy: str, rows: list, code_c: str) -> None:
    print("\n== 3. Calculateur Navitia : départs et fraîcheur déclarée ==")
    for stop_id, name in rows:
        q = urllib.parse.urlencode({"data_freshness": "realtime", "count": 4, "depth": 0})
        url = f"{proxy.rstrip('/')}/v2/navitia/stop_points/stop_point:{stop_id}/departures?{q}"
        r = http.get(url, {"Accept": "application/json"})
        if r.status != 200:
            print(f"{name} ({stop_id}) : HTTP {r.status}"); time.sleep(1); continue
        deps = json.loads(r.body.decode("utf-8")).get("departures", [])
        out = [(d.get("display_informations", {}).get("code"), d.get("stop_date_time", {}).get("data_freshness"),
                d.get("stop_date_time", {}).get("departure_date_time")) for d in deps]
        print(f"{name} ({stop_id}) : {out}")
        time.sleep(1)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--line", required=True, help="code applicatif de la ligne (data/lines.json), par exemple ORLYVAL")
    ap.add_argument("--proxy", required=True, help="adresse du proxy PRIM")
    ap.add_argument("--search", action="append", default=[], help="terme de plus pour le périmètre (répétable)")
    args = ap.parse_args()
    lines = json.loads((ROOT / "data/lines.json").read_text(encoding="utf-8"))["lines"]
    line = next(l for l in lines if l["id"] == args.line)
    code_c = line["idfm_route_id"].split(":")[-1]
    http = Http(retries=1)
    rows = quays(args.line)
    perimeter(http, [code_c, *args.search])
    siri(http, args.proxy, rows, code_c)
    navitia(http, args.proxy, rows, code_c)
    return 0


if __name__ == "__main__":
    sys.exit(main())
