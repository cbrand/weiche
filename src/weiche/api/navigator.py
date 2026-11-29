"""
Request builders and response converters for the DB Navigator app API.

The responses are converted into the format of the bahn.de web API so they
can be parsed with the existing models.
"""

import re
from datetime import datetime, timezone, tzinfo
from typing import Any
from zoneinfo import ZoneInfo

from weiche.const import DEFAULT_TIMEZONE
from weiche.objects import ConnectionRequest, ProductType

PRODUCT_TYPE_TO_NAVIGATOR = {
    ProductType.ICE.value: "HOCHGESCHWINDIGKEITSZUEGE",
    ProductType.EC_IC.value: "INTERCITYUNDEUROCITYZUEGE",
    ProductType.IR.value: "INTERREGIOUNDSCHNELLZUEGE",
    ProductType.REGIONAL.value: "NAHVERKEHRSONSTIGEZUEGE",
    ProductType.SBAHN.value: "SBAHNEN",
    ProductType.BUS.value: "BUSSE",
    ProductType.SHIP.value: "SCHIFFE",
    ProductType.UBAHN.value: "UBAHN",
    ProductType.TRAM.value: "STRASSENBAHN",
    ProductType.CALL_REQUIRED.value: "ANRUFPFLICHTIGEVERKEHRE",
}
NAVIGATOR_TO_PRODUCT_TYPE = {value: key for key, value in PRODUCT_TYPE_TO_NAVIGATOR.items()}
NAVIGATOR_SHORT_TO_PRODUCT_TYPE = {
    "ICE": ProductType.ICE.value,
    "IC_EC": ProductType.EC_IC.value,
    "IR": ProductType.IR.value,
    "RB": ProductType.REGIONAL.value,
    "SBAHN": ProductType.SBAHN.value,
    "BUS": ProductType.BUS.value,
    "SCHIFF": ProductType.SHIP.value,
    "UBAHN": ProductType.UBAHN.value,
    "STR": ProductType.TRAM.value,
    "ANRUFPFLICHTIGEVERKEHRE": ProductType.CALL_REQUIRED.value,
}
NAVIGATOR_PRIORITY = {
    "NIEDRIG": "NIEDRIG",
    "NORMAL": "MITTEL",
    "MITTEL": "MITTEL",
    "HOCH": "HOCH",
    "SEHR_HOCH": "SEHR HOCH",
    "SEHR HOCH": "SEHR HOCH",
}
NAVIGATOR_ATTRIBUTE_CATEGORIES = {
    "OP": "BEFÖRDERER",
    "FB": "FAHRRADMITNAHME",
    "FR": "FAHRRADMITNAHME",
    "FK": "FAHRRADMITNAHME",
}
NAVIGATOR_SEGMENT_TYPES = {
    "FAHRZEUG": "PUBLICTRANSPORT",
    "FUSSWEG": "WALK",
}
NAVIGATOR_WALK_TYPES = frozenset({"FUSSWEG", "TRANSFER"})

STOP_CANCELLED_KEY = "text.realtime.stop.cancelled"
JOURNEY_CANCELLED_KEY = "text.realtime.journey.cancelled"
CONNECTION_CANCELLED_KEY = "text.realtime.connection.cancelled"

_STOP_CANCELLED_PATTERN = re.compile(r"halt entfällt|stop cancelled", re.IGNORECASE)
_CANCELLED_PATTERN = re.compile(r"fällt aus|cancelled|canceled", re.IGNORECASE)
_TIMEZONE_OFFSET_PATTERN = re.compile(r"([+-]\d\d:\d\d|Z)$")


def _local_timezone() -> tzinfo:
    try:
        return ZoneInfo(DEFAULT_TIMEZONE)
    except Exception:  # pragma: no cover
        return timezone.utc


def _value(item: Any) -> Any:
    return getattr(item, "value", item)


def format_navigator_time(at: datetime) -> str:
    if at.tzinfo is None:
        at = at.replace(tzinfo=_local_timezone())
    return at.replace(microsecond=0).isoformat()


def get_navigator_locations_body(query: str, limit: int = 10, location_type: str = "ALL") -> dict[str, Any]:
    return {
        "locationTypes": [location_type],
        "searchTerm": query,
        "maxResults": limit,
    }


def _format_traveller_reductions(reductions: list[Any]) -> list[str]:
    formatted = [f"{_value(reduction.type)} {reduction.ticket_class}" for reduction in reductions]
    return formatted or ["KEINE_ERMAESSIGUNG KLASSENLOS"]


def _format_travellers(request: ConnectionRequest) -> list[dict[str, Any]]:
    travellers = []
    for traveller in request.travellers:
        payload: dict[str, Any] = {
            "ermaessigungen": _format_traveller_reductions(traveller.reductions),
            "reisendenTyp": _value(traveller.traveller_type),
        }
        if traveller.age:
            try:
                payload["alter"] = int(traveller.age[0])
            except (TypeError, ValueError):
                pass
        travellers.extend(dict(payload) for _ in range(max(traveller.numbers, 1)))
    return travellers


