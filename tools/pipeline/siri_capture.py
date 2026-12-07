"""
Capture brute du service « Prochains passages » d'IDFM (SIRI Lite), pour un diagnostic ponctuel du temps réel.

Lit une liste de quais à travers le proxy, comme l'application, toutes les `--interval` secondes pendant `--minutes`
minutes, et garde chaque réponse telle qu'IDFM l'a donnée (passages `MonitoredStopVisit` et horodatage de la réponse),
une ligne JSON par lecture, compressée. Sert à étudier ce que montre le service quand un véhicule reste à l'arrêt
au-delà de l'heure annoncée (régulation, attente prolongée) : heure annoncée, heure prévue, états, présence dans la
réponse, lecture après lecture (demande de Julien du 7 décembre 2026, 351 à Rabelais).

Une capture de plusieurs jours se fait en tranches enchaînées (`--until`, heure de Paris) : chaque tranche s'arrête
à la fin de sa durée ou à la date de fin, et le traitement `siri-capture` relance la suivante tant que la date de fin
n'est pas atteinte (demande de Julien du 7 décembre 2026 : jusqu'au mercredi 9 décembre au moins).

Garde-fous (R-83) : 0,3 s entre deux requêtes ; au premier HTTP 429, la série en cours s'arrête et la capture attend
`RATE_LIMIT_WAIT_S` avant de reprendre ; elle s'arrête après `MAX_RATE_LIMITED` refus de suite. Au plus
`MAX_PER_MINUTE` requêtes par minute (limite du proxy : 120 par minute et par adresse). Bibliothèque standard uniquement.

    python3 tools/pipeline/siri_capture.py --proxy https://…workers.dev --quais IDFM:37487,IDFM:7862 \\
        --minutes 120 --out capture.jsonl.gz
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent))
import siri_accuracy as sa  # noqa: E402

INTERVAL_S = 30
SPACING_S = 0.3
MAX_PER_MINUTE = 100
RATE_LIMIT_WAIT_S = 120          # attente forcée après un 429 (R-83)
MAX_RATE_LIMITED = 5             # 429 de suite, attentes comprises : la capture s'arrête
PARIS = ZoneInfo("Europe/Paris")


def until_arg(text: str) -> float:
    """Date de fin « AAAA-MM-JJTHH:MM », heure de Paris sauf décalage explicite, en secondes Unix."""
    try:
        moment = datetime.fromisoformat(text)
    except ValueError as e:
        raise argparse.ArgumentTypeError("date de fin « AAAA-MM-JJTHH:MM » (heure de Paris)") from e
    return (moment if moment.tzinfo else moment.replace(tzinfo=PARIS)).timestamp()


def quais_arg(text: str) -> list:
    quais = [q.strip() for q in text.split(",") if q.strip()]
    if not quais or any(not q.startswith("IDFM:") for q in quais):
        raise argparse.ArgumentTypeError("liste de quais « IDFM:… » séparés par des virgules")
    return list(dict.fromkeys(quais))


def record(poll_at: float, sp: str, status, text) -> dict:
    """Une lecture : passages et horodatage de la réponse tels qu'IDFM les donne, ou l'échec."""
    row = {"t": round(poll_at, 1), "sp": sp, "http": status}
    if status != 200 or not text:
        return row
    try:
        delivery = json.loads(text)["Siri"]["ServiceDelivery"]
        smd = (delivery.get("StopMonitoringDelivery") or [{}])[0]
        row["response_ts"] = delivery.get("ResponseTimestamp") or smd.get("ResponseTimestamp")
        row["visits"] = smd.get("MonitoredStopVisit") or []
        if smd.get("ErrorCondition"):
            row["error"] = smd["ErrorCondition"]
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        row["error"] = "réponse illisible"
    return row


def capture(quais: list, proxy: str, minutes: float, interval: float, out, clock=time.time, sleep=time.sleep,
            opener=urllib.request.urlopen, until: float | None = None) -> dict:
    """Lit les quais jusqu'à la fin de la durée (ou la date de fin, si elle vient avant) ou au premier 429 ; écrit une
    ligne JSON par lecture dans `out`."""
    if len(quais) * 60 / interval > MAX_PER_MINUTE:
        raise ValueError(f"{len(quais)} quais toutes les {interval:g} s : plus de {MAX_PER_MINUTE} requêtes par minute")
    end = clock() + minutes * 60
    if until is not None:
        end = min(end, until)
    stats = {"polls": 0, "requests": 0, "errors": 0, "rate_limited_waits": 0, "rate_limited": False}
    refused = 0
    while clock() < end and not stats["rate_limited"]:
        started = clock()
        hit = False
        for sp in quais:
            status, text = sa.read_quai(proxy, sp, opener)
            stats["requests"] += 1
            if status != 200:
                stats["errors"] += 1
            out.write(json.dumps(record(clock(), sp, status, text), ensure_ascii=False, separators=(",", ":")) + "\n")
            if status == 429:
                hit = True
                break
            sleep(SPACING_S)
        stats["polls"] += 1
        refused = refused + 1 if hit else 0
        if hit:
            if refused >= MAX_RATE_LIMITED:
                stats["rate_limited"] = True
                break
            stats["rate_limited_waits"] += 1
            sleep(RATE_LIMIT_WAIT_S)
            continue
        wait = interval - (clock() - started)
        if wait > 0 and clock() + wait < end:
            sleep(wait)
        elif clock() + max(wait, 0) >= end:
            break
    return stats


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--proxy", required=True)
    ap.add_argument("--quais", type=quais_arg, required=True)
    ap.add_argument("--minutes", type=float, default=120)
    ap.add_argument("--interval", type=float, default=INTERVAL_S)
    ap.add_argument("--until", type=until_arg, help="date de fin de toute la capture (heure de Paris)")
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args()
    with gzip.open(args.out, "wt", encoding="utf-8") as out:
        stats = capture(args.quais, args.proxy, args.minutes, args.interval, out, until=args.until)
    print(json.dumps(stats, ensure_ascii=False))
    return 1 if stats["rate_limited"] else 0


if __name__ == "__main__":
    sys.exit(main())
