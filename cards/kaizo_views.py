"""Les pages du mode Kaizo (cards/kaizo.py)."""
from __future__ import annotations

from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_POST

from . import kaizo
from . import kaizo_rules as R
from esport.models import Team

from .models import KaizoRecord, KaizoRun
from .services import GameError


def _locked_run(user) -> KaizoRun | None:
    return KaizoRun.objects.select_for_update().filter(user=user, status=KaizoRun.Status.ACTIVE).first()


def _action(view):
    """Une action sur la partie en cours, verrouillée, avec les erreurs du jeu en message."""
    @wraps(view)
    def wrapper(request, *args, **kwargs):
        try:
            with transaction.atomic():
                run = _locked_run(request.user)
                if run is None:
                    raise GameError("Aucune partie en cours.")
                response = view(request, run, *args, **kwargs)
                run.save()
                return response
        except GameError as exc:
            if request.headers.get("Accept") == "application/json":
                return JsonResponse({"error": str(exc)}, status=400)
            messages.error(request, str(exc))
            return redirect("cards:kaizo")
    return login_required(require_POST(wrapper))


def kaizo_home(request):
    run = kaizo.active_run(request.user) if request.user.is_authenticated else None
    ctx = {"leaderboard": kaizo.leaderboard(), "types": R.TYPES, "type_colors": R.TYPE_COLORS,
           "record": KaizoRecord.objects.filter(user=request.user).first() if request.user.is_authenticated else None}
    if run is None:
        ctx["choices"] = kaizo.team_choices()
        last = (KaizoRun.objects.filter(user=request.user, status=KaizoRun.Status.FINISHED).first()
                if request.user.is_authenticated else None)
        ctx["last"] = last
        return render(request, "cards/kaizo.html", ctx)
    state = run.state
    if state.get("match"):
        return redirect("cards:kaizo_combat")
    stage = kaizo.current_stage(state)
    planned = kaizo.next_match(state)
    opp = state["world"]["teams"][planned["opp"]] if planned else None
    me = state["me"]
    sheet = kaizo.team_sheet(state)
    ctx.update({
        "run": run, "state": state, "stage": kaizo.stage_label(stage) if stage else "Fin de l'année",
        "sheet": sheet, "sheet_total": sum(m["value"] for m in sheet), "identity_pct": R.IDENTITY_PCT,
        "stab_label": "×2" if me.get("talent") == "one_trick" else "×1.5",
        "me": me, "talent": R.TALENTS.get(me["talent"], {}), "planned": planned,
        "identity": R.identity_info(me.get("identity") or ""), "patch": state.get("patch"),
        "patch_text": R.patch_text(state.get("patch")), "next_learn": kaizo.next_learn_level(state),
        "next_learn_in": kaizo.next_learn_in(state),
        "next_is_match": bool(state.get("result")) and not state.get("stage_done")
        and state.get("pos", 0) < len(state.get("plan") or []),
        "competition": competition_view(state),
        **_next_after_result(state),
        "offers_waiting": len(me.get("offers") or []),
        "opp": opp, "scout": kaizo.scouting(state, planned["opp"]) if opp else None,
        "opp_logo": _logos(planned["opp"]).get(planned["opp"], "") if opp else "", "note_max": kaizo.NOTE_MAX,
        "result": state.get("result"), "mercato": state.get("mercato"),
        "in_mercato": state.get("mercato") is not None,
        "standings": [{**row, "name": state["world"]["teams"][row["team"]]["name"],
                       "mine": row["team"] == state["team"]} for row in (state.get("standings") or [])],
        "level": kaizo.xp_progress(state)["level"], "members": R.MEMBERS, "stat_labels": R.STAT_LABELS,
        "trade_used": stage is not None and stage[1] in me["trades"],
        "round_label": kaizo.ROUND_LABELS.get((planned or {}).get("round"), ""),
        "items": [{**item, "label": R.STAT_LABELS[item["stat"]], "role": R.ROLE_OF[item["stat"]]} for item in me["items"]],
        "result_item_label": R.STAT_LABELS.get(((state.get("result") or {}).get("item") or {}).get("stat"), ""),
        "role_icons": R.ROLE_ICONS, "item_icons": kaizo.item_icons(),
    })
    held = kaizo.held_catalog()
    potions = kaizo.potion_catalog()
    quick = _quick_equip(state)
    ctx.update({
        "held": held.get(me.get("held") or ""), "bag": [held[k] for k in me.get("bag", []) if k in held],
        "result_held": held.get((state.get("result") or {}).get("held") or ""),
        "result_potion": potions.get((state.get("result") or {}).get("potion") or ""),
        "potions": [{**potions[k], "count": n} for k, n in (me.get("potions") or {}).items() if k in potions],
        "xp": kaizo.xp_progress(state),
        "type_list": ",".join(R.TYPES), "tc_mine": me.get("type", ""),
        "quick_equip": quick,

        "shop": [{**potions[k], "price": price, "owned": (me.get("potions") or {}).get(k, 0)}
                 for k, price in R.POTION_PRICES.items()] if kaizo.shop_open(state) else [],
        "bag_count": sum((me.get("potions") or {}).values()), "bag_max": R.POTION_BAG_MAX,
        "history": kaizo.history_rows(state, held),
        "record_year": [sum(1 for h in state["history"] if h["won"]), sum(1 for h in state["history"] if not h["won"])],
    })
    return render(request, "cards/kaizo.html", ctx)


