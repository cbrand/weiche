import json
import ssl
from datetime import datetime, timedelta
from pathlib import Path

from weiche import BahnCard50Reduction2ndClass, ConnectionRequest, ProductType, Reduction, Traveller, TravellerType
from weiche.api.base import create_ssl_context
from weiche.api.navigator import get_navigator_connections_body, get_navigator_locations_body
from weiche.api.parser import parse_navigator_connection_response, parse_navigator_locations

FIXTURES = Path(__file__).parent / "fixtures"


def _load(name: str):
    with open(FIXTURES / name, encoding="utf-8") as fixture:
        return json.load(fixture)


def test_ssl_context() -> None:
    context = create_ssl_context()
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname


def test_locations_body() -> None:
    assert get_navigator_locations_body("München Hbf", limit=3) == {
        "locationTypes": ["ALL"],
        "searchTerm": "München Hbf",
        "maxResults": 3,
    }


def test_connections_body() -> None:
    request = ConnectionRequest(
        origin="A=1@L=8000261@",
        destination="A=1@L=8011160@",
        time=datetime(2026, 7, 1, 12, 0, 0, 123),
        product_types=[ProductType.ICE, ProductType.EC_IC],
        travellers=[
            Traveller(age=[], numbers=2, traveller_type=TravellerType.ADULT, reductions=[BahnCard50Reduction2ndClass]),
            Traveller(age=[8], numbers=1, traveller_type=TravellerType.FAMILY_CHILD, reductions=[]),
        ],
        paging_reference="3|OF|...",
    )
    body = get_navigator_connections_body(request)
    wish = body["reiseHin"]["wunsch"]
    assert wish["abgangsLocationId"] == "A=1@L=8000261@"
    assert wish["zielLocationId"] == "A=1@L=8011160@"
    assert wish["verkehrsmittel"] == ["HOCHGESCHWINDIGKEITSZUEGE", "INTERCITYUNDEUROCITYZUEGE"]
    assert wish["zeitWunsch"] == {"reiseDatum": "2026-07-01T12:00:00+02:00", "zeitPunktArt": "ABFAHRT"}
    assert wish["context"] == "3|OF|..."
    assert body["klasse"] == "KLASSE_2"
    assert body["reisendenProfil"]["reisende"] == [
        {"ermaessigungen": ["BAHNCARD50 KLASSE_2"], "reisendenTyp": "ERWACHSENER"},
        {"ermaessigungen": ["BAHNCARD50 KLASSE_2"], "reisendenTyp": "ERWACHSENER"},
        {"ermaessigungen": ["KEINE_ERMAESSIGUNG KLASSENLOS"], "reisendenTyp": "FAMILIENKIND", "alter": 8},
    ]


def test_connections_body_all_products() -> None:
    request = ConnectionRequest(origin="a", destination="b", time=datetime(2026, 1, 1, 8, 0))
    body = get_navigator_connections_body(request)
    assert body["reiseHin"]["wunsch"]["verkehrsmittel"] == ["ALL"]
    assert body["reiseHin"]["wunsch"]["zeitWunsch"]["reiseDatum"] == "2026-01-01T08:00:00+01:00"
    assert "context" not in body["reiseHin"]["wunsch"]


def test_reduction_formatting() -> None:
    reduction = Reduction.model_validate({"art": "BAHNCARD25", "klasse": "KLASSE_1"})
    request = ConnectionRequest(
        origin="a",
        destination="b",
        travellers=[Traveller(age=[], numbers=1, traveller_type=TravellerType.ADULT, reductions=[reduction])],
    )
    body = get_navigator_connections_body(request)
    assert body["reisendenProfil"]["reisende"][0]["ermaessigungen"] == ["BAHNCARD25 KLASSE_1"]


def test_parse_locations() -> None:
    locations = parse_navigator_locations(_load("navigator_locations.json"))
    munich = locations[0]
    assert munich.name == "München Hbf"
    assert munich.ext_id == "8000261"
    assert munich.type == "ST"
    assert munich.id.startswith("A=1@O=München Hbf@")
    assert munich.products == ["ICE", "EC_IC", "IR", "REGIONAL", "SBAHN", "BUS", "UBAHN", "TRAM"]
    assert round(munich.lat, 3) == 48.14
    assert round(munich.lon, 3) == 11.559


def test_parse_connections() -> None:
    response = parse_navigator_connection_response(_load("navigator_connections.json"))
    assert response.has_more
    assert response.next_pointer.startswith("3|OF|")

    priced, cancelled, delayed = response.connections

    assert priced.price is not None
    assert priced.price.amount == 79.99
    assert priced.price.currency == "EUR"
    assert priced.direct
    assert not priced.cancelled
    assert priced.planned_departure_time == datetime(2026, 11, 29, 5, 1)
    assert priced.planned_arrival_time == datetime(2026, 11, 29, 6, 53)
    assert priced.connection_time == timedelta(seconds=6720)
    assert priced.segments[0].means_of_transport.name == "RJ 171"
    assert priced.segments[0].means_of_transport.product_type == "ICE"
    assert priced.segments[0].stops[0].name == "Hamburg Hbf"

    assert cancelled.cancelled
    assert cancelled.price is None
    assert cancelled.segments[0].origin_cancelled
    assert cancelled.segments[0].stops[0].is_cancelled

    assert not delayed.cancelled
    assert delayed.changes == 1
    assert delayed.delay_departure == timedelta(minutes=2)
    assert delayed.delay_arrival == timedelta(0)
    assert not delayed.direct
    assert delayed.segments[1].means_of_transport.type == "WALK"
    assert delayed.segments[1].means_of_transport.product_type is None
