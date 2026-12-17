from contextlib import closing
from datetime import date
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from ai_menu.api import create_app
from ai_menu.inventory_service import StockPatch
from ai_menu.menu_service import MenuService
from ai_menu.recipe_ai import ChatRecipeGenerator, RecipeAIError, validate_candidates, validate_supplements
from ai_menu.seed_recipes import seed


def candidate(name, code):
    return dict(name=name, kind="dish", minutes=10, instructions=["切好，烹调至熟。"],
                ingredients=[dict(code=code, amount_hint="三人份")])


class FakeGenerator:
    def __init__(self):
        self.calls = []
        self.fail = False

    def generate(self, ingredients, excluded):
        self.calls.append((ingredients, excluded))
        if self.fail:
            raise RecipeAIError("provider error")
        suffix = "二" if excluded else "一"
        egg_main = "potato" if any(item["code"] == "potato" for item in ingredients) else "beef"
        egg_name = "土豆炒蛋" if egg_main == "potato" else "牛肉炒蛋"
        return {"recipes": [
            candidate("葱香肉片" + suffix, "pork"),
            dict(candidate(egg_name + suffix, "egg"), ingredients=[
                {"code": "egg", "amount_hint": "3个", "role": "main"},
                {"code": egg_main, "amount_hint": "三人份", "role": "main"},
            ]),
            candidate("清炒番茄" + suffix, "tomato"),
            candidate("羊肉小炒" + suffix, "lamb"),
            dict(candidate("鸡蛋汤", "egg"), kind="soup"),
        ]}

    def suggest_supplements(self, current, options):
        self.supplement_calls = getattr(self, "supplement_calls", 0) + 1
        return {"ingredients": [{"code": "beef", "amount_hint": "250克"}]}


