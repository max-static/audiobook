"""The UI's two languages stay in step: same keys, every key the JS uses exists, every error
code the pipeline can send has a wording."""

import ast
import json
import re
from pathlib import Path

SRC = Path(__file__).resolve().parent.parent / "src" / "audiobook"
STATIC = SRC / "web" / "static"
PLURAL = {"zero", "one", "two", "few", "many", "other"}


def keys(d, prefix=""):
    out = set()
    for k, v in d.items():
        if isinstance(v, dict) and not set(v) <= PLURAL:
            out |= keys(v, f"{prefix}{k}.")
        else:
            out.add(prefix + k)
    return out


def load(lang):
    return keys(json.loads((STATIC / "i18n" / f"{lang}.json").read_text("utf-8")))


def test_same_keys_in_both_languages():
    ru, en = load("ru"), load("en")
    assert ru - en == set() and en - ru == set()


def test_every_literal_key_in_the_js_exists():
    used = set()
    for js in (STATIC / "js").glob("*.js"):
        used |= set(re.findall(r'\bt\("([a-z_]+\.[a-z_.]+)"', js.read_text("utf-8")))
    assert used and used - load("ru") == set()


def test_every_error_code_has_a_wording():
    codes = set()
    for py in SRC.rglob("*.py"):
        for node in ast.walk(ast.parse(py.read_text("utf-8"))):
            if (isinstance(node, ast.Call) and getattr(node.func, "id", "").endswith("Error")
                    and len(node.args) >= 2 and isinstance(node.args[1], ast.Constant)
                    and isinstance(node.args[1].value, str)):
                codes.add(node.args[1].value)
    assert {"project_not_found", "no_retake"} <= codes
    assert {f"err.{c}" for c in codes} - load("ru") == set()
