"""Import des données Leaguepedia vers la base locale.

Étapes pour un split :
    1. import_tournament_games : lignes de scoreboard (ScoreboardPlayers + durée de partie)
    2. sync_players            : infos joueurs (nom, naissance, pays…) via PlayerRedirects/Players
    3. sync_player_images      : liste des photos disponibles (PlayerImages)
    4. compute_split_stats     : agrégats + note de performance par joueur
Les fichiers image ne sont téléchargés que pour ce qui est réellement utilisé
(photos choisies pour les cartes, logos), via download_images().
"""
from __future__ import annotations

import logging
import re
from collections import defaultdict
from datetime import timezone as dt_timezone

from django.conf import settings
from django.core.files.base import ContentFile
from django.db import transaction
from django.db.models import Count
from django.utils import timezone
from django.utils.text import slugify

from . import scoring
from .leaguepedia import LeaguepediaClient, LeaguepediaError, chunked, in_clause, quote
from .prestige import league_base, league_prestige
from .models import (
    GameAppearance,
    League,
    Player,
    PlayerImage,
    PlayerSplitStats,
    Split,
    Team,
    Tournament,
)

logger = logging.getLogger(__name__)

# Nombre de valeurs par clause IN (limite la longueur des URLs).
IN_CHUNK = 40


#: La région Leaguepedia des compétitions internationales (MSI, Worlds…).
INTERNATIONAL_REGION = "International"


def is_international(region: str | None) -> bool:
    return (region or "").strip().lower() == INTERNATIONAL_REGION.lower()


def domestic_split_name(league_short: str, year) -> str:
    """La période d'une ligue locale : toute son année."""
    return f"{league_short} {year}".strip()


def default_client() -> LeaguepediaClient:
    return LeaguepediaClient(user_agent=settings.LEAGUEPEDIA_USER_AGENT, delay=settings.LEAGUEPEDIA_DELAY)


