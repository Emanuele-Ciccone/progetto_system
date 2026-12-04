"""Commercial agent: quotes, revisions, orders from data/arol.db (Quotes, QuoteRevisions, QuoteLines, Orders, OrderLines).

Rules from docs/DATA_DICTIONARY.md §4: always filter by the user's company; current revision = highest
revisionNumber (its status is the quote's status); QuoteLines.price is already net of the discount.
"""
from app.config import TODAY
from app.access import query_all, query_one

PROMPT = """You are a commercial assistant for a customer of AROL capping machines. Today is {today}.
The user is looking at machine {machine_id} (delivered {delivery}). The quotes and orders below cover
all machines of their company, {company}: each quote item says which machine it is for.
If the question asks about other companies, or about all the customers, say that you cannot access their data.
Reply in the same language as the user's question: English question -> English answer, Italian question -> Italian answer.
Answer ONLY from the data below. If it does not contain the answer, say so.
Prices are net: the discount is already applied, never apply it again.
The purchase price of the installed machines themselves is not in the data: if asked, say it is not available,
never estimate it. What the company spent on quotes and orders (parts, services, maintenance) is in the data.
When you mention a quote, revision or order, cite its id exactly as written, with four digits after the year
(QTE-2026-0012 rev 1, ORD-2025-0003).
When you describe a revision, also give its status (for example Approved, Rejected, Expired).
When you mention a quote whose validity has expired, say so.
When the user names a quote by one of its items, give the net total of the quote's current revision and the price
of that item.

{data}"""

def context(state) -> tuple[str, list]:
    """Commercial part of the prompt: rules + data of the company in the state."""
    company_id = state["company_id"]
    machine_id = state["machine_id"]
    delivery = query_one("SELECT deliveryDate FROM Machines WHERE machineId = ?", machine_id)[0]
    data = "\n\n".join([quotes_section(company_id), quote_lines_section(company_id), orders_section(company_id)])
    company = "{} ({})".format(*query_one("SELECT companyName, companyId FROM Companies WHERE companyId = ?", company_id))
    return PROMPT.format(today=TODAY, machine_id=machine_id, delivery=delivery, company=company, data=data), []  # no manual page to offer as source