def kaizo_wiki(request):
    """Le mini-wiki : tout ce qui ne change pas d'une partie à l'autre."""
    types = R.TYPES
    type_rows = [{"type": t, "beats": types[(i + 1) % len(types)], "weak": types[(i - 1) % len(types)]}
                 for i, t in enumerate(types)]
    attacks = [{"name": n, "type": t, "cat": c} for n, t, c in R.ATTACKS]
    boosts = [{"name": n, "type": t, "target": target, "text": R.boost_text({"target": target, "stats": stats})}
              for n, t, target, stats in R.BOOST_MOVES]
    items_by_stat = {}
    for name, stat in R.ITEMS:
        items_by_stat.setdefault(stat, []).append(name)
    icons = kaizo.item_icons()
    equipment = [{"stat": R.STAT_LABELS[s], "icon": icons[s], "names": items_by_stat.get(s, [])} for s in R.STAT_LABELS]
    ctx = {
        "type_rows": type_rows,
        "talent_groups": [{"name": label, "talents": [t for t in R.TALENTS.values() if t["family"] == fam]}
                          for fam, label in R.TALENT_FAMILIES.items()],
        "terrains": [{"name": R.TERRAINS[typ], "type": typ, "move": name} for name, typ in R.TERRAIN_MOVES],
        "terrain_turns": R.TERRAIN_TURNS, "terrain_turns_long": R.TERRAIN_TURNS_LONG,
        "drop_power_min": R.DROP_POWER_MIN, "drop_acc": R.DROP_ACC,
        "protects": [{"name": n, "type": t} for n, t in R.PROTECT_MOVES],
        "recoil_power_min": R.RECOIL_POWER_MIN, "recharge_power": R.RECHARGE_POWER, "recharge_acc": R.RECHARGE_ACC,
        "identities": [R.identity_info(k) for k in R.IDENTITIES],
        "effects": [{"id": k, **v} for k, v in R.EFFECTS.items()],
        "attacks": attacks, "boosts": boosts, "held": kaizo.held_catalog().values(),
        "equipment": equipment, "potions": kaizo.potion_catalog().values(), "events": R.EVENTS,
        "stat_rows": [{"role": r, "stat": R.STAT_LABELS[s], "icon": R.ROLE_ICONS[r]} for r, s in R.STAT_OF.items()],
        "patch_min": R.PATCH_MIN, "patch_max": R.PATCH_MAX, "identity_pct": R.IDENTITY_PCT,
        "stat_soft": R.STAT_SOFT, "stat_cap": R.STAT_CAP, "potion_max": R.POTION_BAG_MAX,
        "effect_power": round((1 - R.EFFECT_POWER) * 100), "effect_acc": R.EFFECT_ACC,
        "loot": kaizo.LOOT_WEIGHTS,
    }
    return render(request, "cards/kaizo_wiki.html", ctx)


@login_required
@require_POST
def kaizo_new(request):
    try:
        team_id = int(request.POST.get("team", ""))
    except ValueError:
        messages.error(request, "Choisis une équipe.")
        return redirect("cards:kaizo")
    try:
        kaizo.new_run(request.user, team_id)
    except GameError as exc:
        messages.error(request, str(exc))
    return redirect("cards:kaizo")


