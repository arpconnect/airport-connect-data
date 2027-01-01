#!/usr/bin/env python3
"""
Relevé de fraîcheur du service « Prochains passages » d'IDFM (1er janvier 2027, demande de Julien : suivi de course
« à la précision d'horlogerie », `docs/releve-suivi-de-course.md`) : à quel rythme l'exploitant met-il vraiment à jour
ses annonces, et que gagne-t-on à relire toutes les 15 s plutôt que toutes les 30 s ?

    python3 tools/pipeline/siri_freshness.py watch --proxy URL \\
        --quai RER_B:IDFM:monomodalStopPlace:43231:IDFM:C01743 --minutes 30 [--out report.json] [--md report.md]

Chaque quai (`LIGNE:QUAI:ROUTE`, QUAI et ROUTE au format de la base, « IDFM:… ») est lu toutes les `INTERVAL_S`
secondes à travers le proxy, en alternant trois écritures acceptées de la même demande (`query`) : chacune revient
toutes les 30 s, après la fin de la réponse partagée 25 s (R-84), si bien que chaque lecture atteint PRIM (quota du
service : 1 000 000 d'appels par jour). Une réponse identique à la précédente (même heure de réponse) n'est pas
comptée. Passages retenus : ceux
de la ligne au quai, mêmes garde-fous que l'application (`siri_survey.observations`).

Mesures, par ligne, sur les seuls passages mesurés (classes R-159) annoncés dans les 20 min (`NEAR_S`), ceux qui
intéressent un suivi de course :

- **rythme de mise à jour** : écart entre deux heures d'enregistrement (`RecordedAtTime`) successives et différentes
  d'une même course au quai ; vu à `INTERVAL_S` près ;
- **rythme de changement d'annonce** : écart entre deux changements de l'heure annoncée d'une même course ;
- **âge à la lecture** : heure de la réponse moins heure d'enregistrement ;
- **part des lectures qui apportent du neuf** : lectures où l'enregistrement d'au moins une course a changé depuis la
  lecture précédente du quai ;
- **âge médian vu par l'appareil**, en ne gardant qu'une lecture sur 1, 2 ou 3 (relecture toutes les 10, 20 ou 30 s) :
  ce que l'utilisateur verrait selon le rythme de relecture, sans le partage du proxy.

Série arrêtée au premier HTTP 429 (R-83). Rien n'est écrit dans le dépôt ; bibliothèque standard uniquement.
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
sys.path.insert(0, str(ROOT / "tools" / "pipeline"))
sys.path.insert(0, str(ROOT / "tools" / "reference"))
import siri_survey as ss  # noqa: E402
import v2_realtime as rt  # noqa: E402

SCHEMA = "airport-connect/siri-freshness@1"
INTERVAL_S = 10
SPACING_S = 0.3
NEAR_S = 20 * 60               # seuls comptent les passages annoncés dans les 20 min : ceux d'un suivi de course
STRIDES = (1, 2, 3)
VARIANTS = range(3)              # une lecture sur 1, 2 ou 3 : relecture toutes les 10, 20 ou 30 s


def parse_quai(spec: str) -> dict:
    """« RER_B:IDFM:monomodalStopPlace:43231:IDFM:C01743 » → ligne, quai, route (la route est « IDFM:C… »)."""
    line, _, rest = spec.partition(":")
    sp, sep, route_code = rest.rpartition(":IDFM:")
    if not line or not sep or not route_code or rt.monitoring_ref(sp) is None:
        raise ValueError(f"quai mal écrit : {spec} (attendu LIGNE:QUAI:ROUTE, ex. RER_B:IDFM:monomodalStopPlace:43231:IDFM:C01743)")
    return {"line": line, "stop_point": sp, "route_id": "IDFM:" + route_code}


def query(sp: str, route_id: str, variant: int) -> str:
    """Paramètres de la lecture n° [variant] d'un quai. PRIM refuse tout paramètre inconnu (« Trop de paramètres
    renseignés », relevé du 1er janvier 2027) : pour ne pas recevoir la réponse partagée 25 s (R-84), dont la clé est
    le chemin et les paramètres tels qu'écrits, on alterne trois écritures acceptées de la même demande (le filtre
    `LineRef` de la ligne relevée, ou non, et l'ordre des paramètres). Lue toutes les 10 s, chaque écriture revient
    toutes les 30 s, après la fin de son partage."""
    mref = ("MonitoringRef", rt.monitoring_ref(sp))
    lref = ("LineRef", f"STIF:Line::{route_id.split(':', 1)[1]}:")
    pairs = ([mref], [mref, lref], [lref, mref])[variant % len(VARIANTS)]
    return urllib.parse.urlencode(pairs)


def read_quai(proxy: str, sp: str, route_id: str, variant: int, opener=urllib.request.urlopen):
    """(statut HTTP, texte, provenance) d'une lecture ; provenance : « PRIM » si le proxy vient de lire PRIM, sinon
    la valeur de `x-airportconnect-cache` (ou None). (None, None, None) sur une erreur de réseau."""
    req = urllib.request.Request(f"{proxy.rstrip('/')}/stop-monitoring?{query(sp, route_id, variant)}",
                                 headers={"Accept": "application/json", "User-Agent": "AirportConnect-SiriFreshness/1"})
    try:
        with opener(req, timeout=ss.TIMEOUT_S) as resp:
            origin = resp.headers.get("x-airportconnect-cache") if resp.headers is not None else None
            if origin == "PRIM" and (resp.headers.get("cf-cache-status") or "").upper() == "HIT":
                origin = "PARTAGE"
            return resp.status, resp.read().decode("utf-8", "replace"), origin
    except urllib.error.HTTPError as e:
        return e.code, "", None
    except (urllib.error.URLError, TimeoutError, OSError):
        return None, None, None


def why(text: str) -> str:
    """Raison pour laquelle une réponse 200 n'a pas été lue (diagnostic de la synthèse)."""
    try:
        smd = json.loads(text)["Siri"]["ServiceDelivery"]["StopMonitoringDelivery"][0]
    except Exception as e:  # noqa: BLE001 - diagnostic seulement
        return f"lecture : {type(e).__name__} {e}"[:200]
    if not isinstance(smd, dict):
        return f"délivrance de type {type(smd).__name__}"
    return (f"ErrorCondition={json.dumps(smd.get('ErrorCondition'), ensure_ascii=False)[:200]} ; "
            f"MonitoredStopVisit de type {type(smd.get('MonitoredStopVisit')).__name__}")


