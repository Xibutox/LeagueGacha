"""Le mode Kaizo : une année d'esport avec une équipe tirée au sort.

Au départ, le joueur choisit une équipe réelle (son nom et sa ligue) ; le
jeu génère alors toute l'année : chaque équipe de chaque ligue reçoit 5
joueurs et 1 coach tirés au sort (sans doublon), un type, un talent et 4
attaques (cards/kaizo_rules.py). On joue ensuite le cycle compétitif :
3 splits (tous les matchs en Bo5) et 3 internationaux
(First Stand, MSI, Worlds), avec un mercato entre les splits.

Tout l'état d'une partie tient dans KaizoRun.state (JSON). Chaque action
tire ses nombres d'un random.Random(graine + compteur) : recharger la page
ne change rien au tirage.
"""
from __future__ import annotations

import math
import random
import secrets
from collections import defaultdict

from django.db import transaction
from django.db.models import Count, Q, Sum
from django.utils import timezone

from esport.catalog import MAJOR_LEAGUES, major_leagues_q, riot_events_q
from esport.models import Coach, GameAppearance, League, PlayerSplitStats, Split, Team

from . import kaizo_rules as R
from .models import KaizoRecord, KaizoRun
from .services import GameError

ROLES5 = ["Top", "Jungle", "Mid", "Bot", "Support"]

# --------------------------------------------------------------------- Calendrier
#: L'année : (sorte, numéro de split ou nom de l'événement).
YEAR = [
    ("regular", 1), ("playoffs", 1), ("intl", "First Stand"), ("mercato", 1),
    ("regular", 2), ("playoffs", 2), ("intl", "MSI"), ("mercato", 2),
    ("regular", 3), ("playoffs", 3), ("intl", "Worlds"),
]
#: Niveau des adversaires au début et à la fin de chaque étape.
LEVELS = {
    ("regular", 1): (5, 12), ("playoffs", 1): (13, 16), ("intl", "First Stand"): (17, 23),
    ("regular", 2): (22, 32), ("playoffs", 2): (33, 38), ("intl", "MSI"): (39, 48),
    ("regular", 3): (48, 60), ("playoffs", 3): (61, 68), ("intl", "Worlds"): (69, 85),
}
START_LEVEL = 5
#: Qualifiés pour les internationaux : place en playoffs (1 = champion).
QUALIFY = {"First Stand": 1, "MSI": 2, "Worlds": 4}
#: Combien de qualifiés par ligue (pour les adversaires des autres ligues).
PER_LEAGUE = {"First Stand": 1, "MSI": 2, "Worlds": 3}
#: La chance de trouver un objet (équipement, objet tenu ou soin) après un match.
LOOT_CHANCE = 0.35
#: Matchs de saison régulière par split : chaque adversaire une fois, puis
#: des revanches tirées au sort jusqu'à ce nombre.
REGULAR_MATCHES = 14
POINTS = {"regular": 1, "playoffs": 2, "intl": 3}
MONEY_BASE = {"regular": 300, "playoffs": 500, "intl": 800}
#: Le butin : un objet à la fin de chaque match, gagné ou perdu. Une potion,
#: un objet d'équipement ou un objet tenu (s'il en reste à trouver).
LOOT_WEIGHTS = {"potion": 40, "item": 40, "held": 20}
#: La version de l'état d'une partie (migrate() met à jour les anciennes).
STATE_VERSION = 4
#: Le format des matchs : saison régulière et groupes des internationaux
#: (les playoffs et la phase finale sont en Bo5). Tout en Bo5 : ~8 tours par
#: match au lieu de ~5,6 en Bo3, sans changer l'équilibre (simulateur).
BO_REGULAR = 5
#: L'avance en niveaux des grandes équipes (et aux internationaux).
TOP_BONUS = 3
INTL_TOP_BONUS = 6
INTL_BONUS = 3
BO_GROUPS = 5
#: Les adversaires de haut niveau en tiennent un aux internationaux et en finale.
OPP_HELD_CHANCE = 0.5
#: Échelle de prix du mercato : base 100 → 5 000, base 200 → 20 000.
PRICE_FACTOR = 50
MERCATO_OFFERS = 4
#: Évolutions : (nombre, seuil de victoires min, max) selon l'origine du joueur.
EVOLUTIONS = {"top": (0, 0, 0), "no_intl": (1, 12, 22), "minor": (2, 4, 9)}
WIN_PROB_SCALE = 4.0


def phase_of(stage) -> str:
    return stage[0]


def stage_label(stage) -> str:
    kind, value = stage
    if kind == "regular":
        return f"Split {value} — saison régulière"
    if kind == "playoffs":
        return f"Split {value} — playoffs"
    if kind == "intl":
        return value
    return f"Mercato après le split {value}"


# --------------------------------------------------------------------- Données
def data_year() -> int | None:
    """La dernière année avec des parties importées (2027 dès qu'elle existe)."""
    return (Split.objects.filter(player_stats__games__gt=0, league__in=League.objects.filter(major_leagues_q()))
            .order_by("-year").values_list("year", flat=True).first())


def build_pool(year: int) -> dict:
    """Les joueurs de l'année : {"players": {id: {...}}, "teams": {...}, "coaches": [...]}.

    - stat de base : rang parmi ceux de son poste (note de ses splits de
      l'année, pondérée par les parties) étiré de 200 à 10 ;
    - origine : « top » s'il a joué un international de Riot cette année,
      « minor » hors des 4 ligues majeures, sinon « no_intl » ;
    - équipes : celles des splits de ligue de l'année, avec leur ligue,
      leur bilan et un rang (top : passées par un international)."""
    events = League.objects.filter(riot_events_q())
    majors = set(League.objects.filter(major_leagues_q()).values_list("pk", flat=True))
    stats = (PlayerSplitStats.objects.filter(split__year=year, games__gt=0)
             .exclude(split__league__in=events).select_related("player", "team", "split__league"))
    acc = defaultdict(lambda: {"games": 0, "score": 0.0, "roles": defaultdict(int), "leagues": defaultdict(int),
                               "team": None, "team_games": 0})
    for s in stats:
        a = acc[s.player_id]
        a["player"] = s.player
        a["games"] += s.games
        a["score"] += s.score * s.games
        a["roles"][s.role] += s.games
        a["leagues"][s.split.league] += s.games
        if s.team_id and s.games >= a["team_games"]:
            a["team"], a["team_games"] = s.team, s.games
    intl = set(GameAppearance.objects.filter(tournament__league__in=events, tournament__year=year)
               .values_list("player_id", flat=True).distinct())
    intl_teams = set(GameAppearance.objects.filter(tournament__league__in=events, tournament__year=year)
                     .values_list("team_id", flat=True).distinct())
    photos = player_photos(list(acc))
    players = {}
    for pid, a in acc.items():
        role = max(a["roles"], key=a["roles"].get)
        if role not in ROLES5 or a["games"] < 3:
            continue
        league = max(a["leagues"], key=a["leagues"].get)
        origin = "top" if pid in intl else ("minor" if league.pk not in majors else "no_intl")
        players[pid] = {"id": pid, "ign": a["player"].ign, "role": role, "score": a["score"] / a["games"],
                        "origin": origin, "league": league.short_name or league.name,
                        "team": a["team"].short_name or a["team"].name if a["team"] else "",
                        "photo": photos.get(pid, "")}
    for role in ROLES5:
        ranked = sorted((p for p in players.values() if p["role"] == role), key=lambda p: -p["score"])
        for rank, p in enumerate(ranked):
            p["base"] = R.base_from_rank(rank, len(ranked))
    # Équipes et coachs.
    team_rows = (PlayerSplitStats.objects.filter(split__year=year, team__isnull=False, games__gt=0,
                                                 split__league__in=majors)
                 .values("team_id", "team__name", "team__short_name", "split__league__short_name",
                         "split__league__name")
                 .annotate(games=Sum("games"), wins=Sum("wins")))
    teams = {}
    for row in team_rows:
        t = teams.setdefault(row["team_id"], {
            "id": row["team_id"], "name": row["team__name"], "short": row["team__short_name"] or row["team__name"],
            "league": row["split__league__short_name"] or row["split__league__name"], "games": 0, "wins": 0})
        t["games"] += row["games"]
        t["wins"] += row["wins"]
    for t in teams.values():
        t["win_rate"] = t["wins"] / t["games"] if t["games"] else 0
        t["tier"] = "top" if t["id"] in intl_teams else "mid"
    coaches = [{"id": f"c{c.pk}", "name": c.name, "team_id": c.team_id, "photo": _photo(c)}
               for c in Coach.objects.filter(team_id__in=list(teams))]
    covered = {c["team_id"] for c in coaches}
    for t in teams.values():
        if t["id"] not in covered:  # pas de coach connu : un coach générique
            coaches.append({"id": f"t{t['id']}", "name": f"Staff de {t['short']}", "team_id": t["id"], "photo": ""})
    ranked = sorted(coaches, key=lambda c: -teams[c["team_id"]]["win_rate"] if c["team_id"] in teams else 0)
    for rank, c in enumerate(ranked):
        c["base"] = R.base_from_rank(rank, len(ranked))
        c["role"] = "Coach"
        c["ign"] = c["name"]
        c["origin"] = "top"  # un coach n'évolue pas
        c["team"] = teams[c["team_id"]]["short"] if c["team_id"] in teams else ""
    return {"players": players, "teams": teams, "coaches": {c["id"]: c for c in coaches}}


