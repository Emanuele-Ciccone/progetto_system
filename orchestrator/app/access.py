import re
import sqlite3
from functools import lru_cache

from app.config import DB_PATH

ALLOWED = {
    "full": {"documentation", "telemetry", "commercial"},
    "technician": {"documentation", "telemetry"},
    "commercial": {"documentation", "commercial"},
}
def query_one(sql: str, *params):
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        return con.execute(sql, params).fetchone()
    finally:
        con.close()

def get_user(user_id: str):
    return query_one("SELECT companyId, visibility FROM Users WHERE userId = ?", user_id)

def get_machine(machine_id: str):
    return query_one("SELECT companyId, serialNumber FROM Machines WHERE machineId = ?", machine_id)

def can_access(visibility: str, agent: str) -> bool:
    return agent in ALLOWED.get(visibility, set())

def query_all(sql: str, *params):
    con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
    try:
        return con.execute(sql, params).fetchall()
    finally:
        con.close()


# ids as a user may type them: "MCH-0001", "mch 1", "QTE-2025-1"
PLAIN = re.compile(r"\b(MCH|CMP|USR|ALM|TCK)[-_ ]?0*(\d{1,4})\b", re.IGNORECASE)
DATED = re.compile(r"\b(QTE|ORD)[-_ ]?(\d{4})[-_ ]0*(\d{1,4})\b", re.IGNORECASE)


def id_key(text: str) -> tuple | None:
    if m := DATED.fullmatch(text):
        return m[1].upper(), int(m[2]), int(m[3])
    if m := PLAIN.fullmatch(text):
        return m[1].upper(), int(m[2])
    return None


@lru_cache
def owners() -> tuple[dict, dict]:
    """Who owns what: {id: company} and {serial number or company name, lower case: company}."""
    rows = query_all(
        "SELECT companyId, companyId FROM Companies UNION SELECT userId, companyId FROM Users "
        "UNION SELECT machineId, companyId FROM Machines UNION SELECT quoteId, companyId FROM Quotes "
        "UNION SELECT orderId, companyId FROM Orders "
        "UNION SELECT alarmId, companyId FROM Alarms JOIN Machines USING (machineId) "
        "UNION SELECT ticketId, companyId FROM MaintenanceTickets JOIN Machines USING (machineId)")
    names = {serial.lower(): company for serial, company in query_all("SELECT serialNumber, companyId FROM Machines")}
    for name, company in query_all("SELECT companyName, companyId FROM Companies"):
        names[name.rsplit(" ", 1)[0].lower()] = company  # without "S.p.A.", "Ltd": nobody types it
    return {id_key(i): company for i, company in rows}, names


def names_other_company(text: str, company_id: str) -> bool:
    """True if the text names something that belongs to another company (RESULTS.md section 72).

    Checked in the code: the LLM has only the user's own data, so it answered "no data for MCH-0001", or gave the
    user's own quotes as those of CMP-001. The assignment wants an explicit refusal, never an empty result.
    """
    ids, names = owners()
    # note: a number equal to another machine's serial ("15610 pieces") is refused too; none seen in the questions
    found = [ids.get(id_key(m[0])) for m in (*PLAIN.finditer(text), *DATED.finditer(text))]
    found += [company for name, company in names.items() if re.search(rf"\b{re.escape(name)}\b", text.lower())]
    return any(company and company != company_id for company in found)
