"""Resolve household recipes against one transactional inventory snapshot."""
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from itertools import combinations
import json
import re

from .family_catalog import ALIASES, PANTRY, PANTRY_OPTIONS
from .inventory_service import InventoryError, encode
from .recipe_ai import recipe_name_key
from .recommender import ingredients_are_disjoint, valid_menu_groups


# Only these vegetable portions can shrink without changing the dish.
FLEXIBLE_VEGETABLES = {3: "杏鲍菇", 4: "平菇", 5: "蒜薹", 6: "芹菜"}


def installed(conn):
    return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE name='family_settings'").fetchone())


def preferences(conn):
    row = conn.execute("SELECT * FROM family_settings WHERE id=1").fetchone()
    recipes = [dict(r) for r in conn.execute("""
        SELECT f.number,r.name,f.tier FROM family_recipe f JOIN recipe r ON r.id=f.recipe_id
        ORDER BY number""")]
    return dict(version=row["version"], shopping=bool(row["shopping"]),
                pantry=json.loads(row["pantry"]), options=PANTRY_OPTIONS, recipes=recipes)


def change_preferences(conn, data):
    settings = preferences(conn)
    if data["version"] != settings["version"]:
        raise InventoryError("PREFERENCE_CONFLICT")
    if not set(data["pantry"]) <= set(PANTRY_OPTIONS):
        raise InventoryError("INVALID_INPUT")
    for number, tier in data["tiers"].items():
        if not conn.execute("UPDATE family_recipe SET tier=? WHERE number=? AND tier!='想试'",
                            (tier, int(number))).rowcount:
            raise InventoryError("INVALID_INPUT")
    conn.execute("UPDATE family_settings SET shopping=?,pantry=?,version=version+1 WHERE id=1",
                 (data["shopping"], encode(sorted(set(data["pantry"])))))
    return preferences(conn)


def feedback(conn, data):
    day, rid, choice = data["day"], data["recipe_id"], data["choice"]
    row = conn.execute("""
        SELECT r.name FROM cooking_event c JOIN daily_menu_item m USING(menu_date)
        JOIN recipe r ON r.id=m.recipe_id
        WHERE c.menu_date=? AND m.recipe_id=? AND json_extract(m.snapshot,'$.trial')=1
        AND m.slot IN (SELECT value FROM json_each(c.cooked_slots))""", (day, rid)).fetchone()
    if not row:
        raise InventoryError("INVALID_INPUT")
    saved = conn.execute("SELECT choice FROM family_feedback WHERE menu_date=?", (day,)).fetchone()
    if saved:
        if saved[0] != choice:
            raise InventoryError("PREFERENCE_CONFLICT")
        return {"choice": choice}
    conn.execute("INSERT INTO family_feedback VALUES (?,?,?)", (day, rid, choice))
    if choice == "不喜欢":
        conn.execute("INSERT OR IGNORE INTO dish_blocklist VALUES (?,?)", (recipe_name_key(row[0]), row[0]))
    elif choice != "跳过":
        if not conn.execute("UPDATE family_recipe SET tier=? WHERE recipe_id=? AND tier='想试'",
                            (choice, rid)).rowcount:
            raise InventoryError("PREFERENCE_CONFLICT")
    if choice != "跳过":
        conn.execute("UPDATE family_settings SET version=version+1 WHERE id=1")
    return {"choice": choice}


@dataclass
class Dish:
    id: int
    number: int
    method: str
    flavor: str
    leafy: bool
    trial: bool
    points: int
    snapshot: dict
    main: set = field(default_factory=set)
    groups: set = field(default_factory=set)
    low: set = field(default_factory=set)
    priority: set = field(default_factory=set)
    missing: dict = field(default_factory=dict)
    unavailable: set = field(default_factory=set)


