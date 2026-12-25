# Discovery note: NDR rescue pilot for Dellivery

Sources: the client brief, the kick-off call, the pilot data (2,000 failed-delivery records, 300 sample conversations) and our own probes of the TMS sandbox. NDR is a non-delivery report. RTO is a return to origin.

## Users

- **Customer** whose cash-on-delivery order failed: a short chat in their own language (English, Hinglish, Hindi script or Tamil) that fixes the delivery, and a way to say STOP.
- **NDR desk** (40 people): one screen with every conversation and a button to take one over.
- **Head of last-mile operations:** how many deliveries were rescued and what each one cost.
- **TMS engineer and courier:** no double bookings, 30 calls a minute at most, and the agreed day or address in the courier app before the next run.
- **Brand:** fewer returns at INR 150 to 200 each, and no promise made in its name.

## Today's process

A delivery fails, the courier raises an NDR in the TMS, and the desk phones the customer from a spreadsheet. If the customer answers, the agent agrees a new day, corrects the address, moves the order to prepaid or accepts a return, and enters the result in the TMS.

The desk reaches about 35% of customers, usually after the shipment is already marked for return. So the first problem is time: the instruction has to be in the TMS before the courier gives up on the parcel. Two past incidents set the hard rules. A vendor's retry put one shipment in a courier's run twice, and a desk agent's offer of 10% off was billed back to Dellivery.

## Success metrics

| Client target | How the pilot counts it | Where it can be read |
|---|---|---|
| Contact within 30 minutes of the failed attempt | Attempt time on the TMS record to our first message | Event history, not yet on the console |
| RTO rate on pilot brands from 31% to below 24% | Pilot failed deliveries that end in a return, out of all of them | Real TMS only: the sandbox never delivers or returns |
| Re-attempt success above 70% | Booked re-attempts that end delivered | Real TMS only |
| Median time to resolve under 2 hours | Our first message to the TMS confirming the outcome | Console, now |
| Under INR 10 per rescued shipment | Model, hosting and message fees over rescued shipments | Model cost is saved per call |

The console shows Contacted, Resolved, Rescued and Time to resolve. Rescued counts fixes the customer agreed to and the TMS confirmed: a new day, a corrected address or online payment. A delivered parcel comes later.

Gaps in the client's own numbers:

1. **18% and 31% do not fit together.** If 31% of all COD shipments were returned, at least 31% would have failed, yet the brief says 18%. If 31% is the share of failed deliveries that end in a return, the target means 7 fewer returns per 100 failed deliveries, worth INR 1,050 to 1,400 to the brands. We assume the second reading until the client confirms.
2. **No baseline.** There is no current figure for re-attempt success or time to resolve, and "reach 35%" is not defined. We ask for the last four weeks on the pilot brands.
3. **"Rescued" needs a comparison group.** The desk already saves some deliveries. A random share should stay on the desk's process and be reported side by side.
4. **Which clock.** In the pilot data 45% of attempt times fall between 9 PM and 8 AM, and 401 of 2,000 fall on a Sunday, when the courier does not deliver. "Within 30 minutes" needs agreed messaging hours. As built, the assistant writes at any hour.

## Scope and non-scope

Built: a chat assistant on a WhatsApp-style web page in four languages. After the customer's yes to a read-back it writes a new day and time, a corrected address (pincode checked), online payment or a confirmed return to the TMS, and it writes STOP at once. One reminder, then a flag for the desk. A TMS client with retries, a rate limit, paging and idempotent writes. A desk console with filters, a timeline, takeover and four numbers. Polling for new failed deliveries of named pilot brands.

Left out, with the reason:

- **Real WhatsApp:** needs a business number, approved templates and recorded consent.
- **Voice calls:** a customer who does not reply goes to the desk after one reminder, as the operations head asked.
- **Refunds, discounts, free delivery:** nobody may promise them. The assistant says so in one line.
- **A do-not-contact list by phone number:** STOP is kept per shipment, as the TMS records it. A wider list is a decision for legal.
- **The TMS webhook:** the TMS engineer said it drops events, so we poll.
- **Desk roles, wording per brand, messaging hours, public holidays:** one desk sign-in and one voice in the pilot. The TMS blocks Sundays only.

## Risks

- **A re-attempt booked twice.** Every write is saved first, carries one idempotency key and is sent again until the TMS answers clearly. A test of 500 bookings with lost answers and restarts ends with exactly 500.
- **A wrong action from a misread message.** Nothing is written before the customer's yes to a read-back. Code works out every date and checks every pincode, and the desk can take over.
- **Personal data reaching a language-model provider.** Names, addresses, phone numbers, emails and runs of digits are masked before any model call and in logs.
- **A promise of money, or a message after STOP.** Every reply is fixed text and the model writes none. An opt-out is written at once and nothing can follow it.
- **The 30-minute promise at volume.** A conversation costs up to four TMS calls, so one key carries about 450 to 900 conversations an hour. The list is read 50 at a time every 30 seconds, so 2,000 open records take 20 minutes to sweep. We need the daily count for the pilot brands.

**First week of a real rollout.** Watch daily: contact within 30 minutes, reply rate, resolved share, takeovers, opt-outs, duplicate bookings from the TMS timeline (must be zero), wrong actions in a daily sample the desk checks, and cost per rescued shipment. Hand every write to the desk for approval on any duplicate booking, message after a STOP, promise of money or personal data in a model prompt.
