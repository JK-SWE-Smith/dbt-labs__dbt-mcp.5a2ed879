import json
import os
import subprocess
from typing import Any

from mcp.server.fastmcp import FastMCP
from pydantic import Field

from dbt_mcp.config.config import DbtCodegenConfig
from dbt_mcp.dbt_cli.binary_type import get_color_disable_flag
from dbt_mcp.prompts.prompts import get_prompt
from dbt_mcp.tools.annotations import create_tool_annotations
from dbt_mcp.tools.definitions import ToolDefinition
from dbt_mcp.tools.register import register_tools
from dbt_mcp.tools.tool_names import ToolName
from dbt_mcp.tools.toolsets import Toolset


def create_dbt_codegen_tool_definitions(config: DbtCodegenConfig) -> list[
    ToolDefinition]:
    """Create tool definitions for dbt-codegen commands."""
    tool_definitions: list[ToolDefinition] = []
    
    # Define dbt-codegen subcommands
    codegen_commands = [
        "generate_source",
        "generate_model",
        "generate_schema",
        "generate_exposure",
        "generate_metric",
        "generate_documentation",
        "generate_seed",
        "generate_analysis",
    ]
    
    for command in codegen_commands:
        tool_definitions.append(
            ToolDefinition(
                name=f"dbt_codegen_{command}",
                description=f"Run dbt-codegen {command} command",
                annotations=create_tool_annotations(
                    tool_name=f"dbt_codegen_{command}",
                    config=config,
                ),
                prompt=get_prompt(
                    prompt_name=f"dbt_codegen_{command}",
                    config=config,
                ) if hasattr(get_prompt, '__call__') else None,
            )
        )
    
    return tool_definitions


def register_dbt_codegen_tools(
    dbt_mcp: FastMCP,
    config: DbtCodegenConfig,
    *,
    disabled_tools: set[ToolName],
    enabled_tools: set[ToolName] | None,
    enabled_toolsets: set[Toolset],
    disabled_toolsets: set[Toolset],
) -> None:
    register_tools(
        dbt_mcp,
        tool_definitions=create_dbt_codegen_tool_definitions(config),
        disabled_tools=disabled_tools,
        enabled_tools=enabled_tools,
        enabled_toolsets=enabled_toolsets,
        disabled_toolsets=disabled_toolsets,
    )
