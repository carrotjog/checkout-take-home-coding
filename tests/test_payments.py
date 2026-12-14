import json
from datetime import datetime, timezone
from unittest.mock import Mock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from payment_gateway_api.app import create_app
from payment_gateway_api.repository import InMemoryPaymentRepository


@pytest.fixture
def payment():
    now = datetime.now(timezone.utc)
    return {
        "card_number": "2222405343248877",
        "expiry_month": now.month,
        "expiry_year": now.year + 1,
        "currency": "GBP",
        "amount": 1050,
        "cvv": "012",
    }


@pytest.fixture
def gateway():
    calls = []
    replies = []

    def fake_bank_transport(request):
        calls.append(request)
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    app = create_app(httpx.MockTransport(fake_bank_transport))
    with TestClient(app) as client:
        yield client, calls, replies


@pytest.mark.parametrize("authorized, expected", [(True, "Authorized"), (False, "Declined")])
def test_create_and_retrieve_payment_with_mocked_bank(gateway, payment, authorized, expected):
    client, calls, replies = gateway
    replies.append(httpx.Response(200, json={"authorized": authorized, "authorization_code": "bank-id"}))

    response = client.post("/payments", json=payment)

    assert response.status_code == 201
    record = response.json()
    assert record == {
        "id": record["id"],
        "status": expected,
        "card_number_last_four": "8877",
        "expiry_month": payment["expiry_month"],
        "expiry_year": payment["expiry_year"],
        "currency": "GBP",
        "amount": 1050,
    }
    assert client.get(response.headers["Location"]).json() == record
    request, = calls
    assert request.method == "POST"
    assert request.url.path == "/payments"
    assert json.loads(request.content) == {
        "card_number": payment["card_number"],
        "expiry_date": f"{payment['expiry_month']:02d}/{payment['expiry_year']}",
        "currency": "GBP",
        "amount": 1050,
        "cvv": "012",
    }


@pytest.mark.parametrize("card_number", ["01234567890123", "0123456789012345678"])
def test_card_number_at_length_boundary_reaches_bank_unchanged(gateway, payment, card_number):
    client, calls, replies = gateway
    payment["card_number"] = card_number
    replies.append(httpx.Response(200, json={"authorized": True}))

    response = client.post("/payments", json=payment)

    assert response.status_code == 201
    request, = calls
    assert json.loads(request.content)["card_number"] == card_number


def test_payment_logs_share_request_id_without_card_details(gateway, payment, caplog):
    client, _, replies = gateway
    replies.append(httpx.Response(200, json={"authorized": True}))

    with caplog.at_level("INFO", logger="uvicorn.error.payment_gateway"):
        response = client.post("/payments", json=payment)

    request_id = response.headers["X-Request-ID"]
    for event in ("bank_request", "http_request"):
        assert any(f"event={event} request_id={request_id}" in message for message in caplog.messages)
    assert payment["card_number"] not in caplog.text
    assert "cvv" not in caplog.text


@pytest.mark.parametrize("field, value", [
    ("card_number", "1234567890123"),
    ("card_number", "1" * 20),
    ("card_number", "222240534324887x"),
    ("card_number", 2222405343248877),
    ("expiry_month", 0),
    ("expiry_month", 13),
    ("expiry_year", 2000),
    ("currency", "JPY"),
    ("amount", 0),
    ("amount", -1),
    ("amount", True),
    ("amount", "1050"),
    ("amount", 10.5),
    ("cvv", "12"),
    ("cvv", "12345"),
    ("cvv", "x12"),
    ("cvv", 123),
])
def test_invalid_payment_does_not_call_bank(gateway, payment, field, value):
    client, calls, _ = gateway
    payment[field] = value
    response = client.post("/payments", json=payment)
    assert response.status_code == 422
    assert response.json() == {"detail": "Invalid request", "fields": [field]}
    assert calls == []


def test_missing_fields(gateway):
    client, calls, _ = gateway
    response = client.post("/payments", json={})
    assert response.status_code == 422
    assert len(response.json()["fields"]) == 6
    assert calls == []


def test_malformed_json_does_not_call_bank(gateway):
    client, calls, _ = gateway
    response = client.post("/payments", content="{", headers={"Content-Type": "application/json"})

    assert response.status_code == 400
    assert response.json() == {"detail": "Malformed JSON"}
    assert calls == []


def test_expiry_is_valid_through_current_month(gateway, payment, monkeypatch):
    client, calls, replies = gateway
    clock = Mock(wraps=datetime)
    clock.now.return_value = datetime(2030, 1, 15, tzinfo=timezone.utc)
    monkeypatch.setattr("payment_gateway_api.models.datetime", clock)

    replies.append(httpx.Response(200, json={"authorized": True}))
    payment.update(expiry_month=1, expiry_year=2030)
    assert client.post("/payments", json=payment).status_code == 201

    payment.update(expiry_month=12, expiry_year=2029)
    assert client.post("/payments", json=payment).status_code == 422
    assert len(calls) == 1


@pytest.mark.parametrize("reply, status, detail", [
    (httpx.Response(503), 503, "Bank unavailable"),
    (httpx.ConnectError("connection refused"), 503, "Bank unavailable"),
    (httpx.ReadTimeout("bank timed out"), 504, "Bank request timed out"),
    (httpx.Response(400, text="bank error body"), 502, "Unexpected bank response"),
    (httpx.Response(200, text="invalid JSON"), 502, "Unexpected bank response"),
    (httpx.Response(200, json=[]), 502, "Unexpected bank response"),
    (httpx.Response(200, json={"authorized": "false"}), 502, "Unexpected bank response"),
])
def test_upstream_failure_does_not_create_payment(gateway, payment, reply, status, detail):
    client, calls, replies = gateway
    replies.append(reply)
    with patch.object(InMemoryPaymentRepository, "save", autospec=True) as save:
        response = client.post("/payments", json=payment)

    assert response.status_code == status
    assert response.json() == {"detail": detail}
    assert response.headers["X-Request-ID"]
    assert "Location" not in response.headers
    save.assert_not_called()
    assert len(calls) == 1


def test_health_and_invalid_lookup(gateway):
    client, calls, _ = gateway
    assert client.get("/health").json() == {"status": "ok"}
    assert client.get("/payments/invalid").status_code == 422
    assert calls == []


def test_unknown_payment_returns_404(gateway):
    client, calls, _ = gateway

    response = client.get("/payments/00000000-0000-4000-8000-000000000001")

    assert response.status_code == 404
    assert response.json() == {"detail": "Payment not found"}
    assert calls == []
