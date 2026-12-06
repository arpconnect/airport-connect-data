"""
Surveillance des dates d'ouverture des lignes à venir (spec R-135, 6 décembre 2026).

Pour chaque page « Avant-première » de data/upcoming.json qui en déclare (clé « watch »), relit chaque jour la page de
l'exploitant et vérifie que la date annoncée y figure encore telle quelle (l'un des textes de « expect_any », après
retrait des balises et des espaces multiples, casse ignorée). Sinon, ouvre une alerte (issue « alerte-ligne » du dépôt
public, clé `upcoming_date_missing:<ligne>`) : la date a peut-être changé, la page est à revérifier et à corriger dans
data/upcoming.json, ce qui la met à jour sur les téléphones sans nouvelle version de l'application. L'alerte se referme
d'elle-même quand la date figure de nouveau sur la page. Une page injoignable n'ouvre pas d'alerte (rien n'est su) :
elle est seulement notée dans le rapport.

    python3 tools/pipeline/watch_upcoming.py [--repo owner/repo] [--dry-run] [--report rapport.json]
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import line_alerts  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
CODE = "upcoming_date_missing"
USER_AGENT = "AirportConnect/2 (+https://github.com/arpconnect/airport-connect-data)"
CLOSE_COMMENT = ("La date annoncée figure de nouveau sur la page de l'exploitant (ou la surveillance a été revue) : "
                 "alerte refermée automatiquement.")


def page_text(raw: str) -> str:
    """Texte d'une page web : sans scripts, styles ni balises, entités décodées, espaces réunis, en minuscules."""
    raw = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", raw)
    text = html.unescape(re.sub(r"(?s)<[^>]+>", " ", raw))
    return re.sub(r"\s+", " ", text.replace(" ", " ")).strip().lower()


def check(doc: dict, fetch) -> dict:
    """Rapport : pour chaque surveillance, « ok », « missing » (date absente) ou « unreachable »."""
    results = []
    for p in doc.get("pages") or []:
        for w in p.get("watch") or []:
            try:
                text = page_text(fetch(w["url"]))
            except (urllib.error.URLError, OSError, ValueError, UnicodeDecodeError) as e:
                results.append({"line": p["line"], "url": w["url"], "state": "unreachable", "error": str(e)[:200]})
                continue
            hit = next((x for x in w["expect_any"] if re.sub(r"\s+", " ", x).strip().lower() in text), None)
            results.append({"line": p["line"], "url": w["url"], "state": "ok" if hit else "missing",
                            "found": hit, "expect_any": w["expect_any"]})
    return {"watch": results}


def alerts(report: dict, doc: dict) -> list:
    """Une alerte par ligne dont une page surveillée ne montre plus la date annoncée."""
    dates = {p["line"]: (p.get("opening") or {}).get("date") for p in doc.get("pages") or []}
    out = {}
    for r in report["watch"]:
        if r["state"] != "missing":
            continue
        key = f"{CODE}:{r['line']}"
        out.setdefault(key, {
            "key": key, "line": r["line"], "code": CODE,
            "title": f"Ligne {r['line']} : date d'ouverture à revérifier",
            "body": (f"La page de l'exploitant ne montre plus la date annoncée ({dates.get(r['line'])}) : aucun des textes "
                     f"attendus ({', '.join(repr(x) for x in r['expect_any'])}) n'y figure.\n\nPage : {r['url']}\n\n"
                     "Vérifier l'annonce de l'exploitant. Si la date a changé, corriger la page « Avant-première » dans "
                     "`data/upcoming.json` (ouverture, étapes, comparatif, textes attendus de « watch ») et "
                     "`app/src/main/assets/simulation/lines.json` : les téléphones reçoivent la page corrigée avec la "
                     "base d'horaires suivante. Si seule la présentation de la page a changé, adapter « expect_any ». "
                     "L'alerte se referme d'elle-même quand la date figure de nouveau sur la page."),
        })
    return list(out.values())


def resolve(found: list, report: dict, gh) -> list:
    """Referme les alertes de cette surveillance que plus rien ne signale : la page a été lue (pas injoignable) et
    montre la date, ou la ligne n'est plus surveillée (page retirée ou « watch » revu). Une page injoignable laisse
    son alerte ouverte : rien n'est su."""
    current = {a["key"] for a in found}
    unread = {r["line"] for r in report["watch"] if r["state"] == "unreachable"}
    closed = []
    for key, number in sorted(gh.open_issues().items()):
        if key.startswith(CODE + ":") and key not in current and key.split(":", 1)[1] not in unread:
            gh.close(number, CLOSE_COMMENT)
            closed.append(key)
    return closed


def fetch_url(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "text/html"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return r.read(4_000_000).decode(r.headers.get_content_charset() or "utf-8", errors="replace")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--data", type=Path, default=ROOT / "data" / "upcoming.json")
    ap.add_argument("--repo")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--report", type=Path)
    args = ap.parse_args()
    doc = json.loads(args.data.read_text(encoding="utf-8"))
    report = check(doc, fetch_url)
    for r in report["watch"]:
        print(f"{r['line']} {r['state']} {r['url']}" + (f" ({r.get('found') or r.get('error')})" if r["state"] != "missing" else ""))
    if args.report:
        args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    found = alerts(report, doc)
    for a in found:
        print(f"alerte {a['key']} : {a['title']}")
    if args.dry_run or not args.repo:
        return 0
    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        print("GITHUB_TOKEN absent : alertes non publiées", file=sys.stderr)
        return 1
    try:
        gh = line_alerts.GitHub(args.repo, token)
        opened = line_alerts.publish(found, gh) if found else []
        closed = resolve(found, report, gh)
    except (urllib.error.URLError, OSError, ValueError) as e:
        print(f"Alertes non publiées : {e}", file=sys.stderr)
        return 1
    print(f"{len(found)} date(s) à revérifier, {len(opened)} nouvelle(s) issue(s), {len(closed)} refermée(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
