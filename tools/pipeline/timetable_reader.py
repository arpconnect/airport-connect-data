"""
Lecteur de référence de la base d'horaires (schéma 5).

Il fixe, en Python exécutable, les requêtes que l'application Kotlin reproduit à l'identique
(app/src/main/java/com/airportconnect/app/data/timetable/TimetableReader.kt, vérifié par les cas de
tools/app/reader_goldens.py) : prochains passages à un ou plusieurs quais pour une ligne, avec la règle
de frontière de service R-56, la conservation des passages théoriques R-55, la règle d'absence de données
R-153, l'expiration R-173 et les aménagements de desserte R-90 à R-93 ; départs d'un lieu pour l'accueil
(R-100, décision D-13).

Toutes les heures sont calculées selon la norme GTFS : midi local moins 12 h + secondes (R-58).
"""

from __future__ import annotations

import json
import math
import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Iterable, Optional
from zoneinfo import ZoneInfo

REVEAL_MIN = 15          # R-56
NOT_STARTED_MIN = 60     # R-56
# R-56, nuit (2 janvier 2027) : départs d'après minuit écrits au jour suivant (00:15 au lieu de 24:15), avant une coupure
NIGHT_BEFORE_S = 3 * 3600      # départ avant 03:00 du jour de service...
NIGHT_BREAK_S = 90 * 60        # ... suivi d'une coupure de 90 min au moins : fin de soirée de la veille
# R-56, arrêts de service (2 janvier 2027, constat de Julien : A01 « 1 h 15 » à 03:45, premier départ du matin à 05:00)
SERVICE_BREAK_S = 2 * 3600     # une coupure de 2 h au moins sépare deux blocs, à toute heure
EARLY_BREAK_S = 60 * 60        # avant 06:00, une coupure de plus d'une heure suffit (départ isolé de la nuit)
EARLY_BEFORE_S = 6 * 3600      # heure de Paris du départ qui précède la coupure
LIMIT = 4                # R-56
RESUME_LOOKAHEAD_DAYS = 7    # R-57, D-6 : « Reprise à » cherchée jusqu'à 7 jours après la fenêtre J-1 → J+1
NEARBY_RADIUS_M = 800        # R-101, D-8 : « autour de moi », quais à 800 m au plus (environ 10 min à pied)
EARTH_RADIUS_M = 6371008.8   # rayon moyen de la Terre (UGGI)
RETAIN_S = 59            # R-55 : un passage théorique reste affiché (« 0 min ») jusqu'à 59 s après son heure
SECTORS = ("ROISSY", "ORLY", "BOURGET", "BEAUVAIS")
# Aéroports présents à l'accueil seulement, ni dans les onglets Plans et Trafic ni avec un plan ou une info trafic
# (Beauvais, D-3 révisée le 8 décembre 2026) ; même liste que « home_only_sectors » de data/lines.json et que
# Sector.homeOnly dans l'application (contrôlé par tools/check_fixtures.py).
HOME_ONLY_SECTORS = ("BEAUVAIS",)
FAMILY_RANK = {"TRAIN": 0, "METRO": 1, "TRAM_TRAIN": 2, "TRAM": 3, "SHUTTLE": 4, "BUS": 5, "NIGHT_BUS": 6}   # R-165
OFFLINE_LIMIT = 3                # R-119 : trajets proposés hors connexion
OFFLINE_HORIZON_S = 12 * 3600    # R-119 : départs pris en compte, à partir de maintenant
OFFLINE_SAME_STOP_S = 120        # R-119 : changement de véhicule au même quai, temps minimal
OFFLINE_MAX_SCANS = 6            # R-119 : recherches successives au plus (départs de plus en plus tardifs)


def _undominated(journeys: list) -> list:
    """R-119 : un trajet est écarté si un autre part au plus tôt en même temps, arrive au plus tard en même temps
    et ne demande pas plus de correspondances (et l'un des trois strictement mieux). L'ordre est conservé."""
    def dominates(k, j):
        return (k["departure"] >= j["departure"] and k["arrival"] <= j["arrival"] and k["transfers"] <= j["transfers"]
                and (k["departure"], k["arrival"], k["transfers"]) != (j["departure"], j["arrival"], j["transfers"]))
    return [j for j in journeys if not any(dominates(k, j) for k in journeys if k is not j)]


def natural_key(name: str) -> tuple:
    """Ordre naturel d'un numéro de ligne (R-165) : suites de chiffres comparées par valeur, le reste en minuscules,
    un nombre avant un texte à rang égal (« 133 » < « 1601 » < « A01 PPM » ; « N22 » < « N131 »)."""
    return tuple((0, int(t), "") if t.isdigit() else (1, 0, t.lower()) for t in re.findall(r"\d+|\D+", name))


def _best_place(place_of: dict, stop_points) -> Optional[str]:
    """Lieu le plus précis (sous-lieu d'abord), puis premier dans l'ordre du sélecteur, parmi ceux des quais."""
    found = [place_of[sp] for sp in stop_points if sp in place_of]
    return min(found, key=lambda x: (-x[1], x[2]))[0] if found else None


def service_blocks(events: list) -> list:
    """Blocs de service (R-56) : passages d'une même date de service, ordonnés par premier départ. Nuit (correction du
    2 janvier 2027, constat de Julien : RER B « 3 h 48 » à 01:06 au lieu de « Reprise à 04:55 ») : le GTFS d'IDFM écrit
    certains départs d'après minuit au jour de service suivant (00:15 au lieu de 24:15 la veille : RER B et C, T9, T11,
    183, 9112, EX 100) ; les départs d'un jour de service avant [NIGHT_BEFORE_S] qui précèdent sa première coupure d'au
    moins [NIGHT_BREAK_S] sont la fin de soirée de la veille et rejoignent son bloc. Arrêts de service (correction du
    2 janvier 2027, constat de Julien : A01 « 1 h 15 » à 03:45, un départ isolé à 03:00 ouvrant le bloc du jour avant
    la prise de service de 05:00 ; Noctilien « 17 h » en journée) : un bloc est coupé à toute coupure d'au moins
    [SERVICE_BREAK_S], et à une coupure de plus de [EARLY_BREAK_S] après un départ d'avant 06:00 (heure de Paris). Un
    trou plus court en journée ne coupe rien : la carte garde son attente (R-107)."""
    by_date = {}
    for e in events:
        by_date.setdefault(e.service_date, []).append(e)
    blocks = {}
    for d, evs in by_date.items():
        evs = sorted(evs, key=lambda e: (e.epoch, e.stop_point, e.headsign, e.pattern_id, e.seq))
        cut = 0
        for i in range(len(evs) - 1):
            if evs[i].departure_s >= NIGHT_BEFORE_S:
                break
            if evs[i + 1].epoch - evs[i].epoch >= NIGHT_BREAK_S:
                cut = i + 1
                break
        if cut:
            blocks.setdefault(d - timedelta(days=1), []).extend(evs[:cut])
        blocks.setdefault(d, []).extend(evs[cut:])
    out = []
    for b in blocks.values():
        b = sorted(b, key=lambda e: (e.epoch, e.stop_point, e.headsign, e.pattern_id, e.seq))
        start = 0
        for i in range(len(b) - 1):
            gap = b[i + 1].epoch - b[i].epoch
            if gap >= SERVICE_BREAK_S or (gap > EARLY_BREAK_S and b[i].departure_s % 86400 < EARLY_BEFORE_S):
                out.append(b[start:i + 1])
                start = i + 1
        if b[start:]:
            out.append(b[start:])
    return sorted(out, key=lambda b: b[0].epoch)


def kept(epoch: float, now_s: float) -> bool:
    """R-55 : s, secondes avant le départ tronquées vers zéro ; un passage théorique est retiré si s < -59."""
    return int(epoch - now_s) >= -RETAIN_S


@dataclass(frozen=True)
class Passage:
    epoch: float                 # secondes Unix
    service_date: date
    departure_s: int             # secondes GTFS dans le jour de service (clé de rattachement temps réel, R-152)
    headsign: str                # trip_headsign GTFS : nom de mission pour les RER (« ELFE »), destination pour les bus
    stop_point: str              # stop_id GTFS
    pattern_id: int
    seq: int
    destination: str             # nom GTFS du dernier quai de la mission : la destination affichée (R-30)


