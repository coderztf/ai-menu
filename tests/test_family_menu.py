from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from ai_menu.api import create_app
from ai_menu.family_menu import best_table, candidates, preferences, score, shopping_list
from ai_menu.inventory_service import InventoryError
from ai_menu.menu_service import MenuService, SHANGHAI
from ai_menu.migrate import migrate
from ai_menu.scheduler import generate_if_due
from ai_menu.seed_recipes import seed


class FamilyTest(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "menu.db"
        migrate(self.path)
        self.day = "2026-12-24"
        self.clock = lambda: date.fromisoformat(self.day)
        self.service = MenuService(self.path, self.clock, require_model=True)
        self.base = "/menu/api/v1"

    def stock(self, names, state="enough"):
        with self.service.transaction(write=True) as c:
            for name in names.split():
                self.assertEqual(c.execute("""
                    INSERT OR REPLACE INTO inventory(ingredient_id,state)
                    SELECT id,? FROM ingredient WHERE name=?""", (state, name)).rowcount, 1)
            c.execute("UPDATE household_state SET stock_version=stock_version+1")

    def only(self, *numbers):
        with self.service.transaction(write=True) as c:
            c.execute("UPDATE recipe SET active=0")
            c.executemany("UPDATE recipe SET active=1 WHERE id=(SELECT recipe_id FROM family_recipe WHERE number=?)",
                          [(n,) for n in numbers])

    def write(self, op="generate", **kw):
        if op != "generate":
            m = self.service.get_today()
            kw.update(revision=m["revision"], stock_version=m["current_stock_version"])
        return self.service.write_menu(op, self.day, uuid4(), kw)

    def prefs(self, shopping=False, **changes):
        p = self.service.get_preferences()
        data = dict(shopping=shopping, version=p["version"], pantry=p["pantry"], tiers={})
        return self.service.write_preferences("preferences", uuid4(), data | changes)

    def dishes(self):
        with self.service.transaction() as c:
            return {d.number: d for d in candidates(c, self.day, {}, set(), preferences(c))}

    def egg_menu(self):
        self.only(60, 83, 87)
        self.stock("杏鲍菇 茄子")
        self.stock("洋葱", "empty")
        menu = self.write()
        self.assertEqual(menu["dishes"][0]["name"], "肉末蒸蛋")
        self.service.set_dish_blocked("肉末蒸蛋", True)
        return menu

    def test_replace_with_remaining_scapes(self):
        self.check_scapes(False)

    def test_replace_with_remaining_scapes_shopping(self):
        self.check_scapes(True)

    def check_scapes(self, shopping):
        self.prefs(shopping)
        self.stock("蒜薹 青椒 西蓝花 牛肉 鸡肉 土豆", "low")
        self.stock("鸡翅")
        old = self.egg_menu()
        self.only(2, 3, 5, 60, 83, 87)
        before = self.service.get_inventory()
        payload = dict(scope="one", slot=1, revision=old["revision"], stock_version=old["stock_version"])
        key = uuid4()
        result = self.service.write_menu("replace", self.day, key, payload)
        self.assertEqual(result, self.service.write_menu("replace", self.day, key, payload))
        self.assertEqual(result, self.service.get_today())
        self.assertEqual(result["revision"], old["revision"] + 1)
        self.assertEqual(result["dishes"][1:], old["dishes"][1:])
        dish = result["dishes"][0]
        self.assertEqual(dish["name"], "蒜薹炒肉")
        self.assertEqual({i["name"]: i["amount_hint"] for i in dish["ingredients"]}["蒜薹"], "按现有量")
        self.assertEqual(result["supplemental_ingredients"], [])
        self.assertEqual(before, self.service.get_inventory())

    def test_flexible_portions(self):
        self.assertEqual(shopping_list([self.dishes()[5]])[0]["amount_hint"], "250克")
        self.stock("蒜薹", "empty")
        self.assertEqual(shopping_list([self.dishes()[5]])[0]["amount_hint"], "250克")
        self.stock("蒜薹")
        self.assertFalse(self.dishes()[5].missing)
        self.assertIn("250克", [i["amount_hint"] for i in self.dishes()[5].snapshot["ingredients"]])
        self.stock("杏鲍菇 平菇 蒜薹 芹菜 牛肉 青椒", "low")
        dishes = self.dishes()
        for n in (3, 4, 5, 6):
            self.assertFalse(dishes[n].unavailable or dishes[n].missing)
            self.assertEqual(len(dishes[n].low), 1)
        self.assertIn("杏鲍菇", dishes[83].unavailable)
        self.assertIn("牛肉", dishes[21].unavailable)
        self.assertIn("青椒", dishes[1].unavailable)

    def test_no_purchase_before_higher_score(self):
        self.stock("蒜薹", "low")
        self.stock("杏鲍菇 茄子")
        dishes = self.dishes()
        fixed = [dishes[83], dishes[87]]
        onion, scapes = dishes[2], dishes[5]
        onion.points += 20
        self.assertGreater(score(fixed + [onion], onion.missing), score(fixed + [scapes], {}))
        chosen = best_table(fixed, [onion, scapes], False, set(), "generate", 2)
        self.assertEqual(chosen[-1].number, 5)

    def test_only_onion_replacement(self):
        old = self.egg_menu()
        self.only(2, 60, 83, 87)
        before = self.service.get_inventory()
        with self.assertRaisesRegex(InventoryError, "NO_ALTERNATIVE") as error:
            self.write("replace", scope="one", slot=1)
        self.assertEqual(error.exception.details["missing"], ["洋葱"])
        self.assertEqual(self.service.get_today(), old)
        self.assertEqual(self.service.get_inventory(), before)
        self.prefs(True)
        result = self.write("replace", scope="one", slot=1)
        self.assertEqual([(i["name"], i["amount_hint"]) for i in result["supplemental_ingredients"]],
                         [("洋葱", "1个")])
        self.assertEqual(self.service.get_today(), result)
        self.assertEqual(self.service.get_inventory(), before)

    def test_aromatics_default_and_override(self):
        prefs = self.service.get_preferences()
        self.assertEqual(prefs["pantry"], "盐 生抽 老抽 醋 糖 料酒 淀粉 胡椒粉 大葱 姜 大蒜".split())
        self.assertEqual(prefs["options"], prefs["pantry"])
        self.only(1, 71, 75)
        self.stock("青椒 生菜 空心菜")
        before = self.service.get_inventory()
        menu = self.write()
        self.assertEqual(menu["status"], "ready")
        self.assertIn("姜切丝", str(menu["dishes"][0]))
        self.assertEqual(menu["supplemental_ingredients"], [])
        self.assertEqual(before, self.service.get_inventory())
        self.stock("大蒜", "low")
        with self.assertRaisesRegex(InventoryError, "NO_ALTERNATIVE"):
            self.write()
        self.stock("大蒜 姜", "empty")
        dishes = self.dishes()
        self.assertNotIn("姜", str(dishes[1].snapshot))
        self.assertEqual(dishes[71].unavailable, {"大蒜"})
        self.assertFalse(dishes[71].missing)
        self.assertEqual(self.service.get_today()["dishes"], menu["dishes"])

    def test_aromatics_opt_out_and_archive(self):
        self.stock("鲈鱼 生菜")
        with self.service.transaction(write=True) as c:
            c.execute("UPDATE ingredient SET name='生姜' WHERE name='姜'")
            c.execute("INSERT INTO archived_ingredient(ingredient_id) SELECT id FROM ingredient WHERE name='大蒜'")
        dishes = self.dishes()
        self.assertFalse(dishes[41].missing or dishes[41].unavailable)
        self.assertEqual(dishes[71].unavailable, {"大蒜"})
        self.prefs(True, pantry=["生抽", "盐", "姜"])
        dishes = self.dishes()
        self.assertEqual([i["name"] for i in shopping_list([dishes[41]])], ["大葱"])
        self.stock("大葱")
        self.assertFalse(self.dishes()[41].missing or self.dishes()[41].unavailable)
        migrate(self.path)
        self.assertCountEqual(self.service.get_preferences()["pantry"], ["盐", "生抽", "姜"])

    def test_aromatics_upgrade_and_rollback(self):
        # Recreate the pre-0010 settings and force a failed migration record write.
        with self.service.transaction(write=True) as c:
            c.execute("DELETE FROM schema_migration WHERE name='0010_family_aromatics.sql'")
            c.execute("""UPDATE family_settings SET version=8, shopping=1, pantry='["盐","醋"]'""")
            c.execute("UPDATE family_recipe SET tier='偶尔做' WHERE number=1")
            c.execute("""CREATE TRIGGER fail_record BEFORE INSERT ON schema_migration
                         BEGIN SELECT RAISE(ABORT, 'record failed'); END""")
        old = self.service.get_preferences()
        with self.assertRaisesRegex(sqlite3.IntegrityError, "record failed"):
            migrate(self.path)
        self.assertEqual(self.service.get_preferences(), old)
        with self.service.transaction(write=True) as c:
            c.execute("DROP TRIGGER fail_record")
        migrate(self.path)
        self.assertEqual(self.service.get_preferences(), old | dict(version=9, pantry=["盐", "醋", "大葱", "姜", "大蒜"]))
        with self.assertRaisesRegex(InventoryError, "PREFERENCE_CONFLICT"):
            self.service.write_preferences("preferences", uuid4(),
                                           dict(version=8, pantry=["盐"], shopping=False, tiers={}))
        migrate(self.path, skip_if_current=True)
        self.assertEqual(self.service.get_preferences()["version"], 9)

    def test_seed(self):
        self.prefs(tiers={"1": "偶尔做"})
        seed(self.path)
        migrate(self.path, skip_if_current=True)
        dishes = self.service.get_preferences()["recipes"]
        self.assertEqual(len({d["name"] for d in dishes}), 76)
        self.assertEqual(dishes[0]["tier"], "偶尔做")
        self.assertEqual(sum(d["tier"] == "想试" for d in dishes), 8)
        self.assertFalse(any(d["number"] > 90 for d in dishes))

    def test_offline_shared_salt_optional_and_low(self):
        self.only(1, 51, 71)
        self.stock("青椒 番茄 生菜 大蒜")
        self.prefs(pantry=["盐", "生抽", "淀粉", "大蒜"])
        now = datetime(2026, 12, 24, 6, tzinfo=SHANGHAI)
        menu = generate_if_due(self.service, now)
        self.assertEqual([d["name"] for d in menu["dishes"]], ["青椒肉丝", "番茄炒蛋", "蒜蓉生菜"])
        self.assertNotIn("姜", str(menu["dishes"][0]))
        self.assertEqual(menu["supplemental_ingredients"], [])
        self.assertEqual(generate_if_due(self.service, now), menu)
        self.prefs(pantry=["盐", "淀粉"])
        self.assertIn("生抽", self.dishes()[1].unavailable)
        self.assertEqual(self.service.get_today(), menu)
        self.prefs(pantry=["生抽", "盐", "淀粉"])
        self.assertFalse(self.dishes()[1].unavailable)
        self.only(1, 71, 75)
        self.stock("空心菜")
        self.stock("大蒜", "low")
        with self.assertRaisesRegex(InventoryError, "NO_ALTERNATIVE"):
            self.write()
        self.assertEqual(self.service.get_today()["dishes"], menu["dishes"])

    def test_main_overlap_and_three_gaps(self):
        self.only(1, 2, 71)
        self.stock("青椒 洋葱 生菜 大蒜")
        self.assertEqual(self.write()["status"], "insufficient")
        self.only(1, 51, 71)
        self.stock("青椒 番茄 生菜", "empty")
        self.prefs(True)
        self.assertEqual(self.write()["status"], "insufficient")

    def test_two_gaps_and_confirmation(self):
        self.only(1, 51, 71)
        self.stock("青椒 大蒜 牛肉 羊肉")
        with self.service.transaction(write=True) as c:
            c.execute("INSERT INTO archived_ingredient(ingredient_id) SELECT id FROM ingredient WHERE name='生菜'")
        self.assertEqual(self.write()["status"], "insufficient")
        before = self.service.get_inventory()
        self.prefs(True)
        menu = self.write()
        items = menu["supplemental_ingredients"]
        self.assertEqual({d["name"] for d in items}, {"番茄", "生菜"})
        self.assertEqual(before, self.service.get_inventory())
        self.assertEqual(MenuService(self.path, self.clock).get_today(), menu)
        payload = dict(revision=menu["revision"], stock_version=menu["stock_version"], cooked_slots=[2],
                       remaining=[dict(ingredient_id=d["ingredient_id"],
                                       outcome="enough" if d["name"] == "生菜" else "unchanged") for d in items])
        key = uuid4()
        confirm = lambda: self.service.write_menu("confirm-cooked", self.day, key, payload)
        self.assertEqual(confirm(), confirm())
        with self.service.transaction() as c:
            self.assertFalse(c.execute("SELECT * FROM archived_ingredient").fetchall())
            self.assertEqual(c.execute("SELECT count(*) FROM inventory_event").fetchone()[0], 1)
            self.assertFalse(c.execute("SELECT * FROM inventory WHERE ingredient_id=6").fetchall())
        self.day = "2026-12-25"
        self.assertEqual(self.dishes()[51].points, -2)
        self.assertEqual(self.dishes()[1].points, 3)
        self.day = "2026-12-31"
        self.assertEqual(self.dishes()[51].points, -2)
        self.day = "2027-01-01"
        self.assertEqual(self.dishes()[51].points, 4)
        self.day = "2027-01-24"
        self.assertEqual(self.dishes()[51].points, 3)

    def test_scoring_and_quantity(self):
        self.prefs(pantry=["盐", "生抽", "淀粉"])
        dishes = self.dishes()
        self.assertEqual(dishes[6].points, 0)
        combo = [dishes[i] for i in (1, 52, 84)]
        for d in combo:
            d.method, d.flavor = "炒", "咸鲜"
        old = score(combo, {})
        combo[2].method, combo[2].flavor, combo[2].leafy = "蒸", "清鲜", True
        self.assertEqual(score(combo, {}) - old, 15)
        self.assertEqual(score(combo, {1, 2}) - old, 7)
        merged = shopping_list([dishes[71], dishes[75]])
        self.assertEqual(next(i["amount_hint"] for i in merged if i["name"] == "大蒜"), "7瓣")

    def test_trial_feedback(self):
        self.stock("青椒 番茄 生菜 大蒜 五花肉 蒸肉米粉")
        self.only(1, 51, 71, 16)
        for i, choice in enumerate(["跳过", "不喜欢", "常做", "偶尔做", None]):
            self.day = f"2026-12-{24+i}"
            with self.service.transaction(write=True) as c:
                c.execute("UPDATE family_recipe SET tier='想试' WHERE number=16")
            self.service.set_dish_blocked("粉蒸肉", False)
            normal = self.write()
            self.assertFalse(any(d["trial"] for d in normal["dishes"]))
            m = self.write("trial")
            trial, = [d for d in m["dishes"] if d["trial"]]
            self.assertEqual(trial["name"], "粉蒸肉")
            dish = trial if choice else next(d for d in m["dishes"] if not d["trial"])
            remaining = [dict(ingredient_id=x["ingredient_id"], outcome="unchanged")
                         for x in dish["ingredients"] if x["stock_policy"] == "tracked"]
            saved = self.write("confirm-cooked", cooked_slots=[dish["slot"]], remaining=remaining)
            self.assertEqual(saved["menu"], self.service.get_today())
            data = dict(day=self.day, recipe_id=trial["recipe_id"], choice=choice or "常做")
            if not choice:
                self.assertNotIn("pending_trial", saved["menu"])
                with self.assertRaisesRegex(InventoryError, "INVALID_INPUT"):
                    self.service.write_preferences("feedback", uuid4(), data)
                continue
            self.assertEqual(saved["menu"]["pending_trial"], trial["recipe_id"])
            for _ in range(2):
                self.service.write_preferences("feedback", uuid4(), data)
            self.assertNotIn("pending_trial", self.service.get_today())
            self.assertEqual(self.dishes()[16].trial, choice in ("跳过", "不喜欢"))
            self.assertEqual(bool(self.service.get_dish_blocklist()["names"]), choice == "不喜欢")

    def test_api_preference_race_and_replay(self):
        with TestClient(create_app(self.path, self.clock)) as client:
            url = self.base + "/preferences"
            p = client.get(url).json()
            payload = dict(version=p["version"], shopping=True, pantry=["盐"], tiers={"1": "偶尔做"})
            def post(key):
                return client.post(url, json=payload, headers={"Idempotency-Key": str(key)})
            keys = [uuid4(), uuid4()]
            with ThreadPoolExecutor(2) as pool:
                results = list(pool.map(post, keys))
            self.assertEqual(sorted(r.status_code for r in results), [200, 409])
            for key, r in zip(keys, results):
                if r.status_code == 200:
                    self.assertEqual(post(key).json(), r.json())
                    self.assertEqual(client.get(url).json(), r.json())
                    self.assertTrue(r.json()["shopping"])
            self.assertEqual(client.get(url).json()["version"], p["version"] + 1)

    def test_single_replace_and_block(self):
        self.stock("青椒 番茄 生菜 大蒜 油麦菜")
        self.only(1, 51, 71, 72)
        old = self.write()
        new = self.write("replace", scope="one", slot=3)
        self.assertEqual(old["dishes"][:2], new["dishes"][:2])
        self.assertNotEqual(old["dishes"][2], new["dishes"][2])
        self.service.set_dish_blocked("青椒肉丝", True)
        with self.assertRaisesRegex(InventoryError, "BLOCKED_RETAINED_DISH"):
            self.write("replace", scope="one", slot=3)
        self.assertEqual(new, self.service.get_today())

    def test_consecutive_replacements_preserve_slot_order(self):
        self.only(1, 2, 51, 71, 72)
        self.stock("青椒 洋葱 番茄 大蒜 生菜 油麦菜")
        self.write()
        first = self.write("replace", scope="one", slot=2)
        self.assertEqual([d["name"] for d in first["dishes"]], ["青椒肉丝", "清炒油麦菜", "蒜蓉生菜"])
        second = self.write("replace", scope="one", slot=1)
        self.assertEqual(second["dishes"][0]["name"], "洋葱炒肉片")
        self.assertEqual(second["dishes"][1:], first["dishes"][1:])

    def test_trial_from_insufficient_and_failure_preserves_menu(self):
        self.only(16, 51, 71)
        self.stock("五花肉 蒸肉米粉 番茄 大蒜 生菜")
        self.assertEqual(self.write()["status"], "insufficient")
        menu = self.write("trial")
        self.assertEqual(menu["dishes"][0]["name"], "粉蒸肉")
        with self.assertRaisesRegex(InventoryError, "NO_ALTERNATIVE"):
            self.write("trial")
        self.assertEqual(menu, self.service.get_today())

    def test_shared_half_scallion(self):
        self.only(36, 41, 72)
        self.stock("鸡腿 鲈鱼 油麦菜")
        self.prefs(True, pantry=["盐", "生抽", "料酒", "糖", "老抽", "淀粉", "醋", "胡椒粉"])
        self.write()
        menu = self.write("trial")
        self.assertEqual({i["name"]: i["amount_hint"] for i in menu["supplemental_ingredients"]},
                         {"大葱": "1根", "姜": "7片"})

    def test_regenerate_with_saved_preferences_and_replay(self):
        self.only(1, 51, 71)
        self.stock("青椒 番茄 大蒜")
        for _ in range(2):
            missing = self.write()
            self.assertEqual(missing["status"], "insufficient")
            self.assertEqual(missing["diagnostics"]["missing"], ["生菜"])
        self.prefs(True)
        key = uuid4()
        result = self.service.write_menu("generate", self.day, key, {})
        self.assertEqual(result["status"], "ready")
        self.assertEqual(result["revision"], missing["revision"] + 1)
        self.assertEqual(result, self.service.write_menu("generate", self.day, key, {}))
        self.assertEqual([i["name"] for i in result["supplemental_ingredients"]], ["生菜"])
        with self.assertRaisesRegex(InventoryError, "NO_ALTERNATIVE"):
            self.write("replace", scope="all")
        self.assertEqual(result, self.service.get_today())

    def test_upgrade_rollback(self):
        original = self.path.parent
        old = original / "old.db"
        with patch("ai_menu.family_catalog.install", side_effect=ValueError("bad data")):
            with self.assertRaisesRegex(ValueError, "bad data"):
                migrate(old)
        with closing(sqlite3.connect(old)) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM schema_migration").fetchone()[0], 8)
            self.assertFalse(c.execute("SELECT 1 FROM sqlite_master WHERE name='family_settings'").fetchone())
            self.assertEqual(c.execute("SELECT stock_policy FROM ingredient WHERE code='garlic'").fetchone()[0], "pantry")
        migrate(old)
        backup, = original.glob("old.db.*.bak")
        with closing(sqlite3.connect(backup)) as c:
            self.assertEqual(c.execute("SELECT count(*) FROM schema_migration").fetchone()[0], 8)
