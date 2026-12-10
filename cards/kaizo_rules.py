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

#: Les icônes des postes, celles du client de LoL (Community Dragon). LoL n'en
#: a pas pour le coach : un micro-casque, dessiné dans le même style.
COACH_ICON = ("data:image/svg+xml,"
              "%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32' fill='none' stroke='%23c8c3b4' "
              "stroke-width='2.4' stroke-linecap='round' stroke-linejoin='round'%3E"
              "%3Cpath d='M6 17v-2a10 10 0 0 1 20 0v2'/%3E"
              "%3Crect x='4' y='16' width='6' height='9' rx='2' fill='%23c8c3b4'/%3E"
              "%3Crect x='22' y='16' width='6' height='9' rx='2' fill='%23c8c3b4'/%3E"
              "%3Cpath d='M25 25c0 3-3 4-7 4'/%3E%3Crect x='14' y='27.4' width='5' height='3.2' rx='1.6' "
              "fill='%23c8c3b4' stroke='none'/%3E%3C/svg%3E")
ROLE_ICON_URL = ("https://raw.communitydragon.org/latest/plugins/rcp-fe-lol-clash/global/default/assets/images/"
                 "position-selector/positions/icon-position-{}.png")
ROLE_ICONS = {role: ROLE_ICON_URL.format(key) for role, key in
              {"Top": "top", "Jungle": "jungle", "Mid": "middle", "Bot": "bottom", "Support": "utility",
               }.items()} | {"Coach": COACH_ICON}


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
#: La puissance des attaques : une grande plage, mais les valeurs basses
#: sont les plus fréquentes (loi triangulaire autour de POWER_MODE).
POWER_MIN, POWER_MAX, POWER_MODE = 10, 150, 40


def roll_power(rng: random.Random) -> int:
    return 5 * round(rng.triangular(POWER_MIN, POWER_MAX, POWER_MODE) / 5)
ACC_MIN, ACC_MAX = 50, 100

# --------------------------------------------------------------------- Effets secondaires
#: Les statuts de Pokémon. Un seul statut à la fois (la confusion à part) ;
#: tout s'efface à la manche suivante (nouvelle partie).
EFFECTS = {
    "poison": {"name": "Poison", "short": "PSN", "help": "perd 1/8 de ses PV à chaque tour"},
    "brulure": {"name": "Brûlure", "short": "BRU", "help": "perd 1/16 de ses PV à chaque tour, attaques physiques ×0,5"},
    "paralysie": {"name": "Paralysie", "short": "PAR", "help": "vitesse ×0,5, une chance sur 4 de ne pas attaquer"},
    "sommeil": {"name": "Sommeil", "short": "SOM", "help": "n'attaque pas pendant 1 à 3 tours"},
    "gel": {"name": "Gel", "short": "GEL", "help": "n'attaque pas ; une chance sur 5 de dégeler à chaque tour"},
    "confusion": {"name": "Confusion", "short": "CONF",
                  "help": "2 à 5 tours ; une chance sur 3 de se blesser au lieu d'attaquer"},
}
#: La part des attaques tirées qui ont un effet secondaire, et le prix à payer.
EFFECT_SHARE = 0.35
EFFECT_POWER = 0.8
EFFECT_ACC = 10
EFFECT_CHANCES = (10, 15, 20, 25, 30)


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
    move = {"name": name, "type": typ, "cat": cat,
            "power": roll_power(rng), "acc": rng.randrange(ACC_MIN, ACC_MAX + 1, 5)}
    if rng.random() < EFFECT_SHARE:
        # Un effet secondaire se paie en dégâts et en précision.
        move["effect"] = rng.choice(list(EFFECTS))
        move["effect_name"] = EFFECTS[move["effect"]]["name"]
        move["chance"] = rng.choice(EFFECT_CHANCES)
        move["power"] = max(POWER_MIN, 5 * round(move["power"] * EFFECT_POWER / 5))
        move["acc"] = max(ACC_MIN - 10, move["acc"] - EFFECT_ACC)
    return move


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