def _photo(obj) -> str:
    try:
        return obj.photo.url if obj.photo else ""
    except ValueError:
        return ""


def player_photos(player_ids) -> dict:
    """{id de joueur: URL} : la photo de sa carte la plus récente, sinon sa
    photo principale (comme le reste du site)."""
    from esport.models import Player

    from .models import Card

    out = {}
    for card in (Card.objects.filter(player_id__in=player_ids).select_related("image", "player")
                 .order_by("player_id", "-split__year", "-pk")):
        if card.player_id not in out:
            url = card.image_url
            if url:
                out[card.player_id] = url
    for player in Player.objects.filter(pk__in=[p for p in player_ids if p not in out]).exclude(photo=""):
        out[player.pk] = _photo(player)
    return out


#: Les noms et photos d'une partie en cours sont remis à jour au plus une fois par jour.
def refresh_pool(state: dict) -> bool:
    """Remet à jour, dans une partie en cours, les photos des joueurs et les
    coachs importés depuis sa création (« Staff de G2 » devient le vrai coach)."""
    today = timezone.localdate().isoformat()
    if state.get("pool_refreshed") == today:
        return False
    state["pool_refreshed"] = today
    pool = state["pool"]
    photos = player_photos([int(k) for k in pool["players"] if str(k).isdigit()])
    for key, p in pool["players"].items():
        if str(key).isdigit() and photos.get(int(key)):
            p["photo"] = photos[int(key)]
    by_team, by_id = {}, {}
    for c in Coach.objects.all():
        by_id[f"c{c.pk}"] = c
        if c.team_id:
            by_team.setdefault(c.team_id, c)
    for key, c in pool["coaches"].items():
        # Un coach connu garde son identité ; un « Staff de… » prend le coach de son équipe.
        coach = by_id.get(str(key)) if not str(key).startswith("t") else by_team.get(c.get("team_id"))
        if coach is None:
            continue
        c["name"] = c["ign"] = coach.name
        c["photo"] = _photo(coach)
    return True


def team_choices() -> dict[str, list[dict]]:
    """{ligue: [équipe]} pour l'écran de départ."""
    year = data_year()
    if year is None:
        return {}
    rows = (PlayerSplitStats.objects.filter(split__year=year, team__isnull=False, games__gt=0,
                                            split__league__in=League.objects.filter(major_leagues_q()))
            .values("team_id", "team__name", "team__short_name", "split__league__short_name").distinct())
    out = defaultdict(dict)
    for r in rows:
        out[r["split__league__short_name"] or "?"][r["team_id"]] = {"id": r["team_id"], "name": r["team__name"],
                                                                     "short": r["team__short_name"]}
    order = ["LCK", "LPL", "LEC", "LCS"]
    return {k: sorted(v.values(), key=lambda t: t["name"].lower())
            for k, v in sorted(out.items(), key=lambda kv: (order.index(kv[0]) if kv[0] in order else 9, kv[0]))}


# --------------------------------------------------------------------- Génération
def generate_world(pool: dict, rng: random.Random) -> dict:
    """Effectifs (sans doublon), type, talent et attaques de chaque équipe."""
    teams = list(pool["teams"].values())
    rng.shuffle(teams)
    by_role = {r: [p["id"] for p in pool["players"].values() if p["role"] == r] for r in ROLES5}
    for ids in by_role.values():
        rng.shuffle(ids)
    coaches = list(pool["coaches"])
    rng.shuffle(coaches)
    world = {}
    for t in teams:
        roster = {}
        for role in ROLES5:
            roster[role] = by_role[role].pop() if by_role[role] else None
        roster["Coach"] = coaches.pop() if coaches else None
        typ = rng.choice(R.TYPES)
        moves = R.roll_moveset(rng)
        world[str(t["id"])] = {
            "id": t["id"], "name": t["name"], "short": t["short"], "league": t["league"], "tier": t["tier"],
            "type": typ, "talent": rng.choice(list(R.TALENTS)), "identity": rng.choice(list(R.IDENTITIES)),
            "moves": moves, "learnset": R.roll_learnset(rng, START_LEVEL, moves), "roster": roster,
        }
    free = {r: ids for r, ids in by_role.items()}
    free["Coach"] = coaches
    return {"teams": world, "free": free}


def member_info(state: dict, member_id) -> dict:
    if member_id is None:
        return {"id": None, "ign": "Personne", "base": R.BASE_MIN, "origin": "top", "role": "", "team": "",
                "photo": ""}
    pool = state["pool"]
    key = str(member_id)
    return pool["players"].get(key) or pool["coaches"].get(key) or {"id": member_id, "ign": "?", "base": R.BASE_MIN}


def make_state(pool: dict, team_id: int, seed: str, year: int) -> dict:
    """L'état de départ d'une partie (sans base de données)."""
    rng = random.Random(seed)
    # Chaque partie a ses propres stats : l'estimation tirée des vrais
    # résultats, plus une part de hasard (copie : le pool peut être partagé).
    pool = {**pool,
            "players": {k: {**v, "base": R.jitter_base(rng, v["base"])} for k, v in pool["players"].items()},
            "coaches": {k: {**v, "base": R.jitter_base(rng, v["base"])} for k, v in pool["coaches"].items()}}
    world = generate_world(pool, rng)
    mine = world["teams"][str(team_id)]
    members = {}
    for role in R.MEMBERS:
        pid = mine["roster"][role]
        info = (pool["coaches"].get(pid) if role == "Coach" else pool["players"].get(pid)) or {}
        count, low, high = EVOLUTIONS[info.get("origin", "top")] if role != "Coach" else (0, 0, 0)
        members[role] = {"id": pid, "growth": round(rng.uniform(0.5, 1.6), 2), "item": None, "wins": 0,
                         "evolutions": count, "threshold": rng.randint(low, high) if count else 0,
                         "potential": round(rng.uniform(0.85, 1.15), 3)}
    return {
        "year": year, "n": 0, "pool": {"players": {str(k): v for k, v in pool["players"].items()},
                                       "coaches": pool["coaches"]},
        "world": world, "team": str(team_id), "league": mine["league"],
        "me": {"members": members, "xp": R.xp_for(START_LEVEL), "money": 500, "items": [],
               "moves": [dict(m) for m in mine["moves"]], "type": mine["type"], "talent": mine["talent"],
               "identity": mine["identity"], "learned": 0, "offer": None,
               "learnset": R.schedule_by_matches(random.Random(f"learn:{seed}"), mine["learnset"]),
               "offers": [], "potions": {"potion": 2}, "trades": []},
        "version": STATE_VERSION, "patch": None,
        "stage": 0, "plan": [], "pos": 0, "standings": None, "bracket": None, "match": None, "result": None,
        "history": [], "placements": {}, "score": 0, "done": False,
    }


def migrate(state: dict) -> bool:
    """Met une partie commencée avant les nouveautés à jour : identité de jeu,
    attaques à apprendre, potions, talents retirés. Renvoie True si l'état a
    changé (à enregistrer)."""
    teams = state["world"]["teams"]
    unknown_talent = state["me"].get("talent") not in R.TALENTS or any(
        t.get("talent") not in R.TALENTS for t in teams.values())
    if state.get("version", 1) >= STATE_VERSION and not unknown_talent:
        return False
    rng = random.Random(f"migrate:{state.get('year')}:{state.get('team')}")
    for team in teams.values():
        team.setdefault("identity", rng.choice(list(R.IDENTITIES)))
        team.setdefault("learnset", R.roll_learnset(rng, START_LEVEL, team["moves"]))
        if team.get("talent") not in R.TALENTS:
            team["talent"] = rng.choice(list(R.TALENTS))
    me = state["me"]
    mine = teams[state["team"]]
    me.setdefault("identity", mine["identity"])
    if me.get("talent") not in R.TALENTS:
        me["talent"] = mine["talent"]
    if "learnset" not in me:
        level = team_level_of(state)
        me["learnset"] = R.roll_learnset(rng, int(level), me["moves"])
        me["learned"] = 0
    learned = me.get("learned", 0)
    if any("match" not in x for x in me["learnset"][learned:]):
        # Version 4 : le joueur apprend au fil des matchs, plus au fil des niveaux.
        me["learnset"] = me["learnset"][:learned] + R.schedule_by_matches(
            rng, [{k: v for k, v in x.items() if k != "match"} for x in me["learnset"][learned:]],
            len(state.get("history") or []))
    me.setdefault("offers", [])
    me.setdefault("potions", {"potion": 2})
    state.setdefault("patch", None)
    for move in _all_moves(state):  # les textes de stats passent en multiplicateurs (version 3)
        if move.get("boost"):
            move["boost_text"] = R.boost_text(move["boost"])
        if move.get("drop"):
            move["drop_text"] = R.drop_text(move["drop"])
    state["version"] = STATE_VERSION
    return True