def history(conn, day):
    since = (date.fromisoformat(day) - timedelta(days=30)).isoformat()
    dates = defaultdict(set)
    for when, name in conn.execute("""
        SELECT c.menu_date,json_extract(m.snapshot,'$.name')
        FROM cooking_event c JOIN daily_menu_item m USING(menu_date)
        JOIN json_each(c.cooked_slots) slots ON slots.value=m.slot
        WHERE c.menu_date>=? AND c.menu_date<?""", (since, day)):
        dates[recipe_name_key(name)].add(when)
    return dates


def candidates(conn, day, blocked, restricted, settings):
    items = defaultdict(list)
    for item in conn.execute("""
        SELECT ri.*,i.name,i.code,i.food_group,i.stock_policy,s.state,s.prioritize,
               a.ingredient_id IS NOT NULL AS archived
        FROM recipe_ingredient ri JOIN family_recipe f USING(recipe_id)
        JOIN ingredient i ON i.id=ri.ingredient_id LEFT JOIN inventory s USING(ingredient_id)
        LEFT JOIN archived_ingredient a USING(ingredient_id) ORDER BY ri.recipe_id,i.id"""):
        items[item["recipe_id"]].append(item)
    dates = history(conn, day)
    start = (date.fromisoformat(day) - timedelta(days=7)).isoformat()
    for r in conn.execute("""SELECT f.*,r.name,r.minutes,r.instructions FROM family_recipe f
            JOIN recipe r ON r.id=f.recipe_id WHERE r.active AND r.kind='dish' ORDER BY f.number"""):
        rid = r["recipe_id"]
        key = recipe_name_key(r["name"])
        if key in blocked or rid in restricted or not items[rid]:
            continue
        cooked = dates[key]
        points = 3 * (r["tier"] == "常做") + min(2, len(cooked)) - 6 * any(d >= start for d in cooked)
        snap = dict(recipe_id=rid, name=r["name"], minutes=r["minutes"], ingredients=[],
                    trial=r["tier"] == "想试")
        dish = Dish(rid, r["number"], r["method"], r["flavor"], r["leafy"], snap["trial"], points, snap)
        skip = False
        for item in items[rid]:
            iid, name, state = item["ingredient_id"], item["name"], item["state"]
            policy = item["stock_policy"]
            vegetable = FLEXIBLE_VEGETABLES.get(dish.number)
            use_remaining = state == "low" and name in (vegetable, ALIASES.get(vegetable))
            label = "姜" if name == ALIASES["姜"] else name
            stocked = label in settings["pantry"]
            if stocked or label in PANTRY:
                available = stocked and state != "empty" and not item["archived"]
            else:
                available = not item["archived"] and (policy == "unlimited" or state == "enough"
                                                      or use_remaining or (state == "low" and item["accepts_low"]))
            if not available:
                if item["optional"]:
                    skip = True
                    continue
                if policy == "tracked" and not stocked and label not in PANTRY and state in (None, "empty"):
                    dish.missing[iid] = dict(ingredient_id=iid, code=item["code"], name=name,
                                             amount_hint=item["amount_hint"])
                else:
                    dish.unavailable.add(name)
            elif state == "low":
                dish.low.add(iid)
            if item["prioritize"] and available:
                dish.priority.add(iid)
            if item["role"] == "main":
                dish.main.add(iid)
            dish.groups.add(item["food_group"])
            snap["ingredients"].append(dict(ingredient_id=iid, name=name, stock_policy=policy,
                                             amount_hint="按现有量" if use_remaining else item["amount_hint"],
                                             role=item["role"]))
        snap["instructions"] = [re.sub(r"\[([^]]+)\]", "" if skip else r"\1", step)
                                for step in json.loads(r["instructions"])]
        yield dish


