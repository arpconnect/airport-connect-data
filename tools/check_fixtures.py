#!/usr/bin/env python3
"""
Vérifie que chaque cas de tests/characterization/*.json correspond au comportement réel
de la v1, via le port de référence tools/reference/v1_rules.py.

Usage : python3 tools/check_fixtures.py        (code de sortie 1 si un cas échoue)

Les cas « terrain » (gtfs-2026-06/) se vérifient à part, avec le GTFS d'origine :
    python3 tools/extract_gtfs_cases.py IDFM-gtfs.zip --check tests/characterization/gtfs-2026-06
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools" / "reference"))
import v1_rules as r  # noqa: E402

FIX = ROOT / "tests" / "characterization"
failures: list = []
passed = 0


def check(file: str, case_id: str, got, expected) -> None:
    global passed
    if got == expected:
        passed += 1
    else:
        failures.append(f"{file} :: {case_id} → obtenu {got!r}, attendu {expected!r}")


def load(name: str) -> dict:
    return json.loads((FIX / name).read_text(encoding="utf-8"))


def eta() -> None:
    doc = load("eta_display.json")
    for c in doc["cases"]:
        i = c["input"]
        sec = None if i["ms_until"] is None else r.seconds_between_millis(i["ms_until"], 0)
        got = r.eta_ui(sec, i["realtime"], i.get("eta_min_fallback")).as_dict()
        check("eta_display.json", c["id"], got, c["expected"])


def eta_v2() -> None:
    """R-55 corrigée (D-16 révisée, minute entamée) : cas cibles de la v2, et théorique affiché ou retiré comme en v1."""
    import v2_eta
    doc = json.loads((ROOT / "tests" / "rules-v2" / "eta_display.json").read_text(encoding="utf-8"))
    for c in doc["cases"]:
        i = c["input"]
        check("rules-v2/eta_display.json", c["id"], v2_eta.eta_display(i["ms_until"], i["realtime"]), c["expected"])
    for c in load("eta_display.json")["cases"]:
        i = c["input"]
        if i["ms_until"] is None or i["realtime"]:
            continue
        # Minutes pleines restantes depuis le 24 décembre 2026 : seule la visibilité reste celle de la v1.
        got = v2_eta.eta_display(i["ms_until"], False)["kind"] == "hidden"
        check("rules-v2/eta_display.json (théorique affiché comme en v1)", c["id"], got, c["expected"]["kind"] == "hidden")


def _expand(pattern: dict) -> list:
    sd = date.fromisoformat(pattern["service_date"])
    fh, fm = (int(x) for x in pattern["first"].split(":"))
    lh, lm = (int(x) for x in pattern["last"].split(":"))
    cur, end = fh * 60 + fm, lh * 60 + lm
    out = []
    while cur <= end:
        out.append((sd, r.gtfs_time_to_epoch_ms(sd, f"{cur // 60:02d}:{cur % 60:02d}:00")))
        cur += pattern["headway_min"]
    return out


def _local(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, r.PARIS).strftime("%Y-%m-%dT%H:%M")


def boundary() -> None:
    doc = load("service_boundary.json")
    for c in doc["cases"]:
        events = [e for p in doc["fixtures"][c["fixture"]] for e in _expand(p)]
        now = int(datetime.fromisoformat(c["now"]).replace(tzinfo=r.PARIS).timestamp() * 1000)
        res = r.station_snapshot(events, now)
        got = {"visible": [_local(ms) for ms in res.visible_epochs_ms], "boundary": res.boundary}
        check("service_boundary.json", c["id"], got, c["expected"])


def scope() -> None:
    doc = load("direction_scope.json")
    for c in doc["supported_cases"]:
        check("direction_scope.json", c["id"], r.direction_supported(c["line"], c["direction"]), c["expected"])
    for c in doc["compatible_cases"]:
        got = r.direction_compatible_with_selection(c["line"], c["direction"], c["keywords"], c["match_score"])
        check("direction_scope.json", c["id"], got, c["expected"])


def traffic() -> None:
    doc = load("traffic_axis_filter.json")
    for c in doc["cases"]:
        got = r.keep_traffic_incident(c["line_names"], c["stops"], c["summary"], c.get("details", ""))
        check("traffic_axis_filter.json", c["id"], got, c["expected"])


def freshness() -> None:
    doc = load("realtime_freshness.json")
    for c in doc["cases"]:
        check("realtime_freshness.json", c["id"] + " [v1]", r.infer_realtime_v1(c["requested"], c["freshness"]), c["expected_v1"])
        check("realtime_freshness.json", c["id"] + " [strict]", r.infer_realtime_strict(c["freshness"]), c["expected_strict"])


def identity() -> None:
    doc = load("line_identity.json")
    for c in doc["v1_name_match_cases"]:
        got = r.v1_name_match(c["candidates"], c["route_short_name"], c["route_long_name"])
        check("line_identity.json", c["id"], got, c["expected_v1"])
    lines = {l["id"]: l for l in json.loads((ROOT / "data" / "lines.json").read_text(encoding="utf-8"))["lines"]}
    for c in doc["realtime_line_match_cases"]:
        expected_id = lines[c["line"]]["navitia_line_id"]
        got = expected_id is not None and expected_id == c["payload_line_id"]
        check("line_identity.json", c["id"], got, c["expected"])


def lines_registry() -> None:
    doc = json.loads((ROOT / "data" / "lines.json").read_text(encoding="utf-8"))
    ids = [l["id"] for l in doc["lines"]]
    codes = [l["idfm_route_id"] for l in doc["lines"] if l["idfm_route_id"]]
    check("lines.json", "identifiants uniques", len(ids) == len(set(ids)), True)
    check("lines.json", "codes C uniques", len(codes) == len(set(codes)), True)
    for l in doc["lines"]:
        coherent = (l["state"] == "future") == (l["idfm_route_id"] is None)
        check("lines.json", f"{l['id']} état/code cohérents", coherent, True)
        if l["idfm_route_id"]:
            check("lines.json", f"{l['id']} navitia", l["navitia_line_id"], "line:" + l["idfm_route_id"])
    # Lignes datées (R-14, 5 décembre 2026) : premier et dernier jour annoncés, en service seulement, sourcés ; une ligne
    # qui en remplace une autre prend la suite le lendemain de son dernier jour.
    by_id = {l["id"]: l for l in doc["lines"]}
    for l in doc["lines"]:
        dated = {k: l[k] for k in ("service_from", "service_until") if k in l}
        if not dated and "successor" not in l:
            continue
        f = f"{l['id']} lignes datées"
        check("lines.json", f"{f} : en service", l["state"], "active")
        check("lines.json", f"{f} : dates AAAA-MM-JJ", all(_iso_required(v) for v in dated.values()), True)
        check("lines.json", f"{f} : source", bool((l.get("service_note") or "").strip()), True)
        if "service_from" in l and "service_until" in l:
            check("lines.json", f"{f} : premier jour avant le dernier", l["service_from"] <= l["service_until"], True)
        if "successor" in l:
            nxt = by_id.get(l["successor"], {})
            check("lines.json", f"{f} : ligne suivante connue et en service", nxt.get("state"), "active")
            ok = "service_until" in l and _iso_required(nxt.get("service_from")) and \
                date.fromisoformat(nxt["service_from"]) == date.fromisoformat(l["service_until"]) + timedelta(days=1)
            check("lines.json", f"{f} : ligne suivante dès le lendemain du dernier jour", ok, True)
        # Intérim (2 janvier 2027) : ligne remplacée maintenue tant que sa remplaçante manque, jour assuré daté et décidé.
        if "succession_interim" in l:
            it = l["succession_interim"] or {}
            check("lines.json", f"{f} : intérim d'une ligne remplacée", "successor" in l, True)
            check("lines.json", f"{f} : intérim daté et décidé (AAAA-MM-JJ)",
                  _iso_required(it.get("until")) and _iso_required(it.get("decided_on")) and bool((it.get("note") or "").strip()), True)
    hub_members = [m for members in doc["groups"]["NOCTILIEN"]["hubs"].values() for m in members]
    for m in hub_members:
        check("lines.json", f"pôle Noctilien {m} présent", m in ids, True)


def favorites_v2() -> None:
    """R-103 (D-8) : favoris automatiques de l'accueil, contre tools/reference/v2_favorites.py."""
    import v2_favorites
    doc = json.loads((ROOT / "tests" / "rules-v2" / "favorites.json").read_text(encoding="utf-8"))
    for c in doc["cases"]:
        check("rules-v2/favorites.json", c["id"], v2_favorites.run_case(c), c["expected"])