def _all_moves(state: dict):
    """Toutes les attaques d'une partie : les nôtres, celles à apprendre, celles des adversaires."""
    me = state["me"]
    yield from me.get("moves", [])
    yield from (o for o in [me.get("offer"), *me.get("offers", [])] if o)
    yield from (x["move"] for x in me.get("learnset", []))
    for team in state["world"]["teams"].values():
        yield from team.get("moves", [])
        yield from (x["move"] for x in team.get("learnset", []))


def new_run(user, team_id: int, seed: str | None = None) -> KaizoRun:
    """Une nouvelle partie (la partie en cours est abandonnée)."""
    year = data_year()
    if year is None:
        raise GameError("Pas encore de données pour générer une année.")
    pool = build_pool(year)
    if team_id not in pool["teams"]:
        raise GameError("Cette équipe ne joue pas cette année.")
    seed = seed or secrets.token_hex(8)
    state = make_state(pool, team_id, seed, year)
    with transaction.atomic():
        KaizoRun.objects.filter(user=user, status=KaizoRun.Status.ACTIVE).update(status=KaizoRun.Status.ABANDONED)
        run = KaizoRun.objects.create(user=user, seed=seed, team_name=state["world"]["teams"][str(team_id)]["name"],
                                      state=state)
    enter_stage(run)
    run.save()
    return run


def active_run(user) -> KaizoRun | None:
    run = KaizoRun.objects.filter(user=user, status=KaizoRun.Status.ACTIVE).first()
    if run and (migrate(run.state) | refresh_pool(run.state)):
        run.save(update_fields=["state"])
    return run


def rng_for(run: KaizoRun) -> random.Random:
    run.state["n"] = run.state.get("n", 0) + 1
    return random.Random(f"{run.seed}:{run.state['n']}")


# --------------------------------------------------------------------- Camps
def my_level(state: dict, role: str) -> int:
    m = state["me"]["members"][role]
    return R.level_from_xp(state["me"]["xp"] * m["growth"])


def my_side(state: dict, events: dict | None = None) -> dict:
    me = state["me"]
    members = {}
    items = {}
    for role, m in me["members"].items():
        members[role] = {"base": member_info(state, m["id"])["base"], "level": my_level(state, role)}
        if m.get("item"):
            items[role] = m["item"]
    return {"members": members, "items": items, "events": events or {}, "talent": me["talent"],
            "type": me["type"], "moves": me["moves"], "held": me.get("held") or "",
            "identity": me.get("identity") or "", "patch": state.get("patch")}


def moves_at(team: dict, level: float) -> list[dict]:
    """Les 4 attaques d'une équipe adverse à ce niveau : parmi celles de
    départ et celles déjà apprises, les meilleures attaques qui font des
    dégâts et le boost appris le plus récemment."""
    known = list(team["moves"]) + [x["move"] for x in team.get("learnset", []) if x["level"] <= level]
    damaging = [m for m in known if m.get("cat") != "statut"]
    boosts = [m for m in known if m.get("cat") == "statut"]

    def value(m):
        return m["power"] * m["acc"] / 100 * (R.STAB if m["type"] == team["type"] else 1)

    damaging.sort(key=value, reverse=True)
    picked = damaging[:3] + boosts[-1:]
    picked += [m for m in damaging[3:] + boosts[:-1] if m not in picked][:4 - len(picked)]
    return picked[:4]


def stage_progress(state: dict) -> tuple[int, int]:
    """(match n°, nombre de matchs) dans l'étape, pour la courbe des niveaux."""
    kind = current_stage(state)[0]
    if kind == "regular":
        return state["pos"], max(1, len(state["plan"]))
    if kind == "playoffs":
        b = state.get("bracket") or {}
        return b.get("round", 0), 4
    ev = state.get("intl") or {}
    if state["plan"] and state["plan"][state["pos"]].get("group"):
        return state["pos"], 3 + len(ev.get("rounds") or ["SF", "F"])
    return 3 + ev.get("round", 0), 3 + len(ev.get("rounds") or ["SF", "F"])


def opponent_level(state: dict) -> float:
    stage = current_stage(state)
    low, high = LEVELS.get(tuple(stage), (START_LEVEL, START_LEVEL))
    pos, total = stage_progress(state)
    return low + (high - low) * min(1.0, pos / max(1, total - 1))


def level_step(state: dict) -> float:
    stage = current_stage(state)
    low, high = LEVELS.get(tuple(stage), (START_LEVEL, START_LEVEL))
    return (high - low) / max(1, stage_progress(state)[1] - 1)


def opp_side(state: dict, team_key: str, level: float, rng: random.Random, items: list | None = None,
             events: dict | None = None, held: str = "") -> dict:
    team = state["world"]["teams"][team_key]
    stage = current_stage(state)
    # Les grandes équipes ont quelques niveaux d'avance, encore plus aux internationaux.
    intl = bool(stage) and stage[0] == "intl"
    bonus = (INTL_TOP_BONUS if intl else TOP_BONUS) if team["tier"] == "top" else (INTL_BONUS if intl else 0)
    members = {}
    for role in R.MEMBERS:
        members[role] = {"base": member_info(state, team["roster"].get(role))["base"],
                         "level": max(1, min(R.MAX_LEVEL, round(level + bonus + rng.uniform(-2, 2))))}
    item_map = {}
    for item in items or []:
        role = R.ROLE_OF[item["stat"]]
        item_map.setdefault(role, item)
    return {"members": members, "items": item_map, "events": events or {}, "talent": team["talent"],
            "type": team["type"], "moves": moves_at(team, level), "held": held,
            "identity": team.get("identity") or "", "patch": state.get("patch")}


def quick_side(state: dict, team_key: str, level: float) -> dict:
    """Le camp d'une équipe pour les matchs simulés entre IA (sans aléa)."""
    team = state["world"]["teams"][team_key]
    members = {r: {"base": member_info(state, team["roster"].get(r))["base"], "level": level} for r in R.MEMBERS}
    return {"members": members, "items": {}, "events": {}, "talent": team["talent"], "type": team["type"],
            "moves": moves_at(team, level), "identity": team.get("identity") or "", "patch": state.get("patch")}


def win_prob(state: dict, a: str, b: str, level: float, phase: str) -> float:
    sa = R.strength(quick_side(state, a, level), phase)
    sb = R.strength(quick_side(state, b, level), phase)
    return 1 / (1 + math.exp(-(sa - sb) * WIN_PROB_SCALE))


# --------------------------------------------------------------------- Étapes
def current_stage(state: dict):
    return YEAR[state["stage"]] if state["stage"] < len(YEAR) else None


def league_teams(state: dict, league: str | None = None) -> list[str]:
    league = league or state["league"]
    return sorted(k for k, t in state["world"]["teams"].items() if t["league"] == league)


def enter_stage(run: KaizoRun) -> None:
    """Prépare l'étape courante : liste des matchs à jouer."""
    state = run.state
    stage = current_stage(state)
    rng = rng_for(run)
    state["pos"] = 0
    state["plan"] = []
    if stage is None:
        finish(run)
        return
    kind, value = stage
    low = LEVELS.get(tuple(stage), (None,))[0]
    if low:
        # L'intersaison et les entraînements : on n'arrive jamais trop loin derrière.
        state["me"]["xp"] = max(state["me"]["xp"], R.xp_for(low))
    if kind == "regular":
        # Un nouveau patch à chaque split, le même pour toutes les équipes.
        state["patch"] = R.roll_patch(rng, state.get("year") or 2026, value)
        others = [k for k in league_teams(state) if k != state["team"]]
        rng.shuffle(others)
        first = others[:REGULAR_MATCHES]
        rematches = rng.sample(first, min(len(first), REGULAR_MATCHES - len(first)))
        state["plan"] = ([{"opp": k, "bo": BO_REGULAR} for k in first]
                         + [{"opp": k, "bo": BO_REGULAR, "rematch": True} for k in rematches])
        state["standings"] = None
    elif kind == "playoffs":
        standings = regular_standings(state, rng)
        state["standings"] = standings
        size = 6 if len(standings) >= 8 else 4 if len(standings) >= 4 else 2
        seeds = [row["team"] for row in standings[:size]]
        if state["team"] not in seeds:
            state["placements"][f"split{value}"] = standings.index(
                next(r for r in standings if r["team"] == state["team"])) + 1
            state["result"] = {"kind": "skip", "text": f"{rank_text(state)} : pas de playoffs ce split."}
            state["bracket"] = None
            return
        state["bracket"] = {"seeds": seeds, "round": 0, "alive": True,
                            "matches": bracket_new(BRACKETS[size], seeds)}
        level = LEVELS[tuple(stage)][0]
        _plan_bracket_match(state, bracket_next(state, state["bracket"]["matches"], seeds, level, "playoffs", rng))
    elif kind == "intl":
        place = state["placements"].get(f"playoffs{YEAR[state['stage'] - 1][1]}")
        if not place or place > QUALIFY[value]:
            state["result"] = {"kind": "skip", "text": f"Pas qualifié pour {value}."}
            return
        field = intl_field(state, value, rng)
        groups = rng.sample(field, min(3, len(field)))
        state["intl"] = {"field": field, "group": groups, "group_wins": 0, "round": 0, "event": value}
        state["plan"] = [{"opp": k, "bo": BO_GROUPS, "group": True} for k in groups]
    elif kind == "mercato":
        state["mercato"] = mercato_offers(state, rng)


