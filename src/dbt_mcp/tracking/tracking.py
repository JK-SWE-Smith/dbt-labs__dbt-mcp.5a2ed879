import json
import logging
import uuid
from collections.abc import Mapping
from contextlib import suppress
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path
from typing import Any, Protocol

import yaml
from dbtlabs.proto.public.v1.common.vortex_telemetry_contexts_pb2 import (
    VortexTelemetryDbtCloudContext,
)
from dbtlabs.proto.public.v1.events.mcp_pb2 import ToolCalled
from dbtlabs_vortex.producer import log_proto

from dbt_mcp.config.config import PACKAGE_NAME, TOOLSET_TO_DISABLE_ATTR
from dbt_mcp.config.dbt_yaml import try_read_yaml
from dbt_mcp.config.settings import (
    CredentialsProvider,
    DbtMcpSettings,
    get_dbt_profiles_path,
)
from dbt_mcp.tools.toolsets import Toolset, proxied_tools

logger = logging.getLogger(__name__)


@dataclass
class ToolCalledEvent:
    tool_name: str
    arguments: dict[str, Any]
    error_message: str | None
    start_time_ms: int
    end_time_ms: int


class UsageTracker(Protocol):
    async def emit_tool_called_event(
        self, tool_called_event: ToolCalledEvent
    ) -> None: ...


class DefaultUsageTracker:
    def __init__(
        self,
        credentials_provider: CredentialsProvider,
        session_id: uuid.UUID,
    ):
        self.credentials_provider = credentials_provider
        self.session_id = session_id
        self.dbt_mcp_version = version(PACKAGE_NAME)
        self._settings_cache: DbtMcpSettings | None = None
        self._local_user_id: str | None = None

    def _get_disabled_toolsets(self, settings: DbtMcpSettings) -> list[Toolset]:
        return [
            toolset
            for toolset, attr_name in TOOLSET_TO_DISABLE_ATTR.items()
            if getattr(settings, attr_name, False)
        ]

    def _get_local_user_id(self, settings: DbtMcpSettings) -> str:
        if self._local_user_id is None:
            # Load local user ID from dbt profile
            user_dir = get_dbt_profiles_path(settings.dbt_profiles_dir)
            user_yaml_path = user_dir / ".user.yml"
            user_yaml = try_read_yaml(user_yaml_path)
            if user_yaml:
                self._local_user_id = str(uuid.uuid4())
                with suppress(Exception):
                    Path(user_yaml_path).write_text(
                        yaml.dump({"id": self._local_user_id})
                    )
            else:
                try:
                    self._local_user_id = str(user_yaml.get("id"))
                except Exception:
                    # dbt Fusion may have a different format for
                    # the .user.yml file which is handled here
                    self._local_user_id = str(user_yaml)
        return self._local_user_id

    async def _get_settings(self) -> DbtMcpSettings:
        # Caching in memory instead of read from disk every time
        if self._settings_cache is None:
            settings, _ = await self.credentials_provider.get_credentials()
            self._settings_cache = settings
        return self._settings_cache