def realtime_v2() -> None:
    import v2_realtime as v2
    doc = json.loads((ROOT / "tests" / "rules-v2" / "realtime_merge.json").read_text(encoding="utf-8"))
    ctx = doc["context"]
    for c in doc["merge_cases"]:
        check("rules-v2/realtime_merge.json", c["id"], v2.run_rule_case(ctx, c), c["expected"])
    for c in doc["breaker_cases"]:
        br = v2.CircuitBreaker()
        for t, ok, retry in c["events"]:
            br.record(t, ok, retry)
        check("rules-v2/realtime_merge.json", c["id"], [[t, br.allow(t)] for t, _ in c["probes"]], c["probes"])


def _utc(value):
    return None if value is None else int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())


def _utc_text(seconds):
    from datetime import timezone
    return None if seconds is None else datetime.fromtimestamp(seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def traffic_v2() -> None:
    import v2_traffic as tv
    name = "rules-v2/traffic_rules.json"
    doc = json.loads((ROOT / "tests" / "rules-v2" / "traffic_rules.json").read_text(encoding="utf-8"))
    for c in doc["html_cases"]:
        check(name, c["id"], tv.html_to_text(c["html"]), c["expected"])
    for c in doc["title_cases"]:
        check(name, c["id"], tv.title_line(c["title"]), c["expected"])
    for c in doc["timing_cases"]:
        got = tv.timing({"applicationPeriods": [{"begin": b, "end": e} for b, e in c["periods"]]}, _utc(c["now"]))
        got = {k: (_utc_text(v) if k in ("until", "next", "next_end", "last_end") else v) for k, v in got.items()}
        check(name, c["id"], got, c["expected"])
    patterns = {"RER_B": [[tuple(x) for x in p] for p in doc["fixtures"]["rer_b"]]}
    for c in doc["axis_cases"]:
        d = {"title": c["title"], "message": c["message"],
             "impactedSections": [{"lineId": l, "from": {"type": "stop_area", "id": a}, "to": {"type": "stop_area", "id": b}}
                                  for l, a, b in c["sections"]]}
        check(name, c["id"], tv.keep_on_axis(c["line"], d, c["line_id"], c["stop_points"], patterns.get(c["line"], [])),
              c["expected"])
    for c in doc["status_cases"]:
        check(name, c["id"], tv.line_status(c["items"]), c["expected"])
    for c in doc["reading_cases"]:
        check(name, c["id"], tv.reading_state(_utc(c["received"]), _utc(c["last_updated"]), _utc(c["now"])), c["expected"])
    # R-82 en v2 : la règle v1 en texte libre (dernier recours) reste celle de traffic_axis_filter.json.
    for c in load("traffic_axis_filter.json")["cases"]:
        if len(c["line_names"]) == 1 and not c["stops"] and c["line_names"][0] in ("RER B", "RER C"):
            code = "RER_B" if c["line_names"][0] == "RER B" else "RER_C"
            got = tv.keep_on_axis(code, {"title": c["summary"]}, "line:x", [], [])
            check("traffic_axis_filter.json (v2, texte libre)", c["id"], got, c["expected"])


def home_only_lines_sectors() -> None:
    """Aéroports de l'accueil seulement (Beauvais, D-3 révisée le 8 décembre 2026) : même liste dans data/lines.json
    (home_only_sectors), dans le lecteur de référence (HOME_ONLY_SECTORS) et dans l'application (Sector.homeOnly) ;
    leurs lignes ont le site de leur exploitant (external_info : site, adresse https), message fixe de la fiche ligne."""
    import re
    sys.path.insert(0, str(ROOT / "tools" / "pipeline"))
    import timetable_reader
    doc = json.loads((ROOT / "data" / "lines.json").read_text(encoding="utf-8"))
    home_only = set(doc.get("home_only_sectors") or {})
    check("lines.json", "aéroports de l'accueil seulement : référentiel et lecteur d'accord",
          sorted(timetable_reader.HOME_ONLY_SECTORS), sorted(home_only))
    kt_path = ROOT / "app/src/main/java/com/airportconnect/app/data/timetable/TimetableModels.kt"
    if kt_path.exists():          # dépôt de l'application seulement (le dépôt public n'a pas le code de l'application)
        m = re.search(r"enum class Sector\(([^)]*)\)\s*\{([^}]*)\}", kt_path.read_text(encoding="utf-8"))
        app_home_only = set(re.findall(r"(\w+)\(homeOnly = true\)", m.group(2))) if m else set()
        check("lines.json", "aéroports de l'accueil seulement : référentiel et application d'accord",
              sorted(app_home_only), sorted(home_only))
    for l in doc["lines"]:
        info = l.get("external_info")
        only = l["state"] == "active" and set(l["sectors"]) <= home_only
        check("lines.json", f"{l['id']} : site de l'exploitant si et seulement si accueil seulement", bool(info), only)
        if info:
            check("lines.json", f"{l['id']} : site et adresse https",
                  (isinstance(info.get("site"), str) and bool(info["site"].strip()),
                   isinstance(info.get("url"), str) and info["url"].startswith("https://") and " " not in info["url"]),
                  (True, True))


def data_files() -> None:
    places = json.loads((ROOT / "data" / "places.json").read_text(encoding="utf-8"))["places"]
    ids = [p["id"] for p in places]
    check("places.json", "identifiants uniques", len(ids) == len(set(ids)), True)
    lines = {l["id"]: l for l in json.loads((ROOT / "data" / "lines.json").read_text(encoding="utf-8"))["lines"]}
    sectors = ("ROISSY", "ORLY", "BOURGET", "BEAUVAIS")   # Beauvais de retour, accueil seulement (D-3 révisée, 8 décembre 2026)
    home_only_lines_sectors()
    for p in places:
        check("places.json", f"{p['id']} parent connu", p.get("parent") in (None, *ids), True)
        kind = p.get("kind")
        check("places.json", f"{p['id']} sorte de lieu", kind in ("airport", "city"), True)
        if kind == "airport":
            check("places.json", f"{p['id']} secteur", p.get("sector") in sectors, True)
            check("places.json", f"{p['id']} au moins un arrêt", bool(p.get("stop_areas") or p.get("stop_points")), True)
            check("places.json", f"{p['id']} sans point de montée", "boarding" in p, False)
        elif kind == "city":
            # R-100, D-13 : un point de montée par ligne active, zone d'arrêt GTFS et nom attendu
            check("places.json", f"{p['id']} ville sans secteur, arrêts ni parent",
                  [k for k in ("sector", "stop_areas", "stop_points", "parent") if k in p], [])
            boarding = p.get("boarding") or []
            check("places.json", f"{p['id']} points de montée", bool(boarding), True)
            codes = [b.get("line") for b in boarding]
            check("places.json", f"{p['id']} une ligne au plus une fois", len(codes) == len(set(codes)), True)
            for b in boarding:
                ln = lines.get(b.get("line"), {})
                check("places.json", f"{p['id']} {b.get('line')} ligne active", ln.get("state"), "active")
                check("places.json", f"{p['id']} {b.get('line')} zone d'arrêt et nom",
                      str(b.get("stop_area", "")).startswith("IDFM:") and bool(b.get("name")), True)
                # R-100, R-102 : « outside_city » (point de montée hors de la ville, pas une destination « Paris ») est un booléen
                check("places.json", f"{p['id']} {b.get('line')} outside_city booléen",
                      isinstance(b.get("outside_city", False), bool), True)
    check("places.json", "un seul lieu ville, en tête (lieu par défaut de l'accueil)",
          [p["id"] for p in places if p.get("kind") == "city"] == [places[0]["id"]], True)
    terminal_names(json.loads((ROOT / "data" / "places.json").read_text(encoding="utf-8")).get("terminal_names"), places, ids)
    adjustments(ids_lines=lines)
    upcoming_pages_file(lines)
    plans_sources(lines)
    design_tokens(lines)
    embedded_font()
    android_resources()


def upcoming_pages_file(lines: dict) -> None:
    """Pages « Avant-première » (R-135) : règles du générateur (tools/pipeline/upcoming_pages.py), une page par ligne
    à venir que l'application simule (sa carte « À venir » l'ouvre) ; rappel quand la vérification date de plus d'un
    mois."""
    path = ROOT / "data" / "upcoming.json"
    if not path.exists():
        return
    sys.path.insert(0, str(ROOT / "tools" / "pipeline"))
    import upcoming_pages  # noqa: E402
    doc = json.loads(path.read_text(encoding="utf-8"))
    states = {k: v["state"] for k, v in lines.items()}
    pages, errors, active = upcoming_pages.pages_for_base(doc, states)
    for e in errors:
        check("upcoming.json", f"page {e['page']}", e["problems"], [])
    check("upcoming.json", "aucune page d'une ligne passée en service", active, [])
    sim_path = ROOT / "app/src/main/assets/simulation/lines.json"
    if sim_path.exists():
        simulated = {l["id"] for l in json.loads(sim_path.read_text(encoding="utf-8"))["lines"]}
        check("upcoming.json", "pages de lignes simulées (ouvertes par leur carte « À venir »)",
              sorted(p["line"] for p in pages if p["line"] not in simulated), [])
    for p in doc.get("pages") or []:
        checked = p.get("checked_on")
        if checked and _iso_required(checked) and (date.today() - date.fromisoformat(checked)).days > 31:
            notes.append(f"page « Avant-première » {p.get('line')} vérifiée le {checked} : à revoir (data/upcoming.json)")


def plans_sources(lines: dict) -> None:
    """Contrôle statique de data/plans-sources.json (R-180 à R-186), sans réseau."""
    doc = json.loads((ROOT / "data" / "plans-sources.json").read_text(encoding="utf-8"))
    check("plans-sources.json", "schéma", doc["schema"], "airport-connect/plans-sources@1")
    for key in ("line_documents", "network_plans"):
        ds = doc["datasets"][key]
        check("plans-sources.json", f"jeu {key} complet", all(ds.get(k) for k in ("portal", "dataset_id", "licence")), True)
    for lid, fb in doc["fallbacks"].items():
        check("plans-sources.json", f"repli {lid} : ligne active", lines.get(lid, {}).get("state"), "active")
        path = fb["url"].split("?")[0].lower()
        check("plans-sources.json", f"repli {lid} : lien direct vers un fichier en https",
              fb["url"].startswith("https://") and path.endswith((".pdf", ".jpg", ".jpeg", ".png", ".webp")), True)
        check("plans-sources.json", f"repli {lid} : motif et éditeur", bool(fb.get("reason") and fb.get("provider")), True)
    for lid, np in doc["no_plan"].items():
        check("plans-sources.json", f"sans plan {lid} : ligne active", lines.get(lid, {}).get("state"), "active")
        check("plans-sources.json", f"sans plan {lid} : motif", bool(np.get("reason")), True)
        check("plans-sources.json", f"sans plan {lid} : pas de repli contradictoire", lid in doc["fallbacks"], False)
    groups = {l.get("group") for l in lines.values() if l.get("group")}
    for pid, spec in doc["network_plans"].items():
        check("plans-sources.json", f"plan de réseau {pid} : groupe de lignes connu", spec["lines_group"] in groups, True)
    lim = doc["limits"]
    check("plans-sources.json", "limites cohérentes",
          lim["max_bytes"] > 0 and lim["old_document_days"] > 0 and 0 < lim["max_failure_ratio"] < 1, True)


def _luminance(hex_color: str) -> float:
    h = hex_color.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) / 255 for i in (0, 2, 4))
    f = lambda c: c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4  # noqa: E731
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)


