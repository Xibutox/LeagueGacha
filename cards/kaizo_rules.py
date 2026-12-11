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
#: Tout suit l'ordre des stats de Pokémon : PV, Attaque, Défense, Attaque
#: spéciale, Défense spéciale, Vitesse (donc Coach, Bot, Top, Mid, Support, Jungle).
STAT_OF = {"Coach": "hp", "Bot": "atk", "Top": "def", "Mid": "spa", "Support": "spd", "Jungle": "spe"}
ROLE_OF = {v: k for k, v in STAT_OF.items()}
STAT_LABELS = {"hp": "PV", "atk": "Attaque", "def": "Défense", "spa": "Attaque spéciale",
               "spd": "Défense spéciale", "spe": "Vitesse"}
STAT_SHORT = {"hp": "PV", "atk": "Atq", "def": "Déf", "spa": "Atq Spé", "spd": "Déf Spé", "spe": "Vit"}
MEMBERS = ["Coach", "Bot", "Top", "Mid", "Support", "Jungle"]
BASE_MIN, BASE_MAX = 10, 200
MAX_LEVEL = 100
#: Le plafond des stats, objets et événements compris : la progression
#: ralentit à partir de STAT_SOFT et ne dépasse jamais STAT_CAP.
STAT_SOFT, STAT_CAP = 150, 255


def cap_stat(value: float) -> float:
    """Sans effet jusqu'à STAT_SOFT, puis une approche douce de STAT_CAP."""
    if value <= STAT_SOFT:
        return value
    room = STAT_CAP - STAT_SOFT
    return STAT_SOFT + room * (1 - math.exp(-(value - STAT_SOFT) / room))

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
#: Les talents de Pokémon à la sauce LoL : des effets francs, souvent à
#: double tranchant. family : le classement du wiki.
TALENTS = {
    # Échanges de stats : une stat doublée, une autre divisée par deux.
    "hyper_carry": {"name": "Hyper carry", "family": "stats", "text": "Attaque ×2, mais Défense ×0,5."},
    "burst": {"name": "Burst", "family": "stats", "text": "Attaque spéciale ×2, mais Défense spéciale ×0,5."},
    "tank": {"name": "Tank", "family": "stats", "text": "Défense ×2, mais Attaque ×0,5."},
    "mur_mr": {"name": "Mur de MR", "family": "stats", "text": "Défense spéciale ×2, mais Attaque spéciale ×0,5."},
    "assassin": {"name": "Assassin", "family": "stats", "text": "Vitesse ×2 et Attaque ×1,5, mais Défense ×0,5."},
    "scaling": {"name": "Scaling", "family": "stats",
                "text": "Attaque et Attaque spéciale ×0,5 pendant les 2 premiers tours de chaque manche, ×1,5 ensuite."},
    "rage": {"name": "Rage", "family": "stats",
             "text": "Attaque et Attaque spéciale ×1,5 sous un statut (et la brûlure ne réduit plus les dégâts)."},
    # Les âmes de drake : un terrain qui renforce un type, pour les deux équipes.
    "ame_infernale": {"name": "Âme infernale", "family": "terrain", "terrain": "Agressif",
                      "text": "Invoque l'âme infernale au début de chaque manche : attaques Agressif ×1,5 pendant 5 tours."},
    "ame_nuages": {"name": "Âme des nuages", "family": "terrain", "terrain": "Macro",
                   "text": "Invoque l'âme des nuages au début de chaque manche : attaques Macro ×1,5 pendant 5 tours."},
    "ame_chemtech": {"name": "Âme chemtech", "family": "terrain", "terrain": "Mental",
                     "text": "Invoque l'âme chemtech au début de chaque manche : attaques Mental ×1,5 pendant 5 tours."},
    "ame_hextech": {"name": "Âme hextech", "family": "terrain", "terrain": "Mécanique",
                    "text": "Invoque l'âme hextech au début de chaque manche : attaques Mécanique ×1,5 pendant 5 tours."},
    "ame_montagne": {"name": "Âme de la montagne", "family": "terrain", "terrain": "Défensif",
                     "text": "Invoque l'âme de la montagne au début de chaque manche : attaques Défensif ×1,5 pendant 5 tours."},
    "controle_objectifs": {"name": "Contrôle des objectifs", "family": "terrain",
                           "text": "Les âmes de drake que l'équipe invoque durent 8 tours au lieu de 5."},
    # Statuts et changements de stats.
    "purification": {"name": "Purification", "family": "changements",
                     "text": "Immunisée contre tous les statuts, confusion comprise."},
    "tenacite": {"name": "Ténacité", "family": "changements", "text": "L'adversaire ne peut pas baisser ses stats."},
    "contre_jeu": {"name": "Contre-jeu", "family": "changements",
                   "text": "Tous ses changements de stats sont inversés : une baisse devient une hausse, et l'inverse."},
    "boule_de_neige": {"name": "Boule de neige", "family": "changements",
                       "text": "Tous ses changements de stats comptent double."},
    "jouer_son_jeu": {"name": "Jouer son jeu", "family": "changements",
                      "text": "Ignore les changements de stats de l'adversaire, en attaque comme en défense."},
    "revanche": {"name": "Esprit de revanche", "family": "changements",
                 "text": "Quand l'adversaire baisse une de ses stats : +2 en Attaque et en Attaque spéciale."},
    "aura": {"name": "Aura de champion", "family": "changements",
             "text": "Au début de chaque manche, baisse d'un cran la meilleure stat d'attaque adverse."},
    "tempo": {"name": "Tempo", "family": "changements", "text": "+1 en Vitesse à la fin de chaque tour."},
    "lunatique": {"name": "Joueur lunatique", "family": "changements",
                  "text": "À la fin de chaque tour : +2 sur une stat au hasard, −1 sur une autre."},
    # Précision.
    "oeil_lynx": {"name": "Œil de lynx", "family": "precision", "text": "Précision des attaques ×1,3."},
    "pile_ou_face": {"name": "Pile ou face", "family": "precision", "text": "Dégâts ×1,5, mais précision ×0,8."},
    "corps_a_corps": {"name": "Corps à corps", "family": "precision",
                      "text": "Toutes les attaques touchent, les siennes comme celles de l'adversaire."},
    # Dégâts.
    "one_trick": {"name": "One-trick", "family": "degats",
                  "text": "Les attaques de son type font ×2 au lieu de ×1,5."},
    "poke": {"name": "Poke", "family": "degats", "text": "Les attaques de puissance 60 ou moins font ×1,5."},
    "force_brute": {"name": "Force brute", "family": "degats",
                    "text": "Les attaques à effet secondaire font ×1,3, mais l'effet ne se déclenche plus."},
    "hors_meta": {"name": "Hors méta", "family": "degats", "text": "Les attaques pas très efficaces font ×2."},
    "blind_pick": {"name": "Blind pick", "family": "degats", "text": "Subit ×0,75 des attaques super efficaces."},
    "remontada": {"name": "Remontada", "family": "degats", "text": "Dégâts ×1,5 sous un tiers de ses PV."},
    "clutch": {"name": "Clutch", "family": "degats",
               "text": "Coups critiques deux fois plus fréquents, et ×2,25 au lieu de ×1,5."},
    "vol_de_vie": {"name": "Vol de vie", "family": "degats", "text": "Récupère un quart des dégâts qu'elle inflige."},
    # Divers.
    "stase": {"name": "Stase", "family": "divers",
              "text": "PV pleins, elle survit à n'importe quel coup avec 1 PV."},
    "barriere": {"name": "Barrière", "family": "divers",
                 "text": "Ne subit que les dégâts des attaques : ni poison, ni brûlure, ni objet."},
    "troll": {"name": "Troll", "family": "divers", "text": "Ses attaques de statut passent toujours en premier."},
    "juggernaut": {"name": "Juggernaut", "family": "divers",
                   "text": "Ne subit jamais le contrecoup de ses attaques."},
}
TALENT_FAMILIES = {"stats": "Échanges de stats", "terrain": "Âmes de drake (terrains)",
                   "changements": "Statuts et changements de stats", "precision": "Précision",
                   "degats": "Dégâts", "divers": "Divers"}