class LeaguepediaImporter:
    def __init__(self, client: LeaguepediaClient | None = None, log=None):
        self.client = client or default_client()
        self.log = log or logger.info
        #: Vrai quand le CDN des images refuse tout : on n'insiste plus.
        self.images_blocked = False
        self._image_failures = 0

    # ================================================================ Ligues
    def sync_leagues(self, names: list[str] | None = None, primary_only: bool = False,
                     levels: list[str] | None = None) -> tuple[int, int]:
        """Les ligues de Leaguepedia (table Leagues) : celles nommées (nom
        court ou complet), ou celles de ces niveaux (Primary seulement avec
        primary_only), ou toutes. Renvoie (créées, mises à jour)."""
        where = []
        if names:
            where.append(f"({in_clause('L.League_Short', names)} OR {in_clause('L.League', names)})")
        if primary_only:
            levels = ["Primary"]
        if levels:
            where.append(in_clause("L.Level", levels))
        rows = self.client.cargo(
            tables="Leagues=L",
            fields="L.League=League,L.League_Short=Short,L.Region=Region,L.Level=Level,L.IsOfficial=IsOfficial",
            where=" AND ".join(where) or None,
            order_by="L.League",
        )
        created = updated = 0
        now = timezone.now()
        for row in rows:
            name = (row.get("League") or "").strip()
            if not name:
                continue
            _, was_created = League.objects.update_or_create(
                name=name[:200],
                defaults={
                    "short_name": (row.get("Short") or "")[:50],
                    "region": (row.get("Region") or "")[:100],
                    "level": (row.get("Level") or "")[:50],
                    "is_official": scoring.parse_bool(row.get("IsOfficial")),
                    "synced_at": now,
                },
            )
            created += was_created
            updated += not was_created
        return created, updated

    # ================================================================ Tournois
    def discover(self, leagues: list[str], years: list[int] | None, name_like: str | None = None) -> list[dict]:
        """Les tournois de plusieurs ligues (noms complets) et années (None :
        toutes les années)."""
        where = [in_clause("T.League", leagues)]
        if years:
            where.append(in_clause("T.Year", [str(y) for y in years]))
        if name_like:
            where.append(f"T.Name LIKE {quote('%' + name_like + '%')}")
        return self.client.cargo(
            tables="Tournaments=T,Leagues=L",
            join_on="T.League=L.League",
            fields=(
                "T.Name=Name,T.OverviewPage=OverviewPage,T.DateStart=DateStart,T.Date=DateEnd,"
                "T.League=League,L.League_Short=LeagueShort,T.Region=Region,T.Year=Year,T.Split=Split,"
                "T.TournamentLevel=Level,T.IsPlayoffs=IsPlayoffs,T.IsQualifier=IsQualifier"
            ),
            where=" AND ".join(where),
            order_by="T.DateStart",
        )

    def discover_tournaments(self, league_short: str, year: int, name_like: str | None = None) -> list[dict]:
        where = [f"L.League_Short={quote(league_short)}", f"T.Year={quote(str(year))}"]
        if name_like:
            where.append(f"T.Name LIKE {quote('%' + name_like + '%')}")
        return self.client.cargo(
            tables="Tournaments=T,Leagues=L",
            join_on="T.League=L.League",
            fields=(
                "T.Name=Name,T.OverviewPage=OverviewPage,T.DateStart=DateStart,T.Date=DateEnd,"
                "T.League=League,L.League_Short=LeagueShort,T.Region=Region,T.Year=Year,T.Split=Split,"
                "T.TournamentLevel=Level,T.IsPlayoffs=IsPlayoffs,T.IsQualifier=IsQualifier"
            ),
            where=" AND ".join(where),
            order_by="T.DateStart",
        )

    @staticmethod
    def split_name_for(row: dict, region: str = "") -> str:
        """Nom de la période du jeu pour un tournoi.

        Ligue locale : toute l'année ensemble (« LCK 2026 » = LCK Cup,
        Rounds 1-2, 3-4 et playoffs), pour des notes sur assez de parties.
        Compétition internationale : chaque événement à part (« MSI 2025 »,
        ou le nom du tournoi quand Leaguepedia ne renseigne pas de split)."""
        label = (row.get("Split") or "").strip()
        short = row.get("LeagueShort") or row.get("League") or ""
        year = row.get("Year") or ""
        if not is_international(region or row.get("Region")):
            return domestic_split_name(short, year)
        if label:
            return f"{short} {year} {label}".strip()
        return row.get("Name") or row.get("OverviewPage")

    @transaction.atomic
    def save_tournaments(self, rows: list[dict], include_qualifiers: bool = False) -> list[Tournament]:
        saved = []
        for row in rows:
            league, _ = League.objects.get_or_create(
                name=row.get("League") or row.get("LeagueShort"),
                defaults={"short_name": row.get("LeagueShort", ""), "region": row.get("Region", "")},
            )
            is_qualifier = scoring.parse_bool(row.get("IsQualifier"))
            year = scoring.parse_int(row.get("Year"), default=None)
            start = scoring.parse_date(row.get("DateStart"))
            end = scoring.parse_date(row.get("DateEnd"))

            split = None
            if include_qualifiers or not is_qualifier:
                international = is_international(league.region or row.get("Region"))
                split_name = self.split_name_for(row, league.region)
                split, created = Split.objects.get_or_create(
                    name=split_name,
                    defaults={
                        "league": league,
                        "slug": slugify(split_name)[:200],
                        "year": year or (start.year if start else 0),
                        "split_label": row.get("Split", "") if international else "Saison",
                        "start_date": start,
                        "end_date": end,
                    },
                )
                # Élargit les dates du split avec celles de chaque tournoi.
                changed = False
                if start and (not split.start_date or start < split.start_date):
                    split.start_date, changed = start, True
                if end and (not split.end_date or end > split.end_date):
                    split.end_date, changed = end, True
                if changed and not created:
                    split.save(update_fields=["start_date", "end_date"])

            tournament, _ = Tournament.objects.update_or_create(
                overview_page=row["OverviewPage"],
                defaults={
                    "name": row.get("Name") or row["OverviewPage"],
                    "league": league,
                    "year": year,
                    "split_label": row.get("Split", ""),
                    "start_date": start,
                    "end_date": end,
                    "is_playoffs": scoring.parse_bool(row.get("IsPlayoffs")),
                    "is_qualifier": is_qualifier,
                    "level": row.get("Level", ""),
                },
            )
            # Ne pas écraser un rattachement fait à la main dans la gestion.
            if tournament.split_id is None and split is not None:
                tournament.split = split
                tournament.save(update_fields=["split"])
            saved.append(tournament)
        return saved

    # ================================================================ Parties
    def fetch_scoreboard(self, tournament: Tournament, since=None) -> list[dict]:
        """Les lignes de scoreboard d'un tournoi ; avec since (datetime UTC),
        seulement les parties jouées depuis (import après un match)."""
        where = f"SP.OverviewPage={quote(tournament.overview_page)}"
        if since is not None:
            where += f" AND SP.DateTime_UTC >= {quote(since.astimezone(dt_timezone.utc).strftime('%Y-%m-%d %H:%M:%S'))}"
        return self.client.cargo(
            tables="ScoreboardPlayers=SP,ScoreboardGames=SG",
            join_on="SP.GameId=SG.GameId",
            fields=(
                "SP.GameId=GameId,SP.Link=Link,SP.Name=Name,SP.Team=Team,SP.TeamVs=TeamVs,SP.Role=Role,"
                "SP.Champion=Champion,SP.Kills=Kills,SP.Deaths=Deaths,SP.Assists=Assists,SP.Gold=Gold,"
                "SP.CS=CS,SP.DamageToChampions=Damage,SP.VisionScore=VisionScore,SP.TeamKills=TeamKills,"
                "SP.TeamGold=TeamGold,SP.PlayerWin=PlayerWin,SP.Side=Side,SP.DateTime_UTC=DateTimeUTC,"
                "SG.Gamelength_Number=GameLength"
            ),
            where=where,
            order_by="SP.UniqueLine",
        )

    def import_tournament_games(self, tournament: Tournament, since=None) -> int:
        """Importe les parties d'un tournoi. Les lignes déjà en base sont
        mises à jour en place (leur identifiant ne change pas : les matchs
        simulés de la Fantasy y renvoient). Sans since, les lignes qui ne
        sont plus sur Leaguepedia sont retirées ; avec since, seules les
        parties jouées depuis sont lues et rien n'est retiré."""
        rows = self.fetch_scoreboard(tournament, since=since)
        self.log(f"  {tournament.name} : {len(rows)} lignes de scoreboard")
        if not rows:
            return 0

        links = {r["Link"] or r["Name"]: r["Name"] for r in rows if r.get("Link") or r.get("Name")}
        players = self.sync_players(links)

        # Les totaux d'équipe : ceux de Leaguepedia, sinon la somme des cinq
        # joueurs ; None si un joueur n'a pas la donnée (anciennes saisons :
        # ni dégâts, ni kills ou or d'équipe), pour ne pas inventer de zéros.
        by_team: dict[tuple, list[dict]] = defaultdict(list)
        for r in rows:
            by_team[(r["GameId"], r.get("Team"))].append(r)

        def team_total(key, field):
            values = [scoring.parse_optional_int(r.get(field)) for r in by_team[key]]
            return None if not values or None in values else sum(values)

        teams = {}
        for name in {r["Team"] for r in rows if r.get("Team")}:
            teams[name], _ = Team.objects.get_or_create(name=name)

        objs = []
        seen = set()
        for r in rows:
            player = players.get(r.get("Link") or r.get("Name"))
            key = (r["GameId"], player.pk if player else None)
            if player is None or key in seen:
                continue
            seen.add(key)
            vision = r.get("VisionScore")
            objs.append(
                GameAppearance(
                    game_id=r["GameId"],
                    tournament=tournament,
                    player=player,
                    team=teams.get(r.get("Team")),
                    opponent=r.get("TeamVs", ""),
                    role=scoring.normalize_role(r.get("Role")),
                    champion=r.get("Champion", ""),
                    side=str(r.get("Side", ""))[:10],
                    win=scoring.parse_bool(r.get("PlayerWin")),
                    kills=scoring.parse_int(r.get("Kills")),
                    deaths=scoring.parse_int(r.get("Deaths")),
                    assists=scoring.parse_int(r.get("Assists")),
                    gold=scoring.parse_optional_int(r.get("Gold")),
                    cs=scoring.parse_optional_int(r.get("CS")),
                    damage=scoring.parse_optional_int(r.get("Damage")),
                    vision_score=scoring.parse_optional_int(vision),
                    team_kills=scoring.parse_optional_int(r.get("TeamKills"))
                    or team_total((r["GameId"], r.get("Team")), "Kills"),
                    team_gold=scoring.parse_optional_int(r.get("TeamGold"))
                    or team_total((r["GameId"], r.get("Team")), "Gold"),
                    team_damage=team_total((r["GameId"], r.get("Team")), "Damage"),
                    game_length=scoring.parse_float(r.get("GameLength")),
                    played_at=scoring.parse_datetime_utc(r.get("DateTimeUTC")),
                )
            )

        fields = [f.name for f in GameAppearance._meta.concrete_fields
                  if f.name not in {"id", "game_id", "tournament", "player"}]
        with transaction.atomic():
            existing = {(a.game_id, a.player_id): a for a in tournament.appearances.all()}
            new, changed = [], []
            for o in objs:
                old = existing.pop((o.game_id, o.player_id), None)
                if old is None:
                    new.append(o)
                    continue
                if any(getattr(old, f) != getattr(o, f) for f in fields):
                    for f in fields:
                        setattr(old, f, getattr(o, f))
                    changed.append(old)
            if since is None and existing:
                GameAppearance.objects.filter(pk__in=[a.pk for a in existing.values()]).delete()
            GameAppearance.objects.bulk_create(new, batch_size=500)
            if changed:
                GameAppearance.objects.bulk_update(changed, fields, batch_size=500)
            tournament.games_imported = tournament.appearances.values("game_id").distinct().count()
            tournament.last_imported_at = timezone.now()
            tournament.save(update_fields=["games_imported", "last_imported_at"])
        return len(objs)

    # ================================================================ Calendrier
    def fetch_schedule(self, tournaments) -> list[dict]:
        """Les matchs au calendrier (table MatchSchedule) de ces tournois."""
        pages = [t.overview_page for t in tournaments]
        full = ("MS.MatchId=MatchId,MS.OverviewPage=OverviewPage,MS.DateTime_UTC=DateTimeUTC,"
                "MS.Team1=Team1,MS.Team2=Team2,MS.BestOf=BestOf,MS.Team1Score=Team1Score,"
                "MS.Team2Score=Team2Score,MS.Winner=Winner")
        # Sans les scores si Leaguepedia refuse un champ : le nombre de
        # parties attendues se déduit alors du Bo.
        minimal = ("MS.MatchId=MatchId,MS.OverviewPage=OverviewPage,MS.DateTime_UTC=DateTimeUTC,"
                   "MS.Team1=Team1,MS.Team2=Team2,MS.BestOf=BestOf")
        rows = []
        for batch in chunked(pages, 20):
            where = in_clause("MS.OverviewPage", batch)
            try:
                rows += self.client.cargo(tables="MatchSchedule=MS", fields=full, where=where,
                                          order_by="MS.DateTime_UTC")
            except LeaguepediaError as exc:
                self.log(f"! Calendrier sans les scores ({exc})")
                rows += self.client.cargo(tables="MatchSchedule=MS", fields=minimal, where=where,
                                          order_by="MS.DateTime_UTC")
        return rows

    # ================================================================ Coachs
    def import_coaches(self, teams, with_images: bool = True) -> int:
        """Les coachs actuels de ces équipes (table Players, rôle « Coach »),
        pour le mode Kaizo. Un coach qui a changé d'équipe est déplacé."""
        from .models import Coach

        by_name = {t.name: t for t in teams}
        saved = 0
        for batch in chunked(list(by_name), 20):
            rows = self.client.cargo(
                tables="Players=P",
                fields="P.OverviewPage=OverviewPage,P.ID=IGN,P.Team=Team,P.Role=Role,P.Image=Image",
                where=in_clause("P.Team", batch) + " AND P.Role LIKE '%Coach%' AND P.IsRetired != '1'",
            )
            for row in rows:
                team = by_name.get(row.get("Team"))
                page = row.get("OverviewPage")
                if not page or team is None:
                    continue
                Coach.objects.update_or_create(overview_page=page, defaults={
                    "name": row.get("IGN") or page, "team": team, "image_filename": (row.get("Image") or "")[:255]})
                saved += 1
        self.log(f"Coachs : {saved}")
        if with_images:
            coaches = Coach.objects.filter(team__in=list(by_name.values())).exclude(image_filename="")
            photos = self.download_images([(c, "image_filename", "photo") for c in coaches])
            if photos:
                self.log(f"Photos de coachs : {photos}")
        return saved

    # ================================================================ Joueurs
    PLAYER_FIELDS = (
        "P.OverviewPage=OverviewPage,P.ID=IGN,P.Image=Image,P.Name=Name,P.NativeName=NativeName,"
        "P.Country=Country,P.Nationality=Nationality,P.Birthdate=Birthdate,P.Role=Role,P.Team=Team,"
        "P.IsRetired=IsRetired"
    )

    def sync_players(self, links: dict[str, str]) -> dict[str, Player]:
        """links : {nom de page utilisé dans le scoreboard: pseudo affiché}.
        Renvoie {lien: Player}, en créant/mettant à jour les joueurs."""
        found: dict[str, dict] = {}
        lower_links = {link.lower(): link for link in links}

        # 1) Via PlayerRedirects : gère les joueurs qui ont changé de pseudo.
        for batch in chunked(sorted(links), IN_CHUNK):
            try:
                rows = self.client.cargo(
                    tables="PlayerRedirects=PR,Players=P",
                    join_on="PR.OverviewPage=P.OverviewPage",
                    fields="PR.AllName=AllName," + self.PLAYER_FIELDS,
                    where=in_clause("PR.AllName", batch),
                )
            except LeaguepediaError as exc:
                self.log(f"  ! PlayerRedirects indisponible ({exc}), passage à la recherche directe")
                rows = []
            for row in rows:
                link = lower_links.get((row.get("AllName") or "").lower())
                if link:
                    found[link] = row

        # 2) Recherche directe sur Players pour ce qui reste.
        missing = [link for link in links if link not in found]
        for batch in chunked(missing, IN_CHUNK):
            rows = self.client.cargo(
                tables="Players=P", fields=self.PLAYER_FIELDS, where=in_clause("P.OverviewPage", batch)
            )
            for row in rows:
                link = lower_links.get((row.get("OverviewPage") or "").lower())
                if link:
                    found[link] = row

        result: dict[str, Player] = {}
        now = timezone.now()
        for link, display_name in links.items():
            row = found.get(link)
            if row is None:
                player, _ = Player.objects.get_or_create(
                    overview_page=link, defaults={"ign": display_name or link, "needs_review": True}
                )
                result[link] = player
                continue
            player, _ = Player.objects.update_or_create(
                overview_page=row["OverviewPage"],
                defaults={
                    "ign": (row.get("IGN") or display_name or row["OverviewPage"])[:100],
                    "real_name": (row.get("Name") or "")[:200],
                    "native_name": (row.get("NativeName") or "")[:200],
                    "birthdate": scoring.parse_date(row.get("Birthdate")),
                    "country": (row.get("Country") or "")[:100],
                    "nationality": (row.get("Nationality") or "")[:200],
                    "role": scoring.normalize_role(row.get("Role")),
                    "current_team": (row.get("Team") or "")[:200],
                    "is_retired": scoring.parse_bool(row.get("IsRetired")),
                    "image_filename": (row.get("Image") or "")[:255],
                    "needs_review": False,
                    "last_synced_at": now,
                },
            )
            result[link] = player
        unresolved = [link for link in links if link not in found]
        if unresolved:
            self.log(f"  ! {len(unresolved)} joueur(s) non trouvé(s), marqués « à vérifier » : {', '.join(unresolved[:10])}")
        return result

    def sync_player_images(self, players) -> int:
        pages = {p.overview_page: p for p in players}
        lower = {k.lower(): v for k, v in pages.items()}
        count = 0
        for batch in chunked(sorted(pages), IN_CHUNK):
            rows = self.client.cargo(
                tables="PlayerImages=PI",
                fields=(
                    "PI.FileName=FileName,PI.Link=Link,PI.Team=Team,PI.Tournament=Tournament,"
                    "PI.ImageType=ImageType,PI.Caption=Caption"
                ),
                where=in_clause("PI.Link", batch),
            )
            for row in rows:
                player = lower.get((row.get("Link") or "").lower())
                if not player or not row.get("FileName"):
                    continue
                PlayerImage.objects.update_or_create(
                    filename=row["FileName"],
                    defaults={
                        "player": player,
                        "tournament_name": row.get("Tournament", ""),
                        "team_name": row.get("Team", ""),
                        "image_type": row.get("ImageType", ""),
                        "caption": (row.get("Caption") or "")[:255],
                    },
                )
                count += 1
        return count

    def sync_team_logos(self, teams) -> None:
        names = {t.name: t for t in teams}
        for batch in chunked(sorted(names), IN_CHUNK):
            try:
                rows = self.client.cargo(
                    tables="Teams=T", fields="T.Name=Name,T.Short=Short,T.Image=Image", where=in_clause("T.Name", batch)
                )
            except LeaguepediaError as exc:
                self.log(f"  ! Logos d'équipes indisponibles : {exc}")
                return
            for row in rows:
                team = names.get(row.get("Name"))
                if team:
                    team.short_name = row.get("Short", "")[:20]
                    team.logo_filename = row.get("Image", "")
                    team.save(update_fields=["short_name", "logo_filename"])

    # ================================================================ Images
    #: Après autant d'images refusées d'affilée, on arrête d'essayer.
    MAX_IMAGE_FAILURES = 5

    def download_images(self, items: list[tuple]) -> int:
        """items : liste de (instance, nom du champ fichier Leaguepedia, nom du champ ImageField).
        Télécharge uniquement les fichiers absents en local."""
        todo = [
            (obj, getattr(obj, name_attr), file_attr)
            for obj, name_attr, file_attr in items
            if getattr(obj, name_attr) and not getattr(obj, file_attr)
        ]
        if not todo:
            return 0
        if self.images_blocked:
            self.log(f"! {len(todo)} image(s) ignorée(s) : le CDN de Fandom refuse les téléchargements.")
            return 0
        infos = self.client.image_infos({name for _, name, _ in todo}, width=settings.LEAGUEPEDIA_IMAGE_WIDTH)
        done = 0
        for index, (obj, name, file_attr) in enumerate(todo):
            info = infos.get(name)
            if not info:
                self.log(f"  ! Image introuvable sur Leaguepedia : {name}")
                continue
            try:
                content = self.client.download(info["thumb"], info.get("url"))
            except Exception as exc:  # noqa: BLE001 - on continue avec les autres images
                self._image_failures += 1
                self.log(f"  ! Téléchargement échoué ({name}) : {exc}")
                if self._image_failures >= self.MAX_IMAGE_FAILURES:
                    self.images_blocked = True
                    self.log(
                        f"! Le CDN de Fandom refuse toutes les images ({self._image_failures} échecs d'affilée) : "
                        f"les {len(todo) - index - 1} suivante(s) sont ignorées. Relancer plus tard avec "
                        f"l'action « Télécharger les photos manquantes » des splits."
                    )
                    break
                continue
            self._image_failures = 0
            safe = re.sub(r"[^A-Za-z0-9._-]+", "_", name)
            getattr(obj, file_attr).save(safe, ContentFile(content), save=True)
            done += 1
        if done and self.client.image_strategy is not None:
            strategy = self.client._image_header_strategies()[self.client.image_strategy][0]
            self.log(f"  Images téléchargées avec : {strategy}")
        return done

    # ================================================================ Stats
    @staticmethod
    def _row(a: GameAppearance) -> dict:
        return {
            "kills": a.kills,
            "deaths": a.deaths,
            "assists": a.assists,
            "gold": a.gold,
            "cs": a.cs,
            "damage": a.damage,
            "vision_score": a.vision_score,
            "team_kills": a.team_kills,
            "team_gold": a.team_gold,
            "team_damage": a.team_damage,
            "game_length": a.game_length,
            "win": a.win,
            "role": a.role,
            "team": a.team_id,
            "champion": a.champion,
        }

    _ROW_FIELDS = (
        "kills", "deaths", "assists", "gold", "cs", "damage", "vision_score", "team_kills",
        "team_gold", "team_damage", "game_length", "win", "role", "team_id", "champion",
    )

    @classmethod
    def reference_for(cls, year: int | None) -> dict:
        """La « partie moyenne » à laquelle on compare : celle des pros de la
        même année (le jeu change : durée des parties, dégâts…), rôle par
        rôle ; une métrique trop peu renseignée cette année-là reprend la
        référence toutes années confondues. Gardée en cache tant que les
        parties de l'année ne changent pas (un recalcul complet ne la
        calcule qu'une fois par année)."""
        from django.core.cache import cache
        from django.db.models import Max

        def signature(qs):
            agg = qs.aggregate(n=Count("id"), last=Max("id"))
            return f"{agg['n']}-{agg['last']}"

        # Sans les ligues mineures : les ajouter ne doit pas déplacer les notes des cartes.
        everything = GameAppearance.objects.exclude(tournament__league__minor=True)
        global_key = f"reference:v{scoring.SCORING_VERSION}:all:{signature(everything)}"
        overall = cache.get(global_key)
        if overall is None:
            overall = scoring.reference([cls._row(a) for a in everything.only(*cls._ROW_FIELDS).iterator(2000)])
            cache.set(global_key, overall, 7 * 24 * 3600)
        if not year:
            return overall
        of_year = everything.filter(tournament__split__year=year)
        key = f"reference:v{scoring.SCORING_VERSION}:{year}:{signature(of_year)}:{global_key[-24:]}"
        ref = cache.get(key)
        if ref is None:
            ref = scoring.reference([cls._row(a) for a in of_year.only(*cls._ROW_FIELDS).iterator(2000)], fallback=overall)
            cache.set(key, ref, 7 * 24 * 3600)
        return ref

    @classmethod
    def compute_split_stats(cls, split: Split) -> int:
        """Note chaque partie du split par rapport aux pros du même rôle la
        même année, puis agrège par joueur."""
        reference = cls.reference_for(split.year)
        appearances = list(
            GameAppearance.objects.filter(tournament__split=split).select_related("tournament__league").order_by("played_at")
        )
        # Le prestige de la ligue : la même partie vaut moins en ligue régionale qu'en LCK.
        split_base = league_base(league_prestige(split.league))
        bases: dict[int, float] = {}
        by_player: dict[int, list[dict]] = defaultdict(list)
        for a in appearances:
            row = cls._row(a)
            performance, row["zs"] = scoring.game_rating(row, reference)
            league = a.tournament.league
            if league.pk not in bases:
                bases[league.pk] = league_base(league_prestige(league))
            a.rating = scoring.game_value(performance, a.win, bases[league.pk])
            row["rating"] = a.rating
            by_player[a.player_id].append(row)
        GameAppearance.objects.bulk_update(appearances, ["rating"], batch_size=500)

        stats = []
        for player_id, rows in by_player.items():
            agg = scoring.aggregate_appearances(rows)
            agg["player_id"] = player_id
            agg["score"] = agg["rating"] = scoring.split_rating(
                [r["rating"] for r in rows], settings.GAME_RATING_LEAGUE_GAMES, prior_mean=split_base
            )
            agg["dimensions"] = scoring.dimension_scores([r["zs"] for r in rows])
            stats.append(agg)
        scoring.rank_percentiles(stats)

        model_fields = {f.name for f in PlayerSplitStats._meta.get_fields()}
        with transaction.atomic():
            PlayerSplitStats.objects.filter(split=split).exclude(player_id__in=list(by_player)).delete()
            for s in stats:
                defaults = {k: v for k, v in s.items() if k in model_fields and k not in {"player", "team"}}
                defaults["team_id"] = s["team"]
                PlayerSplitStats.objects.update_or_create(player_id=s["player_id"], split=split, defaults=defaults)
        return len(stats)

    # ================================================================ Tout
    def import_split(self, split: Split, with_images: bool = True) -> dict:
        self.log(f"== {split.name}")
        tournaments = list(split.tournaments.all())
        if not tournaments:
            self.log("  Aucun tournoi rattaché à ce split (voir la gestion ou lp_tournaments --save).")
            return {"rows": 0}
        rows = sum(self.import_tournament_games(t) for t in tournaments)

        players = list(Player.objects.filter(appearances__tournament__split=split).distinct())
        teams = list(
            Team.objects.filter(pk__in=GameAppearance.objects.filter(tournament__split=split).values("team"))
        )
        images = self.sync_player_images(players)
        self.sync_team_logos(set(teams))
        n_stats = self.compute_split_stats(split)

        split.last_imported_at = timezone.now()
        split.save(update_fields=["last_imported_at"])
        self.log(f"  {rows} lignes, {len(players)} joueurs, {images} photos référencées, {n_stats} fiches de stats")

        if with_images:
            n = self.download_images([(t, "logo_filename", "logo") for t in set(teams)])
            self.log(f"  {n} logo(s) téléchargé(s)")
        return {"rows": rows, "players": len(players), "stats": n_stats}
