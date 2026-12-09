# Data dictionary – AROL Q2 dataset

Source: `Project-Q2-DataBase/AROL_Q2_synthetic_fleet_dataset.xlsx`, converted to `data/arol.db`
by `scripts/build_db.py` (one table per sheet, same names, ISO dates as text, empty cells = NULL).
Manuals: `Project-Q2-DataBase/manuals/<serialNumber>_manual_EN.pdf`, one per machine.

**"Today" = 2026-08-05.** Telemetry covers 2026-07-06 00:00 → 2026-08-04 23:00, alarms and tickets the same month.

Numbers below were measured on the DB; rebuild the DB and re-check if the dataset changes.

---

## 1. Relationships

```
Companies ─┬─< Users                       (companyId)  who asks: company + visibility
           ├─< Machines >── MachineModels  (companyId, modelId)
           │      │   └── manual PDF       (serialNumber → <serial>_manual_EN.pdf)
           │      ├─< TelemetrySnapshots   (machineId)           ┐
           │      ├─< Alarms ──< MaintenanceTickets (alarmId, nullable)  ├ operational
           │      └─< MaintenanceTickets   (machineId)           ┘
           └─< Quotes ──< QuoteRevisions ──< QuoteLines >── Machines (machineId, nullable)
                  └──< Orders ──< OrderLines                     commercial
```

`─<` = one-to-many. Nullable FKs: `QuoteLines.machineId`, `MaintenanceTickets.alarmId`.

Access domains (see `API_CONTRACT.md` §1):

| domain | tables | agent | visible to |
|---|---|---|---|
| identity & docs | Machines, MachineModels, manuals | documentation | full, technician, commercial |
| operational | TelemetrySnapshots, Alarms, MaintenanceTickets | telemetry | full, technician |
| commercial | Quotes, QuoteRevisions, QuoteLines, Orders, OrderLines | commercial | full, commercial |

Every user may also read their own `Companies` and `Users` row.

---

## 2. Tables

### Companies — customers
Rows: 5 · Key: `companyId` (`CMP-001`…`CMP-005`) · Used by: access control

| column | example | meaning | notes |
|---|---|---|---|
| companyId | CMP-001 | tenant id | the access boundary, never crossed |
| companyName | Valgrande Bevande S.p.A. | | |
| country, city | Italy, Novara | | |
| sector | Beverage | | Beverage, Mineral Water, Pharmaceutical, Soft Drinks, Spirits |
| currency | EUR | commercial currency | EUR ×4, GBP ×1 (CMP-004). Matches `Quotes.currency` everywhere |
| locale | it-IT | regional format | use to format dates/prices in answers |

⚠️ **CMP-005** (Aguas de Cascais) has 2 users and **no machines**: its users can open no machine page.
It does have one quote (QTE-2026-0010, a new machine enquiry).

### Users — people who chat
Rows: 19 · Key: `userId` (`USR-001`…`USR-019`) · FK: `companyId` → Companies · Used by: access control

| column | example | meaning | notes |
|---|---|---|---|
| userId | USR-012 | | sent by the gateway in every `/chat` call |
| companyId | CMP-003 | | |
| firstName, lastName, email | Joaquin Peralta | | personal data: don't put in logs/prompts without need |
| jobTitle | Maintenance Man | free text | informative only, **not** used for access |
| visibility | technician | access scope | `full` 6, `technician` 9, `commercial` 4 |

Users per company:

| company | full | technician | commercial |
|---|---|---|---|
| CMP-001 | 2 | 3 | 1 |
| CMP-002 | 1 | 2 | 1 |
| CMP-003 | 1 | 2 | 1 |
| CMP-004 | 1 | 2 | **0** |
| CMP-005 | 1 | 0 | 1 |

All users are active accounts.

### MachineModels — model catalogue
Rows: 6 · Key: `modelId` (`MDL-100`…`MDL-600`) · Used by: documentation, telemetry (context)