#: Les échanges fixes : {talent: {stat: multiplicateur}}.
TALENT_STATS = {"hyper_carry": {"atk": 2, "def": 0.5}, "burst": {"spa": 2, "spd": 0.5},
                "tank": {"def": 2, "atk": 0.5}, "mur_mr": {"spd": 2, "spa": 0.5}, "assassin": {"spe": 2, "atk": 1.5, "def": 0.5}}

#: Les terrains (âmes de drake) : type renforcé ×1,5, pendant 5 tours.
TERRAINS = {"Agressif": "Âme infernale", "Macro": "Âme des nuages", "Mental": "Âme chemtech",
            "Mécanique": "Âme hextech", "Défensif": "Âme de la montagne"}
TERRAIN_MULT = 1.5
TERRAIN_TURNS, TERRAIN_TURNS_LONG = 5, 8


def talent_mods(talent: str, phase: str = "regular", hp_ratio: float = 1.0, lost_manche: bool = False,
                status: str | None = None, turn: int = 99) -> dict:
    """{stat: multiplicateur} du talent dans cette situation."""
    m = {s: 1.0 for s in STAT_LABELS}
    for stat, x in TALENT_STATS.get(talent, {}).items():
        m[stat] *= x
    if talent == "scaling":
        x = 0.5 if turn < 2 else 1.5
        m["atk"] *= x
        m["spa"] *= x
    elif talent == "rage" and status:
        m["atk"] *= 1.5
        m["spa"] *= 1.5
    return m


# --------------------------------------------------------------------- Identités de jeu
#: La « nature » de Pokémon : +10 % sur une stat, −10 % sur une autre (jamais
#: les PV). Tirée au hasard pour chaque équipe en début de partie.
IDENTITIES = {
    "agressive": ("Agressive", "atk", "def"), "carry_ad": ("Carry AD", "atk", "spa"),
    "tete_brulee": ("Tête brûlée", "atk", "spd"), "bourrine": ("Bourrine", "atk", "spe"),
    "prudente": ("Prudente", "def", "atk"), "frontline": ("Frontline", "def", "spa"),
    "anti_ad": ("Anti-AD", "def", "spd"), "patiente": ("Patiente", "def", "spe"),
    "carry_ap": ("Carry AP", "spa", "atk"), "teamfight": ("Teamfight", "spa", "def"),
    "poke": ("Poke", "spa", "spd"), "scaling": ("Scaling", "spa", "spe"),
    "disciplinee": ("Disciplinée", "spd", "atk"), "anti_ap": ("Anti-AP", "spd", "def"),
    "peel": ("Peel", "spd", "spa"), "late_game": ("Late game", "spd", "spe"),
    "rotations": ("Rotations", "spe", "atk"), "early_game": ("Early game", "spe", "def"),
    "skirmish": ("Skirmish", "spe", "spa"), "tempo": ("Tempo", "spe", "spd"),
}
IDENTITY_PCT = 10


def identity_info(key: str) -> dict:
    name, up, down = IDENTITIES.get(key, ("", "", ""))
    if not name:
        return {"key": "", "name": "Aucune", "up": "", "down": "", "text": "Aucun effet."}
    return {"key": key, "name": name, "up": up, "down": down,
            "text": f"+{IDENTITY_PCT} % {STAT_LABELS[up]}, −{IDENTITY_PCT} % {STAT_LABELS[down]}."}


# --------------------------------------------------------------------- Patchs
#: Un patch par split, pour toutes les équipes : de 1 à 5 % de plus pour un
#: ou deux postes.
PATCH_MIN, PATCH_MAX = 1, 5


def roll_patch(rng: random.Random, year: int, split: int) -> dict:
    roles = rng.sample(MEMBERS, rng.choice((1, 1, 2)))
    number = rng.randint(1, 8) + (split - 1) * 8
    return {"name": f"Patch {year % 100}.{number}", "buffs": {r: rng.randint(PATCH_MIN, PATCH_MAX) for r in roles}}


def patch_text(patch: dict | None) -> str:
    if not patch:
        return ""
    return ", ".join(f"+{pct} % {role}" for role, pct in patch["buffs"].items())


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
#: La précision : surtout 85 % et plus ; les faibles précisions sont rares,
#: et les attaques les plus puissantes visent un peu moins bien.
ACC_WEIGHTS = {100: 30, 95: 22, 90: 20, 85: 12, 80: 6, 75: 4, 70: 3, 60: 2, 50: 1}
STRONG_POWER = 110


def roll_acc(rng: random.Random, power: int = 0) -> int:
    acc = rng.choices(list(ACC_WEIGHTS), weights=list(ACC_WEIGHTS.values()))[0]
    if power >= STRONG_POWER:
        acc -= 10
    return max(ACC_MIN, acc)


# --------------------------------------------------------------------- Boosts
#: Les étages de stats de Pokémon (−6 à +6) : ×(2+n)/2 en hausse, ×2/(2−n) en baisse.
STAGE_MAX = 6
BOOST_STATS = ("atk", "def", "spa", "spd", "spe")


def stage_mult(n: int) -> float:
    return (2 + n) / 2 if n >= 0 else 2 / (2 - n)


#: (nom, type, cible, {stat: étages}). Les attaques de statut ne font pas de
#: dégâts : elles montent ses propres stats ou baissent celles de l'adversaire.
BOOST_MOVES = [
    ("Rage de vaincre", "Agressif", "self", {"atk": 2}), ("Lethal Tempo", "Agressif", "self", {"atk": 1, "spe": 1}),
    ("Intimidation", "Agressif", "opp", {"atk": -1}), ("Pression constante", "Agressif", "opp", {"def": -2}),
    ("Prio sur le drake", "Macro", "self", {"spa": 1, "spd": 1}), ("Stack de buffs", "Macro", "self",
                                                                    {"atk": 1, "def": 1}),
    ("Contrôle de la jungle", "Macro", "opp", {"spe": -2}), ("Vision profonde", "Macro", "opp", {"spd": -1}),
    ("Méditation", "Mental", "self", {"spa": 2}), ("Discours du coach", "Mental", "self", {"def": 1, "spd": 1}),
    ("Mind break", "Mental", "opp", {"spa": -2}), ("Provocation", "Mental", "opp", {"spd": -2}),
    ("Échauffement mécanique", "Mécanique", "self", {"atk": 2}), ("Mise en jambes", "Mécanique", "self", {"spe": 2}),
    ("Feinte", "Mécanique", "opp", {"def": -2}), ("Baiting", "Mécanique", "opp", {"atk": -1, "spa": -1}),
    ("Mur de fer", "Défensif", "self", {"def": 2}), ("Amnésie", "Défensif", "self", {"spd": 2}),
    ("Ralentir le jeu", "Défensif", "opp", {"spe": -1}), ("Peel collectif", "Défensif", "self",
                                                           {"def": 1, "spd": 1}),
]
#: La part des attaques de statut (boosts et âmes de drake) parmi celles tirées au sort.
BOOST_SHARE = 0.25