#: L'icône d'un objet d'équipement selon sa stat : un objet de base de LoL
#: qui donne la même chose (vitesse = bottes, Attaque = épée…).
ITEM_ICON = {"atk": "1038", "spa": "1058", "def": "1031", "spd": "1057", "spe": "1001", "hp": "1011"}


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
# --------------------------------------------------------------------- Objets tenus
#: Les objets tenus par l'équipe, à la Pokémon (un seul à la fois), avec
#: l'icône d'un objet de LoL. Certains sont bons partout, la plupart
#: seulement dans certaines situations, et quelques-uns sont mauvais.
#: kind : "bon", "risque" (un prix à payer) ou "mauvais".
HELD = {
    "bandeau_choix": {"name": "Bandeau Choix", "lol": "3031", "kind": "risque",
                      "text": "Attaque ×1,5, mais bloqué sur la première attaque choisie dans la manche."},
    "lunettes_choix": {"name": "Lunettes Choix", "lol": "3089", "kind": "risque",
                       "text": "Attaque spéciale ×1,5, mais bloqué sur la première attaque choisie dans la manche."},
    "mouchoir_choix": {"name": "Mouchoir Choix", "lol": "3009", "kind": "risque",
                       "text": "Vitesse ×1,5, mais bloqué sur la première attaque choisie dans la manche."},
    "restes": {"name": "Restes", "lol": "3083", "kind": "bon", "text": "Récupère 1/16 des PV max à chaque tour."},
    "orbe_vie": {"name": "Orbe Vie", "lol": "1082", "kind": "risque",
                 "text": "Dégâts ×1,3, mais perd 1/10 des PV max après chaque attaque réussie."},
    "ceinture_force": {"name": "Ceinture Force", "lol": "3157", "kind": "bon",
                       "text": "À PV pleins, survit à un coup fatal avec 1 PV (une fois par manche)."},
    "casque_brut": {"name": "Casque Brut", "lol": "3075", "kind": "bon",
                    "text": "L'adversaire perd 1/6 de ses PV max quand il touche avec une attaque physique."},
    "ceinture_pro": {"name": "Ceinture Pro", "lol": "3036", "kind": "bon",
                     "text": "Les coups super efficaces font ×1,2 dégâts."},
    "grelot_coque": {"name": "Grelot Coque", "lol": "3072", "kind": "bon",
                     "text": "Récupère 1/8 des dégâts infligés."},
    "baie_sitrus": {"name": "Baie Sitrus", "lol": "2003", "kind": "bon",
                    "text": "Sous la moitié des PV, récupère 1/4 des PV max (une fois par manche)."},
    "baie_prine": {"name": "Baie Prine", "lol": "3140", "kind": "bon",
                   "text": "Soigne le premier statut ou la confusion subi (une fois par manche)."},
    "vive_griffe": {"name": "Vive Griffe", "lol": "3142", "kind": "bon",
                    "text": "Une chance sur 5 d'attaquer en premier, quelle que soit la vitesse."},
    "lentille_zoom": {"name": "Lentille Zoom", "lol": "2055", "kind": "risque",
                      "text": "Précision ×1,2 quand on attaque en second. Pour les équipes lentes."},
    "vulne_assurance": {"name": "Vulné-Assurance", "lol": "3053", "kind": "risque",
                        "text": "Touchée par un coup super efficace : Attaque et Attaque spéciale ×2 jusqu'à "
                                "la fin de la manche (une fois)."},
    "balle_fer": {"name": "Balle Fer", "lol": "3116", "kind": "mauvais", "text": "Vitesse ×0,5."},
    "ralentiqueue": {"name": "Ralentiqueue", "lol": "3084", "kind": "mauvais",
                     "text": "Attaque toujours en dernier. Utile seulement avec la Lentille Zoom… qu'on ne peut "
                             "pas tenir en même temps."},
    "piquants": {"name": "Piquants", "lol": "3076", "kind": "mauvais", "text": "Perd 1/8 des PV max à chaque tour."},
    "orbe_toxique": {"name": "Orbe Toxique", "lol": "6653", "kind": "mauvais",
                     "text": "Empoisonne l'équipe à la fin du premier tour. Mais une équipe empoisonnée ne peut "
                             "plus être endormie, gelée ou paralysée."},
    "orbe_flamme": {"name": "Orbe Flamme", "lol": "3068", "kind": "mauvais",
                    "text": "Brûle l'équipe à la fin du premier tour (attaques physiques ×0,5). Protège du "
                            "sommeil, du gel et de la paralysie : à tenter avec une équipe spéciale."},
}
CHOICE = {"bandeau_choix": "atk", "lunettes_choix": "spa", "mouchoir_choix": "spe"}


