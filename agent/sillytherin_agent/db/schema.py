"""Every feature's tables on one metadata, so Alembic and the schema-versus-migrations test see them all.

Importing a feature's models registers its tables; this module holds no tables of its own.
"""

from sillytherin_agent.db.base import metadata
from sillytherin_agent.features.app_settings import models as app_setting_models  # noqa: F401
from sillytherin_agent.features.chat_history import models as chat_history_models  # noqa: F401
from sillytherin_agent.features.datasets import models as dataset_models  # noqa: F401
from sillytherin_agent.features.projects import models as project_models  # noqa: F401
from sillytherin_agent.features.provider_keys import models as provider_key_models  # noqa: F401

__all__ = ["metadata"]