#: Les attaques qui invoquent une âme de drake (un terrain), une par type.
TERRAIN_MOVES = [("Drake infernal", "Agressif"), ("Drake des nuages", "Macro"), ("Drake chemtech", "Mental"),
                 ("Drake hextech", "Mécanique"), ("Drake de la montagne", "Défensif")]


def terrain_text(typ: str, turns: int = 5) -> str:
    return f"{TERRAINS[typ]} : attaques {typ} ×1,5 pendant {turns} tours"


def make_terrain_move(entry: tuple) -> dict:
    name, typ = entry
    return {"name": name, "type": typ, "cat": "statut", "power": 0, "acc": 100, "terrain": typ,
            "terrain_text": terrain_text(typ)}


#: Les attaques de protection (Abri) : elles passent avant tout et bloquent
#: l'attaque adverse du tour. Enchaînées, elles échouent de plus en plus souvent.
PROTECT_MOVES = [("Stase de Zhonya", "Défensif"), ("Bouclier de sort", "Mental"), ("Flash défensif", "Mécanique"),
                 ("Repli sous tour", "Macro"), ("Invulnérabilité", "Agressif")]
PROTECT_PRIORITY = 4
PROTECT_TEXT = "Bloque l'attaque adverse ce tour (passe en premier). Enchaînée, elle rate de plus en plus souvent."


def make_protect_move(entry: tuple) -> dict:
    name, typ = entry
    return {"name": name, "type": typ, "cat": "statut", "power": 0, "acc": 100, "protect": True,
            "protect_text": PROTECT_TEXT}


#: Les attaques à contrecoup (Damoclès) : plus puissantes et plus précises,
#: mais l'équipe perd une part des dégâts infligés.
RECOIL_SHARE = 0.08
RECOIL_POWER_MIN = 100
RECOIL_CHOICES = (0.25, 1 / 3)

#: Les attaques à recharge (Ultralaser) : 150 de puissance, puis un tour sans agir.
RECHARGE_SHARE = 0.04
RECHARGE_POWER = 150
RECHARGE_ACC = 90


def recoil_text(frac: float) -> str:
    return f"Contrecoup {'1/4' if frac == 0.25 else '1/3'} des dégâts"


#: Les attaques « tout donner » (Surchauffe, Close Combat) : plus fortes et
#: plus précises, mais elles baissent les stats de l'équipe qui les lance.
DROP_SHARE = 0.12
DROP_POWER = 1.5
DROP_POWER_MIN = 90
DROP_ACC = 10


def mult_text(n: int) -> str:
    """Un changement de n crans en multiplicateur, comme sur Showdown : +1 → ×1,5, −1 → ×0,67."""
    x = stage_mult(n)
    return "×" + f"{round(x, 2):g}".replace(".", ",")


def drop_text(drop: dict) -> str:
    return "puis " + ", ".join(f"{STAT_SHORT[s]} {mult_text(n)}" for s, n in drop.items())


def boost_text(boost: dict) -> str:
    """« Atq ×2 » ou « Vit ×0,67 adverse »."""
    whose = "" if boost["target"] == "self" else " adverse"
    parts = [f"{STAT_SHORT[s]} {mult_text(n)}" for s, n in boost["stats"].items()]
    return ", ".join(parts) + whose


def make_boost(rng: random.Random, entry: tuple) -> dict:
    name, typ, target, stats = entry
    boost = {"target": target, "stats": dict(stats)}
    return {"name": name, "type": typ, "cat": "statut", "power": 0,
            "acc": 100 if target == "self" else rng.choice((85, 90, 95, 100)),
            "boost": boost, "boost_text": boost_text(boost)}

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
                same_type_chance: float | None = None, same_type: bool | None = None,
                boost: bool | None = None) -> dict:
    """Une attaque tirée au sort, avec sa puissance et sa précision : au
    hasard parmi toutes, sans préférence pour le type de l'équipe (sauf si
    same_type le force). boost : True pour une attaque de statut, False pour
    une attaque qui fait des dégâts, None pour laisser le hasard choisir."""
    if boost is None:
        boost = rng.random() < BOOST_SHARE
    if boost:
        pool = [b for b in BOOST_MOVES + TERRAIN_MOVES + PROTECT_MOVES if b[0] not in exclude] or BOOST_MOVES
        entry = rng.choice(pool)
        if entry in PROTECT_MOVES:
            return make_protect_move(entry)
        return make_terrain_move(entry) if len(entry) == 2 else make_boost(rng, entry)
    pool = [a for a in ATTACKS if a[0] not in exclude]
    if team_type and (same_type is not None or same_type_chance is not None):
        if same_type is None:
            same_type = rng.random() < same_type_chance
        typed = [a for a in pool if (a[1] == team_type) == same_type]
        pool = typed or pool
    name, typ, cat = rng.choice(pool)
    power = roll_power(rng)
    move = {"name": name, "type": typ, "cat": cat, "power": power, "acc": roll_acc(rng, power)}
    if rng.random() < EFFECT_SHARE:
        # Un effet secondaire se paie en dégâts et en précision.
        move["effect"] = rng.choice(list(EFFECTS))
        move["effect_name"] = EFFECTS[move["effect"]]["name"]
        move["chance"] = rng.choice(EFFECT_CHANCES)
        move["power"] = max(POWER_MIN, 5 * round(move["power"] * EFFECT_POWER / 5))
        move["acc"] = max(ACC_MIN - 10, move["acc"] - EFFECT_ACC)
        return move
    r = rng.random() * (1 - EFFECT_SHARE)
    if r < DROP_SHARE:
        # Tout donner : la stat d'attaque −2, ou les deux défenses −1, ou la vitesse −1.
        attack_stat = "atk" if cat == "physique" else "spa"
        move["drop"] = rng.choice([{attack_stat: -2}, {"def": -1, "spd": -1}, {"spe": -1}])
        move["drop_text"] = drop_text(move["drop"])
        move["power"] = min(POWER_MAX, max(DROP_POWER_MIN, 5 * round(move["power"] * DROP_POWER / 5)))
        move["acc"] = min(100, move["acc"] + DROP_ACC)
    elif r < DROP_SHARE + RECOIL_SHARE:
        move["recoil"] = rng.choice(RECOIL_CHOICES)
        move["recoil_text"] = recoil_text(move["recoil"])
        move["power"] = min(POWER_MAX, max(RECOIL_POWER_MIN, 5 * round(move["power"] * 1.5 / 5)))
        move["acc"] = min(100, move["acc"] + 5)
    elif r < DROP_SHARE + RECOIL_SHARE + RECHARGE_SHARE:
        move["recharge"] = True
        move["recharge_text"] = "Recharge : un tour sans agir après"
        move["power"], move["acc"] = RECHARGE_POWER, RECHARGE_ACC
    return move


def roll_moveset(rng: random.Random, team_type: str = "") -> list[dict]:
    """Quatre attaques entièrement au hasard (une équipe peut très bien
    commencer sans attaque de son type) ; au moins une fait des dégâts."""
    moves, names = [], set()
    for i in range(4):
        m = roll_attack(rng, names, boost=False if i == 0 else None)
        moves.append(m)
        names.add(m["name"])
    rng.shuffle(moves)
    return moves


#: Le joueur apprend une attaque tous les 2 à 6 matchs (4 en moyenne) : environ
#: 4 par split, régulièrement sur l'année. Les adversaires, eux, apprennent par niveau.
LEARN_MATCH_GAP = (2, 6)