def rank_text(state: dict) -> str:
    rows = state.get("standings") or []
    rank = next((i for i, r in enumerate(rows, 1) if r["team"] == state["team"]), None)
    return f"{rank}e de la saison régulière" if rank else "Saison terminée"


def regular_standings(state: dict, rng: random.Random) -> list[dict]:
    """Le classement de la saison : les matchs du joueur comptent tels quels,
    les autres sont simulés selon la force des équipes."""
    stage = YEAR[state["stage"] - 1]
    level = LEVELS[tuple(stage)][1]
    keys = league_teams(state)
    wins = {k: 0 for k in keys}
    played = {k: 0 for k in keys}
    mine = state["team"]
    my_games = [h for h in state["history"] if h["stage"] == state["stage"] - 1]
    for h in my_games:
        if h["opp"] not in wins:
            continue
        wins[mine if h["won"] else h["opp"]] += 1
        played[mine] += 1
        played[h["opp"]] += 1
    # Les autres matchs, avec autant de revanches en proportion que le joueur.
    others = max(1, len(keys) - 1)
    rematch = max(0.0, min(1.0, len(my_games) / others - 1))
    for i, a in enumerate(keys):
        for b in keys[i + 1:]:
            if mine in (a, b):
                continue
            for _ in range(1 + (rng.random() < rematch)):
                winner = a if rng.random() < win_prob(state, a, b, level, "regular") else b
                wins[winner] += 1
                played[a] += 1
                played[b] += 1
    order = sorted(keys, key=lambda k: (-wins[k] / max(1, played[k]), -wins[k], rng.random()))
    return [{"team": k, "wins": wins[k], "losses": played[k] - wins[k]} for k in order]


#: Les playoffs en double élimination, comme en LEC : une défaite dans le
#: haut de tableau envoie dans le bas, une défaite dans le bas élimine.
UPPER_NEXT = {"UQF": "USF", "USF": "UF", "UF": "GF"}
DROP_TO = {"UQF": "LB1", "USF": "LB2", "UF": "LBF"}
LOWER_NEXT = {"LB1": "LB2", "LB2": "LBF", "LBF": "GF"}
#: La place finale selon le tour perdu (le bas de tableau élimine).
OUT_PLACE = {"LB1": 5, "LB2": 4, "LBF": 3, "GF": 2}


# --------------------------------------------------------------------- Tableaux
#: Les tableaux complets, simulés match après match : (id, tour, source A,
#: source B). Une source : ("s", tête de série), ("w", match) pour son
#: vainqueur, ("l", match) pour son perdant. Les matchs sont dans l'ordre où
#: ils se jouent.
BRACKETS = {
    6: [("UQF1", "UQF", ("s", 3), ("s", 6)), ("UQF2", "UQF", ("s", 4), ("s", 5)),
        ("USF1", "USF", ("s", 1), ("w", "UQF2")), ("USF2", "USF", ("s", 2), ("w", "UQF1")),
        ("LB1a", "LB1", ("l", "USF1"), ("l", "UQF1")), ("LB1b", "LB1", ("l", "USF2"), ("l", "UQF2")),
        ("UF", "UF", ("w", "USF1"), ("w", "USF2")), ("LB2", "LB2", ("w", "LB1a"), ("w", "LB1b")),
        ("LBF", "LBF", ("l", "UF"), ("w", "LB2")), ("GF", "GF", ("w", "UF"), ("w", "LBF"))],
    4: [("USF1", "USF", ("s", 1), ("s", 4)), ("USF2", "USF", ("s", 2), ("s", 3)),
        ("LB1", "LB1", ("l", "USF1"), ("l", "USF2")), ("UF", "UF", ("w", "USF1"), ("w", "USF2")),
        ("LBF", "LBF", ("l", "UF"), ("w", "LB1")), ("GF", "GF", ("w", "UF"), ("w", "LBF"))],
    2: [("GF", "GF", ("s", 1), ("s", 2))],
}
KNOCKOUTS = {
    8: [("QF1", "QF", ("s", 1), ("s", 8)), ("QF2", "QF", ("s", 4), ("s", 5)),
        ("QF3", "QF", ("s", 2), ("s", 7)), ("QF4", "QF", ("s", 3), ("s", 6)),
        ("SF1", "SF", ("w", "QF1"), ("w", "QF2")), ("SF2", "SF", ("w", "QF3"), ("w", "QF4")),
        ("F", "F", ("w", "SF1"), ("w", "SF2"))],
    4: [("SF1", "SF", ("s", 1), ("s", 4)), ("SF2", "SF", ("s", 2), ("s", 3)), ("F", "F", ("w", "SF1"), ("w", "SF2"))],
    2: [("F", "F", ("s", 1), ("s", 2))],
}
#: Les tours qui éliminent (le haut de tableau renvoie dans le bas).
UPPER_CODES = {"UQF", "USF", "UF"}


def bracket_new(spec: list, seeds: list[str]) -> list[dict]:
    return [{"id": mid, "code": code, "src": [list(a), list(b)], "a": None, "b": None, "winner": None, "score": None}
            for mid, code, a, b in spec]


def _bracket_fill(matches: list[dict], seeds: list[str]) -> None:
    by_id = {m["id"]: m for m in matches}
    for m in matches:
        for side, (kind, ref) in zip(("a", "b"), m["src"]):
            if m[side]:
                continue
            if kind == "s":
                m[side] = seeds[ref - 1]
            else:
                src = by_id[ref]
                if src["winner"]:
                    m[side] = src["winner"] if kind == "w" else (src["a"] if src["winner"] == src["b"] else src["b"])


def _bracket_sim(state: dict, m: dict, level: float, phase: str, rng: random.Random) -> None:
    """Un match sans le joueur, en Bo5 : le plus fort passe plus souvent."""
    a_wins = rng.random() < win_prob(state, m["a"], m["b"], level, phase)
    lost_games = rng.choices([0, 1, 2], weights=[35, 40, 25])[0]
    m["winner"] = m["a"] if a_wins else m["b"]
    m["score"] = [3, lost_games] if a_wins else [lost_games, 3]


def bracket_next(state: dict, matches: list[dict], seeds: list[str], level: float, phase: str,
                 rng: random.Random) -> dict | None:
    """Simule le tableau jusqu'au prochain match du joueur ; None s'il n'en a
    plus (le tableau est alors joué jusqu'au bout, pour le graphe)."""
    me = state["team"]
    while True:
        _bracket_fill(matches, seeds)
        ready = [m for m in matches if m["winner"] is None and m["a"] and m["b"]]
        if not ready:
            return None
        mine = next((m for m in ready if me in (m["a"], m["b"])), None)
        if mine:
            return mine
        _bracket_sim(state, ready[0], level, phase, rng)


def _plan_bracket_match(state: dict, m: dict) -> None:
    opp = m["b"] if m["a"] == state["team"] else m["a"]
    state["plan"] = [{"opp": opp, "bo": 5, "round": m["code"], "final": m["code"] in ("GF", "F"),
                      "bracket_id": m["id"]}]
    state["pos"] = 0


def _record_bracket_result(state: dict, matches: list[dict], won: bool, wins: list[int]) -> dict:
    """Le résultat du joueur dans son match du tableau ; renvoie ce match."""
    mid = state["plan"][0].get("bracket_id")
    m = next(x for x in matches if x["id"] == mid)
    me = state["team"]
    opp = m["b"] if m["a"] == me else m["a"]
    m["winner"] = me if won else opp
    m["score"] = list(wins) if m["a"] == me else [wins[1], wins[0]]
    return m


def playoff_out_place(code: str, size: int) -> int:
    return {"LB1": 5 if size == 6 else 4, "LB2": 4, "LBF": 3, "GF": 2}[code]


