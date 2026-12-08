# Asynchronous AI Processing Platform (UCD Course Project) |  Python, FastAPI, RabbitMQ

An asynchronous microservice architecture for running LLM queries. A FastAPI REST API accepts requests, deducts user credits, queues jobs in RabbitMQ for immediate response, and processes model calls in a background worker with status tracking and automatic credit refunds on failure.

## Architecture

Defined in `docker-compose.yaml`:

- **`query-service`** (FastAPI, port `5003`): Accepts `POST /query` requests, validates the model, deducts credits, persists job state in SQLite, publishes jobs to RabbitMQ (`query_queue`), and serves job status via `GET /query/{qid}`.
- **`worker-service`** (Python RabbitMQ consumer): Consumes queued jobs, marks them `executing`, calls the configured LLM endpoint, saves the response (`executed`), or automatically refunds credits and marks the job `failed` if the model call fails.
- **`user-service`** (FastAPI, port `5001`): Manages users and credit balances (`INITIAL_CREDITS = 5`) in SQLite.
- **`llm-service`** (FastAPI, port `5002`): Stores model metadata (`smol` at cost `1`, `qwen` at cost `2`) and endpoints in SQLite.
- **`rabbitmq`** (`rabbitmq:management-alpine`, port `15672`): Message broker for `query_queue`.

## Running the Project

```bash
docker compose up --build
```

- Query Service: `http://localhost:5003`
- LLM Service: `http://localhost:5002`
- User Service: `http://localhost:5001`
- RabbitMQ Management UI: `http://localhost:15672`

## API Endpoints

### User Service (`:5001`)
- `POST /user` — Create a user (`{"name": "alice"}`), initialized with 5 credits.
- `GET /user/{user_id}` — Get user details and credit balance.
- `POST /user/{user_id}/add_credits` — Add credits (`{"amount": 5}`).
- `POST /user/{user_id}/deduct_credits` — Deduct credits (`{"amount": 1}`).

### LLM Service (`:5002`)
- `GET /llms` — List available models.
- `GET /llm/{shortname}` — Get details for a model (`smol` or `qwen`).

### Query Service (`:5003`)
- `POST /query` — Submit a query (`{"user_id": 1, "model": "smol", "prompt": "Hello!"}`). Returns `{"query_id": "...", "status": "queued"}` immediately.
- `GET /query/{qid}` — Poll job status (`queued`, `executing`, `executed`, `failed`), response, or error.
