"""Le mode Kaizo : les règles pures (sans base de données).

Une équipe = un « Pokémon » : 5 joueurs et 1 coach donnent ses 6 stats
(PV : coach, Attaque : Bot, Attaque spéciale : Mid, Défense : Top,
Défense spéciale : Support, Vitesse : Jungle). Elle a un type, un talent et
4 attaques. Les combats reprennent ceux de Pokémon : tour par tour, le plus
rapide frappe d'abord, formule de dégâts de Pokémon, STAB ×1,5, table des
types, aléa 0,85–1, coups critiques.

Tout l'aléatoire passe par un random.Random fourni : une partie se rejoue
à l'identique avec la même graine.
"""
from __future__ import annotations

import math
import random

# --------------------------------------------------------------------- Stats
#: Poste → stat de combat.
STAT_OF = {"Coach": "hp", "Bot": "atk", "Mid": "spa", "Top": "def", "Support": "spd", "Jungle": "spe"}
ROLE_OF = {v: k for k, v in STAT_OF.items()}
STAT_LABELS = {"hp": "PV", "atk": "Attaque", "spa": "Attaque spéciale", "def": "Défense",
               "spd": "Défense spéciale", "spe": "Vitesse"}
MEMBERS = ["Top", "Jungle", "Mid", "Bot", "Support", "Coach"]
BASE_MIN, BASE_MAX = 10, 200
MAX_LEVEL = 100


def base_from_rank(rank: int, count: int) -> int:
    """Le rang d'un joueur parmi ceux de son poste (0 = le meilleur) donne
    sa stat de base, de 200 à 10 : les écarts réels sont très étirés."""
    if count <= 1:
        return (BASE_MIN + BASE_MAX) // 2
    share = 1 - rank / (count - 1)
    return round(BASE_MIN + (BASE_MAX - BASE_MIN) * share)


def stat_value(stat: str, base: float, level: float) -> int:
    """La stat réelle (formule de Pokémon, sans IV ni EV)."""
    level = max(1, min(MAX_LEVEL, level))
    if stat == "hp":
        return int(2 * base * level / 100) + int(level) + 10
    return int(2 * base * level / 100) + 5


def level_from_xp(xp: float) -> int:
    """Courbe « moyenne » de Pokémon : il faut niveau³ points d'expérience."""
    return max(1, min(MAX_LEVEL, int(round(max(0.0, xp) ** (1 / 3)))))


def xp_for(level: float) -> float:
    return level ** 3


# --------------------------------------------------------------------- Types
TYPES = ["Agressif", "Macro", "Mental", "Mécanique", "Défensif"]
TYPE_COLORS = {"Agressif": "#e5484d", "Macro": "#3fa7d6", "Mental": "#a27cf0", "Mécanique": "#f0b429",
               "Défensif": "#52b788"}


def type_multiplier(attack_type: str, defender_type: str) -> float:
    """Cycle : chaque type bat le suivant (×2) et perd contre le précédent (×0,5)."""
    a, d = TYPES.index(attack_type), TYPES.index(defender_type)
    if (a + 1) % len(TYPES) == d:
        return 2.0
    if (a - 1) % len(TYPES) == d:
        return 0.5
    return 1.0


# --------------------------------------------------------------------- Talents
TALENTS = {
    "saison": {"name": "Machine de saison", "text": "+5 % à toutes les stats en saison régulière."},
    "playoffs": {"name": "Joueurs de playoffs", "text": "+8 % en playoffs, −3 % en saison régulière."},
    "inter": {"name": "Habitués de l'international", "text": "+6 % à toutes les stats aux internationaux."},
    "premier_sang": {"name": "Premier sang", "text": "La première attaque de chaque manche frappe ×1,3."},
    "remontada": {"name": "Remontada", "text": "+15 % d'attaque et d'attaque spéciale sous 25 % de PV."},
    "tilt": {"name": "Tilt", "text": "−10 % de défenses après avoir perdu une manche du match."},
    "bunker": {"name": "Bunker", "text": "+10 % de défense et de défense spéciale."},
    "eclair": {"name": "Éclair", "text": "+15 % de vitesse."},
    "verre": {"name": "Canon de verre", "text": "+12 % d'attaque et d'attaque spéciale, −10 % de défenses."},
    "clutch": {"name": "Clutch", "text": "Coups critiques deux fois plus fréquents (12 %)."},
    "regulier": {"name": "Régularité", "text": "Les dégâts varient de 0,95 à 1 au lieu de 0,85 à 1."},
    "sniper": {"name": "Sniper", "text": "+10 points de précision sur toutes les attaques."},
}