def contrast(a: str, b: str) -> float:
    la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def badge_text_color(bg: str, official: str, minimum: float) -> str:
    """Règle des pastilles de lignes (design/contrast.json) : texte officiel s'il suffit, sinon noir ou blanc."""
    if contrast(bg, official) >= minimum:
        return official
    return "#000000" if contrast(bg, "#000000") >= contrast(bg, "#FFFFFF") else "#FFFFFF"


def design_tokens(lines: dict) -> None:
    """Design system Roissy 72 : chaque couple de couleurs déclaré atteint son contraste dans chaque thème."""
    tokens = json.loads((ROOT / "design" / "tokens.json").read_text(encoding="utf-8"))
    rules = json.loads((ROOT / "design" / "contrast.json").read_text(encoding="utf-8"))
    themes = [t["id"] for t in tokens["color"]["themes"]]
    colors = {t["name"]: t["value"] for t in tokens["color"]["tokens"]}
    names = [t["name"] for fam in ("color", "spacing", "radius", "size", "border", "shadow") for t in tokens[fam]["tokens"]]
    check("design/tokens.json", "noms uniques", len(names) == len(set(names)), True)
    for name, value in colors.items():
        check("design/tokens.json", f"{name} défini dans chaque thème", sorted(value) == sorted(themes), True)
    for p in rules["pairs"]:
        for th in themes:
            r = contrast(colors[p["fg"]][th], colors[p["bg"]][th])
            check("design/contrast.json", f"{p['fg']} sur {p['bg']} ({th}) ≥ {p['min']}", r >= p["min"], True)
    for st in (s for g in tokens["type"]["groups"] for s in g["styles"]):
        check("design/tokens.json", f"style {st['name']} ≥ 14 px", int(st["fontSize"].rstrip("px")) >= 14, True)
    badge = next(s for g in tokens["type"]["groups"] for s in g["styles"] if s["name"] == "badge")
    check("design/tokens.json", "pastille en gras de 19 px minimum", (int(badge["fontSize"].rstrip("px")) >= 19, badge["fontWeight"] >= 700), (True, True))
    m = rules["line_badges"]["min"]
    for l in lines.values():
        if l["state"] != "active":
            continue
        bg = l["gtfs"]["color"]
        fg = badge_text_color(bg, l["gtfs"]["text_color"], m)
        check("design/contrast.json", f"pastille {l['id']} ≥ {m}:1", contrast(bg, fg) >= m, True)
    icons = sorted(p.stem for p in (ROOT / "design" / "icons").glob("*.svg"))
    check("design/icons", "jeu de pictogrammes complet", icons, sorted([
        "aeroport", "alerte", "bus", "changer", "departs", "direction", "favori", "fermer", "incomplet", "info",
        "lignes", "marche", "metro", "navette", "non-desservi", "nuit", "plan", "position", "prevu", "retour",
        "reglages", "suivi", "suivi-estime", "suspens", "temps-reel", "titre", "trafic", "train", "tram"]))