def held(side: dict) -> str:
    return side.get("held") or ""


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
    item = held(side)
    if item in CHOICE:
        out[CHOICE[item]] *= 1.5
    elif item == "balle_fer":
        out["spe"] *= 0.5
    if side.get("boosted"):  # Vulné-Assurance déclenchée
        out["atk"] *= 2
        out["spa"] *= 2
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
    if held(attacker) == "lentille_zoom" and attacker.get("second"):
        acc *= 1.2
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
    if physical and attacker.get("status") == "brulure":
        value *= 0.5
    if held(attacker) == "orbe_vie":
        value *= 1.3
    if held(attacker) == "ceinture_pro" and eff > 1:
        value *= 1.2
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
        if move.get("effect") and not (defender.get("status") and move["effect"] != "confusion"):
            value *= 1 + move["chance"] / 100 * 1.5  # un statut vaut bien quelques dégâts
        value *= 1 + rng.uniform(-noise, noise)
        if value > best_value:
            best, best_value = i, value
    return best


#: Les PV d'une manche : la stat de PV (le coach) multipliée, pour régler la
#: part des manches gagnées d'un seul coup (cible : ~10 %).
HP_FACTOR = 2.0


def max_hp(side: dict, phase: str) -> int:
    return int(battle_stats(side, phase)["hp"] * HP_FACTOR)


def _speed(side: dict, phase: str, manche: dict, i: int) -> float:
    speed = battle_stats(side, phase, manche["hp"][i] / manche["max"][i], manche["lost"][i])["spe"]
    return speed * (0.5 if _status(manche)[i] == "paralysie" else 1)


def _status(manche: dict) -> list:
    """[statut de moi, de l'adversaire] (None, ou un id d'EFFECTS hors confusion)."""
    return manche.setdefault("status", [None, None])


def _can_act(rng: random.Random, manche: dict, i: int, side: dict, phase: str, log: list, who: str) -> bool:
    """Le statut empêche-t-il d'attaquer ? Écrit dans le journal ce qui se passe."""
    status = _status(manche)
    sleep = manche.setdefault("sleep", [0, 0])
    confusion = manche.setdefault("confusion", [0, 0])
    if status[i] == "sommeil":
        sleep[i] -= 1
        if sleep[i] > 0:
            log.append({"who": who, "event": "sommeil"})
            return False
        status[i] = None
        log.append({"who": who, "event": "reveil"})
    elif status[i] == "gel":
        if rng.random() >= 0.2:
            log.append({"who": who, "event": "gel"})
            return False
        status[i] = None
        log.append({"who": who, "event": "degel"})
    elif status[i] == "paralysie" and rng.random() < 0.25:
        log.append({"who": who, "event": "paralysie"})
        return False
    if confusion[i] > 0:
        confusion[i] -= 1
        if confusion[i] == 0:
            log.append({"who": who, "event": "fin_confusion"})
        elif rng.random() < 1 / 3:
            # Se blesse : une attaque physique de puissance 40 contre soi-même.
            s = battle_stats(side, phase)
            level = team_level(side)
            dmg = max(1, int(((2 * level / 5 + 2) * 40 * s["atk"] / s["def"]) / 50 + 2))
            manche["hp"][i] = max(0, manche["hp"][i] - dmg)
            log.append({"who": who, "event": "confusion", "dmg": dmg})
            return False
    return True


def _inflict(rng: random.Random, manche: dict, move: dict, target: int) -> str | None:
    effect = move.get("effect")
    if not effect or manche["hp"][target] <= 0 or rng.random() * 100 >= move.get("chance", 0):
        return None
    if effect == "confusion":
        confusion = manche.setdefault("confusion", [0, 0])
        if confusion[target]:
            return None
        confusion[target] = rng.randint(2, 5) + 1  # +1 : le compteur baisse avant l'attaque
        return effect
    status = _status(manche)
    if status[target]:
        return None
    status[target] = effect
    if effect == "sommeil":
        manche.setdefault("sleep", [0, 0])[target] = rng.randint(1, 3) + 1
    return effect


