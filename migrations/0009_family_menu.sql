CREATE TABLE family_settings (
    id INTEGER PRIMARY KEY CHECK(id=1),
    version INTEGER NOT NULL DEFAULT 0,
    shopping INTEGER NOT NULL DEFAULT 0 CHECK(shopping IN (0,1)),
    pantry TEXT NOT NULL CHECK(json_type(pantry)='array')
) STRICT;
INSERT INTO family_settings(id,pantry) VALUES(1,'["盐","生抽","老抽","醋","糖","料酒","淀粉","胡椒粉"]');

CREATE TABLE family_recipe (
    number INTEGER PRIMARY KEY,
    recipe_id INTEGER NOT NULL UNIQUE REFERENCES recipe(id),
    tier TEXT NOT NULL CHECK(tier IN ('常做','偶尔做','想试')),
    method TEXT NOT NULL,
    flavor TEXT NOT NULL,
    leafy INTEGER NOT NULL CHECK(leafy IN (0,1))
) STRICT;
ALTER TABLE recipe_ingredient ADD COLUMN optional INTEGER NOT NULL DEFAULT 0 CHECK(optional IN (0,1));
CREATE TABLE family_feedback (
    menu_date TEXT PRIMARY KEY REFERENCES cooking_event(menu_date),
    recipe_id INTEGER NOT NULL REFERENCES family_recipe(recipe_id),
    choice TEXT NOT NULL CHECK(choice IN ('常做','偶尔做','不喜欢','跳过'))
) STRICT;
UPDATE ingredient SET stock_policy='tracked' WHERE code='garlic' AND stock_policy='pantry';
