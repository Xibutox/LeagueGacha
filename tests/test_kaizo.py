"""Le mode Kaizo : règles de combat, une année complète jouée par l'IA, et
les pages (sur le split LEC des tests)."""

import importlib.util
import json
import random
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


def test_a_moveset_is_half_the_team_type():
    rng = random.Random(1)
    for _ in range(50):
        typ = rng.choice(R.TYPES)
        moves = R.roll_moveset(rng, typ)
        assert len({m["name"] for m in moves}) == 4
        assert sum(m["type"] == typ for m in moves) == 2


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
    assert kaizo.scouting(state, rival_key)["roster"][0]["mark"] == ""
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
    assert all(m["power"] >= R.POWER_MIN for m in moves)
