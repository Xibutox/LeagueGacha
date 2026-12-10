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
