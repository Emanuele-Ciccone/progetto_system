"""Telemetry agent: TelemetrySnapshots, Alarms, MaintenanceTickets from data/arol.db.

"""
from app.access import query_one, query_all
import re
from collections import Counter, defaultdict
from datetime import date, timedelta

from app.config import TODAY


PROMPT = """You are a monitoring assistant for an AROL capping machine. Today is {today}.
Reply in the same language as the user's question: English question -> English answer, Italian question -> Italian answer.
Answer ONLY from the machine data below (last 30 days). If it does not contain the answer, say so.
Production and uptime are 0 when the machine is not producing (Idle, Stopped, Maintenance, Size change): that is NOT a fault.
Problems are shown by alarms, the Alarm status and the health notes.
When you mention an alarm or a ticket, cite its id (format ALM-NNNN, TCK-NNNN). Alarms (ALM) and maintenance
tickets (TCK) are different things: never call an alarm a ticket. Maintenance tickets are not purchase orders
(ORD, in the commercial data): never present a ticket as an order.
If the question asks whether there are open alarms, say how many alarms are unresolved and list them all, even when
the question is about one problem; then point out the ones related to it. Do not list them for other questions.
"Open" in a question means unresolved, Acknowledged ones included. Only if the question says "not acknowledged" (or
"not taken in charge"), or asks for the acknowledged ones, list just those.
If it asks about open tickets, answer with the "Tickets still open" line, not with the alarms. If it asks about a type of
ticket (for example scheduled maintenance) or a status, answer with the "Tickets per type" or "Tickets per status" line.
A question about now (is it running, stopped, in alarm right now?) is answered first with the "Last hour" line:
unresolved alarms are past alarms not closed yet, not the current state.
For the alarms of a kind or of a part of the machine, look at all the alarm codes of the last 30 days (repeated and
seen once), not only the unresolved ones.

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
    lines.append(f"Production in the {n} productive hours only: average {round(bph)} bph = {round(100 * bph / nominal)}% of nominal {nominal} bph, uptime {round(uptime, 1)}%, {round(temp, 1)} °C.")
    hours_all, kwh_all, uptime_all, temp_all, temp_max, temp_min = query_one(
        "SELECT COUNT(*), SUM(energyKwh), AVG(uptimePercentage), AVG(temperatureC), MAX(temperatureC), MIN(temperatureC) "
        "FROM TelemetrySnapshots WHERE machineId = ?", machine_id)
    # "uptime over the last 30 days?" got 93.5% (productive hours only, E9): give both, each with its meaning (section 29)
    lines.append(f"Uptime over the whole last 30 days ({hours_all} hours, producing or not): {round(uptime_all, 1)}%; "
                 f"uptime in the {n} productive hours only: {round(uptime, 1)}%.")
    # "average temperature of the last month?" got "not in the data": only the productive-hours mean was given (section 44)
    # "the highest temperature?" got the average (section 65)
    lines.append(f"Temperature: average {round(temp_all, 1)} °C over the whole last 30 days, {round(temp, 1)} °C in the "
                 f"{n} productive hours only, {last[3]} °C in the last hour; highest {temp_max} °C, lowest {temp_min} °C.")
    lines.append(f"Energy in the whole last 30 days ({hours_all} hours, producing or not): {round(kwh_all, 1)} kWh "
                 f"({round(kwh, 1)} kWh of them in the productive hours).")
    # "how much did it produce yesterday?" / "energy this week?" had only 30-day totals: one line per day.
    # One snapshot per hour, so the sum of the hourly rates is the number of pieces (about).
    days = query_all(
        "SELECT date(timestamp), SUM(productionRateBph > 0), SUM(productionRateBph), SUM(energyKwh), "
        "SUM(operationalStatus = 'Size change'), SUM(operationalStatus = 'Maintenance'), SUM(operationalStatus = 'Alarm') "
        "FROM TelemetrySnapshots "
        "WHERE machineId = ? GROUP BY 1 ORDER BY 1 DESC LIMIT 7",
        machine_id,
    )
    # "yesterday" marked: "how many pieces yesterday?" got the figure of 2026-08-02 instead of 08-04 (RESULTS.md section 54)
    yesterday = (date.fromisoformat(TODAY) - timedelta(days=1)).isoformat()
    # hours of size change / maintenance / alarm per day: "was there a format change last week?" had no daily status
    def other(sc, mt, al):
        parts = [f"{n} h {name}" for n, name in ((sc, "size change"), (mt, "maintenance"), (al, "alarm")) if n]
        return f" ({', '.join(parts)})" if parts else ""
    lines.append("Last 7 days, per day: " + "; ".join(
        f"{d}{' (yesterday)' if d == yesterday else ''}: {h} productive hours, about {round(p)} pieces, {round(e, 1)} kWh"
        f"{other(sc, mt, al)}" for d, h, p, e, sc, mt, al in days)
        + f". Total of these 7 days: about {round(sum(x[2] for x in days))} pieces, "
        f"{round(sum(x[3] for x in days), 1)} kWh.")
    notes = query_all("SELECT healthNote, COUNT(*) FROM TelemetrySnapshots WHERE machineId = ? GROUP BY healthNote ORDER BY 2 DESC", machine_id)
    lines.append("Health notes (number of past hours with each note in the last 30 days, not the current state): " + "; ".join(f"{note}: {count}" for note, count in notes) + ".")
    return "\n".join(lines)

def alarms_section(machine_id: str) -> str:
    """Alarms of the last 30 days, as text for the LLM."""
    lines = []
    by_severity = query_all(
        "SELECT severity, COUNT(*), SUM(alarmStatus != 'Resolved') FROM Alarms "
        "WHERE machineId = ? GROUP BY severity ORDER BY 2 DESC, 1",
        machine_id,
    )
    total = sum(count for severity, count, _ in by_severity)
    if total == 0:
        return "Alarms (last 30 days): none."
    lines.append(f"Alarms (last 30 days): {total} - " + ", ".join(
        f"{severity}: {count} ({'all resolved' if not open_ else f'{open_} not resolved'})"
        for severity, count, open_ in by_severity) + ".")
    # only unresolved alarms had a timestamp: "the last alarm" was answered with the last unresolved one
    last = query_one("SELECT alarmId, timestamp, alarmCode, severity, alarmStatus FROM Alarms "
                     "WHERE machineId = ? ORDER BY timestamp DESC LIMIT 1", machine_id)
    lines.append("Most recent alarm: {} {} {} ({}, {}).".format(*last))
    # repeated and one-off codes on separate lines: a single "top 5" list mixed 4x and 1x codes and the LLM
    # called one-off alarms "repeated". HAVING filters the groups after GROUP BY.
    # ", 1": ties ordered by code, so the text is always the same (tests)
    repeated = query_all(
        "SELECT alarmCode, COUNT(*) FROM Alarms "
        "WHERE machineId = ? GROUP BY alarmCode HAVING COUNT(*) >= 2 ORDER BY 2 DESC, 1",
        machine_id,
    )
    once = query_all(
        "SELECT alarmCode FROM Alarms WHERE machineId = ? GROUP BY alarmCode HAVING COUNT(*) = 1 ORDER BY 1",
        machine_id,
    )
    # "the most severe alarm?" got "Critical, code not in the data": a resolved critical alarm was listed nowhere by id
    critical = query_all("SELECT alarmId, timestamp, alarmCode, alarmStatus FROM Alarms WHERE machineId = ? "
                         "AND severity = 'Critical' ORDER BY timestamp", machine_id)
    lines.append("Critical alarms (last 30 days): " + ("; ".join(f"{a} {t} {c} ({st})" for a, t, c, st in critical) or "none") + ".")
    lines.append("Repeated alarm codes (2 or more times): "
                 + (", ".join(f"{code}: {count}" for code, count in repeated) or "none") + ".")
    lines.append("Alarm codes seen once: " + (", ".join(code for code, in once) or "none") + ".")
    # alarmId kept: maintenance tickets refer to alarms by id
    open_alarms = query_all(
        "SELECT alarmId, timestamp, alarmCode, severity, alarmStatus FROM Alarms "
        "WHERE machineId = ? AND alarmStatus != 'Resolved' ORDER BY timestamp",
        machine_id,
    )
    if open_alarms:
        # per code: "is one AL086 still open?" listed 3, one of them resolved (RESULTS.md section 62). On its own line, the
        # id and the code apart: "AL024" was mixed up with ALM-0024, an AL086 alarm
        per_code = {}
        for alarm_id, _, code, _, status in open_alarms:
            per_code.setdefault(code, []).append(f"{alarm_id} {status}")
        lines.append("Unresolved alarms per alarm code: "
                     + "; ".join(f"{code}: {len(ids)} ({', '.join(ids)})" for code, ids in sorted(per_code.items()))
                     + ". Any other code: 0.")
        # the count written here: asked "are there open alarms?" the LLM said 13 for 14 (RESULTS.md section 44)
        # counted by status too: "how many acknowledged but not resolved?" got 11 for 9 (RESULTS.md section 58)
        by_status = Counter(a[4] for a in open_alarms)
        lines.append(f"Unresolved alarms: {len(open_alarms)} ("
                     + ", ".join(f"{n} {st}" for st, n in sorted(by_status.items())) + ") - " + "; ".join(
            f"{alarm_id} {ts} {code} ({severity}, {status})" for alarm_id, ts, code, severity, status in open_alarms
        ) + ".")
        # "open and not acknowledged?" got all the 11 unresolved ones. Only the ids: with two full lists the answer
        # counted 2 and listed 4, and made up ids of resolved alarms (RESULTS.md section 66)
        lines.append("Unresolved alarms by status: " + "; ".join(
            f"{st}: " + ", ".join(a[0] for a in open_alarms if a[4] == st) for st in sorted(by_status)) + ".")
        # "which critical alarms are not resolved?" got 2 of 3 (section 66)
        severities = Counter(a[3] for a in open_alarms)
        lines.append("Unresolved alarms by severity: " + "; ".join(
            f"{sev} {n}: " + ", ".join(f"{a[0]} {a[2]}" for a in open_alarms if a[3] == sev)
            for sev, n in severities.items()) + ".")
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
    # "how many tickets are still open?" got "2 open: TCK-0047 in progress; TCK-0033 closed, but..." (RESULTS.md
    # section 40): the open ones counted here (Open, In progress, Waiting for parts = not Closed / Resolved)
    # with the priority: "any critical ticket still open?" got "none" for TCK-0063 (Critical, Open) (RESULTS.md section 54)
    still_open = [f"{t[0]} ({t[3]}, {t[4]} priority, {t[5]}, " + (f"for alarm {t[6]} {t[7]})" if t[6] else "not originated by an alarm)")
                  for t in tickets if t[3] not in ("Closed", "Resolved")]
    # counted here: "how many tickets were opened for an alarm?" got 4 of 5 (RESULTS.md section 48)
    by_alarm = sum(1 for t in tickets if t[6])
    # "how many tickets did the Plant Maintenance Manager follow?" got "3", then "exactly 2" (RESULTS.md section 60)
    owners = defaultdict(list)
    for t in tickets:
        owners[t[5]].append(t[0])
    per_owner = "; ".join(f"{o} {len(ids)} ({', '.join(ids)})" for o, ids in sorted(owners.items(), key=lambda x: -len(x[1])))
    def grouped(column):
        groups = defaultdict(list)
        for t in tickets:
            groups[t[column]].append(t[0])
        return "; ".join(f"{name} {len(ids)} ({', '.join(ids)})" for name, ids in sorted(groups.items(), key=lambda g: -len(g[1])))
    # counted here: "how many tickets were closed or resolved?" got 4, then 5; "which scheduled tickets?" got the open ones
    # (RESULTS.md section 66)
    done = [t[0] for t in tickets if t[3] in ("Closed", "Resolved")]
    return (f"Maintenance tickets: {len(tickets)} ({by_alarm} opened for an alarm, {len(tickets) - by_alarm} not originated "
            f"by an alarm) - " + "; ".join(parts) + ".\n"
            f"Tickets per owner: {per_owner}.\n"
            f"Tickets per type: {grouped(2)}.\n"
            f"Tickets per status: {grouped(3)}.\n"
            f"Tickets finished (Closed or Resolved): {len(done)}" + (f" ({', '.join(done)})" if done else "") + ".\n"
            f"Tickets still open (not Closed or Resolved): {len(still_open)}" + (" - " + "; ".join(still_open) if still_open else "") + ".")