def score(combo, missing):
    methods = {d.method for d in combo}
    return (sum(d.points for d in combo)
            + 6 * len(set.union(*(d.priority for d in combo)))
            + 3 * sum(len(d.low) for d in combo)
            + 4 * any(d.leafy for d in combo) + 3 * (len(methods) >= 2)
            - 5 * (len({d.flavor for d in combo}) == 1) - 3 * (methods == {"炒"})
            - sum(d.snapshot["minutes"] for d in combo) // 30 - 4 * len(missing))


def shopping_list(combo):
    result, amounts = {}, defaultdict(dict)
    for dish in combo:
        for iid, item in dish.missing.items():
            result[iid] = item.copy()
            # Count half-units exactly. Keep distinct units separate on the shopping list.
            match = re.fullmatch(r"(半|\d+)(.+?)", item["amount_hint"])
            if not match:
                raise ValueError(item["amount_hint"])
            amount, unit = match.groups()
            halves = 1 if amount == "半" else 2 * int(amount)
            amounts[iid][unit] = amounts[iid].get(unit, 0) + halves
    for iid, item in result.items():
        item["amount_hint"] = "、".join(
            ("半" if halves == 1 else f"{halves / 2:g}") + unit
            for unit, halves in amounts[iid].items()
        )
    return list(result.values())


def select(conn, menu, action, payload, blocked, restricted):
    settings = preferences(conn)
    limit = 2 if settings["shopping"] else 0
    slot = payload.get("slot")
    fixed = {d["recipe_id"]: d for d in menu["dishes"] if slot and d["slot"] != slot}
    old = {recipe_name_key(d["name"]) for d in menu["dishes"]}
    trial = action == "trial" or any(d.get("trial") for d in fixed.values())
    pool = []
    for d in candidates(conn, menu["menu_date"], blocked, restricted, settings):
        if d.trial and not trial:
            continue
        if d.id in fixed:
            if d.unavailable or len(d.missing) > limit:
                raise InventoryError("RETAINED_UNAVAILABLE")
            prior = fixed[d.id]
            if any(prior.get(k) != v for k, v in d.snapshot.items()):
                raise InventoryError("RETAINED_UNAVAILABLE")
            d.snapshot = prior
        pool.append(d)
    retained = sorted((d for d in pool if d.id in fixed), key=lambda d: fixed[d.id]["slot"])
    if len(retained) != len(fixed):
        raise InventoryError("RETAINED_UNAVAILABLE")
    extras = [d for d in pool if d.id not in fixed]
    usable = [d for d in extras if not d.unavailable and len(d.missing) <= limit]
    chosen = best_table(retained, usable, trial, old, action, limit)
    if not chosen:
        # Find one coherent near miss, not the first N ingredients in catalog order.
        closest = best_table(retained, extras, trial, old, action, None)
        hints = sorted({name for d in closest for name in d.unavailable})
        hints.extend(i["name"] for i in shopping_list(closest))
        if action in ("replace", "trial") or menu["status"] == "ready":
            raise InventoryError("NO_ALTERNATIVE", missing=hints)
        return [], [], dict(reason="no_feasible_menu", unavailable_ingredient_ids=[], missing=hints)
    if slot:
        chosen.insert(slot - 1, chosen.pop())
    return chosen, shopping_list(chosen), None


def best_table(retained, extras, trial, old, action, limit):
    best, chosen = None, []
    for extra in combinations(extras, 3 - len(retained)):
        combo = retained + list(extra)
        if sum(d.trial for d in combo) != int(trial):
            continue
        if not valid_menu_groups([d.groups for d in combo]):
            continue
        if not ingredients_are_disjoint(d.main for d in combo) or not ingredients_are_disjoint(d.low for d in combo):
            continue
        missing = set.union(*(set(d.missing) for d in combo))
        if limit is not None and len(missing) > limit:
            continue
        if action in ("replace", "trial") and {recipe_name_key(d.snapshot["name"]) for d in combo} == old:
            continue
        rank = (-score(combo, missing), len(missing), sorted(d.number for d in combo))
        if limit is None:
            unavailable = set.union(*(d.unavailable for d in combo))
            rank = (len(unavailable) + len(missing), len(unavailable), *rank)
        else:
            rank = (bool(missing), *rank)
        if best is None or rank < best:
            best, chosen = rank, combo
    return chosen
