#!/usr/bin/env python3
"""
Teste le générateur sur les lieux et les correspondances (schéma 5) avec un GTFS fictif minimal, sans réseau :

    python3 tests/test_places_pipeline.py

- lieu aéroportuaire et lieu « ville » (Paris) écrits avec leur sorte, leur secteur et l'ordre du sélecteur ;
- points de montée de Paris (spec R-100, décision D-13) : écrits, puis contrôlés sur le GTFS ;
- erreurs bloquantes : sorte inconnue, ville avec secteur, ligne ou zone d'arrêt inconnue, doublon ;
- alertes : point de montée que la ligne ne dessert plus vers un aéroport, nom différent du GTFS ;
- départs du lieu par le lecteur de référence, y compris une ligne qui ne mène plus à l'aéroport ;
- début de validité borné au jour de la construction, et jour de service de la veille non couvert (R-153) ;
- correspondances (R-119) : seules les lignes de type 2 entre deux quais différents de la base sont gardées, un
  doublon garde le temps le plus long, et les lignes écartées sont signalées.
"""

from __future__ import annotations

import copy
import json
import csv
import io
import sqlite3
import sys
import tempfile
import zipfile
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "pipeline"))
import build_timetable as bt  # noqa: E402
from timetable_reader import Timetable  # noqa: E402
import line_dates as ld  # noqa: E402

PARIS = ZoneInfo("Europe/Paris")
failures, passed = [], 0


def check(name, got, expected):
    global passed
    if got == expected:
        passed += 1
    else:
        failures.append(f"{name}\n    obtenu  : {got!r}\n    attendu : {expected!r}")


def _csv(rows: list) -> str:
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=list(rows[0]), lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return out.getvalue()


def make_gtfs(path: Path, with_transfers: bool = True, removed: tuple = (), end: str = "20260710",
              route_removed: dict | None = None, route_dates: dict | None = None, absent: tuple = ()) -> None:
    """Ligne X (ville → aéroport, et retour) et ligne Y (ville → banlieue, sans aéroport), tous les jours du 1er juillet
    2026 à [end]. [removed] retire des jours à toutes les lignes, [route_removed] à une seule (route_id → dates),
    [route_dates] borne une ligne (route_id → (premier, dernier jour)) ; les lignes de [absent] ne sont pas publiées."""
    route_removed = dict(route_removed or {})
    route_dates = route_dates or {}
    for r in route_dates:
        route_removed.setdefault(r, ())
    stops = [
        {"stop_id": "ZC", "stop_name": "Gare Centrale", "stop_lat": "48.88", "stop_lon": "2.35", "location_type": "1", "parent_station": ""},
        {"stop_id": "C1", "stop_name": "Gare Centrale", "stop_lat": "48.88", "stop_lon": "2.35", "location_type": "0", "parent_station": "ZC"},
        {"stop_id": "ZM", "stop_name": "Milieu", "stop_lat": "48.90", "stop_lon": "2.40", "location_type": "1", "parent_station": ""},
        {"stop_id": "M1", "stop_name": "Milieu", "stop_lat": "48.90", "stop_lon": "2.40", "location_type": "0", "parent_station": "ZM"},
        {"stop_id": "ZA", "stop_name": "Aéroport Terminal", "stop_lat": "49.00", "stop_lon": "2.55", "location_type": "1", "parent_station": ""},
        {"stop_id": "A1", "stop_name": "Aéroport Terminal", "stop_lat": "49.00", "stop_lon": "2.55", "location_type": "0", "parent_station": "ZA"},
        {"stop_id": "ZB", "stop_name": "Banlieue", "stop_lat": "48.80", "stop_lon": "2.30", "location_type": "1", "parent_station": ""},
        {"stop_id": "B1", "stop_name": "Banlieue", "stop_lat": "48.80", "stop_lon": "2.30", "location_type": "0", "parent_station": "ZB"},
    ]
    trips, times = [], []

    def trip(tid, route, direction, headsign, calls):
        if route in absent:
            return
        trips.append({"route_id": route, "service_id": f"S_{route}" if route in route_removed else "S", "trip_id": tid, "trip_headsign": headsign, "direction_id": direction})
        for i, (sp, t) in enumerate(calls):
            times.append({"trip_id": tid, "arrival_time": t, "departure_time": t, "stop_id": sp, "stop_sequence": str(i + 1),
                          "pickup_type": "1" if i == len(calls) - 1 else "0", "drop_off_type": "1" if i == 0 else "0"})

    trip("X1", "RX", "0", "AERO", [("C1", "08:00:00"), ("M1", "08:10:00"), ("A1", "08:30:00")])
    trip("X2", "RX", "0", "AERO", [("C1", "08:20:00"), ("M1", "08:30:00"), ("A1", "08:50:00")])
    trip("X3", "RX", "1", "CITY", [("A1", "09:00:00"), ("M1", "09:20:00"), ("C1", "09:30:00")])
    trip("Y1", "RY", "0", "Banlieue", [("C1", "08:05:00"), ("B1", "08:25:00")])
    # ligne de nuit Z : un départ en tout début de journée de service, deux le soir (dont un après minuit)
    trip("Z1", "RZ", "0", "AERO", [("C1", "00:05:00"), ("A1", "00:35:00")])
    trip("Z2", "RZ", "0", "AERO", [("C1", "23:50:00"), ("A1", "24:20:00")])
    trip("Z3", "RZ", "0", "AERO", [("C1", "24:40:00"), ("A1", "25:10:00")])
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("agency.txt", _csv([{"agency_id": "A", "agency_name": "Réseau test", "agency_url": "https://example.org", "agency_timezone": "Europe/Paris"}]))
        z.writestr("routes.txt", _csv([r for r in [
            {"route_id": "RX", "agency_id": "A", "route_short_name": "X", "route_long_name": "Ligne X", "route_type": "3", "route_color": "112233", "route_text_color": "FFFFFF"},
            {"route_id": "RY", "agency_id": "A", "route_short_name": "Y", "route_long_name": "Ligne Y", "route_type": "3", "route_color": "445566", "route_text_color": "FFFFFF"},
            {"route_id": "RZ", "agency_id": "A", "route_short_name": "Z", "route_long_name": "Ligne Z", "route_type": "3", "route_color": "778899", "route_text_color": "FFFFFF"}]
            if r["route_id"] not in absent]))
        z.writestr("stops.txt", _csv(stops))
        z.writestr("trips.txt", _csv(trips))
        z.writestr("stop_times.txt", _csv(times))
        services = ["S"] + [f"S_{r}" for r in sorted(route_removed)]
        def bounds(sid):
            return route_dates.get(sid[2:], ("20260701", end)) if sid.startswith("S_") else ("20260701", end)
        z.writestr("calendar.txt", _csv([{"service_id": sid, "monday": "1", "tuesday": "1", "wednesday": "1", "thursday": "1",
                                          "friday": "1", "saturday": "1", "sunday": "1", "start_date": bounds(sid)[0],
                                          "end_date": bounds(sid)[1]} for sid in services]))
        exceptions = [(sid, d) for sid in services for d in removed] + \
                     [(f"S_{r}", d) for r, days in sorted(route_removed.items()) for d in days]
        z.writestr("calendar_dates.txt", "service_id,date,exception_type\n" + "".join(f"{sid},{d},2\n" for sid, d in exceptions))
        if with_transfers:
            z.writestr("transfers.txt", _csv([
                {"from_stop_id": "C1", "to_stop_id": "B1", "transfer_type": "2", "min_transfer_time": "300"},
                {"from_stop_id": "B1", "to_stop_id": "C1", "transfer_type": "2", "min_transfer_time": "300"},
                {"from_stop_id": "C1", "to_stop_id": "B1", "transfer_type": "2", "min_transfer_time": "400"},
                {"from_stop_id": "C1", "to_stop_id": "C1", "transfer_type": "2", "min_transfer_time": "60"},
                {"from_stop_id": "A1", "to_stop_id": "M1", "transfer_type": "0", "min_transfer_time": ""},
                {"from_stop_id": "C1", "to_stop_id": "INCONNU", "transfer_type": "2", "min_transfer_time": "60"},
            ]))


