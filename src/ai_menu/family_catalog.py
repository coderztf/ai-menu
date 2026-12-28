"""Versioned household recipes. The text file is the source, SQLite is the runtime copy."""
from collections import Counter
from pathlib import Path
import re

from .inventory_service import InventoryService, encode

PANTRY = "盐 生抽 老抽 醋 糖 料酒 淀粉 胡椒粉".split()
PANTRY_OPTIONS = PANTRY + ["大葱", "姜", "大蒜"]
MEAT = set("猪肉 五花肉 排骨 牛肉 牛腩 羊肉 鸡肉 鸡翅 鸡腿".split())
SEAFOOD = set("鲈鱼 多宝鱼 带鱼 鲜虾 虾仁".split())
ALIASES = {"西蓝花": "西兰花", "姜": "生姜", "蒜薹": "蒜苔", "小青菜": "上海青",
           "鲜虾": "大虾", "香干": "豆干", "干木耳": "黑木耳", "包菜": "圆白菜"}


def ingredient_id(conn, name):
    alias = ALIASES.get(name)
    key = InventoryService._lookup_ingredient(conn, name)
    if not key and alias:
        key = InventoryService._lookup_ingredient(conn, alias)
    if not key:
        group = ("meat" if name in MEAT else "other_animal" if name in SEAFOOD
                 else "egg" if name == "鸡蛋" else "plant")
        key = InventoryService._create_ingredient(conn, name, group)
        if name in PANTRY:
            conn.execute("UPDATE ingredient SET stock_policy='pantry' WHERE id=?", (key,))
    for label in (name, alias):
        if label:
            conn.execute("INSERT OR IGNORE INTO ingredient_alias VALUES (?,?)", (label, key))
    return key


def materials(raw, role):
    if raw == "-":
        return
    for token in raw.split(","):
        match = re.fullmatch(r"([^?半0-9]+)([?]?)([半0-9].*)", token)
        if not match:
            raise ValueError(token)
        name, optional, amount = match.groups()
        if amount.isdigit():
            amount += "克"
        yield name, amount, role, bool(optional)


def records():
    tiers = Counter()
    seen = set()
    for line in Path(__file__).with_name("family_recipes.txt").read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        number, tier, name, minutes, method, flavor, mains, extra, steps = line.split()
        items = [*materials(mains, "main"), *materials(extra, "supporting"),
                 ("盐", "少许", "supporting", False)]
        primary = {m[0] for m in items if m[2] == "main"}
        if (not primary - {"鸡蛋"} or primary.intersection(PANTRY_OPTIONS)
                or len({m[0] for m in items}) != len(items) or name in seen
                or sum(m[3] for m in items) != steps.count("[") or steps.count("[") > 1
                or steps.count("[") != steps.count("]") or "；" not in steps):
            raise ValueError(line)
        tiers[tier] += 1
        seen.add(name)
        yield int(number), tier, name, int(minutes), method, flavor, items, steps.split("；")
    if tiers != {"常做": 52, "偶尔做": 16, "想试": 8}:
        raise ValueError(tiers)


def install(conn):
    for label in PANTRY:
        ingredient_id(conn, label)
    for number, tier, name, minutes, method, flavor, items, steps in records():
        code = f"family_{number:03}"
        rid = conn.execute("""
            INSERT INTO recipe(code,name,kind,minutes,instructions) VALUES(?,?,'dish',?,?)
            ON CONFLICT(code) DO UPDATE SET name=excluded.name, minutes=excluded.minutes,
              instructions=excluded.instructions RETURNING id
        """, (code, name, minutes, encode(steps))).fetchone()[0]
        conn.execute("""
            INSERT INTO family_recipe VALUES(?,?,?,?,?,?)
            ON CONFLICT(number) DO UPDATE SET method=excluded.method, flavor=excluded.flavor,
              leafy=excluded.leafy
        """, (number, rid, tier, method, flavor, 71 <= number <= 80))
        conn.execute("DELETE FROM recipe_ingredient WHERE recipe_id=?", (rid,))
        for label, amount, role, optional in items:
            accepts_low = optional or label in PANTRY_OPTIONS
            conn.execute("""INSERT INTO recipe_ingredient
                (recipe_id,ingredient_id,amount_hint,accepts_low,role,optional)
                VALUES(?,?,?,?,?,?)""",
                         (rid, ingredient_id(conn, label), amount, accepts_low, role, optional))
