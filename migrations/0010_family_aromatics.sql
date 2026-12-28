UPDATE family_settings
SET pantry = json_insert(pantry, '$[#]', '大葱', '$[#]', '姜', '$[#]', '大蒜'),
    version = version + 1
WHERE id = 1;