class RecipeAITest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        database = Path(directory.name) / "db.sqlite3"
        with closing(sqlite3.connect(database)) as conn:
            schema = Path(__file__).resolve().parents[1] / "outputs" / "001_init.sql"
            conn.executescript(schema.read_text())
            conn.executescript((schema.parents[1] / "migrations" / "0002_archive_ingredient.sql").read_text())
            conn.executescript((schema.parents[1] / "migrations" / "0003_menu_supplements.sql").read_text())
            conn.executescript((schema.parents[1] / "migrations" / "0005_dish_blocklist.sql").read_text())
            conn.executescript((schema.parents[1] / "migrations" / "0006_recipe_ingredient_role.sql").read_text())
            conn.executescript((schema.parents[1] / "migrations" / "0007_salt_as_supporting.sql").read_text())
            conn.executescript((schema.parents[1] / "migrations" / "0008_builtin_main_ingredients.sql").read_text())
            ids = dict(conn.execute("SELECT code,id FROM ingredient"))
        seed(database)
        self.generator = FakeGenerator()
        clock = lambda: date(2026, 11, 16)
        self.store = MenuService(database, clock)
        self.store.confirm(0, [StockPatch(ids[code], "enough") for code in ("tomato", "potato")], uuid4())
        self.client = self.enterContext(TestClient(create_app(database, clock, recipe_generator=self.generator)))

    def post(self, action, body, key=None):
        return self.client.post(f"/menu/api/v1/menus/today/{action}", json=body, headers={
            "Idempotency-Key": key or str(uuid4()), "X-Menu-Date": "2026-11-16",
        })

    def test_generate_and_replace_without_fixed_recipes(self):
        key = str(uuid4())
        first = self.post("generate", {}, key)
        self.assertEqual(first.status_code, 200, first.text)
        menu = first.json()
        self.assertEqual(menu["status"], "ready")
        ids = [use["ingredient_id"] for dish in menu["dishes"] for use in dish["ingredients"]]
        self.assertEqual(len(ids), len(set(ids)))
        self.assertTrue(all(dish["name"].endswith("一") for dish in menu["dishes"]))
        self.assertEqual(menu["supplemental_ingredients"][0]["code"], "beef")
        ingredients = self.generator.calls[0][0]
        self.assertNotIn("lamb", [item["code"] for item in ingredients])
        self.assertEqual(self.post("generate", {}, key).json(), menu)
        self.assertEqual(len(self.generator.calls), 1)
        replaced = self.post("replace", {
            "scope": "one", "slot": 1, "stock_version": 1, "revision": menu["revision"],
        })
        self.assertEqual(replaced.status_code, 202, replaced.text)
        job = self.client.get(f"/menu/api/v1/menus/today/replace/{replaced.json()['job_id']}").json()
        self.assertEqual(job["status"], "succeeded")
        self.assertTrue(job["menu"]["dishes"][0]["name"].endswith("二"))
        self.assertEqual(job["menu"]["dishes"][1:], menu["dishes"][1:])
        self.assertEqual(self.store.get_inventory()["stock_version"], 1)

    def test_overlapping_retained_dishes_reject_single_swap(self):
        menu = self.post("generate", {}).json()
        retained = menu["dishes"][1:]
        # The displayed alias differs, but the saved ingredient ID is identical.
        ingredient = {**retained[0]["ingredients"][0], "name": "别名"}
        with self.store.transaction(write=True) as conn:
            conn.execute("""
                UPDATE daily_menu_item
                SET snapshot=json_insert(snapshot, '$.ingredients[#]', json(?))
                WHERE menu_date=? AND slot=?
            """, (json.dumps(ingredient), menu["menu_date"], retained[1]["slot"]))
        existing = self.store.get_today()
        queued = self.post("replace", {
            "scope": "one", "slot": 1, "stock_version": 1, "revision": menu["revision"],
        })
        self.assertEqual(queued.status_code, 202, queued.text)
        job = self.client.get(f"/menu/api/v1/menus/today/replace/{queued.json()['job_id']}").json()
        self.assertEqual(job["error"]["code"], "OVERLAPPING_RETAINED_INGREDIENTS")
        self.assertEqual(self.store.get_today(), existing)
        self.assertEqual(len(self.generator.calls), 1)

    def test_shared_seasonings_prevent_stock_suggestions_for_builtin_menu(self):
        stock = self.store.get_inventory()
        lettuce_id = next(item["ingredient"]["id"] for item in stock["items"]
                          if item["ingredient"]["code"] == "lettuce")
        self.store.confirm(stock["stock_version"], [StockPatch(lettuce_id, "enough")], uuid4())
        menu = self.store.write_menu("generate", "2026-11-16", uuid4(), {})
        self.assertEqual(menu["status"], "insufficient")
        self.assertEqual(menu["diagnostics"], {
            "reason": "overlapping_ingredients", "unavailable_ingredient_ids": [],
        })

    def test_egg_requires_another_main_in_candidate_and_local_catalog(self):
        def dish(name, *uses):
            return dict(candidate(name, uses[0][0]), ingredients=[
                {"code": code, "amount_hint": "三人份", "role": role} for code, role in uses
            ])

        with self.store.transaction(write=True) as conn:
            conn.execute("INSERT INTO ingredient (code,name,stock_policy,food_group) "
                         "VALUES ('custom_egg','自定义食材','tracked','egg')")
            egg_id = conn.execute("SELECT id FROM ingredient WHERE code='custom_egg'").fetchone()[0]
            conn.execute("INSERT INTO ingredient_alias (alias,ingredient_id) VALUES ('土鸡蛋',?)", (egg_id,))
            seasoning_codes, egg_codes = self.store._restricted_ingredient_codes(conn)
            excluded = self.store._recipes_without_valid_main(conn)
            recipes = dict(conn.execute("SELECT code,id FROM recipe"))
            self.assertIn(recipes["steamed-egg"], excluded)
            self.assertNotIn(recipes["tomato-egg"], excluded)
        self.assertEqual(egg_codes, {"egg", "custom_egg"})
        result = validate_candidates({"recipes": [
            dish("蒸水蛋", ("egg", "main")),
            dish("蒜蓉炒蛋", ("egg", "main"), ("garlic", "supporting"), ("salt", "supporting")),
            dish("鸡蛋配青菜", ("custom_egg", "main"), ("lettuce", "supporting")),
            dish("鸡蛋番茄配菜", ("egg", "main"), ("tomato", None)),
            dish("番茄炒蛋", ("egg", "main"), ("tomato", "main"), ("salt", "supporting")),
            dish("盐焗鸡翅", ("chicken", "main"), ("salt", "supporting"), ("garlic", "supporting")),
        ]}, {"egg", "custom_egg", "garlic", "salt", "lettuce", "tomato", "chicken"}, [],
            seasoning_codes=seasoning_codes, egg_codes=egg_codes)
        self.assertEqual([row[0] for row in result], ["番茄炒蛋", "盐焗鸡翅"])

    def test_seasonings_are_allowed_only_as_supporting_ingredients(self):
        def dish(name, code, role):
            result = candidate(name, "tomato")
            result["ingredients"][0]["role"] = "main"
            result["ingredients"].append({"code": code, "amount_hint": "两片", "role": role})
            return result

        restricted = {"garlic", "ginger", "scallion", "salt"}
        recipes = [dish(name, code, "main") for name, code in (
            ("炒蒜瓣", "garlic"), ("姜片小炒", "ginger"), ("大葱小炒", "scallion"), ("粗盐作主材", "salt"),
        )]
        recipes.extend([
            dish("姜丝番茄", "ginger", "supporting"),
            dish("盐焗番茄", "salt", "supporting"),
            dish("未标用途的盐", "salt", None),
            dict(candidate("纯盐", "salt"), ingredients=[
                {"code": "salt", "amount_hint": "200克", "role": "main"},
            ]),
            dish("蒜末番茄", "garlic", None),
            dish("番茄大葱", "scallion", "invalid"),
            dish("番茄蒜薹", "scapes", "main"),
            dict(candidate("调味蒜片", "garlic"), ingredients=[
                {"code": "garlic", "amount_hint": "200克", "role": "supporting"},
            ]),
        ])
        valid = validate_candidates({"recipes": recipes}, restricted | {"tomato", "scapes"}, [],
                                    seasoning_codes=restricted)
        self.assertEqual([row[0] for row in valid], ["姜丝番茄", "盐焗番茄", "番茄蒜薹"])

    def test_seasoning_role_is_sent_persisted_and_checked_for_retained_dishes(self):
        generate = self.generator.generate

        def generate_with_garlic(ingredients, excluded):
            marked = {item["code"] for item in ingredients if item.get("seasoning_only")}
            self.assertTrue({"garlic", "salt"} <= marked)
            self.assertTrue(next(item for item in ingredients if item["code"] == "egg")["egg_needs_other_main"])
            result = generate(ingredients, excluded)
            tomato = next(row for row in result["recipes"] if row["name"] == "清炒番茄一")
            tomato["ingredients"][0]["role"] = "main"
            tomato["ingredients"].append({"code": "garlic", "amount_hint": "2瓣", "role": "supporting"})
            return result

        with patch.object(self.generator, "generate", side_effect=generate_with_garlic):
            response = self.post("generate", {})
        self.assertEqual(response.status_code, 200, response.text)
        menu = response.json()
        dish = next(dish for dish in menu["dishes"] if dish["name"] == "清炒番茄一")
        with self.store.transaction(write=True) as conn:
            self.assertEqual(conn.execute(
                "SELECT role FROM recipe_ingredient WHERE recipe_id=? AND role='supporting'",
                (dish["recipe_id"],),
            ).fetchone()[0], "supporting")
            conn.execute("UPDATE recipe_ingredient SET role=NULL WHERE recipe_id=?", (dish["recipe_id"],))
        queued = self.post("replace", {
            "scope": "one", "slot": 1, "stock_version": 1, "revision": menu["revision"],
        })
        self.assertEqual(queued.status_code, 202, queued.text)
        job = self.client.get(f"/menu/api/v1/menus/today/replace/{queued.json()['job_id']}").json()
        self.assertEqual(job["error"]["code"], "SEASONING_RETAINED_DISH")
        self.assertEqual(self.store.get_today(), menu)

    def test_blocklist_is_sent_to_model_and_checked_after_model_returns(self):
        endpoint = "/menu/api/v1/dish-blocklist"
        self.assertEqual(self.client.post(endpoint, json={"name": " 菜Ａ ", "blocked": True}).json(),
                         {"names": ["菜Ａ"]})
        self.assertEqual(self.client.post(endpoint, json={"name": "菜a", "blocked": True}).json(),
                         {"names": ["菜Ａ"]})
        generate = self.generator.generate

        def generate_with_race(ingredients, excluded):
            self.assertEqual(excluded, ["菜Ａ"])
            result = generate(ingredients, excluded)
            self.store.set_dish_blocked("葱香肉片二", True)
            result["recipes"].extend([
                candidate("菜a", "pork"),
                candidate("另一道肉片", "pork"),
            ])
            return result

        with patch.object(self.generator, "generate", side_effect=generate_with_race):
            response = self.post("generate", {})
        self.assertEqual(response.status_code, 200, response.text)
        menu = response.json()
        self.assertEqual(menu["status"], "ready")
        self.assertEqual({dish["name"] for dish in menu["dishes"]},
                         {"另一道肉片", "清炒番茄二", "土豆炒蛋二"})
        with self.store.transaction() as conn:
            self.assertEqual(conn.execute(
                "SELECT count(*) FROM recipe WHERE name IN ('菜a', '葱香肉片二')"
            ).fetchone()[0], 0)

        retained = menu["dishes"][1]
        self.client.post(endpoint, json={"name": retained["name"], "blocked": True})
        queued = self.post("replace", {
            "scope": "one", "slot": 1, "stock_version": 1, "revision": menu["revision"],
        })
        self.assertEqual(queued.status_code, 202, queued.text)
        job = self.client.get(f"/menu/api/v1/menus/today/replace/{queued.json()['job_id']}").json()
        self.assertEqual(job["error"]["code"], "BLOCKED_RETAINED_DISH")
        self.assertEqual(self.store.get_today(), menu)
        self.assertEqual(len(self.generator.calls), 1)

        remaining = self.client.post(endpoint, json={"name": "菜a", "blocked": False}).json()
        self.assertNotIn("菜Ａ", remaining["names"])
        self.assertEqual(self.client.get(endpoint).json(), remaining)

    def test_archived_registered_ingredient_is_supplement_candidate(self):
        with sqlite3.connect(self.store.database) as conn:
            beef_id = conn.execute("SELECT id FROM ingredient WHERE code='beef'").fetchone()[0]
            conn.execute("INSERT INTO archived_ingredient(ingredient_id) VALUES (?)", (beef_id,))

        response = self.post("generate", {})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.generator.supplement_calls, 1)
        self.assertEqual(response.json()["supplemental_ingredients"][0]["code"], "beef")

    def test_archived_stock_states_do_not_exceed_supplement_threshold(self):
        with sqlite3.connect(self.store.database) as conn:
            rows = conn.execute(
                "SELECT id FROM ingredient WHERE code IN ('beef', 'lamb', 'chicken', 'potato')"
            ).fetchall()
            for (ingredient_id,) in rows:
                conn.execute(
                    "UPDATE inventory SET state='low',note='少量',prioritize=0 WHERE ingredient_id=?",
                    (ingredient_id,),
                )
                conn.execute(
                    "INSERT INTO archived_ingredient(ingredient_id) VALUES (?)", (ingredient_id,)
                )

        response = self.post("generate", {})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.generator.supplement_calls, 1)
        self.assertEqual(response.json()["supplemental_ingredients"][0]["code"], "beef")

    def test_provider_error_keeps_menu_and_inventory(self):
        menu = self.post("generate", {}).json()
        self.generator.fail = True
        response = self.post("replace", {"scope": "all", "stock_version": 1,
                                         "revision": menu["revision"]})
        self.assertEqual(response.status_code, 202)
        job = self.client.get(f"/menu/api/v1/menus/today/replace/{response.json()['job_id']}").json()
        self.assertEqual(job["status"], "failed")
        self.assertEqual(job["error"]["code"], "RECIPE_AI_UNAVAILABLE")
        self.assertEqual(self.store.get_today(), menu)
        self.assertEqual(self.store.get_inventory()["stock_version"], 1)


