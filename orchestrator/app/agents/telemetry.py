"""Telemetry agent: TelemetrySnapshots, Alarms, MaintenanceTickets from data/arol.db.

"""
from app.access import can_access, query_one, query_all
import re
from collections import Counter, defaultdict
from datetime import date, timedelta
from typing import Literal

from langchain_core.messages import HumanMessage, SystemMessage
from pydantic import BaseModel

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

Machine {machine_id} (serial number {serial}):
{data}"""

PERIOD_PROMPT = """Today is {weekday} {today}; yesterday was {yesterday}. Which period of time does the question ask about?
kind:
- none: no period, or now
- last_days: the last N days or weeks; write N in days (a week is 7 days)
- between: from a day to a day, one day, yesterday, a month or a part of it; write first and last, both included
- since: from a day on; write that day in first
- after: after a day; write that day in first
- before: before a day; write that day in last
- until: up to a day, included; write that day in last
Dates as YYYY-MM-DD, exactly the days named in the question."""


class Period(BaseModel):
    kind: Literal["none", "last_days", "between", "since", "after", "before", "until"] = "none"
    days: int | None = None
    first: str | None = None
    last: str | None = None


def pick_period(llm, question: str, machine_id: str) -> tuple[str, str] | None:
    """(first day, last day) the question asks about, or None. The LLM only reads the words; dates and sums are done in the
    code: "how many alarms between July 27 and July 31?" got 11, 12, 16, 17 for 18 (RESULTS.md section 71)."""
    today, day = date.fromisoformat(TODAY), timedelta(days=1)
    yesterday = today - day
    prompt = PERIOD_PROMPT.format(weekday=today.strftime("%A"), today=TODAY, yesterday=yesterday)
    try:
        p = llm.with_structured_output(Period).invoke([SystemMessage(prompt), HumanMessage(question)])
        start, end = date.fromisoformat(first_day_of(machine_id)), yesterday
        if p.kind == "none":
            return None
        if p.kind == "last_days":
            start = today - day * p.days
        if p.kind in ("between", "since", "after"):
            start = date.fromisoformat(p.first) + (day if p.kind == "after" else 0 * day)
        if p.kind in ("between", "before", "until"):
            end = date.fromisoformat(p.last) - (day if p.kind == "before" else 0 * day)
    except (ValueError, TypeError, OverflowError):  # not a date, or not written: answered without it
        return None
    return (start.isoformat(), end.isoformat()) if start <= end else None


def first_day_of(machine_id: str) -> str:
    return query_one("SELECT date(MIN(timestamp)) FROM TelemetrySnapshots WHERE machineId = ?", machine_id)[0]


def context(state) -> tuple[str, list]:
    """Telemetry part of the prompt: rules + data of the machine in the state."""
    machine_id = state["machine_id"]
    # the total of the period last, next to the question: among the alarms it was ignored ("last three weeks not available")
    data = "\n\n".join(part for part in [status_section(machine_id), alarms_section(machine_id), tickets_section(machine_id),
                                          service_hours_section(machine_id), anomalies_section(machine_id),
                                          overhaul_quotes(state), period_line(machine_id, state.get("period"))] if part)
    serial = query_one("SELECT serialNumber FROM Machines WHERE machineId = ?", machine_id)[0]
    return PROMPT.format(today=TODAY, machine_id=machine_id, serial=serial, data=data), []  # no manual page to offer as source


def overhaul_quotes(state) -> str:
    """E8 across domains, only for a user who may see quotes: the overhaul offered for a machine past its threshold
    ("is an overhaul needed? is there a quote?" did not say the threshold was passed, RESULTS.md section 78)."""
    machine_id = state["machine_id"]
    if not can_access(state.get("visibility", ""), "commercial"):
        return ""
    if not query_one("SELECT 1 FROM TelemetrySnapshots WHERE machineId = ? AND healthNote LIKE '%overhaul threshold exceeded%'", machine_id):
        return ""
    rows = query_all(
        "SELECT q.quoteId, r.revisionNumber, r.revisionStatus, l.description FROM QuoteLines l "
        "JOIN QuoteRevisions r ON r.quoteRevisionId = l.quoteRevisionId JOIN Quotes q ON q.quoteId = r.quoteId "
        "WHERE l.machineId = ? AND l.description LIKE '%overhaul%' AND r.revisionNumber = "
        "(SELECT MAX(revisionNumber) FROM QuoteRevisions WHERE quoteId = q.quoteId)", machine_id)
    return ("Overhaul quotes for this machine (commercial data; the user may see it): "
            + ("; ".join(f"{q} rev {n} {st} - {d}" for q, n, st, d in rows) or "none") + ".")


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
    # "how many alarms in July?" got the 30-day total: resolved alarms had no date (RESULTS.md section 70).
    # with the ids: without them the answer made ids out of the codes ("ALM-0034_CAPS_STORAGE_TANK_OVERLOAD")
    first_day = first_day_of(machine_id)
    today = date.fromisoformat(TODAY)
    yesterday, week = (today - timedelta(days=1)).isoformat(), (today - timedelta(days=7)).isoformat()
    by_day = defaultdict(list)
    for day, alarm in query_all("SELECT date(timestamp), alarmId || ' ' || alarmCode || ' ' || alarmStatus FROM Alarms "
                                "WHERE machineId = ? ORDER BY timestamp", machine_id):
        by_day[day].append(alarm)
    per_month = {first_day[:7]: 0, TODAY[:7]: 0}
    for day, alarms in by_day.items():
        per_month[day[:7]] = per_month.get(day[:7], 0) + len(alarms)
    lines.append(f"Alarms per month (data from {first_day}): " + "; ".join(f"{m}: {n}" for m, n in per_month.items())
                 + f". Last 7 days ({week} to {yesterday}): {sum(len(c) for d, c in by_day.items() if d >= week)}.")
    by_day[yesterday]  # yesterday always listed, even with no alarm
    most = max(len(alarms) for alarms in by_day.values())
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
    # last: before the unresolved lines "how many AL024 are unresolved?" got 2 for 1
    # one line per day: in a single line "from 1 to 3 August?" got none for 3. The status at every alarm: without it
    # "which of 13 July are still open?" got one of 7 July; with "2 not resolved" per day all 5 became unresolved
    lines.append(f"Alarms per day, resolved or not (any other day since {first_day}: 0):")
    lines += [f"- {d}{' (yesterday)' if d == yesterday else ''}: {len(alarms)}" + (f" ({', '.join(alarms)})" if alarms else "")
              for d, alarms in sorted(by_day.items())]
    lines.append(f"The most alarms in one day: {most} on "
                 + ", ".join(d for d, alarms in sorted(by_day.items()) if len(alarms) == most) + ".")
    return "\n".join(lines)


def period_line(machine_id: str, period: tuple[str, str] | None) -> str:
    """Alarms and tickets of the days the question asks about (pick_period): total, unresolved, by severity."""
    first_day, yesterday = first_day_of(machine_id), (date.fromisoformat(TODAY) - timedelta(days=1)).isoformat()
    if not period:
        return ""
    # only the days that have data: a period outside them (June, today) is not "0 alarms", nothing is known about it
    if (start := max(period[0], first_day)) > (end := min(period[1], yesterday)):
        return ""
    alarms = query_all("SELECT alarmId, severity, alarmStatus FROM Alarms WHERE machineId = ? AND date(timestamp) BETWEEN ? AND ? "
                       "ORDER BY timestamp", machine_id, start, end)
    days = (date.fromisoformat(end) - date.fromisoformat(start)).days + 1
    # "the first two weeks of July?" got "no data": said that the part with data is the answer
    note = f" The days before {first_day} have no data: give this total and say it starts on {first_day}." if period[0] < first_day else ""
    # "how many alarms before July 20?" (from the first day of data) got "no data" with the details line above (section 76)
    note = note or (f" The data starts on {first_day}: this is the answer." if start == first_day else "")
    # those of the period only: "which of yesterday's are still open?" got all the 11 unresolved ones, "which of July's
    # were critical or high?" missed the resolved High ones (RESULTS.md section 76)
    open_ = [f"{a} ({st})" for a, _, st in alarms if st != "Resolved"]
    by_sev = {sev: [a for a, s, _ in alarms if s == sev] for sev in ("Critical", "High", "Medium", "Low")}
    tickets = query_all("SELECT ticketId, ticketStatus FROM MaintenanceTickets WHERE machineId = ? AND createdDate BETWEEN ? AND ? "
                        "ORDER BY createdDate, ticketId", machine_id, start, end)
    # the details on their own line, the total last: in one long line "how many alarms before July 20?" got "no data"
    details = (f"Alarms and tickets of the period asked, {start} to {end}: "
               + (f"not resolved: {', '.join(open_) or 'none'}; by severity: "
                  + "; ".join(f"{sev}: {', '.join(ids)}" for sev, ids in by_sev.items() if ids) + "; " if alarms else "")
               + f"tickets opened in these days: {', '.join(f'{t} ({st})' for t, st in tickets) or 'none'}.")
    # a period starting before the data: with the details and no word on it, "the first ten days of July?" got "no data"
    if period[0] < first_day:
        details = f"The data starts on {first_day}; there is no data for the days before. " + details
    return details + f"\nTotal of the period asked, {start} to {end} ({days} day{'s' if days > 1 else ''}): {len(alarms)} alarms.{note}"


def anomalies_section(machine_id: str) -> str:
    """Anomalies and performance degradation, computed here against the machine's own history and nominal rate.

    The LLM had only 30-day totals and the last 7 days: "has performance degraded?" got "no specific information",
    "sudden production drops?" got "none", "energy per piece vs the previous weeks?" got "not in the data"
    (RESULTS.md section 79). Other companies' machines are never used as a reference.
    """
    rows = query_all("SELECT timestamp, productionRateBph, temperatureC, energyKwh, alarmCount, healthNote "
                     "FROM TelemetrySnapshots WHERE machineId = ? ORDER BY timestamp", machine_id)
    profile = query_one("SELECT configurationProfile FROM Machines WHERE machineId = ?", machine_id)[0]
    nominal = int(re.search(r"(\d+) bph", profile).group(1))
    last_day = date.fromisoformat(rows[-1][0][:10])
    # 7-day blocks ending with the last day of data, oldest first; the 2 days before the first block are left out
    weeks = []
    for k in range(3, -1, -1):
        end = last_day - timedelta(days=7 * k)
        start = end - timedelta(days=6)
        week = [r for r in rows if start.isoformat() <= r[0][:10] <= end.isoformat()]
        prod = [r for r in week if r[1] > 0]
        pieces = sum(r[1] for r in prod)
        weeks.append({"from": start.isoformat(), "to": end.isoformat(), "hours": len(prod),
                      "bph": sum(r[1] for r in prod) / len(prod) if prod else None,
                      "temp": sum(r[2] for r in prod) / len(prod) if prod else None,
                      "alarms": sum(r[4] for r in week),
                      "kwh": 1000 * sum(r[3] for r in prod) / pieces if pieces else None})
    def show(w):
        if not w["hours"]:
            return f"{w['from']} to {w['to']}: no production, {w['alarms']} alarms"
        return (f"{w['from']} to {w['to']}: {w['hours']} productive hours, {round(w['bph'])} bph ({round(100 * w['bph'] / nominal)}% "
                f"of nominal), {w['temp']:.1f} °C, {w['alarms']} alarms, {w['kwh']:.2f} kWh per 1000 pieces")
    lines = ["Weekly trend (productive hours only): " + "; ".join(show(w) for w in weeks) + "."]
    production_drop = False
    last, before = weeks[-1], [w for w in weeks[:-1] if w["hours"]]
    if last["hours"] and before:
        def avg(key):
            return sum(w[key] * w["hours"] for w in before) / sum(w["hours"] for w in before)
        d_bph, d_temp, d_kwh = 100 * (last["bph"] / avg("bph") - 1), last["temp"] - avg("temp"), 100 * (last["kwh"] / avg("kwh") - 1)
        rate_last = 100 * last["alarms"] / last["hours"]
        rate_before = 100 * sum(w["alarms"] for w in before) / sum(w["hours"] for w in before)
        production_drop = d_bph <= -5
        found = [f for f, bad in ((f"production {d_bph:+.1f}%", production_drop), (f"temperature {d_temp:+.1f} °C", d_temp >= 1),
                                  (f"energy per piece {d_kwh:+.1f}%", d_kwh >= 5),
                                  (f"alarms {rate_last:.1f} per 100 productive hours against {rate_before:.1f}",
                                   rate_last >= 1.5 * rate_before and last["alarms"] >= 5)) if bad]
        lines.append(f"Last 7 days against the weeks before: production {d_bph:+.1f}%, temperature {d_temp:+.1f} °C, energy per "
                     f"piece {d_kwh:+.1f}%, alarms {rate_last:.1f} against {rate_before:.1f} per 100 productive hours. "
                     + (f"Performance degradation: {', '.join(found)}." if found else
                        "Performance degradation: none (production, temperature, energy and alarms are stable)."))
    # single hours far below the machine's usual production (z < -3 on its productive hours)
    prod = [r for r in rows if r[1] > 0]
    mean = sum(r[1] for r in prod) / len(prod)
    sd = (sum((r[1] - mean) ** 2 for r in prod) / len(prod)) ** 0.5
    drops = [r for r in prod if sd and (r[1] - mean) / sd < -3]
    lines.append("Sudden production drops (single hours far below the usual " + f"{round(mean)} bph): "
                 + ("; ".join(f"{r[0]} {r[1]} bph ({round(100 * r[1] / mean)}%), {r[2]} °C - {r[5]}" for r in drops) or "none") + ".")
    # days with many alarms: at least twice the daily average and 4 or more
    per_day = defaultdict(int)
    for r in rows:
        per_day[r[0][:10]] += r[4]
    daily = sum(per_day.values()) / len(per_day)
    busy = [f"{d} ({n})" for d, n in sorted(per_day.items()) if n >= max(4, 2 * daily)]
    lines.append(f"Days with many alarms (average {daily:.1f} a day): " + (", ".join(busy) or "none") + ".")
    # stretches of 3 or more days without production, with their states: "why no production for a week in July?" got
    # "no specific information" (MCH-0005, 2026-07-12 to 2026-07-19 Idle and Stopped)
    days = defaultdict(lambda: [0, Counter()])
    for r in query_all("SELECT date(timestamp), productionRateBph, operationalStatus FROM TelemetrySnapshots WHERE machineId = ? "
                       "ORDER BY timestamp", machine_id):
        days[r[0]][0] += r[1] > 0
        days[r[0]][1][r[2]] += 1
    stretches, current = [], []
    for d in sorted(days):
        if days[d][0] == 0:
            current.append(d)
        else:
            stretches.append(current) if len(current) >= 3 else None
            current = []
    if len(current) >= 3:
        stretches.append(current)
    def states(ds):
        c = sum((days[d][1] for d in ds), Counter())
        return ", ".join(f"{st} {n} h" for st, n in c.most_common())
    lines.append("Stretches of 3 or more days without production: " + ("; ".join(
        f"{ds[0]} to {ds[-1]} ({len(ds)} days: {states(ds)})" for ds in stretches) or "none")
        + ". Idle and Stopped hours are no production planned, not a fault.")
    # production always below nominal in productive hours: not a degradation if it is the same every week
    lines.append(nominal_line(mean, nominal, [w["bph"] for w in weeks if w["hours"]], production_drop))
    return "\n".join(lines)


def nominal_line(mean: float, nominal: int, weekly_bph: list[float], production_drop: bool) -> str:
    """Production against the nominal rate. "Every week the same, not a degradation" only when it is true: written always,
    it contradicted a production drop found just above (RESULTS.md section 80)."""
    line = f"In productive hours the machine makes on average {round(mean)} bph, {round(100 * mean / nominal)}% of its nominal {nominal} bph"
    stable = bool(weekly_bph) and (max(weekly_bph) - min(weekly_bph)) / mean <= 0.05
    if stable and not production_drop:
        return line + ", every week the same: the usual micro-stops, not a degradation."
    return line + ", not the same every week: see the weekly trend above."


def service_hours_section(machine_id: str) -> str:
    """E8: what the data says about the service hours and the overhaul threshold. Its own section after the tickets:
    inside the status section "how many AL024 are unresolved?" got 2 for 1 (RESULTS.md section 78)."""
    hours_all, n = query_one("SELECT COUNT(*), SUM(productionRateBph > 0) FROM TelemetrySnapshots WHERE machineId = ?", machine_id)
    out = []
    # E8. "has it passed a maintenance threshold of the manual?" got "183 productive hours: the 12000 h one not yet reached",
    # and "how many service hours?" got the 720 hours of the data (RESULTS.md section 78)
    delivered = query_one("SELECT deliveryDate FROM Machines WHERE machineId = ?", machine_id)[0]
    out.append(f"Service hours: the data covers only the last 30 days ({hours_all} hours, {n} of them productive). The "
                 f"machine's accumulated service hours since its delivery ({delivered}) are not in the data: never give these "
                 f"30-day hours as its total, never compare them with the hour intervals of the manual.")
    flag = query_one("SELECT COUNT(*), MIN(timestamp), MAX(timestamp) FROM TelemetrySnapshots "
                     "WHERE machineId = ? AND healthNote LIKE '%overhaul threshold exceeded%'", machine_id)
    if flag[0]:
        out.append(f"Overhaul threshold: the note \"overhaul threshold exceeded\" ({flag[0]} hours, from {flag[1]} to {flag[2]}) "
                     f"means that the machine's service hours have passed its overhaul threshold: an overhaul is due, and the "
                     f"head temperature above baseline is the sign of it.")
    else:
        out.append("Overhaul threshold: no note says that this machine has passed it.")
    return "\n".join(out)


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
    # by type with the status: "open overhaul tickets?" listed TCK-0057, remote troubleshooting (RESULTS.md section 78)
    by_type = defaultdict(list)
    for t in tickets:
        by_type[t[2]].append(f"{t[0]} {t[3]}")
    # counted here: "how many tickets were closed or resolved?" got 4, then 5; "which scheduled tickets?" got the open ones
    # (RESULTS.md section 66)
    done = [t[0] for t in tickets if t[3] in ("Closed", "Resolved")]
    return (f"Maintenance tickets: {len(tickets)} ({by_alarm} opened for an alarm, {len(tickets) - by_alarm} not originated "
            f"by an alarm) - " + "; ".join(parts) + ".\n"
            f"Tickets per owner: {per_owner}.\n"
            "Tickets per type: " + "; ".join(f"{k} {len(v)} ({', '.join(v)})" for k, v in sorted(by_type.items(), key=lambda g: -len(g[1]))) + ".\n"
            f"Tickets per status: {grouped(3)}.\n"
            f"Tickets finished (Closed or Resolved): {len(done)}" + (f" ({', '.join(done)})" if done else "") + ".\n"
            f"Tickets still open (not Closed or Resolved): {len(still_open)}" + (" - " + "; ".join(still_open) if still_open else "") + ".")