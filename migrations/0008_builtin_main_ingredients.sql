UPDATE recipe_ingredient
SET role = 'main'
WHERE role IS NULL
  AND EXISTS (
      SELECT 1
      FROM recipe r, ingredient i
      WHERE r.id = recipe_ingredient.recipe_id
        AND i.id = recipe_ingredient.ingredient_id
        AND (r.code, i.code) IN (
            ('garlic-pork', 'pork'), ('steamed-egg', 'egg'),
            ('tomato-egg', 'tomato'), ('tomato-egg', 'egg'),
            ('garlic-lettuce', 'lettuce'), ('garlic-potato', 'potato'),
            ('garlic-tomato', 'tomato'), ('potato-chicken', 'potato'),
            ('potato-chicken', 'chicken'), ('tomato-beef', 'tomato'),
            ('tomato-beef', 'beef'), ('garlic-lamb', 'lamb')
        )
  );
