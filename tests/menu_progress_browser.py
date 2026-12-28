"""Run with PYTHONPATH=src .venv/bin/python tests/menu_progress_browser.py.

The regular /menu/ is untouched. Open /menu/check once per fresh fixture.
"""
import tempfile
from pathlib import Path

import uvicorn
from fastapi.responses import HTMLResponse

from ai_menu.api import create_app
from ai_menu.menu_service import MenuService
from ai_menu.paths import STATIC_ROOT
from ai_menu.migrate import migrate


def fixture(db):
    migrate(db)
    with MenuService(db).transaction(write=True) as conn:
        conn.execute("""INSERT INTO inventory(ingredient_id,state)
            SELECT id,'enough' FROM ingredient WHERE name IN ('青椒','番茄','大蒜')""")
        conn.execute("""UPDATE recipe SET active=0 WHERE id NOT IN
            (SELECT recipe_id FROM family_recipe WHERE number IN (1,51,71,72))""")
    app = create_app(db)

    @app.get("/menu/check")
    def check():
        page = (STATIC_ROOT / "index.html").read_text()
        script = Path(__file__).with_suffix(".js").read_text()
        return HTMLResponse(page.replace("</head>", f"<script>{script}</script></head>"))

    @app.post("/report")
    def report(result: dict):
        print(result, flush=True)
        return result

    return app


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        uvicorn.run(fixture(Path(folder) / "test.db"), host="127.0.0.1", port=18767, log_level="warning")