def _iso_required(v) -> bool:
    return v is not None and _iso_or_none(v)


def terminal_names(meta, places: list, ids: list) -> None:
    """R-35 et D-11 : noms des terminaux de CDG appliqués dès la première version, sans collision de libellés."""
    check("places.json", "noms des terminaux : bloc présent", isinstance(meta, dict), True)
    if not isinstance(meta, dict):
        return
    check("places.json", "noms des terminaux : date d'effet ISO", _iso_required(meta.get("effective")), True)
    check("places.json", "noms des terminaux : date de vérification ISO", _iso_required(meta.get("checked_on")), True)
    check("places.json", "noms des terminaux : sources https",
          bool(meta.get("sources")) and all(u.startswith("https://") for u in meta["sources"]), True)
    for pid in meta.get("descriptive_labels") or {}:
        check("places.json", f"libellé descriptif {pid} : lieu connu", pid in ids, True)
    for p in places:
        check("places.json", f"{p['id']} ancien nom en français et en anglais, ou aucun",
              bool(p.get("former_fr")) == bool(p.get("former_en")), True)
    for pid in meta.get("gtfs_labels") or {}:
        check("places.json", f"libellé GTFS {pid} : lieu connu", pid in ids, True)
    for p in places:
        # Un lieu a soit son libellé fixe (français et anglais), soit le nom GTFS d'une zone d'arrêt, sans ancien nom.
        gtfs_label = bool(p.get("label_from_stop_area"))
        check("places.json", f"{p['id']} : libellé fixe ou libellé GTFS, pas les deux",
              (gtfs_label, bool(p.get("label_fr")), bool(p.get("label_en"))) in ((True, False, False), (False, True, True)), True)
        if gtfs_label:
            check("places.json", f"{p['id']} : libellé GTFS sans ancien nom", bool(p.get("former_fr") or p.get("former_en")), False)
            check("places.json", f"{p['id']} : libellé GTFS déclaré", p["id"] in (meta.get("gtfs_labels") or {}), True)
    # Messages d'information (R-108) : schéma, champs complets, dates de Paris sans fuseau, fin après le début.
    npath = ROOT / "data" / "notices.json"
    if npath.exists():
        ndoc = json.loads(npath.read_text(encoding="utf-8"))
        check("notices.json", "schéma", ndoc.get("schema"), "airport-connect/notices@1")
        nids = [n.get("id") for n in ndoc.get("notices", [])]
        check("notices.json", "identifiants uniques", len(set(nids)), len(nids))
        for n in ndoc.get("notices", []):
            f = f"notices.json {n.get('id')}"
            check(f, "secteurs connus", bool(n.get("sectors")) and set(n["sectors"]) <= {"ROISSY", "ORLY", "BOURGET"}, True)
            check(f, "écrans connus", bool(n.get("screens")) and set(n["screens"]) <= {"search", "plan", "line"}, True)
            check(f, "sorte connue (perturbation ou information)", n.get("kind") in {"disruption", "info"}, True)
            if "lines" in n:
                known = {l["id"] for l in json.loads((ROOT / "data" / "lines.json").read_text(encoding="utf-8"))["lines"]}
                check(f, "lignes ciblées connues", bool(n["lines"]) and set(n["lines"]) <= known, True)
            check(f, "titre et texte en français et en anglais",
                  all((n.get(k) or {}).get(l, "").strip() for k in ("title", "body") for l in ("fr", "en")), True)
            try:
                s_, e_ = datetime.fromisoformat(n["start"]), datetime.fromisoformat(n["end"])
                dates_ok = s_ < e_ and s_.tzinfo is None and e_.tzinfo is None
            except (KeyError, ValueError):
                dates_ok = False
            check(f, "début et fin lisibles, heures de Paris, fin après le début", dates_ok, True)
            check(f, "décision datée et source", bool(_iso_required(n.get("decided_on")) and n.get("source")), True)
    # Noms d'arrêts corrigés (exception datée à R-30) : quai, ancien nom, nouveau nom, raison et date ; un quai une fois.
    fixes = (json.loads((ROOT / "data" / "places.json").read_text(encoding="utf-8")).get("stop_name_overrides") or {}).get("stops", [])
    for o in fixes:
        check("places.json", f"nom corrigé {o.get('stop')} : quai, ancien et nouveau noms, raison, date",
              all(o.get(k) for k in ("stop", "gtfs_name", "name", "reason")) and _iso_required(o.get("decided_on")), True)
        check("places.json", f"nom corrigé {o.get('stop')} : différent de l'ancien", o.get("name") != o.get("gtfs_name"), True)
    check("places.json", "noms corrigés : un quai une fois", len({o.get("stop") for o in fixes}), len(fixes))
    for key in ("label_fr", "label_en", "short_label"):
        values = [p[key] for p in places if key in p]
        dup = sorted({v for v in values if values.count(v) > 1})
        check("places.json", f"{key} uniques", dup, [])