def schedule_by_matches(rng: random.Random, entries: list[dict], start: int = 0) -> list[dict]:
    """Recale une liste d'attaques à apprendre sur le nombre de matchs joués."""
    played = start
    out = []
    for entry in entries:
        played += rng.randint(*LEARN_MATCH_GAP)
        out.append({**entry, "match": played})
    return out


def roll_learnset(rng: random.Random, start: int, moves: list[dict], gap=(2, 5)) -> list[dict]:
    """Les attaques que l'équipe apprendra : tirées dès le début de la
    partie, à des niveaux irréguliers (tous les 2 à 5 niveaux)."""
    names = {m["name"] for m in moves}
    out = []
    level = start
    while True:
        level += rng.randint(*gap)
        if level > MAX_LEVEL:
            return out
        m = roll_attack(rng, names)
        names.add(m["name"])
        out.append({"level": level, "move": m})


# Les stats de base varient d'une partie à l'autre autour de l'estimation
# tirée des résultats réels : ±20 % environ.
BASE_SPREAD = 0.2


def jitter_base(rng: random.Random, base: float) -> int:
    return max(BASE_MIN, min(BASE_MAX, round(base * rng.uniform(1 - BASE_SPREAD, 1 + BASE_SPREAD))))


# --------------------------------------------------------------------- Objets
ITEMS = [
    ("Carnet de stratégie", "hp"), ("Analyste vidéo", "hp"), ("Data analyst", "hp"), ("Salle de scrim", "hp"),
    ("Souris gaming", "atk"), ("Tapis XXL", "atk"), ("Micro-casque pro", "atk"), ("Sponsor énergie", "atk"),
    ("Chaise ergonomique", "def"), ("Kiné d'équipe", "def"), ("Préparateur physique", "def"),
    ("Nutritionniste", "def"),
    ("Clavier mécanique", "spa"), ("Bootcamp en Corée", "spa"), ("Écran incurvé", "spa"),
    ("Bootcamp au Japon", "spa"),
    ("Casque antibruit", "spd"), ("Coach mental", "spd"), ("Psychologue", "spd"), ("Chef cuisinier", "spd"),
    ("Boisson énergisante", "spe"), ("Écran 360 Hz", "spe"), ("Fibre optique", "spe"), ("Streamer motivant", "spe"),
]


#: L'icône d'un objet d'équipement selon sa stat : un objet de base de LoL
#: qui donne la même chose (vitesse = bottes, Attaque = épée…).
ITEM_ICON = {"hp": "1011", "atk": "1038", "def": "1031", "spa": "1058", "spd": "1057", "spe": "1001"}


# --------------------------------------------------------------------- Soins
#: Les objets de soin, limités : un par manche au plus, à la place d'une
#: attaque (comme dans Pokémon), et peu nombreux dans le sac.
POTIONS = {
    "potion": {"name": "Potion de vie", "lol": "2003", "heal": 20, "text": "Rend 20 PV."},
    "biscuit": {"name": "Biscuit de rajeunissement", "lol": "2010", "heal": 50, "text": "Rend 50 PV."},
    "potion_rechargeable": {"name": "Potion rechargeable", "lol": "2031", "heal": 100, "text": "Rend 100 PV."},
    "potion_corrompue": {"name": "Potion corrompue", "lol": "2033", "heal": 60, "cure": True,
                         "text": "Rend 60 PV et soigne le statut et la confusion."},
}
POTION_BAG_MAX = 5
#: La boutique d'après-match : le prix de chaque soin. Un match rapporte
#: environ 200 à 600 $, et l'argent sert aussi au mercato.
POTION_PRICES = {"potion": 150, "biscuit": 350, "potion_corrompue": 500, "potion_rechargeable": 800}


def potion_for_progress(rng: random.Random, progress: float) -> str:
    """La potion trouvée : la plus petite au début de l'année, de meilleures
    ensuite (progress de 0 à 1)."""
    weights = {"potion": max(0.1, 1 - progress), "biscuit": 0.2 + progress * 0.6,
               "potion_corrompue": progress * 0.5, "potion_rechargeable": max(0.0, progress - 0.4)}
    return rng.choices(list(weights), weights=list(weights.values()))[0]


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
    "bandeau": {"name": "Bandeau", "lol": "3156", "kind": "bon",
                "text": "Une chance sur 10 de survivre à un coup fatal avec 1 PV."},
    "poudre_blanche": {"name": "Poudre Blanche", "lol": "3102", "kind": "bon",
                       "text": "Annule les baisses de stats subies, une fois par manche."},
    "lentille_large": {"name": "Lentille Large", "lol": "3094", "kind": "bon", "text": "Précision ×1,1."},
    "griffe_rasoir": {"name": "Griffe Rasoir", "lol": "3046", "kind": "bon",
                      "text": "Coups critiques deux fois plus fréquents."},
    "grosse_racine": {"name": "Grosse Racine", "lol": "3065", "kind": "bon",
                      "text": "Les soins (objets, potions) rendent 30 % de plus."},
    "bracelet_macho": {"name": "Bracelet Macho", "lol": "3143", "kind": "risque",
                       "text": "Vitesse ×0,5 en combat, mais deux fois plus d'expérience après chaque match."},
    "oeuf_chance": {"name": "Œuf Chance", "lol": "1052", "kind": "bon",
                    "text": "Aucun effet en combat ; 50 % d'expérience en plus après chaque match."},
    "piece_rune": {"name": "Pièce Rune", "lol": "3070", "kind": "bon",
                   "text": "Aucun effet en combat ; deux fois plus d'argent après chaque match."},
}
CHOICE = {"bandeau_choix": "atk", "lunettes_choix": "spa", "mouchoir_choix": "spe"}
#: Les objets tenus qui jouent après le match (expérience, argent).
XP_HELD = {"bracelet_macho": 2.0, "oeuf_chance": 1.5}
MONEY_HELD = {"piece_rune": 2.0}


def held(side: dict) -> str:
    return side.get("held") or ""


CRIT_CHANCE = 0.06
CRIT_MULT = 1.5
STAB = 1.5


def battle_stats(side: dict, phase: str, hp_ratio: float = 1.0, lost_manche: bool = False,
                 stages: bool = True) -> dict:
    """Les 6 stats d'un camp pour ce combat : niveau de chaque membre,
    objets, événements et talent.

    side : {"members": {poste: {"base", "level"}}, "items": {poste: objet},
            "events": {poste: [nom, %]}, "talent"}"""
    out = {}
    talent = talent_mods(side.get("talent", ""), phase, hp_ratio, lost_manche, side.get("status"),
                         side.get("turn", 99))
    _, up, down = IDENTITIES.get(side.get("identity") or "", ("", "", ""))
    patch = (side.get("patch") or {}).get("buffs") or {}
    for member, info in side["members"].items():
        stat = STAT_OF[member]
        value = stat_value(stat, info["base"], info["level"])
        item = (side.get("items") or {}).get(member)
        if item and item["stat"] == stat:
            value *= 1 + item["pct"] / 100
        event = (side.get("events") or {}).get(member)
        if event:
            value *= 1 + event[1] / 100
        if member in patch:
            value *= 1 + patch[member] / 100
        value *= 1 + (IDENTITY_PCT / 100 if stat == up else -IDENTITY_PCT / 100 if stat == down else 0)
        # Le plafond : objets, événements, talent et identité compris.
        out[stat] = max(1, cap_stat(value * talent[stat]))
    # Puis ce qui ne dure que le combat : objets tenus, étages de boost.
    item = held(side)
    if item in CHOICE:
        out[CHOICE[item]] *= 1.5
    elif item in ("balle_fer", "bracelet_macho"):
        out["spe"] *= 0.5
    if side.get("boosted"):  # Vulné-Assurance déclenchée
        out["atk"] *= 2
        out["spa"] *= 2
    for stat, n in ((side.get("stages") or {}).items() if stages else ()):
        if n:
            out[stat] *= stage_mult(n)
    return out