@dataclass(frozen=True)
class Replacement:
    stop_point: str              # quai non desservi (stop_id GTFS)
    direction_label: str
    stop_area: Optional[str]     # zone de report (parent_station GTFS)
    label: Optional[str]         # nom affiché du report (celui du plan de ligne)
    distance_m: Optional[int]    # à vol d'oiseau, arrondie à 10 m


@dataclass(frozen=True)
class Adjustment:
    id: str
    kind: str                    # "temporary" | "permanent"
    title_fr: str
    summary_fr: str
    valid_from: Optional[date]
    valid_until: Optional[date]
    source_url: str
    checked_on: date
    gtfs_lagging_trips: int
    not_served: tuple            # tuple[Replacement]
    incomplete_stop_points: frozenset    # quais aux horaires théoriques possiblement incomplets (R-92)


@dataclass
class StopBoard:
    status: str                  # "ok" | "base_expired" | "no_service_soon" | "no_data" | "not_served"
    passages: list = field(default_factory=list)
    boundary: Optional[str] = None           # None | "service_not_started" | "service_ended"
    next_service_start: Optional[float] = None   # « Reprise à HH:MM » (R-57, D-6) : premier départ du service suivant
    incomplete: bool = False                 # R-92 : horaires théoriques incomplets (itinéraire modifié)
    adjustment_id: Optional[str] = None      # aménagement à l'origine de "not_served" ou de incomplete
    replacements: list = field(default_factory=list)   # list[Replacement] si status == "not_served"
    # Pour la fusion avec le temps réel (R-152) : tous les passages théoriques candidats des jours consultés, et les
    # clés (quai, heure, girouette) de ceux du bloc de service retenu, que la base afficherait (R-56).
    candidates: list = field(default_factory=list, repr=False, compare=False)
    eligible: frozenset = field(default_factory=frozenset, repr=False, compare=False)


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Distance à vol d'oiseau en mètres (haversine, sphère de rayon EARTH_RADIUS_M) ; même calcul dans l'application."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    sp, sl = math.sin(dp / 2), math.sin(dl / 2)
    a = sp * sp + math.cos(p1) * math.cos(p2) * sl * sl
    return 2 * EARTH_RADIUS_M * math.asin(math.sqrt(a))


def is_val(app_type: str, category: str) -> bool:
    """VAL des aéroports (CDGVAL, Orlyval) : navette (`SHUTTLE`) ferroviaire (`RAIL`), en tête de son aéroport (R-165)."""
    return app_type == "SHUTTLE" and category == "RAIL"


def next_departure(board: "StopBoard") -> float:
    """Prochain départ d'une carte (R-104) : son premier passage affiché, sinon l'heure de reprise du service (R-57) ;
    l'infini sans reprise connue."""
    if board.passages:
        return board.passages[0].epoch
    return board.next_service_start if board.next_service_start is not None else math.inf


@dataclass
class DepartureGroup:
    """Une carte de l'accueil : une ligne et un sens (lieu aéroportuaire) ou un aéroport desservi (lieu ville)."""
    line: str                    # code de la ligne (RER_B…)
    key: str                     # "direction:0", "direction:1", "direction:none" ; "sector:ROISSY"… pour un lieu ville
    sector: Optional[str]        # aéroport desservi (lieu ville), None pour un lieu aéroportuaire
    stop_area: Optional[str]     # point de montée (lieu ville, parent_station GTFS), None sinon
    title: str                   # destination du premier passage affiché, sinon la plus fréquente des missions retenues
    board: StopBoard
    distance_m: Optional[int] = None    # « autour de moi » (R-101) : distance du quai de montée le plus proche, en mètres


