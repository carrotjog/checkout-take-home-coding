# Payment Gateway

This FastAPI service implements the [Checkout.com payment gateway exercise](https://github.com/cko-recruitment#assessment).
Merchants can submit card payments with `POST /payments` and retrieve the
recorded authorization or decline with `GET /payments/{payment_id}`. The
gateway validates requests before calling the supplied bank simulator and
keeps payment records in memory with only the last four card digits.

## Project structure

```text
├── payment_gateway_api/
│   ├── app.py          # App setup, lifecycle, logging, and error handlers
│   ├── payments.py     # Payment routes and dependency wiring
│   ├── models.py       # Request validation and response models
│   ├── bank.py         # Bank simulator client and failure classification
│   └── repository.py   # In-memory payment storage
├── tests/              # API tests with a mocked bank transport
├── imposters/          # Supplied bank simulator configuration
├── Dockerfile          # Gateway container image
├── docker-compose.yml  # Runs the gateway and bank simulator together
├── .env.example        # Example bank URL and timeout settings
├── main.py             # Local development entry point
├── Makefile            # Install, run, and test commands
├── pyproject.toml      # Project metadata and dependency declarations
└── poetry.lock         # Locked dependency versions
```

## Run the gateway

With Docker Compose installed, run:

```sh
docker compose up --build
```

The gateway listens on port 8000. Interactive API documentation is at
http://localhost:8000/docs, and `GET /health` checks that the gateway process
can serve requests. The health endpoint is independent of bank availability.

For local development with Python and Poetry 1.8, run `make install`, start the
simulator with `docker compose up -d bank_simulator`, then run `make run`.
Run the test suite with `make test`. Tests use an in-process HTTP transport and
can run independently of Docker.

## Demo

Submit a synthetic payment. Replace the expiry year with a future year if needed.

```sh
curl -i http://localhost:8000/payments \
  -H 'Content-Type: application/json' \
  -d '{"card_number":"2222405343248877","expiry_month":12,"expiry_year":2035,"currency":"GBP","amount":1050,"cvv":"012"}'
```

The gateway responds with HTTP 201 and a `Location: /payments/<id>` header.
A sample response follows.

```json
{
  "id": "527a9142-a3f1-4888-ab5e-e13ce21de398",
  "status": "Authorized",
  "card_number_last_four": "8877",
  "expiry_month": 12,
  "expiry_year": 2035,
  "currency": "GBP",
  "amount": 1050
}
```

Fetch the returned path with `GET` to see the same record. Change the last
card digit to `8` for a decline and to `0` for bank unavailability. Try an
invalid CVV or an unsupported currency to exercise local rejection.

| Operation | Status | Meaning |
| --- | --- | --- |
| Submit | 201 | Bank decision recorded, either authorized or declined |
| Submit | 400 | Malformed JSON, rejected before calling the bank |
| Submit | 422 | Valid JSON that fails payment validation, rejected before calling the bank |
| Submit | 502 | Unexpected upstream status, protocol error, or response body |
| Submit | 503 | Bank unavailable or network connection failed |
| Submit | 504 | Bank HTTP operation timed out |
| Lookup | 200 | Payment found |
| Lookup | 404 | Well-formed ID with no stored payment |
| Lookup | 422 | ID is malformed |

Errors provide a `detail` message. Validation errors also list the recognized
invalid body fields without echoing the submitted values.

## Design considerations and assumptions

- **Payment outcomes.** Authorization and decline both create a retrievable
  payment, so the POST returns `201 Created` for either decision. The response
  body carries the bank decision and the `Location` header identifies the
  record. The gateway rejects invalid input before contacting the bank.
- **Input assumptions.** The supported currencies are GBP, USD, and EUR.
  Amounts are positive JSON integers in minor units. Card numbers and CVVs
  are digit strings so leading zeros survive. Cards remain valid through
  the end of their expiry month in UTC.
- **Code boundaries.** A FastAPI router owns the payment endpoints.
  `BankClient` adapts the request to the simulator's format and classifies
  failures. The API layer maps those failures to public HTTP responses.
  `InMemoryPaymentRepository` owns storage behind save and lookup operations.
  The app shares one HTTP client so bank calls can reuse connections.
- **Storage and card data.** The repository uses a dictionary keyed by
  gateway-generated UUIDs. It stores the fields needed for lookup, including
  only the last four card digits. The full card number and CVV are sent to the
  simulator and omitted from stored records, API responses, and application
  logs. Run one worker and one replica because records are process-local and
  disappear on restart.
- **Bank failures and retries.** Each valid POST makes one bank call and
  creates a record only after a definitive bank decision. A timeout can occur
  after the bank processed the payment. The gateway therefore avoids
  automatic retries, and a repeated POST can initiate another attempt.
  Safe retries would require a bank-supported idempotency guarantee or a way
  to reconcile the original attempt before resubmitting.
- **Observability and verification.** Request and bank logs share a request
  ID and report latency and outcome without logging payment payloads. The
  gateway includes the ID in handled responses as `X-Request-ID`.
  `/health` checks gateway liveness independently of the bank. Automated tests
  exercise the API, repository, and bank adapter with a fake HTTP transport.
  The Compose demo exercises the integration against the supplied simulator.

### Runtime configuration

Set `BANK_BASE_URL` to the simulator origin and `BANK_TIMEOUT_SECONDS` to
the HTTP client timeout in seconds per network operation. The timeout
defaults to three seconds. Compose uses the simulator's internal service
address. Local Python defaults to `http://localhost:8080`. Export environment
variables before launching the gateway locally to override those defaults.
