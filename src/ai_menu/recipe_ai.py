"""Configurable recipe candidate generation through a chat-completions endpoint."""

from dataclasses import dataclass
import json
import logging
import os
import unicodedata
from pathlib import Path
from .paths import DEFAULT_AI_CONFIG

import yaml
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


MODEL_RESPONSE_LOG_LIMIT = 8 * 1024


def log_model_response(operation, content):
    """Log a bounded model response without logging the request or API key."""
    text = content if isinstance(content, str) else repr(content)
    if len(text) > MODEL_RESPONSE_LOG_LIMIT:
        text = text[:MODEL_RESPONSE_LOG_LIMIT] + "...[truncated]"
    logging.getLogger("uvicorn.error").info(
        "AI model response: operation=%s content=%s", operation, text
    )


class RecipeAIError(RuntimeError):
    def __init__(self, message, *, reason="invalid_response", upstream_status=None):
        super().__init__(message)
        self.reason = reason
        self.upstream_status = upstream_status


@dataclass(frozen=True)
class ChatRecipeGenerator:
    endpoint: str
    model: str
    api_key: str | None = None

    @classmethod
    def from_environment(cls, config_path=None, *, section="ai", prefix="MENU_AI"):
        path = Path(config_path) if config_path is not None else DEFAULT_AI_CONFIG
        config = {}
        if path.exists():
            try:
                with path.open("r", encoding="utf-8") as source:
                    document = yaml.safe_load(source)
            except yaml.YAMLError:
                raise ValueError("Invalid YAML in ai-config.yaml") from None
            if document is None:
                document = {}
            if not isinstance(document, dict):
                raise ValueError("ai-config.yaml must contain a mapping")
            config = document.get(section, {})
        if not isinstance(config, dict):
            raise ValueError(f"ai-config.yaml must contain a {section} mapping")
        values = {}
        for field in ("url", "model", "api_key"):
            variable = f"{prefix}_KEY" if field == "api_key" else f"{prefix}_{field.upper()}"
            value = os.environ.get(variable, config.get(field, ""))
            if not isinstance(value, str):
                raise ValueError(f"AI configuration field {field} must be a string")
            values[field] = value.strip()
        endpoint, model = values["url"], values["model"]
        if not endpoint and not model:
            return None
        if urlsplit(endpoint).scheme not in ("https", "http") or not urlsplit(endpoint).hostname or not model:
            raise ValueError(f"Set {section} url and model in ai-config.yaml or {prefix}_URL and {prefix}_MODEL")
        return cls(endpoint, model, values["api_key"] or None)

    def generate(self, ingredients, excluded_names):
        instructions = (
            "你负责给三人家庭设计家常菜。仅用输入清单中的食材代码，"
            "可假设有水和普通食用油。只返回 JSON 对象，格式为 "
            '{"recipes":[{"name":"菜名","kind":"dish","minutes":15,"instructions":["步骤"],'
            '"ingredients":[{"code":"清单中的代码","amount_hint":"三人份用量","role":"main 或 supporting"}]}]}。'
            "提供最多八道不同的菜，覆盖含肉菜、纯素菜和蛋菜，排除汤、主食和已有菜名。候选应能组成至少一道纯素、最多两道荤菜的三菜菜单。"
            "不要使用用完或未录入食材。少量食材只可少量配菜，"
            "后端第一版会保守排除用到少量食材的菜，优先用充足和常备食材。"
            "候选应能组成三道用料完全不重复的菜。同一套中任一食材代码最多出现在一道菜，"
            "包括主材、辅料和盐或大蒜等调味料。每道菜实际使用的这些食材均须列在 ingredients 中。"
            "若无法满足，给出可行候选，不要通过漏写用料制造合规组合。"
            "role 为 main（主体或共同主材）或 supporting（调味、辅料、点缀）。"
            "标记为 seasoning_only 的大蒜、生姜、大葱、盐等食材只能作调味或辅料，"
            "不要生成以其中任何食材为主材或共同主材的菜。"
            "标记为 egg_needs_other_main 的鸡蛋可作共同主材，但每道蛋菜必须另有至少一种非鸡蛋、"
            "非葱姜蒜和盐的 main 食材，例如番茄炒蛋的番茄。辅料不能充当主材。"
        )
        return self.complete(
            instructions, {"ingredients": ingredients, "exclude": excluded_names},
            timeout=None, operation="generate",
        )

    def suggest_supplements(self, current, options):
        instructions = (
            "你负责为三人家庭菜单建议补充食材。只从候选清单中选择至少一种、最多两种不同的、"
            "当前未备齐的受限食材；不要选择当前食材、常备食材或清单外食材。"
            "只要候选清单非空就必须至少选择一种。只返回 JSON 对象，格式为 "
            '{"ingredients":[{"code":"候选清单中的代码","amount_hint":"三人份用量"}]}。'
            "如果不需要补充则返回空数组。"
        )
        return self.complete(
            instructions, {"current": current, "options": options},
            timeout=None, operation="supplement",
        )

    def classify_ingredients(self, names):
        return self.complete(
            '按食材名称分类。返回 JSON 对象，键必须逐字对应输入食材，值为 meat、'
            'other_animal、egg、plant 或 unknown。肉类、内脏、肉汤和动物油为 meat，'
            '鱼虾等水产和其他动物性食材为 other_animal，蛋类为 egg，植物和菌菇为 plant。'
            '成分混合时包含肉类就归 meat，否则依次判断其他动物性食材、蛋和植物。'
            '无法可靠判断时用 unknown。不要新增或遗漏食材。',
            {"names": names}, operation="ingredient_classification",
        )

    def parse_inventory(self, text, known_names):
        return self.complete(
            '提取用户原文明确提到的库存食材。只返回 JSON 对象 '
            '{"items":[{"name":"食材名","state":"enough","note":null,"prioritize":false}],'
            '"unresolved":["无法判断的原文片段"]}。'
            '参考已知名称和别名，允许新食材。非库存内容放入 unresolved。'
            '状态只允许 enough、low、empty。不少、大量、未写数量的明确补货为 enough，'
            '一些、一点、明确只剩少量为 low，没有或用完为 empty。'
            '备注保留明确数量和单位，优先使用必须由用户明示。'
            'empty 的备注必须是 null，prioritize 必须是 false。保留重复项，勿猜测或添加食材。',
            {"text": text, "known_names": known_names}, operation="inventory",
        )

    def complete(self, instructions, data, *, timeout=35, json_mode=False, operation="unknown"):
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": instructions},
                {"role": "user", "content": json.dumps(data, ensure_ascii=False)},
            ],
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        request = Request(self.endpoint, json.dumps(payload).encode(), headers, method="POST")
        try:
            with urlopen(request, timeout=timeout) as response:
                data = json.loads(response.read(512_001))
            content = data["choices"][0]["message"]["content"]
            log_model_response(operation, content)
            content = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", content, flags=re.I)
            return json.loads(content)
        except HTTPError as error:
            reason = "upstream_http"
            if error.code == 429:
                try:
                    body = json.loads(error.read(8192))
                    details = body.get("error") if isinstance(body, dict) else None
                    if isinstance(details, dict) and (
                        details.get("code") in ("credit_balance_exhausted", "insufficient_quota")
                        or details.get("type") == "insufficient_quota"
                    ):
                        reason = "insufficient_quota"
                except (OSError, ValueError, TypeError):
                    pass
            raise RecipeAIError("Model HTTP error", reason=reason,
                                upstream_status=error.code) from error
        except TimeoutError as error:
            raise RecipeAIError("Model request timed out", reason="timeout") from error
        except URLError as error:
            reason = "timeout" if isinstance(error.reason, TimeoutError) else "connection_failed"
            raise RecipeAIError("Model connection failed", reason=reason) from error
        except OSError as error:
            raise RecipeAIError("Model connection failed", reason="connection_failed") from error
        except (ValueError, KeyError, IndexError, TypeError) as error:
            raise RecipeAIError("Model response could not be decoded") from error


