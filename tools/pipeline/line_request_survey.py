#!/usr/bin/env python3
"""
Relevé de la « requête ligne » du service « Prochains passages » d'IDFM (1er janvier 2027, demande de Julien : suivi
des bus et des trains, puis indicateur de ponctualité ; suite de `docs/releve-suivi-de-course.md`, voie 2).

    python3 tools/pipeline/line_request_survey.py coverage --proxy URL [--out coverage.json] [--md coverage.md]
    python3 tools/pipeline/line_request_survey.py track --proxy URL --lines RER_B,T9 --minutes 30 \\
        [--out track.json] [--md track.md]

`GET /requete-ligne?LineRef=STIF:Line::<code C>:` rend, en SIRI Lite, les courses d'une ligne (EstimatedTimetable) :
chacune avec son identifiant (`DatedVehicleJourneyRef`), son terminus et ses arrêts à venir (`EstimatedCalls`),
heure prévue et heure annoncée. Lu à travers le proxy (R-84), comme le ferait l'application.

- `coverage` : une lecture de chaque ligne en service de `data/lines.json`, espacée de `SPACING_S` : statut, taille,
  durée, courses, arrêts par course, part des arrêts annoncés autrement que prévu, âge des enregistrements, horizon ;
- `track` : relit les lignes choisies toutes les `INTERVAL_S` secondes pendant `--minutes` et suit chaque course
  d'arrêt en arrêt. Un arrêt qui sort de la liste d'une course encore publiée est « passé » : sa dernière annonce
  sert de départ (à `INTERVAL_S` près, plus le partage du proxy). Mesures : écart entre l'annonce et ce départ, selon
  le délai (10, 5, 3, 2, 1 min avant) et selon le nombre d'arrêts qui séparaient alors la course de cet arrêt ; part
  des lectures où la course est placée sans ambiguïté entre deux arrêts (dernier arrêt passé connu, prochain arrêt en
  tête de liste).

Limites : IDFM ne publie pas l'heure réelle de départ ; une course qui disparaît entièrement n'apprend rien sur ses
derniers arrêts. Série arrêtée au premier HTTP 429 (R-83). Aucune donnée n'est écrite dans le dépôt ; bibliothèque
standard uniquement.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "reference"))
import v2_realtime as rt  # noqa: E402

SCHEMA = "airport-connect/line-request-survey@1"
INTERVAL_S = 30
SPACING_S = 1.5                 # 40 lignes par minute au plus : sous la limite du proxy (120 par minute)
TIMEOUT_S = 60
LEADS_S = [600, 300, 180, 120, 60]
LEAD_TOLERANCE_S = 20
AHEAD_BUCKETS = [1, 2, 3, 5, 10]  # arrêts qui séparaient la course de l'arrêt : 1, 2, 3, 4-5, 6-10, plus
MEASURED_AGE_S = 600            # R-159


# -- lecture -----------------------------------------------------------------------------------------------------
def read_line(proxy: str, route_id: str, opener=urllib.request.urlopen):
    """(statut HTTP, octets, secondes) ; (None, b"", secondes) sur une erreur de réseau."""
    code = route_id.split(":")[-1]
    url = f"{proxy.rstrip('/')}/requete-ligne?" + urllib.parse.urlencode({"LineRef": f"STIF:Line::{code}:"})
    req = urllib.request.Request(url, headers={"Accept": "application/json", "Accept-Encoding": "identity",
                                               "User-Agent": "AirportConnect-LineRequestSurvey/1"})
    t0 = time.monotonic()
    try:
        with opener(req, timeout=TIMEOUT_S) as resp:
            body = resp.read()
            return resp.status, body, time.monotonic() - t0
    except urllib.error.HTTPError as e:
        return e.code, e.read() if hasattr(e, "read") else b"", time.monotonic() - t0
    except (urllib.error.URLError, TimeoutError, OSError):
        return None, b"", time.monotonic() - t0


def _list(x) -> list:
    return x if isinstance(x, list) else ([x] if isinstance(x, dict) else [])


def parse(text: str, route_id: str) -> dict:
    """Courses d'une réponse : {"timestamp", "error", "journeys": [{"id", "line", "direction", "destination",
    "recorded", "calls": [{"stop", "order", "aimed", "expected", "status", "measured"}]}]}. Les courses d'une autre
    ligne sont écartées (R-151)."""
    out = {"timestamp": None, "error": None, "journeys": [], "other_lines": 0}
    try:
        root = json.loads(text)
    except (ValueError, TypeError):
        out["error"] = "JSON illisible"
        return out
    sd = (root.get("Siri") or {}).get("ServiceDelivery") or {}
    out["timestamp"] = rt.parse_time(sd.get("ResponseTimestamp"))
    deliveries = _list(sd.get("EstimatedTimetableDelivery"))
    if not deliveries:
        kinds = [k for k in sd if k.endswith("Delivery")]
        out["error"] = f"pas d'EstimatedTimetableDelivery ({', '.join(kinds) or 'aucune livraison'})"
        return out
    now = out["timestamp"]
    for d in deliveries:
        err = d.get("ErrorCondition")
        if err:
            out["error"] = json.dumps(err, ensure_ascii=False)[:300]
        for frame in _list(d.get("EstimatedJourneyVersionFrame")):
            for j in _list(frame.get("EstimatedVehicleJourney")):
                line = rt.route_id_of_line_ref(rt._value(j.get("LineRef")))
                if line != route_id:
                    out["other_lines"] += 1
                    continue
                recorded = rt.parse_time(j.get("RecordedAtTime"))
                calls = []
                for c in _list((j.get("EstimatedCalls") or {}).get("EstimatedCall")):
                    aimed = rt.parse_time(c.get("AimedDepartureTime")) or rt.parse_time(c.get("AimedArrivalTime"))
                    expected = rt.parse_time(c.get("ExpectedDepartureTime")) or rt.parse_time(c.get("ExpectedArrivalTime"))
                    status = c.get("DepartureStatus") or c.get("ArrivalStatus")
                    measured = bool(expected is not None and status not in ("noReport", "cancelled") and (
                        aimed is None or expected != aimed or (recorded is not None and now is not None
                                                              and now - recorded <= MEASURED_AGE_S)))
                    calls.append({"stop": rt._value(c.get("StopPointRef")), "order": c.get("Order"), "aimed": aimed,
                                  "expected": expected, "status": status, "measured": measured})
                out["journeys"].append({
                    "id": rt._value(j.get("DatedVehicleJourneyRef")) or j.get("DatedVehicleJourneyRef"),
                    "line": line, "direction": rt._value(j.get("DirectionRef")),
                    "destination": rt._first_value(j.get("DestinationName")), "recorded": recorded, "calls": calls})
    return out


# -- couverture --------------------------------------------------------------------------------------------------
def lines_in_service() -> list:
    data = json.loads((ROOT / "data/lines.json").read_text(encoding="utf-8"))
    return [(l["id"], l["idfm_route_id"]) for l in data["lines"] if l.get("state") == "active" and l.get("idfm_route_id")]


def median(xs):
    return statistics.median(xs) if xs else None


def describe(status, body: bytes, seconds: float, route_id: str) -> dict:
    row = {"status": status, "bytes": len(body), "seconds": round(seconds, 2)}
    if status != 200:
        row["error"] = body[:200].decode("utf-8", "replace") if body else None
        return row
    p = parse(body.decode("utf-8", "replace"), route_id)
    js = p["journeys"]
    calls = [c for j in js for c in j["calls"]]
    now = p["timestamp"]
    row.update({
        "error": p["error"], "other_lines": p["other_lines"], "journeys": len(js),
        "journeys_with_id": sum(1 for j in js if j["id"]),
        "calls_per_journey": [min((len(j["calls"]) for j in js), default=0), median([len(j["calls"]) for j in js]),
                              max((len(j["calls"]) for j in js), default=0)],
        "calls": len(calls),
        "calls_expected": sum(1 for c in calls if c["expected"] is not None),
        "calls_differ": sum(1 for c in calls if c["expected"] is not None and c["aimed"] is not None and c["expected"] != c["aimed"]),
        "calls_measured": sum(1 for c in calls if c["measured"]),
        "calls_cancelled": sum(1 for c in calls if c["status"] == "cancelled"),
        "stop_refs": sorted({(c["stop"] or "?").split(":")[2] if (c["stop"] or "").count(":") >= 3 else "?" for c in calls}),
        "recorded_age_median_s": median([now - j["recorded"] for j in js if j["recorded"] and now]),
        "horizon_min": round((max((c["expected"] or c["aimed"] or 0 for c in calls), default=now or 0) - (now or 0)) / 60)
        if now and calls else None,
        "directions": sorted({j["direction"] or "?" for j in js}),
    })
    return row


def coverage(proxy: str, opener=urllib.request.urlopen, sleep=time.sleep) -> dict:
    rows = {}
    for i, (code, route_id) in enumerate(lines_in_service()):
        if i:
            sleep(SPACING_S)
        status, body, seconds = read_line(proxy, route_id, opener)
        rows[code] = {"route_id": route_id, **describe(status, body, seconds, route_id)}
        if status == 429:
            rows[code]["stopped"] = "429 : série arrêtée (R-83)"
            break
    return {"schema": SCHEMA, "kind": "coverage", "at": int(time.time()), "lines": rows}


def coverage_md(rep: dict) -> str:
    rows = rep["lines"]
    ok = [r for r in rows.values() if r["status"] == 200 and r.get("journeys")]
    out = [f"# Requête ligne : couverture ({time.strftime('%Y-%m-%d %H:%M', time.gmtime(rep['at']))} UTC)", "",
           f"{len(rows)} lignes lues ; {len(ok)} avec des courses. Taille totale : "
           f"{sum(r['bytes'] for r in rows.values()) / 1e6:.1f} Mo.", "",
           "| Ligne | HTTP | Taille | Durée | Courses | Arrêts par course (min, méd., max) | Arrêts annoncés ≠ prévus | "
           "Mesurés (R-159) | Supprimés | Âge méd. enregistrement | Horizon | Références | Erreur |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for code, r in rows.items():
        if r["status"] != 200:
            out.append(f"| {code} | {r['status']} | {r['bytes'] / 1000:.0f} ko | {r['seconds']} s | — | — | — | — | — | — | — | — | "
                       f"{(r.get('error') or '').replace('|', '/')[:80]} |")
            continue
        calls = r.get("calls") or 0
        pct = (lambda n: f"{100 * n / calls:.0f} %" if calls else "—")
        cpj = r.get("calls_per_journey") or [0, None, 0]
        age = r.get("recorded_age_median_s")
        out.append(f"| {code} | 200 | {r['bytes'] / 1000:.0f} ko | {r['seconds']} s | {r.get('journeys', 0)} | "
                   f"{cpj[0]}, {cpj[1] if cpj[1] is not None else '—'}, {cpj[2]} | {pct(r.get('calls_differ', 0))} | "
                   f"{pct(r.get('calls_measured', 0))} | {r.get('calls_cancelled', 0)} | "
                   f"{'—' if age is None else f'{age:.0f} s'} | {r.get('horizon_min') if r.get('horizon_min') is not None else '—'} min | "
                   f"{', '.join(r.get('stop_refs') or [])} | {(r.get('error') or '').replace('|', '/')[:80]} |")
    return "\n".join(out) + "\n"


# -- suivi -------------------------------------------------------------------------------------------------------
def bucket_ahead(n: int) -> str:
    for b in AHEAD_BUCKETS:
        if n <= b:
            return str(b)
    return f">{AHEAD_BUCKETS[-1]}"


class Tracker:
    """Suit les courses d'une ligne d'une lecture à l'autre."""

    def __init__(self):
        self.seen = {}          # course → {"stops": {stop: [[lecture, annoncée, mesurée, rang]]}, "last": liste}
        self.passed = []        # [course, arrêt, départ retenu, annonces]
        self.reads = 0
        self.placed = 0         # lectures de course où le dernier arrêt passé est connu
        self.journey_reads = 0

    def feed(self, parsed: dict, now: int):
        self.reads += 1
        live = set()
        for j in parsed["journeys"]:
            if not j["id"]:
                continue
            live.add(j["id"])
            calls = [c for c in j["calls"] if c["stop"] and c["expected"] is not None and c["status"] != "cancelled"]
            st = self.seen.setdefault(j["id"], {"stops": {}, "last": [], "passed_any": False})
            current = [c["stop"] for c in calls]
            # Arrêts sortis de la liste d'une course toujours publiée : passés.
            for stop in st["last"]:
                if stop not in current and stop in st["stops"]:
                    hist = st["stops"].pop(stop)
                    self.passed.append([j["id"], stop, hist[-1][1], hist])
                    st["passed_any"] = True
            self.journey_reads += 1
            if st["passed_any"]:
                self.placed += 1
            for rank, c in enumerate(calls):
                st["stops"].setdefault(c["stop"], []).append([now, c["expected"], c["measured"], rank])
            st["last"] = current
        for gone in [k for k in self.seen if k not in live]:
            self.seen.pop(gone)     # course disparue : ses derniers arrêts ne sont pas comptés

    def stats(self) -> dict:
        by_lead = {str(l): [] for l in LEADS_S}
        by_ahead = {}
        for _, _, departure, hist in self.passed:
            for lead in LEADS_S:
                cands = [h for h in hist if h[2] and abs((departure - h[0]) - lead) <= LEAD_TOLERANCE_S]
                if cands:
                    h = min(cands, key=lambda h: abs((departure - h[0]) - lead))
                    by_lead[str(lead)].append(departure - h[1])
            for h in hist:
                if h[2] and h[0] < departure - 45:
                    by_ahead.setdefault(bucket_ahead(h[3] + 1), []).append(departure - h[1])

        def summ(xs):
            if not xs:
                return None
            a = sorted(abs(x) for x in xs)
            return {"n": len(xs), "median_abs_s": a[len(a) // 2], "p90_abs_s": a[min(len(a) - 1, int(0.9 * len(a)))],
                    "within_60s": round(sum(1 for x in a if x <= 60) / len(a), 3)}

        return {"reads": self.reads, "passed_stops": len(self.passed),
                "placed_share": round(self.placed / self.journey_reads, 3) if self.journey_reads else None,
                "by_lead": {k: summ(v) for k, v in by_lead.items()},
                "by_stops_ahead": {k: summ(v) for k, v in sorted(by_ahead.items(), key=lambda kv: (len(kv[0]), kv[0]))}}


def track(proxy: str, codes: list, minutes: float, opener=urllib.request.urlopen, clock=time.time, sleep=time.sleep) -> dict:
    wanted = dict(lines_in_service())
    lines = [(c, wanted[c]) for c in codes if c in wanted]
    trackers = {c: Tracker() for c, _ in lines}
    sizes = {c: [] for c, _ in lines}
    start = clock()
    requests = errors = 0
    limited = False
    while not limited and clock() - start < minutes * 60:
        cycle = clock()
        for i, (code, route_id) in enumerate(lines):
            if i:
                sleep(SPACING_S)
            status, body, _ = read_line(proxy, route_id, opener)
            requests += 1
            if status == 429:
                limited = True
                break
            if status != 200:
                errors += 1
                continue
            sizes[code].append(len(body))
            p = parse(body.decode("utf-8", "replace"), route_id)
            trackers[code].feed(p, p["timestamp"] or int(clock()))
        rest = INTERVAL_S - (clock() - cycle)
        if rest > 0 and not limited:
            sleep(rest)
    return {"schema": SCHEMA, "kind": "track", "started_at": int(start), "ended_at": int(clock()), "requests": requests,
            "errors": errors, "rate_limited": limited,
            "lines": {c: {"median_bytes": median(sizes[c]), **trackers[c].stats()} for c, _ in lines}}


def track_md(rep: dict) -> str:
    out = [f"# Requête ligne : suivi des courses ({time.strftime('%Y-%m-%d %H:%M', time.gmtime(rep['started_at']))} UTC, "
           f"{(rep['ended_at'] - rep['started_at']) / 60:.0f} min)", "",
           f"Requêtes : {rep['requests']}, échecs : {rep['errors']}{', arrêtée par un 429' if rep['rate_limited'] else ''}. "
           "« Départ » : dernière annonce avant que l'arrêt sorte de la liste de la course, à 30 s près plus le partage du proxy.",
           "", "## Écart entre l'annonce et le départ, selon le délai (médiane ; 9 sur 10 ; part à 60 s près ; nombre)", "",
           "| Ligne | Taille méd. | Arrêts passés | Course placée | " + " | ".join(f"{l // 60} min avant" for l in LEADS_S) + " |",
           "|---|---|---|---|" + "---|" * len(LEADS_S)]

    def cell(s):
        return "—" if not s else f"{s['median_abs_s']} s ; {s['p90_abs_s']} s ; {100 * s['within_60s']:.0f} % ({s['n']})"

    for code, r in rep["lines"].items():
        size = r.get("median_bytes")
        out.append(f"| {code} | {'—' if size is None else f'{size / 1000:.0f} ko'} | {r['passed_stops']} | "
                   f"{'—' if r['placed_share'] is None else f'{100 * r['placed_share']:.0f} %'} | "
                   + " | ".join(cell(r["by_lead"].get(str(l))) for l in LEADS_S) + " |")
    out += ["", "## Écart selon le nombre d'arrêts qui séparaient la course de l'arrêt", ""]
    keys = [str(b) for b in AHEAD_BUCKETS] + [f">{AHEAD_BUCKETS[-1]}"]
    labels = ["1", "2", "3", "4-5", "6-10", "plus de 10"]
    out += ["| Ligne | " + " | ".join(f"{l} arrêt(s)" for l in labels) + " |", "|---|" + "---|" * len(keys)]
    for code, r in rep["lines"].items():
        out.append(f"| {code} | " + " | ".join(cell(r["by_stops_ahead"].get(k)) for k in keys) + " |")
    return "\n".join(out) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("coverage", "track"):
        p = sub.add_parser(name)
        p.add_argument("--proxy", required=True)
        p.add_argument("--out")
        p.add_argument("--md")
        if name == "track":
            p.add_argument("--lines", required=True, help="codes de data/lines.json, séparés par des virgules")
            p.add_argument("--minutes", type=float, default=30)
    a = ap.parse_args()
    if a.cmd == "coverage":
        rep = coverage(a.proxy)
        md = coverage_md(rep)
    else:
        rep = track(a.proxy, [c.strip() for c in a.lines.split(",") if c.strip()], a.minutes)
        md = track_md(rep)
    if a.out:
        Path(a.out).write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    if a.md:
        Path(a.md).write_text(md, encoding="utf-8")
    print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
