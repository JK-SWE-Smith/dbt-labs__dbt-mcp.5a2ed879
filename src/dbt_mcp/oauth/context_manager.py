import logging
from pathlib import Path

import yaml

from dbt_mcp.oauth.dbt_platform import DbtPlatformContext

logger = logging.getLogger(__name__)


class DbtPlatformContextManager:
    """
    Manages dbt platform context files and context creation.
    """

    def read_context(self) -> DbtPlatformContext | None:
        """Read the current context from file with proper locking."""
        if not self.config_location.exists():
            return None
        try:
            content = self.config_location.read_text()
            if not content.strip():
                return None
            parsed_content = yaml.safe_load(content)
            if parsed_content is None or not isinstance(parsed_content, dict):
                logger.warning("dbt Platform Context YAML file is invalid")
                return None
            return DbtPlatformContext(**parsed_content)
        except yaml.YAMLError as e:
            logger.error(f"Failed to parse YAML from {self.config_location}: {e}")
        except Exception as e:
            logger.error(f"Failed to read context from {self.config_location}: {e}")
        return None

    def _ensure_config_location_exists(self) -> None:
        """Ensure the config file location and its parent directories exist."""
        self.config_location.parent.mkdir(parents=True, exist_ok=True)
        if not self.config_location.exists():
            self.config_location.touch()