def recipe_name_key(name):
    return unicodedata.normalize("NFKC", name).strip().casefold()


SEASONING_NAMES = frozenset({
    "盐", "食盐", "海盐", "粗盐", "细盐", "精盐", "岩盐", "加碘盐", "无碘盐",
    "大蒜", "蒜", "蒜头", "蒜瓣", "蒜末", "蒜泥", "蒜蓉", "蒜片",
    "生姜", "姜", "鲜姜", "老姜", "姜片", "姜丝", "姜末",
    "大葱", "葱白", "葱段", "大葱段", "大葱丝",
})


def has_valid_main_ingredients(roles, seasoning_codes, egg_codes):
    has_restricted_ingredient = False
    has_eligible_main = False
    for code, role in roles:
        if code in seasoning_codes:
            if role != "supporting":
                return False
            has_restricted_ingredient = True
        elif code in egg_codes:
            has_restricted_ingredient = True
        elif role == "main":
            has_eligible_main = True
    return not has_restricted_ingredient or has_eligible_main


def validate_candidates(data, available_codes, excluded_names, *, seasoning_codes=(), egg_codes=()):
    if not isinstance(data, dict) or not isinstance(data.get("recipes"), list):
        raise RecipeAIError("Missing recipe list")
    names = {recipe_name_key(name) for name in excluded_names}
    valid = []
    for row in data["recipes"][:12]:
        if not isinstance(row, dict):
            continue
        name, minutes = row.get("name"), row.get("minutes")
        steps, ingredients = row.get("instructions"), row.get("ingredients")
        if (row.get("kind") != "dish" or not isinstance(name, str) or not name.strip() or len(name.strip()) > 100
                or recipe_name_key(name) in names or re.search(r"汤$|粥$|面条$|炒饭$|盖饭$|饺子$|馒头$", name.strip())
                or type(minutes) is not int or not 1 <= minutes <= 180
                or not isinstance(steps, list) or not 1 <= len(steps) <= 12
                or any(not isinstance(step, str) or not step.strip() or len(step) > 400 for step in steps)
                or not isinstance(ingredients, list) or not 1 <= len(ingredients) <= 20):
            continue
        uses = {}
        for item in ingredients:
            if not isinstance(item, dict):
                break
            code, amount = item.get("code"), item.get("amount_hint")
            if (not isinstance(code, str) or code not in available_codes or code in uses
                    or not isinstance(amount, str) or not amount.strip() or len(amount) > 80):
                break
            role = item.get("role")
            uses[code] = (amount.strip(), role if role in ("main", "supporting") else None)
        else:
            roles = ((code, role) for code, (_, role) in uses.items())
            if not has_valid_main_ingredients(roles, seasoning_codes, egg_codes):
                continue
            names.add(recipe_name_key(name))
            valid.append((name.strip(), minutes, [step.strip() for step in steps], uses))
    if data["recipes"] and not valid:
        raise RecipeAIError("No generated recipe passed validation", reason="invalid_candidates")
    return valid


def validate_supplements(data, options, current_codes, *, limit=2):
    """Return valid, unique supplement rows from a model response."""
    if not isinstance(data, dict) or not isinstance(data.get("ingredients"), list):
        raise RecipeAIError("Missing supplement list", reason="invalid_supplements")
    allowed = {row["code"]: row for row in options
               if isinstance(row, dict) and row.get("stock_policy") == "tracked"}
    current = set(current_codes)
    result = []
    seen = set()
    for item in data["ingredients"]:
        if not isinstance(item, dict):
            continue
        code, amount = item.get("code"), item.get("amount_hint")
        if (code not in allowed or code in current or code in seen
                or not isinstance(amount, str) or not amount.strip() or len(amount) > 80):
            continue
        row = allowed[code]
        result.append({"ingredient_id": row["id"], "code": code, "name": row["name"],
                       "amount_hint": amount.strip()})
        seen.add(code)
        if len(result) == limit:
            break
    return result
