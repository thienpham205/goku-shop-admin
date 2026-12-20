import ast
import json
import re
import unittest
from pathlib import Path

BACKEND = Path(__file__).resolve().parent.parent
PAGES = sorted((BACKEND / "goku_admin/api").glob("*.py")) + [
    BACKEND / "goku_admin" / name for name in ("bot_config.py", "deposit_check.py", "tenants.py")]
VIETNAMESE = re.compile("[À-ỹ]")
# Parts of a sentence put together in code (the whole sentence has its English), the SQL of the order list, and an old note's format.
PARTS = ("cộng {} vào", "trừ {} khỏi", "Đã {0} ví chợ của bạn.", "Lý do: {0}", "khi kèm ảnh.", "Nội dung dài quá {0} ký tự", "SELECT ", "(Tên|")


def texts(path):
    """Vietnamese texts of a module, an f-string's values as {0}, {1}…; docstrings left out."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    skip = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
    for node in ast.walk(tree):
        if isinstance(node, ast.JoinedStr):
            skip.update(map(id, node.values))
    for node in ast.walk(tree):
        if id(node) in skip:
            continue
        if isinstance(node, ast.JoinedStr):
            places = iter(range(len(node.values)))
            text = "".join(part.value if isinstance(part, ast.Constant) else "{%d}" % next(places) for part in node.values)
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            text = node.value
        else:
            continue
        if VIETNAMESE.search(text):
            yield text.strip()


class EnglishTests(unittest.TestCase):
    def test_every_text_the_web_shows_has_english(self):
        english = json.loads((BACKEND.parent / "frontend/src/i18n/en.json").read_text(encoding="utf-8"))
        missing = [f"{path.name}: {text}" for path in PAGES for text in texts(path) if text not in english and not text.startswith(PARTS)]
        self.assertEqual(missing, [])


if __name__ == "__main__":
    unittest.main()
