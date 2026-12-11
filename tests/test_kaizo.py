"""Le mode Kaizo : règles de combat, une année complète jouée par l'IA, et
les pages (sur le split LEC des tests)."""

import importlib.util
import json
import random
from collections import Counter
from pathlib import Path

import pytest
from django.contrib.auth import get_user_model

from cards import kaizo
from cards import kaizo_rules as R
from cards.models import KaizoRecord, KaizoRun

_spec = importlib.util.spec_from_file_location("kaizo_sim", Path(__file__).parent.parent / "tools" / "kaizo_sim.py")
sim = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sim)


@pytest.fixture(scope="module")
def pool():
    return sim.synthetic_pool(random.Random(3))


def test_stats_follow_the_pokemon_formula():
    assert R.base_from_rank(0, 50) == R.BASE_MAX
    assert R.base_from_rank(49, 50) == R.BASE_MIN
    assert R.stat_value("atk", 100, 50) == 105
    assert R.stat_value("hp", 100, 50) == 160
    assert R.level_from_xp(R.xp_for(37)) == 37


def test_type_cycle():
    for i, t in enumerate(R.TYPES):
        beaten = R.TYPES[(i + 1) % len(R.TYPES)]
        assert R.type_multiplier(t, beaten) == 2
        assert R.type_multiplier(beaten, t) == 0.5
    assert R.type_multiplier(R.TYPES[0], R.TYPES[0]) == 1


def test_starting_movesets_are_fully_random():
    """Plus de règle « deux attaques du type de l'équipe » : un vrai tirage,
    avec au moins une attaque qui fait des dégâts."""
    rng = random.Random(1)
    same_type = Counter()
    for _ in range(300):
        typ = rng.choice(R.TYPES)
        moves = R.roll_moveset(rng, typ)
        assert len({m["name"] for m in moves}) == 4
        assert any(m["cat"] != "statut" for m in moves)
        same_type[sum(m["type"] == typ for m in moves)] += 1
    assert same_type[0] > 20  # des équipes sans aucune attaque de leur type
    assert len(same_type) >= 4


def test_stats_change_from_one_run_to_the_next(pool):
    team = next(iter(pool["teams"]))
    a = kaizo.make_state(pool, team, "graine-a", 2026)["pool"]["players"]
    b = kaizo.make_state(pool, team, "graine-b", 2026)["pool"]["players"]
    again = kaizo.make_state(pool, team, "graine-a", 2026)["pool"]["players"]
    assert a == again  # même graine, même partie
    differ = sum(a[k]["base"] != b[k]["base"] for k in a)
    assert differ > len(a) // 2
    for k, p in a.items():
        real = pool["players"][int(k)]["base"]
        assert R.BASE_MIN <= p["base"] <= R.BASE_MAX
        assert abs(p["base"] - real) <= real * R.BASE_SPREAD + 1
    # Le pool d'origine n'est pas modifié.
    assert pool["players"][1]["base"] == sim.synthetic_pool(random.Random(3))["players"][1]["base"]


def test_a_full_year_is_played_to_the_end(pool):
    team = next(iter(pool["teams"]))
    state = sim.play_year(pool, team, "annee-test")
    assert state["done"]
    assert state["score"] >= 0
    assert state["history"]


def test_damage_is_deterministic_for_a_seed(pool):
    team = next(iter(pool["teams"]))
    one = sim.play_year(pool, team, "meme-graine")
    two = sim.play_year(pool, team, "meme-graine")
    assert one["score"] == two["score"] and one["history"] == two["history"]


def test_the_pages(client, split):
    assert client.get("/kaizo/").status_code == 200  # page publique : classement et règles
    assert client.post("/kaizo/match/").status_code == 302  # mais jouer demande un compte
    user = get_user_model().objects.create_user("kai", password="mdp-kai-123")
    client.force_login(user)
    page = client.get("/kaizo/")
    assert page.status_code == 200 and b"kz-team" in page.content
    team_id = next(t["id"] for teams in kaizo.team_choices().values() for t in teams)
    assert client.post("/kaizo/nouvelle/", {"team": team_id}).status_code == 302
    run = KaizoRun.objects.get(user=user, status="active")
    assert client.get("/kaizo/").status_code == 200
    # Jouer les matchs jusqu'à la fin de l'année, en attaquant toujours avec la 1re attaque.
    for _ in range(4000):
        run.refresh_from_db()
        st = run.state
        if run.status != "active":
            break
        if st.get("match"):
            page = client.get("/kaizo/combat/")
            assert page.status_code == 200
            response = client.post("/kaizo/attaque/", {"move": "0"}, HTTP_ACCEPT="application/json")
            assert response.status_code == 200
            json.loads(response.content)
        elif st.get("mercato"):
            client.post("/kaizo/suite/")
        elif st["me"].get("offer"):
            client.post("/kaizo/nouvelle-attaque/", {"replace": ""})
        elif st.get("result") or not kaizo.next_match(st):
            client.post("/kaizo/suite/")
        else:
            client.post("/kaizo/match/")
    run.refresh_from_db()
    assert run.status == "finished"
    assert KaizoRecord.objects.filter(user=user).exists()
    assert client.get("/kaizo/").status_code == 200
    # Relancer : une nouvelle partie.
    assert client.post("/kaizo/relancer/").status_code == 302
    assert client.get("/kaizo/").status_code == 200


