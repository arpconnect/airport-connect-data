"""
Diagnostic : jeux de données d'un exploitant sur data.gouv.fr (point d'accès national transport.data.gouv.fr), pour
croiser ses horaires avec le GTFS d'IDFM (8 décembre 2026 : navettes Aérobus de Beauvais, A01 et A04).

    python3 tools/pipeline/inspect_opendata.py --dataset navettes-aeroport-paris-beauvais-aerobus
        ressources du jeu, de la plus récente à la plus ancienne (titre, format, date, validité, adresse)
    python3 tools/pipeline/inspect_opendata.py --resource URL [--resource URL] --peek
        téléchargement et aperçu de la structure (fichiers d'une archive, éléments NeTEx les plus fréquents)

Adresses admises : data.gouv.fr et ses sous-domaines, en https. Bibliothèque standard uniquement.
"""

from __future__ import annotations

import argparse
import collections
import io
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


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--dataset")
    ap.add_argument("--resource", action="append", default=[])
    ap.add_argument("--peek", action="store_true")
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
    return 0


if __name__ == "__main__":
    sys.exit(main())
