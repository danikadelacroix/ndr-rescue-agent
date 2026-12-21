# NDR Rescue

A chat assistant for failed deliveries. When a courier cannot deliver a cash-on-delivery order, NDR Rescue messages the customer, sorts out a new delivery in their language, records the result in the courier's system, and shows the operations desk every conversation with a button to take over.

NDR stands for non-delivery report: the record a courier raises when a delivery attempt fails.

## Status

The first end-to-end slice works, in English only: a customer asks for a new delivery day and time, the assistant reads it back, and on "yes" it books the re-attempt in the TMS. Conversations are kept in memory for now.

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

## Settings

Set these as environment variables. `.env.example` lists them.

| Variable | What it does |
|---|---|
| `TMS_BASE_URL` | Base URL of the courier's TMS API. Defaults to the practice sandbox. |
| `EVAL_HOOKS_ENABLED` | Set to `1` to switch on the eval endpoints under `/api/eval`. |
| `TMS_API_KEY` | Read only by `scripts/tester.py`: your own practice TMS key. |

## Check a full conversation

`scripts/tester.py` plays the customer. It creates a fresh failed delivery on the practice TMS, runs one conversation through the eval endpoints, then reads the shipment back and checks what was written.

Start the app with the eval endpoints on:

```bash
EVAL_HOOKS_ENABLED=1 uvicorn app.main:app --port 8080
```

In a second terminal:

```bash
TMS_API_KEY=your-practice-key python scripts/tester.py --app-url http://localhost:8080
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
