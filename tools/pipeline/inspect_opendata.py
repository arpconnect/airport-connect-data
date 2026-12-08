"""
Diagnostic : jeux de données d'un exploitant sur data.gouv.fr (point d'accès national transport.data.gouv.fr), pour
croiser ses horaires avec le GTFS d'IDFM (8 décembre 2026 : navettes Aérobus de Beauvais, A01 et A04).

    python3 tools/pipeline/inspect_opendata.py --dataset navettes-aeroport-paris-beauvais-aerobus
        ressources du jeu, de la plus récente à la plus ancienne (titre, format, date, validité, adresse)
    python3 tools/pipeline/inspect_opendata.py --resource URL [--resource URL] --peek
        téléchargement et aperçu de la structure (fichiers d'une archive, éléments NeTEx les plus fréquents)
    python3 tools/pipeline/inspect_opendata.py --resource URL --days 7 [--compare-gtfs IDFM-gtfs.zip]
        départs au premier arrêt d'une offre NeTEx (profil France), jour par jour à partir d'aujourd'hui (heure de
        Paris), et écarts avec le GTFS d'IDFM pour la même ligne (code C de la ligne NeTEx)

Adresses admises : data.gouv.fr et ses sous-domaines, en https. Bibliothèque standard uniquement.
"""

from __future__ import annotations

import argparse
import collections
import io
import unicodedata
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo
import json
import sys
import urllib.parse
import urllib.request
import zipfile
import xml.etree.ElementTree as ET

API = "https://www.data.gouv.fr/api/1/datasets/{}/"
USER_AGENT = "AirportConnect/2 (+https://github.com/arpconnect/airport-connect-data)"
MAX_BYTES = 200_000_000


def allowed(url: str) -> bool:
    u = urllib.parse.urlparse(url)
    host = (u.hostname or "").lower()
    return u.scheme == "https" and (host == "data.gouv.fr" or host.endswith(".data.gouv.fr"))


def get(url: str, opener=urllib.request.urlopen) -> bytes:
    if not allowed(url):
        raise ValueError(f"adresse non admise : {url}")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with opener(req, timeout=60) as r:
        if not allowed(r.geturl()):
            raise ValueError(f"redirection non admise : {r.geturl()}")
        data = r.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("fichier trop lourd")
    return data


def resources(slug: str, opener=urllib.request.urlopen) -> list:
    doc = json.loads(get(API.format(urllib.parse.quote(slug)), opener))
    out = []
    for r in doc.get("resources") or []:
        extras = r.get("extras") or {}
        out.append({
            "title": r.get("title"), "format": r.get("format"), "url": r.get("url"),
            "last_modified": r.get("last_modified"), "type": r.get("type"),
            "validity": {k: v for k, v in extras.items() if any(w in k for w in ("start", "end", "valid", "temporal"))},
        })
    out.sort(key=lambda r: r["last_modified"] or "", reverse=True)
    return out


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def peek(name: str, data: bytes) -> list:
    """Aperçu : fichiers d'une archive et, pour un XML, éléments les plus fréquents et premiers exemples utiles."""
    lines = [f"{name} : {len(data)} octets"]
    blobs = []
    if data[:2] == b"PK":
        z = zipfile.ZipFile(io.BytesIO(data))
        for i in z.infolist():
            lines.append(f"  {i.filename} ({i.file_size} o)")
            if i.filename.lower().endswith(".xml"):
                blobs.append((i.filename, z.read(i)))
            elif i.filename.lower().endswith(".txt"):
                head = z.read(i)[:300].decode("utf-8", "replace").splitlines()[:3]
                lines += [f"    {h}" for h in head]
    else:
        blobs.append((name, data))
    for fname, blob in blobs:
        root = ET.fromstring(blob)
        counts = collections.Counter(local(e.tag) for e in root.iter())
        lines.append(f"  {fname} : racine {local(root.tag)}, éléments les plus fréquents :")
        lines.append("    " + ", ".join(f"{t}×{n}" for t, n in counts.most_common(40)))
        for wanted in ("ServiceJourney", "DayType", "DayTypeAssignment", "OperatingPeriod", "UicOperatingPeriod",
                       "ScheduledStopPoint", "Line", "ValidBetween"):
            ex = next((e for e in root.iter() if local(e.tag) == wanted), None)
            if ex is not None:
                text = ET.tostring(ex, encoding="unicode")
                lines.append(f"  exemple {wanted} : " + " ".join(text.split())[:900])
    return lines


WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
DOW_GROUPS = {"Weekdays": WEEKDAYS[:5], "Weekend": WEEKDAYS[5:], "Everyday": WEEKDAYS}


def xml_files(data: bytes) -> list:
    if data[:2] == b"PK":
        z = zipfile.ZipFile(io.BytesIO(data))
        return [ET.fromstring(z.read(i)) for i in z.infolist() if i.filename.lower().endswith(".xml")]
    return [ET.fromstring(data)]


def child(e, name):
    return next((c for c in e if local(c.tag) == name), None)


def text(e, name, default=None):
    c = child(e, name) if e is not None else None
    return c.text.strip() if c is not None and c.text else default


def netex_offer(data: bytes) -> dict:
    """Offre NeTEx (profil France) → {"line": code C, "public": numéro, "journeys": {sens: {AAAA-MM-JJ: [HH:MM…]}}}.

    Jour d'une course : DayTypeAssignment à date (Date) ou sur période (OperatingPeriodRef, bornes incluses, filtrée par
    les DaysOfWeek du DayType s'il en a) ; isAvailable="false" retire le jour. Départ : premier TimetabledPassingTime
    (DepartureDayOffset ajouté en « +1 »). Sens : nom de la course « … – origine → destination – HH:MM », sinon son
    ServiceJourneyPattern."""
    roots = xml_files(data)
    elements = collections.defaultdict(list)
    for root in roots:
        for e in root.iter():
            elements[local(e.tag)].append(e)
    line = next(iter(elements["Line"]), None)
    periods = {}
    for op in elements["OperatingPeriod"]:
        periods[op.get("id")] = (date.fromisoformat(text(op, "FromDate")[:10]), date.fromisoformat(text(op, "ToDate")[:10]))
    dows = {}
    for dt in elements["DayType"]:
        days = set()
        for pod in dt.iter():
            if local(pod.tag) == "DaysOfWeek" and pod.text:
                for w in pod.text.split():
                    days.update(DOW_GROUPS.get(w, (w,)))
        dows[dt.get("id")] = days
    plus, minus = collections.defaultdict(set), collections.defaultdict(set)
    for a in elements["DayTypeAssignment"]:
        ref = child(a, "DayTypeRef")
        if ref is None:
            continue
        dt = ref.get("ref")
        available = (a.get("isAvailable") or text(a, "isAvailable") or "true").lower() != "false"
        target = plus if available else minus
        if text(a, "Date"):
            target[dt].add(date.fromisoformat(text(a, "Date")[:10]))
        opref = child(a, "OperatingPeriodRef")
        if opref is not None and opref.get("ref") in periods:
            d, end = periods[opref.get("ref")]
            while d <= end:
                if not dows.get(dt) or WEEKDAYS[d.weekday()] in dows[dt]:
                    target[dt].add(d)
                d += timedelta(days=1)
    journeys = collections.defaultdict(lambda: collections.defaultdict(list))
    for sj in elements["ServiceJourney"]:
        name = text(sj, "Name", "")
        parts = [x.strip() for x in name.split("–")]
        direction = parts[1] if len(parts) >= 3 and "→" in parts[1] else (child(sj, "JourneyPatternRef").get("ref") if child(sj, "JourneyPatternRef") is not None else "?")
        tpts = [t for t in sj.iter() if local(t.tag) == "TimetabledPassingTime"]
        if not tpts:
            continue
        dep = text(tpts[0], "DepartureTime") or text(tpts[0], "ArrivalTime")
        offset = int(text(tpts[0], "DepartureDayOffset", "0") or 0)
        hhmm = dep[:5] + (f" +{offset}" if offset else "")
        refs = [r.get("ref") for r in sj.iter() if local(r.tag) == "DayTypeRef"]
        days = set()
        for r in refs:
            days |= plus.get(r, set())
        for r in refs:
            days -= minus.get(r, set())
        for d in days:
            journeys[direction][d.isoformat()].append(hhmm)
    for per in journeys.values():
        for d in per:
            per[d].sort()
    return {"line": text(line, "ShortName"), "public": text(line, "PublicCode"), "journeys": journeys}


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return " ".join("".join(c if c.isalnum() else " " for c in s).split())


