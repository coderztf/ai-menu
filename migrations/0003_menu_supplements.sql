CREATE TABLE daily_menu_supplement (
  menu_date TEXT NOT NULL,
  ingredient_id INTEGER NOT NULL,
  code TEXT NOT NULL CHECK (length(code) <= 64),
  name TEXT NOT NULL CHECK (length(name) <= 80),
  amount_hint TEXT NOT NULL CHECK (length(amount_hint) <= 80),
  position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 2),
  PRIMARY KEY (menu_date, ingredient_id),
  UNIQUE (menu_date, position),
  FOREIGN KEY (menu_date) REFERENCES daily_menu(menu_date),
  FOREIGN KEY (ingredient_id) REFERENCES ingredient(id)
) STRICT;
