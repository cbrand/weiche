import logging
import ssl
import time
from datetime import datetime
from http import HTTPStatus
from typing import Any, Callable

import requests
from requests.adapters import HTTPAdapter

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


class SSLContextAdapter(HTTPAdapter):
    def __init__(self, ssl_context: ssl.SSLContext, **kwargs) -> None:
        self.ssl_context = ssl_context
        super().__init__(**kwargs)

    def init_poolmanager(self, *args, **kwargs):
        kwargs["ssl_context"] = self.ssl_context
        return super().init_poolmanager(*args, **kwargs)

    def proxy_manager_for(self, *args, **kwargs):
        kwargs["ssl_context"] = self.ssl_context
        return super().proxy_manager_for(*args, **kwargs)


class SynchronousApi(BaseApi):
    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        proxy: str | None = None,
        navigator_base_url: str = DEFAULT_NAVIGATOR_BASE_URL,
        use_navigator: bool = True,
    ) -> None:
        super().__init__(base_url, navigator_base_url=navigator_base_url, use_navigator=use_navigator)
        self.session = requests.Session()
        self.session.headers.update(self.headers)
        self.session.mount("https://", SSLContextAdapter(self.ssl_context))
        if proxy:
            self.session.proxies = {"http": proxy, "https": proxy}

    def _request(self, send: Callable[[], requests.Response]) -> requests.Response:
        tries = 0
        while True:
            response = send()
            if response.status_code != HTTPStatus.TOO_MANY_REQUESTS:
                return response
            tries += 1
            time.sleep(tries)

    def _navigator_post(self, url: str, headers: dict[str, str], data: str) -> Any:
        response = self._request(lambda: self.session.post(url, data=data.encode("utf-8"), headers=headers))
        if response.status_code not in (HTTPStatus.OK, HTTPStatus.CREATED):
            raise NavigatorApiError(response.status_code, response.text)
        return response.json()

    def get_travel_associations(self) -> list[Association]:
        response = self.session.get(self.travel_associations_url)
        assert response.status_code == HTTPStatus.OK, f"Error: {response.status_code}"
        return parse_associations(response.json())

    def search_locations(self, query: str, limit: int = 10, location_type: str = "ALL") -> list[Location]:
        if self.use_navigator:
            try:
                return self.search_navigator_locations(query, limit=limit, location_type=location_type)
            except (NavigatorApiError, requests.RequestException, ValueError) as error:
                logger.warning("DB Navigator location search failed, falling back to web API: %s", error)
        return self.search_web_locations(query, limit=limit, location_type=location_type)

    def search_navigator_locations(self, query: str, limit: int = 10, location_type: str = "ALL") -> list[Location]:
        payload = self._navigator_post(
            self.navigator_locations_url,
            self.navigator_locations_headers,
            self.get_navigator_locations_data(query=query, limit=limit, location_type=location_type),
        )
        return parse_navigator_locations(payload)

    def search_web_locations(self, query: str, limit: int = 10, location_type: str = "ALL") -> list[Location]:
        response = self._request(
            lambda: self.session.get(
                self.locations_url,
                params=self.get_locations_params(
                    query=query,
                    limit=limit,
                    location_type=location_type,
                ),
            )
        )
        assert response.status_code == HTTPStatus.OK, f"Error: {response.status_code}"
        return parse_locations(response.json())

    def search_connections(
        self,
        at: datetime,
        from_location: str,
        to_location: str,
        limit: int = 10,
    ) -> list[Connection]:
        return self.search_connections_ext(
            self.get_connections_request_from_params(from_location, to_location, at),
            limit=limit,
        )

    def _search_navigator_connections_page(self, request: ConnectionRequest) -> ConnectionResponse:
        payload = self._navigator_post(
            self.navigator_connections_url,
            self.navigator_connections_headers,
            self.get_navigator_connections_data(request),
        )
        return parse_navigator_connection_response(payload)

    def _search_web_connections_page(self, request: ConnectionRequest) -> ConnectionResponse:
        request_params = self.get_connections_ext_params(request)
        response = self._request(lambda: self.session.post(self.connections_url, json=request_params))
        assert response.status_code in (
            HTTPStatus.OK,
            HTTPStatus.CREATED,
        ), f"Error: {response.status_code}, {response.text}"
        return parse_connection_response(response.json())

    def search_connections_ext(self, request: ConnectionRequest, limit: int = 10) -> list[Connection]:
        responses: list[Connection] = []
        use_navigator = self.use_navigator
        is_first_page = True
        while len(responses) < limit:
            if use_navigator:
                try:
                    connection_response = self._search_navigator_connections_page(request)
                except (NavigatorApiError, requests.RequestException, ValueError) as error:
                    if not is_first_page:
                        raise
                    logger.warning("DB Navigator connection search failed, falling back to web API: %s", error)
                    use_navigator = False
                    continue
            else:
                connection_response = self._search_web_connections_page(request)
            is_first_page = False

            responses.extend(connection_response.connections)
            if limit and len(responses) > limit:
                responses = responses[:limit]

            if not connection_response.has_more or not connection_response.connections:
                break

            request.paging_reference = connection_response.next_pointer

        return responses