def _format_product_types(request: ConnectionRequest) -> list[str]:
    product_types = {_value(product_type) for product_type in request.product_types}
    if product_types >= set(PRODUCT_TYPE_TO_NAVIGATOR):
        return ["ALL"]
    return [
        navigator_type
        for product_type, navigator_type in PRODUCT_TYPE_TO_NAVIGATOR.items()
        if product_type in product_types
    ]


def get_navigator_connections_body(request: ConnectionRequest) -> dict[str, Any]:
    wish: dict[str, Any] = {
        "abgangsLocationId": request.origin,
        "verkehrsmittel": _format_product_types(request),
        "alternativeHalteBerechnung": True,
        "zeitWunsch": {
            "reiseDatum": format_navigator_time(request.time),
            "zeitPunktArt": _value(request.search_type),
        },
        "zielLocationId": request.destination,
    }
    if request.bike_carriage:
        wish["fahrradmitnahme"] = True
    if not request.fast_connections:
        wish["economic"] = True
    if request.paging_reference:
        wish["context"] = request.paging_reference

    return {
        "autonomeReservierung": False,
        "einstiegsTypList": ["STANDARD"],
        "fahrverguenstigungen": {
            "deutschlandTicketVorhanden": request.germany_ticket_available,
            "nurDeutschlandTicketVerbindungen": request.germany_ticket_allowed_connections,
        },
        "klasse": request.ticket_class,
        "reisendenProfil": {"reisende": _format_travellers(request)},
        "reservierungsKontingenteVorhanden": request.reservation_contingent_existing,
        "reiseHin": {"wunsch": wish},
    }


def _to_local_time(value: str | None) -> str | None:
    """Convert to the naive local (German) time which the web API returns."""
    if not value:
        return None
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(_local_timezone()).replace(tzinfo=None)
    return parsed.isoformat()


def _correct_realtime_timezone(planned: str | None, realtime: str | None) -> str | None:
    # The realtime times of walking legs are sometimes returned with a wrong
    # timezone offset, see https://github.com/public-transport/db-vendo-client/issues/24
    if planned and realtime:
        planned_offset = _TIMEZONE_OFFSET_PATTERN.search(planned)
        if planned_offset:
            return _TIMEZONE_OFFSET_PATTERN.sub(planned_offset.group(1), realtime)
    return realtime


def _duration_in_seconds(start: str | None, end: str | None) -> int | None:
    if not start or not end:
        return None
    return int((datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds())


def _note_key(note: dict[str, Any], cancelled_key: str) -> str:
    if note.get("key"):
        return note["key"]
    text = note.get("text") or ""
    if cancelled_key == STOP_CANCELLED_KEY and _STOP_CANCELLED_PATTERN.search(text):
        return STOP_CANCELLED_KEY
    if _CANCELLED_PATTERN.search(text):
        return cancelled_key
    return "text.realtime"


def _convert_notes(notes: list[dict[str, Any]], cancelled_key: str) -> list[dict[str, Any]]:
    return [
        {"key": _note_key(note, cancelled_key), "value": note.get("text") or ""}
        for note in notes
        if note.get("text") or note.get("key")
    ]


def _convert_prioritized_messages(notes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {"text": note.get("text"), "prioritaet": NAVIGATOR_PRIORITY.get(note.get("prio") or "", "MITTEL")}
        for note in notes
    ]


def _convert_him_messages(notes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "text": note.get("text"),
            "prioritaet": NAVIGATOR_PRIORITY.get(note.get("prio") or "", "MITTEL"),
            "ueberschrift": note.get("ueberschrift") or "",
            "modDateTime": note.get("letzteAktualisierung"),
        }
        for note in notes
    ]


def _convert_utilizations(infos: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{"klasse": info["klasse"], "stufe": info["stufe"]} for info in infos if "klasse" in info]


def _convert_utilization_texts(infos: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "klasse": info["klasse"],
            "stufe": info["stufe"],
            "kurztext": info.get("anzeigeTextKurz") or "",
            "anzeigeText": info.get("anzeigeTextLang") or info.get("anzeigeTextKurz") or "",
        }
        for info in infos
        if "klasse" in info
    ]


def _is_stop_cancelled(stop: dict[str, Any]) -> bool:
    return bool(stop.get("cancelled")) or any(
        _note_key(note, STOP_CANCELLED_KEY) == STOP_CANCELLED_KEY for note in stop.get("echtzeitNotizen") or []
    )


