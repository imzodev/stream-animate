"""Voice control: wake word + commands, dictation editing, AI fallback."""

from .catalog import COMMANDS, WAKE_WORD_PRESETS, CatalogCommand
from .config import ActionError, VoiceCommandsConfig, validate_action
from .service import VoiceCommandService

__all__ = [
    "ActionError",
    "COMMANDS",
    "CatalogCommand",
    "WAKE_WORD_PRESETS",
    "VoiceCommandsConfig",
    "VoiceCommandService",
    "validate_action",
    "build_service",
]


def build_service(
    config, *, engine_getter, llm_config=None, on_feedback=None, assistant_getter=None
):
    """Wire the real Windows backends into a :class:`VoiceCommandService`."""

    from .actions import ActionRunner
    from .ai_agent import AIAgent

    windows = None
    tabs = None
    try:
        from .windows import Win32Windows

        windows = Win32Windows()
    except Exception:  # noqa: BLE001 - non-Windows: window actions fail cleanly
        pass

    def tabs_factory():
        from .tabs import UiaTabs

        return UiaTabs()

    def typer():
        engine = engine_getter()
        return getattr(engine, "typer", None)

    def require_typer():
        t = typer()
        if t is None:
            raise RuntimeError("STT typer is not available")
        return t

    class _LazyTyper:
        def type_text(self, text, *, append_space=False):
            return require_typer().type_text(text, append_space=append_space)

        def type_spoken(self, text, *, append_space=True):
            return require_typer().type_spoken(text, append_space=append_space)

    apps = None
    if windows is not None:  # Windows: read the Start-menu app list now
        from .apps import StartApps

        apps = StartApps()
        apps.preload()

    runner = ActionRunner(
        windows=windows,
        tabs_factory=tabs_factory,
        typer=_LazyTyper(),
        engine_getter=engine_getter,
        assistant_getter=assistant_getter,
        apps_factory=(lambda: apps) if apps is not None else None,
    )

    agent = None
    if config.ai_fallback and llm_config is not None and llm_config.api_key():
        from ..llm.client import FactCheckerClient

        def complete(system: str, user: str, images=None) -> str:
            with FactCheckerClient(llm_config) as client:
                return client.complete(system, user, max_tokens=4000, images=images)

        try:
            tabs = tabs_factory()
        except Exception:  # noqa: BLE001 - tab context is optional
            tabs = None
        agent = AIAgent(
            complete,
            windows=windows,
            tabs=tabs,
            elements=runner.label_targets if windows is not None else None,
            allow_clicks=config.ai_clicks,
            max_rounds=config.max_agent_steps,
            # Opt-in: screenshots go to the LLM provider.
            screenshot=runner.screenshot if config.ai_vision else None,
        )

    from .history import CommandLog, default_path

    return VoiceCommandService(
        config,
        runner=runner,
        engine_getter=engine_getter,
        agent=agent,
        on_feedback=on_feedback,
        background=True,
        history=CommandLog(default_path()),
    )