def to_airport(label: str) -> bool:
    """Sens vers l'aéroport : la destination (après la flèche) nomme Beauvais."""
    dest = label.split("→")[-1]
    return "beauvais" in norm(dest)


def label_day(iso: str) -> str:
    d = date.fromisoformat(iso)
    return ("lun", "mar", "mer", "jeu", "ven", "sam", "dim")[d.weekday()] + d.strftime(" %d/%m")


def report(offer: dict, days: int, gtfs: Path | None) -> list:
    today = datetime.now(ZoneInfo("Europe/Paris")).date()
    wanted = [(today + timedelta(days=i)).isoformat() for i in range(days)]
    lines = [f"Ligne {offer['public']} ({offer['line']}), offre de l'exploitant :"]
    idfm = {}
    if gtfs:
        import inspect_gtfs as ig
        z = zipfile.ZipFile(gtfs)
        rid = f"IDFM:{offer['line']}"
        table = ig.departure_table(z, [rid], [d.replace("-", "") for d in wanted]).get(rid, {})
        for (a, b), per in table.items():
            idfm[to_airport(f"{a} → {b}")] = {f"{d[:4]}-{d[4:6]}-{d[6:]}": v for d, v in per.items()}
    totals = collections.Counter()
    for direction, per in sorted(offer["journeys"].items()):
        lines.append(f"  {direction}")
        ref = idfm.get(to_airport(direction)) if gtfs else None
        for d in wanted:
            op = per.get(d, [])
            lines.append(f"    {label_day(d)} : {len(op)} départs" + (f" ({op[0]} → {op[-1]}) : " + " ".join(op) if op else ""))
            if gtfs:
                if ref is None:
                    lines.append("      IDFM : sens introuvable dans le GTFS")
                    continue
                g = ref.get(d, [])
                only_op = sorted(set(op) - set(g))
                only_idfm = sorted(set(g) - set(op))
                totals["exploitant"] += len(op)
                totals["idfm"] += len(g)
                totals["communs"] += len(set(op) & set(g))
                if not only_op and not only_idfm:
                    lines.append(f"      IDFM : identique ({len(g)} départs)")
                else:
                    lines.append(f"      IDFM : {len(g)} départs ; absents d'IDFM : {' '.join(only_op) or '—'} ; "
                                 f"en trop chez IDFM : {' '.join(only_idfm) or '—'}")
    if gtfs:
        lines.append(f"  Bilan sur {days} jours : exploitant {totals['exploitant']} départs, IDFM {totals['idfm']}, "
                     f"communs {totals['communs']}")
    return lines


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dataset")
    ap.add_argument("--resource", action="append", default=[])
    ap.add_argument("--peek", action="store_true")
    ap.add_argument("--days", type=int, help="départs de l'offre NeTEx, jour par jour, à partir d'aujourd'hui")
    ap.add_argument("--compare-gtfs", type=Path, help="GTFS d'IDFM à comparer (avec --days)")
    args = ap.parse_args()
    if not (args.dataset or args.resource):
        ap.error("--dataset ou --resource")
    if args.dataset:
        for r in resources(args.dataset):
            print(f"{(r['last_modified'] or '')[:10]}  {r['format'] or '?':<8} {r['title']}")
            print(f"            {r['url']}  {json.dumps(r['validity'], ensure_ascii=False) if r['validity'] else ''}")
    for url in args.resource:
        data = get(url)
        if args.peek:
            print("\n".join(peek(url, data)))
        if args.days:
            print("\n".join(report(netex_offer(data), args.days, args.compare_gtfs)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