| column | example | meaning | notes |
|---|---|---|---|
| modelId | MDL-300 | | |
| modelCode | M-EURO-VP-IES | commercial code | |
| description | Closing machine for pre-threaded screw caps… | | |
| primitiveDiameter | 288.0 | carousel pitch diameter, mm | **NULL for MDL-500, MDL-600** (not declared) |
| nominalHeads | 3 | closure heads | 1, 3, 6, 20 |
| containerType, capType | Glass bottles, ROPP | | |
| industrySegment | Pharmaceutical | | Beverage, Pharmaceutical, Spirits |
| notes | …wearing-part kits at 3000/6000/12000/18000 working hours… | free technical text | MDL-300 notes contain maintenance thresholds |

⚠️ Model data is **generic**. Two machines of the same model can differ (MCH-0002 vs MCH-0003, both MDL-200:
10000 vs 6000 bph, 480V vs 220V). Per-machine values come from `Machines.configurationProfile`.

### Machines — installed fleet (central table)
Rows: 8 · Key: `machineId` (`MCH-0001`…`MCH-0008`) · FK: `companyId`, `modelId` · Used by: all agents

| column | example | meaning | notes |
|---|---|---|---|
| machineId | MCH-0004 | | in URL / QR code |
| companyId | CMP-003 | owner | checked against the user's company (403) |
| modelId | MDL-300 | | |
| serialNumber | 17478 | serial, **text** | key to the manual: `17478_manual_EN.pdf`. Some start with a letter (`A2055`) |
| deliveryDate | 2019-07-22 | delivered to customer | 2007–2019; the purchase is **not** in Quotes/Orders |
| plantLocation | Zaragoza Plant 1 - Filling Suite A | plant and line | |
| configurationProfile | IES / 3 heads / 4500 bph / 220V-60Hz / SIMATIC HMI + PROFIBUS | as-built config, `/`-separated | **source of nominal bph, heads, voltage, options**. Field order varies (head type first, options last) |
| plcFamily | SIEMENS-SIMATIC-S7 | control architecture | SIEMENS-SIMATIC-S7, LINE-PLC-INTEGRATED, HARDWIRED-CONTROL-PANEL |
| softwareVersion | 2.3.1 | own control software | **NULL for 7 of 8**: only MCH-0004 has its own software |

Fleet:

| machine | company | model | serial | delivered | nominal bph |
|---|---|---|---|---|---|
| MCH-0001 | CMP-001 | MDL-100 | 15610 | 2016-06-14 | 40000 |
| MCH-0002 | CMP-001 | MDL-200 | 17203 | 2018-10-02 | 10000 |
| MCH-0003 | CMP-001 | MDL-200 | 17579 | 2019-12-05 | 6000 |
| MCH-0004 | CMP-003 | MDL-300 | 17478 | 2019-07-22 | 4500 |
| MCH-0005 | CMP-003 | MDL-400 | A4344 | 2018-05-30 | 1200 |
| MCH-0006 | CMP-004 | MDL-500 | A2064 | 2007-09-18 | 3000 |
| MCH-0007 | CMP-002 | MDL-600 | A2055 | 2007-11-06 | 3000 |
| MCH-0008 | CMP-002 | MDL-600 | A2132 | 2007-11-06 | 3000 |

### TelemetrySnapshots — hourly IoT stream
Rows: 5760 (720 per machine = 30 days × 24 h) · Key: `telemetryId` · FK: `machineId` · Used by: telemetry

| column | example | meaning | notes |
|---|---|---|---|
| timestamp | 2026-07-06T00:00 | start of the hour | ISO, no seconds, no timezone |
| operationalStatus | Running | state in the hour | Running 2592, Idle 1696, Stopped 1360, Maintenance 65, Size change 31, Alarm 16 |
| productionRateBph | 33338 | bottles per hour | **0 when not producing**; never above the machine's nominal bph (verified) |
| uptimePercentage | 91.6 | share of the hour spent producing | **0 when not producing**: measures productive time, not health |
| alarmCount | 0 | alarms raised in that hour | 0–2; agrees with `Alarms` for the same machine and hour (verified, 0 mismatches) |
| temperatureC | 45.6 | operating temperature | ~49 °C running, ~22–25 °C idle/stopped |
| energyKwh | 3.1 | energy in the hour | ~0 when stopped |
| healthNote | Running at nominal conditions | platform annotation | 10 fixed values, see below |

