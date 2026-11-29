try:
    from weiche.version import __version__
except ImportError:  # pragma: no cover
    __version__ = "0.0.0"

DEFAULT_BASE_URL = "https://int.bahn.de/web/api/"
DEFAULT_NAVIGATOR_BASE_URL = "https://app.services-bahn.de/mob/"
USER_AGENT = f"weiche/{__version__}"
# The bot protection blocks the default ``gzip, deflate`` header of requests and
# aiohttp. Advertise ``identity`` as well, which every HTTP client can handle.
ACCEPT_ENCODING = "gzip, deflate, identity"

# TLS key exchange groups as used by BetterBahn. The hybrid post quantum group
# requires OpenSSL 3.5+. Python < 3.15 has no ``SSLContext.set_groups`` and can
# only restrict the groups to a single curve via ``set_ecdh_curve``. Some
# Python builds reject X25519 there, so P-256 is used as fallback.
TLS_GROUPS = "X25519MLKEM768:X25519:P-256:P-384"
TLS_GROUPS_CLASSIC = "X25519:P-256:P-384"
TLS_ECDH_CURVES = ("X25519", "prime256v1")
TLS_ALPN_PROTOCOLS = ["http/1.1"]

NAVIGATOR_LOCATION_CONTENT_TYPE = "application/x.db.vendo.mob.location.v3+json"
NAVIGATOR_CONNECTION_CONTENT_TYPE = "application/x.db.vendo.mob.verbindungssuche.v9+json"
NAVIGATOR_LANGUAGE = "de"
DEFAULT_TIMEZONE = "Europe/Berlin"