def talent_mods(talent: str, phase: str, hp_ratio: float = 1.0, lost_manche: bool = False) -> dict:
    """{stat: multiplicateur} du talent dans cette situation."""
    m = {s: 1.0 for s in STAT_LABELS}

    def all_(x):
        for s in m:
            m[s] *= x

    if talent == "saison":
        all_(1.05 if phase == "regular" else 1.0)
    elif talent == "playoffs":
        all_(1.08 if phase == "playoffs" else 0.97 if phase == "regular" else 1.0)
    elif talent == "inter":
        all_(1.06 if phase == "intl" else 1.0)
    elif talent == "remontada" and hp_ratio < 0.25:
        m["atk"] *= 1.15
        m["spa"] *= 1.15
    elif talent == "tilt" and lost_manche:
        m["def"] *= 0.9
        m["spd"] *= 0.9
    elif talent == "bunker":
        m["def"] *= 1.1
        m["spd"] *= 1.1
    elif talent == "eclair":
        m["spe"] *= 1.15
    elif talent == "verre":
        m["atk"] *= 1.12
        m["spa"] *= 1.12
        m["def"] *= 0.9
        m["spd"] *= 0.9
    return m


# --------------------------------------------------------------------- Attaques
#: (nom, type, catégorie) — la puissance (40–120) et la précision (50–100 %)
#: sont tirées pour chaque équipe.
ATTACKS = [
    ("Dive tour", "Agressif", "physique"), ("Invade niveau 1", "Agressif", "physique"),
    ("All-in niveau 2", "Agressif", "physique"), ("Engage à 5", "Agressif", "spéciale"),
    ("Snowball", "Agressif", "spéciale"), ("Gank en boucle", "Agressif", "physique"),
    ("Pression de lane", "Agressif", "spéciale"), ("Fight au drake", "Agressif", "physique"),
    ("Contrôle de vision", "Macro", "spéciale"), ("Split push", "Macro", "physique"),
    ("Rotation parfaite", "Macro", "spéciale"), ("Setup du Baron", "Macro", "spéciale"),
    ("Swap de lanes", "Macro", "physique"), ("Prise de tours", "Macro", "physique"),
    ("Cross map", "Macro", "spéciale"), ("Contrôle des objectifs", "Macro", "physique"),
    ("Mental d'acier", "Mental", "spéciale"), ("Trash talk", "Mental", "spéciale"),
    ("Shotcall calme", "Mental", "spéciale"), ("Ignorer le tilt", "Mental", "physique"),
    ("Coup de pression", "Mental", "physique"), ("Mind game", "Mental", "spéciale"),
    ("Pause tactique", "Mental", "spéciale"), ("Confiance aveugle", "Mental", "physique"),
    ("Outplay", "Mécanique", "physique"), ("Flash agressif", "Mécanique", "physique"),
    ("Kite parfait", "Mécanique", "physique"), ("Skillshot impossible", "Mécanique", "spéciale"),
    ("Animation cancel", "Mécanique", "physique"), ("Pentakill", "Mécanique", "spéciale"),
    ("Insec", "Mécanique", "physique"), ("Combo one-shot", "Mécanique", "spéciale"),
    ("Turtle", "Défensif", "spéciale"), ("Peel", "Défensif", "physique"),
    ("Clear de vague", "Défensif", "spéciale"), ("Défense de base", "Défensif", "physique"),
    ("Zhonya au bon moment", "Défensif", "spéciale"), ("Disengage", "Défensif", "physique"),
    ("Jouer pour la late", "Défensif", "spéciale"), ("Ward défensive", "Défensif", "physique"),
]
POWER_MIN, POWER_MAX = 40, 120
ACC_MIN, ACC_MAX = 50, 100


def roll_attack(rng: random.Random, exclude: set[str] = frozenset(), team_type: str | None = None,
                same_type_chance: float = 0.5, same_type: bool | None = None) -> dict:
    """Une attaque tirée au sort, avec sa puissance et sa précision.
    same_type force (True) ou exclut (False) le type de l'équipe ; sinon il
    sort avec la probabilité same_type_chance."""
    pool = [a for a in ATTACKS if a[0] not in exclude]
    if team_type:
        if same_type is None:
            same_type = rng.random() < same_type_chance
        typed = [a for a in pool if (a[1] == team_type) == same_type]
        pool = typed or pool
    name, typ, cat = rng.choice(pool)
    return {"name": name, "type": typ, "cat": cat,
            "power": rng.randrange(POWER_MIN, POWER_MAX + 1, 5), "acc": rng.randrange(ACC_MIN, ACC_MAX + 1, 5)}


