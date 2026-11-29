"""Commercial agent: quotes, revisions, orders from data/arol.db (Quotes, QuoteRevisions, QuoteLines, Orders, OrderLines).

Rules from docs/DATA_DICTIONARY.md §4: always filter by the user's company; current revision = highest
revisionNumber (its status is the quote's status); QuoteLines.price is already net of the discount.
"""
from app.config import TODAY
from app.access import query_all, query_one

PROMPT = """You are a commercial assistant for a customer of AROL capping machines. Today is {today}.
The user is looking at machine {machine_id} (delivered {delivery}). The quotes and orders below cover
all machines of their company: each quote item says which machine it is for.
Answer ONLY from the data below. If it does not contain the answer, say so.
Prices are net: the discount is already applied, never apply it again.
The purchase price of the installed machines is not in the data: say it is not available, never estimate it.
When you mention a quote, revision or order, cite its id (format QTE-YYYY-NNNN rev N, ORD-YYYY-NNNN).

{data}"""

def context(state) -> tuple[str, list]:
    """Commercial part of the prompt: rules + data of the company in the state."""
    company_id = state["company_id"]
    machine_id = state["machine_id"]
    delivery = query_one("SELECT deliveryDate FROM Machines WHERE machineId = ?", machine_id)[0]
    data = "\n\n".join([quotes_section(company_id), quote_lines_section(company_id), orders_section(company_id)])
    return PROMPT.format(today=TODAY, machine_id=machine_id, delivery=delivery, data=data), []  # no manual page to offer as source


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
        lines.append(f"{quote_id} ({currency}, created {created}, valid until {valid_until}): {description}. "f"Status: {quote_state}; {order}.")
        for number, status, issued, discount, summary, total in revs:
            net = f"net total {total:.2f} {currency}" if total is not None else "no lines"
            lines.append(f"  rev {number} {issued} {status}, discount {discount:.0%} (already in the prices), {net}: {summary}")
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
    for quote_id, revision, machine_id, price, description, currency in rows:
        # E1: lines of a new machine not installed yet have no machineId
        target = f"for {machine_id}" if machine_id else "not tied to an installed machine"
        lines.append(f"  {quote_id} rev {revision}: {description} - {price:.2f} {currency}, {target}")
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

    lines = [f"Orders: {len(orders)}"]
    for order_id, quote_id, status, ordered, valid_until, delivery, shipment, currency, revision, total in orders:
        when = f"expected delivery {delivery}" if delivery > TODAY else f"delivery date {delivery} (past)"
        late = f" Ordered after the quote validity ended ({valid_until})." if ordered > valid_until else ""
        lines.append(
            f"{order_id} from {quote_id} rev {revision} (approved, net total {total:.2f} {currency}): "
            f"{status}, ordered {ordered}, {when}, shipment {shipment}; "
            f"order lines: {', '.join(fulfilment.get(order_id, []))}.{late}"
        )
    return "\n".join(lines)