`healthNote` values (count): Idle, machine available 1691 · Running, minor micro-stops recorded 1489 ·
Line stopped - no production planned 1355 · Running at nominal conditions 487 ·
**Head temperature above baseline - overhaul threshold exceeded 440** · Alarm tripped and cleared by the operator 138 ·
Scheduled maintenance in progress 65 · Repeated alarms in the interval - inspection recommended 49 ·
Format changeover in progress 30 · Critical alarm active - production interrupted, operator reset required 16

Only `Running` and `Alarm` hours have production > 0. Productive hours in the 30 days:
MCH-0001 552, 0002 559, 0003 343, 0004 162, 0005 129, 0006 345, 0007 335, 0008 183.

### Alarms — events raised by the monitoring platform
Rows: 260 · Key: `alarmId` · FK: `machineId` · Used by: telemetry, documentation (code lookup)

| column | example | meaning | notes |
|---|---|---|---|
| timestamp | 2026-07-06T14:21 | when raised | 2026-07-06 → 2026-08-04 |
| alarmCode | AL017_LOW_AIR_PRESSURE | `ALnnn_MNEMONIC` | 34 distinct codes, common catalogue; a machine raises only codes its configuration allows |
| severity | High | Critical / High / Medium / Low | set by the platform, **fixed per code** (verified), not from the manual |
| alarmStatus | Open | Open / Acknowledged / Resolved | |

Per machine: MCH-0001 54 (26 codes) · 0002 45 · 0003 15 · 0004 12 · 0005 9 · 0006 34 · **0007 59** (5 open, 9 ack) · **0008 32** (5 open, 6 ack).
Most frequent: AL016_CAPS_CHUTE_FULL 21, AL082_MINIMUM_CAPS_LEVEL 21, AL057_BOTTLE_TOO_HIGH 19, AL017_LOW_AIR_PRESSURE 16.