class Timetable:
    def __init__(self, path: str) -> None:
        self.con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        meta = dict(self.con.execute("SELECT key, value FROM meta"))
        self.tz = ZoneInfo(meta["timezone"])
        self.base = date.fromisoformat(meta["base_date"])
        self.valid_start = date.fromisoformat(meta["validity_start"])
        self.valid_end = date.fromisoformat(meta["validity_end"])
        self.meta = meta
        self._terminus = None
        self._max_departure = None
        self._pattern_stops = {}
        self._stops = None

    def max_departure(self) -> int:
        """Heure GTFS la plus tardive de la base, en secondes (au-delà de 24 h pour les services de nuit)."""
        if self._max_departure is None:
            self._max_departure = self.con.execute("SELECT MAX(departure) FROM stop_time").fetchone()[0] or 0
        return self._max_departure

    def terminus(self, pattern_id: int) -> str:
        """Nom GTFS du dernier quai d'une mission : destination affichée (R-30). Les girouettes GTFS des RER
        sont des noms de mission (« ELFE », « EPAU ») et ne sont jamais affichées."""
        if self._terminus is None:
            self._terminus = dict(self.con.execute(
                """SELECT ps.pattern_id, sp.name FROM pattern_stop ps JOIN stop_point sp ON sp.id = ps.stop_point_id
                   WHERE ps.seq = (SELECT MAX(seq) FROM pattern_stop z WHERE z.pattern_id = ps.pattern_id)"""))
        return self._terminus[pattern_id]

    def trip_count(self, pattern_id: int) -> int:
        return self.con.execute("SELECT COUNT(*) FROM trip WHERE pattern_id = ?", (pattern_id,)).fetchone()[0]

    # -- conversions -------------------------------------------------------------------
    def service_day_origin(self, d: date) -> float:
        """Midi local moins 12 h (norme GTFS), en secondes Unix."""
        noon = datetime(d.year, d.month, d.day, 12, tzinfo=self.tz)
        return noon.timestamp() - 12 * 3600

    def epoch(self, d: date, seconds: int) -> float:
        return self.service_day_origin(d) + seconds

    # -- identifiants ------------------------------------------------------------------
    def line_internal_id(self, code: str) -> int:
        row = self.con.execute("SELECT id FROM line WHERE code = ?", (code,)).fetchone()
        if not row:
            raise KeyError(code)
        return row[0]

    def stop_points_of_place(self, place_id: str) -> list:
        return [r[0] for r in self.con.execute(
            """SELECT sp.gtfs_id FROM place_stop_point ps JOIN stop_point sp ON sp.id = ps.stop_point_id
               WHERE ps.place_id = ? OR ps.place_id IN (SELECT id FROM place WHERE parent_id = ?)
               ORDER BY sp.gtfs_id""", (place_id, place_id))]

    def journey_ref(self, place_id: str) -> str | None:
        """Point Navitia d'un lieu pour le calcul d'itinéraires (R-115) ; None pour un lieu ville (Paris), qui n'a
        pas de point précis.

        Un lieu qui couvre exactement une zone d'arrêt (tous ses quais présents dans la base, et rien d'autre) est
        désigné par cette zone : « stop_area:IDFM:69212 ». Sinon (un terminal formé de quelques quais d'une grande
        zone, ou un lieu à cheval sur deux zones), il l'est par le centre de ses quais, « lon;lat » à 6 décimales :
        Navitia y ajoute la marche jusqu'aux quais voisins. Les quais du lieu comprennent ceux de ses sous-lieux,
        comme pour une destination (R-102), et la moyenne se fait dans l'ordre des stop_id GTFS."""
        rows = self.con.execute(
            """SELECT DISTINCT sp.gtfs_id, a.gtfs_id, sp.lat, sp.lon FROM place_stop_point x
               JOIN stop_point sp ON sp.id = x.stop_point_id JOIN stop_area a ON a.id = sp.stop_area_id
               WHERE x.place_id = ? OR x.place_id IN (SELECT c.id FROM place c WHERE c.parent_id = ?)
               ORDER BY sp.gtfs_id""", (place_id, place_id)).fetchall()
        if not rows:
            return None
        areas = {r[1] for r in rows}
        if len(areas) == 1:
            area = next(iter(areas))
            whole = {r[0] for r in self.con.execute(
                "SELECT sp.gtfs_id FROM stop_point sp JOIN stop_area a ON a.id = sp.stop_area_id WHERE a.gtfs_id = ?",
                (area,))}
            if whole == {r[0] for r in rows}:
                return f"stop_area:{area}"
        lat = sum(r[2] for r in rows) / len(rows)
        lon = sum(r[3] for r in rows) / len(rows)
        return f"{lon:.6f};{lat:.6f}"

    def place_label(self, place_id: str) -> dict:
        """Libellé d'un lieu (R-35) : nom affiché, et ancien nom en mention secondaire s'il est porté par la base.

        Rend label_fr, label_en, short_label, secondary_fr et secondary_en (None sans ancien nom)."""
        row = self.con.execute(
            "SELECT label_fr, label_en, short_label, former_fr, former_en FROM place WHERE id = ?",
            (place_id,)).fetchone()
        if row is None:
            raise KeyError(f"lieu inconnu dans la base : {place_id}")
        label_fr, label_en, short, former_fr, former_en = row
        return {"label_fr": label_fr, "label_en": label_en, "short_label": short,
                "secondary_fr": former_fr, "secondary_en": former_en}

    def places(self) -> list:
        """Lieux du sélecteur de l'accueil, dans l'ordre de data/places.json (sort_order)."""
        cols = ("id", "parent_id", "kind", "sector", "label_fr", "label_en", "short_label", "former_fr", "former_en")
        return [dict(zip(cols, r)) for r in self.con.execute(
            f"SELECT {', '.join(cols)} FROM place ORDER BY sort_order")]

    def stop_points_named(self, name: str, line_code: str) -> list:
        return [r[0] for r in self.con.execute(
            """SELECT DISTINCT sp.gtfs_id FROM stop_point sp JOIN pattern_stop ps ON ps.stop_point_id = sp.id
               JOIN pattern p ON p.id = ps.pattern_id JOIN line l ON l.id = p.line_id
               WHERE sp.name = ? AND l.code = ? ORDER BY sp.gtfs_id""", (name, line_code))]

    # -- aménagements (R-90 à R-93) ----------------------------------------------------
    def adjustments(self, line_code: str, d: date) -> list:
        """Aménagements publiés de la ligne, en vigueur le jour d (bornes incluses)."""
        out = []
        rows = self.con.execute(
            """SELECT a.id, a.kind, a.title_fr, a.summary_fr, a.valid_from, a.valid_until, a.source_url,
                      a.checked_on, a.gtfs_lagging_trips
               FROM adjustment a JOIN line l ON l.id = a.line_id WHERE l.code = ? ORDER BY a.id""",
            (line_code,)).fetchall()
        for aid, kind, title, summary, vf, vu, url, checked, lagging in rows:
            vf_d = date.fromisoformat(vf) if vf else None
            vu_d = date.fromisoformat(vu) if vu else None
            if (vf_d and d < vf_d) or (vu_d and d > vu_d):
                continue
            stops = tuple(Replacement(*r) for r in self.con.execute(
                """SELECT sp.gtfs_id, s.direction_label, ar.gtfs_id, s.replacement_label, s.distance_m
                   FROM adjustment_stop s JOIN stop_point sp ON sp.id = s.stop_point_id
                   LEFT JOIN stop_area ar ON ar.id = s.replacement_area_id
                   WHERE s.adjustment_id = ? ORDER BY sp.gtfs_id""", (aid,)))
            gaps = frozenset(r[0] for r in self.con.execute(
                """SELECT DISTINCT sp.gtfs_id FROM adjustment_gap g JOIN stop_point sp ON sp.id = g.stop_point_id
                   WHERE g.adjustment_id = ?""", (aid,)))
            out.append(Adjustment(aid, kind, title, summary, vf_d, vu_d, url, date.fromisoformat(checked),
                                  lagging, stops, gaps))
        return out

    def _bypass_runs(self, adjustment_id: str, stop_points: list, d: date, start: float, end: float) -> bool:
        """Une mission en retard qui contourne l'un de ces quais circule-t-elle le jour de service d,
        sur une plage horaire qui chevauche [start, end] ? (R-92)"""
        idx = (d - self.base).days
        if not 0 <= idx <= 62 or not stop_points:
            return False
        marks = ",".join("?" * len(stop_points))
        origin = self.service_day_origin(d)
        row = self.con.execute(
            f"""SELECT 1 FROM adjustment_gap g
                JOIN stop_point sp ON sp.id = g.stop_point_id
                JOIN trip t        ON t.pattern_id = g.pattern_id
                JOIN service sv    ON sv.id = t.service_id
                JOIN stop_time a   ON a.trip_id = t.id AND a.seq = 0
                JOIN stop_time z   ON z.trip_id = t.id
                                  AND z.seq = (SELECT MAX(seq) FROM stop_time WHERE trip_id = t.id)
                WHERE g.adjustment_id = ? AND sp.gtfs_id IN ({marks}) AND ((sv.days >> ?) & 1) = 1
                  AND ? + a.departure - a.dwell <= ? AND ? + z.departure >= ?
                LIMIT 1""",
            (adjustment_id, *stop_points, idx, origin, end, origin, start)).fetchone()
        return row is not None

    # -- requêtes ----------------------------------------------------------------------
    def passages_on_service_day(self, line_code: str, stop_points: Iterable[str], d: date,
                                pickup_only: bool = True) -> list:
        idx = (d - self.base).days
        if idx < 0 or idx > 62:
            return []
        sps = list(stop_points)
        if not sps:
            return []
        marks = ",".join("?" * len(sps))
        rows = self.con.execute(
            f"""SELECT st.departure, p.headsign, sp.gtfs_id, p.id, ps.seq
                FROM stop_point sp
                JOIN pattern_stop ps ON ps.stop_point_id = sp.id
                JOIN pattern p       ON p.id = ps.pattern_id
                JOIN line l          ON l.id = p.line_id
                JOIN trip t          ON t.pattern_id = ps.pattern_id
                JOIN service s       ON s.id = t.service_id
                JOIN stop_time st    ON st.trip_id = t.id AND st.seq = ps.seq
                WHERE sp.gtfs_id IN ({marks}) AND l.code = ?
                  AND ((s.days >> ?) & 1) = 1
                  {"AND ps.pickup != 1" if pickup_only else ""}""",
            (*sps, line_code, idx)).fetchall()
        return [Passage(self.epoch(d, dep), d, dep, h, sp, pid, seq, self.terminus(pid)) for dep, h, sp, pid, seq in rows]

    def board(self, line_code: str, stop_points: Iterable[str], now: datetime, limit: int = LIMIT,
              headsign_filter=None, allowed: Optional[frozenset] = None) -> StopBoard:
        """Prochains passages à afficher pour un quai (ou un groupe de quais) d'une ligne.

        allowed : si fourni, seuls les passages dont le couple (mission, rang) y figure sont retenus
        (départs d'un lieu, R-100) ; la ligne n'est alors « desservie » que par ces couples."""
        today = now.astimezone(self.tz).date()
        if today < self.valid_start or today > self.valid_end:
            return StopBoard(status="base_expired")                               # R-173
        now_s = now.timestamp()
        sps = list(stop_points)
        days = [d for d in (today - timedelta(days=1), today, today + timedelta(days=1))
                if self.valid_start <= d <= self.valid_end]
        # R-91 : un quai non desservi n'a jamais d'horaire, même si le GTFS en publie encore
        # Les dates d'un aménagement sont des dates calendaires locales : on les évalue au jour de la
        # consultation, pas au jour de service (un bus de 00:30 relève du même aménagement que celui de 23:30).
        adjs = self.adjustments(line_code, today)
        dropped, first_adj = [], None
        for adj in adjs:
            hit = [r for r in adj.not_served if r.stop_point in sps]
            if hit:
                dropped += hit
                first_adj = first_adj or adj.id
        if dropped:
            sps = [sp for sp in sps if sp not in {r.stop_point for r in dropped}]
            if not sps:
                return StopBoard(status="not_served", adjustment_id=first_adj, replacements=dropped)
        board = self._timetable_board(line_code, sps, days, now_s, limit, headsign_filter, allowed)
        # R-153 : le jour de service de la veille n'est pas couvert par la base (premier jour de validité) ; tant
        # que ses trajets peuvent encore circuler, la liste peut manquer des passages et aucune frontière de
        # service n'est déduite.
        yesterday = today - timedelta(days=1)
        if yesterday < self.valid_start and now_s < self.epoch(yesterday, self.max_departure()) \
                and board.status in ("ok", "no_service_soon"):
            board.boundary = board.next_service_start = None
            if board.passages:
                board.incomplete = True
            else:
                board.status = "no_data"
        if board.status in ("ok", "no_service_soon"):
            # R-92 : des missions du GTFS contournent encore ces quais. Si l'une circule sur la plage
            # couverte par l'affichage, la liste peut manquer des bus : on le signale, et on ne conclut
            # jamais à un début ou une fin de service.
            horizon = board.passages[-1].epoch if len(board.passages) >= limit else float("inf")
            for adj in adjs:
                gap = sorted(adj.incomplete_stop_points.intersection(sps))
                if gap and any(self._bypass_runs(adj.id, gap, d, now_s, horizon) for d in days):
                    board.incomplete, board.adjustment_id = True, adj.id
                    board.boundary = board.next_service_start = None
                    if not board.passages:
                        board.status = "no_data"
                    break
        return board

    def _timetable_board(self, line_code: str, sps: list, days: list, now_s: float, limit: int,
                         headsign_filter, allowed: Optional[frozenset] = None) -> StopBoard:
        events = []
        for d in days:
            events += self.passages_on_service_day(line_code, sps, d)
        if allowed is not None:
            events = [e for e in events if (e.pattern_id, e.seq) in allowed]
        if headsign_filter:
            events = [e for e in events if headsign_filter(e.headsign)]
        # dé-doublonnage d'affichage (R-62) : même quai, même heure, même girouette ; le passage gardé est le
        # premier dans un ordre total (heure, quai, girouette, mission, rang), indépendant du plan de requête
        uniq = {}
        for e in sorted(events, key=lambda e: (e.epoch, e.stop_point, e.headsign, e.pattern_id, e.seq)):
            uniq.setdefault((e.stop_point, e.epoch, e.headsign), e)
        events = list(uniq.values())
        if not events:
            # Base valide : soit la ligne ne dessert pas ces quais (donnée absente, R-153),
            # soit elle les dessert mais aucun passage n'est prévu sur la fenêtre J-1 → J+1.
            if allowed is not None:
                served = bool(allowed)
            else:
                marks = ",".join("?" * len(sps)) or "''"
                served = self.con.execute(
                    f"""SELECT 1 FROM stop_point sp JOIN pattern_stop ps ON ps.stop_point_id = sp.id
                        JOIN pattern p ON p.id = ps.pattern_id JOIN line l ON l.id = p.line_id
                        WHERE sp.gtfs_id IN ({marks}) AND l.code = ? LIMIT 1""", (*sps, line_code)).fetchone() is not None
            if not served:
                return StopBoard(status="no_data")
            return StopBoard(status="no_service_soon",
                             next_service_start=self._next_service_start(line_code, sps, days[-1], now_s, headsign_filter, allowed))
        ordered = service_blocks(events)
        reveal, window = REVEAL_MIN * 60, NOT_STARTED_MIN * 60
        # R-55 : un passage théorique reste visible jusqu'à 59 s après son heure (« 0 min »)
        active = next((b for b in ordered if b[0].epoch - reveal <= now_s and kept(b[-1].epoch, now_s)), None)
        upcoming = next((b for b in ordered if now_s < b[0].epoch), None)
        past = next((b for b in reversed(ordered) if not kept(b[-1].epoch, now_s)), None)
        selected = active or (upcoming if upcoming and upcoming[0].epoch - now_s <= reveal else None)
        visible = [e for e in selected if kept(e.epoch, now_s)][:limit] if selected else []
        board = StopBoard(status="ok", passages=visible, candidates=sorted(events, key=lambda e: (
            e.epoch, e.stop_point, e.headsign, e.pattern_id, e.seq)),
            eligible=frozenset((e.stop_point, e.epoch, e.headsign) for e in selected) if selected else frozenset())
        if not visible:
            if upcoming is not None:
                board.boundary = "service_not_started" if upcoming[0].epoch - now_s <= window else "service_ended"
                board.next_service_start = upcoming[0].epoch
            elif past is not None:
                board.boundary = "service_ended"
                board.next_service_start = self._next_service_start(line_code, sps, days[-1], now_s, headsign_filter, allowed)
        return board

    def _next_service_start(self, line_code: str, sps: list, last_day: date, now_s: float, headsign_filter,
                            allowed: Optional[frozenset]) -> Optional[float]:
        """R-57, D-6 : premier départ après la fenêtre J-1 → J+1, cherché jour de service par jour de service, jusqu'à
        RESUME_LOOKAHEAD_DAYS jours plus loin et dans la validité de la base ; None s'il n'y en a pas (la ligne ne
        reprend pas d'ici là : « Service terminé »)."""
        d = last_day + timedelta(days=1)
        end = min(self.valid_end, last_day + timedelta(days=RESUME_LOOKAHEAD_DAYS))
        while d <= end:
            events = self.passages_on_service_day(line_code, sps, d)
            if allowed is not None:
                events = [e for e in events if (e.pattern_id, e.seq) in allowed]
            if headsign_filter:
                events = [e for e in events if headsign_filter(e.headsign)]
            future = [e.epoch for e in events if e.epoch > now_s]
            if future:
                return min(future)
            d += timedelta(days=1)
        return None

    # -- accueil : départs d'un lieu (R-100, décision D-13) ------------------------------------
    # -- destination (R-102, décision D-14) -----------------------------------------------------
    def destination_stop_points(self, destination: tuple) -> frozenset:
        """Quais d'une destination : ("place", id), ("airport", secteur) ou ("stop_area", parent_station GTFS).

        Lieu aéroportuaire : ses quais et ceux de ses sous-lieux. Lieu ville (Paris) : les quais de ses
        points de montée dans la ville, toutes lignes confondues (gares et terminus parisiens ; pas ceux hors de la ville, R-102). Aéroport : les quais de tous
        ses lieux (une gare comme celle du métro 14 à Orly, rattachée par IDFM aux terminaux 1-2-3, compte pour
        tout l'aéroport). Zone d'arrêt : ses quais. Une destination inconnue de la base lève une erreur."""
        kind, ident = destination
        if kind == "airport":
            if ident not in SECTORS:
                raise KeyError(f"aéroport inconnu : {ident}")
            return frozenset(r[0] for r in self.con.execute(
                """SELECT DISTINCT sp.gtfs_id FROM place_stop_point x JOIN place pl ON pl.id = x.place_id
                   JOIN stop_point sp ON sp.id = x.stop_point_id WHERE pl.sector = ?""", (ident,)))
        if kind == "place":
            row = self.con.execute("SELECT kind FROM place WHERE id = ?", (ident,)).fetchone()
            if row is None:
                raise KeyError(f"lieu inconnu dans la base : {ident}")
            if row[0] == "airport":
                return frozenset(self.stop_points_of_place(ident))
            # R-102 (2 décembre 2026) : un point de montée hors de la ville n'est pas une destination « Paris ».
            row = self.con.execute("SELECT value FROM meta WHERE key = 'city_outside_stop_areas'").fetchone()
            outside = set(json.loads(row[0])) if row else set()
            return frozenset(r[0] for r in self.con.execute(
                """SELECT sp.gtfs_id, a.gtfs_id FROM place_boarding pb JOIN stop_point sp ON sp.stop_area_id = pb.stop_area_id
                   JOIN stop_area a ON a.id = pb.stop_area_id WHERE pb.place_id = ?""", (ident,)) if r[1] not in outside)
        if kind == "stop_area":
            if self.con.execute("SELECT 1 FROM stop_area WHERE gtfs_id = ?", (ident,)).fetchone() is None:
                raise KeyError(f"zone d'arrêt inconnue dans la base : {ident}")
            return frozenset(r[0] for r in self.con.execute(
                """SELECT sp.gtfs_id FROM stop_point sp JOIN stop_area a ON a.id = sp.stop_area_id
                   WHERE a.gtfs_id = ?""", (ident,)))
        raise ValueError(f"destination invalide : {destination}")

    def pattern_stops(self, pattern_id: int) -> list:
        """Quais d'une mission dans l'ordre : (rang, stop_id GTFS, descente interdite)."""
        if pattern_id not in self._pattern_stops:
            self._pattern_stops[pattern_id] = [(seq, sp, dropoff == 1) for seq, sp, dropoff in self.con.execute(
                """SELECT ps.seq, sp.gtfs_id, ps.dropoff FROM pattern_stop ps JOIN stop_point sp ON sp.id = ps.stop_point_id
                   WHERE ps.pattern_id = ? ORDER BY ps.seq""", (pattern_id,))]
        return self._pattern_stops[pattern_id]

    def reaches(self, pattern_id: int, seq: int, targets: frozenset) -> bool:
        """La mission, montée au rang seq, dessert-elle ensuite l'un de ces quais, en descente autorisée ?"""
        return any(s > seq and sp in targets and not no_drop for s, sp, no_drop in self.pattern_stops(pattern_id))

    def place_departures(self, place_id: str, now: datetime, destination: Optional[tuple] = None) -> list:
        """Cartes de l'accueil pour un lieu, dans l'ordre d'affichage.

        destination (R-102, D-14) : si fournie, seuls restent les départs dont la mission dessert ensuite,
        en descente autorisée, un quai de la destination (destination_stop_points) ; une carte sans aucun
        de ces départs disparaît, y compris celle d'un point de montée qui ne mène plus à un aéroport. Depuis
        Paris, les cartes ne sont alors plus groupées par aéroport : une carte par point de montée (clé
        « destination », secteur nul), pour les missions qui mènent à la destination.

        - Lieu aéroportuaire : une carte par ligne et par sens (direction_id GTFS), pour les missions qui
          permettent de monter à un quai du lieu ou de ses sous-lieux ; triées par prochain départ.
        - Lieu ville (Paris) : pour chaque point de montée (ligne, zone d'arrêt), une carte par aéroport
          desservi ensuite en descente autorisée ; groupées par aéroport (ROISSY, ORLY, BOURGET, BEAUVAIS),
          puis triées par prochain départ. Un point de montée que la ligne ne dessert plus vers un aéroport
          garde ses cartes (une par secteur de la ligne), en « Horaires indisponibles » (R-153).
        Une carte sans passage visible vient après celles qui en ont, dans l'ordre des lignes du secteur."""
        row = self.con.execute("SELECT kind, sector FROM place WHERE id = ?", (place_id,)).fetchone()
        if row is None:
            raise KeyError(f"lieu inconnu dans la base : {place_id}")
        kind, place_sector = row
        groups = {}      # (code, key) -> {"sector", "stop_area", "allowed": {(mission, rang): quai}}
        targets = self.destination_stop_points(destination) if destination is not None else None

        def add(code, key, sector, area, pid, seq, sp):
            g = groups.setdefault((code, key), {"sector": sector, "stop_area": area, "allowed": {}})
            if pid is not None and (targets is None or self.reaches(pid, seq, targets)):
                g["allowed"][(pid, seq)] = sp

        if kind == "airport":
            for code, direction, pid, seq, sp in self.con.execute(
                    """SELECT DISTINCT l.code, p.direction, ps.pattern_id, ps.seq, sp.gtfs_id
                       FROM place_stop_point x JOIN stop_point sp ON sp.id = x.stop_point_id
                       JOIN pattern_stop ps ON ps.stop_point_id = sp.id AND ps.pickup != 1
                       JOIN pattern p ON p.id = ps.pattern_id JOIN line l ON l.id = p.line_id
                       WHERE x.place_id = ? OR x.place_id IN (SELECT id FROM place WHERE parent_id = ?)""",
                    (place_id, place_id)):
                add(code, f"direction:{'none' if direction is None else direction}", None, None, pid, seq, sp)
        else:
            boarding = self.con.execute(
                """SELECT l.code, a.gtfs_id FROM place_boarding pb JOIN line l ON l.id = pb.line_id
                   JOIN stop_area a ON a.id = pb.stop_area_id WHERE pb.place_id = ?""", (place_id,)).fetchall()
            for code, area in boarding:
                if targets is not None:
                    for pid, seq, sp in self.con.execute(
                            """SELECT DISTINCT b.pattern_id, b.seq, bp.gtfs_id
                               FROM stop_area a JOIN stop_point bp ON bp.stop_area_id = a.id
                               JOIN pattern_stop b ON b.stop_point_id = bp.id AND b.pickup != 1
                               JOIN pattern p ON p.id = b.pattern_id JOIN line l ON l.id = p.line_id
                               WHERE a.gtfs_id = ? AND l.code = ?""", (area, code)):
                        add(code, "destination", None, area, pid, seq, sp)
                    continue
                found = False
                for sector, pid, seq, sp in self.con.execute(
                        """SELECT DISTINCT pl.sector, b.pattern_id, b.seq, bp.gtfs_id
                           FROM stop_area a JOIN stop_point bp ON bp.stop_area_id = a.id
                           JOIN pattern_stop b ON b.stop_point_id = bp.id AND b.pickup != 1
                           JOIN pattern p ON p.id = b.pattern_id JOIN line l ON l.id = p.line_id
                           JOIN pattern_stop d ON d.pattern_id = p.id AND d.seq > b.seq AND d.dropoff != 1
                           JOIN place_stop_point ps ON ps.stop_point_id = d.stop_point_id
                           JOIN place pl ON pl.id = ps.place_id AND pl.kind = 'airport'
                           WHERE a.gtfs_id = ? AND l.code = ?""", (area, code)):
                    found = True
                    add(code, f"sector:{sector}", sector, area, pid, seq, sp)
                if not found:
                    for (sector,) in self.con.execute(
                            """SELECT s.sector FROM line_sector s JOIN line l ON l.id = s.line_id
                               WHERE l.code = ? ORDER BY s.sector""", (code,)):
                        add(code, f"sector:{sector}", sector, area, None, None, None)

        out = []
        for (code, key), g in groups.items():
            if targets is not None and not g["allowed"]:
                continue
            patterns = {pid for pid, _ in g["allowed"]}
            board = self.board(code, sorted(set(g["allowed"].values())), now, allowed=frozenset(g["allowed"]))
            if board.passages:
                title = board.passages[0].destination
            elif patterns:
                # destination la plus fréquente des missions retenues (nombre de trajets), puis ordre alphabétique
                weights = defaultdict(int)
                for pid in patterns:
                    weights[self.terminus(pid)] += self.trip_count(pid)
                title = sorted(weights.items(), key=lambda x: (-x[1], x[0]))[0][0]
            else:
                title = ""
            out.append(DepartureGroup(code, key, g["sector"], g["stop_area"], title, board))

        sort_sector = place_sector
        orders = {}
        for code, sector, order in self.con.execute(
                "SELECT l.code, s.sector, s.sort_order FROM line_sector s JOIN line l ON l.id = s.line_id"):
            orders[(code, sector)] = order

        def line_rank(grp):
            order = orders.get((grp.line, grp.sector or sort_sector))
            return (order is None, order if order is not None else 0, grp.line)

        # Ordre (R-104 ; par ligne depuis le 2 janvier 2027, demande de Julien) : par aéroport, puis les cartes qui ont
        # un passage avant celles dont le service est terminé ou pas commencé ; dans chacun, l'ordre des lignes de
        # l'aéroport (R-165 : VAL, famille, numéro, line_ranks), puis le prochain départ (les deux sens d'une ligne).
        ranks = self.line_ranks()

        def rank(grp):
            r = ranks.get((grp.line, grp.sector or sort_sector))
            return (SECTORS.index(grp.sector) if grp.sector else 0,
                    not grp.board.passages, r is None, r if r is not None else 0, *line_rank(grp),
                    next_departure(grp.board), grp.key)
        return sorted(out, key=rank)

    # -- autour de moi (R-101, décision D-8) ---------------------------------------------------------
    def nearby_departures(self, lat: float, lon: float, now: datetime, destination: Optional[tuple] = None) -> list:
        """Cartes « autour de moi » : pour chaque ligne et chaque sens (direction_id GTFS), la zone d'arrêt la plus
        proche de la position où l'on peut monter (quais à NEARBY_RADIUS_M au plus, à vol d'oiseau), et ses départs.

        - Le quai le plus proche d'une zone donne sa distance (mètres, arrondis à l'unité) ; à distance égale, la zone
          de plus petit identifiant GTFS l'emporte. Tous les quais de la zone retenue pour la ligne et le sens servent.
        - destination (R-102) : seules comptent les montées dont la mission dessert ensuite la destination, avant le
          choix de la zone la plus proche (la carte montre l'arrêt d'où l'on peut s'y rendre).
        - Ordre (R-104, D-18) : cartes avec passage d'abord, par prochain départ ; puis par heure de reprise (R-57) ;
          à égalité, la plus proche, puis ligne et sens.
        La position n'est jamais conservée ni transmise : le calcul se fait sur l'appareil."""
        targets = self.destination_stop_points(destination) if destination is not None else None
        best = {}   # (code, key) -> (distance, zone)
        rows = self._boarding_rows()
        for code, direction, pid, seq, sp, area, slat, slon in rows:
            d = distance_m(lat, lon, slat, slon)
            if d > NEARBY_RADIUS_M:
                continue
            if targets is not None and not self.reaches(pid, seq, targets):
                continue
            key = (code, f"direction:{'none' if direction is None else direction}")
            cur = best.get(key)
            if cur is None or (d, area) < cur:
                best[key] = (d, area)
        out = []
        for (code, key), (_, area) in best.items():
            allowed, dist = {}, None
            for c, direction, pid, seq, sp, a, slat, slon in rows:
                if c != code or a != area or f"direction:{'none' if direction is None else direction}" != key:
                    continue
                if targets is not None and not self.reaches(pid, seq, targets):
                    continue
                allowed[(pid, seq)] = sp
                d = distance_m(lat, lon, slat, slon)
                dist = d if dist is None else min(dist, d)
            board = self.board(code, sorted(set(allowed.values())), now, allowed=frozenset(allowed))
            if board.passages:
                title = board.passages[0].destination
            else:
                weights = defaultdict(int)
                for pid in {pid for pid, _ in allowed}:
                    weights[self.terminus(pid)] += self.trip_count(pid)
                title = sorted(weights.items(), key=lambda x: (-x[1], x[0]))[0][0]
            out.append(DepartureGroup(code, key, None, area, title, board, int(round(dist))))

        def rank(g):
            return (not g.board.passages, next_departure(g.board), g.distance_m, g.line, g.key)
        return sorted(out, key=rank)

    def _boarding_rows(self) -> list:
        """Quais où l'on peut monter (R-32), avec ligne, sens, mission, rang, zone d'arrêt et coordonnées."""
        if getattr(self, "_boardings", None) is None:
            self._boardings = self.con.execute(
                """SELECT l.code, p.direction, ps.pattern_id, ps.seq, sp.gtfs_id, a.gtfs_id, sp.lat, sp.lon
                   FROM pattern_stop ps JOIN stop_point sp ON sp.id = ps.stop_point_id
                   JOIN stop_area a ON a.id = sp.stop_area_id JOIN pattern p ON p.id = ps.pattern_id
                   JOIN line l ON l.id = p.line_id
                   WHERE ps.pickup != 1 ORDER BY ps.pattern_id, ps.seq""").fetchall()
        return self._boardings

    # -- lignes des onglets Plans et Trafic (R-165) et fiche ligne (R-161 à R-163) ----------------------------
    def line_ranks(self) -> dict:
        """Rang de chaque ligne dans chaque aéroport (R-165 : lignes actives d'abord, VAL, famille, numéro dans l'ordre
        naturel, code), aéroports de l'accueil seulement compris (Beauvais) : l'ordre des cartes de l'accueil (R-104,
        2 janvier 2027) et celui des onglets Plans et Trafic ([line_catalogue])."""
        rows = self.con.execute(
            """SELECT s.sector, l.code, l.app_type, l.state, COALESCE(l.short_name, l.display_name), l.category
               FROM line_sector s JOIN line l ON l.id = s.line_id""").fetchall()
        out = {}
        for sector in SECTORS:
            items = sorted((r for r in rows if r[0] == sector),
                           key=lambda r: (r[3] != "active", not is_val(r[2], r[5]), FAMILY_RANK[r[2]], natural_key(r[4]), r[1]))
            for i, r in enumerate(items):
                out[(r[1], sector)] = i
        return out

    def line_catalogue(self) -> list:
        """Lignes des onglets Plans et Trafic (R-165, D-18) : pour chaque aéroport, dans l'ordre ROISSY, ORLY,
        BOURGET (pas les aéroports de l'accueil seulement, HOME_ONLY_SECTORS), ses lignes actives, les VAL d'abord (CDGVAL, Orlyval : navettes ferroviaires, `SHUTTLE` et `RAIL`),
        puis par famille (train, métro, tram-train, tram, navette, bus, Noctilien), puis par numéro dans l'ordre
        naturel (« 133 » avant « 1601 »), puis ses lignes futures. Une ligne qui dessert plusieurs aéroports
        figure sous chacun."""
        rows = self.con.execute(
            """SELECT s.sector, l.code, l.app_type, l.state, COALESCE(l.short_name, l.display_name), l.category
               FROM line_sector s JOIN line l ON l.id = s.line_id""").fetchall()
        out = []
        for sector in SECTORS:
            if sector in HOME_ONLY_SECTORS:
                continue
            items = [r for r in rows if r[0] == sector]
            if not items:
                continue
            items.sort(key=lambda r: (r[3] != "active", not is_val(r[2], r[5]), FAMILY_RANK[r[2]], natural_key(r[4]), r[1]))
            out.append({"sector": sector, "lines": [r[1] for r in items]})
        return out

    def _direction_patterns(self, line_code: str) -> dict:
        """Missions d'une ligne par sens (direction_id GTFS ; None si absent) : [(mission, trajets, quais)]."""
        out = defaultdict(list)
        for pid, direction, trips in self.con.execute(
                """SELECT p.id, p.direction, (SELECT COUNT(*) FROM trip t WHERE t.pattern_id = p.id)
                   FROM pattern p JOIN line l ON l.id = p.line_id WHERE l.code = ? ORDER BY p.id""", (line_code,)):
            stops = self.con.execute(
                """SELECT ps.seq, sp.gtfs_id, a.gtfs_id, sp.name, ps.pickup FROM pattern_stop ps
                   JOIN stop_point sp ON sp.id = ps.stop_point_id JOIN stop_area a ON a.id = sp.stop_area_id
                   WHERE ps.pattern_id = ? ORDER BY ps.seq""", (pid,)).fetchall()
            out[direction].append((pid, trips, stops))
        return out

    def line_directions(self, line_code: str) -> list:
        """Sens d'une ligne pour sa fiche (R-161) : dans l'ordre des direction_id (0, 1, puis sans sens).

        Chaque sens donne ses terminus (noms GTFS des derniers quais de ses missions, R-30 : ceux qui portent au
        moins 20 % de ses trajets, deux au plus, au moins le premier ; par trajets décroissants puis nom) et ses
        arrêts dans l'ordre de parcours. Un arrêt est un nom de quai dans une zone d'arrêt (clé « zone|nom ») :
        les quais de même nom d'une zone n'en font qu'un, les arrêts distincts d'une même zone (navettes des
        terminaux) restent distincts. L'ordre fusionne les missions du sens (graphe des arrêts successifs, pondéré
        par les trajets ; une mission qui repasse par un arrêt n'en garde que le premier passage) : on prend toujours
        un arrêt dont tous les prédécesseurs sont placés, de préférence le successeur le plus emprunté du dernier
        placé, sinon le plus emprunté ; en cas de boucle, l'arrêt dont les arcs entrants non placés pèsent le moins.
        Égalités : nombre de trajets décroissant, puis clé.

        Un arrêt dont un quai appartient à un lieu des aéroports porte ce lieu (« place »), pour afficher son nom
        de lieu (R-35) : le sous-lieu le plus précis d'abord, puis l'ordre du sélecteur."""
        place_of = {}
        for sp, pid, has_parent, order in self.con.execute(
                """SELECT sp.gtfs_id, pl.id, pl.parent_id IS NOT NULL, pl.sort_order FROM place_stop_point x
                   JOIN place pl ON pl.id = x.place_id JOIN stop_point sp ON sp.id = x.stop_point_id"""):
            cur = place_of.get(sp)
            if cur is None or (-has_parent, order) < (-cur[1], cur[2]):
                place_of[sp] = (pid, has_parent, order)
        result = []
        groups = self._direction_patterns(line_code)
        for direction in sorted(groups, key=lambda d: (d is None, d if d is not None else 0)):
            pats = groups[direction]
            total = sum(t for _, t, _ in pats)
            weight, edges, incoming = defaultdict(int), defaultdict(lambda: defaultdict(int)), defaultdict(dict)
            quais, pickup, names, areas = defaultdict(set), defaultdict(bool), {}, {}
            termini = defaultdict(int)
            for pid, trips, stops in pats:
                termini[self.terminus(pid)] += trips
                seq_nodes = []
                for _, sp, area, name, pick in stops:
                    key = f"{area}|{name}"
                    quais[key].add(sp)
                    names[key], areas[key] = name, area
                    if pick != 1:
                        pickup[key] = True
                    if key not in seq_nodes:
                        seq_nodes.append(key)
                for key in seq_nodes:
                    weight[key] += trips
                for a, b in zip(seq_nodes, seq_nodes[1:]):
                    edges[a][b] += trips
            for a, succ in edges.items():
                for b, w in succ.items():
                    incoming[b][a] = w
            remaining, order, last = set(weight), [], None
            while remaining:
                avail = [k for k in remaining if not any(p in remaining for p in incoming[k])]
                if not avail:
                    avail = [min(remaining, key=lambda k: (sum(w for p, w in incoming[k].items() if p in remaining),
                                                           -weight[k], k))]
                follow = [k for k in avail if last is not None and edges[last].get(k, 0) > 0]
                if follow:
                    nxt = min(follow, key=lambda k: (-edges[last][k], -weight[k], k))
                else:
                    nxt = min(avail, key=lambda k: (-weight[k], k))
                order.append(nxt)
                remaining.discard(nxt)
                last = nxt
            ranked = sorted(termini.items(), key=lambda x: (-x[1], x[0]))
            kept_termini = [n for n, w in ranked if w * 5 >= total][:2] or [ranked[0][0]]
            result.append({
                "direction": direction,
                "termini": kept_termini,
                "stops": [{"key": k, "name": names[k], "stop_area": areas[k], "stop_points": sorted(quais[k]),
                           "pickup": bool(pickup[k]), "trips": weight[k],
                           "place": _best_place(place_of, quais[k])} for k in order],
            })
        return result

    def line_stop_scope(self, line_code: str, direction: Optional[int], key: str) -> tuple:
        """Quais d'un arrêt de la fiche ligne dans un sens, et couples (mission, rang) du sens où l'on peut y
        monter (R-32, R-162). Un sens ou un arrêt inconnu lève une erreur."""
        groups = self._direction_patterns(line_code)
        if direction not in groups:
            raise KeyError(f"sens inconnu : {line_code} {direction}")
        allowed, sps = set(), set()
        for pid, _, stops in groups[direction]:
            for seq, sp, area, name, pick in stops:
                if f"{area}|{name}" == key:
                    sps.add(sp)
                    if pick != 1:
                        allowed.add((pid, seq))
        if not sps:
            raise KeyError(f"arrêt inconnu : {line_code} {direction} {key}")
        return sorted(sps), frozenset(allowed)

    def line_stop_board(self, line_code: str, direction: Optional[int], key: str, now: datetime,
                        limit: int = LIMIT) -> StopBoard:
        """Prochains passages d'un arrêt de la fiche ligne, dans un sens (R-162) : missions de ce sens où l'on
        peut monter à l'un de ses quais (R-32). Un arrêt où l'on ne peut que descendre (terminus) rend l'état
        « terminus »."""
        sps, allowed = self.line_stop_scope(line_code, direction, key)
        if not allowed:
            return StopBoard(status="terminus")
        return self.board(line_code, sps, now, limit=limit, allowed=allowed)

    def line_patterns_at(self, line_code: str, stop_point: str) -> list:
        """Couples (mission, rang) de la ligne où l'on peut monter à ce quai (R-32)."""
        return [(p, q) for p, q in self.con.execute(
            """SELECT ps.pattern_id, ps.seq FROM pattern_stop ps JOIN stop_point sp ON sp.id = ps.stop_point_id
               JOIN pattern p ON p.id = ps.pattern_id JOIN line l ON l.id = p.line_id
               WHERE sp.gtfs_id = ? AND l.code = ? AND ps.pickup != 1 ORDER BY ps.pattern_id, ps.seq""",
            (stop_point, line_code))]

    def serves_area(self, pattern_id: int, seq: int, stop_point: str) -> bool:
        """La mission, après le rang seq, dessert-elle la zone d'arrêt de ce quai (terminus annoncé par le temps
        réel, R-152) ? Un quai inconnu de la base : non."""
        if self._stops is None:
            self._stop_info()
        info = self._stops.get(stop_point)
        if info is None:
            return False
        area = info[1]
        return any(s > seq and self._stops[sp][1] == area for s, sp, _ in self.pattern_stops(pattern_id))

    # -- itinéraires hors connexion (R-119) ------------------------------------------------------
    def offline_journeys(self, origins: Iterable[str], targets: Iterable[str], now: datetime,
                         limit: int = OFFLINE_LIMIT) -> dict:
        """Itinéraires théoriques sur les seules lignes de la base, quand PRIM est injoignable (R-119).

        origins : quais de départ (stop_id GTFS), où l'on se trouve à l'instant `now` ; targets : quais d'arrivée.
        Algorithme « Connection Scan » à l'arrivée la plus tôt, sur les jours de service de la veille, du jour et du
        lendemain, pour les départs des 12 h qui suivent. Une correspondance se fait au même quai (2 min au moins)
        ou vers un autre quai par une ligne de transfers.txt (temps publié par IDFM, marche comprise), une seule
        à la fois ; jamais par une distance estimée. La montée et la descente suivent R-32, les quais non desservis
        R-91. Jusqu'à `limit` trajets, chacun partant au moins une seconde après le précédent ; une marche seule
        clôt la recherche. Classement comme en ligne (R-118).

        Rend {"status", "incomplete", "journeys"} ; status : "ok", "no_solution", "base_expired" (R-173),
        "already_there" (un quai de départ est un quai d'arrivée) ou "no_stop" (aucun quai d'un côté).
        incomplete : le jour de service de la veille n'est pas couvert et ses trajets peuvent encore circuler
        (R-153) ; des trajets peuvent manquer. Les trajets ont la forme de la lecture des itinéraires en ligne
        (tools/app/journeys_reference.py) : heures théoriques, sans temps réel ni perturbation."""
        origins, targets = sorted(set(origins)), frozenset(targets)
        today = now.astimezone(self.tz).date()
        if today < self.valid_start or today > self.valid_end:
            return {"status": "base_expired", "incomplete": False, "journeys": []}
        if not origins or not targets:
            return {"status": "no_stop", "incomplete": False, "journeys": []}
        if targets.intersection(origins):
            return {"status": "already_there", "incomplete": False, "journeys": []}
        now_s = math.ceil(now.timestamp())
        yesterday = today - timedelta(days=1)
        incomplete = yesterday < self.valid_start and now_s < self.epoch(yesterday, self.max_departure())
        conns = self._offline_connections(today, now_s)
        transfers = self._offline_transfers()
        found, start = [], now_s
        for _ in range(OFFLINE_MAX_SCANS):
            j = self._scan(conns, transfers, origins, targets, start)
            if j is None:
                break
            if j["signature"] not in {f["signature"] for f in found}:
                found.append(j)
            if j["walk_only"] or len(_undominated(found)) >= limit:
                break
            start = j["departure"] + 1
        if not found:
            return {"status": "no_solution", "incomplete": incomplete, "journeys": []}
        kept_ = sorted(_undominated(found), key=lambda j: (j["arrival"], -j["departure"], j["transfers"], j["walking"],
                                                          j["signature"]))
        return {"status": "ok", "incomplete": incomplete, "journeys": kept_[:limit]}

    def _offline_transfers(self) -> dict:
        """Correspondances par quai de départ, dans l'ordre des stop_id GTFS d'arrivée."""
        out = defaultdict(list)
        for a, b, t in self.con.execute(
                """SELECT a.gtfs_id, b.gtfs_id, t.min_time FROM transfer t
                   JOIN stop_point a ON a.id = t.from_stop_point_id JOIN stop_point b ON b.id = t.to_stop_point_id
                   ORDER BY a.gtfs_id, b.gtfs_id"""):
            out[a].append((b, t))
        return out

    def _offline_connections(self, today: date, now_s: int) -> list:
        """Connexions (départ d'un quai, arrivée au quai suivant d'un même trajet) des jours de service de la
        veille, du jour et du lendemain, au départ dans [now_s, now_s + 12 h], triées par (départ, arrivée, jour,
        trajet, rang). Chaque connexion dit si l'on peut monter au premier quai et descendre au second."""
        end = now_s + OFFLINE_HORIZON_S
        # R-91 : quais non desservis par l'aménagement en vigueur le jour de la consultation (comme board()).
        blocked = set()
        for (code,) in self.con.execute("SELECT code FROM line ORDER BY code").fetchall():
            for adj in self.adjustments(code, today):
                blocked.update((code, r.stop_point) for r in adj.not_served)
        conns = []
        for d in (today - timedelta(days=1), today, today + timedelta(days=1)):
            if not self.valid_start <= d <= self.valid_end:
                continue
            idx = (d - self.base).days
            origin = int(self.service_day_origin(d))
            prev = None
            for tid, pid, seq, dep, dwell, sp, pickup, dropoff, code in self.con.execute(
                    """SELECT t.id, t.pattern_id, st.seq, st.departure, st.dwell, sp.gtfs_id, ps.pickup, ps.dropoff, l.code
                       FROM trip t JOIN service s ON s.id = t.service_id
                       JOIN stop_time st ON st.trip_id = t.id
                       JOIN pattern_stop ps ON ps.pattern_id = t.pattern_id AND ps.seq = st.seq
                       JOIN stop_point sp ON sp.id = ps.stop_point_id
                       JOIN pattern p ON p.id = t.pattern_id JOIN line l ON l.id = p.line_id
                       WHERE ((s.days >> ?) & 1) = 1 ORDER BY t.id, st.seq""", (idx,)):
                cur = (tid, seq, origin + dep, origin + dep - dwell, sp, pickup, dropoff)
                if prev is not None and prev[0] == tid and now_s <= prev[2] <= end:
                    conns.append((prev[2], cur[3], d.toordinal(), tid, prev[1], pid, code, prev[4], cur[4],
                                  prev[5] != 1 and (code, prev[4]) not in blocked,
                                  cur[6] != 1 and (code, cur[4]) not in blocked))
                prev = cur
        conns.sort(key=lambda c: (c[0], c[1], c[2], c[3], c[4]))
        return conns

    def _scan(self, conns: list, transfers: dict, origins: list, targets: frozenset, start: int) -> Optional[dict]:
        """Arrivée la plus tôt pour un départ à `start`. États par quai : arrivée par un véhicule (d'où partent
        les correspondances), présence au quai, quai prêt pour une montée. Les états précédents sont gardés dans
        des tuples immuables :
          ("origin", quai) ; ("walk", de, vers, durée, départ, état précédent) ;
          ("vehicle", montée, quai de descente, rang de descente, heure d'arrivée),
          montée = (quai, rang, heure, état de préparation du quai, mission, ligne)."""
        inf = float("inf")
        vehicle, reach, ready = {}, {}, {}
        best, best_sp = inf, None

        def walk(frm: str, t0: int, prev: tuple) -> None:
            nonlocal best, best_sp
            for w, t in transfers.get(frm, ()):
                a = t0 + t
                wp = ("walk", frm, w, t, t0, prev)
                if a < ready.get(w, (inf,))[0]:
                    ready[w] = (a, wp)
                if a < reach.get(w, (inf,))[0]:
                    reach[w] = (a, wp)
                    if w in targets and a < best:
                        best, best_sp = a, w

        for o in origins:
            reach[o] = ready[o] = (start, ("origin", o))
        for o in origins:
            walk(o, start, ("origin", o))
        boarded = {}
        for dep, arr, day, tid, seq, pid, code, frm, to, can_board, can_alight in conns:
            if dep >= best:
                break
            key = (day, tid)
            b = boarded.get(key)
            if b is None and can_board and ready.get(frm, (inf,))[0] <= dep:
                b = boarded[key] = (frm, seq, dep, ready[frm][1], pid, code)
            if b is None or not can_alight or arr >= vehicle.get(to, (inf,))[0]:
                continue
            parent = ("vehicle", b, to, seq + 1, arr)
            vehicle[to] = (arr, parent)
            if arr < reach.get(to, (inf,))[0]:
                reach[to] = (arr, parent)
                if to in targets and arr < best:
                    best, best_sp = arr, to
            if arr + OFFLINE_SAME_STOP_S < ready.get(to, (inf,))[0]:
                ready[to] = (arr + OFFLINE_SAME_STOP_S, parent)
            walk(to, arr, parent)
        if best_sp is None:
            return None
        return self._offline_journey(reach[best_sp][1], best)

    def _stop_info(self) -> dict:
        if self._stops is None:
            self._stops = {sp: (name, area) for sp, name, area in self.con.execute(
                "SELECT sp.gtfs_id, sp.name, a.gtfs_id FROM stop_point sp JOIN stop_area a ON a.id = sp.stop_area_id")}
        return self._stops

    def _offline_journey(self, last: tuple, arrival: int) -> dict:
        """Étapes du trajet, dans le format de la lecture des itinéraires en ligne."""
        steps, node = [], last
        while node[0] != "origin":
            steps.append(node)
            node = node[5] if node[0] == "walk" else node[1][3]
        steps.reverse()
        stops = self._stop_info()
        lines = {code: (route_id, short, color, text_color, network) for code, route_id, short, color, text_color, network
                 in self.con.execute("SELECT code, route_id, short_name, color, text_color, network FROM line")}
        legs, here = [], None            # here : instant de présence au quai courant
        for i, s in enumerate(steps):
            if s[0] == "walk":
                _, frm, to, dur, begin, _prev = s
                if i == 0 and len(steps) > 1:
                    begin = steps[1][1][2] - dur      # marche de départ : juste à temps pour la montée (comme Navitia)
                if dur > 0:
                    legs.append({"kind": "walk", "departure": begin, "arrival": begin + dur, "duration": dur,
                                 "from": stops[frm][0], "to": stops[to][0]})
                here = begin + dur
                continue
            _, (frm, board_seq, board_time, _rp, pid, code), to, alight_seq, alight_time = s
            if here is not None and board_time > here:
                legs.append({"kind": "wait", "duration": board_time - here})
            route_id, short, color, text_color, network = lines[code]
            names = [stops[sp][0] for seq, sp, _drop in self.pattern_stops(pid) if board_seq <= seq <= alight_seq]
            legs.append({
                "kind": "pt", "line": f"line:{route_id}", "code": short or code, "mode": "", "physical_mode": "",
                "network": network or "", "color": color.lstrip("#").upper() if color else None,
                "text_color": text_color.lstrip("#").upper() if text_color else None,
                "direction": self.terminus(pid), "vehicle_journey": None,
                "from": {"stop_point": f"stop_point:{frm}", "stop_area": f"stop_area:{stops[frm][1]}", "name": stops[frm][0]},
                "to": {"stop_point": f"stop_point:{to}", "stop_area": f"stop_area:{stops[to][1]}", "name": stops[to][0]},
                "departure": board_time, "arrival": alight_time, "base_departure": board_time,
                "base_arrival": alight_time, "realtime": False, "stops": alight_seq - board_seq,
                "stop_names": names, "wheelchair": False, "notices": [],
            })
            here = alight_time
        pts = [l for l in legs if l["kind"] == "pt"]
        departure = legs[0]["departure"] if legs else arrival
        walking = sum(l["duration"] for l in legs if l["kind"] == "walk")
        signature = ("|".join(f"{l['line']}@{l['from']['stop_point']}@{l['departure']}" for l in pts)
                     if pts else f"walk@{departure}@{arrival}")
        return {"departure": departure, "arrival": arrival, "duration": arrival - departure,
                "transfers": max(len(pts) - 1, 0), "walking": walking, "walk_only": not pts,
                "signature": signature, "disrupted_lines": [], "legs": legs}