def plan_playoff_match(state: dict, rng: random.Random) -> None:
    """Le prochain match de playoffs du joueur (les autres sont simulés)."""
    b = state["bracket"]
    seeds = b["seeds"]
    me = state["team"]
    seed = seeds.index(me) + 1
    stage = current_stage(state)
    level = LEVELS[tuple(stage)][0]
    if not b.get("name"):
        b["name"] = "UQF" if len(seeds) == 6 and seed > 2 else "USF"
    name = b["name"]
    out = set(b.get("out", []))
    if name == "UQF":
        opp = seeds[{3: 5, 4: 4, 5: 3, 6: 2}[seed]]
    elif name == "USF" and len(seeds) == 6 and seed <= 2 and not b.get("path"):
        # 1 contre le vainqueur de 4-5, 2 contre celui de 3-6.
        pair = (seeds[3], seeds[4]) if seed == 1 else (seeds[2], seeds[5])
        opp = pair[0] if rng.random() < win_prob(state, pair[0], pair[1], level, "playoffs") else pair[1]
        b.setdefault("out", []).append(pair[1] if opp == pair[0] else pair[0])  # le perdant tombe en bas
    else:
        # L'adversaire sort des matchs simulés : les plus forts passent plus souvent. Plus on avance,
        # plus il est fort (en grande finale, souvent une équipe déjà croisée : la revanche).
        candidates = [s for s in seeds if s != me and s not in out] or [s for s in seeds if s != me]
        weights = [math.exp(R.strength(quick_side(state, s, level), "playoffs") * 2) for s in candidates]
        opp = rng.choices(candidates, weights=weights)[0]
    state["plan"] = [{"opp": opp, "bo": 5, "round": name, "final": name == "GF"}]
    state["pos"] = 0


def intl_field(state: dict, event: str, rng: random.Random) -> list[str]:
    """Les qualifiés des autres ligues : les plus forts de chaque ligue (avec du hasard)."""
    leagues = {t["league"] for t in state["world"]["teams"].values()} - {state["league"]}
    level = LEVELS[("intl", event)][0]
    field = []
    for league in sorted(leagues):
        keys = league_teams(state, league)
        ranked = sorted(keys, key=lambda k: -(R.strength(quick_side(state, k, level)) + rng.gauss(0, 0.25)))
        field += ranked[:PER_LEAGUE[event]]
    # Les autres qualifiés de sa propre ligue.
    own = [k for k in league_teams(state) if k != state["team"]]
    ranked = sorted(own, key=lambda k: -(R.strength(quick_side(state, k, level)) + rng.gauss(0, 0.25)))
    field += ranked[:PER_LEAGUE[event] - 1]
    return field


# --------------------------------------------------------------------- Match
# --------------------------------------------------------------------- Carnet
#: Le carnet de notes, comme dans les mods Kaizo : un + ou un − sur chaque
#: joueur adverse, et quelques mots par équipe, gardés toute l'année pour
#: préparer les revanches.
NOTE_MARKS = ("+", "-")
NOTE_MAX = 200


def _opponent_members(state: dict) -> set[str]:
    mine = state["team"]
    return {str(pid) for key, team in state["world"]["teams"].items() if key != mine
            for pid in team["roster"].values() if pid is not None}


def set_player_note(state: dict, member_id: str, mark: str) -> None:
    if str(member_id) not in _opponent_members(state):
        raise GameError("Ce joueur n'est pas dans une équipe adverse.")
    if mark not in NOTE_MARKS + ("",):
        raise GameError("Note inconnue.")
    players = state.setdefault("notes", {}).setdefault("players", {})
    if mark:
        players[str(member_id)] = mark
    else:
        players.pop(str(member_id), None)


def set_team_note(state: dict, team_key: str, text: str) -> None:
    if team_key not in state["world"]["teams"] or team_key == state["team"]:
        raise GameError("Équipe inconnue.")
    teams = state.setdefault("notes", {}).setdefault("teams", {})
    text = " ".join((text or "").split())[:NOTE_MAX]
    if text:
        teams[team_key] = text
    else:
        teams.pop(team_key, None)


def scouting(state: dict, team_key: str) -> dict:
    """Ce qu'on sait d'un adversaire : effectif avec nos notes, notre note
    sur l'équipe, et le bilan des matchs déjà joués contre elle cette année."""
    team = state["world"]["teams"][team_key]
    notes = state.get("notes") or {}
    marks = notes.get("players") or {}
    roster = []
    for role in R.MEMBERS:
        pid = team["roster"].get(role)
        info = member_info(state, pid)
        roster.append({"role": role, "id": "" if pid is None else str(pid), "ign": info["ign"],
                       "photo": info.get("photo", ""),
                       "mark": marks.get(str(pid), "") if pid is not None else ""})
    played = [h for h in state["history"] if h.get("opp") == team_key]
    return {"key": team_key, "roster": roster, "note": (notes.get("teams") or {}).get(team_key, ""),
            "wins": sum(1 for h in played if h.get("won")), "losses": sum(1 for h in played if not h.get("won")),
            "marks": sum(1 for row in roster if row.get("mark"))}


def next_match(state: dict) -> dict | None:
    if state.get("match") or state.get("result") or state["pos"] >= len(state["plan"]):
        return None
    return state["plan"][state["pos"]]


def opp_held(state: dict, planned: dict, rng: random.Random) -> str:
    """L'objet tenu de l'adversaire, caché : seules les équipes de haut
    niveau en ont, aux internationaux et en finale, et jamais un mauvais."""
    team = state["world"]["teams"][planned["opp"]]
    if team["tier"] != "top" or not (planned.get("final") or current_stage(state)[0] == "intl"):
        return ""
    if rng.random() >= OPP_HELD_CHANCE:
        return ""
    return rng.choice([k for k, v in R.HELD.items() if v["kind"] != "mauvais"])


def opp_items(state: dict, planned: dict, rng: random.Random) -> list[dict]:
    """Les objets de l'adversaire : les équipes de haut niveau en ont 1 ou 2,
    et 6 en finale ; les autres en ont aux internationaux seulement."""
    team = state["world"]["teams"][planned["opp"]]
    progress = state["stage"] / len(YEAR)
    strength = 1 + 0.5 * progress
    kind = current_stage(state)[0]
    if planned.get("final"):
        count = 6 if team["tier"] == "top" else 3
    elif team["tier"] == "top":
        count = rng.randint(1, 2)
    else:
        count = 1 if kind == "intl" else 0
    stats = rng.sample(list(R.STAT_LABELS), min(6, count))
    items = []
    for stat in stats:
        item = R.roll_item(rng, strength)
        name = next((n for n, s in R.ITEMS if s == stat), item["name"])
        items.append({**item, "stat": stat, "name": name})
    return items


def start_match(run: KaizoRun) -> dict:
    state = run.state
    planned = next_match(state)
    if planned is None:
        raise GameError("Pas de match à jouer maintenant.")
    rng = rng_for(run)
    stage = current_stage(state)
    level = opponent_level(state)
    events_me, events_opp = R.roll_events(rng), R.roll_events(rng)
    items = opp_items(state, planned, rng)
    opp = opp_side(state, planned["opp"], level, rng, items, events_opp, opp_held(state, planned, rng))
    me = my_side(state, events_me)
    phase = phase_of(stage)
    state["match"] = {
        "opp": planned["opp"], "bo": planned["bo"], "wins": [0, 0], "phase": phase,
        "me_events": events_me, "opp_side": opp, "manche": R.new_manche(me, opp, phase), "log": [],
        "lost": [False, False], "round": planned.get("round"), "final": planned.get("final", False),
    }
    return state["match"]


def play(run: KaizoRun, move: int, potion: str | None = None) -> dict:
    """Un tour de combat : l'attaque n° move, ou une potion à la place."""
    state = run.state
    match = state.get("match")
    if not match:
        raise GameError("Aucun combat en cours.")
    manche = match["manche"]
    potions = state["me"].setdefault("potions", {})
    if potion:
        if potion not in R.POTIONS or potions.get(potion, 0) <= 0:
            raise GameError("Tu n'as pas cette potion.")
        if (manche.get("potion_used") or [False, False])[0]:
            raise GameError("Une seule potion par manche.")
        if manche["hp"][0] >= manche["max"][0]:
            raise GameError("Tes PV sont déjà au maximum.")
        potions[potion] -= 1
        if not potions[potion]:
            del potions[potion]
        move = 0
    elif not 0 <= move < len(state["me"]["moves"]):
        raise GameError("Attaque inconnue.")
    rng = rng_for(run)
    me = my_side(state, match["me_events"])
    opp = match["opp_side"]
    log = R.play_turn(rng, manche, me, opp, move, match["phase"], potion=potion)
    if any(line.get("event") == "objet" and line["who"] == "opp" for line in log):
        match["opp_held_seen"] = True
    match["log_max"] = list(manche["max"])
    state["last_turn"] = {"log": log, "max": list(manche["max"])}
    if manche["turn"] >= 60 and min(manche["hp"]) > 0:  # garde-fou : le plus de PV restants gagne
        manche["hp"][1 if manche["hp"][0] / manche["max"][0] >= manche["hp"][1] / manche["max"][1] else 0] = 0
    match["log"] = log
    if min(manche["hp"]) <= 0:
        winner = 0 if manche["hp"][1] <= 0 else 1
        match["wins"][winner] += 1
        match["lost"][1 - winner] = True
        match["manche_over"] = "me" if winner == 0 else "opp"
        needed = match["bo"] // 2 + 1
        if max(match["wins"]) >= needed:
            end_match(run, match["wins"][0] > match["wins"][1], rng)
        else:
            match["manche"] = R.new_manche(me, opp, match["phase"], match["lost"])
    else:
        match["manche_over"] = None
    return match


