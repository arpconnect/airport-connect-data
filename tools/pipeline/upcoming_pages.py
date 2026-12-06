"""
Pages « Avant-première » des lignes à venir (spec R-135, 6 décembre 2026) : validation de data/upcoming.json, partagée
par le générateur d'horaires (publication dans la clé « upcoming » de la table meta) et tools/check_fixtures.py.

Une page mal formée bloque la publication (`upcoming_invalid`) plutôt que de s'afficher de travers, comme un message
d'information (R-108). La clé « watch » (surveillance des pages de l'exploitant, tools/pipeline/watch_upcoming.py)
n'est pas publiée.
"""

from __future__ import annotations

import re
from datetime import date

SCHEMA = "airport-connect/upcoming@1"
STATES = {"done", "next", "opening"}
SECTIONS = {"first", "later"}
SHAPES = {"round", "square", "rect"}
COLOR = re.compile(r"^#[0-9A-F]{6}$")
YEAR = re.compile(r"^\d{4}$")


def _text(v) -> bool:
    return isinstance(v, dict) and all(isinstance(v.get(k), str) and v[k].strip() for k in ("fr", "en"))


def _opt_text(v) -> bool:
    return v is None or _text(v)


def _day(v) -> date | None:
    try:
        return date.fromisoformat(v) if isinstance(v, str) and len(v) == 10 else None
    except ValueError:
        return None


def page_problems(p: dict, line_states: dict) -> list[str]:
    """Défauts d'une page ; [line_states] : état de chaque ligne du référentiel (data/lines.json)."""
    out = []
    known = set(line_states)

    def need(ok, what):
        if not ok:
            out.append(what)

    need(line_states.get(p.get("line")) == "future", "ligne à venir du référentiel (« line »)")
    need(p.get("accent") is None or (isinstance(p.get("accent"), str) and bool(COLOR.match(p["accent"]))), "couleur #RRGGBB ou aucune")
    need(_text(p.get("title")) and _text(p.get("subtitle")), "titre et sous-titre en français et en anglais")
    op = p.get("opening") or {}
    exact = _day(op.get("date"))
    need(exact is not None or (isinstance(op.get("date"), str) and bool(YEAR.match(op["date"]))), "ouverture AAAA-MM-JJ ou AAAA")
    need(_text(op.get("heading")) and _opt_text(op.get("note")), "ouverture : intitulé et note")
    need(isinstance(op.get("provisional", False), bool) and (not op.get("provisional") or _text(op.get("note"))),
         "ouverture prévisionnelle : précision « note » à laquelle renvoie l'astérisque")
    ms = p.get("milestones") or []
    need(bool(ms) and all(m.get("state") in STATES and _text(m.get("what")) and _opt_text(m.get("when"))
                          and _opt_text(m.get("detail")) for m in ms),
         "étapes : état, texte, date, précision")
    openings = [m for m in ms if m.get("state") == "opening"]
    need(not openings or (exact is not None and len(openings) == 1 and ms[-1] is openings[0]),
         "étape « opening » : une seule, en dernier, pour un jour fixé")
    sts = p.get("stations") or []
    need(len(sts) >= 2, "au moins deux gares")
    for st in sts:
        need(isinstance(st.get("name"), str) and st["name"].strip() and _text(st.get("detail")), f"gare {st.get('name')!r} : nom et précision")
        need(st.get("section") in SECTIONS and isinstance(st.get("major"), bool), f"gare {st.get('name')!r} : tronçon et importance")
        need(set(st.get("lines") or []) <= known, f"gare {st.get('name')!r} : lignes connues du référentiel")
        need(all(_text(o.get("label")) and o.get("shape") in SHAPES for o in st.get("others") or []),
             f"gare {st.get('name')!r} : autres lignes (libellé, forme)")
        need(_opt_text(st.get("run_after")), f"gare {st.get('name')!r} : temps de parcours")
    need(all(_text(f.get("label")) and _text(f.get("value")) for f in p.get("facts") or []), "repères : libellé et valeur")
    need(all(f.get("section") in SECTIONS and _text(f.get("text")) for f in p.get("legend") or []), "légende du tracé")
    ch = p.get("change") or {}
    need(_opt_text(ch.get("notice")) and _text(ch.get("intro")) and _text(ch.get("footnote")), "comparatif : texte d'introduction et note")
    for side in ("today", "future"):
        s = ch.get(side) or {}
        need(_text(s.get("eyebrow")) and _text(s.get("caption")) and _text(s.get("time")) and _text(s.get("time_note")),
             f"comparatif ({side}) : textes")
        need(bool(s.get("chain")) and set(s["chain"]) <= known, f"comparatif ({side}) : lignes connues du référentiel")
        need((s.get("price") is None) == (s.get("price_note") is None) and _opt_text(s.get("price")) and _opt_text(s.get("price_note")),
             f"comparatif ({side}) : prix et sa précision, ou aucun")
    src = p.get("sources") or []
    need(bool(src) and all(_text(s.get("title")) and isinstance(s.get("url"), str) and s["url"].startswith("https://") for s in src),
         "sources https titrées")
    need(_day(p.get("checked_on")) is not None, "date de vérification")
    need(all(isinstance(w.get("url"), str) and w["url"].startswith("https://") and w.get("expect_any")
             and all(isinstance(x, str) and x for x in w["expect_any"]) for w in p.get("watch") or []),
         "surveillance : adresse https et textes attendus")
    return out


def pages_for_base(doc: dict | None, line_states: dict) -> tuple[list, list, list]:
    """Pages à publier (sans « watch »), erreurs `upcoming_invalid` (détail : ligne, défauts) et lignes passées en
    service dont la page n'est plus publiée (`upcoming_page_line_active`, avertissement : la page est à retirer)."""
    if not doc:
        return [], [], []
    errors, pages, active, seen = [], [], [], set()
    if doc.get("schema") != SCHEMA:
        return [], [{"page": None, "problems": [f"schéma {SCHEMA}"]}], []
    for p in doc.get("pages") or []:
        if line_states.get(p.get("line")) == "active":
            active.append(p["line"])
            seen.add(p["line"])
            continue
        problems = page_problems(p, line_states)
        if p.get("line") in seen:
            problems.append("une seule page par ligne")
        seen.add(p.get("line"))
        if problems:
            errors.append({"page": p.get("line"), "problems": problems})
        else:
            pages.append({k: v for k, v in p.items() if k != "watch"})
    return pages, errors, active
