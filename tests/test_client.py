import pytest
import httpx
import respx
from actorio_cli.client import Client, ApiError

BASE = "https://actorio.example"


def make_client(token="act_t"):
    return Client(base_url=BASE, token=token)


@respx.mock
def test_search_returns_parsed_json():
    respx.get(f"{BASE}/cli/v1/products/search").mock(
        return_value=httpx.Response(200, json={
            "results": [{"id": 1}],
            "pagination": {"page": 1, "per_page": 20, "total": 1, "has_more": False},
        })
    )
    data = make_client().search("products", {"keywords": "lego", "country": "DE"}, page=1)
    assert data["results"] == [{"id": 1}]


@respx.mock
def test_401_raises_api_error():
    respx.get(f"{BASE}/cli/v1/products/search").mock(
        return_value=httpx.Response(401, json={"error": {"code": "unauthorized", "message": "bad"}})
    )
    with pytest.raises(ApiError) as exc:
        make_client().search("products", {}, page=1)
    assert exc.value.code == "unauthorized"
    assert exc.value.status == 401


@respx.mock
def test_device_start_and_poll():
    respx.post(f"{BASE}/cli/v1/auth/device/start").mock(
        return_value=httpx.Response(200, json={
            "device_code": "dc", "user_code": "UC", "verification_url": f"{BASE}/x",
            "expires_in": 600, "interval": 2,
        })
    )
    respx.post(f"{BASE}/cli/v1/auth/device/poll").mock(
        return_value=httpx.Response(200, json={"token": "act_new"})
    )
    c = Client(base_url=BASE, token=None)
    start = c.device_start(label="laptop")
    assert start["user_code"] == "UC"
    assert c.device_poll("dc") == {"token": "act_new"}


@respx.mock
def test_search_passes_bearer_header():
    route = respx.get(f"{BASE}/cli/v1/favorites/search").mock(
        return_value=httpx.Response(200, json={"results": [], "pagination": {"page": 1, "per_page": 20, "total": 0, "has_more": False}})
    )
    make_client("act_xyz").search("favorites", {}, page=1)
    assert route.called
    assert route.calls[0].request.headers["authorization"] == "Bearer act_xyz"


# ---------------------------------------------------------------------------
# Credit header capture — _capture_credits / last_credits.
# ---------------------------------------------------------------------------


@respx.mock
def test_capture_credits_from_headers():
    """X-Credits-* response headers populate last_credits on every call."""
    respx.get(f"{BASE}/cli/v1/usage").mock(
        return_value=httpx.Response(
            200,
            json={"effective_remaining": 500},
            headers={
                "X-Credits-Cost": "0",
                "X-Credits-Remaining": "500",
                "X-Credits-Reset": "2026-06-01",
                "X-Credits-Warning": "Low balance",
            },
        )
    )
    c = make_client()
    c.usage()
    assert c.last_credits == {
        "cost": 0,
        "remaining": 500,
        "reset": "2026-06-01",
        "warning": "Low balance",
    }


@respx.mock
def test_no_credits_headers_leaves_last_credits_unchanged():
    """When the server doesn't send X-Credits headers, last_credits stays None."""
    respx.get(f"{BASE}/cli/v1/usage").mock(
        return_value=httpx.Response(200, json={"effective_remaining": 500})
    )
    c = make_client()
    assert c.last_credits is None
    c.usage()
    assert c.last_credits is None


@respx.mock
def test_partial_credits_headers():
    """Only X-Credits-Cost is required; remaining/reset/warning are optional."""
    respx.get(f"{BASE}/cli/v1/products/search").mock(
        return_value=httpx.Response(
            200,
            json={"results": [], "pagination": {}},
            headers={"X-Credits-Cost": "1"},
        )
    )
    c = make_client()
    c.search("products", {"keywords": "test"}, page=1)
    assert c.last_credits["cost"] == 1
    assert c.last_credits["remaining"] == 0  # default from int()
    assert c.last_credits["reset"] == ""
    assert c.last_credits["warning"] is None


# ---------------------------------------------------------------------------
# purchase_info.
# ---------------------------------------------------------------------------


@respx.mock
def test_purchase_info():
    respx.get(f"{BASE}/cli/v1/credits/purchase-info").mock(
        return_value=httpx.Response(
            200, json={"purchase_url": "https://app.actorio.com/subscriptions/cli_credits/"}
        )
    )
    data = make_client().purchase_info()
    assert "cli_credits" in data["purchase_url"]


# ---------------------------------------------------------------------------
# usage endpoint.
# ---------------------------------------------------------------------------


@respx.mock
def test_usage():
    respx.get(f"{BASE}/cli/v1/usage").mock(
        return_value=httpx.Response(
            200,
            json={
                "monthly_included": 2000,
                "monthly_used": 500,
                "monthly_remaining": 1500,
                "pack_balance": 100,
                "effective_remaining": 1600,
            },
        )
    )
    data = make_client().usage()
    assert data["effective_remaining"] == 1600


@respx.mock
def test_usage_api_error():
    respx.get(f"{BASE}/cli/v1/usage").mock(
        return_value=httpx.Response(401, json={"error": {"code": "unauthorized", "message": "bad token"}})
    )
    with pytest.raises(ApiError) as exc:
        make_client().usage()
    assert exc.value.code == "unauthorized"


# ---------------------------------------------------------------------------
# ApiError string representation.
# ---------------------------------------------------------------------------


def test_api_error_str():
    e = ApiError(code="test_code", message="Something went wrong", status=500)
    assert str(e) == "[test_code] Something went wrong"


# ---------------------------------------------------------------------------
# search — limit/offset vs page pagination.
# ---------------------------------------------------------------------------


@respx.mock
def test_search_limit_offset():
    route = respx.get(f"{BASE}/cli/v1/products/search").mock(
        return_value=httpx.Response(200, json={"results": [], "pagination": {}})
    )
    make_client().search("products", {"keywords": "x"}, limit=50, offset=100)
    assert "limit=50" in str(route.calls[0].request.url)
    assert "offset=100" in str(route.calls[0].request.url)


@respx.mock
def test_search_page_pagination():
    route = respx.get(f"{BASE}/cli/v1/products/search").mock(
        return_value=httpx.Response(200, json={"results": [], "pagination": {}})
    )
    make_client().search("products", {"keywords": "x"}, page=3)
    assert "page=3" in str(route.calls[0].request.url)


@respx.mock
def test_client_no_token_omits_auth_header():
    """When token is None, no Authorization header is sent."""
    route = respx.post(f"{BASE}/cli/v1/auth/device/start").mock(
        return_value=httpx.Response(200, json={"device_code": "x"})
    )
    Client(base_url=BASE, token=None).device_start(label="test")
    assert "authorization" not in route.calls[0].request.headers


@respx.mock
def test_me():
    respx.get(f"{BASE}/cli/v1/me").mock(
        return_value=httpx.Response(200, json={"username": "alice"})
    )
    assert make_client().me() == {"username": "alice"}
