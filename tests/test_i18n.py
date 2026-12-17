import os
import re

from ram_guard import i18n

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_russian_translation_is_used():
    try:
        i18n.setup("ru")
        assert i18n._("Memory") == "Память"
        assert i18n._("{value:.1f} GB").format(value=2) == "2.0 ГБ"
    finally:
        i18n.setup("en")
    assert i18n._("Memory") == "Memory"


def test_translations_keep_placeholders():
    text = open(os.path.join(ROOT, "po", "ru.po"), encoding="utf-8").read()
    pairs = re.findall(r'^msgid (".*")\nmsgstr (".*")$', text, flags=re.M)
    assert len(pairs) > 50
    for msgid, msgstr in pairs:
        assert sorted(re.findall(r"\{[^}]*\}", msgid)) == sorted(re.findall(r"\{[^}]*\}", msgstr)), msgid
