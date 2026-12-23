"""Security regression tests for owner bootstrap permissions.

The bot must never grant owner privileges from a reusable /start payload or
an environment invite code. Owners are configured out-of-band or appointed
by an already authenticated owner through /add_owner.
"""
from pathlib import Path
import ast


ROOT = Path(__file__).resolve().parents[1]
BOT_SOURCE = ROOT / "sevastopolaibot.py"


def test_owner_bootstrap_does_not_use_reusable_environment_invite():
    source = BOT_SOURCE.read_text(encoding="utf-8")
    tree = ast.parse(source)

    assert "OWNER_INVITE" not in source
    assert "_try_owner_invite" not in source
    assert "_invite_open" not in source

    start_handler = next(
        node for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == "cmd_start"
    )
    start_source = ast.get_source_segment(source, start_handler) or ""
    assert "owner" not in start_source.lower()
    assert "OWNER_INVITE" not in start_source


def test_owner_assignment_remains_owner_only():
    source = BOT_SOURCE.read_text(encoding="utf-8")
    tree = ast.parse(source)
    handler = next(
        node for node in ast.walk(tree)
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "cmd_add_owner"
    )
    handler_source = ast.get_source_segment(source, handler) or ""
    assert "is_owner(message.from_user.id)" in handler_source
