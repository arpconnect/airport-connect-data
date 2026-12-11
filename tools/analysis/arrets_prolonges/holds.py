"""Arrêts prolongés lus au quai même, sans estimation : pendant qu'un véhicule attend à l'arrêt, son exploitant
continue de l'enregistrer (RecordedAtTime avance, environ toutes les minutes) avec une heure annoncée égale à
l'instant de l'enregistrement (déjà passée à la réponse suivante), VehicleAtStop vrai ; une fois parti, la visite
est figée (plus aucun enregistrement). On rejoue l'affichage de chaque visite, pas de 15 s :

- « présent » jusqu'au dernier enregistrement de la série à quai (ou jusqu'à l'heure annoncée figée sans série) ;
- caché à tort : visite non affichée alors que le véhicule est encore présent ;
- fantôme : visite affichée plus de 60 s après le dernier enregistrement à quai (ou après l'heure figée).

python3 holds.py CODE_C TRANCHE.jsonl.gz…
"""
import collections
import statistics
import sys

from visits import load

STEP = 15
AT_STOP_SLACK = 60     # un enregistrement est « à quai » si son heure annoncée le précède de 60 s au plus


def records(s):
    """Enregistrements distincts des lectures mesurées : [(rec, exp, vas)] dans l'ordre."""
    out = []
    for x in s:
        if x.measured() and x.rec is not None and (not out or x.rec != out[-1][0]):
            out.append((x.rec, x.exp, x.vas))
    return out


def at_stop_series(recs):
    """Enregistrements « à quai » : heure annoncée atteinte à l'enregistrement (exp ≤ rec + 1 s), à 60 s au plus."""
    return [r for r in recs if r[1] is not None and r[1] <= r[0] + 1 and r[0] - r[1] <= AT_STOP_SLACK]


def latest(s, t):
    best = None
    for x in s:
        if x.rts <= t:
            best = x
        else:
            break
    return best


def shown(s, t, rule, seen):
    x = latest(s, t)
    if x is None or x.st == "cancelled":
        return False
    if t > s[-1].rts + 45:
        return x.aim is not None and t <= x.aim + 59
    if not x.measured():
        return x.aim is not None and t <= x.aim + 59
    if x.exp >= x.rts:
        return t <= x.exp + 59
    # heure annoncée passée à la réponse
    if rule == "actuelle":
        return False
    kind, T = rule
    age = x.rts - x.rec if x.rec is not None else 1e9
    at_stop = x.rec is not None and x.exp <= x.rec + 1 and x.rec - x.exp <= AT_STOP_SLACK
    if kind == "C":          # tant qu'IDFM enregistre le véhicule (T s au plus avant la réponse)
        return at_stop and age <= T
    if kind == "D":          # à partir du 2e enregistrement à quai vu par l'application, tant qu'il reste récent
        if at_stop:
            seen.add(x.rec)
        return at_stop and len(seen) >= 2 and age <= T
    raise ValueError(rule)


RULES = ["actuelle", ("C", 90), ("C", 120), ("C", 150), ("D", 120), ("D", 150), ("D", 180)]


def main(code, paths):
    stats = {str(r): collections.Counter() for r in RULES}
    hold_durations = []
    gaps = []
    nvis = 0
    for path in paths:
        seq, polls, line_of = load([path], lines={code})
        for (j, sp), s in seq.items():
            if any(x.st == "cancelled" for x in s):
                continue
            recs = records(s)
            series = at_stop_series(recs)
            frozen = next((x.exp for x in s if x.measured() and x.exp < x.rts), None)
            if not series and frozen is None:
                continue                     # jamais arrivée à son heure dans la capture (grille, fin de tranche)
            nvis += 1
            if series:
                present_until = series[-1][0]
                hold_durations.append(series[-1][0] - series[0][0])
                gaps += [b[0] - a[0] for a, b in zip(series, series[1:]) if b[0] - a[0] < 600]
            else:
                present_until = frozen
            for rule in RULES:
                seen = set()
                t = s[0].rts
                hid = gho = 0
                while t <= max(s[-1].rts, present_until) + 600:
                    sh = shown(s, t, rule, seen)
                    if not sh and t < present_until:
                        hid += STEP
                    if sh and t > present_until + 60:
                        gho += STEP
                    t += STEP
                st = stats[str(rule)]
                st["hid_s"] += hid
                st["gho_s"] += gho
                st["hid_vis"] += hid >= 60
                st["gho_vis"] += gho >= 60
                if series and series[-1][0] - series[0][0] >= 180:
                    st["long_holds"] += 1
                    st["long_hid_s"] += hid
    held = [h for h in hold_durations if h > 0]
    print(f"{code} : {nvis} visites arrivées à leur heure ; série à quai : {len(hold_durations)} ; "
          f"arrêt prolongé (≥ 2 enregistrements à quai) : {len(held)} "
          f"— ≥1 min {sum(h>=60 for h in held)}, ≥3 min {sum(h>=180 for h in held)}, ≥5 min {sum(h>=300 for h in held)}, "
          f"≥10 min {sum(h>=600 for h in held)}, plus long {max(held, default=0)/60:.1f} min")
    if len(gaps) >= 20:
        q = statistics.quantiles(gaps, n=100)
        print(f"   écart entre deux enregistrements à quai : médiane {statistics.median(gaps):.0f} s, p90 {q[89]:.0f} s, "
              f"p95 {q[94]:.0f} s, p99 {q[98]:.0f} s (n={len(gaps)})")
    print(f"   {'règle':12} {'visites cachées ≥1 min':>24} {'min cachées':>12} {'dont arrêts ≥3 min':>19} "
          f"{'visites fantômes ≥1 min':>24} {'min fantômes':>13}")
    for rule in RULES:
        st = stats[str(rule)]
        lh = st["long_holds"]
        print(f"   {str(rule):12} {st['hid_vis']:>14} ({st['hid_vis']/max(nvis,1):5.1%}) {st['hid_s']/60:>12.0f} "
              f"{st['long_hid_s']/60:>12.0f} ({lh} arrêts) {st['gho_vis']:>14} ({st['gho_vis']/max(nvis,1):5.1%}) "
              f"{st['gho_s']/60:>13.0f}")


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2:])
