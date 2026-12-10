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
    ctx.update({
        "run": run, "state": state, "stage": kaizo.stage_label(stage) if stage else "Fin de l'année",
        "sheet": kaizo.team_sheet(state), "me": me, "talent": R.TALENTS[me["talent"]], "planned": planned,
        "opp": opp, "opp_roster": [(r, kaizo.member_info(state, opp["roster"].get(r))["ign"]) for r in R.MEMBERS]
        if opp else [], "result": state.get("result"), "mercato": state.get("mercato"),
        "standings": [{**row, "name": state["world"]["teams"][row["team"]]["name"],
                       "mine": row["team"] == state["team"]} for row in (state.get("standings") or [])],
        "level": round(kaizo.team_level_of(state)), "members": R.MEMBERS, "stat_labels": R.STAT_LABELS,
        "trade_used": stage is not None and stage[1] in me["trades"],
        "round_label": kaizo.ROUND_LABELS.get((planned or {}).get("round"), ""),
        "items": [{**item, "label": R.STAT_LABELS[item["stat"]], "role": R.ROLE_OF[item["stat"]]} for item in me["items"]],
        "result_item_label": R.STAT_LABELS.get(((state.get("result") or {}).get("item") or {}).get("stat"), ""),
    })
    return render(request, "cards/kaizo.html", ctx)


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
    return redirect("cards:kaizo")


@_action
def kaizo_equip(request, run):
    kaizo.equip(run, int(request.POST.get("item", -1)), request.POST.get("role", ""))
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
def battle_payload(run: KaizoRun) -> dict:
    state = run.state
    match = state.get("match")
    me = state["me"]
    out = {"score": state["score"], "result": state.get("result")}
    if not match:
        return out
    opp_team = state["world"]["teams"][match["opp"]]
    manche = match["manche"]
    out.update({
        "me": {"name": run.team_name, "type": me["type"], "talent": R.TALENTS[me["talent"]]["name"],
               "level": round(kaizo.team_level_of(state)), "hp": manche["hp"][0], "max": manche["max"][0],
               "moves": me["moves"], "events": match["me_events"]},
        "opp": {"name": opp_team["name"], "type": opp_team["type"],
                "level": round(R.team_level(match["opp_side"])), "hp_pct": round(100 * manche["hp"][1] / manche["max"][1], 1),
                "items": len(match["opp_side"]["items"]), "events": match["opp_side"]["events"]},
        "wins": match["wins"], "bo": match["bo"], "log": match.get("log", []), "manche_over": match.get("manche_over"),
        "round": kaizo.ROUND_LABELS.get(match.get("round") or "", ""), "phase": match["phase"],
    })
    # Les PV adverses ne se voient qu'en pourcentage : pas de stats de l'adversaire.
    for line in out["log"]:
        line.pop("hp", None)
    return out


@login_required
def kaizo_combat(request):
    run = kaizo.active_run(request.user)
    if run is None or not run.state.get("match"):
        return redirect("cards:kaizo")
    return render(request, "cards/kaizo_combat.html", {"payload": battle_payload(run), "type_colors": R.TYPE_COLORS})


@_action
def kaizo_attack(request, run):
    try:
        move = int(request.POST.get("move", ""))
    except ValueError:
        raise GameError("Attaque inconnue.")
    kaizo.play(run, move)
    return JsonResponse(battle_payload(run))