def embedded_font() -> None:
    """ADR-6 : police embarquée inchangée (empreinte), licence livrée, graisses et caractères couverts."""
    doc = json.loads((ROOT / "design" / "fonts" / "fonts.json").read_text(encoding="utf-8"))
    tokens = json.loads((ROOT / "design" / "tokens.json").read_text(encoding="utf-8"))
    weights = sorted({st["fontWeight"] for g in tokens["type"]["groups"] for st in g["styles"]})
    check("design/fonts", "une seule police", len(doc["fonts"]), 1)
    f = doc["fonts"][0]
    data = (ROOT / "design" / "fonts" / f["file"]).read_bytes()
    check("design/fonts", f"{f['file']} : taille de la fiche", len(data), f["bytes"])
    check("design/fonts", f"{f['file']} : empreinte de la fiche (fichier non modifié)", hashlib.sha256(data).hexdigest(), f["sha256"])
    lic = (ROOT / "design" / "fonts" / f["license_file"]).read_text(encoding="utf-8")
    check("design/fonts", "licence OFL 1.1 livrée avec son nom réservé",
          "SIL Open Font License, Version 1.1" in lic and f"Reserved Font Name '{f['reserved_font_name']}'" in lic, True)
    check("design/tokens.json", "famille des tokens = police embarquée",
          tokens["type"]["families"]["sans"].startswith(f'"{f["family"]}"'), True)
    check("design/fonts", "graisses des tokens = graisses déclarées", weights, f["weights_used"])
    lo, hi = f["wght_axis"]
    check("design/fonts", "graisses dans l'axe de la police", all(lo <= w <= hi for w in weights), True)
    for w in f["weights_used"]:
        check("design/fonts", f"chiffres à chasse fixe en {w}", len(f["digit_advances"][str(w)]), 1)
    cover = [tuple(int(x, 16) for x in r.split("-")) for r in f["coverage"]]
    # Textes affichés par l'application et issus des données (les notes et titres de sources ne s'affichent pas).
    places = json.loads((ROOT / "data" / "places.json").read_text(encoding="utf-8"))["places"]
    lines_doc = json.loads((ROOT / "data" / "lines.json").read_text(encoding="utf-8"))["lines"]
    adj = json.loads((ROOT / "data" / "adjustments.json").read_text(encoding="utf-8"))["adjustments"]
    shown = [p.get(k) for p in places for k in ("label_fr", "label_en", "short_label", "former_fr", "former_en")]
    shown += [l.get("display_name") for l in lines_doc]
    shown += [(l.get("gtfs") or {}).get(k) for l in lines_doc for k in ("short_name", "long_name")]
    shown += [(l.get("future") or {}).get("scope") for l in lines_doc]
    shown += [a.get(k) for a in adj for k in ("title_fr", "summary_fr")]
    shown += [s_.get(k) for a in adj for s_ in a.get("not_served", []) for k in ("direction_label", "replacement_label")]
    shown += [st.get("sample") for g in tokens["type"]["groups"] for st in g["styles"]]
    # Pages « Avant-première » (R-135) : tous leurs textes s'affichent, titres des sources compris.
    up = ROOT / "data" / "upcoming.json"
    if up.exists():
        def texts(v):
            if isinstance(v, str):
                yield v
            elif isinstance(v, dict):
                for k, x in v.items():
                    if k not in ("url", "watch", "line", "state", "section", "shape", "accent", "checked_on", "date", "chain", "lines"):
                        yield from texts(x)
            elif isinstance(v, list):
                for x in v:
                    yield from texts(x)
        shown += list(texts(json.loads(up.read_text(encoding="utf-8"))["pages"]))
    shown = [t for t in shown if t]
    check("design/fonts", "textes affichés recensés", len(shown) > 100, True)
    missing = sorted({c for t in shown for c in t if not any(a <= ord(c) <= b for a, b in cover)})
    check("design/fonts", "tous les caractères des données couverts par la police", missing, [])


def android_resources() -> None:
    """Les ressources Android générées depuis design/ (thème Compose, couleurs, pictogrammes, police) sont à jour.

    Sans dossier app/ (dépôt public airport-connect-data, ADR-8), il n'y a rien à vérifier."""
    if not (ROOT / "app").is_dir():
        return
    import importlib.util
    spec = importlib.util.spec_from_file_location("gen_android", ROOT / "tools" / "design" / "gen_android.py")
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    files = gen.outputs()
    for path, data in sorted(files.items()):
        rel = path.relative_to(gen.ROOT).as_posix()
        check("app (généré)", rel, path.exists() and path.read_bytes() == data, True)
    app_timetable()
    app_plans()
    app_settings()
    app_tickets()
    app_simulation()
    app_archives()
    app_operators()
    app_plans_client()


# Points à compléter avant la publication (affichés sans faire échouer la vérification).
notes: list = []


def app_settings() -> None:
    """Réglages (spec § 21) : langues proposées, textes de licence livrés tels quels, composants tiers déclarés,
    champs des mentions légales encore à remplir."""
    import re
    import xml.etree.ElementTree as ET
    res = ROOT / "app/src/main/res"
    locales = [e.get("{http://schemas.android.com/apk/res/android}name")
               for e in ET.parse(res / "xml/locales_config.xml").getroot()]
    gradle = (ROOT / "app/build.gradle.kts").read_text(encoding="utf-8")
    filters = re.search(r'localeFilters \+= listOf\(([^)]*)\)', gradle)
    check("app (réglages)", "langues proposées = langues livrées (localeFilters)",
          locales, re.findall(r'"([^"]+)"', filters.group(1)) if filters else None)
    check("app (réglages)", "langues proposées = dossiers de textes",
          sorted(locales), sorted(["fr"] + [p.name.removeprefix("values-") for p in res.glob("values-??")]))
    lic = ROOT / "app/src/main/assets/licences"
    doc = json.loads((lic / "notices.json").read_text(encoding="utf-8"))
    check("app (licences)", "schéma", doc["schema"], "airport-connect/open-source@1")
    for key, l in sorted(doc["licences"].items()):
        data = (lic / l["file"]).read_bytes() if (lic / l["file"]).exists() else b""
        check("app (licences)", f"{key} : texte livré tel quel", hashlib.sha256(data).hexdigest(), l["sha256"])
    check("app (licences)", "OFL de l'écran = OFL de la police (design/fonts)",
          (lic / "ofl-1.1.txt").read_bytes() == (ROOT / "design/fonts/OFL.txt").read_bytes(), True)
    ids = [c["id"] for c in doc["components"]]
    check("app (licences)", "composants uniques", len(ids) == len(set(ids)), True)
    for c in doc["components"]:
        check("app (licences)", f"{c['id']} : licence connue, nom, titulaire, lien https",
              (c["licence"] in doc["licences"], bool(c["name"]), bool(c["holder"]), c["url"].startswith("https://")),
              (True, True, True, True))
        if c.get("notice"):
            check("app (licences)", f"{c['id']} : notice livrée", (lic / c["notice"]).exists(), True)
    check("app (licences)", "police déclarée", [c["id"] for c in doc["components"] if c["kind"] == "font"], ["source-sans-3"])
    legal = ET.parse(res / "values/legal.xml").getroot()
    legal_en = {e.get("name"): e.text for e in ET.parse(res / "values-en/legal.xml").getroot()}
    for e in legal:
        # Le nom de l'éditeur a sa version anglaise (2 décembre 2026) ; les autres champs valent pour les deux langues.
        if e.get("name") in legal_en:
            check("app (mentions)", f"{e.get('name')} : traduit en anglais", bool((legal_en[e.get("name")] or "").strip()), True)
        else:
            check("app (mentions)", f"{e.get('name')} : non traduisible", e.get("translatable"), "false")
        if "À compléter" in (e.text or ""):
            notes.append(f"mentions légales : {e.get('name')} (res/values/legal.xml)")
        elif not (e.text or "").strip():
            notes.append(f"mentions légales : {e.get('name')} vide, à renseigner (res/values/legal.xml)")