def test_minor_league_players_join_the_pool_but_not_their_teams(split):
    from esport.importer import LeaguepediaImporter
    from esport.models import GameAppearance, League, Player, Split, Team, Tournament

    lcp = League.objects.create(name="League of Legends Championship Pacific", short_name="LCP", minor=True)
    minor = Split.objects.create(league=lcp, name="LCP 2025", slug="lcp-2025", year=2025, is_playable=False)
    t = Tournament.objects.create(overview_page="LCP/2025", name="LCP 2025", league=lcp, split=minor, year=2025)
    teams = [Team.objects.create(name="CTBC Flying Oyster", short_name="CFO"),
             Team.objects.create(name="GAM Esports", short_name="GAM")]
    for i, role in enumerate(["Top", "Jungle", "Mid", "Bot", "Support"] * 2):
        p = Player.objects.create(overview_page=f"Minor{i}", ign=f"Minor{i}", role=role)
        for g in range(4):
            GameAppearance.objects.create(game_id=f"M{g}", tournament=t, player=p, team=teams[i // 5],
                                          opponent=teams[1 - i // 5].name, role=role, champion="Azir",
                                          win=(g + i // 5) % 2 == 0, kills=3, deaths=2, assists=5, gold=10000,
                                          cs=200, damage=12000, vision_score=30, team_kills=15, team_gold=50000,
                                          team_damage=60000, game_length=30.0)
    LeaguepediaImporter.compute_split_stats(minor)
    pool = kaizo.build_pool(2025)
    minors = [p for p in pool["players"].values() if p["ign"].startswith("Minor")]
    assert len(minors) == 10 and all(p["origin"] == "minor" and p["league"] == "LCP" for p in minors)
    assert {t["league"] for t in pool["teams"].values()} == {"LEC"}
    assert set(kaizo.team_choices()) == {"LEC"}
    assert not minor.cards.exists()


def _sides(pool, rng):
    side = {"members": {r: {"base": 100, "level": 50} for r in R.MEMBERS}, "items": {}, "events": {},
            "talent": "", "type": "Macro", "moves": [{"name": "Test", "type": "Mental", "cat": "physique",
                                                     "power": 60, "acc": 100}]}
    return side, dict(side, type="Agressif")


def test_attacks_with_a_side_effect_pay_for_it():
    rng = random.Random(4)
    moves = [R.roll_attack(rng) for _ in range(400)]
    with_fx = [m for m in moves if m.get("effect")]
    assert 0.25 < len(with_fx) / len(moves) < 0.45
    for m in with_fx:
        assert m["effect"] in R.EFFECTS and m["chance"] in R.EFFECT_CHANCES
        assert m["power"] <= R.POWER_MAX * R.EFFECT_POWER and m["acc"] <= R.ACC_MAX - R.EFFECT_ACC


@pytest.mark.parametrize("effect", list(R.EFFECTS))
def test_each_status_does_its_job(pool, effect):
    me, opp = _sides(pool, None)
    me = dict(me, moves=[{"name": "Coup", "type": "Mental", "cat": "physique", "power": 40, "acc": 100,
                          "effect": effect, "chance": 100}])
    manche = R.new_manche(me, opp, "regular")
    rng = random.Random(1)
    log = R.play_turn(rng, manche, me, opp, 0, "regular")
    attack = next(line for line in log if line.get("who") == "me" and "move" in line)
    assert attack["inflict"] == effect
    if effect == "confusion":
        assert manche["confusion"][1] > 0
    else:
        assert manche["status"][1] == effect
    # Plusieurs tours : l'effet se voit dans le journal.
    events = set()
    for _ in range(12):
        if min(manche["hp"]) <= 0:
            break
        events |= {line.get("event") for line in R.play_turn(rng, manche, me, opp, 0, "regular")}
    expected = {"poison": "poison", "brulure": "brulure", "paralysie": "paralysie", "sommeil": "sommeil",
                "gel": "gel", "confusion": "confusion"}[effect]
    assert expected in events or (effect == "sommeil" and "reveil" in events)


def test_a_burn_halves_physical_damage():
    me, opp = _sides(None, None)
    move = me["moves"][0]
    normal = R.damage(random.Random(2), me, opp, move, "regular", crit_roll=False)["dmg"]
    burnt = R.damage(random.Random(2), dict(me, status="brulure"), opp, move, "regular", crit_roll=False)["dmg"]
    assert burnt == pytest.approx(normal / 2, abs=1)


def test_statuses_clear_with_the_next_round():
    me, opp = _sides(None, None)
    manche = R.new_manche(me, opp, "regular")
    assert manche["status"] == [None, None] and manche["confusion"] == [0, 0]


def test_the_notebook_keeps_marks_and_notes_all_year(pool):
    team = next(iter(pool["teams"]))
    state = kaizo.make_state(pool, team, "carnet", 2026)
    rival_key = next(k for k in state["world"]["teams"] if k != state["team"])
    rival = state["world"]["teams"][rival_key]
    top = str(rival["roster"]["Top"])
    kaizo.set_player_note(state, top, "+")
    kaizo.set_player_note(state, str(rival["roster"]["Coach"]), "-")
    kaizo.set_team_note(state, rival_key, "  Très rapide,   craint le Mental  ")
    scout = kaizo.scouting(state, rival_key)
    marks = {row["role"]: row["mark"] for row in scout["roster"]}
    assert marks["Top"] == "+" and marks["Coach"] == "-" and marks["Mid"] == ""
    assert scout["note"] == "Très rapide, craint le Mental"
    # Re-cliquer efface ; on ne note pas ses propres joueurs ni sa propre équipe.
    kaizo.set_player_note(state, top, "")
    top_row = next(r for r in kaizo.scouting(state, rival_key)["roster"] if r["role"] == "Top")
    assert top_row["mark"] == ""
    mine = str(state["world"]["teams"][state["team"]]["roster"]["Top"])
    with pytest.raises(kaizo.GameError):
        kaizo.set_player_note(state, mine, "+")
    with pytest.raises(kaizo.GameError):
        kaizo.set_team_note(state, state["team"], "moi")
    with pytest.raises(kaizo.GameError):
        kaizo.set_player_note(state, top, "?")
    # Le bilan des matchs déjà joués contre l'équipe.
    state["history"] += [{"opp": rival_key, "won": True}, {"opp": rival_key, "won": False},
                         {"opp": rival_key, "won": True}]
    scout = kaizo.scouting(state, rival_key)
    assert (scout["wins"], scout["losses"]) == (2, 1)


def test_the_notebook_endpoint(client, split):
    user = get_user_model().objects.create_user("note", password="mdp-note-123")
    client.force_login(user)
    team_id = next(t["id"] for teams in kaizo.team_choices().values() for t in teams)
    client.post("/kaizo/nouvelle/", {"team": team_id})
    run = KaizoRun.objects.get(user=user, status="active")
    rival_key = next(k for k in run.state["world"]["teams"] if k != run.state["team"])
    rival = run.state["world"]["teams"][rival_key]
    response = client.post("/kaizo/carnet/", {"member": str(rival["roster"]["Mid"]), "mark": "-"},
                           HTTP_ACCEPT="application/json")
    assert response.status_code == 200
    assert client.post("/kaizo/carnet/", {"team": rival_key, "text": "Mid fragile"}).status_code == 302
    bad = client.post("/kaizo/carnet/", {"member": "inconnu", "mark": "+"}, HTTP_ACCEPT="application/json")
    assert bad.status_code == 400
    run.refresh_from_db()
    assert run.state["notes"]["players"][str(rival["roster"]["Mid"])] == "-"
    assert run.state["notes"]["teams"][rival_key] == "Mid fragile"
    page = client.get("/kaizo/")
    assert page.status_code == 200


# --------------------------------------------------------------------- Objets tenus
def _duel(me_held="", opp_held="", me_moves=None, opp_moves=None):
    base = {"members": {r: {"base": 100, "level": 50} for r in R.MEMBERS}, "items": {}, "events": {}, "talent": ""}
    move = {"name": "Coup", "type": "Mental", "cat": "physique", "power": 60, "acc": 100}
    me = dict(base, type="Macro", moves=me_moves or [move, dict(move, name="Autre", cat="spécial")], held=me_held)
    opp = dict(base, type="Agressif", moves=opp_moves or [move], held=opp_held)
    return me, opp, R.new_manche(me, opp, "regular")


def test_every_held_item_has_a_lol_icon_and_a_kind():
    assert len(R.HELD) >= 15
    for item in R.HELD.values():
        assert item["lol"].isdigit() and item["kind"] in ("bon", "risque", "mauvais") and item["text"]
    assert {v["kind"] for v in R.HELD.values()} == {"bon", "risque", "mauvais"}


def test_choice_items_boost_and_lock():
    me, opp, manche = _duel("bandeau_choix")
    plain = dict(me, held="")
    assert R.battle_stats(me, "regular")["atk"] == pytest.approx(R.battle_stats(plain, "regular")["atk"] * 1.5)
    rng = random.Random(3)
    R.play_turn(rng, manche, me, opp, 1, "regular")
    assert manche["lock"][0] == 1
    log = R.play_turn(rng, manche, me, opp, 0, "regular")  # bloqué : c'est l'attaque 1 qui part
    assert all(line["move"] == "Autre" for line in log if line.get("who") == "me" and "move" in line)
    assert R.new_manche(me, opp, "regular")["lock"] == [None, None]
    scarf = dict(me, held="mouchoir_choix")
    assert R.battle_stats(scarf, "regular")["spe"] == pytest.approx(R.battle_stats(plain, "regular")["spe"] * 1.5)
    assert R.battle_stats(dict(me, held="balle_fer"), "regular")["spe"] == pytest.approx(
        R.battle_stats(plain, "regular")["spe"] * 0.5)


def test_leftovers_heal_and_sticky_barb_hurts():
    me, opp, manche = _duel("restes", "piquants")
    manche["hp"][0] -= 10
    log = R.play_turn(random.Random(1), manche, me, opp, 0, "regular")
    items = {line["item"]: line for line in log if line.get("event") == "objet"}
    assert items["restes"]["who"] == "me" and items["restes"]["heal"] >= 1
    assert items["piquants"]["who"] == "opp" and items["piquants"]["dmg"] == manche["max"][1] // 8


def test_focus_sash_survives_one_fatal_hit():
    big = {"name": "Énorme", "type": "Mental", "cat": "physique", "power": 120, "acc": 100}
    me, opp, manche = _duel(opp_held="ceinture_force", me_moves=[big])
    me["members"] = {r: {"base": 200, "level": 100} for r in R.MEMBERS}
    manche = R.new_manche(me, opp, "regular")
    manche["hp"][1] = manche["max"][1] = 20
    R.play_turn(random.Random(2), manche, me, opp, 0, "regular")
    assert manche["hp"][1] == 1 and "ceinture_force" in manche["used"][1]


def test_life_orb_costs_hp_and_shell_bell_heals():
    me, opp, manche = _duel("orbe_vie")
    log = R.play_turn(random.Random(4), manche, me, opp, 0, "regular")
    orb = [line for line in log if line.get("item") == "orbe_vie"]
    assert orb and orb[0]["dmg"] == manche["max"][0] // 10
    me, opp, manche = _duel("grelot_coque")
    manche["hp"][0] -= 30
    log = R.play_turn(random.Random(4), manche, me, opp, 0, "regular")
    assert any(line.get("item") == "grelot_coque" and line["heal"] >= 1 for line in log)


def test_rocky_helmet_hurts_physical_attackers():
    me, opp, manche = _duel(opp_held="casque_brut")
    log = R.play_turn(random.Random(5), manche, me, opp, 0, "regular")  # attaque physique
    assert any(line.get("item") == "casque_brut" and line["victim"] == "me" for line in log)
    me, opp, manche = _duel(opp_held="casque_brut")
    log = R.play_turn(random.Random(5), manche, me, opp, 1, "regular")  # spéciale
    assert not any(line.get("item") == "casque_brut" and line["victim"] == "me" for line in log)


def test_toxic_orb_poisons_its_holder_after_the_first_turn():
    me, opp, manche = _duel("orbe_toxique")
    R.play_turn(random.Random(6), manche, me, opp, 0, "regular")
    assert manche["status"][0] == "poison"


def test_lum_berry_cures_the_first_status():
    move = {"name": "Spore", "type": "Mental", "cat": "spécial", "power": 40, "acc": 100, "effect": "sommeil",
            "chance": 100}
    me, opp, manche = _duel(opp_held="baie_prine", me_moves=[move])
    log = R.play_turn(random.Random(7), manche, me, opp, 0, "regular")
    assert manche["status"][1] is None and any(line.get("item") == "baie_prine" for line in log)


def test_held_items_are_found_and_held(pool):
    team = next(iter(pool["teams"]))
    state = sim.play_year(pool, team, "objets-tenus")
    assert len(state["me"]["bag"]) == len(set(state["me"]["bag"])) >= 1
    assert all(k in R.HELD for k in state["me"]["bag"])


def test_hold_only_what_was_found(pool):
    team = next(iter(pool["teams"]))
    run = sim.Run("tenir", kaizo.make_state(pool, team, "tenir", 2026))
    with pytest.raises(kaizo.GameError):
        kaizo.hold(run, "restes")
    run.state["me"]["bag"] = ["restes"]
    kaizo.hold(run, "restes")
    assert kaizo.my_side(run.state)["held"] == "restes"
    kaizo.hold(run, "")
    assert kaizo.my_side(run.state)["held"] == ""


def test_held_catalog_has_lol_icons(db):
    catalog = kaizo.held_catalog()
    assert catalog["restes"]["icon"].endswith("/img/item/3083.png")
    assert set(R.ROLE_ICONS) == set(R.MEMBERS)


def test_equipment_items_get_a_matching_lol_icon(db):
    icons = kaizo.item_icons()
    assert set(icons) == set(R.STAT_LABELS)
    assert icons["spe"].endswith("/img/item/1001.png")  # la vitesse : des bottes
    assert icons["atk"].endswith("/img/item/1038.png")  # l'Attaque : une épée
    assert {stat for _, stat in R.ITEMS} <= set(R.ITEM_ICON)


def test_history_rows_group_matches_by_stage(pool):
    team = next(iter(pool["teams"]))
    state = sim.play_year(pool, team, "historique")
    groups = kaizo.history_rows(state, kaizo.R.HELD)
    assert sum(len(g["rows"]) for g in groups) == len(state["history"])
    assert sum(g["wins"] for g in groups) == sum(1 for h in state["history"] if h["won"])
    assert groups[0]["stage"] == state["history"][-1]["stage"]  # le plus récent d'abord
    assert all(g["label"] for g in groups)


def test_regular_season_has_rematches(pool):
    team = next(iter(pool["teams"]))
    run = sim.Run("revanches", kaizo.make_state(pool, team, "revanches", 2026))
    kaizo.enter_stage(run)
    plan = run.state["plan"]
    others = len(kaizo.league_teams(run.state)) - 1
    assert len(plan) == min(kaizo.REGULAR_MATCHES, 2 * others)
    assert len({p["opp"] for p in plan}) == others  # chacun au moins une fois
    assert all(p["bo"] == 5 for p in plan)
    assert sum(1 for p in plan if p.get("rematch")) == len(plan) - others


def test_playoffs_are_double_elimination(pool):
    team = next(iter(pool["teams"]))
    run = sim.Run("double", kaizo.make_state(pool, team, "double", 2026))
    state = run.state
    team = state["team"]
    rng = random.Random(1)
    seeds = kaizo.league_teams(state)[:6]
    if team not in seeds:
        seeds[-1] = team
    state["stage"] = kaizo.YEAR.index(("playoffs", 1))
    state["bracket"] = {"seeds": seeds, "round": 0, "alive": True}
    state["result"] = {}
    kaizo.plan_playoff_match(state, rng)
    first = state["plan"][0]["round"]
    assert first in ("UQF", "USF")
    # Une défaite en haut : on tombe dans le bas de tableau, la saison continue.
    kaizo.advance_after_match(state, False, rng)
    assert not state.get("stage_done") and state["plan"][0]["round"].startswith("LB")
    # On gagne tout le bas de tableau, puis la grande finale.
    while state["plan"][0]["round"] != "GF":
        state["result"] = {}
        kaizo.advance_after_match(state, True, rng)
    state["result"] = {}
    kaizo.advance_after_match(state, True, rng)
    assert state["stage_done"] and state["placements"]["playoffs1"] == 1
    assert [p["round"] for p in state["bracket"]["path"]][0] == first


def test_losing_in_the_lower_bracket_eliminates(pool):
    team = next(iter(pool["teams"]))
    run = sim.Run("elimine", kaizo.make_state(pool, team, "elimine", 2026))
    state = run.state
    team = state["team"]
    rng = random.Random(2)
    seeds = [team] + [k for k in kaizo.league_teams(state) if k != team][:3]
    state["stage"] = kaizo.YEAR.index(("playoffs", 1))
    state["bracket"] = {"seeds": seeds, "round": 0, "alive": True}
    state["result"] = {}
    kaizo.plan_playoff_match(state, rng)
    kaizo.advance_after_match(state, False, rng)  # USF perdue : bas de tableau
    state["result"] = {}
    kaizo.advance_after_match(state, False, rng)  # perdue en bas : éliminés
    assert state["stage_done"] and state["placements"]["playoffs1"] in (3, 4)


def test_attack_power_is_wide_but_mostly_low():
    rng = random.Random(5)
    powers = [R.roll_power(rng) for _ in range(5000)]
    assert min(powers) >= R.POWER_MIN and max(powers) <= R.POWER_MAX
    assert min(powers) <= 20 and max(powers) >= 130
    mean = sum(powers) / len(powers)
    assert 60 < mean < 75  # plus bas que l'ancienne moyenne (80)
    assert sum(p <= 50 for p in powers) > sum(p >= 100 for p in powers)
    moves = [R.roll_attack(rng) for _ in range(500)]
    assert all(m["power"] >= R.POWER_MIN for m in moves if m["cat"] != "statut")
    assert all(m["power"] == 0 and (m.get("boost") or m.get("terrain") or m.get("protect")) for m in moves if m["cat"] == "statut")


# --------------------------------------------------------------------- Évolutions de décembre
def _side(**extra):
    base = {"members": {r: {"base": 60, "level": 30} for r in R.MEMBERS}, "items": {}, "events": {}, "talent": "",
            "type": "Macro", "moves": [{"name": "Coup", "type": "Mental", "cat": "physique", "power": 60, "acc": 100}]}
    return {**base, **extra}


def test_stats_follow_the_pokemon_order_and_never_pass_255():
    assert list(R.STAT_LABELS) == ["hp", "atk", "def", "spa", "spd", "spe"]
    assert R.MEMBERS == ["Coach", "Bot", "Top", "Mid", "Support", "Jungle"]
    assert [R.STAT_OF[m] for m in R.MEMBERS] == list(R.STAT_LABELS)
    assert R.cap_stat(40) == 40 and R.cap_stat(R.STAT_SOFT) == R.STAT_SOFT
    values = [R.cap_stat(x) for x in range(0, 2000, 7)]
    assert values == sorted(values) and max(values) < R.STAT_CAP
    # Un monstre de fin d'année, objets et événement compris, reste sous 255.
    huge = _side(members={r: {"base": 200, "level": 100} for r in R.MEMBERS},
                 items={"Bot": {"name": "X", "stat": "atk", "pct": 40}}, events={"Bot": ["En feu", 15]})
    assert all(v <= R.STAT_CAP for v in R.battle_stats(huge, "intl").values())
    # Le début de partie ne change pas.
    small = _side(members={r: {"base": 100, "level": 5} for r in R.MEMBERS})
    assert R.battle_stats(small, "regular")["atk"] == R.stat_value("atk", 100, 5)


def test_identity_is_a_pokemon_nature():
    assert len(R.IDENTITIES) == 20
    assert all(up != down and "hp" not in (up, down) for _, up, down in R.IDENTITIES.values())
    plain = R.battle_stats(_side(), "regular")
    agressive = R.battle_stats(_side(identity="agressive"), "regular")
    assert agressive["atk"] == pytest.approx(plain["atk"] * 1.1)
    assert agressive["def"] == pytest.approx(plain["def"] * 0.9)
    assert agressive["spa"] == plain["spa"]
    assert "Bunker" not in {t["name"] for t in R.TALENTS.values()}
    assert "Canon de verre" not in {t["name"] for t in R.TALENTS.values()}


def test_patches_buff_one_or_two_roles_for_everybody(pool):
    rng = random.Random(3)
    for split in (1, 2, 3):
        patch = R.roll_patch(rng, 2026, split)
        assert patch["name"].startswith("Patch 26.")
        assert 1 <= len(patch["buffs"]) <= 2
        assert all(R.PATCH_MIN <= pct <= R.PATCH_MAX for pct in patch["buffs"].values())
    patch = {"name": "Patch 26.4", "buffs": {"Top": 3}}
    plain = R.battle_stats(_side(), "regular")
    patched = R.battle_stats(_side(patch=patch), "regular")
    assert patched["def"] == pytest.approx(plain["def"] * 1.03) and patched["atk"] == plain["atk"]
    team = next(iter(pool["teams"]))
    run = sim.Run("patch", kaizo.make_state(pool, team, "patch", 2026))
    kaizo.enter_stage(run)
    assert run.state["patch"] and kaizo.my_side(run.state)["patch"] == run.state["patch"]
    rival = next(k for k in run.state["world"]["teams"] if k != run.state["team"])
    assert kaizo.opp_side(run.state, rival, 10, random.Random(1))["patch"] == run.state["patch"]


def test_boost_moves_change_stages_and_stages_change_stats():
    assert R.stage_mult(2) == 2 and R.stage_mult(-2) == 0.5 and R.stage_mult(1) == 1.5
    swords = R.make_boost(random.Random(1), ("Rage de vaincre", "Agressif", "self", {"atk": 2}))
    assert swords["cat"] == "statut" and swords["acc"] == 100 and swords["boost_text"] == "Atq ×2"
    me, opp = _side(moves=[swords]), _side()
    manche = R.new_manche(me, opp, "regular")
    log = R.play_turn(random.Random(2), manche, me, opp, 0, "regular")
    line = next(x for x in log if x.get("who") == "me")
    assert line["status_move"] and line["boost"] == {"atk": 2} and line["dmg"] == 0
    assert manche["stages"][0] == {"atk": 2}
    for _ in range(5):
        R.play_turn(random.Random(2), manche, me, opp, 0, "regular")
    assert manche["stages"][0]["atk"] == R.STAGE_MAX  # borné à +6
    boosted = R.battle_stats(dict(me, stages={"atk": 2}), "regular")
    assert boosted["atk"] == pytest.approx(R.battle_stats(me, "regular")["atk"] * 2)
    # La Poudre Blanche annule une baisse, une fois.
    screech = R.make_boost(random.Random(1), ("Feinte", "Mécanique", "opp", {"def": -2}))
    screech["acc"] = 100
    me, opp = _side(moves=[screech]), _side(held="poudre_blanche")
    manche = R.new_manche(me, opp, "regular")
    log = R.play_turn(random.Random(2), manche, me, opp, 0, "regular")
    assert manche["stages"][1] == {"def": 0} and any(x.get("item") == "poudre_blanche" for x in log)


def test_accuracy_is_mostly_85_or_more():
    rng = random.Random(4)
    moves = [R.roll_attack(rng, boost=False) for _ in range(3000)]
    plain = [m["acc"] for m in moves if not m.get("effect") and m["power"] < R.STRONG_POWER]
    assert sum(a >= 85 for a in plain) / len(plain) > 0.75  # les attaques simples
    assert sum(m["acc"] >= 85 for m in moves) / len(moves) > 0.6  # puissance et effets coûtent de la précision
    assert min(m["acc"] for m in moves) >= R.ACC_MIN - R.EFFECT_ACC


def test_potions_replace_an_attack_once_per_round(pool):
    team = next(iter(pool["teams"]))
    run = sim.Run("potion", kaizo.make_state(pool, team, "potion", 2026))
    kaizo.enter_stage(run)
    assert run.state["me"]["potions"] == {"potion": 2}
    kaizo.start_match(run)
    manche = run.state["match"]["manche"]
    with pytest.raises(kaizo.GameError):
        kaizo.play(run, 0, potion="potion")  # PV pleins
    manche["hp"][0] = 1
    match = kaizo.play(run, 0, potion="potion")
    if match is run.state.get("match") and match and match["manche"] is manche:
        assert any(line.get("event") == "soin" for line in match["log"])
        assert run.state["me"]["potions"] == {"potion": 1}
        manche["hp"][0] = max(1, manche["hp"][0] - 5)
        if manche["hp"][0] < manche["max"][0]:
            with pytest.raises(kaizo.GameError):
                kaizo.play(run, 0, potion="potion")  # une par manche
    with pytest.raises(kaizo.GameError):
        kaizo.play(run, 0, potion="potion_rechargeable")  # pas dans le sac


def test_items_are_found_after_about_a_third_of_the_matches(pool):
    team = next(iter(pool["teams"]))
    state = sim.play_year(pool, team, "butin")
    per_match = [bool(h.get("item")) + bool(h.get("held")) + bool(h.get("potion")) for h in state["history"]]
    assert max(per_match) <= 1
    assert 0.15 < sum(per_match) / len(per_match) < 0.55


def test_moves_are_learned_every_few_matches(pool):
    """Environ 4 attaques par split (une tous les 2 à 6 matchs), et non plus par rafales de niveaux."""
    team = next(iter(pool["teams"]))
    state = sim.play_year(pool, team, "rythme")
    learnset = state["me"]["learnset"]
    due = [x["match"] for x in learnset if x["match"] <= len(state["history"])]
    assert state["me"]["learned"] >= len(due)
    gaps = [b - a for a, b in zip([0] + due, due)]
    assert all(R.LEARN_MATCH_GAP[0] <= g <= R.LEARN_MATCH_GAP[1] for g in gaps)
    assert 3 <= len(due) / max(1, len(state["history"]) / 16) <= 5.5


def test_moves_are_learned_at_irregular_levels(pool):
    rng = random.Random(6)
    moves = R.roll_moveset(rng)
    learnset = R.roll_learnset(rng, 5, moves)
    gaps = [b["level"] - a["level"] for a, b in zip([{"level": 5}] + learnset, learnset)]
    assert all(2 <= g <= 5 for g in gaps) and len(set(gaps)) > 1
    assert len({x["move"]["name"] for x in learnset} | {m["name"] for m in moves}) == len(learnset) + 4
    team = next(iter(pool["teams"]))
    state = kaizo.make_state(pool, team, "apprendre", 2026)
    first = state["me"]["learnset"][0]
    assert kaizo.learn_moves(state, first["level"] - 1) is None and state["me"]["offer"] is None
    offered = kaizo.learn_moves(state, state["me"]["learnset"][2]["level"])
    assert offered and state["me"]["offer"] and len(state["me"]["offers"]) >= 1
    run = sim.Run("apprendre", state)
    waiting = len(state["me"]["offers"])
    kaizo.answer_offer(run, 0)
    assert len(state["me"]["offers"]) == waiting - 1 and state["me"]["offer"]  # la suivante
    # Les adversaires apprennent aussi : leurs attaques changent avec le niveau.
    rival = next(t for k, t in state["world"]["teams"].items() if k != state["team"])
    assert len(kaizo.moves_at(rival, 5)) == 4
    assert kaizo.moves_at(rival, 100) != kaizo.moves_at(rival, 5)


def test_old_runs_are_migrated(pool):
    team = next(iter(pool["teams"]))
    state = kaizo.make_state(pool, team, "ancienne", 2026)
    for t in state["world"]["teams"].values():
        t.pop("identity"), t.pop("learnset")
        t["talent"] = "bunker"
    for key in ("identity", "learnset", "learned", "offers", "potions"):
        state["me"].pop(key)
    state["me"]["talent"] = "verre"
    state.pop("version"), state.pop("patch")
    assert kaizo.migrate(state)
    assert state["me"]["identity"] in R.IDENTITIES and state["me"]["talent"] in R.TALENTS
    assert state["me"]["learnset"] and state["me"]["potions"]
    assert all(t["talent"] in R.TALENTS and t["identity"] for t in state["world"]["teams"].values())
    assert not kaizo.migrate(state)


def test_the_wiki(client, db):
    page = client.get("/kaizo/wiki/")
    assert page.status_code == 200
    text = page.content.decode()
    for needle in ("Identités de jeu", "Restes", "Potion de vie", "Rage de vaincre", "Brûlure", "Malade",
                   "Teamfight", "Super efficace contre"):
        assert needle in text


def test_an_empty_mercato_does_not_block_the_year(client, django_user_model, pool):
    user = django_user_model.objects.create_user("mercato-vide", password="x")
    client.force_login(user)
    team = next(iter(pool["teams"]))
    state = kaizo.make_state(pool, team, "mercato-vide", 2026)
    state["stage"] = 3
    state["mercato"] = []
    KaizoRun.objects.create(user=user, team_name="X", seed="mercato-vide", state=state)
    page = client.get("/kaizo/").content.decode()
    assert "Split suivant" in page and "Aucun agent libre" in page


def test_the_draw_comes_first_on_the_hub(client, django_user_model, pool):
    """Après une relance, la première chose affichée est le tirage : les stats
    (identité de jeu comprise), puis type, identité et talent ; les noms en petit."""
    user = django_user_model.objects.create_user("tirage", password="x")
    client.force_login(user)
    team = next(iter(pool["teams"]))
    state = kaizo.make_state(pool, team, "tirage", 2026)
    state["me"]["identity"] = "agressive"
    KaizoRun.objects.create(user=user, team_name="X", seed="tirage", state=state)
    page = client.get("/kaizo/").content.decode()
    assert page.index("Ton tirage") < page.index("Ton équipe") and "kz-draw is-fresh" in page
    sheet = kaizo.team_sheet(state)
    assert [m["stat"] for m in sheet] == ["hp", "atk", "def", "spa", "spd", "spe"]
    atk = next(m for m in sheet if m["stat"] == "atk")
    defense = next(m for m in sheet if m["stat"] == "def")
    assert atk["nature"] == "+" and defense["nature"] == "-"
    assert f"<b>{sum(m['value'] for m in sheet)}</b>" in page


# --------------------------------------------------------------------- Talents à la Pokémon
def _hit(name="Coup", typ="Mental", power=60, acc=100, cat="physique", **extra):
    return {"name": name, "type": typ, "cat": cat, "power": power, "acc": acc, **extra}


def _first_turn(me, opp, move=0, seed=1):
    manche = R.new_manche(me, opp, "regular")
    log = R.play_turn(random.Random(seed), manche, me, opp, move, "regular")
    return manche, log


def test_every_talent_is_described_and_the_old_ones_are_gone():
    for key in ("saison", "playoffs", "inter", "premier_sang", "tilt", "eclair", "regulier", "sniper"):
        assert key not in R.TALENTS
    assert len(R.TALENTS) >= 30
    assert all(t["family"] in R.TALENT_FAMILIES and t["text"] for t in R.TALENTS.values())


def test_stat_trading_talents_double_one_stat_and_halve_another():
    plain = R.battle_stats(_side(), "regular")
    carry = R.battle_stats(_side(talent="hyper_carry"), "regular")
    assert carry["atk"] == pytest.approx(plain["atk"] * 2) and carry["def"] == pytest.approx(plain["def"] * 0.5)
    scaling = _side(talent="scaling")
    assert R.battle_stats(dict(scaling, turn=0), "regular")["atk"] == pytest.approx(plain["atk"] * 0.5)
    assert R.battle_stats(dict(scaling, turn=2), "regular")["atk"] == pytest.approx(plain["atk"] * 1.5)
    rage = _side(talent="rage")
    assert R.battle_stats(dict(rage, status="poison"), "regular")["spa"] == pytest.approx(plain["spa"] * 1.5)


def test_the_draw_shows_stat_trading_talents(pool):
    team = next(iter(pool["teams"]))
    state = kaizo.make_state(pool, team, "carry", 2026)
    state["me"]["talent"], state["me"]["identity"] = "hyper_carry", ""
    sheet = {m["stat"]: m for m in kaizo.team_sheet(state)}
    state["me"]["talent"] = "oeil_lynx"
    plain = {m["stat"]: m for m in kaizo.team_sheet(state)}
    assert sheet["atk"]["talent_x"] == "×2" and sheet["def"]["talent_x"] == "×0,5" and not sheet["hp"]["talent_x"]
    assert sheet["atk"]["value"] in (plain["atk"]["value"] * 2, plain["atk"]["value"] * 2 + 1)


def test_drake_souls_boost_a_type_for_both_teams():
    me = _side(talent="ame_infernale", moves=[_hit(typ="Agressif")])
    opp = _side(moves=[_hit(typ="Agressif")])
    manche, log = _first_turn(me, opp)
    assert manche["terrain"]["type"] == "Agressif"
    assert any(x.get("event") == "talent" and x.get("terrain") == "Agressif" for x in log)
    attacker, defender = dict(me, talent=""), dict(opp)
    with_soul = R.move_mult(attacker, defender, me["moves"][0], terrain={"type": "Agressif"})
    assert with_soul == pytest.approx(R.move_mult(attacker, defender, me["moves"][0]) * R.TERRAIN_MULT)
    # Elle s'éteint au bout de 5 tours.
    for _ in range(R.TERRAIN_TURNS):
        manche["hp"] = list(manche["max"])
        R.play_turn(random.Random(2), manche, me, opp, 0, "regular")
    assert manche["terrain"] is None


def test_the_drake_moves_summon_a_soul():
    move = R.make_terrain_move(("Drake hextech", "Mécanique"))
    assert move["cat"] == "statut" and move["terrain"] == "Mécanique" and "×1,5" in move["terrain_text"]
    me, opp = _side(moves=[move]), _side()
    manche, log = _first_turn(me, opp)
    assert manche["terrain"]["type"] == "Mécanique" and manche["terrain"]["turns"] == R.TERRAIN_TURNS - 1
    long = _side(moves=[move], talent="controle_objectifs")
    manche, _ = _first_turn(long, opp)
    assert manche["terrain"]["turns"] == R.TERRAIN_TURNS_LONG - 1
    rng = random.Random(3)
    assert any(R.roll_attack(rng, boost=True).get("terrain") for _ in range(200))


def test_all_in_moves_lower_your_own_stats_and_contre_jeu_reverses_it():
    rng = random.Random(5)
    drops = [m for m in (R.roll_attack(rng, boost=False) for _ in range(2000)) if m.get("drop")]
    assert 0.08 < len(drops) / 2000 < 0.16
    assert all(m["power"] >= R.DROP_POWER_MIN and not m.get("effect") and m["drop_text"].startswith("puis")
               for m in drops)
    overheat = _hit(cat="spéciale", power=130, drop={"spa": -2}, drop_text="puis −2 Atq Spé")
    manche, log = _first_turn(_side(moves=[overheat]), _side())
    assert manche["stages"][0] == {"spa": -2}
    assert next(x for x in log if x.get("who") == "me" and x.get("move"))["drop"] == {"spa": -2}
    manche, _ = _first_turn(_side(moves=[overheat], talent="contre_jeu"), _side())
    assert manche["stages"][0] == {"spa": 2}


def _screech(stats=None):
    move = R.make_boost(random.Random(1), ("Feinte", "Mécanique", "opp", stats or {"def": -2}))
    move["acc"] = 100
    return move


def test_stat_change_talents():
    # Ténacité : l'adversaire ne baisse pas ses stats.
    manche, log = _first_turn(_side(moves=[_screech()]), _side(talent="tenacite"))
    assert manche["stages"][1] == {} and any(x.get("talent") == "tenacite" for x in log)
    # Boule de neige : ×2.
    swords = R.make_boost(random.Random(1), ("Rage de vaincre", "Agressif", "self", {"atk": 2}))
    manche, _ = _first_turn(_side(moves=[swords], talent="boule_de_neige"), _side())
    assert manche["stages"][0] == {"atk": 4}
    # Esprit de revanche : une baisse subie donne +2 Atq et +2 Atq Spé.
    manche, log = _first_turn(_side(moves=[_screech()]), _side(talent="revanche"))
    assert manche["stages"][1] == {"def": -2, "atk": 2, "spa": 2}
    # Aura de champion : la meilleure stat d'attaque adverse −1 dès l'entrée.
    manche, log = _first_turn(_side(talent="aura"), _side())
    assert manche["stages"][1] in ({"atk": -1}, {"spa": -1})
    # Tempo : +1 Vitesse par tour.
    manche, _ = _first_turn(_side(talent="tempo"), _side())
    assert manche["stages"][0] == {"spe": 1}
    # Joueur lunatique : +2 et −1.
    manche, _ = _first_turn(_side(talent="lunatique"), _side())
    assert sorted(manche["stages"][0].values()) == [-1, 2]
    # Jouer son jeu : on ignore les étages adverses.
    unaware = R.damage(random.Random(1), _side(talent="jouer_son_jeu"), _side(stages={"def": 6}),
                       _hit(), "regular", crit_roll=False)
    plain = R.damage(random.Random(1), _side(), _side(), _hit(), "regular", crit_roll=False)
    assert unaware["dmg"] == plain["dmg"]


def test_status_immunity_and_barrier():
    toxic = _hit(effect="poison", effect_name="Poison", chance=100)
    manche, _ = _first_turn(_side(moves=[toxic]), _side(talent="purification"))
    assert manche["status"][1] is None
    manche, _ = _first_turn(_side(moves=[toxic]), _side())
    assert manche["status"][1] == "poison"
    manche, _ = _first_turn(_side(moves=[toxic], talent="force_brute"), _side())
    assert manche["status"][1] is None  # Force brute : plus d'effet secondaire
    manche, log = _first_turn(_side(moves=[toxic]), _side(talent="barriere", moves=[_hit(power=10)]))
    assert not any(x.get("event") == "poison" for x in log)


def test_accuracy_talents():
    miss = _hit(acc=50)
    assert R.accuracy(_side(talent="oeil_lynx"), _side(), miss) == pytest.approx(65)
    assert R.accuracy(_side(talent="pile_ou_face"), _side(), miss) == pytest.approx(40)
    assert R.accuracy(_side(), _side(talent="corps_a_corps"), _hit(acc=1)) is None
    hits = sum(R.damage(random.Random(i), _side(talent="corps_a_corps"), _side(), _hit(acc=1), "regular")["hit"]
               for i in range(50))
    assert hits == 50
    assert R.move_mult(_side(talent="pile_ou_face"), _side(), _hit()) == pytest.approx(
        R.move_mult(_side(), _side(), _hit()) * 1.5)


def test_damage_talents():
    me, foe = _side(type="Agressif"), _side(type="Défensif")
    base = R.move_mult(me, foe, _hit(typ="Agressif", power=50))
    assert R.move_mult(dict(me, talent="one_trick"), foe, _hit(typ="Agressif", power=50)) == pytest.approx(
        base / R.STAB * 2)
    assert R.move_mult(dict(me, talent="poke"), foe, _hit(typ="Agressif", power=50)) == pytest.approx(base * 1.5)
    assert R.move_mult(dict(me, talent="poke"), foe, _hit(typ="Agressif", power=80)) == pytest.approx(base)
    weak = _hit(typ=R.TYPES[(R.TYPES.index("Défensif") + 1) % 5])  # le type que Défensif bat
    assert R.type_multiplier(weak["type"], "Défensif") < 1
    assert R.move_mult(dict(me, talent="hors_meta"), foe, weak) == pytest.approx(R.move_mult(me, foe, weak) * 2)
    strong = _hit(typ=R.TYPES[(R.TYPES.index("Défensif") - 1) % 5])
    assert R.move_mult(me, dict(foe, talent="blind_pick"), strong) == pytest.approx(
        R.move_mult(me, foe, strong) * 0.75)
    assert R.move_mult(dict(me, talent="remontada"), foe, _hit(), hp_ratio=0.3) == pytest.approx(
        R.move_mult(me, foe, _hit()) * 1.5)


def test_stase_troll_and_life_steal():
    nuke = _hit(power=150)
    weak = _side(members={r: {"base": 10, "level": 5} for r in R.MEMBERS}, talent="stase")
    strong = _side(members={r: {"base": 200, "level": 60} for r in R.MEMBERS}, moves=[nuke])
    manche, log = _first_turn(strong, dict(weak, moves=[_hit(power=10)]))
    assert manche["hp"][1] == 1 and any(x.get("talent") == "stase" for x in log)
    # Troll : la plus lente passe quand même en premier avec une attaque de statut.
    slow = _side(members={**_side()["members"], "Jungle": {"base": 10, "level": 5}}, talent="troll",
                 moves=[_screech()])
    fast = _side(members={**_side()["members"], "Jungle": {"base": 200, "level": 60}})
    _, log = _first_turn(slow, fast)
    assert next(x for x in log if x.get("move"))["who"] == "me"
    # Vol de vie : un quart des dégâts.
    manche, log = _first_turn(_side(talent="vol_de_vie"), _side(moves=[_hit(power=80)]))
    assert any(x.get("talent") == "vol_de_vie" for x in log) or manche["hp"][0] == manche["max"][0]


def test_the_wiki_lists_talent_families_and_drake_souls(client, db):
    text = client.get("/kaizo/wiki/").content.decode()
    for needle in ("Échanges de stats", "Âme infernale", "Drake hextech", "Contre-jeu", "tout donner"):
        assert needle in text


def test_old_talents_are_replaced_in_running_games(pool):
    team = next(iter(pool["teams"]))
    state = kaizo.make_state(pool, team, "vieux-talent", 2026)
    state["me"]["talent"] = "sniper"
    for t in state["world"]["teams"].values():
        t["talent"] = "saison"
    assert kaizo.migrate(state)
    assert state["me"]["talent"] in R.TALENTS
    assert all(t["talent"] in R.TALENTS for t in state["world"]["teams"].values())


# --------------------------------------------------------------------- Abri, contrecoup, recharge
def test_protect_recoil_and_recharge_moves_are_rolled():
    rng = random.Random(9)
    moves = [R.roll_attack(rng) for _ in range(4000)]
    protects = [m for m in moves if m.get("protect")]
    recoils = [m for m in moves if m.get("recoil")]
    recharges = [m for m in moves if m.get("recharge")]
    assert protects and recoils and recharges
    assert all(m["cat"] == "statut" and m["power"] == 0 for m in protects)
    assert all(m["power"] >= R.RECOIL_POWER_MIN and m["recoil"] in R.RECOIL_CHOICES for m in recoils)
    assert all(m["power"] == R.RECHARGE_POWER and not m.get("effect") for m in recharges)
    assert not any(m.get("recoil") and (m.get("drop") or m.get("recharge")) for m in moves)


def test_protect_blocks_the_attack_and_goes_first():
    shield = R.make_protect_move(("Stase de Zhonya", "Défensif"))
    slow = _side(members={**_side()["members"], "Jungle": {"base": 10, "level": 5}}, moves=[shield])
    manche, log = _first_turn(slow, _side(moves=[_hit(power=150)]))
    assert manche["hp"][0] == manche["max"][0]
    lines = [x for x in log if x.get("move")]
    assert lines[0]["who"] == "me" and lines[0]["protect"] and lines[0]["hit"]
    assert lines[1]["blocked"]
    # Enchaînée : une chance sur 3, puis sur 9 ; on mesure sur plusieurs tours.
    successes = 0
    for seed in range(300):
        manche = R.new_manche(slow, _side(moves=[_hit(power=1)]), "regular")
        R.play_turn(random.Random(seed), manche, slow, _side(moves=[_hit(power=1)]), 0, "regular")
        log = R.play_turn(random.Random(seed + 1000), manche, slow, _side(moves=[_hit(power=1)]), 0, "regular")
        successes += next(x for x in log if x.get("protect"))["hit"]
    assert 60 < successes < 140  # ≈ 100
    # Les boosts sur soi passent quand même.
    swords = R.make_boost(random.Random(1), ("Rage de vaincre", "Agressif", "self", {"atk": 2}))
    manche, _ = _first_turn(_side(moves=[shield]), _side(moves=[swords]))
    assert manche["stages"][1] == {"atk": 2}


def test_recoil_hurts_the_attacker_unless_juggernaut():
    brave = _hit(power=120, recoil=1 / 3, recoil_text="Contrecoup 1/3 des dégâts")
    opp = _side(moves=[_hit(power=1)])
    manche, log = _first_turn(_side(moves=[brave]), opp)
    line = next(x for x in log if x.get("who") == "me" and x.get("move"))
    assert line["recoil"] == max(1, int(line["dmg"] / 3))
    for talent in ("juggernaut", "barriere"):
        manche, log = _first_turn(_side(moves=[brave], talent=talent), opp)
        assert "recoil" not in next(x for x in log if x.get("who") == "me" and x.get("move"))


def test_recharge_skips_the_next_turn():
    beam = _hit(power=150, recharge=True, recharge_text="Recharge")
    me = _side(moves=[beam])
    opp = _side(members={r: {"base": 250, "level": 90} for r in R.MEMBERS}, moves=[_hit(power=1)])
    manche, log = _first_turn(me, opp)
    assert manche["recharge"][0]
    log = R.play_turn(random.Random(2), manche, me, opp, 0, "regular")
    assert any(x.get("event") == "recharge" and x["who"] == "me" for x in log)
    assert not any(x.get("who") == "me" and x.get("move") for x in log)
    assert not manche["recharge"][0]


def test_the_player_can_pass_a_recharge_turn(client, django_user_model, pool):
    user = django_user_model.objects.create_user("recharge", password="x")
    client.force_login(user)
    team = next(iter(pool["teams"]))
    run = KaizoRun.objects.create(user=user, team_name="X", seed="recharge",
                                  state=kaizo.make_state(pool, team, "recharge", 2026))
    kaizo.enter_stage(run)
    kaizo.start_match(run)
    run.state["match"]["manche"]["recharge"] = [True, False]
    run.save()
    match = kaizo.play(run, 0)
    assert any(x.get("event") == "recharge" for x in match["log"])


# --------------------------------------------------------------------- Boutique et carnet
def _client_run(client, django_user_model, pool, name):
    user = django_user_model.objects.create_user(name, password="x")
    client.force_login(user)
    team = next(iter(pool["teams"]))
    return KaizoRun.objects.create(user=user, team_name="X", seed=name, state=kaizo.make_state(pool, team, name, 2026))


def test_the_shop_opens_after_a_match_and_sells_potions(client, django_user_model, pool):
    run = _client_run(client, django_user_model, pool, "boutique")
    with pytest.raises(kaizo.GameError):
        kaizo.buy_potion(run, "potion")  # pas de match joué
    run.state["result"] = {"kind": "match", "won": True, "wins": [3, 1], "opp": "Y", "money": 300}
    run.state["me"]["money"] = 1000
    run.state["me"]["potions"] = {"potion": 2}
    run.save()
    page = client.get("/kaizo/").content.decode()
    assert "Boutique" in page and "150 $" in page
    response = client.post("/kaizo/boutique/", {"potion": "biscuit"})
    assert response.status_code == 302
    run.refresh_from_db()
    assert run.state["me"]["money"] == 650 and run.state["me"]["potions"] == {"potion": 2, "biscuit": 1}
    with pytest.raises(kaizo.GameError):
        kaizo.buy_potion(run, "potion_rechargeable")  # 800 $ > 650 $
    run.state["me"]["money"] = 10_000
    kaizo.buy_potion(run, "potion")
    kaizo.buy_potion(run, "potion")
    with pytest.raises(kaizo.GameError):
        kaizo.buy_potion(run, "potion")  # sac plein (5)
    with pytest.raises(kaizo.GameError):
        kaizo.buy_potion(run, "elixir")
    run.state["result"] = None
    assert not kaizo.shop_open(run.state)


def test_the_opponent_notes_are_folded_before_the_match(client, django_user_model, pool):
    run = _client_run(client, django_user_model, pool, "carnet-replie")
    kaizo.enter_stage(run)
    run.save()
    page = client.get("/kaizo/").content.decode()
    assert '<details class="kz-scout">' in page and "Carnet sur" in page
    assert page.index("Jouer le match") < page.index('<details class="kz-scout">')


# --------------------------------------------------------------------- XP, équipement d'un clic, coachs
def test_xp_progress_bar(pool):
    state = kaizo.make_state(pool, next(iter(pool["teams"])), "xp", 2026)
    state["me"]["xp"] = R.xp_for(10) + (R.xp_for(11) - R.xp_for(10)) / 4
    bar = kaizo.xp_progress(state)
    assert bar["level"] == 10 and bar["next"] == 11 and bar["pct"] == pytest.approx(25, abs=0.2)
    assert bar["need"] == int(R.xp_for(11) - R.xp_for(10))


def test_a_found_item_can_be_equipped_in_one_click(client, django_user_model, pool):
    run = _client_run(client, django_user_model, pool, "equipe-vite")
    item = {"name": "Lame test", "stat": "atk", "pct": 12}
    run.state["me"]["items"].append(item)
    run.state["result"] = {"kind": "match", "won": True, "wins": [3, 0], "opp": "Y", "money": 300, "item": item,
                           "xp": 40}
    run.save()
    page = client.get("/kaizo/").content.decode()
    assert "Équiper (Bot)" in page and "+40 XP" in page
    index = run.state["me"]["items"].index(item)
    client.post("/kaizo/objet/", {"item": index, "role": "Bot"})
    run.refresh_from_db()
    assert run.state["me"]["members"]["Bot"]["item"] == item
    assert 'name="item" value="%d"' % index not in client.get("/kaizo/").content.decode()


def test_running_games_get_the_imported_coach_and_photos(db, pool):
    from esport.models import Coach, Team

    team = Team.objects.create(name="G2 Esports", short_name="G2")
    state = kaizo.make_state(pool, next(iter(pool["teams"])), "staff", 2026)
    state["pool"]["coaches"]["t999"] = {"id": "t999", "name": "Staff de G2", "ign": "Staff de G2",
                                        "team_id": team.pk, "photo": ""}
    Coach.objects.create(overview_page="Dylan Falco", name="Dylan Falco", team=team)
    assert kaizo.refresh_pool(state)
    assert state["pool"]["coaches"]["t999"]["ign"] == "Dylan Falco"
    assert not kaizo.refresh_pool(state)  # une fois par jour


def test_stat_changes_read_as_multipliers():
    assert R.mult_text(1) == "×1,5" and R.mult_text(2) == "×2" and R.mult_text(-1) == "×0,67" and R.mult_text(-2) == "×0,5"
    assert R.drop_text({"def": -1, "spd": -1}) == "puis Déf ×0,67, Déf Spé ×0,67"
    assert R.boost_text({"target": "opp", "stats": {"spe": -1}}) == "Vit ×0,67 adverse"


def test_running_games_get_the_new_move_texts(pool):
    state = kaizo.make_state(pool, next(iter(pool["teams"])), "textes", 2026)
    state["me"]["moves"][1] = {"name": "X", "type": "Macro", "cat": "physique", "power": 120, "acc": 100,
                               "drop": {"atk": -2}, "drop_text": "puis −2 Atq"}
    state["version"] = 2
    assert kaizo.migrate(state)
    assert state["me"]["moves"][1]["drop_text"] == "puis Atq ×0,5"


# --------------------------------------------------------------------- Relance d'un clic, tableaux
def test_next_match_in_one_click(client, django_user_model, pool):
    run = _client_run(client, django_user_model, pool, "un-clic")
    kaizo.enter_stage(run)
    kaizo.start_match(run)
    run.state["match"]["wins"] = [2, 0]
    kaizo.end_match(run, True, random.Random(1))
    run.save()
    page = client.get("/kaizo/").content.decode()
    assert "Match suivant" in page and 'name="play" value="1"' in page
    response = client.post("/kaizo/suite/", {"play": "1"})
    assert response.status_code == 302 and response.url.endswith("/kaizo/combat/")
    run.refresh_from_db()
    assert run.state["match"] and not run.state["result"]


def _year_until(pool, seed, kind):
    """Une année simulée, arrêtée au premier match d'une étape donnée."""
    rng = random.Random(seed)
    big = sim.synthetic_pool(rng)
    team = next(k for k, t in big["teams"].items() if t["league"] == "LEC" and t["tier"] == "top")
    run = sim.Run(seed, kaizo.make_state(big, team, seed, 2026))
    kaizo.enter_stage(run)
    for _ in range(4000):
        stage = kaizo.current_stage(run.state)
        if stage is None or (stage[0] == kind and kaizo.next_match(run.state)):
            return run
        if run.state.get("result") or kaizo.next_match(run.state) is None:
            kaizo.continue_run(run)
            continue
        kaizo.start_match(run)
        kaizo.end_match(run, True, random.Random(len(run.state["history"])))
    return run


def test_playoffs_are_a_full_double_elimination_bracket():
    run = _year_until(None, "tableau", "playoffs")
    b = run.state["bracket"]
    assert b and len(b["matches"]) == len(kaizo.BRACKETS[len(b["seeds"])])
    me = run.state["team"]
    planned = kaizo.next_match(run.state)
    current = next(m for m in b["matches"] if m["id"] == planned["bracket_id"])
    assert me in (current["a"], current["b"]) and planned["opp"] in (current["a"], current["b"])
    # Une défaite dans le haut de tableau renvoie dans le bas ; tout le tableau finit par être joué.
    rng = random.Random(3)
    for _ in range(10):
        if kaizo.current_stage(run.state)[0] != "playoffs" or not kaizo.next_match(run.state):
            break
        kaizo.start_match(run)
        kaizo.end_match(run, False, rng)
        if run.state.get("stage_done"):
            break
        kaizo.continue_run(run)
    assert all(m["winner"] for m in b["matches"])
    assert run.state["placements"]


def test_the_hub_shows_the_bracket(client, django_user_model, pool):
    run = _year_until(None, "graphe", "playoffs")
    user = django_user_model.objects.create_user("graphe", password="x")
    client.force_login(user)
    KaizoRun.objects.create(user=user, team_name="X", seed="graphe", state=run.state)
    page = client.get("/kaizo/").content.decode()
    assert "Playoffs du split 1" in page and "kz-bm is-mine is-current" in page and "Tableau bas" in page


def test_international_knockout_is_a_bracket(client, django_user_model):
    run = _year_until(None, "mondial", "intl")
    stage = kaizo.current_stage(run.state)
    assert stage[0] == "intl"
    rng = random.Random(4)
    for _ in range(3):  # la phase de groupes, gagnée
        kaizo.start_match(run)
        kaizo.end_match(run, True, rng)
        kaizo.continue_run(run)
    ev = run.state["intl"]
    assert ev["matches"] and run.state["team"] in ev["seeds"]
    view = __import__("cards.kaizo_views", fromlist=["x"]).competition_view(run.state)
    assert view["group"] and view["upper"] and view["upper"][-1]["label"] == "Finale"