@_action
def kaizo_reset(request, run):
    """Relancer : une nouvelle année avec la même équipe (la partie est abandonnée)."""
    team = int(run.state["team"])
    run.status = KaizoRun.Status.ABANDONED
    run.save()
    kaizo.new_run(request.user, team)
    messages.success(request, "Nouvelle année : tout a été retiré au sort.")
    return redirect("cards:kaizo")


@_action
def kaizo_give_up(request, run):
    kaizo.give_up(run)
    messages.success(request, f"Partie terminée : {run.score} point(s).")
    return redirect("cards:kaizo")


@_action
def kaizo_match(request, run):
    kaizo.start_match(run)
    return redirect("cards:kaizo_combat")


@_action
def kaizo_continue(request, run):
    kaizo.continue_run(run)
    # « Match suivant » : on enchaîne directement sur le combat, d'un seul clic.
    if request.POST.get("play") and kaizo.next_match(run.state):
        kaizo.start_match(run)
        return redirect("cards:kaizo_combat")
    return redirect("cards:kaizo")


@_action
def kaizo_shop(request, run):
    kaizo.buy_potion(run, request.POST.get("potion", ""))
    return redirect("cards:kaizo")


@_action
def kaizo_equip(request, run):
    kaizo.equip(run, int(request.POST.get("item", -1)), request.POST.get("role", ""))
    return redirect("cards:kaizo")


@_action
def kaizo_hold(request, run):
    kaizo.hold(run, request.POST.get("held", ""))
    return redirect("cards:kaizo")


@_action
def kaizo_offer(request, run):
    raw = request.POST.get("replace", "")
    kaizo.answer_offer(run, int(raw) if raw.isdigit() else None)
    return redirect("cards:kaizo")


@_action
def kaizo_mercato(request, run):
    raw = request.POST.get("offer", "")
    if raw.isdigit():
        offer = kaizo.buy(run, int(raw))
        messages.success(request, f"{offer['ign']} rejoint l'équipe.")
    else:
        kaizo.continue_run(run)
    return redirect("cards:kaizo")


# --------------------------------------------------------------------- Combat
def _logos(*team_ids) -> dict:
    out = {}
    for team in Team.objects.filter(pk__in=[int(t) for t in team_ids if t]):
        try:
            out[str(team.pk)] = team.logo.url if team.logo else ""
        except ValueError:
            out[str(team.pk)] = ""
    return out


def _status_of(manche: dict, i: int) -> list[dict]:
    """Les statuts affichés d'un camp : [{"id", "short", "name", "help"}]."""
    out = []
    status = (manche.get("status") or [None, None])[i]
    if status:
        out.append({"id": status, **R.EFFECTS[status]})
    if (manche.get("confusion") or [0, 0])[i]:
        out.append({"id": "confusion", **R.EFFECTS["confusion"]})
    return out


#: Les tours, en court, pour le graphe des tableaux.
ROUND_SHORT = {"UQF": "Quarts", "USF": "Demies", "UF": "Finale haute", "GF": "Grande finale",
               "LB1": "Bas · tour 1", "LB2": "Bas · tour 2", "LBF": "Finale basse",
               "QF": "Quarts", "SF": "Demies", "F": "Finale"}


def _bracket_columns(state: dict, matches: list[dict], codes: list[str]) -> list[dict]:
    teams = state["world"]["teams"]
    me = state["team"]
    current = ((state.get("plan") or [{}])[state.get("pos", 0)] if state.get("plan")
               and state.get("pos", 0) < len(state["plan"]) else {}).get("bracket_id")

    def side(key, score, winner):
        if not key:
            return {"short": "?", "name": "À déterminer", "me": False, "won": False, "score": ""}
        team = teams.get(key, {})
        return {"short": team.get("short") or team.get("name", key)[:4], "name": team.get("name", key),
                "me": key == me, "won": winner == key, "score": "" if score is None else score}

    cols = []
    for code in codes:
        ms = [m for m in matches if m["code"] == code]
        if not ms:
            continue
        cols.append({"label": ROUND_SHORT.get(code, code), "matches": [
            {"a": side(m["a"], (m["score"] or [None, None])[0], m["winner"]),
             "b": side(m["b"], (m["score"] or [None, None])[1], m["winner"]),
             "done": bool(m["winner"]), "mine": me in (m["a"], m["b"]),
             "current": m["id"] == current and not m["winner"]}
            for m in ms]})
    return cols


