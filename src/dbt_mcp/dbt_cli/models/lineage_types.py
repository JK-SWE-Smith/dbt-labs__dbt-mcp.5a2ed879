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
    @classmethod
    def from_manifest(cls, manifest: Manifest, unique_id: str, types: list[LineageResourceType] | None = None, depth: int = 5) -> ModelLineage:
        """
        Build a ModelLineage instance from a dbt manifest mapping.

        - manifest: Manifest object containing at least 'parent_map' and/or 'child_map'
        - unique_id: the fully-qualified unique ID to start from
        - types: list of resource types to include. If None, includes all types.
        - depth: how many levels to traverse (0 = infinite, 1 = immediate neighbors only, higher = deeper)

        The returned ModelLineage contains lists of Ancestor and/or Descendant
        objects.
        """
        # Get include prefixes for filtering
        include_prefixes = _get_include_prefixes(types)
    
        # Get parent and child maps from manifest
        parent_map = manifest.parent_map
        child_map = manifest.child_map
    
        def get_parents(node_id: str, current_depth: int) -> list[Ancestor]:
            """Recursively get ancestors up to the specified depth."""
            if depth != 0 and current_depth >= depth:
                return []
        
            parents = parent_map.get(node_id, [])
            ancestors = []
            for parent_id in parents:
                if not _should_include(parent_id, include_prefixes):
                    continue
            
                # Recursively get grandparents if depth allows
                next_depth = current_depth + 1
                grandparents = get_parents(parent_id, next_depth)
            
                ancestors.append(Ancestor(
                    model_id=parent_id,
                    parents=grandparents
                ))
        
            return ancestors
    
        def get_children(node_id: str, current_depth: int) -> list[Descendant]:
            """Recursively get descendants up to the specified depth."""
            if depth != 0 and current_depth >= depth:
                return []
        
            children = child_map.get(node_id, [])
            descendants = []
            for child_id in children:
                if not _should_include(child_id, include_prefixes):
                    continue
            
                # Recursively get grandchildren if depth allows
                next_depth = current_depth + 1
                grandchildren = get_children(child_id, next_depth)
            
                descendants.append(Descendant(
                    model_id=child_id,
                    children=grandchildren
                ))
        
            return descendants
    
        # Build the lineage starting from the given unique_id
        parents = get_parents(unique_id, 1) if parent_map else []
        children = get_children(unique_id, 1) if child_map else []
    
        return cls(
            model_id=unique_id,
            parents=parents,
            children=children
        )
