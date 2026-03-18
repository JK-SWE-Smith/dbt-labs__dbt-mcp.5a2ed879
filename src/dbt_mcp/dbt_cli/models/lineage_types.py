from __future__ import annotations
from typing import cast

from pydantic import BaseModel, Field

from dbt_mcp.dbt_cli.models.manifest import Manifest
from dbt_mcp.tools.parameters import LineageResourceType

# These resource types are not supported in the CLI
UNALLOWED_RESOURCE_TYPES = {
    LineageResourceType.SEMANTIC_MODEL,
    LineageResourceType.SAVED_QUERY,
}


def _resource_types_to_prefix(resource: LineageResourceType) -> tuple[str, ...]:
    """Convert LineageResourceType to tuple of unique_id prefixes."""
    if resource in UNALLOWED_RESOURCE_TYPES:
        raise ValueError(
            f"Resource types '{', '.join(UNALLOWED_RESOURCE_TYPES)}' are not supported for lineage in dbt CLI."
        )
    if resource == LineageResourceType.TEST:
        return ("test.", "unit_test.")

    return (f"{resource.lower()}.",)


def _get_include_prefixes(
    types: list[LineageResourceType] | None,
) -> tuple[str, ...] | None:
    """Convert types list to tuple of prefixes to include. None means include all."""
    if types is None:
        return None
    prefixes: list[str] = []
    for t in types:
        prefixes.extend(_resource_types_to_prefix(t))
    return tuple(prefixes)


def _should_include(node_id: str, include_prefixes: tuple[str, ...] | None) -> bool:
    """Check if a node should be included based on its prefix."""
    if include_prefixes is None:
        return True
    return node_id.startswith(include_prefixes)


class Descendant(BaseModel):
    model_id: str
    children: list[Descendant] = Field(default_factory=list)


class Ancestor(BaseModel):
    model_id: str
    parents: list[Ancestor] = Field(default_factory=list)


class ModelLineage(BaseModel):
    model_id: str
    parents: list[Ancestor] = Field(default_factory=list)
    children: list[Descendant] = Field(default_factory=list)

    @classmethod
    def from_manifest(
        cls,
        manifest: Manifest,
        unique_id: str,
        types: list[LineageResourceType] | None = None,
        depth: int = 5,
    ) -> ModelLineage:
        """
        Build a ModelLineage instance from a dbt manifest mapping.

        - manifest: Manifest object containing at least 'parent_map' and/or 'child_map'
        - unique_id: the fully-qualified unique ID to start from
        - types: list of resource types to include. If None, includes all types.
        - depth: how many levels to traverse (0 = infinite, 1 = immediate neighbors only, higher = deeper)

        The returned ModelLineage contains lists of Ancestor and/or Descendant
        objects.
        """
        if depth < 0:
            raise ValueError("Depth must be 0 (infinite) or a positive integer.")
        parent_map = manifest.parent_map
        child_map = manifest.child_map
        include_prefixes = _get_include_prefixes(types)

        parents: list[Ancestor] = []
        children: list[Descendant] = []

        def _build_node(node_id: str, map_data: dict[str, list[str]], key: str,
            path: set[str], current_depth: int) ->(Ancestor | Descendant | None):
            """TODO: Implement this function"""
            # Cycle detection: if node already in path, return None
            if node_id in path:
                return None
    
            # Add current node to path
            path.add(node_id)
    
            # Create the appropriate node type based on key
            if key == "parents":
                node = Ancestor(model_id=node_id, parents=[])
            else:
                node = Descendant(model_id=node_id, children=[])
    
            # Get the next level of nodes from map_data
            next_nodes = map_data.get(node_id, [])
    
            # Recursively build children/parents if depth allows
            # depth == 0 means infinite, so we always recurse
            # Otherwise, we recurse if current_depth is less than depth
            # Note: The calling code already checks depth > 1, so we continue if depth allows
            for next_node_id in next_nodes:
                if next_node_id not in path:
                    # Recurse with incremented depth
                    child_node = _build_node(next_node_id, map_data, key, path.copy(), current_depth + 1)
                    if child_node:
                        if key == "parents":
                            node.parents.append(cast(Ancestor, child_node))
                        else:
                            node.children.append(cast(Descendant, child_node))
    
            return node

        for item_id in parent_map.get(unique_id, []):
            if not _should_include(item_id, include_prefixes):
                continue

            if depth == 0 or depth > 1:
                p_node = _build_node(item_id, parent_map, "parents", {unique_id}, 1)
                if p_node:
                    parents.append(cast(Ancestor, p_node))
            else:
                parents.append(Ancestor(model_id=item_id))

        for item_id in child_map.get(unique_id, []):
            if not _should_include(item_id, include_prefixes):
                continue

            if depth == 0 or depth > 1:
                c_node = _build_node(item_id, child_map, "children", {unique_id}, 1)
                if c_node:
                    children.append(cast(Descendant, c_node))
            else:
                children.append(Descendant(model_id=item_id))

        return cls(
            model_id=unique_id,
            parents=parents,
            children=children,
        )
