# NDR Rescue

A chat assistant for failed deliveries. When a courier cannot deliver a cash-on-delivery order, NDR Rescue messages the customer, sorts out a new delivery in their language, records the result in the courier's system, and shows the operations desk every conversation with a button to take over.

NDR stands for non-delivery report: the record a courier raises when a delivery attempt fails.

## Status

Day 1: project skeleton. The app starts, answers a health check, and runs its tests in CI.

## Run it locally

Needs Python 3.12.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload --port 8080
```

Then open http://localhost:8080. The health check is at http://localhost:8080/healthz.

## Run the tests

```bash
pytest
```

## Run it in a container

```bash
docker build -t ndr-rescue-agent .
docker run --rm -p 8080:8080 ndr-rescue-agent
```

## AI usage log

| Date | What | How AI was used | How it was checked |
|---|---|---|---|
| 21 Dec | Project skeleton: app entry point, health check, tests, Dockerfile, CI workflow | First draft by Claude Code, from my written plan | Tests and the container run locally. I read every file before committing. |
