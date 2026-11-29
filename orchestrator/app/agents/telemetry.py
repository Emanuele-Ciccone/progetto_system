"""Telemetry agent: TelemetrySnapshots, Alarms, MaintenanceTickets from data/arol.db.

"""
from app.access import query_one, query_all
import re
from app.config import TODAY


PROMPT = """You are a monitoring assistant for an AROL capping machine. Today is {today}.
Answer ONLY from the machine data below (last 30 days). If it does not contain the answer, say so.
Production and uptime are 0 when the machine is not producing (Idle, Stopped, Maintenance, Size change): that is NOT a fault.
Problems are shown by alarms, the Alarm status and the health notes.
When you mention an alarm or a ticket, cite its id (format ALM-NNNN, TCK-NNNN).

Machine {machine_id}:
{data}"""

def context(state) -> tuple[str, list]:
    """Telemetry part of the prompt: rules + data of the machine in the state."""
    machine_id = state["machine_id"]
    data = "\n\n".join([status_section(machine_id), alarms_section(machine_id), tickets_section(machine_id)])
    return PROMPT.format(today=TODAY, machine_id=machine_id, data=data), []  # no manual page to offer as source


def status_section(machine_id: str) -> str:
    """Summary of the machine's telemetry, as text for the LLM."""
    lines = []
    last = query_one(
        "SELECT timestamp, operationalStatus, healthNote, temperatureC FROM TelemetrySnapshots "
        "WHERE machineId = ? ORDER BY timestamp DESC LIMIT 1",
        machine_id,
    )
    lines.append(f"Last hour ({last[0]}): {last[1]} - {last[2]}, {last[3]} °C.")
    hours = query_all(
        "SELECT operationalStatus, COUNT(*) FROM TelemetrySnapshots "
        "WHERE machineId = ? GROUP BY operationalStatus ORDER BY 2 DESC",
        machine_id,
    )
    lines.append("Hours per status (last 30 days): " + ", ".join(f"{status}: {count}" for status, count in hours) + ".")
    n, bph, uptime, temp, kwh = query_one(
        "SELECT COUNT(*), AVG(productionRateBph), AVG(uptimePercentage), AVG(temperatureC), SUM(energyKwh) "
        "FROM TelemetrySnapshots WHERE machineId = ? AND productionRateBph > 0",
        machine_id,
    )
    profile = query_one("SELECT configurationProfile FROM Machines WHERE machineId = ?", machine_id)[0]
    nominal = int(re.search(r"(\d+) bph", profile).group(1))
    lines.append(f"Production in the {n} productive hours: average {round(bph)} bph = {round(100 * bph / nominal)}% of nominal {nominal} bph, uptime {round(uptime, 1)}%, {round(temp, 1)} °C, {round(kwh, 1)} kWh.")
    notes = query_all("SELECT healthNote, COUNT(*) FROM TelemetrySnapshots WHERE machineId = ? GROUP BY healthNote ORDER BY 2 DESC", machine_id)
    lines.append("Health notes (hours): " + "; ".join(f"{note}: {count}" for note, count in notes) + ".")
    return "\n".join(lines)

def alarms_section(machine_id: str) -> str:
    """Alarms of the last 30 days, as text for the LLM."""
    lines = []
    by_severity = query_all(
        "SELECT severity, COUNT(*) FROM Alarms "
        "WHERE machineId = ? GROUP BY severity ORDER BY 2 DESC, 1",
        machine_id,
    )
    total = sum(count for severity, count in by_severity)
    if total == 0:
        return "Alarms (last 30 days): none."
    lines.append(f"Alarms (last 30 days): {total} - " + ", ".join(f"{severity}: {count}" for severity, count in by_severity) + ".")
    # ", 1": ties ordered by code, so the text is always the same (tests)
    top_codes = query_all(
        "SELECT alarmCode, COUNT(*) FROM Alarms "
        "WHERE machineId = ? GROUP BY alarmCode ORDER BY 2 DESC, 1 LIMIT 5",
        machine_id,
    )
    lines.append("Top alarm codes: " + ", ".join(f"{code}: {count}" for code, count in top_codes) + ".")
    # alarmId kept: maintenance tickets refer to alarms by id
    open_alarms = query_all(
        "SELECT alarmId, timestamp, alarmCode, severity, alarmStatus FROM Alarms "
        "WHERE machineId = ? AND alarmStatus != 'Resolved' ORDER BY timestamp",
        machine_id,
    )
    if open_alarms:
        lines.append("Unresolved alarms: " + "; ".join(
            f"{alarm_id} {ts} {code} ({severity}, {status})" for alarm_id, ts, code, severity, status in open_alarms
        ) + ".")
    else:
        lines.append("Unresolved alarms: none.")
    return "\n".join(lines)


def tickets_section(machine_id: str) -> str:
    """Maintenance tickets, with the alarm that opened them.

    LEFT JOIN, not JOIN: some tickets have no alarm (scheduled maintenance, overhauls; data dictionary E2)
    and an inner join would drop them silently.
    """
    tickets = query_all(
        "SELECT t.ticketId, t.createdDate, t.ticketType, t.ticketStatus, t.priority, t.ownerRole, t.alarmId, a.alarmCode "
        "FROM MaintenanceTickets t LEFT JOIN Alarms a ON a.alarmId = t.alarmId "
        "WHERE t.machineId = ? ORDER BY t.createdDate, t.ticketId",
        machine_id,
    )
    if not tickets:
        return "Maintenance tickets: none."
    parts = []
    for ticket_id, created, kind, status, priority, owner, alarm_id, code in tickets:
        origin = f"for alarm {alarm_id} {code}" if alarm_id else "not originated by an alarm"
        parts.append(f"{ticket_id} {created} {kind} ({priority}, {status}, {owner}) {origin}")
    return f"Maintenance tickets: {len(tickets)} - " + "; ".join(parts) + "."