def line(code, route, sectors):
    return {"id": code, "display_name": code, "app_type": "BUS", "category": "SURFACE", "sectors": sectors,
            "sort_order": {s: 1 for s in sectors}, "shortcut_sectors": [], "idfm_route_id": route,
            "gtfs": {"short_name": route[1:]}, "state": "active", "future": None}


LINES = {"verified": {"future_dates_checked_on": "2026-07-01"},
         "lines": [line("BUS_X", "RX", ["ROISSY"]), line("BUS_Y", "RY", ["ROISSY"]), line("BUS_Z", "RZ", ["ROISSY"])]}
PLACES = {"places": [
    {"id": "paris", "kind": "city", "label_fr": "Paris", "label_en": "Paris", "short_label": "Paris",
     "boarding": [{"line": "BUS_X", "stop_area": "ZC", "name": "Gare Centrale"}]},
    {"id": "aero", "kind": "airport", "sector": "ROISSY", "label_fr": "Terminal", "label_en": "Terminal", "short_label": "T",
     "stop_areas": ["ZA"], "stop_points": []},
]}
ADJ = {"adjustments": []}


def build(tmp: Path, gtfs: Path, places: dict, name: str, today=None):
    report = bt.Report()
    db = tmp / f"{name}.sqlite"
    bt.build_db(db, gtfs, LINES, places, ADJ, report, today)
    codes = sorted({e["code"] for e in report.errors})
    warns = sorted({w["code"] for w in report.warnings})
    return db, codes, warns