def convert_navigator_location(location: dict[str, Any]) -> dict[str, Any]:
    coordinates = location.get("coordinates") or location.get("position") or {}
    return {
        "extId": location.get("evaNr") or "",
        "id": location["locationId"],
        "lat": coordinates.get("latitude", 0.0),
        "lon": coordinates.get("longitude", 0.0),
        "name": location.get("name") or "",
        "typ": location.get("locationType") or "",
        "products": [NAVIGATOR_TO_PRODUCT_TYPE.get(product, product) for product in location.get("products") or []],
    }


def _convert_stop(stop: dict[str, Any], index: int) -> dict[str, Any]:
    place = stop.get("ort") or {}
    notes = stop.get("echtzeitNotizen") or []
    return {
        "id": place.get("locationId") or "",
        "abfahrtsZeitpunkt": _to_local_time(stop.get("abgangsDatum")),
        "ezAbfahrtsZeitpunkt": _to_local_time(stop.get("ezAbgangsDatum")),
        "ankunftsZeitpunkt": _to_local_time(stop.get("ankunftsDatum")),
        "ezAnkunftsZeitpunkt": _to_local_time(stop.get("ezAnkunftsDatum")),
        "auslastungsmeldungen": _convert_utilizations(stop.get("auslastungsInfos") or []),
        "gleis": stop.get("gleis"),
        "ezGleis": stop.get("ezGleis"),
        "cancelled": _is_stop_cancelled(stop),
        "additional": bool(stop.get("istZusatzhalt")),
        "haltTyp": stop.get("plattformTyp"),
        "name": place.get("name") or "",
        "risNotizen": _convert_notes(notes, STOP_CANCELLED_KEY),
        "himMeldungen": _convert_him_messages(stop.get("himNotizen") or []),
        "priorisierteMeldungen": _convert_prioritized_messages(notes),
        "bahnhofsInfoId": place.get("stationId"),
        "extId": place.get("evaNr") or "",
        "routeIdx": index,
    }


def _convert_means_of_transport(segment: dict[str, Any]) -> dict[str, Any]:
    segment_type = segment.get("typ") or ""
    is_walk = segment_type in NAVIGATOR_WALK_TYPES
    product_type = segment.get("produktGattung")
    return {
        "produktGattung": None if is_walk else NAVIGATOR_SHORT_TO_PRODUCT_TYPE.get(product_type, product_type),
        "kategorie": segment.get("kurztext"),
        "name": segment.get("mitteltext") or segment.get("langtext") or ("Fußweg" if is_walk else ""),
        "nummer": segment.get("zugNummer") or segment.get("verkehrsmittelNummer"),
        "richtung": segment.get("richtung"),
        "typ": NAVIGATOR_SEGMENT_TYPES.get(segment_type, segment_type),
        "kurzText": segment.get("kurztext"),
        "mittelText": segment.get("mitteltext"),
        "langText": segment.get("langtext"),
        "zugattribute": [
            {
                "kategorie": NAVIGATOR_ATTRIBUTE_CATEGORIES.get(attribute.get("key") or "", "INFORMATION"),
                "key": attribute.get("key") or "",
                "value": attribute.get("text") or "",
            }
            for attribute in segment.get("attributNotizen") or []
        ],
    }


def _convert_segment(segment: dict[str, Any], index: int, total_duration: int) -> dict[str, Any]:
    departure = segment.get("abgangsDatum")
    arrival = segment.get("ankunftsDatum")
    ez_departure = segment.get("ezAbgangsDatum")
    ez_arrival = segment.get("ezAnkunftsDatum")
    if segment.get("typ") in NAVIGATOR_WALK_TYPES:
        ez_departure = _correct_realtime_timezone(departure, ez_departure)
        ez_arrival = _correct_realtime_timezone(arrival, ez_arrival)

    origin = segment.get("abgangsOrt") or {}
    destination = segment.get("ankunftsOrt") or {}
    stops = segment.get("halte") or []
    notes = segment.get("echtzeitNotizen") or []
    duration = segment.get("abschnittsDauer") or 0

    ez_duration = None
    if ez_departure or ez_arrival:
        ez_duration = _duration_in_seconds(ez_departure or departure, ez_arrival or arrival)

    return {
        "risNotizen": _convert_notes(notes, JOURNEY_CANCELLED_KEY),
        "himMeldungen": _convert_him_messages(segment.get("himNotizen") or []),
        "priorisierteMeldungen": _convert_prioritized_messages(notes),
        "externeBahnhofsinfoIdOrigin": origin.get("stationId"),
        "externeBahnhofsinfoIdDestination": destination.get("stationId"),
        "abfahrtsZeitpunkt": _to_local_time(departure),
        "abfahrtsOrt": origin.get("name") or "",
        "abfahrtsOrtExtId": origin.get("evaNr") or "",
        "abschnittsDauer": duration,
        "abschnittsAnteil": round(duration / total_duration * 100, 2) if total_duration else 0.0,
        "ankunftsZeitpunkt": _to_local_time(arrival),
        "ankunftsOrt": destination.get("name") or "",
        "ankunftsOrtExtId": destination.get("evaNr") or "",
        "auslastungsmeldungen": _convert_utilizations(segment.get("auslastungsInfos") or []),
        "ezAbfahrtsZeitpunkt": _to_local_time(ez_departure),
        "ezAnkunftsZeitpunkt": _to_local_time(ez_arrival),
        "ezAbschnittsDauerInSeconds": ez_duration,
        "halte": [_convert_stop(stop, stop_index) for stop_index, stop in enumerate(stops)],
        "idx": index,
        "verkehrsmittel": _convert_means_of_transport(segment),
        "journeyId": segment.get("zuglaufId") or segment.get("abschnittsReferenz"),
        "originCancelled": bool(stops) and _is_stop_cancelled(stops[0]),
        "destinationCancelled": bool(stops) and _is_stop_cancelled(stops[-1]),
    }