def _used(manche: dict) -> list:
    return manche.setdefault("used", [[], []])


def _held_event(i: int, item: str, text: str, **extra) -> dict:
    return {"who": "me" if i == 0 else "opp", "event": "objet", "item": item, "text": text, **extra}


def _heal(manche: dict, i: int, amount: int) -> int:
    amount = max(0, min(amount, manche["max"][i] - manche["hp"][i]))
    manche["hp"][i] += amount
    return amount


def _hurt(manche: dict, i: int, amount: int) -> int:
    amount = max(1, amount)
    manche["hp"][i] = max(0, manche["hp"][i] - amount)
    return amount


def play_turn(rng: random.Random, manche: dict, me: dict, opp: dict, my_move: int, phase: str) -> list[dict]:
    """Un tour : les deux équipes attaquent, la plus rapide d'abord (égalité :
    pile ou face), puis le poison et la brûlure. manche : {"hp": [moi,
    adversaire], "max", "turn", "first", "lost", "status", "sleep",
    "confusion"}. Renvoie le journal : une ligne par attaque ou par
    événement, avec les PV après coup."""
    status = _status(manche)
    used = _used(manche)
    lock = manche.setdefault("lock", [None, None])
    boosted = manche.setdefault("boosted", [False, False])
    sides = [dict(me, status=status[0], boosted=boosted[0]), dict(opp, status=status[1], boosted=boosted[1])]
    # Les objets Choix bloquent sur la première attaque de la manche.
    if lock[0] is not None:
        my_move = lock[0]
    opp_move = lock[1] if lock[1] is not None else choose_attack(rng, sides[1], sides[0], phase)
    for i, move in ((0, my_move), (1, opp_move)):
        if held(sides[i]) in CHOICE and lock[i] is None:
            lock[i] = move
    log = []

    def note(line):
        line["hp"] = list(manche["hp"])
        log.append(line)

    # L'ordre : la vitesse, sauf Vive Griffe (une chance sur 5) et Ralentiqueue.
    priority = [0, 0]
    for i in (0, 1):
        if held(sides[i]) == "vive_griffe" and rng.random() < 0.2:
            priority[i] = 1
            note(_held_event(i, "vive_griffe", "attaque en premier grâce à sa Vive Griffe !"))
        elif held(sides[i]) == "ralentiqueue":
            priority[i] = -1
    speed_me, speed_opp = _speed(sides[0], phase, manche, 0), _speed(sides[1], phase, manche, 1)
    if priority[0] != priority[1]:
        order = [0, 1] if priority[0] > priority[1] else [1, 0]
    else:
        order = [0, 1] if speed_me > speed_opp or (speed_me == speed_opp and rng.random() < 0.5) else [1, 0]
    moves = [me["moves"][my_move], opp["moves"][opp_move]]

    for position, who in enumerate(order):
        target = 1 - who
        name = "me" if who == 0 else "opp"
        if manche["hp"][who] <= 0 or manche["hp"][target] <= 0:
            break
        before = len(log)
        acts = _can_act(rng, manche, who, sides[who], phase, log, name)
        for line in log[before:]:
            line["hp"] = list(manche["hp"])
        if not acts:
            continue
        attacker = dict(sides[who], lost_manche=manche["lost"][who], status=status[who], boosted=boosted[who],
                        second=position == 1)
        defender = dict(sides[target], lost_manche=manche["lost"][target], status=status[target],
                        boosted=boosted[target])
        result = damage(rng, attacker, defender, moves[who], phase, first_strike=not manche["first"][who],
                        hp_ratio=manche["hp"][who] / manche["max"][who], lost_manche=manche["lost"][who])
        manche["first"][who] = True
        after = []  # les objets déclenchés par ce coup, écrits après lui
        dmg = result["dmg"]
        if (dmg >= manche["hp"][target] and manche["hp"][target] == manche["max"][target]
                and held(sides[target]) == "ceinture_force" and "ceinture_force" not in used[target]):
            dmg = manche["hp"][target] - 1
            used[target].append("ceinture_force")
            after.append(_held_event(target, "ceinture_force", "tient bon avec 1 PV grâce à sa Ceinture Force !"))
        result["dmg"] = dmg
        manche["hp"][target] = max(0, manche["hp"][target] - dmg)
        inflicted = _inflict(rng, manche, moves[who], target) if result["hit"] else None
        if inflicted and held(sides[target]) == "baie_prine" and "baie_prine" not in used[target]:
            used[target].append("baie_prine")
            if inflicted == "confusion":
                manche["confusion"][target] = 0
            else:
                status[target] = None
            after.append(_held_event(target, "baie_prine", "mange sa Baie Prine et se soigne !"))
        note({"who": name, "move": moves[who]["name"], "type": moves[who]["type"], **result,
              **({"inflict": inflicted} if inflicted else {})})
        if result["hit"]:
            if held(sides[who]) == "grelot_coque" and dmg > 0 and manche["hp"][who] > 0:
                healed = _heal(manche, who, max(1, dmg // 8))
                if healed:
                    after.append(_held_event(who, "grelot_coque", f"récupère {healed} PV grâce au Grelot Coque.",
                                             heal=healed))
            if held(sides[who]) == "orbe_vie":
                lost = _hurt(manche, who, manche["max"][who] // 10)
                after.append(_held_event(who, "orbe_vie", f"perd {lost} PV à cause de l'Orbe Vie.", dmg=lost))
            if held(sides[target]) == "casque_brut" and moves[who]["cat"] == "physique":
                lost = _hurt(manche, who, manche["max"][who] // 6)
                after.append(_held_event(target, "casque_brut",
                                         f"blesse l'attaquant avec son Casque Brut ({lost} PV).", dmg=lost,
                                         victim="me" if who == 0 else "opp"))
            if (result["eff"] > 1 and manche["hp"][target] > 0 and held(sides[target]) == "vulne_assurance"
                    and "vulne_assurance" not in used[target]):
                used[target].append("vulne_assurance")
                boosted[target] = True
                sides[target]["boosted"] = True
                after.append(_held_event(target, "vulne_assurance",
                                         "déclenche sa Vulné-Assurance : Attaque et Attaque spéciale ×2 !"))
            if (0 < manche["hp"][target] <= manche["max"][target] // 2 and held(sides[target]) == "baie_sitrus"
                    and "baie_sitrus" not in used[target]):
                used[target].append("baie_sitrus")
                healed = _heal(manche, target, manche["max"][target] // 4)
                after.append(_held_event(target, "baie_sitrus", f"mange sa Baie Sitrus : +{healed} PV.",
                                         heal=healed))
        for line in after:
            note(line)
    # Fin du tour : poison, brûlure et objets.
    for i in (0, 1):
        if manche["hp"][i] <= 0 or manche["hp"][1 - i] <= 0:
            continue
        who = "me" if i == 0 else "opp"
        if status[i] in ("poison", "brulure"):
            dmg = max(1, manche["max"][i] // (8 if status[i] == "poison" else 16))
            manche["hp"][i] = max(0, manche["hp"][i] - dmg)
            note({"who": who, "event": status[i], "dmg": dmg})
        item = held(sides[i])
        if item == "restes" and manche["hp"][i] > 0:
            healed = _heal(manche, i, max(1, manche["max"][i] // 16))
            if healed:
                note(_held_event(i, "restes", f"récupère {healed} PV grâce aux Restes.", heal=healed))
        elif item == "piquants" and manche["hp"][i] > 0:
            lost = _hurt(manche, i, manche["max"][i] // 8)
            note(_held_event(i, "piquants", f"se blesse sur ses Piquants ({lost} PV).", dmg=lost))
        elif item in ("orbe_toxique", "orbe_flamme") and manche["turn"] == 0 and not status[i]:
            status[i] = "poison" if item == "orbe_toxique" else "brulure"
            note(_held_event(i, item, ("est empoisonnée par son Orbe Toxique." if item == "orbe_toxique"
                                       else "est brûlée par son Orbe Flamme."), inflict=status[i]))
    manche["turn"] += 1
    return log


def new_manche(me: dict, opp: dict, phase: str, lost=(False, False)) -> dict:
    hp = [max_hp(me, phase), max_hp(opp, phase)]
    return {"hp": list(hp), "max": list(hp), "turn": 0, "first": [False, False], "lost": list(lost),
            "status": [None, None], "sleep": [0, 0], "confusion": [0, 0], "used": [[], []],
            "lock": [None, None], "boosted": [False, False]}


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