class RecipeAITransportTest(unittest.TestCase):
    def test_chat_response(self):
        result = {"recipes": [candidate("番茄小炒", "tomato")]}
        response = {"choices": [{"message": {"content": json.dumps(result)}}]}
        generator = ChatRecipeGenerator("https://example.invalid/chat/completions", "test-model", "test-key")
        with patch("ai_menu.recipe_ai.urlopen", return_value=BytesIO(json.dumps(response).encode())) as transport:
            self.assertEqual(generator.generate([{"code": "tomato"}], []), result)
        request = transport.call_args.args[0]
        self.assertEqual(json.loads(request.data)["model"], "test-model")
        self.assertEqual(request.get_header("Authorization"), "Bearer test-key")

    def test_logs_bounded_model_response_without_request_details(self):
        raw = json.dumps({"ingredients": [], "diagnostic": "x" * 9000})
        response = {"choices": [{"message": {"content": raw}}]}
        generator = ChatRecipeGenerator("https://example.invalid/chat/completions", "test-model", "secret-key")
        with patch("ai_menu.recipe_ai.urlopen", return_value=BytesIO(json.dumps(response).encode())):
            with self.assertLogs("uvicorn.error", level="INFO") as logs:
                generator.suggest_supplements([], [])
        message = "\n".join(logs.output)
        self.assertIn("AI model response: operation=supplement", message)
        self.assertIn("...[truncated]", message)
        self.assertNotIn("secret-key", message)