To explain a code: search its **mnemonic** in the manual of the **machine that raised it**
(e.g. manual 17478 lists MCH-0004's alarms on pp. 86–87; some mnemonics are worded differently in the PDF).

### MaintenanceTickets — service activities
Rows: 65 · Key: `ticketId` · FK: `machineId`, `alarmId` (nullable) · Used by: telemetry

| column | example | meaning | notes |
|---|---|---|---|
| alarmId | ALM-0173 | alarm that originated it | **NULL on 14 tickets** (10 Scheduled maintenance, 2 Overhaul, 1 Size change, 1 Spare parts). When set, always same machine (verified) |
| ticketType | On-site service | | Remote troubleshooting, On-site service, Spare parts request, Scheduled maintenance, Overhaul, Size change assistance |
| ticketStatus | Closed | | Closed 28, Resolved 23, In progress 9, Open 4, Waiting for parts 1 |
| priority | High | | Critical / High / Medium / Low |
| createdDate | 2026-07-07 | date only | 2026-07-07 → 2026-08-05 |
| ownerRole | AROL Technical Service | who handles it | Line Operator, Maintenance Man, Plant Maintenance Manager, AROL Technical Service |

### Quotes — quotation header
Rows: 14 · Key: `quoteId` (`QTE-YYYY-NNNN`) · FK: `companyId` · Used by: commercial

| column | example | meaning | notes |
|---|---|---|---|
| currency | EUR | | same as company currency |
| createdAt | 2025-03-10 | | |
| validUntil | 2025-04-24 | offer validity | compare with "today" and with `Orders.orderDate` |
| description | Scheduled 12000 h closure head overhaul - Novara Bottling Line 3 | scope | some mention service hours (12000 h, 24000 h, 6000 h) |

**No status column**: the state is on the current revision.

### QuoteRevisions — versions of a quote
Rows: 24 · Key: `quoteRevisionId` · FK: `quoteId` · Used by: commercial

| column | example | meaning | notes |
|---|---|---|---|
| revisionNumber | 1 | from 1 | **highest = current**, earlier ones superseded |
| revisionStatus | Approved | lifecycle | Superseded 10, Approved 9, Submitted 2, Draft 1, Expired 1, Rejected 1 |
| issuedAt | 2025-03-28 | | |
| discountRate | 0.05 | fraction (0.05 = 5%) | **already applied** to the line prices |
| changeSummary | Emergency stop circuit revision added, 5% discount applied | what changed | use it to explain "what changed" |

### QuoteLines — items of a revision
Rows: 58 · Key: `quoteLineId` · FK: `quoteRevisionId`, `machineId` (nullable) · Used by: commercial

| column | example | meaning | notes |
|---|---|---|---|
| quoteRevisionId | QREV-0001 | | lines belong to a **revision**, not a quote: no `quoteId` here |
| machineId | MCH-0001 | machine the item is for | **NULL on 5 lines**, all in QTE-2026-0010 (new machine for CMP-005, not installed yet) |
| price | 38400.0 | **net** price | already discounted: 318000 × (1 − 0.04) = 305280 (QTE-2026-0010 rev 1→2) |
| description | PK 314 closure head overhaul kit… | item | |

When set, `machineId` always belongs to the quote's company (verified).

### Orders — confirmed orders
Rows: 8 · Key: `orderId` (`ORD-YYYY-NNNN`) · FK: `quoteId`, `companyId` · Used by: commercial

| column | example | meaning | notes |
|---|---|---|---|
| quoteId | QTE-2025-0001 | originating quote | one order per quote |
| orderStatus | Closed | | Confirmed, In production, Delivered, Closed |
| orderDate | 2025-04-08 | | |
| expectedDeliveryDate | 2025-06-24 | | two still in the future vs today: ORD-2026-0007 (08-12), ORD-2026-0008 (08-24) |
| shipmentStatus | Installed | | In production, Ready for shipment, Delivered, Installed |
| notes | Aftermarket order converted from QTE-2025-0001, revision 2 | | names the revision the order came from |

### OrderLines — fulfilment status only
Rows: 21 · Key: `orderLineId` · FK: `orderId` · Used by: commercial

| column | example | meaning | notes |
|---|---|---|---|
| fulfillmentStatus | Delivered | | Manufacturing, Ready for shipment, Delivered |

**No item, quantity or price.** There is no FK to `QuoteLines`: the order content comes from the lines
of the approved revision. ⚠️ ORD-2025-0004 has 3 order lines but its approved revision has 4 quote lines,
so lines cannot be matched 1:1.

---

## 3. Edge cases

| # | case | where | naive mistake | correct handling |
|---|---|---|---|---|
| E1 | `QuoteLines.machineId` NULL | QLN-0039…0043 (QTE-2026-0010) | `INNER JOIN Machines` drops them | `LEFT JOIN`; label as "not tied to an installed machine" |
| E2 | `MaintenanceTickets.alarmId` NULL | 14 tickets | `INNER JOIN Alarms` drops scheduled maintenance | `LEFT JOIN`; "not originated by an alarm" |
| E3 | `primitiveDiameter` NULL | MDL-500, MDL-600 | answering "0 mm" | "not declared for this model" |
| E4 | company with users, no machines | CMP-005 (USR-018 full, USR-019 commercial) | crash or empty page | gateway shows "no machines"; orchestrator never gets a valid machine (403) |
| E5 | quotes never ordered | QTE-2025-0003 (Rejected), 2025-0006 (Expired), **2025-0008 (Approved, no PO: "Approved by the customer but no purchase order was ever issued")**, 2026-0010 (Submitted), 2026-0013 (Submitted), 2026-0014 (Draft) | inventing a delivery date | "no order exists for this quote" + revision status |
| E6 | order placed after quote expiry | ORD-2026-0007 ordered 2026-05-20, QTE-2026-0011 valid until 2026-05-14 | ignoring it | report the order, flag the expired validity |
| E7 | last revision rejected | QTE-2025-0003 rev 3 Rejected (10% discount, declined on budget) | showing rev 2 or "approved" | current = rev 3, status Rejected |
| E8 | machines past a maintenance threshold | MCH-0007 (286 h) and MCH-0008 (154 h) flagged "Head temperature above baseline - overhaul threshold exceeded"; repeated Overhaul tickets; the 24000 h overhaul offer for these turrets (QTE-2025-0003) was rejected | treating it as normal wear or ignoring it | combine telemetry note + tickets + manual threshold; cross-domain answer only for `full` users |
| E9 | zero production ≠ fault | Idle/Stopped/Maintenance/Size change rows (production 0, uptime 0) | "machine broken, uptime 0%" | only `Alarm`/`Critical` notes indicate a problem |
| E10 | same model, different machine | MCH-0002 vs MCH-0003 (MDL-200) | judging bph against the model | nominal values from `configurationProfile` |
| E11 | machine price not in data | all 8 machines delivered 2007–2019, no purchase quote/order | inventing a price | "purchase price not available"; deliveryDate is available |
| E12 | order lines ≠ quote lines | ORD-2025-0004 (3 vs 4) | pairing lines by position | show quote lines as content, order lines as overall fulfilment |
| E13 | only one machine has software | MCH-0004 = 2.3.1, others NULL | "version unknown/missing" | "no own control software (line PLC / hardwired)" |
| E14 | company without commercial user | CMP-004 | — | nothing to handle, just don't assume every role exists |

Detection queries for the less obvious ones:

```sql
-- E5 quotes without order, with current revision
SELECT q.quoteId, r.revisionNumber, r.revisionStatus
FROM Quotes q
JOIN QuoteRevisions r ON r.quoteId = q.quoteId
 AND r.revisionNumber = (SELECT MAX(revisionNumber) FROM QuoteRevisions WHERE quoteId = q.quoteId)
LEFT JOIN Orders o ON o.quoteId = q.quoteId
WHERE o.orderId IS NULL;

-- E6 orders placed after the quote expired
SELECT o.orderId, o.orderDate, q.validUntil
FROM Orders o JOIN Quotes q USING (quoteId)
WHERE o.orderDate > q.validUntil;

-- E8 machines flagged past an overhaul threshold
SELECT machineId, COUNT(*) AS hours_flagged, MIN(timestamp) AS first_seen
FROM TelemetrySnapshots
WHERE healthNote LIKE '%overhaul threshold exceeded%'
GROUP BY machineId;
```

---

## 4. Query rules for the agents

1. **Always filter by the user's `companyId`** (directly or through `Machines`). Never a query without it.
2. **`LEFT JOIN`** on nullable FKs: `QuoteLines.machineId`, `MaintenanceTickets.alarmId`.
3. **Current revision** = `MAX(revisionNumber)` per quote, whatever its status. Quote status = that revision's status.
4. **Prices**: `QuoteLines.price` is net. Never multiply by `(1 - discountRate)` again. Revision total = `SUM(price)` of its lines.
5. **Order content** = quote lines of the `Approved` revision of `Orders.quoteId`. `OrderLines` only gives fulfilment.
6. **Nominal values** (bph, heads, voltage, options) = parse `Machines.configurationProfile`, not `MachineModels`.
7. **Telemetry health**: ignore production/uptime = 0 when status is Idle/Stopped/Maintenance/Size change.
   Production vs nominal only on `Running` hours.
8. **Dates**: compare as ISO text (`'2026-05-20' > '2026-05-14'` works). "Today" = `'2026-08-05'`.
9. **Serial numbers are text** (`A2055`): never cast to number.
10. **Alarm meaning** comes from the manual of the machine that raised it, searched by mnemonic. Severity comes from `Alarms`.
11. **Read-only**: open the DB with `mode=ro`, parameterised queries only.

---

## 5. Open questions (ask course staff / AROL)

Decided without an answer:

- **Accumulated service hours** (E8): there is no hours column and telemetry covers only 30 days, so the hours
  since delivery are not estimated (an estimate from `deliveryDate` and typical shifts would be our own guess).
  E8 is answered from the evidence in the data: the `healthNote` "overhaul threshold exceeded", the Overhaul
  tickets and, for users who may see quotes, the overhaul quote of the machine. Asked for the total hours, the
  assistant says that they are not in the data and gives the 30-day hours as such
  (`orchestrator/app/agents/telemetry.py`, `service_hours_section`).

Still open:

- **"Approved after its validity had expired"** (dataset README, E5): no approved revision has `issuedAt > validUntil`.
  The closest cases are QTE-2025-0008 (approved, never ordered, within validity) and QTE-2026-0011
  (ordered after expiry, E6). Which one is meant?
- **ORD-2025-0004**: 3 order lines vs 4 quote lines in the approved revision. Intentional?
