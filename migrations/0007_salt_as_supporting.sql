UPDATE recipe_ingredient
SET role = 'supporting'
WHERE role IS NULL
  AND amount_hint = '少许'
  AND ingredient_id IN (SELECT id FROM ingredient WHERE code = 'salt')
  AND recipe_id IN (
      SELECT id FROM recipe WHERE code IN (
          'garlic-pork', 'steamed-egg', 'tomato-egg', 'garlic-lettuce', 'garlic-potato',
          'garlic-tomato', 'potato-chicken', 'tomato-beef', 'garlic-lamb'
      )
  );