def roll_moveset(rng: random.Random, team_type: str) -> list[dict]:
    """Quatre attaques : deux du type de l'équipe, deux d'autres types."""
    moves, names = [], set()
    for same in (True, True, False, False):
        m = roll_attack(rng, names, team_type, same_type=same)
        moves.append(m)
        names.add(m["name"])
    rng.shuffle(moves)
    return moves


# Les stats de base varient d'une partie à l'autre autour de l'estimation
# tirée des résultats réels : ±20 % environ.
BASE_SPREAD = 0.2


def jitter_base(rng: random.Random, base: float) -> int:
    return max(BASE_MIN, min(BASE_MAX, round(base * rng.uniform(1 - BASE_SPREAD, 1 + BASE_SPREAD))))


# --------------------------------------------------------------------- Objets
ITEMS = [
    ("Souris gaming", "atk"), ("Clavier mécanique", "spa"), ("Casque antibruit", "spd"),
    ("Chaise ergonomique", "def"), ("Boisson énergisante", "spe"), ("Carnet de stratégie", "hp"),
    ("Écran 360 Hz", "spe"), ("Tapis XXL", "atk"), ("Coach mental", "spd"), ("Bootcamp en Corée", "spa"),
    ("Kiné d'équipe", "def"), ("Analyste vidéo", "hp"),
]


def roll_item(rng: random.Random, strength: float = 1.0) -> dict:
    """Un objet : +X % à une stat (X de 5 à 25 %, plus fort avec strength)."""
    name, stat = rng.choice(ITEMS)
    pct = round(min(40, rng.randint(5, 25) * strength))
    return {"name": name, "stat": stat, "pct": pct}


# --------------------------------------------------------------------- Événements
EVENTS = [
    ("Malade", -20), ("Nuit blanche", -10), ("En feu en solo queue", 15), ("Nouveau patch maîtrisé", 10),
    ("Tilté par les réseaux sociaux", -15), ("Retour de vacances", -5), ("Champion signature au meta", 12),
]
EVENT_CHANCE = 0.15


def roll_events(rng: random.Random) -> dict:
    """{poste: [nom, %]} pour ce match."""
    out = {}
    for member in MEMBERS:
        if rng.random() < EVENT_CHANCE:
            name, pct = rng.choice(EVENTS)
            out[member] = [name, pct]
    return out


# --------------------------------------------------------------------- Combat
CRIT_CHANCE = 0.06
CRIT_MULT = 1.5
STAB = 1.5


def battle_stats(side: dict, phase: str, hp_ratio: float = 1.0, lost_manche: bool = False) -> dict:
    """Les 6 stats d'un camp pour ce combat : niveau de chaque membre,
    objets, événements et talent.

    side : {"members": {poste: {"base", "level"}}, "items": {poste: objet},
            "events": {poste: [nom, %]}, "talent"}"""
    out = {}
    talent = talent_mods(side.get("talent", ""), phase, hp_ratio, lost_manche)
    for member, info in side["members"].items():
        stat = STAT_OF[member]
        value = stat_value(stat, info["base"], info["level"])
        item = (side.get("items") or {}).get(member)
        if item and item["stat"] == stat:
            value *= 1 + item["pct"] / 100
        event = (side.get("events") or {}).get(member)
        if event:
            value *= 1 + event[1] / 100
        out[stat] = max(1, value * talent[stat])
    return out


def team_level(side: dict) -> float:
    levels = [m["level"] for m in side["members"].values()]
    return sum(levels) / len(levels)


def damage(rng: random.Random, attacker: dict, defender: dict, move: dict, phase: str, *, first_strike=False,
           hp_ratio=1.0, lost_manche=False, crit_roll=None) -> dict:
    """Une attaque : {"hit", "dmg", "crit", "eff", "stab"}."""
    a_stats = battle_stats(attacker, phase, hp_ratio, lost_manche)
    d_stats = battle_stats(defender, phase, 1.0, defender.get("lost_manche", False))
    acc = move["acc"] + (10 if attacker.get("talent") == "sniper" else 0)
    if rng.random() * 100 >= acc:
        return {"hit": False, "dmg": 0, "crit": False, "eff": 1.0, "stab": False}
    physical = move["cat"] == "physique"
    a = a_stats["atk" if physical else "spa"]
    d = d_stats["def" if physical else "spd"]
    level = team_level(attacker)
    base = ((2 * level / 5 + 2) * move["power"] * a / d) / 50 + 2
    stab = move["type"] == attacker.get("type")
    eff = type_multiplier(move["type"], defender.get("type"))
    low = 0.95 if attacker.get("talent") == "regulier" else 0.85
    chance = CRIT_CHANCE * (2 if attacker.get("talent") == "clutch" else 1)
    crit = (rng.random() < chance) if crit_roll is None else crit_roll
    value = base * (STAB if stab else 1) * eff * rng.uniform(low, 1.0) * (CRIT_MULT if crit else 1)
    if first_strike and attacker.get("talent") == "premier_sang":
        value *= 1.3
    return {"hit": True, "dmg": max(1, int(value)), "crit": crit, "eff": eff, "stab": stab}


