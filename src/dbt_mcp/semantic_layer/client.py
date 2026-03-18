import asyncio
import base64
import json
from collections.abc import Callable
from contextlib import AbstractContextManager
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import Any, Protocol

import pyarrow as pa
from dbtsl.api.shared.query_params import (
    GroupByParam,
    OrderByGroupBy,
    OrderByMetric,
    OrderBySpec,
)
from dbtsl.client.sync import SyncSemanticLayerClient
from dbtsl.error import QueryFailedError, RetryTimeoutError
from dbtsl.models.query import QueryStatus

from dbt_mcp.config.config_providers import ConfigProvider, SemanticLayerConfig
from dbt_mcp.errors import InvalidParameterError
from dbt_mcp.errors.semantic_layer import SemanticLayerQueryTimeoutError
from dbt_mcp.semantic_layer.gql.gql import GRAPHQL_QUERIES
from dbt_mcp.semantic_layer.gql.gql_request import submit_request
from dbt_mcp.semantic_layer.types import (
    DimensionToolResponse,
    EntityToolResponse,
    GetMetricsCompiledSqlError,
    GetMetricsCompiledSqlResult,
    GetMetricsCompiledSqlSuccess,
    MetricToolResponse,
    OrderByParam,
    QueryMetricsError,
    QueryMetricsResult,
    QueryMetricsSuccess,
    SavedQueryToolResponse,
)


def DEFAULT_RESULT_FORMATTER(table: pa.Table) -> str:
    """Convert PyArrow Table to JSON string with ISO date formatting.

    This replaces the pandas-based implementation with native PyArrow and Python json.
    Output format: array of objects (records), 2-space indentation, ISO date strings.
    """
    # Convert PyArrow table to list of dictionaries
    records = table.to_pylist()

    # Custom JSON encoder to handle date/datetime, time, Decimal, timedelta, and bytes objects
    class ExtendedJSONEncoder(json.JSONEncoder):
        def default(self, obj):
            if isinstance(obj, datetime | date):
                return obj.isoformat()
            if isinstance(obj, time):
                return obj.isoformat()
            if isinstance(obj, Decimal):
                return float(obj)
            if isinstance(obj, timedelta):
                return obj.total_seconds()
            if isinstance(obj, bytes):
                return base64.b64encode(obj).decode("utf-8")
            return super().default(obj)

    # Return JSON with records format and proper indentation
    return json.dumps(records, indent=2, cls=ExtendedJSONEncoder)


class SemanticLayerClientProtocol(Protocol):
    def session(self) -> AbstractContextManager[Any]: ...

    def query(
        self,
        metrics: list[str],
        group_by: list[GroupByParam | str] | None = None,
        limit: int | None = None,
        order_by: list[str | OrderByGroupBy | OrderByMetric] | None = None,
        where: list[str] | None = None,
        read_cache: bool = True,
    ) -> pa.Table: ...

    def compile_sql(
        self,
        metrics: list[str],
        group_by: list[str] | None = None,
        limit: int | None = None,
        order_by: list[str | OrderByGroupBy | OrderByMetric] | None = None,
        where: list[str] | None = None,
        read_cache: bool = True,
    ) -> str: ...


class SemanticLayerClientProvider(Protocol):
    async def get_client(self) -> SemanticLayerClientProtocol: ...


class DefaultSemanticLayerClientProvider:
    def __init__(self, config_provider: ConfigProvider[SemanticLayerConfig]):
        self.config_provider = config_provider

    async def get_client(self) -> SemanticLayerClientProtocol:
        config = await self.config_provider.get_config()
        return SyncSemanticLayerClient(
            environment_id=config.prod_environment_id,
            auth_token=config.token,
            host=config.host,
        )


