"""Simulateur du mode Kaizo : des années entières jouées par l'IA, sur un
pool de joueurs synthétique (ou celui de la base avec --base).

    DJANGO_SETTINGS_MODULE=tests.settings python tools/kaizo_sim.py [parties]
"""
import os
import random
import sys
from collections import Counter

import django

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
django.setup()

from cards import kaizo, kaizo_rules as R  # noqa: E402

LEAGUES = {"LCK": 10, "LPL": 14, "LEC": 10, "LCS": 8}


def synthetic_pool(rng):
    teams, players, coaches = {}, {}, {}
    tid = pid = 0
    for league, n in LEAGUES.items():
        for i in range(n):
            tid += 1
            teams[tid] = {"id": tid, "name": f"{league}-{i}", "short": f"{league[0]}{i}", "league": league,
                          "tier": "top" if i < 3 else "mid", "win_rate": rng.random()}
            for role in kaizo.ROLES5:
                for _ in range(2 if rng.random() < 0.3 else 1):
                    pid += 1
                    players[pid] = {"id": pid, "ign": f"P{pid}", "role": role, "score": rng.random(),
                                    "origin": "top" if i < 3 else "no_intl", "league": league, "team": "", "photo": ""}
            coaches[f"c{tid}"] = {"id": f"c{tid}", "name": f"Coach {tid}", "team_id": tid, "role": "Coach",
                                  "ign": f"Coach {tid}", "origin": "top", "team": ""}
    for role in kaizo.ROLES5:
        ranked = sorted((p for p in players.values() if p["role"] == role), key=lambda p: -p["score"])
        for rank, p in enumerate(ranked):
            p["base"] = R.base_from_rank(rank, len(ranked))
    for rank, c in enumerate(sorted(coaches.values(), key=lambda c: -teams[c["team_id"]]["win_rate"])):
        c["base"] = R.base_from_rank(rank, len(coaches))
    return {"players": players, "teams": teams, "coaches": coaches}


class Run:
    simulated = True

    def __init__(self, seed, state):
        self.seed, self.state, self.status, self.score = seed, state, "active", 0


def play_year(pool, team_id, seed):
    run = Run(seed, kaizo.make_state(pool, team_id, seed, 2026))
    kaizo.enter_stage(run)
    guard = 0
    while not run.state["done"] and guard < 5000:
        guard += 1
        st = run.state
        if st.get("match"):
            match = st["match"]
            manche = match["manche"]
            ratio = manche["hp"][0] / manche["max"][0]
            potions = st["me"].get("potions") or {}
            if ratio < 0.35 and potions and not (manche.get("potion_used") or [False])[0]:
                # La plus grosse potion du sac, une fois par manche.
                best = max(potions, key=lambda p: R.POTIONS[p]["heal"])
                kaizo.play(run, 0, potion=best)
                continue
            me = dict(kaizo.my_side(st, match["me_events"]), stages=(manche.get("stages") or [{}, {}])[0],
                      status=(manche.get("status") or [None, None])[0], turn=manche.get("turn", 0))
            opp = dict(match["opp_side"], stages=(manche.get("stages") or [{}, {}])[1],
                       status=(manche.get("status") or [None, None])[1], turn=manche.get("turn", 0))
            move = R.choose_attack(random.Random(guard), me, opp, match["phase"], 0.1, hp_ratio=ratio,
                                   terrain=manche.get("terrain"))
            kaizo.play(run, move)
        elif st.get("mercato"):
            affordable = [i for i, o in enumerate(st["mercato"]) if o["price"] <= st["me"]["money"]]
            if affordable:
                best = max(affordable, key=lambda i: st["mercato"][i]["potential"][1])
                kaizo.buy(run, best)
            else:
                kaizo.continue_run(run)
        elif st["me"].get("offer"):
            # Garder les 4 meilleures (3 attaques qui frappent fort et un boost).
            me = st["me"]
            offer = me["offer"]
            picked = kaizo.moves_at({"moves": me["moves"] + [offer], "type": me["type"], "learnset": []}, 0)
            out = [i for i, m in enumerate(me["moves"]) if m not in picked]
            kaizo.answer_offer(run, out[0] if offer in picked and out else None)
        elif st.get("result") or not kaizo.next_match(st):
            # Tenir le premier bon objet trouvé (Restes, Ceinture Pro…), sans
            # jouer les objets à double tranchant ni les objets piégés.
            good = [k for k in st["me"].get("bag", []) if R.HELD[k]["kind"] == "bon"]
            if good and not st["me"].get("held"):
                kaizo.hold(run, good[0])
            kaizo.continue_run(run)
        else:
            kaizo.start_match(run)
    return run.state


def main(n=200):
    rng = random.Random(1)
    pool = synthetic_pool(rng)
    lec = [t for t, v in pool["teams"].items() if v["league"] == "LEC"]
    scores, worlds, titles, levels = [], 0, Counter(), []
    for i in range(n):
        st = play_year(pool, lec[i % len(lec)], f"sim{i}")
        scores.append(st["score"])
        worlds += st["placements"].get("Worlds") == 1
        for k, v in st["placements"].items():
            if v == 1:
                titles[k] += 1
        levels.append(round(kaizo.team_level_of(st)))
    scores.sort()
    print(f"{n} années — score médian {scores[n // 2]}, p90 {scores[int(n * 0.9)]}, max {scores[-1]}")
    print(f"Worlds gagnés : {worlds} ({worlds / n:.1%}) ; titres : {dict(titles)}")
    print(f"Niveau d'équipe final médian : {sorted(levels)[n // 2]}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 200)


def diagnose(n=100):
    rng = random.Random(1)
    pool = synthetic_pool(rng)
    lec = [t for t, v in pool["teams"].items() if v["league"] == "LEC"]
    c = Counter()
    for i in range(n):
        st = play_year(pool, lec[i % len(lec)], f"d{i}")
        for h in st["history"]:
            stage = kaizo.YEAR[h["stage"]]
            key = f"{stage[0]}{stage[1] if stage[0] != 'intl' else ''}"
            c[key + "_n"] += 1
            c[key + "_w"] += h["won"]
        for s in (1, 2, 3):
            if f"playoffs{s}" in st["placements"]:
                c[f"PO{s}_qualif"] += 1
    for key in sorted(k[:-2] for k in c if k.endswith("_n")):
        print(f"{key:12s} {c[key + '_w'] / c[key + '_n']:.0%} de victoires sur {c[key + '_n']} matchs")
    print({k: v for k, v in c.items() if "qualif" in k})