def watch(quais: list, proxy: str, minutes: float, clock=time.time, sleep=time.sleep, opener=urllib.request.urlopen) -> dict:
    """Lectures de chaque quai : liste de [heure de la réponse, {course: [enregistrement, annonce]}] (passages mesurés)."""
    start = clock()
    reads = {q["stop_point"]: [] for q in quais}
    last_ref = {q["stop_point"]: None for q in quais}
    requests = errors = repeats = 0
    origins = {}
    cycle_n = 0
    statuses, failure = {}, None
    limited = False
    while not limited and clock() - start < minutes * 60:
        cycle = clock()
        for i, q in enumerate(quais):
            if i:
                sleep(SPACING_S)
            status, text, origin = read_quai(proxy, q["stop_point"], q["route_id"], cycle_n, opener)
            requests += 1
            origins[str(origin)] = origins.get(str(origin), 0) + 1
            statuses[str(status)] = statuses.get(str(status), 0) + 1
            if status == 429:
                limited = True
                break
            parsed = ss.observations(text, q, int(clock())) if status == 200 else None
            if parsed is None:
                errors += 1
                if failure is None:
                    failure = {"status": status, "why": why(text) if status == 200 else None, "body": (text or "")[:300]}
                continue
            reference, visits = parsed
            if last_ref[q["stop_point"]] is not None and reference <= last_ref[q["stop_point"]]:
                # Réponse partagée déjà vue, ou plus ancienne que la précédente (une autre écriture encore partagée) :
                # la compter ferait reculer puis avancer les enregistrements et inventerait des mises à jour.
                repeats += 1
                continue
            last_ref[q["stop_point"]] = reference
            seen = {}
            for v in visits:
                if (v["journey"] and v["recorded"] is not None and v["expected"] is not None and v["class"] in ss.MEASURED
                        and -60 <= v["expected"] - reference <= NEAR_S):
                    seen[v["journey"]] = [v["recorded"], v["expected"]]
            reads[q["stop_point"]].append([reference, seen])
        cycle_n += 1
        rest = INTERVAL_S - (clock() - cycle)
        if rest > 0 and not limited:
            sleep(rest)
    return {"started_at": int(start), "ended_at": int(clock()), "requests": requests, "errors": errors,
            "repeats": repeats, "origins": origins, "statuses": statuses, "first_failure": failure, "rate_limited": limited, "reads": reads}


def _stats(values: list) -> dict:
    if not values:
        return {"n": 0}
    v = sorted(values)
    pick = lambda p: v[min(len(v) - 1, max(0, round(p * (len(v) - 1))))]
    return {"n": len(v), "p10": pick(0.1), "median": statistics.median(v), "p90": pick(0.9), "max": v[-1]}