def team_level(side: dict) -> float:
    levels = [m["level"] for m in side["members"].values()]
    return sum(levels) / len(levels)


def accuracy(attacker: dict, defender: dict, move: dict) -> float | None:
    """La précision d'une attaque, talents et objets compris ; None : elle touche à coup sûr."""
    if "corps_a_corps" in (attacker.get("talent"), defender.get("talent")):
        return None
    acc = move["acc"]
    if attacker.get("talent") == "oeil_lynx":
        acc *= 1.3
    elif attacker.get("talent") == "pile_ou_face":
        acc *= 0.8
    if held(attacker) == "lentille_zoom" and attacker.get("second"):
        acc *= 1.2
    elif held(attacker) == "lentille_large":
        acc *= 1.1
    return acc


def _hits(rng: random.Random, attacker: dict, defender: dict, move: dict) -> bool:
    acc = accuracy(attacker, defender, move)
    return acc is None or rng.random() * 100 < acc


def move_mult(attacker: dict, defender: dict, move: dict, hp_ratio: float = 1.0, terrain: dict | None = None) -> float:
    """Tout ce qui multiplie les dégâts d'une attaque, hors hasard et coup
    critique : type de l'équipe, efficacité, talents, terrain et objets."""
    talent, d_talent = attacker.get("talent"), defender.get("talent")
    eff = type_multiplier(move["type"], defender.get("type"))
    x = eff
    if move["type"] == attacker.get("type"):
        x *= 2 if talent == "one_trick" else STAB
    if terrain and terrain.get("type") == move["type"]:
        x *= TERRAIN_MULT
    if talent == "pile_ou_face":
        x *= 1.5
    elif talent == "poke" and move["power"] <= 60:
        x *= 1.5
    elif talent == "force_brute" and move.get("effect"):
        x *= 1.3
    elif talent == "hors_meta" and eff < 1:
        x *= 2
    elif talent == "remontada" and hp_ratio <= 1 / 3:
        x *= 1.5
    if d_talent == "blind_pick" and eff > 1:
        x *= 0.75
    if held(attacker) == "orbe_vie":
        x *= 1.3
    if held(attacker) == "ceinture_pro" and eff > 1:
        x *= 1.2
    return x


def damage(rng: random.Random, attacker: dict, defender: dict, move: dict, phase: str, *, first_strike=False,
           hp_ratio=1.0, lost_manche=False, crit_roll=None, terrain=None) -> dict:
    """Une attaque : {"hit", "dmg", "crit", "eff", "stab"}."""
    # Jouer son jeu : on ignore les changements de stats de l'adversaire.
    a_stats = battle_stats(attacker, phase, hp_ratio, lost_manche, stages=defender.get("talent") != "jouer_son_jeu")
    d_stats = battle_stats(defender, phase, 1.0, defender.get("lost_manche", False),
                           stages=attacker.get("talent") != "jouer_son_jeu")
    if not _hits(rng, attacker, defender, move):
        return {"hit": False, "dmg": 0, "crit": False, "eff": 1.0, "stab": False}
    physical = move["cat"] == "physique"
    a = a_stats["atk" if physical else "spa"]
    d = d_stats["def" if physical else "spd"]
    level = team_level(attacker)
    base = ((2 * level / 5 + 2) * move["power"] * a / d) / 50 + 2
    stab = move["type"] == attacker.get("type")
    eff = type_multiplier(move["type"], defender.get("type"))
    clutch = attacker.get("talent") == "clutch"
    chance = CRIT_CHANCE * (2 if clutch else 1) * (2 if held(attacker) == "griffe_rasoir" else 1)
    crit = (rng.random() < chance) if crit_roll is None else crit_roll
    value = base * move_mult(attacker, defender, move, hp_ratio, terrain) * rng.uniform(0.85, 1.0)
    if crit:
        value *= 2.25 if clutch else CRIT_MULT
    if physical and attacker.get("status") == "brulure" and attacker.get("talent") != "rage":
        value *= 0.5
    return {"hit": True, "dmg": max(1, int(value)), "crit": crit, "eff": eff, "stab": stab}


def choose_attack(rng: random.Random, attacker: dict, defender: dict, phase: str, noise: float = 0.35,
                  hp_ratio: float = 1.0, terrain: dict | None = None) -> int:
    """L'IA : l'attaque aux meilleurs dégâts attendus (puissance × précision
    × rapport des stats × multiplicateurs), avec une part de hasard. Un boost
    ou une âme de drake vaut le coup tôt dans la manche."""
    a_stats = battle_stats(attacker, phase)
    d_stats = battle_stats(defender, phase)
    talent = attacker.get("talent")
    values = []
    for move in attacker["moves"]:
        if move.get("cat") == "statut":
            values.append(None)
            continue
        physical = move["cat"] == "physique"
        ratio = a_stats["atk" if physical else "spa"] / d_stats["def" if physical else "spd"]
        acc = accuracy(attacker, defender, move)
        value = move["power"] * min(100, 100 if acc is None else acc) / 100 * ratio \
            * move_mult(attacker, defender, move, hp_ratio, terrain)
        if (move.get("effect") and talent != "force_brute" and defender.get("talent") != "purification"
                and not (defender.get("status") and move["effect"] != "confusion")):
            value *= 1 + move["chance"] / 100 * 1.5  # un statut vaut bien quelques dégâts
        if move.get("drop"):
            value *= 1.3 if talent == "contre_jeu" else 0.9
        if move.get("recoil") and talent not in ("juggernaut", "barriere"):
            value *= 1 - move["recoil"] * 0.6
        if move.get("recharge"):
            value *= 0.6  # un tour perdu ensuite
        values.append(value)
    best_damage = max([v for v in values if v is not None] or [1.0])
    best, best_value = 0, -1.0
    for i, move in enumerate(attacker["moves"]):
        value = values[i]
        if value is None and move.get("protect"):
            # Abri : jamais deux fois de suite, inutile si l'adversaire recharge ;
            # meilleur quand l'adversaire souffre d'un poison ou d'une brûlure.
            useless = attacker.get("protect_chain") or defender.get("recharging")
            value = 0.0 if useless else best_damage * 0.2 * (
                2 if defender.get("status") in ("poison", "brulure") else 1)
        elif value is None and move.get("terrain"):
            typed = sum(1 for m in attacker["moves"] if m.get("cat") != "statut" and m["type"] == move["terrain"])
            active = terrain and terrain.get("type") == move["terrain"]
            value = 0.0 if active or not typed else best_damage * 0.3 * min(typed, 2) * hp_ratio
        elif value is None:
            boost = move["boost"]
            target = attacker if boost["target"] == "self" else defender
            stages = target.get("stages") or {}
            room = sum(max(0, 2 - abs(stages.get(st, 0))) for st in boost["stats"])
            # Utile si l'étage est encore bas et qu'on a le temps d'en profiter.
            value = best_damage * 0.45 * min(room, 2) * hp_ratio * move["acc"] / 100
            if defender.get("recharging"):
                value *= 1.5  # un tour gratuit
            if (boost["target"] == "self" and talent == "contre_jeu") or (
                    boost["target"] == "opp" and defender.get("talent") in ("tenacite", "contre_jeu", "revanche")):
                value = 0.0  # se retournerait contre elle
        value *= 1 + rng.uniform(-noise, noise)
        if value > best_value:
            best, best_value = i, value
    return best


