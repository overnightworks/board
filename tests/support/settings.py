"""The names of the settings a settings class requires."""

from typing import TYPE_CHECKING

from board.config.settings import ENVIRONMENT_PREFIX, setting_name

if TYPE_CHECKING:
    from pydantic_settings import BaseSettings


def required_setting_names(settings_class: type[BaseSettings], prefix: str = ENVIRONMENT_PREFIX) -> list[str]:
    """The names of the settings `settings_class` requires, in field order."""
    return [setting_name(field, prefix) for field, info in settings_class.model_fields.items() if info.is_required()]
