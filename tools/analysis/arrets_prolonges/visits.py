"""Lecture compacte des captures SIRI et estimation, course par course, du départ réel à chaque quai.

Une visite = (course, quai) : suite des lectures (rts, exp, aim, rec, st, vas, order), triée par heure de réponse.
Le départ réel d'un quai q n'est pas publié par IDFM ; on l'estime depuis le quai suivant de la course (q+1, rang
Order + 1, ou rang GTFS pour les exploitants sans Order) : dernière heure annoncée « fraîche » à q+1 (annonce
mesurée, encore dans le futur à la réponse) moins le temps de parcours médian q → q+1 de la ligne.
"""
import collections
import gzip
import json
import statistics
from datetime import datetime

NO_REPORT = {"noReport", "cancelled"}


def ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() if s else None


class R:
    __slots__ = ("rts", "exp", "aim", "rec", "st", "vas", "order", "dest")

    def __init__(self, *a):
        self.rts, self.exp, self.aim, self.rec, self.st, self.vas, self.order, self.dest = a

    def measured(self):
        """R-159 : heure annoncée, état ni noReport ni cancelled, et écart à l'heure prévue, ou pas d'heure prévue,
        ou enregistrement de 10 min au plus avant la réponse."""
        if self.exp is None or self.st in NO_REPORT:
            return False
        return self.aim is None or self.exp != self.aim or (self.rec is not None and self.rts - self.rec <= 600)


def load(paths, lines=None):
    """{(course, quai): [R…]} et {quai: [rts…]} des réponses lisibles. lines : codes C gardés (« C01351 »)."""
    seq = collections.defaultdict(list)
    polls = collections.defaultdict(list)
    line_of = {}
    for path in paths:
        for raw in gzip.open(path, "rt"):
            r = json.loads(raw)
            if r.get("http") != 200 or "visits" not in r or r.get("error"):
                continue
            rts = ts(r.get("response_ts"))
            if rts is None:
                continue
            polls[r["sp"]].append(rts)
            for v in r["visits"]:
                j = v["MonitoredVehicleJourney"]
                code = j["LineRef"]["value"].split("::")[-1].rstrip(":")
                if lines and code not in lines:
                    continue
                c = j["MonitoredCall"]
                if not c.get("ExpectedDepartureTime") and not c.get("AimedDepartureTime"):
                    continue                     # arrivée seule (terminus du véhicule) : pas un départ
                jid = j["FramedVehicleJourneyRef"]["DatedVehicleJourneyRef"]
                line_of[jid] = code
                seq[(jid, r["sp"])].append(R(rts, ts(c.get("ExpectedDepartureTime")), ts(c.get("AimedDepartureTime")),
                                             ts(v.get("RecordedAtTime")), c.get("DepartureStatus"),
                                             c.get("VehicleAtStop"), c.get("Order"),
                                             (j.get("DestinationRef") or {}).get("value")))
    for s in seq.values():
        s.sort(key=lambda x: x.rts)
    for p in polls.values():
        p.sort()
    return seq, polls, line_of


def current_rule_removal(s):
    """Instant où la règle actuelle retire la visite (R-55, D-16 révisée) :
    - mesurée et heure annoncée passée à l'heure de la réponse : partie selon IDFM, retirée à cette réponse ;
    - sinon 59 s après l'heure affichée (annoncée si mesurée, prévue sinon)."""
    shown = None
    for x in s:
        if x.st == "cancelled":
            return None
        if x.measured():
            if x.exp < x.rts:
                return x.rts
            shown = x.exp
        else:
            shown = x.aim if x.aim is not None else x.exp
        if shown is not None and x.rts > shown + 59:
            return shown + 59
    return shown + 59 if shown is not None else None


def fresh_last(s):
    """Dernière lecture mesurée dont l'heure annoncée est encore dans le futur (ou à 0 s) : (lecture, heure)."""
    best = None
    for x in s:
        if x.measured() and x.exp >= x.rts:
            best = x
    return best


def freeze(s):
    """Première lecture où la visite est figée (mesurée, heure annoncée passée à la réponse)."""
    for x in s:
        if x.measured() and x.exp < x.rts:
            return x
    return None


def journeys(seq, rank=None):
    """{course: {rang: (quai, lectures)}} ; rang = Order d'IDFM, sinon rank[(course, quai)] (ordre GTFS)."""
    by_j = collections.defaultdict(dict)
    for (j, sp), s in seq.items():
        k = s[0].order if s[0].order is not None else (rank or {}).get((j, sp))
        if k is not None:
            by_j[j][k] = (sp, s)
    return by_j


def pairs(by_j):
    """Couples (course, q, q+1) de rangs consécutifs, avec q+1 frais près de son départ."""
    for j, quais in by_j.items():
        for k in sorted(quais):
            if k + 1 in quais:
                yield j, k, quais[k], quais[k + 1]


def run_times(by_j):
    """Temps de parcours médian par couple de quais (q, q+1), sur les courses suivies fraîches aux deux quais
    jusqu'à 60 s de leur départ : {(sp, sp2): (médiane, écart interquartile, n)}."""
    acc = collections.defaultdict(list)
    for j, k, (sp, s), (sp2, s2) in pairs(by_j):
        f1, f2 = fresh_last(s), fresh_last(s2)
        if not f1 or not f2 or f1.exp - f1.rts > 60 or f2.exp - f2.rts > 60:
            continue
        acc[(sp, sp2)].append(f2.exp - f1.exp)
    out = {}
    for key, v in acc.items():
        if len(v) >= 5:
            q = statistics.quantiles(v, n=4)
            out[key] = (statistics.median(v), q[2] - q[0], len(v))
    return out


def departure_estimate(s2, run):
    """Départ réel estimé du quai q : dernière heure annoncée fraîche à q+1 (lue à 60 s au plus de son départ),
    moins le temps de parcours médian. None si q+1 n'est pas suivi frais près de son départ."""
    f2 = fresh_last(s2)
    if not f2 or f2.exp - f2.rts > 60:
        return None
    return f2.exp - run