class SemanticLayerFetcher:

    def __init__(self, config_provider: ConfigProvider[SemanticLayerConfig],
        client_provider: SemanticLayerClientProvider):
        """Initialize the SemanticLayerFetcher with config and client providers."""
        self.config_provider = config_provider
        self.client_provider = client_provider
        self.dimensions_cache: dict[str, list[DimensionToolResponse]] = {}
        self.entities_cache: dict[str, list[EntityToolResponse]] = {}

    async def list_metrics(self, search: (str | None)=None) ->list[
        MetricToolResponse]:
        metrics_result = await submit_request(await self.config_provider.
            get_config(), {'query': GRAPHQL_QUERIES['metrics'], 'variables':
            {'search': search}})
        return [MetricToolResponse(name=m.get('name'), type=m.get('type'),
            label=m.get('label'), description=m.get('description'),
            metadata=(m.get('config') or {}).get('meta')) for m in
            metrics_result['data']['metricsPaginated']['items']]

    async def list_saved_queries(self, search: (str | None)=None) ->list[
        SavedQueryToolResponse]:
        """Fetch all saved queries from the Semantic Layer API."""
        saved_queries_result = await submit_request(await self.
            config_provider.get_config(), {'query': GRAPHQL_QUERIES[
            'saved_queries'], 'variables': {'search': search}})
        return [SavedQueryToolResponse(name=sq.get('name'), label=sq.get(
            'label'), description=sq.get('description'), metrics=[m.get(
            'name') for m in sq.get('queryParams', {}).get('metrics', [])] if
            sq.get('queryParams', {}).get('metrics') else None, group_by=[g
            .get('name') for g in sq.get('queryParams', {}).get('groupBy',
            [])] if sq.get('queryParams', {}).get('groupBy') else None,
            where=sq.get('queryParams', {}).get('where', {}).get(
            'whereSqlTemplate') if sq.get('queryParams', {}).get('where') else
            None) for sq in saved_queries_result['data'][
            'savedQueriesPaginated']['items']]

    async def get_dimensions(self, metrics: list[str], search: (str | None)
        =None) ->list[DimensionToolResponse]:
        metrics_key = ','.join(sorted(metrics))
        if metrics_key not in self.dimensions_cache:
            dimensions_result = await submit_request(await self.
                config_provider.get_config(), {'query': GRAPHQL_QUERIES[
                'dimensions'], 'variables': {'metrics': [{'name': m} for m in
                metrics], 'search': search}})
            dimensions = []
            for d in dimensions_result['data']['dimensionsPaginated']['items']:
                dimensions.append(DimensionToolResponse(name=d.get('name'),
                    type=d.get('type'), description=d.get('description'),
                    label=d.get('label'), granularities=d.get(
                    'queryableGranularities') + d.get(
                    'queryableTimeGranularities'), metadata=(d.get('config'
                    ) or {}).get('meta')))
            self.dimensions_cache[metrics_key] = dimensions
        return self.dimensions_cache[metrics_key]

    async def get_entities(self, metrics: list[str], search: (str | None)=None
        ) ->list[EntityToolResponse]:
        metrics_key = ','.join(sorted(metrics))
        if metrics_key not in self.entities_cache:
            entities_result = await submit_request(await self.
                config_provider.get_config(), {'query': GRAPHQL_QUERIES[
                'entities'], 'variables': {'metrics': [{'name': m} for m in
                metrics], 'search': search}})
            entities = [EntityToolResponse(name=e.get('name'), type=e.get(
                'type'), description=e.get('description')) for e in
                entities_result['data']['entitiesPaginated']['items']]
            self.entities_cache[metrics_key] = entities
        return self.entities_cache[metrics_key]

    def _format_semantic_layer_error(self, error: Exception) ->str:
        """Format semantic layer errors by cleaning up common error message patterns."""
        error_message = str(error)
        
        # Clean up common patterns in error messages
        # Remove duplicate whitespace
        error_message = ' '.join(error_message.split())
        
        # Clean up common prefixes that may be added by underlying libraries
        prefixes_to_remove = [
            'Query failed: ',
            'Execution failed: ',
            'API Error: ',
            'Error: ',
        ]
        for prefix in prefixes_to_remove:
            if error_message.startswith(prefix):
                error_message = error_message[len(prefix):]
        
        return error_message.strip()

    def _format_get_metrics_compiled_sql_error(self, compile_error: Exception
        ) ->GetMetricsCompiledSqlError:
        """Format get compiled SQL errors using the shared error formatter."""
        formatted_error = self._format_semantic_layer_error(compile_error)
        return GetMetricsCompiledSqlError(error=formatted_error)

    def _format_query_failed_error(self, query_error: Exception
        ) ->QueryMetricsError:
        """Format query failed errors into a QueryMetricsError."""
        formatted_error = self._format_semantic_layer_error(query_error)
        return QueryMetricsError(error=formatted_error)

    def _get_order_bys(self, order_by: (list[OrderByParam] | None), metrics:
        list[str]=[], group_by: (list[GroupByParam] | None)=None) ->list[
        OrderBySpec]:
        """Convert OrderByParam to OrderBySpec (OrderByGroupBy or OrderByMetric)."""
        if not order_by:
            return []
        
        # Create sets for O(1) lookup
        metrics_set = set(metrics)
        group_by_set = set()
        if group_by:
            # GroupByParam can be a string or a GroupByParam object
            for gb in group_by:
                if isinstance(gb, str):
                    group_by_set.add(gb)
                else:
                    # GroupByParam has name and optionally grain
                    group_by_set.add(gb.name)
        
        result: list[OrderBySpec] = []
        for ob in order_by:
            field_name = ob.field_name
            ascending = ob.order != 'desc'
            
            # Determine if this is a metric or group_by
            if field_name in metrics_set:
                result.append(OrderByMetric(field_name=field_name, ascending=ascending))
            elif field_name in group_by_set:
                # Find the original group_by param to get grain if present
                grain = None
                if group_by:
                    for gb in group_by:
                        if isinstance(gb, str):
                            if gb == field_name:
                                break
                        else:
                            if gb.name == field_name:
                                grain = getattr(gb, 'grain', None)
                                break
                result.append(OrderByGroupBy(field_name=field_name, ascending=ascending, grain=grain))
            else:
                # Default to group_by if unknown (let the API handle validation)
                result.append(OrderByGroupBy(field_name=field_name, ascending=ascending))
        
        return result

    async def get_metrics_compiled_sql(self, metrics: list[str], group_by:
        (list[GroupByParam] | None)=None, order_by: (list[OrderByParam] |
        None)=None, where: (str | None)=None, limit: (int | None)=None
        ) ->GetMetricsCompiledSqlResult:
        """
        Get compiled SQL for the given metrics and group by parameters using the SDK.

        Args:
            metrics: List of metric names to get compiled SQL for
            group_by: List of group by parameters (dimensions/entities with optional grain)
            order_by: List of order by parameters
            where: Optional SQL WHERE clause to filter results
            limit: Optional limit for number of results

        Returns:
            GetMetricsCompiledSqlResult with either the compiled SQL or an error
        """
        try:
            sl_client = await self.client_provider.get_client()
            with sl_client.session():
                parsed_order_by: list[OrderBySpec] = self._get_order_bys(
                    order_by=order_by, metrics=metrics, group_by=group_by)
                compiled_sql = await asyncio.to_thread(sl_client.
                    compile_sql, metrics=metrics, group_by=group_by,
                    order_by=parsed_order_by, where=[where] if where else
                    None, limit=limit, read_cache=True)
                return GetMetricsCompiledSqlSuccess(sql=compiled_sql)
        except Exception as e:
            return self._format_get_metrics_compiled_sql_error(e)

    async def query_metrics(self, metrics: list[str], group_by: (list[
        GroupByParam] | None)=None, order_by: (list[OrderByParam] | None)=
        None, where: (str | None)=None, limit: (int | None)=None,
        result_formatter: (Callable[[pa.Table], str] | None)=None
        ) ->QueryMetricsResult:
        try:
            query_error: Exception | None = None
            sl_client = await self.client_provider.get_client()
            with sl_client.session():
                try:
                    parsed_order_by: list[OrderBySpec] = self._get_order_bys(
                        order_by=order_by, metrics=metrics, group_by=group_by)
                    query_result = await asyncio.to_thread(sl_client.query,
                        metrics=metrics, group_by=group_by, order_by=
                        parsed_order_by, where=[where] if where else None,
                        limit=limit)
                except RetryTimeoutError as e:
                    if e.status == QueryStatus.COMPILED.value:
                        raise SemanticLayerQueryTimeoutError(
                            f'The semantic layer query timed out after {e.timeout_s}s while executing against the data platform (status: COMPILED). This indicates the query is too complex or returns too much data for an agent context. Please simplify the query by adding filters, reducing dimensions, or limiting results.'
                            ) from e
                    query_error = e
                except Exception as e:
                    query_error = e
            if query_error:
                return self._format_query_failed_error(query_error)
            formatter = result_formatter or DEFAULT_RESULT_FORMATTER
            json_result = formatter(query_result)
            return QueryMetricsSuccess(result=json_result or '')
        except SemanticLayerQueryTimeoutError:
            raise
        except Exception as e:
            return self._format_query_failed_error(e)