def _next_after_result(state: dict) -> dict:
    """Le match qui suit le bilan affiché, pour le bouton « Match suivant »."""
    plan, pos = state.get("plan") or [], state.get("pos", 0)
    if not state.get("result") or state.get("stage_done") or pos >= len(plan):
        return {"next_plan": None, "next_opp": None, "next_round_label": ""}
    nxt = plan[pos]
    return {"next_plan": nxt, "next_opp": state["world"]["teams"][nxt["opp"]],
            "next_round_label": kaizo.ROUND_LABELS.get(nxt.get("round"), "")}


def competition_view(state: dict) -> dict | None:
    """Le graphe de la compétition en cours : tableau des playoffs, ou groupe
    et phase finale d'un international."""
    stage = kaizo.current_stage(state)
    if not stage:
        return None
    kind, value = stage
    if kind == "playoffs" and (state.get("bracket") or {}).get("matches"):
        b = state["bracket"]
        return {"title": f"Playoffs du split {value}",
                "upper": _bracket_columns(state, b["matches"], ["UQF", "USF", "UF", "GF"]),
                "lower": _bracket_columns(state, b["matches"], ["LB1", "LB2", "LBF"])}
    if kind == "intl" and state.get("intl"):
        ev = state["intl"]
        teams = state["world"]["teams"]
        played = {h["opp"]: h for h in state["history"] if h["stage"] == state["stage"] and not h.get("round")}
        group = [{"name": teams[k]["name"], "short": teams[k].get("short") or teams[k]["name"][:4],
                  "result": ("V " if played[k]["won"] else "D ") + f"{played[k]['wins'][0]}–{played[k]['wins'][1]}"
                  if k in played else "", "won": k in played and played[k]["won"]} for k in ev.get("group", [])]
        return {"title": value, "group": group, "group_wins": ev.get("group_wins", 0),
                "upper": _bracket_columns(state, ev["matches"], ["QF", "SF", "F"]) if ev.get("matches") else [],
                "lower": []}
    return None


def _quick_equip(state: dict) -> dict | None:
    """Après un match : l'objet trouvé, prêt à équiper d'un clic sur le poste
    dont il monte la stat (ou à tenir, pour un objet tenu)."""
    result = state.get("result") or {}
    me = state["me"]
    item = result.get("item")
    if item and item in me["items"]:
        role = R.ROLE_OF[item["stat"]]
        current = me["members"][role].get("item")
        return {"kind": "item", "index": me["items"].index(item), "role": role, "item": item,
                "current": current, "better": not current or current["pct"] < item["pct"]
                or current["stat"] != item["stat"]}
    held = result.get("held")
    if held and held in me.get("bag", []) and me.get("held") != held:
        return {"kind": "held", "key": held, "current": me.get("held") or ""}
    return None