def main() -> int:
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        gtfs = tmp / "gtfs.zip"
        make_gtfs(gtfs)

        db, errors, warns = build(tmp, gtfs, PLACES, "ok")
        check("base valide : aucune erreur", errors, [])
        check("base valide : aucune alerte de point de montée", [w for w in warns if w.startswith("boarding")], [])
        con = sqlite3.connect(db)
        check("schéma 5 : user_version", con.execute("PRAGMA user_version").fetchone()[0], 5)
        check("correspondances : type 2 entre quais différents, doublon au temps le plus long",
              con.execute("""SELECT a.gtfs_id, b.gtfs_id, t.min_time FROM transfer t JOIN stop_point a ON a.id = t.from_stop_point_id
                             JOIN stop_point b ON b.id = t.to_stop_point_id ORDER BY 1, 2""").fetchall(),
              [("B1", "C1", 300), ("C1", "B1", 400)])
        check("correspondances écartées signalées", "transfers_ignored" in warns, True)
        check("lieux : sorte, secteur et ordre du sélecteur",
              con.execute("SELECT id, kind, sector, sort_order FROM place ORDER BY sort_order").fetchall(),
              [("paris", "city", None, 0), ("aero", "airport", "ROISSY", 1)])
        check("Paris : point de montée écrit (ligne, zone d'arrêt)",
              con.execute("""SELECT p.place_id, l.code, a.gtfs_id FROM place_boarding p JOIN line l ON l.id = p.line_id
                             JOIN stop_area a ON a.id = p.stop_area_id""").fetchall(), [("paris", "BUS_X", "ZC")])
        check("Paris : aucun quai propre", con.execute("SELECT COUNT(*) FROM place_stop_point WHERE place_id = 'paris'").fetchone()[0], 0)
        con.close()

        # Nom d'arrêt corrigé (exception à R-30) : appliqué tant que le GTFS garde l'ancien nom, alerte sinon.
        def stop_name(places, name):
            dbx, errs, warns = build(tmp, gtfs, places, name)
            conx = sqlite3.connect(dbx)
            got = conx.execute("SELECT name FROM stop_point WHERE gtfs_id = 'A1'").fetchone()[0]
            conx.close()
            return errs, warns, got
        p = copy.deepcopy(PLACES)
        p["stop_name_overrides"] = {"stops": [{"stop": "A1", "gtfs_name": "Aéroport Terminal", "name": "Aérogare",
                                               "reason": "essai", "decided_on": "2026-11-18"}]}
        errs, warns, got = stop_name(p, "fix")
        check("nom corrigé : appliqué tant que le GTFS garde l'ancien nom", (errs, got, [w for w in warns if w.startswith("stop_name")]),
              ([], "Aérogare", []))
        # Une zone d'arrêt se corrige de la même façon (24 novembre 2026, zones du CDGVal) ; ses quais gardent leur nom.
        pz = copy.deepcopy(p)
        pz["stop_name_overrides"]["stops"] = [{"stop": "ZA", "gtfs_name": "Aéroport Terminal", "name": "Aérogare centrale",
                                               "reason": "essai", "decided_on": "2026-11-24"}]
        dbz, errs, warns = build(tmp, gtfs, pz, "fixzone")
        conz = sqlite3.connect(dbz)
        check("nom corrigé : zone d'arrêt",
              (errs, conz.execute("SELECT name FROM stop_area WHERE gtfs_id = 'ZA'").fetchone()[0],
               conz.execute("SELECT name FROM stop_point WHERE gtfs_id = 'A1'").fetchone()[0]),
              ([], "Aérogare centrale", "Aéroport Terminal"))
        conz.close()
        p["stop_name_overrides"]["stops"][0]["gtfs_name"] = "Ancien nom"
        errs, warns, got = stop_name(p, "fixstale")
        check("nom corrigé : IDFM a changé le nom, son nom reprend la main, alerte", (errs, got, "stop_name_override_stale" in warns),
              ([], "Aéroport Terminal", True))
        p["stop_name_overrides"]["stops"][0]["stop"] = "INCONNU"
        errs, warns, got = stop_name(p, "fixmissing")
        check("nom corrigé : quai disparu, alerte sans bloquer", (errs, "stop_name_override_missing" in warns), ([], True))

        # Ligne à venir dont le code C arrive dans le GTFS : signalée, sans bloquer (R-131).
        lines_future = copy.deepcopy(LINES)
        lines_future["lines"].append({**line("METRO_X", "R?", ["ROISSY"]), "idfm_route_id": None, "gtfs": None, "state": "future", "expected_route_id": "RZ", "future": {"opening": "2026-12", "source": "test"}})
        report = bt.Report()
        bt.build_db(tmp / "future.sqlite", gtfs, lines_future, PLACES, ADJ, report, None)
        check("ligne à venir publiée dans le GTFS : signalée",
              [(w["code"], w["detail"]["line"]) for w in report.warnings if w["code"] == "future_line_published"],
              [("future_line_published", "METRO_X")])

        # Pages « Avant-première » (R-135, 6 décembre 2026) : publiées dans meta sans « watch » ; mal formées, elles
        # bloquent ; celle d'une ligne passée en service n'est plus publiée (avertissement).
        T = lambda t: {"fr": t, "en": t}
        side = {"eyebrow": T("AUJOURD'HUI"), "chain": ["BUS_X"], "caption": T("depuis A"), "time": T("20 min"),
                "time_note": T("avec arrêts"), "price": None, "price_note": None}
        page = {"line": "METRO_X", "accent": "#00A092", "title": T("A ↔ B"), "subtitle": T("Métro"),
                "opening": {"date": "2027-03-28", "heading": T("Ouverture"), "note": None},
                "milestones": [{"state": "done", "when": T("Mars 2026"), "what": T("Fait")},
                               {"state": "opening", "when": T("28 mars 2027"), "what": T("Ouverture")}],
                "stations": [{"name": "A", "detail": T("a"), "section": "first", "major": True, "lines": ["BUS_X"],
                              "others": [{"label": T("TGV"), "shape": "rect"}]},
                             {"name": "B", "detail": T("b"), "section": "later", "major": False, "lines": [], "others": []}],
                "facts": [], "legend": [], "change": {"notice": None, "intro": T("Entre A et B"), "footnote": T("Note"),
                                                      "today": side, "future": dict(side, chain=["METRO_X"])},
                "sources": [{"title": T("Source"), "url": "https://exemple.fr"}], "checked_on": "2026-12-06",
                "watch": [{"url": "https://exemple.fr", "expect_any": ["28 mars 2027"]}]}
        def upcoming(doc, lines_doc, name):
            pl = copy.deepcopy(PLACES)
            pl["_upcoming"] = doc
            rep_u = bt.Report()
            bt.build_db(tmp / f"{name}.sqlite", gtfs, lines_doc, pl, ADJ, rep_u, None)
            if rep_u.errors:
                return rep_u, None
            con = sqlite3.connect(tmp / f"{name}.sqlite")
            row = con.execute("SELECT value FROM meta WHERE key = 'upcoming'").fetchone()
            con.close()
            return rep_u, json.loads(row[0]) if row else None
        doc_u = {"schema": "airport-connect/upcoming@1", "pages": [page]}
        rep_u, got = upcoming(doc_u, lines_future, "upcoming")
        check("avant-première : page publiée dans meta, sans « watch »",
              ([e["code"] for e in rep_u.errors], [p_["line"] for p_ in got], "watch" in got[0]), ([], ["METRO_X"], False))
        bad = copy.deepcopy(doc_u)
        bad["pages"][0]["milestones"].reverse()
        bad["pages"][0]["stations"][0]["lines"] = ["BUS_INCONNUE"]
        rep_u, got = upcoming(bad, lines_future, "upcoming-bad")
        check("avant-première : page mal formée, publication bloquée",
              [(e["code"], e["detail"]["page"], len(e["detail"]["problems"])) for e in rep_u.errors], [("upcoming_invalid", "METRO_X", 2)])
        year = copy.deepcopy(doc_u)
        year["pages"][0]["opening"]["date"] = "2027"
        rep_u, got = upcoming(year, lines_future, "upcoming-year")
        check("avant-première : étape « opening » refusée sans jour fixé",
              [e["detail"]["problems"] for e in rep_u.errors], [["étape « opening » : une seule, en dernier, pour un jour fixé"]])
        prov = copy.deepcopy(doc_u)
        del prov["pages"][0]["milestones"][-1]
        prov["pages"][0]["opening"].update(date="2027", provisional=True)
        rep_u, got = upcoming(prov, lines_future, "upcoming-prov")
        check("avant-première : date prévisionnelle sans précision refusée (l'astérisque renvoie à « note »)",
              [e["detail"]["problems"] for e in rep_u.errors],
              [["ouverture prévisionnelle : précision « note » à laquelle renvoie l'astérisque"]])
        prov["pages"][0]["opening"]["note"] = T("Date prévisionnelle, sous réserve de confirmation de la part de l'exploitant.")
        prov["pages"][0]["milestones"][0]["detail"] = T("Précision")
        rep_u, got = upcoming(prov, lines_future, "upcoming-prov-ok")
        check("avant-première : date prévisionnelle avec précision et étape précisée, publiées",
              ([e["code"] for e in rep_u.errors], got[0]["opening"]["provisional"], got[0]["milestones"][0]["detail"]["fr"]),
              ([], True, "Précision"))
        prov["pages"][0]["milestones"][0]["detail"] = {"fr": "Précision"}
        rep_u, got = upcoming(prov, lines_future, "upcoming-detail-bad")
        check("avant-première : précision d'étape sans anglais refusée",
              [e["detail"]["problems"] for e in rep_u.errors], [["étapes : état, texte, date, précision"]])
        opened = copy.deepcopy(lines_future)
        opened["lines"][-1].update(state="active", idfm_route_id="RZ", gtfs={"short_name": "Z"})
        opened["lines"] = [l for l in opened["lines"] if l["id"] != "BUS_Z"]
        rep_u, got = upcoming(doc_u, opened, "upcoming-active")
        check("avant-première : ligne passée en service, page retirée avec un avertissement",
              ([e["code"] for e in rep_u.errors], got, [w["detail"] for w in rep_u.warnings if w["code"] == "upcoming_page_line_active"]),
              ([], None, [{"line": "METRO_X"}]))

        # Messages d'information (R-108) : publiés dans meta tant qu'ils ne sont pas terminés ; mal formés, ils bloquent.
        notice = {"id": "n1", "sectors": ["ROISSY"], "screens": ["search", "plan"], "title": {"fr": "Titre", "en": "Title"},
                  "body": {"fr": "Texte", "en": "Text"}, "start": "2026-07-01T00:00", "end": "2026-07-31T23:59"}
        p = copy.deepcopy(PLACES)
        p["_notices"] = [notice, dict(notice, id="old", end="2026-06-30T23:59", start="2026-06-01T00:00")]
        dbn, errs, _ = build(tmp, gtfs, p, "notices", today=date(2026, 7, 2))
        conn = sqlite3.connect(dbn)
        row = conn.execute("SELECT value FROM meta WHERE key = 'notices'").fetchone()
        conn.close()
        check("messages : publiés sans ceux déjà terminés, sorte « info » par défaut",
              (errs, [(n["id"], n["kind"]) for n in json.loads(row[0])]), ([], [("n1", "info")]))
        p["_notices"] = [dict(notice, kind="alerte")]
        check("message de sorte inconnue : erreur", build(tmp, gtfs, p, "noticekind")[1], ["notice_invalid"])
        p["_notices"] = [dict(notice, screens=["partout"])]
        check("message mal formé : erreur", build(tmp, gtfs, p, "noticebad")[1], ["notice_invalid"])
        p["_notices"] = [dict(notice, end="2026-06-01T00:00")]
        check("message qui finit avant de commencer : erreur", build(tmp, gtfs, p, "noticebad2")[1], ["notice_invalid"])
        dbn, _, _ = build(tmp, gtfs, PLACES, "nonotice")
        conn = sqlite3.connect(dbn)
        check("sans message : pas de clé notices", conn.execute("SELECT COUNT(*) FROM meta WHERE key = 'notices'").fetchone()[0], 0)
        conn.close()

        # Libellé repris du GTFS : nom de la zone d'arrêt, le même dans les deux langues, sans ancien nom.
        p = copy.deepcopy(PLACES)
        aero = p["places"][1]
        aero.pop("label_fr"), aero.pop("label_en")
        aero.update(label_from_stop_area="ZA")
        db2, errors2, _ = build(tmp, gtfs, p, "gtfslabel")
        check("libellé GTFS : aucune erreur", errors2, [])
        con2 = sqlite3.connect(db2)
        check("libellé GTFS : nom de la zone d'arrêt",
              con2.execute("SELECT label_fr, label_en, former_fr, former_en FROM place WHERE id = 'aero'").fetchone(),
              ("Aéroport Terminal", "Aéroport Terminal", None, None))
        con2.close()

        tt = Timetable(str(db))
        g = [(x.line, x.key, x.title, x.board.status, [datetime.fromtimestamp(p.epoch, PARIS).strftime("%H:%M") for p in x.board.passages])
             for x in tt.place_departures("paris", datetime(2026, 7, 2, 7, 50, tzinfo=PARIS))]
        check("départs de Paris : seuls les trajets vers l'aéroport, destination = dernier quai",
              g, [("BUS_X", "sector:ROISSY", "Aéroport Terminal", "ok", ["08:00", "08:20"])])
        g = [(x.line, x.key, x.title, [datetime.fromtimestamp(p.epoch, PARIS).strftime("%H:%M") for p in x.board.passages])
             for x in tt.place_departures("aero", datetime(2026, 7, 2, 8, 50, tzinfo=PARIS))]
        check("départs de l'aéroport : une carte par sens, montée interdite au terminus (R-32)",
              g, [("BUS_X", "direction:1", "Gare Centrale", ["09:00"])])
        tt.con.close()

        # Point de montée hors de la ville (R-100, R-102, 2 décembre 2026) : carte de l'accueil, pas une destination « Paris ».
        check("sans point hors de la ville : pas de clé city_outside_stop_areas",
              sqlite3.connect(str(db)).execute("SELECT COUNT(*) FROM meta WHERE key = 'city_outside_stop_areas'").fetchone()[0], 0)
        p = copy.deepcopy(PLACES)
        p["places"][0]["boarding"][0]["outside_city"] = True
        db_out, errors, warns = build(tmp, gtfs, p, "outside")
        check("point hors de la ville : aucune erreur", errors, [])
        con_out = sqlite3.connect(str(db_out))
        check("point hors de la ville : zone publiée dans meta",
              con_out.execute("SELECT value FROM meta WHERE key = 'city_outside_stop_areas'").fetchone()[0], '["ZC"]')
        con_out.close()
        tt = Timetable(str(db_out))
        check("point hors de la ville : carte de l'accueil gardée",
              [(x.line, x.key) for x in tt.place_departures("paris", datetime(2026, 7, 2, 7, 50, tzinfo=PARIS))], [("BUS_X", "sector:ROISSY")])
        check("point hors de la ville : pas une destination « Paris »", tt.destination_stop_points(("place", "paris")), frozenset())
        tt.con.close()
        tt = Timetable(str(db))
        check("point dans la ville : destination « Paris »", bool(tt.destination_stop_points(("place", "paris"))), True)
        tt.con.close()

        # point de montée d'une ligne qui ne mène pas à l'aéroport : alerte, carte « Horaires indisponibles »
        p = copy.deepcopy(PLACES)
        p["places"][0]["boarding"].append({"line": "BUS_Y", "stop_area": "ZC", "name": "Gare Centrale"})
        db, errors, warns = build(tmp, gtfs, p, "notserved")
        check("ligne qui ne mène plus à l'aéroport : pas d'erreur", errors, [])
        check("ligne qui ne mène plus à l'aéroport : alerte boarding_not_served", "boarding_not_served" in warns, True)
        tt = Timetable(str(db))
        g = [(x.line, x.key, x.title, x.board.status) for x in tt.place_departures("paris", datetime(2026, 7, 2, 7, 50, tzinfo=PARIS))]
        check("ligne qui ne mène plus à l'aéroport : carte par secteur de la ligne, « Horaires indisponibles »",
              g, [("BUS_X", "sector:ROISSY", "Aéroport Terminal", "ok"), ("BUS_Y", "sector:ROISSY", "", "no_data")])
        tt.con.close()

        # Début de validité : la veille du jour de construction quand le GTFS la couvre entièrement (révision du
        # 2 décembre 2026 : une base construite après minuit couvre la nuit en cours), sinon le jour de construction.
        p = copy.deepcopy(PLACES)
        p["places"][0]["boarding"].append({"line": "BUS_Z", "stop_area": "ZC", "name": "Gare Centrale"})
        db, errors, warns = build(tmp, gtfs, p, "full", today=date(2026, 7, 3))
        con = sqlite3.connect(db)
        meta = dict(con.execute("SELECT key, value FROM meta"))
        con.close()
        check("veille complète : validité depuis la veille", (meta["base_date"], meta["validity_start"]), ("2026-07-01", "2026-07-02"))
        tt = Timetable(str(db))
        g = [x for x in tt.place_departures("paris", datetime(2026, 7, 3, 0, 30, tzinfo=PARIS)) if x.line == "BUS_Z"][0]
        check("veille complète, 00:30 : passages de la nuit, pas d'horaires incomplets",
              (g.board.status, g.board.incomplete, [datetime.fromtimestamp(q.epoch, PARIS).strftime("%H:%M") for q in g.board.passages][:1]),
              ("ok", False, ["00:40"]))
        tt.con.close()
        check("veille complète : test direct", bt.previous_day_complete(date(2026, 7, 2), {"t": {"route_id": "RZ", "service_id": "S"}},
                                                                         {"S": {date(2026, 7, 2), date(2026, 7, 9)}},
                                                                         {"lines": [{"idfm_route_id": "RZ", "app_type": "BUS", "state": "active"}]},
                                                                         date(2026, 7, 10)), True)
        # Veille fériée (2 janvier 2027) : le 1er janvier, desserte de dimanche, comparé au dimanche suivant et non au
        # vendredi suivant ; la base construite dans la nuit couvre alors la nuit en cours.
        check("veille fériée : comparée au dimanche suivant", bt.previous_day_complete(
            date(2027, 1, 1), {"s": {"route_id": "RZ", "service_id": "D"}, **{f"w{i}": {"route_id": "RZ", "service_id": "W"} for i in range(3)}},
            {"D": {date(2027, 1, 1), date(2027, 1, 3)}, "W": {date(2027, 1, 8), date(2027, 1, 4)}},
            {"lines": [{"idfm_route_id": "RZ", "app_type": "BUS", "state": "active"}]}, date(2027, 1, 30)), True)
        check("veille avec les seuls trains : partielle", bt.previous_day_complete(date(2026, 7, 2), {"t": {"route_id": "RB", "service_id": "S"}},
                                                                                   {"S": {date(2026, 7, 2), date(2026, 7, 9)}},
                                                                                   {"lines": [{"idfm_route_id": "RB", "app_type": "TRAIN", "state": "active"}]},
                                                                                   date(2026, 7, 10)), False)

        # Veille partielle (aucun trajet ce jour-là) : validité bornée au jour de la construction ; jour de service de la
        # veille non couvert (R-153).
        gtfs_partial = tmp / "gtfs_partial.zip"
        make_gtfs(gtfs_partial, removed=("20260702",))
        db, errors, warns = build(tmp, gtfs_partial, p, "clip", today=date(2026, 7, 3))
        con = sqlite3.connect(db)
        meta = dict(con.execute("SELECT key, value FROM meta"))
        con.close()
        check("validité bornée au jour de la construction", (meta["base_date"], meta["validity_start"]), ("2026-07-01", "2026-07-03"))
        tt = Timetable(str(db))

        def card(line, hh, mm):
            g = [x for x in tt.place_departures("paris", datetime(2026, 7, 3, hh, mm, tzinfo=PARIS)) if x.line == line][0]
            return (g.board.status, g.board.boundary, g.board.incomplete,
                    [datetime.fromtimestamp(q.epoch, PARIS).strftime("%H:%M") for q in g.board.passages])
        # Ligne Z : départ de 00:05 écrit au jour de service suivant, puis coupure jusqu'à 23:50 : fin de soirée de la
        # veille (R-56, nuit, 2 janvier 2027) ; jusque-là, 23:50 et 00:40 du lendemain s'affichaient aussi, à 23 h de là.
        check("veille non couverte, 00:00 : passages du jour marqués incomplets, sans frontière",
              card("BUS_Z", 0, 0), ("ok", None, True, ["00:05"]))
        check("veille non couverte, 00:30 : aucun passage visible → « Horaires indisponibles », pas « Service terminé »",
              card("BUS_X", 0, 30), ("no_data", None, False, []))
        check("après le dernier trajet possible de la veille (01:10), la frontière de service revient",
              card("BUS_X", 1, 20), ("ok", "service_ended", False, []))
        check("après le dernier trajet possible de la veille, plus d'indication d'horaires incomplets",
              card("BUS_Z", 1, 20), ("ok", "service_ended", False, []))
        tt.con.close()

        cases = [
            ("nom différent du GTFS : alerte", lambda q: q["places"][0]["boarding"][0].update(name="Ancien nom"), [], "boarding_name_differs"),
            ("zone d'arrêt absente du GTFS : erreur", lambda q: q["places"][0]["boarding"][0].update(stop_area="ZZ"),
             ["place_boarding_stop_missing", "stop_area_missing"], None),
            ("ligne inconnue : erreur", lambda q: q["places"][0]["boarding"][0].update(line="BUS_W"), ["place_boarding_line_unknown"], None),
            ("ligne en double : erreur", lambda q: q["places"][0]["boarding"].append(dict(q["places"][0]["boarding"][0])),
             ["place_boarding_duplicate"], None),
            ("ville sans point de montée : erreur", lambda q: q["places"][0].update(boarding=[]), ["place_without_boarding"], None),
            ("ville avec un secteur : erreur", lambda q: q["places"][0].update(sector="ROISSY"), ["place_city_invalid"], None),
            ("aéroport sans secteur : erreur", lambda q: q["places"][1].pop("sector"), ["place_airport_invalid"], None),
            ("sorte inconnue : erreur", lambda q: q["places"][1].update(kind="port"), ["place_kind_invalid"], None),
            ("libellé GTFS d'une zone absente : erreur", lambda q: (q["places"][1].pop("label_fr"), q["places"][1].pop("label_en"),
                                                                   q["places"][1].update(label_from_stop_area="ZZ")),
             ["place_label_area_missing"], None),
            ("libellé GTFS et libellé fixe : erreur", lambda q: q["places"][1].update(label_from_stop_area="ZA"),
             ["place_label_ambiguous"], None),
        ]
        for i, (name, mutate, exp_errors, exp_warn) in enumerate(cases):
            q = copy.deepcopy(PLACES)
            mutate(q)
            _db, errors, warns = build(tmp, gtfs, q, f"case{i}")
            check(name, errors, exp_errors)
            if exp_warn:
                check(f"{name} ({exp_warn})", exp_warn in warns, True)

        # Jours sans trajet (R-171, 2 décembre 2026) : fériés, type de jour, détection, puis blocage face à la base en ligne.
        check("Pâques 2026 et 2027", (bt.easter(2026), bt.easter(2027)), (date(2026, 4, 5), date(2027, 3, 28)))
        check("fériés 2027 : 11 jours, Ascension et lundi de Pentecôte compris",
              (len(bt.public_holidays(2027)), date(2027, 5, 6) in bt.public_holidays(2027), date(2027, 5, 17) in bt.public_holidays(2027)),
              (11, True, True))
        check("type de jour : un férié compte comme un dimanche", (bt.day_kind(date(2026, 12, 25)), bt.day_kind(date(2026, 12, 24))), (6, 3))
        dec = [date(2026, 12, 1) + timedelta(days=i) for i in range(30)]
        weekdays = {d: 10 for d in dec if d.weekday() < 5 and d != date(2026, 12, 25)}
        check("ligne de semaine : ni les week-ends ni Noël (un vendredi férié) ne sont des trous",
              bt.missing_days(weekdays, dec[0], dec[-1]), [])
        check("ligne de semaine : un mercredi sans trajet est un trou",
              bt.missing_days({d: n for d, n in weekdays.items() if d != date(2026, 12, 9)}, dec[0], dec[-1]), [date(2026, 12, 9)])
        daily = {d: 10 for d in dec if d != date(2026, 12, 25)}
        check("ligne de tous les jours : Noël sans trajet est un trou (les dimanches roulent)",
              bt.missing_days(daily, dec[0], dec[-1]), [date(2026, 12, 25)])
        check("type de jour rare dans la période : pas de comparaison", bt.missing_days({date(2026, 12, 2): 5}, dec[0], dec[8]), [])

        long_full, long_hole, long_today = tmp / "long-full.zip", tmp / "long-hole.zip", tmp / "long-today.zip"
        make_gtfs(long_full, end="20260731")
        make_gtfs(long_hole, end="20260731", route_removed={"RY": ("20260715",)})
        make_gtfs(long_today, end="20260731", route_removed={"RY": ("20260703",)})

        def run(gtfs_zip, name):
            report = bt.Report()
            result = bt.build_db(tmp / f"{name}.sqlite", gtfs_zip, LINES, PLACES, ADJ, report, date(2026, 7, 3))
            return report, result

        rep, full = run(long_full, "long-full")
        check("GTFS complet : aucun jour sans trajet", [w for w in rep.warnings if w["code"] == "line_days_missing"], [])
        check("manifeste : trajets par ligne des 8 premiers jours, depuis le jour de la construction",
              (sorted(full["counts"]["trips_by_day"])[0], len(full["counts"]["trips_by_day"]),
               full["counts"]["trips_by_day"]["2026-07-03"]), ("2026-07-03", 8, {"BUS_X": 3, "BUS_Y": 1, "BUS_Z": 3}))
        rep, hole = run(long_hole, "long-hole")
        check("trou le 15 juillet : alerte sans bloquer",
              ([w["detail"] for w in rep.warnings if w["code"] == "line_days_missing"], [e["code"] for e in rep.errors]),
              ([{"line": "BUS_Y", "dates": ["2026-07-15"]}], []))
        active = {"BUS_X", "BUS_Y", "BUS_Z"}
        r = bt.Report()
        bt.compare_previous({"counts": full["counts"]}, hole["counts"], r, active, date(2026, 7, 3))
        check("trou au-delà de demain : la publication n'est pas bloquée", r.errors, [])
        rep, now = run(long_today, "long-today")
        check("trou aujourd'hui : signalé", [w["detail"]["dates"] for w in rep.warnings if w["code"] == "line_days_missing"],
              [["2026-07-03"]])
        r = bt.Report()
        bt.compare_previous({"counts": full["counts"]}, now["counts"], r, active, date(2026, 7, 3))
        check("trou aujourd'hui, la base en ligne a des trajets : publication bloquée", r.errors,
              [{"code": "line_day_missing", "detail": {"line": "BUS_Y", "date": "2026-07-03", "trips_before": 1}}])
        r = bt.Report()
        bt.compare_previous({"counts": full["counts"]}, now["counts"], r, active, date(2026, 7, 2))
        check("trou demain : publication bloquée", [e["detail"]["date"] for e in r.errors], ["2026-07-03"])
        r = bt.Report()
        bt.compare_previous({"counts": now["counts"]}, now["counts"], r, active, date(2026, 7, 3))
        check("trou déjà dans la base en ligne : rien à garder, pas de blocage", r.errors, [])
        r = bt.Report()
        bt.compare_previous({"counts": full["counts"]}, now["counts"], r, {"BUS_X", "BUS_Z"}, date(2026, 7, 3))
        check("ligne retirée du référentiel : pas de blocage", r.errors, [])
        r = bt.Report()
        prev = copy.deepcopy(full["counts"])
        prev.pop("trips_by_day")
        bt.compare_previous({"counts": prev}, now["counts"], r, active, date(2026, 7, 3))
        check("manifeste précédent sans relevé jour par jour : pas de comparaison", r.errors, [])

        # Lignes datées (R-14, 5 décembre 2026) : X remplacée par Y, X jusqu'au 9 juillet, Y dès le 10 juillet.
        dated = copy.deepcopy(LINES)
        lx, ly = (next(l for l in dated["lines"] if l["id"] == c) for c in ("BUS_X", "BUS_Y"))
        lx.update(service_until="2026-07-09", successor="BUS_Y")
        ly["service_from"] = "2026-07-10"
        swap_early = tmp / "swap-early.zip"      # Y pas encore publiée
        swap_pub = tmp / "swap-pub.zip"          # Y publiée avant son premier jour, X jusqu'au 9
        swap_after = tmp / "swap-after.zip"      # après la bascule : X n'est plus publiée
        make_gtfs(swap_early, end="20260731", route_dates={"RX": ("20260701", "20260709")}, absent=("RY",))
        make_gtfs(swap_pub, end="20260731", route_dates={"RX": ("20260701", "20260709"), "RY": ("20260710", "20260731")})
        make_gtfs(swap_after, end="20260731", route_dates={"RY": ("20260710", "20260731")}, absent=("RX",))

        def run_dated(gtfs_zip, name, today, doc=dated):
            report = bt.Report()
            seen = bt.dated_lines(doc, gtfs_zip, today, report)
            result = bt.build_db(tmp / f"{name}.sqlite", gtfs_zip, seen, PLACES, ADJ, report, today)
            return report, result, {l["id"]: l["state"] for l in seen["lines"]}

        rep, res, states = run_dated(swap_early, "swap-early", date(2026, 7, 3))
        check("ligne datée pas encore publiée : en attente, sans erreur",
              (states["BUS_Y"], [e["code"] for e in rep.errors]), ("pending", []))
        check("ligne datée pas encore publiée : avertissement daté",
              [w["detail"] for w in rep.warnings if w["code"] == "line_not_yet_published"],
              [{"line": "BUS_Y", "route_id": "RY", "service_from": "2026-07-10", "days_left": 7}])
        check("fin au dernier jour déclaré : pas d'alerte de fin de service",
              [w["detail"]["line"] for w in rep.warnings if w["code"] == "line_service_ends"], [])
        rep, res, states = run_dated(swap_pub, "swap-pub", date(2026, 7, 3))
        check("ligne datée publiée avant son premier jour : en service, sans erreur",
              (states["BUS_Y"], [e["code"] for e in rep.errors]), ("active", []))
        check("ligne datée publiée : les jours avant son premier trajet ne sont pas des trous",
              [w["detail"] for w in rep.warnings if w["code"] == "line_days_missing"], [])
        con = sqlite3.connect(tmp / "swap-pub.sqlite")
        check("ligne datée publiée : premier jour annoncé dans meta",
              json.loads(con.execute("SELECT value FROM meta WHERE key='line_service_from'").fetchone()[0]),
              {"BUS_Y": "2026-07-10"})
        check("ligne datée publiée : trajets de X et de Y dans la base",
              con.execute("SELECT COUNT(DISTINCT line_id) FROM pattern").fetchone()[0], 3)
        con.close()
        rep, res, states = run_dated(swap_pub, "swap-pub-10", date(2026, 7, 10))
        con = sqlite3.connect(tmp / "swap-pub-10.sqlite")
        check("le jour de la bascule : X n'est plus suivie, Y n'est plus annoncée",
              (states["BUS_X"], [e["code"] for e in rep.errors],
               con.execute("SELECT COUNT(*) FROM meta WHERE key='line_service_from'").fetchone()[0],
               sorted(r[0] for r in con.execute("SELECT code FROM line"))), ("ended", [], 0, ["BUS_Y", "BUS_Z"]))
        con.close()
        # Point de montée de Paris d'une ligne datée pas encore publiée (7813, 5 décembre 2026) : contrôlé à sa publication.
        places_y = copy.deepcopy(PLACES)
        places_y["places"][0]["boarding"].append({"line": "BUS_Y", "stop_area": "ZC", "name": "Autre nom", "outside_city": True})
        rep_y = bt.Report()
        bt.build_db(tmp / "swap-boarding.sqlite", swap_early, bt.dated_lines(dated, swap_early, date(2026, 7, 3), rep_y),
                    places_y, ADJ, rep_y, date(2026, 7, 3))
        check("point de montée d'une ligne pas encore publiée : ni erreur ni alerte",
              ([e["code"] for e in rep_y.errors], [w["code"] for w in rep_y.warnings if w["code"].startswith("boarding")]), ([], []))
        rep, res, states = run_dated(swap_after, "swap-after", date(2026, 7, 10))
        check("après la bascule, X absente du GTFS : aucune erreur", [e["code"] for e in rep.errors], [])
        # Succession en suspens (28 décembre 2026, demande de Julien) : le jour du relais, Y n'est pas publiée.
        rep, res, states = run_dated(swap_early, "swap-late", date(2026, 7, 10))
        check("relais sans publication de la remplaçante : publication non bloquée, X gardée, Y en attente",
              ([e["code"] for e in rep.errors], states["BUS_X"], states["BUS_Y"]), ([], "active", "pending"))
        check("relais sans publication : alerte de suspension datée",
              [w["detail"] for w in rep.warnings if w["code"] == "line_succession_suspended"],
              [{"line": "BUS_X", "successor": "BUS_Y", "successor_route_id": "RY", "from": "2026-07-10", "kept": True,
                "interim": False}])
        con = sqlite3.connect(tmp / "swap-late.sqlite")
        check("relais sans publication : succession publiée dans meta, X dans la base",
              (json.loads(con.execute("SELECT value FROM meta WHERE key='line_successions'").fetchone()[0]),
               sorted(r[0] for r in con.execute("SELECT code FROM line"))),
              ({"BUS_X": {"successor": "BUS_Y", "from": "2026-07-10", "sectors": sorted({s for l in (lx, ly) for s in l["sectors"]}),
                          "labels": {"BUS_X": lx["gtfs"]["short_name"], "BUS_Y": ly["gtfs"]["short_name"]},
                          "navitia": [l["navitia_line_id"] for l in (lx, ly) if l.get("navitia_line_id")],
                          "navitia_lines": {l["id"]: l["navitia_line_id"] for l in (lx, ly) if l.get("navitia_line_id")}}},
               ["BUS_X", "BUS_Z"]))
        con.close()
        # Intérim (2 janvier 2027, décision de Julien) : X maintenue, seule Y en suspens ; jour assuré publié.
        interim = copy.deepcopy(dated)
        next(l for l in interim["lines"] if l["id"] == "BUS_X")["succession_interim"] = {"until": "2026-07-29", "decided_on": "2026-07-02"}
        rep, res, states = run_dated(swap_early, "swap-interim", date(2026, 7, 10), interim)
        con = sqlite3.connect(tmp / "swap-interim.sqlite")
        got = json.loads(con.execute("SELECT value FROM meta WHERE key='line_successions'").fetchone()[0])
        con.close()
        check("intérim : X gardée, Y en attente, jour assuré publié, alerte marquée intérim",
              (states["BUS_X"], states["BUS_Y"], got["BUS_X"].get("interim_until"),
               [w["detail"]["interim"] for w in rep.warnings if w["code"] == "line_succession_suspended"]),
              ("active", "pending", "2026-07-29", [True]))
        check("intérim : date illisible ignorée", ld.interim_until({"succession_interim": {"until": "29/01"}}), None)
        swap_stale = tmp / "swap-stale.zip"      # GTFS pas à jour : X publiée au-delà de son dernier jour, Y absente
        make_gtfs(swap_stale, end="20260731", route_dates={"RX": ("20260701", "20260731")}, absent=("RY",))
        rep, res, states = run_dated(swap_stale, "swap-stale", date(2026, 7, 10))
        con = sqlite3.connect(tmp / "swap-stale.sqlite")
        check("GTFS pas à jour : X gardée avec ses trajets, sans erreur ni alerte de trajets",
              ([e["code"] for e in rep.errors], states["BUS_X"], res["counts"]["trips_per_line"].get("BUS_X", 0) > 0,
               [w["code"] for w in rep.warnings if w["code"] == "line_without_trips_suspended"]), ([], "active", True, []))
        con.close()
        swap_none = tmp / "swap-none.zip"        # ni X ni Y publiées le jour du relais
        make_gtfs(swap_none, end="20260731", absent=("RX", "RY"))
        rep, res, states = run_dated(swap_none, "swap-none", date(2026, 7, 10))
        check("ni X ni Y publiées : les deux en attente, sans erreur, alerte « X n'est plus dans la base »",
              ([e["code"] for e in rep.errors], states["BUS_X"], states["BUS_Y"],
               [w["detail"]["kept"] for w in rep.warnings if w["code"] == "line_succession_suspended"]),
              ([], "pending", "pending", [False]))
        rep = bt.Report()
        bt.compare_previous({"counts": res["counts"]}, res["counts"], rep, {"BUS_Z"}, date(2026, 7, 10))
        check("ligne en suspens hors du contrôle jour par jour", rep.errors, [])
        other = copy.deepcopy(dated)
        next(l for l in other["lines"] if l["id"] == "BUS_X")["service_until"] = "2026-07-08"
        rep, res, states = run_dated(swap_pub, "swap-mismatch", date(2026, 7, 3), other)
        check("fin publiée différente du dernier jour déclaré : alerte de fin de service",
              [w["detail"]["line"] for w in rep.warnings if w["code"] == "line_service_ends"], ["BUS_X"])

        # Message limité à des lignes (clé « lines », 5 décembre 2026)
        base_notice = {"id": "n", "sectors": ["ROISSY"], "screens": ["line"], "title": {"fr": "T", "en": "T"},
                       "body": {"fr": "B", "en": "B"}, "end": "2026-08-01T00:00"}
        r = bt.Report()
        out = bt.notices_for_base([base_notice | {"lines": ["BUS_X"]}], date(2026, 7, 3), r, {"BUS_X", "BUS_Y"})
        check("message limité à une ligne connue : publié avec ses lignes", ([n.get("lines") for n in out], r.errors), ([["BUS_X"]], []))
        r = bt.Report()
        bt.notices_for_base([base_notice | {"lines": ["BUS_INCONNUE"]}], date(2026, 7, 3), r, {"BUS_X"})
        check("message limité à une ligne inconnue : bloque la publication", [e["code"] for e in r.errors], ["notice_invalid"])

        # GTFS sans transfers.txt : publication possible, alerte, table vide (R-119).
        bare = tmp / "sans-correspondances.zip"
        make_gtfs(bare, with_transfers=False)
        db, errors, warns = build(tmp, bare, PLACES, "bare")
        check("sans transfers.txt : aucune erreur", errors, [])
        check("sans transfers.txt : alerte", "transfers_missing" in warns, True)
        con = sqlite3.connect(db)
        check("sans transfers.txt : aucune correspondance", con.execute("SELECT COUNT(*) FROM transfer").fetchone()[0], 0)
        con.close()

        # Beauvais (D-3 révisée, 8 décembre 2026) : secteur BEAUVAIS admis par le schéma 5, lieu d'aéroport et point de
        # montée de Paris ; site de l'exploitant publié dans meta (message fixe de la fiche ligne).
        lines_bva = copy.deepcopy(LINES)
        lines_bva["lines"][0] = line("BUS_X", "RX", ["BEAUVAIS"])
        lines_bva["lines"][0]["external_info"] = {"site": "aerobus.fr", "url": "https://www.aerobus.fr/d/ligne-x"}
        places_bva = copy.deepcopy(PLACES)
        places_bva["places"][1]["sector"] = "BEAUVAIS"
        rep_b = bt.Report()
        bt.build_db(tmp / "beauvais.sqlite", gtfs, lines_bva, places_bva, ADJ, rep_b, None)
        check("Beauvais : aucune erreur", [e["code"] for e in rep_b.errors], [])
        con = sqlite3.connect(tmp / "beauvais.sqlite")
        check("Beauvais : schéma 5, secteur de la ligne et du lieu",
              (con.execute("PRAGMA user_version").fetchone()[0],
               con.execute("SELECT sector FROM line_sector s JOIN line l ON l.id = s.line_id WHERE l.code = 'BUS_X'").fetchone()[0],
               con.execute("SELECT sector FROM place WHERE id = 'aero'").fetchone()[0]), (5, "BEAUVAIS", "BEAUVAIS"))
        check("Beauvais : site de l'exploitant dans meta",
              json.loads(con.execute("SELECT value FROM meta WHERE key='line_external_info'").fetchone()[0]),
              {"BUS_X": {"site": "aerobus.fr", "url": "https://www.aerobus.fr/d/ligne-x"}})
        con.close()
        t_bva = Timetable(str(tmp / "beauvais.sqlite"))
        check("Beauvais : départs de Paris groupés vers Beauvais",
              sorted({g.sector for g in t_bva.place_departures("paris", datetime(2026, 7, 2, 7, 0, tzinfo=PARIS))}),
              ["BEAUVAIS"])
        check("Beauvais : absent des onglets Plans et Trafic (accueil seulement)",
              [s["sector"] for s in t_bva.line_catalogue()], ["ROISSY"])
        t_bva.con.close()
        con = sqlite3.connect(tmp / "bare.sqlite")
        check("aucun site d'exploitant sans external_info",
              con.execute("SELECT COUNT(*) FROM meta WHERE key='line_external_info'").fetchone()[0], 0)
        con.close()
        bad = copy.deepcopy(lines_bva)
        bad["lines"][0]["external_info"] = {"site": "aerobus.fr", "url": "http://www.aerobus.fr"}
        rep_bad = bt.Report()
        bt.build_db(tmp / "beauvais-bad.sqlite", gtfs, bad, places_bva, ADJ, rep_bad, None)
        check("site de l'exploitant sans https : publication bloquée",
              [e["code"] for e in rep_bad.errors], ["line_external_info_invalid"])
    for f in failures:
        print("ÉCHEC", f)
    print(f"{passed} contrôles conformes, {len(failures)} échec(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
