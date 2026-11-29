import json
import ssl
import uuid
from datetime import datetime
from typing import Any
from urllib.parse import urljoin

from weiche.api.navigator import get_navigator_connections_body, get_navigator_locations_body
from weiche.const import (
    ACCEPT_ENCODING,
    DEFAULT_BASE_URL,
    DEFAULT_NAVIGATOR_BASE_URL,
    NAVIGATOR_CONNECTION_CONTENT_TYPE,
    NAVIGATOR_LANGUAGE,
    NAVIGATOR_LOCATION_CONTENT_TYPE,
    TLS_ALPN_PROTOCOLS,
    TLS_ECDH_CURVES,
    TLS_GROUPS,
    TLS_GROUPS_CLASSIC,
    USER_AGENT,
)
from weiche.objects import ConnectionRequest


class NavigatorApiError(Exception):
    def __init__(self, status: int, text: str) -> None:
        super().__init__(f"Error: {status}, {text}")
        self.status = status
        self.text = text


def _configure_key_exchange_groups(context: ssl.SSLContext) -> None:
    set_groups = getattr(context, "set_groups", None)
    if set_groups is not None:
        for groups in (TLS_GROUPS, TLS_GROUPS_CLASSIC):
            try:
                set_groups(groups)
                return
            except (ValueError, ssl.SSLError):
                continue
    for curve in TLS_ECDH_CURVES:
        try:
            context.set_ecdh_curve(curve)
            return
        except (ValueError, ssl.SSLError):
            continue


def create_ssl_context() -> ssl.SSLContext:
    """
    The DB APIs are protected by Akamai which blocks requests based on the TLS
    fingerprint. The default OpenSSL key exchange group list is rejected, so the
    offered groups are restricted in the same way as BetterBahn does it:
    ``X25519MLKEM768:X25519:P-256:P-384`` (or the classical subset on older
    OpenSSL versions). Python versions without ``SSLContext.set_groups``
    (< 3.15) fall back to only offering X25519.
    Certificate validation stays enabled and only HTTP/1.1 is negotiated.
    """
    context = ssl.create_default_context()
    _configure_key_exchange_groups(context)
    context.set_alpn_protocols(TLS_ALPN_PROTOCOLS)
    return context


class BaseApi:
    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        navigator_base_url: str = DEFAULT_NAVIGATOR_BASE_URL,
        use_navigator: bool = True,
    ):
        self.base_url = base_url
        self.navigator_base_url = navigator_base_url
        self.use_navigator = use_navigator
        self.ssl_context = create_ssl_context()

    @property
    def headers(self) -> dict[str, str]:
        return {
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Accept-Encoding": ACCEPT_ENCODING,
        }

    @staticmethod
    def get_navigator_headers(content_type: str) -> dict[str, str]:
        return {
            "X-Correlation-ID": f"{uuid.uuid4()}_{uuid.uuid4()}",
            "Accept": content_type,
            "Accept-Language": NAVIGATOR_LANGUAGE,
            "Content-Type": content_type,
        }

    @property
    def locations_url(self):
        return urljoin(self.base_url, "reiseloesung/orte")

    @property
    def navigator_locations_url(self):
        return urljoin(self.navigator_base_url, "location/search")

    @property
    def navigator_locations_headers(self) -> dict[str, str]:
        return self.get_navigator_headers(NAVIGATOR_LOCATION_CONTENT_TYPE)

    def get_locations_params(self, query: str, limit: int = 10, location_type: str = "ALL") -> dict[str, Any]:
        return {
            "suchbegriff": query,
            "typ": location_type,
            "limit": limit,
        }

    def get_navigator_locations_data(self, query: str, limit: int = 10, location_type: str = "ALL") -> str:
        return json.dumps(get_navigator_locations_body(query=query, limit=limit, location_type=location_type))

    @property
    def connections_url(self):
        return urljoin(self.base_url, "angebote/fahrplan")

    @property
    def navigator_connections_url(self):
        return urljoin(self.navigator_base_url, "angebote/fahrplan")

    @property
    def navigator_connections_headers(self) -> dict[str, str]:
        return self.get_navigator_headers(NAVIGATOR_CONNECTION_CONTENT_TYPE)

    def get_connections_request_from_params(
        self, from_location: str, to_location: str, at: datetime | None = None, paging_reference: str | None = None
    ) -> ConnectionRequest:
        at = at or datetime.now()
        return ConnectionRequest(
            time=at,
            origin=from_location,
            destination=to_location,
            paging_reference=paging_reference,
        )

    def get_connections_ext_params(self, request: ConnectionRequest) -> dict[str, Any]:
        request = request.model_copy()
        request.time = request.time.replace(tzinfo=None, microsecond=0)
        return json.loads(request.model_dump_json(by_alias=True, exclude_none=True))

    def get_navigator_connections_data(self, request: ConnectionRequest) -> str:
        return json.dumps(get_navigator_connections_body(request))

    @property
    def travel_associations_url(self):
        return urljoin(self.base_url, "angebote/stammdaten/verbuende")
