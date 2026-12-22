from flask import request
from flask_restx import Namespace, Resource
from CTFd.models import Users, db, Solves, Challenges
from CTFd.utils.decorators import ratelimit

from ...config import SCORE_CACHE_TTL
from ...models import Dojos, DojoChallenges
from ...utils.redis_pool import singleflight_swr

score_namespace = Namespace("score")

OFFICIAL_GLOBAL_SCORE_CACHE_KEY = "stats:scores:official_global:v1"


def _compute_official_global_standings():
    official_challenges = (
        Challenges.query
        .join(DojoChallenges)
        .join(Dojos)
        .filter(Dojos.official, DojoChallenges.visible())
        .distinct()
        .with_entities(Challenges.id)
    )
    rank = db.func.row_number().over(
        order_by=(db.func.count(Solves.id).desc(), db.func.max(Solves.id))
    ).label("rank")
    scoreboard = (
        db.session.query(rank, Solves.user_id, db.func.count(Solves.id).label("solves"))
        .join(official_challenges.subquery())
        .group_by(Solves.user_id)
        .order_by(rank)
        .all()
    )
    max_score = official_challenges.count()
    return {
        "max_score": int(max_score),
        "user_count": len(scoreboard),
        "ranks": {
            str(row.user_id): f"{int(row.rank)}:{int(row.solves)}"
            for row in scoreboard
        },
    }


@score_namespace.route("/validate")
class ValidateUser(Resource):
    """
    /validate?username=user&email=user@test.com
    This endpoint is publicly available, no auth needed.
    Returns 1 or 0 depending on if username/email exists or not.
    """
    @ratelimit(method="GET", limit=10, interval=60)
    def get(self):
        username = request.args.get("username")
        email = request.args.get("email")
        if not username or not email:
            return {"error": "必须提供 `username` 和 `email` 参数。"}, 400

        return int(bool(Users.query.filter_by(name=username, email=email, hidden=False).first()))


@score_namespace.route("")
class ScoreUser(Resource):
    """
    /score?username=user
    This endpoint is publicly available with no auth needed.
    Returns formatted data regarding a user's score.
    """
    @ratelimit(method="GET", limit=30, interval=60)
    def get(self):
        username = request.args.get("username")
        if not username:
            return {"error": "必须提供 `username` 参数。"}, 400

        user = Users.query.filter_by(name=username, hidden=False).first()
        if not user:
            return {"error": "用户不存在。"}, 400

        standings = singleflight_swr(
            OFFICIAL_GLOBAL_SCORE_CACHE_KEY,
            SCORE_CACHE_TTL,
            _compute_official_global_standings,
        )
        entry = (standings.get("ranks") or {}).get(str(user.id))
        if not entry:
            return {"error": "该用户暂无排行。"}, 400

        rank_str, solves_str = entry.split(":", 1)
        max_score = standings["max_score"]
        user_count = standings["user_count"]
        return f"{rank_str}:{solves_str}:{max_score}:{solves_str}:{max_score}:{user_count}"