#: Les PV d'une manche : la stat de PV (le coach) multipliée. ×1,5 au
#: simulateur : une manche dure 3,5 tours en moyenne, ~16 % se gagnent d'un
#: seul coup, moins de 5 % dépassent 7 tours.
HP_FACTOR = 1.5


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


def _inflict(rng: random.Random, manche: dict, move: dict, target: int, sides: list | None = None) -> str | None:
    effect = move.get("effect")
    if not effect or manche["hp"][target] <= 0 or rng.random() * 100 >= move.get("chance", 0):
        return None
    if sides and (sides[1 - target].get("talent") == "force_brute" or sides[target].get("talent") == "purification"):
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


def _heal(manche: dict, i: int, amount: int, side: dict | None = None) -> int:
    if side is not None and held(side) == "grosse_racine":
        amount = round(amount * 1.3)
    amount = max(0, min(amount, manche["max"][i] - manche["hp"][i]))
    manche["hp"][i] += amount
    return amount


def _hurt(manche: dict, i: int, amount: int) -> int:
    amount = max(1, amount)
    manche["hp"][i] = max(0, manche["hp"][i] - amount)
    return amount


def _talent_event(i: int, talent: str, text: str, **extra) -> dict:
    return {"who": "me" if i == 0 else "opp", "event": "talent", "talent": talent, "text": text, **extra}


def _stage_text(changed: dict) -> str:
    return ", ".join(f"{'+' if n > 0 else '−'}{abs(n)} {STAT_SHORT[st]}" for st, n in changed.items())


def _change_stages(manche: dict, sides: list, target: int, changes: dict, by_opponent: bool,
                   used: list) -> tuple[dict, list]:
    """Change les étages d'un camp (bornés à ±6), talents et Poudre Blanche
    compris. Renvoie les changements réels et les lignes de journal qu'ils
    déclenchent."""
    talent = sides[target].get("talent")
    after = []
    changes = dict(changes)
    if by_opponent and talent == "tenacite" and any(n < 0 for n in changes.values()):
        changes = {st: n for st, n in changes.items() if n > 0}
        after.append(_talent_event(target, "tenacite", "garde ses stats grâce à sa Ténacité."))
    if talent == "contre_jeu":
        changes = {st: -n for st, n in changes.items()}
    elif talent == "boule_de_neige":
        changes = {st: 2 * n for st, n in changes.items()}
    stages = manche["stages"][target]
    changed = {}
    for stat, n in changes.items():
        new = max(-STAGE_MAX, min(STAGE_MAX, stages.get(stat, 0) + n))
        if new != stages.get(stat, 0):
            changed[stat] = new - stages.get(stat, 0)
            stages[stat] = new
    dropped = any(n < 0 for n in changed.values())
    if dropped and held(sides[target]) == "poudre_blanche" and "poudre_blanche" not in used[target]:
        used[target].append("poudre_blanche")
        for stat in list(stages):
            stages[stat] = max(0, stages[stat])
        after.append(_held_event(target, "poudre_blanche", "annule les baisses de stats grâce à sa Poudre Blanche."))
    if dropped and by_opponent and talent == "revanche":
        gained, more = _change_stages(manche, sides, target, {"atk": 2, "spa": 2}, False, used)
        if gained:
            after.append(_talent_event(target, "revanche", f"s'énerve (Esprit de revanche) : {_stage_text(gained)}.",
                                       boost=gained))
        after.extend(more)
    return changed, after


def _apply_boost(manche: dict, sides: list, who: int, move: dict, used: list) -> tuple[int, dict, list]:
    """Une attaque de statut : la cible, les étages réellement changés et les
    lignes que cela déclenche (talents, Poudre Blanche)."""
    boost = move["boost"]
    target = who if boost["target"] == "self" else 1 - who
    changed, after = _change_stages(manche, sides, target, boost["stats"], target != who, used)
    return target, changed, after


def _set_terrain(manche: dict, side: dict, typ: str) -> dict | None:
    """Invoque une âme de drake ; None si elle est déjà là."""
    current = manche.get("terrain")
    if current and current["type"] == typ:
        return None
    turns = TERRAIN_TURNS_LONG if side.get("talent") == "controle_objectifs" else TERRAIN_TURNS
    manche["terrain"] = {"type": typ, "turns": turns, "name": TERRAINS[typ]}
    return manche["terrain"]


def _start_of_manche(rng: random.Random, manche: dict, sides: list, order: list, used: list, note) -> None:
    """Les talents qui agissent à l'entrée : âmes de drake (la plus lente
    l'emporte, comme dans Pokémon) et Aura de champion."""
    for i in order:
        info = TALENTS.get(sides[i].get("talent") or "", {})
        if info.get("terrain"):
            terrain = _set_terrain(manche, sides[i], info["terrain"])
            if terrain:
                note(_talent_event(i, sides[i]["talent"],
                                   f"invoque l'{terrain_text(terrain['type'], terrain['turns'])}.",
                                   terrain=terrain["type"]))
    for i in order:
        if sides[i].get("talent") != "aura":
            continue
        foe = battle_stats(sides[1 - i], "regular", stages=False)
        stat = "atk" if foe["atk"] >= foe["spa"] else "spa"
        changed, after = _change_stages(manche, sides, 1 - i, {stat: -1}, True, used)
        line = _talent_event(i, "aura", f"impose son Aura de champion : {STAT_SHORT[stat]} adverse −1."
                             if changed else "impose son Aura de champion… sans effet.")
        line["boost"], line["boost_target"] = changed, "me" if i == 1 else "opp"
        note(line)
        for extra in after:
            note(extra)


def use_potion(manche: dict, side: dict, i: int, potion: str) -> dict:
    """Une potion à la place de l'attaque : la ligne du journal."""
    info = POTIONS[potion]
    healed = _heal(manche, i, info["heal"], side)
    cured = False
    if info.get("cure"):
        cured = bool(_status(manche)[i] or (manche.get("confusion") or [0, 0])[i])
        _status(manche)[i] = None
        manche.setdefault("confusion", [0, 0])[i] = 0
        manche.setdefault("sleep", [0, 0])[i] = 0
    manche.setdefault("potion_used", [False, False])[i] = True
    text = f"utilise {'une ' if potion == 'potion' else ''}{info['name']} : +{healed} PV" + (", statut soigné" if cured else "")
    return {"who": "me" if i == 0 else "opp", "event": "soin", "item": potion, "heal": healed, "text": text + "."}