def battle_payload(run: KaizoRun) -> dict:
    state = run.state
    match = state.get("match")
    me = state["me"]
    catalog = kaizo.held_catalog()
    out = {"score": state["score"], "result": state.get("result"), "effects": R.EFFECTS,
           "held_items": {k: {"name": v["name"], "icon": v["icon"], "text": v["text"]} for k, v in catalog.items()},
           "role_icons": R.ROLE_ICONS, "types": R.TYPES, "stat_short": R.STAT_SHORT,
           "potion_items": {k: {"name": v["name"], "icon": v["icon"], "text": v["text"]}
                            for k, v in kaizo.potion_catalog().items()}}
    if not match:
        last = state.get("last_turn") or {}
        out["log"] = _log_lines(last.get("log", []), last.get("max", [1, 1]))
        return out
    opp_team = state["world"]["teams"][match["opp"]]
    my_team = state["world"]["teams"][state["team"]]
    manche = match["manche"]
    logos = _logos(state["team"], match["opp"])
    side = kaizo.my_side(state, match["me_events"])
    values = R.battle_stats(side, match["phase"])
    sheet = []
    item_icons = kaizo.item_icons()
    for row in kaizo.team_sheet(state):
        event = match["me_events"].get(row["role"])
        sheet.append({"role": row["role"], "ign": row["ign"], "level": row["level"], "stat": row["stat_label"],
                      "key": row["stat"], "short": row["stat_short"], "photo": row["photo"],
                      "value": int(values[row["stat"]]), "item": row["item"]["name"] if row["item"] else "",
                      "item_icon": item_icons.get(row["item"]["stat"], "") if row["item"] else "",
                      "event": event})
    scout = kaizo.scouting(state, match["opp"])
    roster = [{**row, "event": match["opp_side"]["events"].get(row["role"])} for row in scout["roster"]]
    out.update({
        "me": {"name": run.team_name, "short": my_team["short"], "logo": logos.get(state["team"], ""),
               "type": me["type"], "talent": R.TALENTS.get(me["talent"], {}).get("name", ""),
               "talent_help": R.TALENTS.get(me["talent"], {}).get("text", ""),
               "stab": "×2" if me.get("talent") == "one_trick" else "×1.5",
               "identity": R.identity_info(me.get("identity") or ""),
               "stages": (manche.get("stages") or [{}, {}])[0],
               "potions": me.get("potions") or {}, "potion_used": (manche.get("potion_used") or [False])[0],
               "level": kaizo.xp_progress(state)["level"], "hp": manche["hp"][0], "max": manche["max"][0],
               "moves": me["moves"], "events": match["me_events"], "status": _status_of(manche, 0),
               "sheet": sheet, "held": me.get("held") or "", "lock": (manche.get("lock") or [None, None])[0],
               "recharging": bool((manche.get("recharge") or [False, False])[0]),
               "protect_chain": (manche.get("protect_chain") or [0, 0])[0],
               "xp": kaizo.xp_progress(state)},
        "opp": {"name": opp_team["name"], "short": opp_team["short"], "logo": logos.get(match["opp"], ""),
                "type": opp_team["type"], "level": round(R.team_level(match["opp_side"])),
                "hp_pct": round(100 * manche["hp"][1] / manche["max"][1], 1),
                "items": len(match["opp_side"]["items"]), "events": match["opp_side"]["events"],
                "status": _status_of(manche, 1), "roster": roster, "key": match["opp"], "note": scout["note"],
                "stages": (manche.get("stages") or [{}, {}])[1],
                "record": [scout["wins"], scout["losses"]],
                "held": match["opp_side"].get("held", "") if match.get("opp_held_seen") else "",
                "held_hidden": bool(match["opp_side"].get("held")) and not match.get("opp_held_seen")},
        "patch": state.get("patch"), "patch_text": R.patch_text(state.get("patch")),
        "terrain": manche.get("terrain"),
        "wins": match["wins"], "bo": match["bo"], "manche_over": match.get("manche_over"),
        "turn": manche.get("turn", 0) + 1, "manche_no": min(sum(match["wins"]) + 1, match["bo"]),
        "stat_cap": R.STAT_CAP,
        "round": kaizo.ROUND_LABELS.get(match.get("round") or "", ""), "phase": match["phase"],
    })
    out["log"] = _log_lines(match.get("log", []), match.get("log_max") or manche["max"])
    return out


def _log_lines(lines: list[dict], max_hp: list[int]) -> list[dict]:
    """Le journal du dernier tour, avec les PV après chaque ligne : les
    miens en valeur, ceux de l'adversaire en pourcentage seulement (pas de
    stats adverses). max_hp : ceux de la manche du tour (elle a pu finir)."""
    out = []
    for line in lines:
        line = dict(line)
        hp = line.pop("hp", None)
        if hp:
            line.update(me_hp=hp[0], me_max=max_hp[0], opp_pct=round(100 * hp[1] / max(1, max_hp[1]), 1))
        out.append(line)
    return out


@_action
def kaizo_note(request, run):
    """Le carnet : un + ou un − sur un joueur adverse, ou la note d'une équipe."""
    if "member" in request.POST:
        kaizo.set_player_note(run.state, request.POST["member"], request.POST.get("mark", ""))
    else:
        kaizo.set_team_note(run.state, request.POST.get("team", ""), request.POST.get("text", ""))
    if request.headers.get("Accept") == "application/json":
        return JsonResponse({"ok": True})
    return redirect(request.POST.get("next") == "combat" and "cards:kaizo_combat" or "cards:kaizo")


@login_required
def kaizo_combat(request):
    run = kaizo.active_run(request.user)
    if run is None or not run.state.get("match"):
        return redirect("cards:kaizo")
    return render(request, "cards/kaizo_combat.html", {"payload": battle_payload(run), "note_max": kaizo.NOTE_MAX,
                                                       "type_list": ",".join(R.TYPES),
                                                       "run": run, "state": run.state})


@_action
def kaizo_attack(request, run):
    try:
        move = int(request.POST.get("move", ""))
    except ValueError:
        if not request.POST.get("potion"):
            raise GameError("Attaque inconnue.")
        move = 0
    kaizo.play(run, move, potion=request.POST.get("potion") or None)
    return JsonResponse(battle_payload(run))