def analyse(reads: list) -> dict:
    """Mesures d'un quai à partir de ses lectures, dans l'ordre."""
    updates, changes, ages = [], [], []
    last = {}                    # course → [dernier enregistrement, dernière annonce, heure de son dernier changement]
    fresh = total = 0
    for reference, seen in reads:
        total += 1
        new = False
        for journey, (recorded, expected) in seen.items():
            ages.append(reference - recorded)
            prev = last.get(journey)
            if prev is None:
                last[journey] = [recorded, expected, None]
                continue
            if recorded != prev[0]:
                new = True
                if recorded > prev[0]:
                    updates.append(recorded - prev[0])
                prev[0] = recorded
            if expected != prev[1]:
                if prev[2] is not None:
                    changes.append(reference - prev[2])
                prev[1], prev[2] = expected, reference
        fresh += new
    seen_age = {}
    for stride in STRIDES:
        kept = reads[::stride]
        vals = [ref - rec for ref, seen in kept for rec, _ in seen.values()]
        # Entre deux relectures, l'âge affiché continue de croître : médiane à la lecture, + INTERVAL_S × stride / 2.
        seen_age[str(INTERVAL_S * stride)] = round(statistics.median(vals) + INTERVAL_S * stride / 2, 1) if vals else None
    return {"reads": total, "fresh_share": round(fresh / (total - 1), 3) if total > 1 else None,
            "update_interval_s": _stats(updates), "announcement_change_s": _stats(changes), "age_at_read_s": _stats(ages),
            "mean_age_seen_s": seen_age}


def report(quais: list, run: dict) -> dict:
    return {"schema": SCHEMA, "interval_s": INTERVAL_S, "started_at": run["started_at"], "ended_at": run["ended_at"],
            "requests": run["requests"], "errors": run["errors"], "repeats": run["repeats"], "origins": run["origins"],
            "statuses": run["statuses"],
            "first_failure": run["first_failure"], "rate_limited": run["rate_limited"],
            "quais": [dict(q, **analyse(run["reads"][q["stop_point"]])) for q in quais], "reads": run["reads"]}


def _f(stats: dict) -> str:
    if not stats.get("n"):
        return "—"
    return f"{stats['median']:g} s (10 % : {stats['p10']:g} s ; 90 % : {stats['p90']:g} s ; n = {stats['n']})"


def markdown(rep: dict) -> str:
    out = [f"## Fraîcheur du service « Prochains passages » (lecture toutes les {rep['interval_s']} s)", "",
           f"{rep['requests']} requêtes, {rep['errors']} échecs" + (", arrêt sur 429" if rep["rate_limited"] else "")
           + f" ; réponses répétées (partagées) : {rep['repeats']} ; provenance : {json.dumps(rep['origins'])}"
           + f" ; statuts HTTP : {json.dumps(rep['statuses'])}." + (f" Premier échec : {json.dumps(rep['first_failure'], ensure_ascii=False)}" if rep["first_failure"] else ""), "",
           "| Ligne | Quai | Lectures | Lectures avec du neuf | Rythme de mise à jour (médiane) | Changement d'annonce | Âge à la lecture | Âge vu : 10 s / 20 s / 30 s |",
           "|---|---|---|---|---|---|---|---|"]
    for q in rep["quais"]:
        a = q["mean_age_seen_s"]
        share = "—" if q["fresh_share"] is None else f"{round(q['fresh_share'] * 100)} %"
        out.append(f"| {q['line']} | {q['stop_point']} | {q['reads']} | {share} | {_f(q['update_interval_s'])} | "
                   f"{_f(q['announcement_change_s'])} | {_f(q['age_at_read_s'])} | "
                   + " / ".join("—" if a[k] is None else f"{a[k]:g} s" for k in ("10", "20", "30")) + " |")
    return "\n".join(out) + "\n"


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0].strip())
    sub = ap.add_subparsers(dest="cmd", required=True)
    w = sub.add_parser("watch")
    w.add_argument("--proxy", required=True)
    w.add_argument("--quai", action="append", required=True)
    w.add_argument("--minutes", type=float, default=30)
    w.add_argument("--out", type=Path)
    w.add_argument("--md", type=Path)
    args = ap.parse_args()
    if not 0 < args.minutes <= 60:
        raise SystemExit("minutes : entre 1 et 60")
    quais = [parse_quai(s) for s in args.quai]
    rep = report(quais, watch(quais, args.proxy, args.minutes))
    if args.out:
        args.out.write_text(json.dumps(rep, ensure_ascii=False, indent=1), encoding="utf-8")
    md = markdown(rep)
    if args.md:
        args.md.write_text(md, encoding="utf-8")
    print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())