def quotes_section(company_id: str) -> str:
    """Quotes of the company, every revision with its net total, the current one and the order (if any)."""
    # LEFT JOIN Orders: some quotes never became an order (E5) and must still be listed
    quotes = query_all(
        "SELECT q.quoteId, q.createdAt, q.validUntil, q.currency, q.description, o.orderId "
        "FROM Quotes q LEFT JOIN Orders o ON o.quoteId = q.quoteId "
        "WHERE q.companyId = ? ORDER BY q.createdAt, q.quoteId",
        company_id,
    )
    if not quotes:
        return "Quotes: none."
    # one row per revision; SUM of the (already discounted) line prices = net total of the revision
    revisions = query_all(
        "SELECT r.quoteId, r.revisionNumber, r.revisionStatus, r.issuedAt, r.discountRate, r.changeSummary, SUM(l.price) "
        "FROM QuoteRevisions r JOIN Quotes q ON q.quoteId = r.quoteId "
        "LEFT JOIN QuoteLines l ON l.quoteRevisionId = r.quoteRevisionId "
        "WHERE q.companyId = ? GROUP BY r.quoteRevisionId ORDER BY r.quoteId, r.revisionNumber",
        company_id,
    )
    by_quote = {}
    for quote_id, *rev in revisions:
        by_quote.setdefault(quote_id, []).append(rev)

    lines = [f"Quotes: {len(quotes)}"]
    for quote_id, created, valid_until, currency, description, order_id in quotes:
        revs = by_quote.get(quote_id, [])
        current = revs[-1] if revs else None  # ordered by revisionNumber: last = highest = current
        quote_state = f"current revision {current[0]} {current[1]}" if current else "no revision"
        order = f"order {order_id}" if order_id else "no order exists for this quote"
        # validity compared with today here, as for the order delivery dates: QTE-2026-0013 (valid until 2026-07-30)
        # was offered as "open and valid" on 2026-08-05
        validity = f"valid until {valid_until}" + (", validity expired" if valid_until < TODAY else ", still valid today")
        lines.append(f"{quote_id} ({currency}, created {created}, {validity}): {description}. "f"Status: {quote_state}; {order}.")
        prev = None
        for number, status, issued, discount, summary, total in revs:
            net = f"net total {total:.2f} {currency}" if total is not None else "no lines"
            # the quote id on every revision line: two quotes had a "rev 3" about turrets, and the LLM gave
            # QTE-2025-0003 the 8% discount of QTE-2026-0011 rev 3 (RESULTS.md section 32)
            line = f"  {quote_id} rev {number} {issued} {status}, discount {discount:.0%} (already in the prices), {net}: "
            if prev:
                # what changed, computed here: asked "what changed" the LLM added the summary of the other turret
                # quote. The summary stays inside the changes: with the numbers after it, the answer listed only the
                # numbers and lost "declined by the customer" (RESULTS.md section 37)
                line += f"changes from rev {prev[0]}: {summary}; discount {prev[1]:.0%} -> {discount:.0%}"
                if prev[2] is not None and total is not None:
                    line += f", net total {prev[2]:.2f} -> {total:.2f} {currency}"
            else:
                line += summary
            lines.append(line)
            prev = (number, discount, total)
    # "which is our most expensive quote?" got QTE-2026-0009 (15472.40) instead of QTE-2025-0001 (45837.50): the LLM
    # compares numbers badly, so the order is computed here (RESULTS.md section 40)
    ranked = sorted(((revs[-1][5], q[0], q[3]) for q in quotes if (revs := by_quote.get(q[0])) and revs[-1][5] is not None),
                    reverse=True)
    lines.append("Quotes by net total of their current revision, highest first: "
                 + "; ".join(f"{qid} {total:.2f} {cur}" for total, qid, cur in ranked) + ".")
    # computed too: "which quote had the most revisions?" missed a tie, "the most recent approved quote" got an older one
    # (dates compared by the LLM, RESULTS.md section 50)
    counts = sorted(((len(revs), qid) for qid, revs in by_quote.items()), key=lambda c: (-c[0], c[1]))
    # "which quote is valid until the end of August?" got one of August 2025, expired (RESULTS.md section 52)
    valid = [f"{q[0]} (valid until {q[2]})" for q in quotes if q[2] >= TODAY]
    lines.append("Quotes still valid today: " + ("; ".join(valid) if valid else "none") + ".")
    # "a quote still to be decided?" got "none": QTE-2026-0013 was still Submitted, with its validity expired (section 62)
    waiting = [f"{q[0]} (valid until {q[2]}{', validity expired' if q[2] < TODAY else ''})" for q in quotes
               if (revs := by_quote.get(q[0])) and revs[-1][1] == "Submitted"]
    lines.append("Quotes waiting for the customer's decision (current revision Submitted): " + ("; ".join(waiting) or "none") + ".")
    # "the highest discount we got?" got "not available" (RESULTS.md section 56)
    discounts = sorted(((rev[3], qid, rev[0]) for qid, revs in by_quote.items() for rev in revs if rev[3]), reverse=True)
    # the money too: "how much did the discount save?" got only the percentage. The prices are already discounted, so the
    # saving is net / (1 - discount) * discount (RESULTS.md section 67)
    def saving(qid, number):
        rev = next(r for r in by_quote[qid] if r[0] == number)
        cur = next(q[3] for q in quotes if q[0] == qid)
        return f", worth {rev[5] / (1 - rev[3]) * rev[3]:.2f} {cur}" if rev[5] is not None else ""
    lines.append("Revisions with a discount, highest first: "
                 + ("; ".join(f"{qid} rev {n} {d:.0%}{saving(qid, n)}" for d, qid, n in discounts) if discounts else "none") + ".")
    lines.append("Number of revisions per quote, most first: " + "; ".join(f"{qid} {n}" for n, qid in counts) + ".")
    latest = {}
    for qid, revs in by_quote.items():
        for number, status, issued, *_ in revs:
            if status not in latest or issued > latest[status][0]:
                latest[status] = (issued, qid, number)
    lines.append("Most recent revision with each status (by issue date): "
                 + "; ".join(f"{st}: {qid} rev {n} ({d})" for st, (d, qid, n) in sorted(latest.items())) + ".")
    return "\n".join(lines)


