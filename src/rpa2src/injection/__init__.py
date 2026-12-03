"""Injection mode: the running game hands over its own scripts and files (DESIGN §5.10)."""

from rpa2src.injection.run import (
    INJECTOR,
    InjectOptions,
    InjectResult,
    inject,
    launch_command,
    plan_request,
    remove_injector,
    render_injector,
)

__all__ = [
    "INJECTOR", "InjectOptions", "InjectResult", "inject", "launch_command", "plan_request",
    "remove_injector", "render_injector",
]
