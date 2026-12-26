"""编制编辑器网格差异规划辅助模块（将原 `_pe_plan` 拆为清晰的无状态步骤）。"""
from __future__ import annotations

from .templedit_grid import apply_slot_addition


def _resolve_pool(g, tag, country_pool_fn, live_pool_fn):
    try:
        country_pool = country_pool_fn(g, tag=tag)
    except Exception:
        country_pool = None
    if country_pool is not None:
        return country_pool, country_pool, "country_deployment_pool"
    try:
        pool = live_pool_fn(g)
    except Exception:
        pool = {}
    return None, pool, "heap_live_pool"


def _normalize_want_counts(counts: dict, label: str):
    want = {}
    for nm, cnt in counts.items():
        n2 = nm
        if label == "line" and n2 == "artillery":
            n2 = "artillery_brigade"
        elif label == "support" and n2 == "artillery_brigade":
            n2 = "artillery"
        try:
            c = int(cnt)
        except (TypeError, ValueError):
            return None, "count for %r is not a number" % nm
        if c < 0 or c > 60:
            return None, "count for %r out of range" % nm
        want[n2] = want.get(n2, 0) + c
    return want, None


def _apply_removals(removals, label: str, slots: list, names: list, null_ptr: int):
    for nm, w in removals:
        cur = [i for i, n in enumerate(names) if n == nm]
        to_drop = cur[w:]
        if label == "support" and not null_ptr:
            for i in reversed(to_drop):
                slots.pop(i)
                names.pop(i)
        else:
            if not null_ptr:
                return "cannot remove %r: template has no empty column" % nm
            for i in to_drop:
                slots[i] = null_ptr
                names[i] = ""
    return None


def _support_capacity(arr: dict, label: str) -> int:
    if label != "support":
        return 5
    dims = arr.get("dims")
    if isinstance(dims, (list, tuple)) and len(dims) == 2:
        cap_grid = int(dims[0] or 0) * int(dims[1] or 0)
        if 1 <= cap_grid <= 10:
            return cap_grid
    return 5


def pe_plan(g, arr: dict, counts, label: str, tag=None, *, country_pool_fn, live_pool_fn):
    """规划单组编制数组（line / support）的新槽位指针序列，返回 `(new_slots, info_or_err)`。"""
    if not counts:
        return None, None

    country_pool, pool, pool_source = _resolve_pool(g, tag, country_pool_fn, live_pool_fn)
    by_name = {}
    for e, nm in zip(arr["ptrs"], arr["names"]):
        if nm:
            by_name.setdefault(nm, e)
    null_ptr = next((e for e, nm in zip(arr["ptrs"], arr["names"]) if not nm), 0)

    want, err = _normalize_want_counts(counts, label)
    if err:
        return None, err

    slots = list(arr["ptrs"])
    names = list(arr["names"])
    removals, additions = [], []
    for nm, w in want.items():
        cur_n = sum(1 for n in names if n == nm)
        if w < cur_n:
            removals.append((nm, w))
        elif w > cur_n:
            additions.append((nm, w))

    rem_err = _apply_removals(removals, label, slots, names, null_ptr)
    if rem_err:
        return None, rem_err

    max_supp_slots = _support_capacity(arr, label)
    for nm, w in additions:
        ptr = by_name.get(nm) or pool.get(nm)
        if not ptr:
            if country_pool is not None:
                return None, (
                    "subunit %r is not unlocked by %s (or unknown subunit; "
                    "not in CDeploymentStatus+0x20 unlocked pool of %d subunits)"
                    % (nm, tag or "player", len(country_pool))
                )
            return None, "no subunit named %r (not in template, not in live pool)" % nm
        need = w - sum(1 for n in names if n == nm)
        if need <= 0:
            continue
        slots, names, add_err = apply_slot_addition(
            g, label, arr, slots, names, ptr, nm, need, null_ptr, max_supp_slots,
        )
        if add_err:
            return None, add_err

    return slots, {
        "before": arr["names"],
        "after": names,
        "size": len(slots),
        "before_size": arr["size"],
        "counts": want,
        "pool_source": pool_source,
    }