def play_turn(rng: random.Random, manche: dict, me: dict, opp: dict, my_move: int, phase: str,
              potion: str | None = None) -> list[dict]:
    """Un tour : les deux équipes attaquent, la plus rapide d'abord (égalité :
    pile ou face), puis le poison et la brûlure. potion : le joueur boit une
    potion au lieu d'attaquer (avant tout le reste, comme dans Pokémon).
    manche : {"hp": [moi, adversaire], "max", "turn", "first", "lost",
    "status", "sleep", "confusion", "stages"…}. Renvoie le journal : une
    ligne par attaque ou par événement, avec les PV après coup."""
    status = _status(manche)
    used = _used(manche)
    lock = manche.setdefault("lock", [None, None])
    boosted = manche.setdefault("boosted", [False, False])
    stages = manche.setdefault("stages", [{}, {}])
    recharge = manche.setdefault("recharge", [False, False])
    chain = manche.setdefault("protect_chain", [0, 0])
    protected = [False, False]
    turn = manche["turn"]
    sides = [dict(me, status=status[0], boosted=boosted[0], stages=stages[0], turn=turn, recharging=recharge[0],
                  protect_chain=chain[0]),
             dict(opp, status=status[1], boosted=boosted[1], stages=stages[1], turn=turn, recharging=recharge[1],
                  protect_chain=chain[1])]
    # Les objets Choix bloquent sur la première attaque de la manche.
    if lock[0] is not None:
        my_move = lock[0]
    opp_move = lock[1] if lock[1] is not None else choose_attack(
        rng, sides[1], sides[0], phase, hp_ratio=manche["hp"][1] / manche["max"][1], terrain=manche.get("terrain"))
    for i, move in ((0, None if potion else my_move), (1, opp_move)):
        if move is not None and held(sides[i]) in CHOICE and lock[i] is None:
            lock[i] = move
    log = []

    def note(line):
        line["hp"] = list(manche["hp"])
        log.append(line)

    speed_me, speed_opp = _speed(sides[0], phase, manche, 0), _speed(sides[1], phase, manche, 1)
    if turn == 0:
        by_speed = [0, 1] if speed_me >= speed_opp else [1, 0]
        _start_of_manche(rng, manche, sides, by_speed, used, note)
        speed_me, speed_opp = _speed(sides[0], phase, manche, 0), _speed(sides[1], phase, manche, 1)

    if potion:
        note(use_potion(manche, sides[0], 0, potion))

    moves = [me["moves"][my_move], opp["moves"][opp_move]]
    # L'ordre : la vitesse, sauf Troll (statut en premier), Vive Griffe (une
    # chance sur 5) et Ralentiqueue.
    priority = [0, 0]
    for i in (0, 1):
        if recharge[i] or (i == 0 and potion):
            pass
        elif moves[i].get("protect"):
            priority[i] = PROTECT_PRIORITY
        elif sides[i].get("talent") == "troll" and moves[i].get("cat") == "statut" and not (i == 0 and potion):
            priority[i] = 2
        elif held(sides[i]) == "vive_griffe" and rng.random() < 0.2:
            priority[i] = 1
            note(_held_event(i, "vive_griffe", "attaque en premier grâce à sa Vive Griffe !"))
        elif held(sides[i]) == "ralentiqueue":
            priority[i] = -1
    if priority[0] != priority[1]:
        order = [0, 1] if priority[0] > priority[1] else [1, 0]
    else:
        order = [0, 1] if speed_me > speed_opp or (speed_me == speed_opp and rng.random() < 0.5) else [1, 0]

    for position, who in enumerate(order):
        target = 1 - who
        name = "me" if who == 0 else "opp"
        if manche["hp"][who] <= 0 or manche["hp"][target] <= 0:
            break
        if who == 0 and potion:
            recharge[0] = False
            continue  # le tour du joueur est passé à boire
        if recharge[who]:
            recharge[who] = False
            chain[who] = 0
            note({"who": name, "event": "recharge"})
            continue
        before = len(log)
        acts = _can_act(rng, manche, who, sides[who], phase, log, name)
        for line in log[before:]:
            line["hp"] = list(manche["hp"])
        if not acts:
            continue
        move = moves[who]
        if not move.get("protect"):
            chain[who] = 0
        # Abri : l'attaque adverse est bloquée (sauf les boosts sur soi et les âmes de drake).
        aimed = move.get("cat") != "statut" or (move.get("boost") or {}).get("target") == "opp"
        if aimed and protected[target]:
            note({"who": name, "move": move["name"], "type": move["type"], "hit": False, "dmg": 0, "crit": False,
                  "eff": 1.0, "stab": False, "blocked": True})
            continue
        if move.get("protect"):
            # Enchaînée, la protection réussit une fois sur 3, puis sur 9… et jamais en passant second.
            ok = position == 0 and rng.random() < (1 / 3) ** chain[who]
            chain[who] = chain[who] + 1 if ok else 0
            protected[who] = ok
            note({"who": name, "move": move["name"], "type": move["type"], "hit": ok, "dmg": 0, "crit": False,
                  "eff": 1.0, "stab": False, "status_move": True, "protect": True})
            continue
        if moves[who].get("cat") == "statut":
            if move.get("terrain"):
                terrain = _set_terrain(manche, sides[who], move["terrain"])
                note({"who": name, "move": move["name"], "type": move["type"], "hit": True, "dmg": 0, "crit": False,
                      "eff": 1.0, "stab": False, "status_move": True, "terrain": move["terrain"],
                      "text": (f"invoque l'{terrain_text(terrain['type'], terrain['turns'])}." if terrain
                               else f"tente {move['name']}… mais l'âme est déjà là.")})
                continue
            hit = move["boost"]["target"] == "self" or _hits(rng, sides[who], sides[target], move)
            if not hit:
                note({"who": name, "move": move["name"], "type": move["type"], "hit": False, "dmg": 0,
                      "crit": False, "eff": 1.0, "stab": False, "status_move": True})
                continue
            target_i, changed, after = _apply_boost(manche, sides, who, move, used)
            note({"who": name, "move": move["name"], "type": move["type"], "hit": True, "dmg": 0, "crit": False,
                  "eff": 1.0, "stab": False, "status_move": True, "boost": changed,
                  "boost_target": "me" if target_i == 0 else "opp"})
            for line in after:
                note(line)
            continue
        attacker = dict(sides[who], lost_manche=manche["lost"][who], status=status[who], boosted=boosted[who],
                        second=position == 1)
        defender = dict(sides[target], lost_manche=manche["lost"][target], status=status[target],
                        boosted=boosted[target])
        result = damage(rng, attacker, defender, moves[who], phase, first_strike=not manche["first"][who],
                        hp_ratio=manche["hp"][who] / manche["max"][who], lost_manche=manche["lost"][who],
                        terrain=manche.get("terrain"))
        manche["first"][who] = True
        after = []  # les objets déclenchés par ce coup, écrits après lui
        dmg = result["dmg"]
        if (dmg >= manche["hp"][target] == manche["max"][target] > 1 and sides[target].get("talent") == "stase"):
            dmg = manche["hp"][target] - 1
            after.append(_talent_event(target, "stase", "se met en Stase et tient bon avec 1 PV !"))
        elif (dmg >= manche["hp"][target] and manche["hp"][target] == manche["max"][target]
                and held(sides[target]) == "ceinture_force" and "ceinture_force" not in used[target]):
            dmg = manche["hp"][target] - 1
            used[target].append("ceinture_force")
            after.append(_held_event(target, "ceinture_force", "tient bon avec 1 PV grâce à sa Ceinture Force !"))
        elif (dmg >= manche["hp"][target] > 1 and held(sides[target]) == "bandeau" and rng.random() < 0.1):
            dmg = manche["hp"][target] - 1
            after.append(_held_event(target, "bandeau", "tient bon avec 1 PV grâce à son Bandeau !"))
        result["dmg"] = dmg
        manche["hp"][target] = max(0, manche["hp"][target] - dmg)
        inflicted = _inflict(rng, manche, moves[who], target, sides) if result["hit"] else None
        recoil = 0
        if (result["hit"] and dmg > 0 and moves[who].get("recoil")
                and sides[who].get("talent") not in ("juggernaut", "barriere")):
            recoil = _hurt(manche, who, max(1, int(dmg * moves[who]["recoil"])))
        if result["hit"] and moves[who].get("recharge"):
            recharge[who] = True
        drop = {}
        if result["hit"] and moves[who].get("drop") and manche["hp"][who] > 0:
            # Tout donner : l'équipe qui attaque baisse ses propres stats.
            drop, more = _change_stages(manche, sides, who, moves[who]["drop"], False, used)
            after.extend(more)
        if result["hit"] and dmg > 0 and sides[who].get("talent") == "vol_de_vie" and manche["hp"][who] > 0:
            healed = _heal(manche, who, max(1, dmg // 4), sides[who])
            if healed:
                after.insert(0, _talent_event(who, "vol_de_vie", f"récupère {healed} PV (Vol de vie).", heal=healed))
        if inflicted and held(sides[target]) == "baie_prine" and "baie_prine" not in used[target]:
            used[target].append("baie_prine")
            if inflicted == "confusion":
                manche["confusion"][target] = 0
            else:
                status[target] = None
            after.append(_held_event(target, "baie_prine", "mange sa Baie Prine et se soigne !"))
        note({"who": name, "move": moves[who]["name"], "type": moves[who]["type"], **result,
              **({"inflict": inflicted} if inflicted else {}), **({"drop": drop} if drop else {}),
              **({"recoil": recoil} if recoil else {}), **({"recharge": True} if moves[who].get("recharge")
                                                         and result["hit"] else {})})
        if result["hit"]:
            if held(sides[who]) == "grelot_coque" and dmg > 0 and manche["hp"][who] > 0:
                healed = _heal(manche, who, max(1, dmg // 8), sides[who])
                if healed:
                    after.append(_held_event(who, "grelot_coque", f"récupère {healed} PV grâce au Grelot Coque.",
                                             heal=healed))
            if held(sides[who]) == "orbe_vie" and sides[who].get("talent") != "barriere":
                lost = _hurt(manche, who, manche["max"][who] // 10)
                after.append(_held_event(who, "orbe_vie", f"perd {lost} PV à cause de l'Orbe Vie.", dmg=lost))
            if (held(sides[target]) == "casque_brut" and moves[who]["cat"] == "physique"
                    and sides[who].get("talent") != "barriere"):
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
                healed = _heal(manche, target, manche["max"][target] // 4, sides[target])
                after.append(_held_event(target, "baie_sitrus", f"mange sa Baie Sitrus : +{healed} PV.",
                                         heal=healed))
        for line in after:
            note(line)
    # Fin du tour : poison, brûlure et objets.
    for i in (0, 1):
        if manche["hp"][i] <= 0 or manche["hp"][1 - i] <= 0:
            continue
        who = "me" if i == 0 else "opp"
        if status[i] in ("poison", "brulure") and sides[i].get("talent") != "barriere":
            dmg = max(1, manche["max"][i] // (8 if status[i] == "poison" else 16))
            manche["hp"][i] = max(0, manche["hp"][i] - dmg)
            note({"who": who, "event": status[i], "dmg": dmg})
        item = held(sides[i])
        if item == "restes" and manche["hp"][i] > 0:
            healed = _heal(manche, i, max(1, manche["max"][i] // 16), sides[i])
            if healed:
                note(_held_event(i, "restes", f"récupère {healed} PV grâce aux Restes.", heal=healed))
        elif item == "piquants" and manche["hp"][i] > 0 and sides[i].get("talent") != "barriere":
            lost = _hurt(manche, i, manche["max"][i] // 8)
            note(_held_event(i, "piquants", f"se blesse sur ses Piquants ({lost} PV).", dmg=lost))
        elif (item in ("orbe_toxique", "orbe_flamme") and manche["turn"] == 0 and not status[i]
              and sides[i].get("talent") != "purification"):
            status[i] = "poison" if item == "orbe_toxique" else "brulure"
            note(_held_event(i, item, ("est empoisonnée par son Orbe Toxique." if item == "orbe_toxique"
                                       else "est brûlée par son Orbe Flamme."), inflict=status[i]))
        # Talents de fin de tour.
        talent = sides[i].get("talent")
        if talent == "tempo" and manche["hp"][i] > 0:
            changed, more = _change_stages(manche, sides, i, {"spe": 1}, False, used)
            if changed:
                note(_talent_event(i, "tempo", f"accélère (Tempo) : {_stage_text(changed)}.", boost=changed))
            for line in more:
                note(line)
        elif talent == "lunatique" and manche["hp"][i] > 0:
            up = [st for st in BOOST_STATS if manche["stages"][i].get(st, 0) < STAGE_MAX]
            if up:
                plus = rng.choice(up)
                minus = rng.choice([st for st in BOOST_STATS if st != plus])
                changed, more = _change_stages(manche, sides, i, {plus: 2, minus: -1}, False, used)
                if changed:
                    note(_talent_event(i, "lunatique", f"change d'humeur (Joueur lunatique) : {_stage_text(changed)}.",
                                       boost=changed))
                for line in more:
                    note(line)
    # L'âme de drake s'éteint au bout de ses tours.
    terrain = manche.get("terrain")
    if terrain:
        terrain["turns"] -= 1
        if terrain["turns"] <= 0 and min(manche["hp"]) > 0:
            note({"who": "me", "event": "fin_terrain", "text": f"L'{terrain['name']} se dissipe."})
        if terrain["turns"] <= 0:
            manche["terrain"] = None
    manche["turn"] += 1
    return log


def new_manche(me: dict, opp: dict, phase: str, lost=(False, False)) -> dict:
    hp = [max_hp(me, phase), max_hp(opp, phase)]
    return {"hp": list(hp), "max": list(hp), "turn": 0, "first": [False, False], "lost": list(lost),
            "status": [None, None], "sleep": [0, 0], "confusion": [0, 0], "used": [[], []],
            "lock": [None, None], "boosted": [False, False], "stages": [{}, {}], "potion_used": [False, False],
            "terrain": None, "recharge": [False, False], "protect_chain": [0, 0]}


def auto_battle(rng: random.Random, me: dict, opp: dict, phase: str, wins_needed: int, max_turns: int = 60) -> bool:
    """Un match entier joué par l'IA des deux côtés (simulateur, tests)."""
    wins = [0, 0]
    lost = [False, False]
    while max(wins) < wins_needed:
        manche = new_manche(me, opp, phase, lost)
        while min(manche["hp"]) > 0 and manche["turn"] < max_turns:
            mine = dict(me, stages=manche["stages"][0], status=manche["status"][0],
                        protect_chain=manche["protect_chain"][0], recharging=manche["recharge"][0])
            theirs = dict(opp, stages=manche["stages"][1], status=manche["status"][1],
                          protect_chain=manche["protect_chain"][1], recharging=manche["recharge"][1])
            play_turn(rng, manche, me, opp, choose_attack(rng, mine, theirs, phase,
                                                          hp_ratio=manche["hp"][0] / manche["max"][0],
                                                          terrain=manche.get("terrain")), phase)
        winner = 0 if manche["hp"][1] <= 0 or manche["hp"][0] > manche["hp"][1] else 1
        wins[winner] += 1
        lost[1 - winner] = True
    return wins[0] > wins[1]


def strength(side: dict, phase: str = "regular") -> float:
    """Une estimation de la force d'un camp (classements simulés entre IA)."""
    s = battle_stats(side, phase)
    power = max([m["power"] * m["acc"] / 100 for m in side["moves"] if m.get("cat") != "statut"] or [20])
    return math.log(s["hp"]) + 0.5 * math.log(max(s["atk"], s["spa"])) + 0.25 * math.log(s["def"] * s["spd"]) \
        + 0.2 * math.log(s["spe"]) + 0.3 * math.log(power)
