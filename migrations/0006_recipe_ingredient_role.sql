ALTER TABLE recipe_ingredient ADD COLUMN role TEXT CHECK (role IN ('main', 'supporting'));

UPDATE recipe_ingredient
SET role = 'supporting'
WHERE ingredient_id IN (SELECT id FROM ingredient WHERE code = 'garlic')
  AND recipe_id IN (
      SELECT id FROM recipe WHERE code IN (
          'garlic-pork', 'garlic-lettuce', 'garlic-potato', 'garlic-tomato', 'potato-chicken', 'garlic-lamb'
      )
  );