def choose_attack(rng: random.Random, attacker: dict, defender: dict, phase: str, noise: float = 0.35) -> int:
    """L'IA : l'attaque aux meilleurs dégâts attendus (puissance × précision
    × STAB × type × rapport des stats), avec une part de hasard."""
    a_stats = battle_stats(attacker, phase)
    d_stats = battle_stats(defender, phase)
    best, best_value = 0, -1.0
    for i, move in enumerate(attacker["moves"]):
        physical = move["cat"] == "physique"
        ratio = a_stats["atk" if physical else "spa"] / d_stats["def" if physical else "spd"]
        value = (move["power"] * move["acc"] / 100 * ratio * type_multiplier(move["type"], defender["type"])
                 * (STAB if move["type"] == attacker["type"] else 1))
        value *= 1 + rng.uniform(-noise, noise)
        if value > best_value:
            best, best_value = i, value
    return best


def max_hp(side: dict, phase: str) -> int:
    return int(battle_stats(side, phase)["hp"])


def play_turn(rng: random.Random, manche: dict, me: dict, opp: dict, my_move: int, phase: str) -> list[dict]:
    """Un tour : les deux équipes attaquent, la plus rapide d'abord (égalité :
    pile ou face). manche : {"hp": [moi, adversaire], "max": [...], "turn",
    "first": [bool, bool], "lost": [bool, bool]}. Renvoie le journal."""
    opp_move = choose_attack(rng, opp, me, phase)
    speed_me = battle_stats(me, phase, manche["hp"][0] / manche["max"][0], manche["lost"][0])["spe"]
    speed_opp = battle_stats(opp, phase, manche["hp"][1] / manche["max"][1], manche["lost"][1])["spe"]
    order = [0, 1] if speed_me > speed_opp or (speed_me == speed_opp and rng.random() < 0.5) else [1, 0]
    sides = [me, opp]
    moves = [me["moves"][my_move], opp["moves"][opp_move]]
    log = []
    for who in order:
        target = 1 - who
        if manche["hp"][who] <= 0 or manche["hp"][target] <= 0:
            break
        attacker = dict(sides[who], lost_manche=manche["lost"][who])
        defender = dict(sides[target], lost_manche=manche["lost"][target])
        result = damage(rng, attacker, defender, moves[who], phase, first_strike=not manche["first"][who],
                        hp_ratio=manche["hp"][who] / manche["max"][who], lost_manche=manche["lost"][who])
        manche["first"][who] = True
        manche["hp"][target] = max(0, manche["hp"][target] - result["dmg"])
        log.append({"who": "me" if who == 0 else "opp", "move": moves[who]["name"], "type": moves[who]["type"],
                    **result, "hp": list(manche["hp"])})
    manche["turn"] += 1
    return log


def new_manche(me: dict, opp: dict, phase: str, lost=(False, False)) -> dict:
    hp = [max_hp(me, phase), max_hp(opp, phase)]
    return {"hp": list(hp), "max": list(hp), "turn": 0, "first": [False, False], "lost": list(lost)}


def auto_battle(rng: random.Random, me: dict, opp: dict, phase: str, wins_needed: int, max_turns: int = 60) -> bool:
    """Un match entier joué par l'IA des deux côtés (simulateur, tests)."""
    wins = [0, 0]
    lost = [False, False]
    while max(wins) < wins_needed:
        manche = new_manche(me, opp, phase, lost)
        while min(manche["hp"]) > 0 and manche["turn"] < max_turns:
            play_turn(rng, manche, me, opp, choose_attack(rng, me, opp, phase), phase)
        winner = 0 if manche["hp"][1] <= 0 or manche["hp"][0] > manche["hp"][1] else 1
        wins[winner] += 1
        lost[1 - winner] = True
    return wins[0] > wins[1]


def strength(side: dict, phase: str = "regular") -> float:
    """Une estimation de la force d'un camp (classements simulés entre IA)."""
    s = battle_stats(side, phase)
    power = max(m["power"] * m["acc"] / 100 for m in side["moves"])
    return math.log(s["hp"]) + 0.5 * math.log(max(s["atk"], s["spa"])) + 0.25 * math.log(s["def"] * s["spd"]) \
        + 0.2 * math.log(s["spe"]) + 0.3 * math.log(power)
