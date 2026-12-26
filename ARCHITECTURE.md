# NDR Rescue architecture

A failed delivery creates a non-delivery report (NDR) in the courier’s transport management system (TMS). The app opens a web chat, collects a correction or delivery preference, and asks the customer to confirm it. The TMS owns shipment state. SQLite holds the conversation, the work still owed to the customer and the history an operator can inspect.

## System design

The [Azure demo](https://ndr-rescue-agent.indiasouthcentral.cloudapp.azure.com/) serves the operator console, customer chat and evaluator API from the same origin. To trace a completed case, enter the demo account, filter by **Resolved** and **Address issue**, then open a tracking number. Compare the customer’s confirmation with the individual TMS results in the timeline.

```mermaid
flowchart TB
    Customer["Customer chat"] --> Edge
    Operator["Operations desk"] --> Edge
    Grader["Evaluation client"] --> Edge
    Edge["Caddy · HTTPS"] --> API
    subgraph App["One FastAPI process"]
        API["Jinja pages and JSON endpoints"] --> Chat["Conversation service"]
        API --> Desk["Desk queries and takeover"]
        Desk --> Chat
        Chat --> Reader["Rules and masked interpretation"]
        Reader --> Policy["State table and local validation"]
        Policy --> Replies["Localized reply templates"]
        Policy --> Outbox["Durable write steps"]
        Timer["Background thread"] --> Poller["Pilot brand poller"]
        Poller --> Chat
        Timer --> Chat
        Timer --> Outbox
        Poller --> Client["Rate-limited TMS client"]
        Outbox --> Client
        API -->|AWB lookup| Client
        Chat -->|Pincode lookup| Client
    end
    Reader <-->|Masked message and structured fields| Model["Anthropic API · optional"]
    Client <--> TMS["Courier sandbox"]
    Chat <--> DB[("SQLite · app-data volume")]
    Outbox <--> DB
    Desk --> DB
```

The [Compose deployment](deploy/docker-compose.yml) runs Caddy and a Python 3.12 container on one host. [Caddy](deploy/Caddyfile) terminates HTTPS, limits request bodies to 1 MB and forwards requests to Uvicorn on port 8080. The app mounts its database at `/data/ndr_rescue.db`. The Caddy volume holds certificate data. Both containers use the `unless-stopped` restart policy.

## How a case enters the system

| Entry point | Behavior |
| --- | --- |
| [Poller](app/poller.py) | Reads one page of up to 50 open reports per pass using the configured account. Only named pilot brands qualify. Skips known NDRs and shipments with a recorded opt-out. Restarts from page one after the last page or process restart. |
| [Evaluation API](app/eval_api.py) | With `EVAL_HOOKS_ENABLED=1`, `POST /api/eval/conversations` takes `awb` and `tms_api_key`, looks up the failed delivery and returns a conversation ID and opening messages. `POST /api/eval/conversations/{id}/messages` takes `text` and returns a list of reply objects under `messages`. |
| [Customer page](app/customer.py) | When enabled, the holder of a `/chat/{id}` link can read and answer that conversation. The page displays assistant replies, reminders and human messages. |
| [Desk](app/console.py) | The signed-in operator sees the configured TMS account, filters by status and reason, inspects a delivery timeline and can take over a chat. The console refreshes its live section every ten seconds. |

Polling and evaluation both call [conversation.start](app/conversation.py). The NDR reason and preferred language guide the opener. An unanswered open chat can be reused. After a customer replies, another start can create a separate chat for the same NDR.

## From message to action

1. The customer page and evaluator call `handle_message`. A per-chat lock serializes turns in this process. The service records the incoming message before interpreting it.
2. [The reader](app/reader.py) tries deterministic parsing first. Address-like messages stay local. For uncertain input it sends [masked text](app/mask.py) and a short description of the pending question to the optional [model](app/model.py). The output fields cover intent, day reference, slot and refusal reason. A failed call or exhausted daily budget falls back to the rules. The timeline records the decision path.
3. [The policy table](app/policy.py) maps the current state and intent to a handler. States are `open`, `awaiting_pincode`, `awaiting_confirmation`, `closed` and `opted_out`. Flagging a case for review and assigning it to an operator are independent of that state.
4. Python resolves dates in IST, checks slots and Sunday restrictions, and looks up pincode serviceability. [Templates](app/replies.py) render the proposal in English, Hinglish, Hindi or Tamil. Confirmation rechecks time eligibility. A changed slot needs a fresh read-back.
5. A confirmed proposal produces an address update, re-attempt, prepaid switch, return to origin, or an address update followed by a re-attempt. STOP has a separate immediate opt-out action. During takeover, a human handles ordinary conversation. STOP and recovery of previously confirmed work remain active.

## What happens if a booking succeeds but the response disappears?

```mermaid
sequenceDiagram
    participant C as Customer
    participant A as Conversation service
    participant D as SQLite
    participant T as TMS
    participant W as Background thread
    C->>A: Yes to the proposed slot
    A->>D: Commit pending step, payload and key K
    A->>T: Schedule re-attempt with K
    T->>T: Record booking once
    T--xA: Response lost
    alt Retry succeeds within request budget
        A->>T: Repeat same payload with K
        T-->>A: Original result
        A->>D: Record done and close chat
        A-->>C: Confirm booking
    else Result still unknown
        A->>D: Save promise of confirmation
        A-->>C: Confirmation pending
        W->>D: Read pending step
        W->>T: Retry same payload with K
        T-->>W: Original result
        W->>D: Record result and save late reply
    end
```

[The outbox](app/outbox.py) derives a stable key from tenant, NDR ID, action and sorted JSON payload. The TMS must honor that key on replay. A unique database index prevents competing non-refused operations for the same tenant, NDR and step. Opt-out uses step 0. A combined change sends address as step 1 and re-attempt as step 2, in order. Each step commits independently. A rejected booking can leave the corrected address in place.

The [TMS client](app/tms.py) makes up to five attempts per call with bounded waits. The [limiter](app/limiter.py) allows 25 calls per key per rolling minute against a service limit of 30. List polling uses a lower threshold of 15. A 429 pauses that key. The default evaluator request budget is 50 seconds. An HTTP 200 can carry pending wording while the outbox continues. Late replies appear in chat history. A definitive rejection becomes `refused`. An uncertain step can become `gave_up` after 48 hours and require operator review.

## Data model

An AWB identifies a parcel. A parcel can have several failed attempts. The pair `(tenant, ndr_id)` identifies one attempt across chats, events and write steps. The tenant is derived from the TMS API key. These are logical relationships maintained by the application. [Schema and migrations](app/db.py)

| Table | Identity and contents |
| --- | --- |
| `conversations` | One row per chat ID. Stores parcel and attempt IDs, state, language, proposal fields, masking context, reminder, pending confirmation and takeover markers. |
| `events` | Append-only rows with timestamps, kind and JSON detail. Conversation events carry the chat ID. Write events belong to the NDR. SQLite triggers reject updates and deletes. |
| `outbox` | One row per distinct idempotency key, including step number, payload, status, timestamps and rejection code. |
| `tms_keys` | Recoverable API key per tenant. Cleanup retains keys required by pending work or recently active open chats. The idle window is 48 hours. |
| `sessions` | Hashed console session token, email and expiry. |
| `model_calls` | Daily call count keyed by the date in India. Model use and cost details are recorded as events. |

### What the console measures

[Desk queries](app/desk.py) count distinct started NDRs as **contacted**. Any successful delivery write other than opt-out counts as **resolved**. **Rescued %** divides resolved NDRs without a successful return by all contacted NDRs. **Time to resolve** is the median interval from the first start to the latest successful delivery write. These measure workflow activity. Actual delivery and avoided returns require downstream outcomes.

Two boundaries matter when interpreting the console. A successful address step can count as resolved while the requested re-attempt is still outstanding. The resolved list filter uses closed chat state, so it can disagree with the metric. Also, STOP silences its chat and the poller checks the shipment, but another existing chat for the same shipment can still reply. A shipment-wide check on every outgoing message would close that gap.

## Operating trade-offs

- **Single host.** SQLite uses write-ahead logging and immediate transactions. One process keeps chat locks, in-flight write tracking, the poll cursor and rate limits in memory. Additional replicas would need shared coordination. The named volume survives container replacement. Host loss requires a separate backup and restore plan.
- **One timer.** [The background thread](app/background.py) retries writes, handles late confirmations and reminders, polls one page, removes unused keys and checkpoints SQLite. It waits 30 seconds after each pass. Slow work delays later jobs. By default the assistant sends one reminder after 30 minutes of silence and flags the case after another unanswered interval.
- **Data access.** The app masks prompts and application logs. SQLite retains raw customer text, addresses and recoverable TMS credentials. Restrict access to the volume and backups. Treat chat links as credentials and reserve the demo account for synthetic data.
- **Verification.** `GET /healthz` checks process liveness. Run `pytest -q` for regression and fault tests and `python scripts/tester.py --in-process` for scripted conversations against a simulated TMS. Use the [live tester instructions](README.md#check-a-full-conversation) with a dedicated sandbox tenant to verify deployed write-back. A health response alone cannot establish TMS or model availability.
