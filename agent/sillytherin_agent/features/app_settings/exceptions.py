"""What can go wrong when a setting is saved."""

from sillytherin_agent.features.app_settings.constants import WRITE_FAILED_MESSAGE


class SettingsWriteFailed(Exception):
    """The setting could not be written (a read-only or broken database); `message` is safe to show."""

    def __init__(self) -> None:
        super().__init__(WRITE_FAILED_MESSAGE)
        self.message = WRITE_FAILED_MESSAGE