def end_match(run: KaizoRun, won: bool, rng: random.Random) -> None:
    """Récompenses, expérience, évolution, et la suite du calendrier."""
    state = run.state
    match = state["match"]
    stage = current_stage(state)
    phase = phase_of(stage)
    me = state["me"]
    gained = []
    points = POINTS[phase] if won else 0
    state["score"] += points
    held_now = me.get("held") or ""
    money = round(MONEY_BASE[phase] * (1.4 if won else 0.6) * rng.uniform(0.3, 1.8)
                  * R.MONEY_HELD.get(held_now, 1.0))
    me["money"] += money
    item, found, potion = loot(state, rng)
    # Expérience : de quoi suivre la courbe des adversaires en gagnant.
    now = opponent_level(state)
    step = max(0.5, level_step(state))
    before_level = team_level_of(state)
    xp_gain = ((R.xp_for(now + step) - R.xp_for(now)) * (1.4 if won else 0.9) * rng.uniform(0.85, 1.15)
               * R.XP_HELD.get(held_now, 1.0))
    me["xp"] += xp_gain
    if won:
        for role, m in me["members"].items():
            m["wins"] += 1
            evolved = maybe_evolve(state, role, rng)
            if evolved:
                gained.append(evolved)
    # Les attaques apprises aux niveaux atteints (tirées au début de la partie).
    level = team_level_of(state)
    offer = learn_moves(state, level, played=len(state["history"]) + 1)
    opp = state["world"]["teams"][match["opp"]]
    state["history"].append({"stage": state["stage"], "opp": match["opp"], "won": won, "wins": match["wins"],
                             "phase": phase, "points": points, "round": match.get("round") or "",
                             "item": item["name"] if item else "", "held": found or "",
                             "potion": potion or ""})
    state["result"] = {"kind": "match", "won": won, "wins": match["wins"], "opp": opp["name"], "points": points,
                       "money": money, "item": item, "held": found, "potion": potion, "evolutions": gained,
                       "offer": offer, "level": level, "level_before": before_level, "xp": round(xp_gain)}
    state["match"] = None
    advance_after_match(state, won, rng)


def loot(state: dict, rng: random.Random) -> tuple[dict | None, str | None, str | None]:
    """Le butin d'un match, gagné ou perdu : au plus un objet, une fois sur
    trois environ (objet d'équipement, objet tenu ou potion)."""
    me = state["me"]
    if rng.random() >= LOOT_CHANCE:
        return None, None, None
    bag = me.setdefault("bag", [])
    potions = me.setdefault("potions", {})
    weights = dict(LOOT_WEIGHTS)
    if len(bag) >= len(R.HELD):
        weights["held"] = 0
    if sum(potions.values()) >= R.POTION_BAG_MAX:
        weights["potion"] = 0
    kind = rng.choices(list(weights), weights=list(weights.values()))[0]
    progress = state["stage"] / len(YEAR)
    if kind == "held":
        found = rng.choice([k for k in R.HELD if k not in bag])
        bag.append(found)
        return None, found, None
    if kind == "potion":
        potion = R.potion_for_progress(rng, progress)
        potions[potion] = potions.get(potion, 0) + 1
        return None, None, potion
    item = R.roll_item(rng, 1 + progress)
    me["items"].append(item)
    return item, None, None


def _due(entry: dict, level: float, played: int | None) -> bool:
    if "match" in entry and played is not None:
        return entry["match"] <= played
    return entry["level"] <= level


def learn_moves(state: dict, level: float, played: int | None = None) -> dict | None:
    """Les attaques dues (au fil des matchs joués, ou des niveaux pour les
    vieilles parties) rejoignent la file des propositions ; la première est
    proposée tout de suite. Renvoie la nouvelle proposée."""
    me = state["me"]
    learnset = me.get("learnset") or []
    first_new = None
    while me.get("learned", 0) < len(learnset) and _due(learnset[me["learned"]], level, played):
        move = learnset[me["learned"]]["move"]
        me["learned"] = me.get("learned", 0) + 1
        if any(m["name"] == move["name"] for m in me["moves"]):
            continue
        me.setdefault("offers", []).append(move)
        first_new = first_new or move
    if not me.get("offer") and me.get("offers"):
        me["offer"] = me["offers"].pop(0)
    return first_new


def next_learn_level(state: dict) -> int | None:
    me = state["me"]
    learnset = me.get("learnset") or []
    i = me.get("learned", 0)
    return learnset[i]["level"] if i < len(learnset) else None


def next_learn_in(state: dict) -> int | None:
    """Dans combien de matchs la prochaine attaque arrive."""
    me = state["me"]
    learnset = me.get("learnset") or []
    i = me.get("learned", 0)
    if i >= len(learnset) or "match" not in learnset[i]:
        return None
    return max(1, learnset[i]["match"] - len(state["history"]))


def xp_progress(state: dict) -> dict:
    """La barre d'XP : le niveau de base de l'équipe (avant la croissance de
    chaque membre) et l'avancée vers le suivant."""
    xp = state["me"]["xp"]
    level = max(1, int(max(0.0, xp) ** (1 / 3) + 1e-9))
    if level >= R.MAX_LEVEL:
        return {"level": R.MAX_LEVEL, "next": R.MAX_LEVEL, "pct": 100, "have": 0, "need": 0}
    low, high = R.xp_for(level), R.xp_for(level + 1)
    have = max(0.0, xp - low)
    return {"level": level, "next": level + 1, "pct": round(100 * have / (high - low), 1),
            "have": int(have), "need": int(high - low)}


def team_level_of(state: dict) -> float:
    roles = list(state["me"]["members"])
    return sum(my_level(state, r) for r in roles) / len(roles)


def advance_after_match(state: dict, won: bool, rng: random.Random) -> None:
    kind, value = current_stage(state)
    if kind == "regular":
        state["pos"] += 1
        if state["pos"] >= len(state["plan"]):
            state["stage_done"] = True
    elif kind == "playoffs" and (state.get("bracket") or {}).get("matches"):
        b = state["bracket"]
        level = LEVELS[tuple(current_stage(state))][0]
        m = _record_bracket_result(state, b["matches"], won, state["history"][-1]["wins"])
        code = m["code"]
        b.setdefault("path", []).append({"round": code, "opp": state["plan"][0]["opp"], "won": won})
        b["round"] = len(b["path"])
        nxt = bracket_next(state, b["matches"], b["seeds"], level, "playoffs", rng)
        if won and code == "GF":
            state["placements"][f"playoffs{value}"] = 1
            state["stage_done"] = True
            state["result"]["note"] = f"Champions du split {value} !"
        elif not won and code not in UPPER_CODES:
            state["placements"][f"playoffs{value}"] = playoff_out_place(code, len(b["seeds"]))
            state["stage_done"] = True
            state["result"]["note"] = (f"Battus en grande finale : 2e du split {value}." if code == "GF"
                                       else f"Éliminés en {ROUND_LABELS[code]}.")
        else:
            if not won:
                state["result"]["note"] = f"Défaite en {ROUND_LABELS[code]} : direction le tableau bas, encore une chance !"
            _plan_bracket_match(state, nxt)
    elif kind == "playoffs":
        b = state["bracket"]
        opp = state["plan"][0]["opp"]
        # Les parties commencées avant la double élimination : QF/SF/F.
        name = b["name"] = {"QF": "UQF", "SF": "USF", "F": "GF"}.get(b["name"], b["name"])
        b.setdefault("path", []).append({"round": name, "opp": opp, "won": won})
        b["round"] = len(b["path"])
        if won and name == "GF":
            state["placements"][f"playoffs{value}"] = 1
            state["stage_done"] = True
            state["result"]["note"] = f"Champions du split {value} !"
        elif won:
            if name in LOWER_NEXT:
                b.setdefault("out", []).append(opp)  # éliminé par le joueur
            b["name"] = UPPER_NEXT.get(name) or LOWER_NEXT[name]
            plan_playoff_match(state, rng)
        elif name in DROP_TO:
            b["name"] = DROP_TO[name]
            state["result"]["note"] = f"Défaite en {ROUND_LABELS[name]} : direction le tableau bas, encore une chance !"
            plan_playoff_match(state, rng)
        else:
            state["placements"][f"playoffs{value}"] = OUT_PLACE[name]
            state["stage_done"] = True
            state["result"]["note"] = (f"Battus en grande finale : 2e du split {value}." if name == "GF"
                                       else f"Éliminés en {ROUND_LABELS[name]}.")
    elif kind == "intl":
        ev = state["intl"]
        if state["plan"][state["pos"]].get("group"):
            ev["group_wins"] += 1 if won else 0
            state["pos"] += 1
            if state["pos"] >= len(state["plan"]):
                if ev["group_wins"] >= 2:
                    rounds = ["QF", "SF", "F"] if value == "Worlds" else ["SF", "F"]
                    ev["rounds"] = rounds
                    start_intl_knockout(state, rng)
                    state["result"]["note"] = f"Sortie de groupe ({ev['group_wins']} victoires) !"
                else:
                    state["stage_done"] = True
                    state["result"]["note"] = f"Éliminés en phase de groupes ({ev['group_wins']} victoire(s))."
        elif ev.get("matches"):
            level = LEVELS[("intl", value)][1]
            m = _record_bracket_result(state, ev["matches"], won, state["history"][-1]["wins"])
            nxt = bracket_next(state, ev["matches"], ev["seeds"], level, "intl", rng)
            if not won:
                state["stage_done"] = True
                state["result"]["note"] = f"Éliminés en {ROUND_LABELS[m['code']]} de {value}."
            elif m["code"] == "F":
                state["stage_done"] = True
                state["placements"][value] = 1
                state["result"]["note"] = f"Vainqueurs de {value} !"
            else:
                ev["round"] += 1
                _plan_bracket_match(state, nxt)
        else:
            if not won:
                state["stage_done"] = True
                state["result"]["note"] = f"Éliminés en {ROUND_LABELS[ev['rounds'][ev['round']]]} de {value}."
            elif ev["round"] + 1 >= len(ev["rounds"]):
                state["stage_done"] = True
                state["placements"][value] = 1
                state["result"]["note"] = f"Vainqueurs de {value} !"
            else:
                ev["round"] += 1
                plan_intl_knockout(state, rng)