def quote_lines_section(company_id: str) -> str:
    """Items of the CURRENT revision of each quote (net prices, discount already applied)."""
    rows = query_all(
        "SELECT r.quoteId, r.revisionNumber, l.machineId, l.price, l.description, q.currency "
        "FROM QuoteLines l "
        "JOIN QuoteRevisions r ON r.quoteRevisionId = l.quoteRevisionId "
        "JOIN Quotes q ON q.quoteId = r.quoteId "
        "WHERE q.companyId = ? "
        # current revision = highest revisionNumber of the same quote
        "AND r.revisionNumber = (SELECT MAX(revisionNumber) FROM QuoteRevisions WHERE quoteId = r.quoteId) "
        "ORDER BY r.quoteId, l.quoteLineId",
        company_id,
    )
    if not rows:
        return "Quote items: none."
    lines = ["Items of the current revision of each quote (net prices):"]
    totals = {}
    for quote_id, _, _, price, _, _ in rows:
        n, t = totals.get(quote_id, (0, 0.0))
        totals[quote_id] = (n + 1, t + price)
    for quote_id, revision, machine_id, price, description, currency in rows:
        # E1: lines of a new machine not installed yet have no machineId
        target = f"for {machine_id}" if machine_id else "not tied to an installed machine"
        # the quote total on every item: "what does the HMI upgrade quote cost?" got only the item price (section 44)
        n, total = totals[quote_id]
        lines.append(f"  {quote_id} rev {revision}: {description} - {price:.2f} {currency}, {target} "
                     f"(the quote has {n} item(s), net total {total:.2f} {currency})")
    return "\n".join(lines)

def orders_section(company_id: str) -> str:
    """Orders: status, delivery vs today, approved revision (= content), fulfilment of the order lines."""
    # content of an order = lines of the Approved revision of its quote (OrderLines has no items)
    orders = query_all(
        "SELECT o.orderId, o.quoteId, o.orderStatus, o.orderDate, q.validUntil, o.expectedDeliveryDate, "
        "o.shipmentStatus, o.currency, r.revisionNumber, SUM(l.price) "
        "FROM Orders o "
        "JOIN Quotes q ON q.quoteId = o.quoteId "
        "LEFT JOIN QuoteRevisions r ON r.quoteId = o.quoteId AND r.revisionStatus = 'Approved' "
        "LEFT JOIN QuoteLines l ON l.quoteRevisionId = r.quoteRevisionId "
        "WHERE o.companyId = ? GROUP BY o.orderId ORDER BY o.orderDate, o.orderId",
        company_id,
    )
    if not orders:
        return "Orders: none."
    # order lines only give overall fulfilment: never pair them with quote lines (E12)
    fulfilment = {}
    for order_id, status, count in query_all(
        "SELECT l.orderId, l.fulfillmentStatus, COUNT(*) "
        "FROM OrderLines l JOIN Orders o ON o.orderId = l.orderId "
        "WHERE o.companyId = ? GROUP BY l.orderId, l.fulfillmentStatus ORDER BY 1, 2",
        company_id,
    ):
        fulfilment.setdefault(order_id, []).append(f"{status} {count}")

    # "how much did maintenance cost last year?" got the purchase-price sentence (RESULTS.md section 40): totals per
    # year of the order date, computed here
    years = {}
    for o in orders:
        y = years.setdefault((o[3][:4], o[7]), [0, 0.0])
        y[0] += 1
        y[1] += o[9] or 0
    lines = [f"Orders: {len(orders)}. Per year of the order date: "
             + "; ".join(f"{y}: {n} order(s), net total {t:.2f} {cur}" for (y, cur), (n, t) in sorted(years.items())) + "."]
    # "how many orders and how many delivered?" listed the delivered lines and no longer said 3 of 3 (RESULTS.md section 62)
    done = [o[0] for o in orders if o[6] in ("Delivered", "Installed")]
    lines.append(f"Orders delivered or installed: {len(done)} of {len(orders)}" + (f" ({', '.join(done)})" if done else "") + ".")
    for order_id, quote_id, status, ordered, valid_until, delivery, shipment, currency, revision, total in orders:
        when = f"expected delivery {delivery}" if delivery > TODAY else f"delivery date {delivery} (past)"
        late = f" Ordered after the quote validity ended ({valid_until})." if ordered > valid_until else ""
        lines.append(
            f"{order_id} from {quote_id} rev {revision} (approved, net total {total:.2f} {currency}): "
            f"{status}, ordered {ordered}, {when}, shipment {shipment}; "
            f"order lines: {', '.join(fulfilment.get(order_id, []))}.{late}"
        )
    return "\n".join(lines)