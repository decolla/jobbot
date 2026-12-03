import pytest

from jobbot.geo import normalize_country, places_in, without_places


@pytest.mark.parametrize("location", ["Porto Alegre, RS", "Londrina, PR", "Brasília, DF", "Belo Horizonte"])
def test_brazilian_cities_are_not_mistaken_for_countries(location):
    assert places_in(location) == (set(), False)


def test_brasilia_keeps_the_city_after_removing_places():
    assert without_places("Brasília, Brasil") == "brasilia"


def test_country_only_location_has_nothing_left():
    assert without_places("Remote - Brazil") == ""


def test_latam_does_not_include_north_america():
    countries, _ = places_in("Remote - LATAM")
    assert "BR" in countries and "US" not in countries


def test_americas_includes_north_and_south():
    countries, _ = places_in("Remote (Americas)")
    assert {"BR", "US", "CA"} <= countries


def test_worldwide_is_open_to_any_country():
    assert places_in("Remote, Worldwide") == (set(), True)


def test_normalize_country_accepts_lowercase_code():
    assert normalize_country(" pt ") == "PT"


@pytest.mark.parametrize("location", ["Brazil, United States and Europe", "Brazil only", "Remote in Brazil",
                                      "Brazil or Argentina", "Brasil e Portugal", "Brazil - Hybrid",
                                      "Based in Brazil", "Brasil (Híbrido)", "Brasil | Presencial", "Brasil, todo o país"])
def test_connectors_and_work_modes_are_not_a_city(location):
    assert without_places(location) == ""


@pytest.mark.parametrize("location, city", [("Uberlândia - Híbrido", "uberlandia"),
                                            ("São Paulo e Rio de Janeiro, Brasil", "saopauloriodejaneiro")])
def test_cities_survive_the_cleanup(location, city):
    assert without_places(location) == city
