"""What the host installs on the app for a route to read at each call."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from fastapi import Request


def installed_on_app[Installed](
    request: Request, state_name: str, kind: type[Installed], install_function: str
) -> Installed:
    """The `kind` installed under `state_name` on the app that serves `request`. Raises `RuntimeError` naming
    `install_function` for an app without it."""
    installed = getattr(request.app.state, state_name, None)
    if not isinstance(installed, kind):
        raise RuntimeError(f"the app has no {state_name}: call {install_function} when composing it")
    return installed
