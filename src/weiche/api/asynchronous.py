import asyncio
import json
import logging
from datetime import datetime
from http import HTTPStatus
from typing import Any

import aiohttp

from weiche.api.base import BaseApi, NavigatorApiError
from weiche.api.parser import (
    parse_associations,
    parse_connection_response,
    parse_locations,
    parse_navigator_connection_response,
    parse_navigator_locations,
)
from weiche.const import DEFAULT_BASE_URL, DEFAULT_NAVIGATOR_BASE_URL
from weiche.objects import Association, Connection, ConnectionRequest, ConnectionResponse, Location

logger = logging.getLogger(__name__)


class AsynchronousApi(BaseApi):
    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        proxy: str | None = None,
        navigator_base_url: str = DEFAULT_NAVIGATOR_BASE_URL,
        use_navigator: bool = True,
    ) -> None:
        super().__init__(base_url, navigator_base_url=navigator_base_url, use_navigator=use_navigator)
        proxy = proxy or None
        self.session = aiohttp.ClientSession(
            proxy=proxy,
            headers=self.headers,
            connector=aiohttp.TCPConnector(ssl=self.ssl_context),
        )

    async def _navigator_post(self, url: str, headers: dict[str, str], data: str) -> Any:
        tries = 0
        while True:
            async with self.session.post(url, data=data.encode("utf-8"), headers=headers) as response:
                if response.status == HTTPStatus.TOO_MANY_REQUESTS:
                    tries += 1
                    await asyncio.sleep(tries)
                    continue
                text = await response.text()
                if response.status not in (HTTPStatus.OK, HTTPStatus.CREATED):
                    raise NavigatorApiError(response.status, text)
                return json.loads(text)

    async def get_travel_associations(self) -> list[Association]:
        async with self.session.get(self.travel_associations_url) as response:
            assert response.status == HTTPStatus.OK, f"Error: {response.status}"
            return parse_associations(await response.json())

    async def search_locations(self, query: str, limit: int = 10, location_type: str = "ALL") -> list[Location]:
        if self.use_navigator:
            try:
                return await self.search_navigator_locations(query, limit=limit, location_type=location_type)
            except (NavigatorApiError, aiohttp.ClientError, ValueError) as error:
                logger.warning("DB Navigator location search failed, falling back to web API: %s", error)
        return await self.search_web_locations(query, limit=limit, location_type=location_type)

    async def search_navigator_locations(
        self, query: str, limit: int = 10, location_type: str = "ALL"
    ) -> list[Location]:
        payload = await self._navigator_post(
            self.navigator_locations_url,
            self.navigator_locations_headers,
            self.get_navigator_locations_data(query=query, limit=limit, location_type=location_type),
        )
        return parse_navigator_locations(payload)

    async def search_web_locations(self, query: str, limit: int = 10, location_type: str = "ALL") -> list[Location]:
        tries = 0
        while True:
            async with self.session.get(
                self.locations_url,
                params=self.get_locations_params(
                    query=query,
                    limit=limit,
                    location_type=location_type,
                ),
            ) as response:
                if response.status == HTTPStatus.TOO_MANY_REQUESTS:
                    tries += 1
                    await asyncio.sleep(tries)
                    continue

                assert response.status == HTTPStatus.OK, f"Error: {response.status}"
                return parse_locations(await response.json())

    async def search_connections(
        self,
        at: datetime,
        from_location: str,
        to_location: str,
        limit: int = 10,
    ) -> list[Connection]:
        return await self.search_connections_ext(
            self.get_connections_request_from_params(from_location, to_location, at),
            limit=limit,
        )

    async def _search_navigator_connections_page(self, request: ConnectionRequest) -> ConnectionResponse:
        payload = await self._navigator_post(
            self.navigator_connections_url,
            self.navigator_connections_headers,
            self.get_navigator_connections_data(request),
        )
        return parse_navigator_connection_response(payload)

    async def _search_web_connections_page(self, request: ConnectionRequest) -> ConnectionResponse:
        request_params = self.get_connections_ext_params(request)
        tries = 0
        while True:
            async with self.session.post(
                self.connections_url,
                json=request_params,
            ) as response:
                if response.status == HTTPStatus.TOO_MANY_REQUESTS:
                    tries += 1
                    await asyncio.sleep(tries)
                    continue

                assert response.status in (
                    HTTPStatus.OK,
                    HTTPStatus.CREATED,
                ), f"Error: {response.status}, {await response.text()}"
                return parse_connection_response(await response.json())

    async def search_connections_ext(self, request: ConnectionRequest, limit: int = 10) -> list[Connection]:
        responses: list[Connection] = []
        use_navigator = self.use_navigator
        is_first_page = True
        while len(responses) < limit:
            if use_navigator:
                try:
                    connection_response = await self._search_navigator_connections_page(request)
                except (NavigatorApiError, aiohttp.ClientError, ValueError) as error:
                    if not is_first_page:
                        raise
                    logger.warning("DB Navigator connection search failed, falling back to web API: %s", error)
                    use_navigator = False
                    continue
            else:
                connection_response = await self._search_web_connections_page(request)
            is_first_page = False

            responses.extend(connection_response.connections)
            if limit and len(responses) > limit:
                responses = responses[:limit]

            if not connection_response.has_more or not connection_response.connections:
                break

            request.paging_reference = connection_response.next_pointer

        return responses