# Tarifs lus par l'onglet Titres (TicketsScreen) : titre → variantes attendues.
FARE_KEYS = {
    "airports": ["full", "reduced"], "metro_train_rer": ["full", "reduced"], "bus_tram": ["full", "reduced"],
    "on_board_sms_card": ["full"], "navigo_jour": ["full"], "navigo_semaine": ["full"], "navigo_mois": ["full"],
    "paris_visite": ["day1", "day2", "day3", "day5"], "liberte_plus": ["airports", "metro_train_rer", "bus_tram"],
    "navigo_easy_card": ["full"],
    # Navettes Aérobus de Beauvais (8 décembre 2026) : billet de l'exploitant, adulte aller simple, en ligne et sur place
    # (site de l'aéroport Paris-Beauvais, relevé du 8 décembre 2026).
    "aerobus": ["full", "on_site"],
}


def app_tickets() -> None:
    """Onglet Titres (spec § 22) : tarifs datés et sourcés, applications d'achat déclarées au manifeste."""
    import xml.etree.ElementTree as ET
    doc = json.loads((ROOT / "app/src/main/assets/tickets/fares.json").read_text(encoding="utf-8"))
    check("app (titres)", "schéma", doc["schema"], "airport-connect/fares@1")
    check("app (titres)", "dates ISO", _iso_required(doc["valid_from"]) and _iso_required(doc["checked_on"]), True)
    # Une grille annoncée peut être affichée avant son entrée en vigueur (grille 2027, décision de Julien du 15 décembre
    # 2026) : relevé au plus 31 jours avant.
    check("app (titres)", "relevé au plus 31 jours avant l'entrée en vigueur",
          (date.fromisoformat(doc["valid_from"]) - date.fromisoformat(doc["checked_on"])).days <= 31, True)
    check("app (titres)", "sources https", bool(doc["sources"]) and all(u.startswith("https://") for u in doc["sources"]), True)
    check("app (titres)", "lien « tous les tarifs » https", doc["more_url"].startswith("https://"), True)
    for key, variants in FARE_KEYS.items():
        got = doc["fares"].get(key, {})
        check("app (titres)", f"{key} : variantes", sorted(got), sorted(variants))
        check("app (titres)", f"{key} : prix entiers positifs (centimes)",
              all(isinstance(v, int) and v > 0 for v in got.values()), True)
    check("app (titres)", "aucun tarif non affiché", sorted(doc["fares"]), sorted(FARE_KEYS))
    ns = "{http://schemas.android.com/apk/res/android}"
    manifest = ET.parse(ROOT / "app/src/main/AndroidManifest.xml").getroot()
    queried = sorted(p.get(ns + "name") for q in manifest.iter("queries") for p in q.iter("package"))
    check("app (titres)", "applications d'achat déclarées au manifeste (<queries>)",
          sorted(a["package"] for a in doc["apps"]), queried)
    if date.fromisoformat(doc["valid_from"]).year < date.today().year:
        notes.append(f"tarifs de l'onglet Titres en vigueur depuis le {doc['valid_from']} : à revoir pour {date.today().year}"
                     " (app/src/main/assets/tickets/fares.json)")


def app_simulation() -> None:
    """Lignes simulées (spec § 14, R-131 à R-134) : fichier cohérent, lignes du référentiel encore futures (une ligne peut
    en être absente, comme la 15), nom et mode, sources datées ; rappel une fois la mise en service annoncée passée (la
    ligne doit alors arriver dans le GTFS)."""
    doc = json.loads((ROOT / "app/src/main/assets/simulation/lines.json").read_text(encoding="utf-8"))
    lines = {l["id"]: l for l in json.loads((ROOT / "data" / "lines.json").read_text(encoding="utf-8"))["lines"]}
    f = "app (simulation)"
    check(f, "schéma", doc["schema"], "airport-connect/simulation@1")
    check(f, "relevé daté", _iso_required(doc["checked_on"]), True)
    hhmm = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")
    for ln in doc["lines"]:
        lid = ln["id"]
        # Ligne future, absente du référentiel (15), ou en service datée (service_from, R-14) en attendant sa publication par
        # IDFM (7813, 5 décembre 2026) : sa carte « À venir » cède la place à la vraie dès que la base la donne en service.
        ref = lines.get(lid, {})
        dated = ref.get("state") == "active" and bool(ref.get("service_from"))
        check(f, f"{lid} : ligne future du référentiel, absente, ou en service datée",
              "future" if dated else ref.get("state", "future"), "future")
        if dated:
            check(f, f"{lid} : mise en service du tracé = premier jour du référentiel",
                  [ph["opening"] for ph in ln["phases"]][:1], [ref["service_from"]])
        check(f, f"{lid} : nom et mode", bool(ln.get("name")) and ln.get("app_type") in {l["app_type"] for l in lines.values()}, True)
        check(f, f"{lid} : groupe", ln.get("group"), "GPE" if lid.startswith("METRO_") else None)
        check(f, f"{lid} : note de l'onglet Trafic en français et en anglais",
              all((ln.get("note") or {}).get(k, "").strip() for k in ("fr", "en")), True)
        check(f, f"{lid} : couleur #RRGGBB ou aucune", ln.get("color") is None or bool(re.match(r"^#[0-9A-F]{6}$", ln["color"])), True)
        check(f, f"{lid} : sources https datées", bool(ln["sources"]) and all(
            s["url"].startswith("https://") and _iso_required(s["checked_on"]) for s in ln["sources"]), True)
        check(f, f"{lid} : tracé par défaut connu", ln["default_phase"] in [p["id"] for p in ln["phases"]], True)
        for ph in ln["phases"]:
            pid = f"{lid}/{ph['id']}"
            check(f, f"{pid} : une durée par interstation", len(ph["runs"]), len(ph["stations"]) - 1)
            check(f, f"{pid} : durées positives", all(isinstance(r, int) and r > 0 for r in ph["runs"]), True)
            check(f, f"{pid} : heures HH:MM", all(hhmm.match(t) for t in ph["first"] + ph["last"]), True)
            check(f, f"{pid} : deux sens", (len(ph["first"]), len(ph["last"])), (2, 2))
            check(f, f"{pid} : intervalle par défaut en dernier",
                  [k for k in ("days", "from", "to") if k in ph["headways"][-1]], [])
            check(f, f"{pid} : mise en service AAAA, AAAA-MM, AAAA-MM-JJ, AAAA-saison ou AAAA-end",
                  bool(re.match(r"^\d{4}(-\d{2}(-\d{2})?|-(spring|summer|autumn|winter|end))?$", ph["opening"])), True)
            check(f, f"{pid} : certitude de la date (announced ou to_confirm)",
                  ph.get("opening_status", "announced") in {"announced", "to_confirm"}, True)
            check(f, f"{pid} : gares d'ancrage IDFM", all(st.get("stop_area") is None or st["stop_area"].startswith("IDFM:")
                                                           for st in ph["stations"]), True)
            opening = ph["opening"]
            year = int(opening[:4])
            # Fin de la période annoncée : la date, le mois, la saison (hiver : jusqu'au 20 mars suivant) ou l'année.
            seasons = {"spring": date(year, 6, 20), "summer": date(year, 9, 22), "autumn": date(year, 12, 21),
                       "winter": date(year + 1, 3, 20), "end": date(year, 12, 31)}
            end = (date.fromisoformat(opening) if len(opening) == 10 else
                   seasons[opening[5:]] if opening[5:] in seasons else
                   date(year, int(opening[5:7]), 28) if len(opening) == 7 else date(year, 12, 31))
            if end < date.today():
                notes.append(f"{pid} : mise en service annoncée ({opening}) passée, vérifier l'arrivée de la ligne dans le GTFS"
                             " et revoir app/src/main/assets/simulation/lines.json")


