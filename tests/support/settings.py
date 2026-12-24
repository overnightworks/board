"""The names of the settings a settings class requires."""

from typing import TYPE_CHECKING

from board.config.settings import AWS_PREFIX, ENVIRONMENT_PREFIX, setting_name

if TYPE_CHECKING:
    from pydantic_settings import BaseSettings

# The bucket's settings, which only a refusal line names, so production keeps no constant for them.
BUCKET_SETTING = setting_name("s3_bucket")
ENDPOINT_SETTING = setting_name("endpoint_url_s3", AWS_PREFIX)
REGION_SETTING = setting_name("default_region", AWS_PREFIX)
# The list of who shares places with agents, which only a refusal line names too.
SHARING_LIST_SETTING = setting_name("sharing_list_url")


def required_setting_names(settings_class: type[BaseSettings], prefix: str = ENVIRONMENT_PREFIX) -> list[str]:
    """The names of the settings `settings_class` requires, in field order."""
    return [setting_name(field, prefix) for field, info in settings_class.model_fields.items() if info.is_required()]
