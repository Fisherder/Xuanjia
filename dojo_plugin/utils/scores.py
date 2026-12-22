from .background_stats import get_cached_stat
from .redis_pool import get_redis


def dojo_scores_cache_key(dojo_id):
    return f"stats:scores:dojo:{dojo_id}"


def module_scores_cache_key(dojo_id, module_index):
    return f"stats:scores:module:{dojo_id}:{module_index}"


def dojo_user_score_hash_key(dojo_id):
    return f"stats:user_score:dojo:{dojo_id}"


def dojo_meta_cache_key(dojo_id):
    return f"stats:meta:dojo:{dojo_id}"


def module_user_score_hash_key(dojo_id, module_index):
    return f"stats:user_score:module:{dojo_id}:{module_index}"


def module_meta_cache_key(dojo_id, module_index):
    return f"stats:meta:module:{dojo_id}:{module_index}"


def _parse_rank_solves(raw):
    if not raw or ":" not in str(raw):
        return None, 0
    rank_str, solves_str = str(raw).split(":", 1)
    try:
        return int(rank_str), int(solves_str)
    except (TypeError, ValueError):
        return None, 0


def _lookup_companion_entry(hash_key, meta_key, user_id):
    try:
        client = get_redis(decode_responses=True)
        pipe = client.pipeline()
        pipe.hget(hash_key, str(user_id))
        pipe.get(meta_key)
        entry_raw, meta_raw = pipe.execute()
    except Exception:
        return False, None, 0, 0

    if meta_raw is None:
        return False, None, 0, 0
    try:
        total = int(meta_raw)
    except (TypeError, ValueError):
        total = 0
    rank, solves = _parse_rank_solves(entry_raw)
    return True, rank, solves, total


def get_dojo_scores(dojo_id):
    cached = get_cached_stat(dojo_scores_cache_key(dojo_id))
    if cached:
        return cached
    return {"ranks": [], "solves": {}}


def get_module_scores(dojo_id, module_index):
    cached = get_cached_stat(module_scores_cache_key(dojo_id, module_index))
    if cached:
        return cached
    return {"ranks": [], "solves": {}}


def get_user_dojo_rank(dojo_id, user_id):
    found, rank, _solves, _total = _lookup_companion_entry(
        dojo_user_score_hash_key(dojo_id),
        dojo_meta_cache_key(dojo_id),
        user_id,
    )
    if found:
        return rank
    scores = get_dojo_scores(dojo_id)
    ranks = scores.get("ranks", [])
    try:
        return ranks.index(user_id) + 1
    except ValueError:
        return None


def get_user_module_rank(dojo_id, module_index, user_id):
    found, rank, _solves, _total = _lookup_companion_entry(
        module_user_score_hash_key(dojo_id, module_index),
        module_meta_cache_key(dojo_id, module_index),
        user_id,
    )
    if found:
        return rank
    scores = get_module_scores(dojo_id, module_index)
    ranks = scores.get("ranks", [])
    try:
        return ranks.index(user_id) + 1
    except ValueError:
        return None


def get_user_dojo_solves(dojo_id, user_id):
    found, _rank, solves, _total = _lookup_companion_entry(
        dojo_user_score_hash_key(dojo_id),
        dojo_meta_cache_key(dojo_id),
        user_id,
    )
    if found:
        return solves
    scores = get_dojo_scores(dojo_id)
    solves_map = scores.get("solves", {})
    return solves_map.get(str(user_id)) or solves_map.get(user_id) or 0


def get_user_module_solves(dojo_id, module_index, user_id):
    found, _rank, solves, _total = _lookup_companion_entry(
        module_user_score_hash_key(dojo_id, module_index),
        module_meta_cache_key(dojo_id, module_index),
        user_id,
    )
    if found:
        return solves
    scores = get_module_scores(dojo_id, module_index)
    solves_map = scores.get("solves", {})
    return solves_map.get(str(user_id)) or solves_map.get(user_id) or 0


def get_user_scores_batch(user_id, dojos):
    dojo_scores = {
        "user_ranks": {user_id: {}},
        "user_solves": {user_id: {}},
        "dojo_ranks": {},
    }
    module_scores = {
        "user_ranks": {user_id: {}},
        "user_solves": {user_id: {}},
        "module_ranks": {},
    }
    if not dojos:
        return dojo_scores, module_scores

    uid_str = str(user_id)
    requests = []
    for dojo in dojos:
        requests.append(("dojo", dojo, None))
        for module in dojo.modules:
            requests.append(("module", dojo, module))

    results = None
    try:
        client = get_redis(decode_responses=True)
        pipe = client.pipeline()
        for kind, dojo, module in requests:
            if kind == "dojo":
                pipe.hget(dojo_user_score_hash_key(dojo.dojo_id), uid_str)
                pipe.get(dojo_meta_cache_key(dojo.dojo_id))
            else:
                pipe.hget(module_user_score_hash_key(dojo.dojo_id, module.module_index), uid_str)
                pipe.get(module_meta_cache_key(dojo.dojo_id, module.module_index))
        results = pipe.execute()
    except Exception:
        results = None

    for idx, (kind, dojo, module) in enumerate(requests):
        dojo_id = dojo.id
        entry_raw = results[idx * 2] if results is not None else None
        meta_raw = results[idx * 2 + 1] if results is not None else None

        if kind == "dojo":
            module_scores["module_ranks"][dojo_id] = {}
            module_scores["user_ranks"][user_id][dojo_id] = {}
            module_scores["user_solves"][user_id][dojo_id] = {}

            if meta_raw is not None:
                try:
                    total = int(meta_raw)
                except (TypeError, ValueError):
                    total = 0
                dojo_scores["dojo_ranks"][dojo_id] = range(max(0, total))
                rank, solves_count = _parse_rank_solves(entry_raw)
                if rank is not None:
                    dojo_scores["user_ranks"][user_id][dojo_id] = rank
                    dojo_scores["user_solves"][user_id][dojo_id] = solves_count
            else:
                scores = get_dojo_scores(dojo.dojo_id)
                ranks = scores.get("ranks", [])
                solves_map = scores.get("solves", {})
                dojo_scores["dojo_ranks"][dojo_id] = ranks
                try:
                    dojo_scores["user_ranks"][user_id][dojo_id] = ranks.index(user_id) + 1
                    dojo_scores["user_solves"][user_id][dojo_id] = (
                        solves_map.get(uid_str) or solves_map.get(user_id) or 0
                    )
                except ValueError:
                    pass
        else:
            module_index = module.module_index
            if meta_raw is not None:
                try:
                    total = int(meta_raw)
                except (TypeError, ValueError):
                    total = 0
                module_scores["module_ranks"][dojo_id][module_index] = range(max(0, total))
                rank, solves_count = _parse_rank_solves(entry_raw)
                if rank is not None:
                    module_scores["user_ranks"][user_id][dojo_id][module_index] = rank
                    module_scores["user_solves"][user_id][dojo_id][module_index] = solves_count
            else:
                m_scores = get_module_scores(dojo.dojo_id, module_index)
                m_ranks = m_scores.get("ranks", [])
                m_solves = m_scores.get("solves", {})
                module_scores["module_ranks"][dojo_id][module_index] = m_ranks
                try:
                    module_scores["user_ranks"][user_id][dojo_id][module_index] = m_ranks.index(user_id) + 1
                    module_scores["user_solves"][user_id][dojo_id][module_index] = (
                        m_solves.get(uid_str) or m_solves.get(user_id) or 0
                    )
                except ValueError:
                    pass

    return dojo_scores, module_scores