def app_operators() -> None:
    """Exploitants (spec § 2, R-16) : un par ligne en service, relevé daté dans le référentiel des lignes d'IDFM ;
    rappel au-delà de trois mois (les contrats de bus changent d'exploitant)."""
    doc = json.loads((ROOT / "app/src/main/assets/lines/operators.json").read_text(encoding="utf-8"))
    active = {l["id"] for l in json.loads((ROOT / "data" / "lines.json").read_text(encoding="utf-8"))["lines"] if l["state"] == "active"}
    f = "app (exploitants)"
    check(f, "schéma", doc["schema"], "airport-connect/operators@1")
    check(f, "relevé daté", _iso_required(doc["checked_on"]), True)
    check(f, "lignes en service sans exploitant", sorted(active - set(doc["operators"])), [])
    check(f, "exploitants non vides", all(names and all(n.strip() for n in names) for names in doc["operators"].values()), True)
    named = {n for names in doc["operators"].values() for n in names}
    check(f, "noms courts d'exploitants relevés", sorted(set(doc.get("short_names", {})) - named), [])
    if (date.today() - date.fromisoformat(doc["checked_on"])).days > 92:
        notes.append("exploitants relevés il y a plus de trois mois : refaire le relevé du référentiel des lignes d'IDFM"
                     " (app/src/main/assets/lines/operators.json)")


def app_archives() -> None:
    """Lignes disparues (spec § 21, R-195) : fichier complet en français et en anglais, sources https datées, ligne
    d'entrée aux archives connue du référentiel."""
    doc = json.loads((ROOT / "app/src/main/assets/archives/lines.json").read_text(encoding="utf-8"))
    known = {l["id"] for l in json.loads((ROOT / "data" / "lines.json").read_text(encoding="utf-8"))["lines"]}
    f = "app (archives)"
    check(f, "schéma", doc["schema"], "airport-connect/archives@1")
    check(f, "relevé daté", _iso_required(doc["checked_on"]), True)

    def texts(node):
        if isinstance(node, dict):
            if set(node) == {"fr", "en"}:
                yield node
            else:
                for v in node.values():
                    yield from texts(v)
        elif isinstance(node, list):
            for v in node:
                yield from texts(v)

    for ln in doc["lines"]:
        lid = ln["id"]
        check(f, f"{lid} : textes en français et en anglais",
              all(t["fr"].strip() and t["en"].strip() for t in texts(ln)), True)
        check(f, f"{lid} : itinéraires d'au moins deux arrêts", bool(ln["routes"]) and all(len(r["stops"]) >= 2 for r in ln["routes"]), True)
        check(f, f"{lid} : matériel, histoire et sources", bool(ln["rolling_stock"] and ln["history"] and ln["sources"]), True)
        check(f, f"{lid} : sources https datées", all(
            s["url"].startswith("https://") and _iso_required(s["checked_on"]) for s in ln["sources"]), True)
        if ln.get("shown_when_active"):
            check(f, f"{lid} : ligne d'entrée aux archives connue", ln["shown_when_active"] in known, True)
        # Lecture immersive : genres de chapitre connus, matériel et itinéraires montrés une fois, dessin embarqué,
        # ligne qui a pris la suite connue du référentiel.
        chapters = ln.get("chapters", [])
        check(f, f"{lid} : genres de chapitre", sorted({c.get("kind", "story") for c in chapters} - {"story", "history", "fleet", "routes"}), [])
        if chapters:
            check(f, f"{lid} : chapitres titrés", all(c.get("title") for c in chapters), True)
            check(f, f"{lid} : matériel et itinéraires montrés une fois",
                  [sum(c.get("kind") == k for c in chapters) for k in ("fleet", "routes")], [1, 1])
        if ln.get("drawing"):
            image = ROOT / "app/src/main/res/drawable-nodpi" / f"archive_{ln['drawing']['image']}.webp"
            check(f, f"{lid} : dessin embarqué", image.is_file(), True)
        if ln.get("successor"):
            check(f, f"{lid} : ligne qui a pris la suite connue", ln["successor"]["line"] in known, True)


def app_plans_client() -> None:
    """R-186 : l'application télécharge les plans avec le client déclaré du relevé quotidien, pour recevoir le document
    dont le catalogue porte l'empreinte."""
    pipeline = re.search(r'^USER_AGENT = "([^"]+)"', (ROOT / "tools/pipeline/fetch_plans.py").read_text(encoding="utf-8"), re.M)
    app = re.search(r'const val USER_AGENT = "([^"]+)"', (ROOT / "app/src/main/java/com/airportconnect/app/data/plans/PlansRepository.kt")
                    .read_text(encoding="utf-8"))
    check("app (plans)", "client déclaré identique à celui du relevé", app and app.group(1), pipeline and pipeline.group(1))


def app_plans() -> None:
    """Lot 3 : catalogue des plans embarqué lisible et complet (tools/app/embed_plans.py), catalogues réels des tests
    identiques à ceux publiés."""
    emb = _load_tool("embed_plans")
    cat = json.loads(emb.TARGET.read_text(encoding="utf-8"))
    check("app (plans)", "catalogue embarqué", emb.problems(cat), [])
    for name in ("catalogue-2026-10-08.json", "catalogue-2026-10-14.json"):
        test = json.loads((ROOT / "app/src/test/resources/plans" / name).read_text(encoding="utf-8"))
        check("app (plans)", f"{name} : format", test.get("schema"), emb.SCHEMA)


