"""Explicit presentation roles; control identity and behavior remain unchanged."""
from __future__ import annotations


def declare_button_role(button, role: str = "secondary"):
    """Declare a semantic role without consulting a caption or replacing a widget."""
    if role not in {"primary", "secondary", "tertiary", "danger", "protected"}:
        raise ValueError(f"Unknown button presentation role: {role!r}")
    button.setProperty("legacyRole", role)
    return button
