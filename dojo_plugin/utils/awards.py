import functools
import inspect
import json

from CTFd.models import db
from flask import abort

from .background_stats import get_cached_stat
from .redis_pool import get_redis
from ..models import DojoChallenges, Dojos, Emojis
from .feed import publish_emoji_earned


CACHE_KEY_EMOJIS = "stats:emojis"
CACHE_KEY_EMOJIS_BY_USER = "stats:emojis:by_user"
CACHE_KEY_EMOJIS_META = "stats:emojis:meta"


def get_user_emojis(user, dojos=None):
    emojis = []
    candidate_dojos = Dojos.query.all() if dojos is None else dojos
    for dojo in candidate_dojos:
        emoji = dojo.award and dojo.award.get("emoji", None)
        if not emoji:
            continue
        if dojo.challenges and dojo.completed(user):
            emojis.append((emoji, dojo.name or dojo.reference_id, dojo.hex_dojo_id))
    return emojis


def _load_raw_emojis(target_user_ids=None):
    if target_user_ids is not None:
        uid_list = list(dict.fromkeys(str(uid) for uid in target_user_ids if uid is not None))
        if not uid_list:
            return {}
        try:
            client = get_redis(decode_responses=True)
            pipe = client.pipeline()
            pipe.get(CACHE_KEY_EMOJIS_META)
            pipe.hmget(CACHE_KEY_EMOJIS_BY_USER, uid_list)
            meta_raw, values = pipe.execute()
            if meta_raw is not None:
                loaded = {}
                for uid_str, raw in zip(uid_list, values):
                    if raw:
                        loaded[uid_str] = json.loads(raw)
                return loaded
        except Exception:
            pass
        cached = get_cached_stat(CACHE_KEY_EMOJIS)
        if not cached:
            return {}
        all_emojis = cached.get("emojis", {})
        return {uid_str: all_emojis[uid_str] for uid_str in uid_list if uid_str in all_emojis}

    cached = get_cached_stat(CACHE_KEY_EMOJIS)
    if not cached:
        return {}
    return cached.get("emojis", {})


def get_viewable_emojis(user, target_user_ids=None):
    raw_emojis = _load_raw_emojis(target_user_ids=target_user_ids)
    if not raw_emojis:
        return {}

    needs_dojo_lookup = any(
        entry.get("category")
        for emoji_list in raw_emojis.values()
        for entry in emoji_list
    )
    viewable_dojos = (
        {
            dojo.hex_dojo_id: dojo
            for dojo in Dojos.viewable(user=user).where(Dojos.data["type"].astext != "example")
        }
        if needs_dojo_lookup
        else {}
    )

    result = {}
    for user_id_str, emoji_list in raw_emojis.items():
        filtered = []
        for emoji_entry in emoji_list:
            category = emoji_entry["category"]
            emoji = emoji_entry["emoji"]
            if category and category not in viewable_dojos:
                continue
            if not emoji:
                if not category:
                    continue
                if not viewable_dojos[category].award or not viewable_dojos[category].award.get("emoji"):
                    continue
                emoji = viewable_dojos[category].award["emoji"]
            filtered.append({
                "text": emoji_entry["text"],
                "emoji": emoji,
                "count": emoji_entry["count"],
                "url": emoji_entry["url"],
                "stale": emoji_entry["stale"],
                "category": emoji_entry["category"],
            })
        if filtered:
            result[int(user_id_str)] = filtered
    return result


def _candidate_award_dojos(dojo=None, challenge_id=None):
    if dojo is None and challenge_id is None:
        return None
    candidates = {}
    if challenge_id is not None:
        linked = (
            Dojos.query.join(DojoChallenges, DojoChallenges.dojo_id == Dojos.dojo_id)
            .filter(DojoChallenges.challenge_id == challenge_id)
            .distinct()
            .all()
        )
        for row in linked:
            candidates[row.dojo_id] = row
    if dojo is not None:
        candidates[dojo.dojo_id] = dojo
    return [
        row for row in candidates.values()
        if row.award and row.award.get("emoji")
    ]


def update_awards(user, *, dojo=None, challenge_id=None):
    candidate_dojos = _candidate_award_dojos(dojo=dojo, challenge_id=challenge_id)
    if candidate_dojos is not None and not candidate_dojos:
        return
    dojos_by_hex = (
        {row.hex_dojo_id: row for row in candidate_dojos}
        if candidate_dojos is not None
        else {}
    )
    current_emojis = get_user_emojis(user, dojos=candidate_dojos)
    for emoji, dojo_display_name, hex_dojo_id in current_emojis:
        emoji_award = Emojis.query.filter(
            Emojis.user == user,
            Emojis.category == hex_dojo_id,
            Emojis.name == "CURRENT",
        ).first()
        if emoji_award:
            continue

        award_dojo = dojos_by_hex.get(hex_dojo_id) or Dojos.query.filter_by(
            dojo_id=Dojos.hex_to_int(hex_dojo_id)
        ).first()
        if not award_dojo:
            continue

        display_name = award_dojo.name or award_dojo.reference_id
        description = f"Awarded for completing the {display_name} dojo."

        if emoji_award := Emojis.query.filter(
            Emojis.user == user,
            Emojis.category == hex_dojo_id,
            Emojis.name == "STALE",
        ).first():
            emoji_award.name = "CURRENT"
        else:
            db.session.add(
                Emojis(
                    user=user,
                    name="CURRENT",
                    description=description,
                    category=hex_dojo_id,
                    icon=None,
                )
            )
        db.session.commit()

        if award_dojo.official or award_dojo.data.get("type") == "public":
            publish_emoji_earned(
                user,
                emoji,
                display_name,
                description,
                dojo_id=award_dojo.reference_id,
                dojo_name=display_name,
            )


def grant_award(user, emoji, description, category):
    db.session.add(Emojis(user=user, name="CUSTOM", description=description, category=category, icon=emoji))
    db.session.commit()


def dojo_gives_awards(func):
    signature = inspect.signature(func)
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        bound_args = signature.bind(*args, **kwargs)
        bound_args.apply_defaults()

        dojo = bound_args.arguments["dojo"]
        if "grant_awards" not in dojo.permissions:
            abort(403)
        return func(*bound_args.args, **bound_args.kwargs)
    return wrapper