class RecipeAIConfigTest(unittest.TestCase):
    def test_config_file_and_environment_override(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "ai-config.yaml"
            path.write_text('ai:\n  url: "https://example.invalid/chat/completions"\n  model: "file-model"\n  api_key: "file-key"\n')
            with patch.dict("os.environ", {}, clear=True):
                generator = ChatRecipeGenerator.from_environment(path)
                self.assertEqual(generator.model, "file-model")
                self.assertEqual(generator.api_key, "file-key")
                with patch.dict("os.environ", {"MENU_AI_MODEL": "override"}):
                    self.assertEqual(ChatRecipeGenerator.from_environment(path).model, "override")

    def test_missing_empty_and_malformed_config(self):
        with TemporaryDirectory() as directory, patch.dict("os.environ", {}, clear=True):
            path = Path(directory) / "ai-config.yaml"
            self.assertIsNone(ChatRecipeGenerator.from_environment(path))
            path.write_text('ai:\n  url: ""\n  model: ""\n')
            self.assertIsNone(ChatRecipeGenerator.from_environment(path))
            path.write_text('ai: [\nsecret')
            with self.assertRaises(ValueError) as error:
                ChatRecipeGenerator.from_environment(path)
            self.assertNotIn("secret", str(error.exception))


class SupplementValidationTest(unittest.TestCase):
    def test_filters_existing_unknown_duplicate_and_limits_to_two(self):
        options = [
            {"id": 1, "code": "beef", "name": "牛肉", "stock_policy": "tracked"},
            {"id": 2, "code": "lamb", "name": "羊肉", "stock_policy": "tracked"},
            {"id": 3, "code": "salt", "name": "盐", "stock_policy": "pantry"},
        ]
        result = validate_supplements({"ingredients": [
            {"code": "tomato", "amount_hint": "1个"},
            {"code": "beef", "amount_hint": "250克"},
            {"code": "beef", "amount_hint": "500克"},
            {"code": "lamb", "amount_hint": "250克"},
            {"code": "salt", "amount_hint": "少许"},
        ]}, options, ["tomato"])
        self.assertEqual([item["code"] for item in result], ["beef", "lamb"])