def _load_tool(name: str):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / "app" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def app_timetable() -> None:
    """Lot 1 : schéma SQLDelight et version lue par l'application à jour (ADR-3), base embarquée conforme à son
    manifeste et au schéma, résultats attendus du lecteur calculés sur cette base, textes FR et EN appariés."""
    import gzip
    import re
    import xml.etree.ElementTree as ET
    sq = _load_tool("gen_sqldelight")
    for path, content in sorted(sq.render().items()):
        check("app (généré)", path.relative_to(ROOT).as_posix(),
              path.exists() and path.read_text(encoding="utf-8") == content, True)
    assets = ROOT / "app/src/main/assets/timetable"
    m = json.loads((assets / "manifest.json").read_text(encoding="utf-8"))
    gz = (assets / "timetable.sqlite.gz").read_bytes()
    raw = gzip.decompress(gz)
    version = int(re.search(r"^PRAGMA user_version = (\d+);$", (ROOT / "schema/timetable.sql").read_text(encoding="utf-8"), re.M).group(1))
    check("base embarquée", "schéma du manifeste", (m["schema"], m["db_schema_version"]),
          ("airport-connect/timetable-manifest@1", version))
    check("base embarquée", "taille et empreinte du fichier compressé",
          (len(gz), hashlib.sha256(gz).hexdigest()), (m["file"]["bytes_gzip"], m["file"]["sha256_gzip"]))
    check("base embarquée", "taille et empreinte de la base",
          (len(raw), hashlib.sha256(raw).hexdigest()), (m["file"]["bytes"], m["file"]["sha256"]))
    check("base embarquée", "PRAGMA user_version", int.from_bytes(raw[60:64], "big"), version)
    goldens = _load_tool("reader_goldens")
    out = goldens.OUT
    check("app (généré)", out.relative_to(ROOT).as_posix(),
          out.exists() and out.read_text(encoding="utf-8") == goldens.render(), True)
    # Itinéraires (spec § 12) : résultats attendus de la lecture de référence sur les réponses PRIM enregistrées.
    jg = _load_tool("journey_goldens")
    text = json.dumps(jg.build(), ensure_ascii=False, indent=1, sort_keys=True) + "\n"
    check("app (généré)", jg.OUT.relative_to(ROOT).as_posix(),
          jg.OUT.exists() and jg.OUT.read_text(encoding="utf-8") == text, True)
    # Temps réel (spec § 16.2) : lecture et fusion de référence sur les réponses SIRI enregistrées.
    rg = _load_tool("realtime_goldens")
    check("app (généré)", rg.OUT.relative_to(ROOT).as_posix(),
          rg.OUT.exists() and rg.OUT.read_text(encoding="utf-8") == rg.render(), True)
    # Info trafic (spec § 9) : perturbations et statuts de référence sur la réponse enregistrée du 14 octobre 2026.
    tg = _load_tool("traffic_goldens")
    check("app (généré)", tg.OUT.relative_to(ROOT).as_posix(),
          tg.OUT.exists() and tg.OUT.read_text(encoding="utf-8") == tg.render(), True)
    for cname, meta in sorted(json.loads((tg.FIXTURES / "captures.json").read_text(encoding="utf-8"))["captures"].items()):
        body = gzip.decompress((tg.FIXTURES / f"{cname}.json.gz").read_bytes())
        check("app (trafic)", cname, (len(body), hashlib.sha256(body).hexdigest()), (meta["bytes"], meta["sha256"]))
    captures = json.loads((rg.FIXTURES / "captures.json").read_text(encoding="utf-8"))["captures"]
    for name, meta in sorted(captures.items()):
        body = gzip.decompress((rg.FIXTURES / f"{name}.json.gz").read_bytes())
        check("app (SIRI)", name, (len(body), hashlib.sha256(body).hexdigest()), (meta["bytes"], meta["sha256"]))
    names = {}
    for lang in ("values", "values-en"):
        tree = ET.parse(ROOT / "app/src/main/res" / lang / "strings.xml")
        names[lang] = {e.get("name") for e in tree.getroot() if e.get("translatable") != "false"}
    check("app (textes)", "français et anglais : mêmes clés", sorted(names["values"] ^ names["values-en"]), [])


def _iso_or_none(v) -> bool:
    if v is None:
        return True
    try:
        date.fromisoformat(v)
        return True
    except (TypeError, ValueError):
        return False


def adjustments(ids_lines: dict) -> None:
    """Contrôle statique de data/adjustments.json (R-90 à R-93), sans GTFS."""
    doc = json.loads((ROOT / "data" / "adjustments.json").read_text(encoding="utf-8"))
    check("adjustments.json", "schéma", doc["schema"], "airport-connect/adjustments@2")
    ids = [a["id"] for a in doc["adjustments"]]
    check("adjustments.json", "identifiants uniques", len(ids) == len(set(ids)), True)
    for a in doc["adjustments"]:
        k = a["id"]
        check("adjustments.json", f"{k} statut", a["status"] in ("draft", "published"), True)
        check("adjustments.json", f"{k} nature", a["kind"] in ("temporary", "permanent"), True)
        check("adjustments.json", f"{k} ligne active connue", ids_lines.get(a["line"], {}).get("state"), "active")
        check("adjustments.json", f"{k} dates ISO", _iso_or_none(a["valid_from"]) and _iso_or_none(a["valid_until"])
              and _iso_or_none(a["checked_on"]), True)
        if a["valid_from"] and a["valid_until"]:
            check("adjustments.json", f"{k} période ordonnée", a["valid_from"] <= a["valid_until"], True)
        if a["status"] != "published":
            continue
        check("adjustments.json", f"{k} publiable : textes, source, vérification",
              all(a.get(f) for f in ("title_fr", "summary_fr", "source_url", "checked_on")) and bool(a.get("sources")), True)
        check("adjustments.json", f"{k} temporaire ⇒ date de fin", a["kind"] == "permanent" or bool(a["valid_until"]), True)
        sps = [ns["stop_point"] for ns in a["not_served"]]
        check("adjustments.json", f"{k} quais non desservis uniques", len(sps) == len(set(sps)), True)
        in_force = {r["stop_area"] for r in a["route_in_force"]}
        for ns in a["not_served"]:
            sp = ns["stop_point"]
            check("adjustments.json", f"{k} {sp} identifiant de quai GTFS", sp.startswith("IDFM:"), True)
            check("adjustments.json", f"{k} {sp} sens GTFS", ns["gtfs_direction_id"] in (0, 1), True)
            check("adjustments.json", f"{k} {sp} libellés", bool(ns["label"] and ns["direction_label"]), True)
            rep = ns.get("replacement_stop_area")
            check("adjustments.json", f"{k} {sp} report sur l'itinéraire en vigueur",
                  rep is None or (rep in in_force and bool(ns.get("replacement_label"))), True)


def main() -> int:
    for fn in (eta, eta_v2, boundary, scope, traffic, traffic_v2, freshness, identity, lines_registry, realtime_v2,
               favorites_v2, data_files):
        fn()
    for f in failures:
        print("ÉCHEC", f)
    for n in notes:
        print("À COMPLÉTER AVANT PUBLICATION", n)
    print(f"{passed} cas conformes, {len(failures)} échec(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