ROUND_LABELS = {"QF": "quart de finale", "SF": "demi-finale", "F": "finale",
                "UQF": "quart de finale", "USF": "demi-finale du haut de tableau", "UF": "finale du haut de tableau",
                "LB1": "premier tour du tableau bas", "LB2": "deuxième tour du tableau bas",
                "LBF": "finale du tableau bas", "GF": "grande finale"}


def start_intl_knockout(state: dict, rng: random.Random) -> None:
    """La phase finale d'un international : 8 équipes (Worlds) ou 4, têtes de
    série selon la force ; les plus fortes du plateau ont plus de chances d'y être."""
    ev = state["intl"]
    size = 8 if ev["rounds"][0] == "QF" else 4
    level = LEVELS[("intl", ev["event"])][1]
    strength = {k: R.strength(quick_side(state, k, level), "intl") for k in ev["field"]}
    pool = [k for k in ev["field"] if k != state["team"]]
    picked = []
    while pool and len(picked) < size - 1:
        k = rng.choices(pool, weights=[math.exp(strength[x] * 2) for x in pool])[0]
        picked.append(k)
        pool.remove(k)
    mine = R.strength(my_side(state), "intl")
    seeds = sorted(picked + [state["team"]], key=lambda k: -(mine if k == state["team"] else strength[k]))
    size = max(k for k in KNOCKOUTS if k <= len(seeds))
    seeds = seeds[:size] if state["team"] in seeds[:size] else seeds[:size - 1] + [state["team"]]
    ev["seeds"] = seeds
    ev["matches"] = bracket_new(KNOCKOUTS[size], seeds)
    _plan_bracket_match(state, bracket_next(state, ev["matches"], seeds, level, "intl", rng))


def plan_intl_knockout(state: dict, rng: random.Random) -> None:
    ev = state["intl"]
    name = ev["rounds"][ev["round"]]
    level = LEVELS[("intl", ev["event"])][1]
    beaten = {h["opp"] for h in state["history"] if h["stage"] == state["stage"]}
    candidates = [k for k in ev["field"] if k not in beaten] or ev["field"]
    weights = [math.exp(R.strength(quick_side(state, k, level), "intl") * (1 + ev["round"])) for k in candidates]
    opp = rng.choices(candidates, weights=weights)[0]
    state["plan"] = [{"opp": opp, "bo": 5, "round": name, "final": name == "F"}]
    state["pos"] = 0


def continue_run(run: KaizoRun) -> None:
    """Après un résultat : on passe au match ou à l'étape suivante."""
    state = run.state
    if state.get("match"):
        raise GameError("Termine d'abord le combat en cours.")
    state["result"] = None
    stage = current_stage(state)
    if stage and stage[0] == "mercato" and state.get("mercato") is not None:
        state["mercato"] = None
        state["stage_done"] = True
    if state.pop("stage_done", False) or (stage and stage[0] in ("playoffs", "intl") and not state["plan"]):
        state["stage"] += 1
        enter_stage(run)


# --------------------------------------------------------------------- Évolution
def maybe_evolve(state: dict, role: str, rng: random.Random) -> dict | None:
    """Un joueur modeste évolue en un joueur d'équipe internationale du même
    poste, après un nombre de victoires tiré au sort."""
    m = state["me"]["members"][role]
    if role == "Coach" or m["evolutions"] <= 0 or m["wins"] < m["threshold"]:
        return None
    candidates = [p for p in state["pool"]["players"].values()
                  if p["role"] == role and p["origin"] == "top" and str(p["id"]) != str(m["id"])]
    if not candidates:
        return None
    new = rng.choice(candidates)
    old = member_info(state, m["id"])
    # Pas de doublon : s'il jouait ailleurs, l'ancien joueur prend sa place.
    for team in state["world"]["teams"].values():
        if team["roster"].get(role) == new["id"]:
            team["roster"][role] = m["id"]
    free = state["world"]["free"].get(role, [])
    if new["id"] in free:
        free.remove(new["id"])
        free.append(m["id"])
    m["id"] = new["id"]
    m["evolutions"] -= 1
    m["wins"] = 0
    count, low, high = EVOLUTIONS["minor" if m["evolutions"] else "top"]
    m["threshold"] = rng.randint(low, high) if m["evolutions"] else 0
    return {"role": role, "from": old["ign"], "to": new["ign"]}


# --------------------------------------------------------------------- Mercato
def price(base: float) -> int:
    return int(round(PRICE_FACTOR * (base / 10) ** 2, -1))


def mercato_offers(state: dict, rng: random.Random) -> list[dict]:
    pool = []
    for role, ids in state["world"]["free"].items():
        pool += [(role, i) for i in ids]
    picks = rng.sample(pool, min(MERCATO_OFFERS, len(pool)))
    out = []
    for role, pid in picks:
        info = member_info(state, pid)
        out.append({"role": role, "id": pid, "ign": info["ign"], "price": price(info["base"]),
                    "potential": potential_range(info["base"], 1.0, rng.uniform(0.85, 1.15), role)})
    return out


def buy(run: KaizoRun, index: int) -> dict:
    state = run.state
    offers = state.get("mercato") or []
    if not 0 <= index < len(offers):
        raise GameError("Offre inconnue.")
    stage = current_stage(state)
    if stage[1] in state["me"]["trades"]:
        raise GameError("Un seul échange par split.")
    offer = offers[index]
    me = state["me"]
    if me["money"] < offer["price"]:
        raise GameError("Pas assez d'argent pour ce joueur.")
    rng = rng_for(run)
    role = offer["role"]
    old = me["members"][role]
    free = state["world"]["free"][role]
    free.remove(offer["id"])
    free.append(old["id"])
    info = member_info(state, offer["id"])
    count, low, high = EVOLUTIONS[info.get("origin", "top")] if role != "Coach" else (0, 0, 0)
    me["members"][role] = {"id": offer["id"], "growth": round(rng.uniform(0.5, 1.6), 2), "item": old.get("item"),
                           "wins": 0, "evolutions": count, "threshold": rng.randint(low, high) if count else 0,
                           "potential": round(rng.uniform(0.85, 1.15), 3)}
    me["money"] -= offer["price"]
    me["trades"].append(stage[1])
    state["mercato"] = None
    state["stage_done"] = True
    continue_run(run)
    return offer


# --------------------------------------------------------------------- Objets et attaques
def equip(run: KaizoRun, index: int, role: str) -> None:
    me = run.state["me"]
    if role not in me["members"] or not 0 <= index < len(me["items"]):
        raise GameError("Objet ou poste inconnu.")
    if run.state.get("match"):
        raise GameError("Pas pendant un combat.")
    item = me["items"].pop(index)
    if me["members"][role].get("item"):
        me["items"].append(me["members"][role]["item"])
    me["members"][role]["item"] = item


#: La version de Data Dragon pour les icônes, si la Faille n'a rien importé.
DDRAGON_FALLBACK = "16.24.1"


