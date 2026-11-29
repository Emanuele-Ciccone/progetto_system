import sqlite3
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