def _convert_service_days(service_days: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            "lastDateInPeriod": service_day.get("letztesDatumInZeitraum"),
            "regular": service_day.get("regular") or "",
            "irregular": service_day.get("irregular"),
            "planningPeriodBegin": service_day.get("planungsZeitraumAnfang"),
            "planningPeriodEnd": service_day.get("planungsZeitraumEnde"),
            "weekdays": service_day.get("wochentage") or [],
        }
        for service_day in service_days
    ]


def convert_navigator_connection(payload: dict[str, Any]) -> dict[str, Any]:
    connection = payload.get("verbindung") or payload
    offers = payload.get("angebote") or {}
    prices = offers.get("preise") or {}
    total_price = prices.get("gesamt") or {}
    price = total_price.get("ab")

    total_duration = connection.get("reiseDauer") or 0
    segments = [
        _convert_segment(segment, index, total_duration)
        for index, segment in enumerate(connection.get("verbindungsAbschnitte") or [])
    ]

    ez_duration = None
    if segments and (segments[0]["ezAbfahrtsZeitpunkt"] or segments[-1]["ezAnkunftsZeitpunkt"]):
        ez_duration = _duration_in_seconds(
            segments[0]["ezAbfahrtsZeitpunkt"] or segments[0]["abfahrtsZeitpunkt"],
            segments[-1]["ezAnkunftsZeitpunkt"] or segments[-1]["ankunftsZeitpunkt"],
        )

    notes = connection.get("echtzeitNotizen") or []
    utilizations = connection.get("auslastungsInfos") or []
    return {
        "tripId": connection.get("checksum") or "",
        "ctxRecon": connection.get("kontext") or "",
        "verbindungsAbschnitte": segments,
        "umstiegsAnzahl": connection.get("umstiegeAnzahl") or 0,
        "verbindungsDauerInSeconds": total_duration,
        "ezVerbindungsDauerInSeconds": ez_duration,
        "isAlternativeVerbindung": bool(connection.get("alternative")),
        "auslastungsmeldungen": _convert_utilizations(utilizations),
        "auslastungstexte": _convert_utilization_texts(utilizations),
        "risNotizen": _convert_notes(notes, CONNECTION_CANCELLED_KEY),
        "himMeldungen": _convert_him_messages(connection.get("himNotizen") or []),
        "priorisierteMeldungen": _convert_prioritized_messages(notes),
        "reservierungsMeldungen": offers.get("reservierungsMeldungen") or [],
        "isAngebotseinholungNachgelagert": bool(offers.get("angebotseinholungNachgelagert")),
        "isAlterseingabeErforderlich": bool(offers.get("alterseingabeErforderlich")),
        "serviceDays": _convert_service_days(connection.get("serviceDays") or []),
        "angebotsPreis": (
            {"betrag": price["betrag"], "waehrung": price.get("waehrung") or "EUR", "mwst": []}
            if price and price.get("betrag") is not None
            else None
        ),
        "angebotsPreisKlasse": total_price.get("klasse"),
        "hasTeilpreis": bool(prices.get("istTeilpreis")),
        "reiseAngebote": offers.get("angebotsCluster") or [],
        "angebotsInformationen": [
            information for information in offers.get("angebotsInformationen") or [] if isinstance(information, str)
        ],
        "hinRueckPauschalpreis": bool(prices.get("hinRueckPauschalpreis")),
        "isReservierungAusserhalbVorverkaufszeitraum": False,
        "gesamtAngebotsbeziehungList": [],
    }


def convert_navigator_connection_response(payload: dict[str, Any]) -> dict[str, Any]:
    return {
        "verbindungen": [convert_navigator_connection(connection) for connection in payload.get("verbindungen") or []],
        "verbindungReference": {
            "earlier": payload.get("frueherContext"),
            "later": payload.get("spaeterContext"),
        },
    }