def lol_icon_urls(ids) -> dict:
    """{id d'objet de LoL: URL de son icône} : la copie locale de la Faille
    si elle existe, sinon Data Dragon."""
    from esport.storage import game_storage

    from .models import FailleData

    rows = {row.key: row for row in FailleData.objects.filter(key__in=["items", "images"])}
    version = getattr(rows.get("items"), "version", "") or DDRAGON_FALLBACK
    images = getattr(rows.get("images"), "data", None) or {}
    return {lol: (game_storage().url(images[f"item:{lol}"]) if images.get(f"item:{lol}") else
                  f"https://ddragon.leagueoflegends.com/cdn/{version}/img/item/{lol}.png") for lol in set(ids)}


def held_catalog() -> dict:
    """Les objets tenus, avec l'icône de leur objet de LoL."""
    icons = lol_icon_urls(h["lol"] for h in R.HELD.values())
    return {key: {**item, "id": key, "icon": icons[item["lol"]]} for key, item in R.HELD.items()}


def shop_open(state: dict) -> bool:
    """La boutique s'ouvre après chaque match, tant que le résultat est affiché."""
    return bool(state.get("result") and state["result"].get("kind") == "match")


def buy_potion(run: KaizoRun, key: str) -> None:
    """Achète un soin à la boutique d'après-match."""
    state = run.state
    me = state["me"]
    if not shop_open(state):
        raise GameError("La boutique n'ouvre qu'après un match.")
    if key not in R.POTION_PRICES:
        raise GameError("Ce soin n'est pas en vente.")
    potions = me.setdefault("potions", {})
    if sum(potions.values()) >= R.POTION_BAG_MAX:
        raise GameError(f"Ton sac est plein ({R.POTION_BAG_MAX} soins au plus).")
    price = R.POTION_PRICES[key]
    if me["money"] < price:
        raise GameError("Pas assez d'argent.")
    me["money"] -= price
    potions[key] = potions.get(key, 0) + 1
    run.state = state


def potion_catalog() -> dict:
    """Les potions, avec l'icône de leur objet de LoL."""
    icons = lol_icon_urls(p["lol"] for p in R.POTIONS.values())
    return {key: {**p, "id": key, "icon": icons[p["lol"]]} for key, p in R.POTIONS.items()}


def item_icons() -> dict:
    """{stat: URL} : l'icône des objets d'équipement, selon leur stat."""
    icons = lol_icon_urls(R.ITEM_ICON.values())
    return {stat: icons[lol] for stat, lol in R.ITEM_ICON.items()}


def hold(run: KaizoRun, item: str) -> None:
    """L'objet tenu par l'équipe (un parmi ceux trouvés), ou aucun."""
    me = run.state["me"]
    if run.state.get("match"):
        raise GameError("Pas pendant un combat.")
    if item and item not in me.get("bag", []):
        raise GameError("Tu n'as pas cet objet.")
    me["held"] = item or ""


def answer_offer(run: KaizoRun, replace: int | None) -> None:
    me = run.state["me"]
    offer = me.get("offer")
    if not offer:
        raise GameError("Aucune attaque proposée.")
    if replace is not None:
        if not 0 <= replace < len(me["moves"]):
            raise GameError("Attaque inconnue.")
        me["moves"][replace] = offer
    # La suivante de la file, s'il y en a une.
    offers = me.setdefault("offers", [])
    me["offer"] = offers.pop(0) if offers else None


# --------------------------------------------------------------------- Fiche
def potential_range(base: float, growth: float, noise: float, role: str) -> list[int]:
    """L'estimation de la stat en fin d'année (niveau final probable),
    sous forme de fourchette : un indice, jamais une certitude."""
    stat = R.STAT_OF[role]
    final_level = R.level_from_xp(R.xp_for(LEVELS[("intl", "Worlds")][1]) * growth)
    value = R.stat_value(stat, base, final_level) * noise
    return [max(1, int(R.cap_stat(value * 0.85))), int(R.cap_stat(value * 1.15)) + 1]


def team_sheet(state: dict) -> list[dict]:
    me = state["me"]
    identity = R.identity_info(me.get("identity") or "")
    out = []
    for role in R.MEMBERS:
        m = me["members"][role]
        info = member_info(state, m["id"])
        level = my_level(state, role)
        stat = R.STAT_OF[role]
        value = R.stat_value(stat, info["base"], level)
        if m.get("item") and m["item"]["stat"] == stat:
            value = value * (1 + m["item"]["pct"] / 100)
        # L'identité de jeu compte dans la valeur affichée : c'est la stat réelle.
        nature = "+" if stat == identity["up"] else "-" if stat == identity["down"] else ""
        value *= 1 + (R.IDENTITY_PCT / 100 if nature == "+" else -R.IDENTITY_PCT / 100 if nature == "-" else 0)
        # Les talents qui doublent ou divisent une stat comptent aussi.
        talent_x = R.TALENT_STATS.get(me.get("talent") or "", {}).get(stat, 1)
        value *= talent_x
        mult = talent_x * (1 + (R.IDENTITY_PCT / 100 if nature == "+" else -R.IDENTITY_PCT / 100 if nature == "-" else 0))
        value = int(R.cap_stat(value))
        pot = potential_range(info["base"], m["growth"], m.get("potential", 1.0), role)
        if mult != 1:  # la fourchette de fin d'année avec identité et talent
            pot = [max(1, int(R.cap_stat(pot[0] * mult))), int(R.cap_stat(pot[1] * mult)) + 1]
        out.append({"role": role, "stat": stat, "stat_label": R.STAT_LABELS[stat], "ign": info["ign"],
                    "team": info.get("team", ""), "photo": info.get("photo", ""), "level": level,
                    "value": value, "nature": nature, "stat_short": R.STAT_SHORT[stat],
                    "talent_x": "" if talent_x == 1 else f"×{talent_x:g}".replace(".", ","),
                    "talent_up": talent_x > 1,
                    "growth": m["growth"], "item": m.get("item"),
                    "potential": pot,
                    # Barres sur l'échelle 0–255 : la valeur et la fourchette de fin d'année.
                    "bar": {"value": round(100 * value / R.STAT_CAP, 1),
                            "pot_left": round(100 * pot[0] / R.STAT_CAP, 1),
                            "pot_width": round(100 * max(1, min(pot[1], R.STAT_CAP) - pot[0]) / R.STAT_CAP, 1)},
                    "evolutions": m["evolutions"], "wins": m["wins"], "threshold": m["threshold"],
                    "origin": info.get("origin", "")})
    return out


def history_rows(state: dict, held: dict | None = None) -> list[dict]:
    """L'historique de l'année, du plus récent au plus ancien, par étape."""
    held = held or {}
    groups = []
    for h in state["history"]:
        stage = YEAR[h["stage"]] if h["stage"] < len(YEAR) else None
        label = stage_label(stage) if stage else ""
        if not groups or groups[-1]["stage"] != h["stage"]:
            groups.append({"stage": h["stage"], "label": label, "rows": [], "wins": 0, "losses": 0, "points": 0})
        g = groups[-1]
        team = state["world"]["teams"].get(h["opp"], {})
        g["rows"].append({"opp": team.get("name", "?"), "short": team.get("short", ""), "won": h["won"],
                          "wins": h["wins"], "points": h["points"], "round": ROUND_LABELS.get(h.get("round") or "", ""),
                          "item": h.get("item", ""), "held": held.get(h.get("held") or "")})
        g["wins" if h["won"] else "losses"] += 1
        g["points"] += h["points"]
    for g in groups:
        g["rows"].reverse()
    groups.reverse()
    return groups


def snapshot(state: dict) -> dict:
    me = state["me"]
    return {"members": team_sheet(state), "type": me["type"], "talent": me["talent"], "moves": me["moves"],
            "items": me["items"], "placements": state["placements"], "league": state["league"]}


# --------------------------------------------------------------------- Fin
def finish(run: KaizoRun) -> None:
    state = run.state
    state["done"] = True
    run.status = KaizoRun.Status.FINISHED
    run.score = state["score"]
    if getattr(run, "simulated", False):
        return
    best = KaizoRecord.objects.filter(user=run.user).first()
    if best is None or run.score > best.score:
        KaizoRecord.objects.update_or_create(user=run.user, defaults={
            "score": run.score, "team_name": run.team_name, "summary": summary(state), "snapshot": snapshot(state),
            "achieved_at": timezone.now()})


def summary(state: dict) -> str:
    p = state["placements"]
    if p.get("Worlds") == 1:
        return "Champions du monde"
    titles = [k for k, v in p.items() if v == 1]
    if titles:
        return f"{len(titles)} titre(s)"
    best = min((v for k, v in p.items() if k.startswith("playoffs")), default=None)
    return f"Meilleure place en playoffs : {best}e" if best else "Pas de playoffs"


def leaderboard(limit: int = 50):
    return KaizoRecord.objects.select_related("user").order_by("-score", "achieved_at")[:limit]


def give_up(run: KaizoRun) -> None:
    """Abandonner la partie : son score compte quand même s'il bat le record."""
    finish(run)
