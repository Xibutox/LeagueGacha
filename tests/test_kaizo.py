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
    for _ in range(400):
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
