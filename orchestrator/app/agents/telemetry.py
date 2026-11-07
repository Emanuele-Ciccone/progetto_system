"""Telemetry-Agent: summarizes recent machine data, the LLM turns it into a diagnosis.

Reads the synthetic CSV from `python -m app.gen_telemetry` until AROL's real IoT feed is available.
"""
import csv
from collections import Counter

from langchain_core.messages import SystemMessage

from app.config import TELEMETRY_CSV

# TODO: placeholder limits, replace with real Equatorque specs from AROL
TORQUE_RANGE_NM = (2.0, 4.0)

PROMPT = """You are a diagnostic assistant for AROL capping machines.
Use ONLY the telemetry summary below. Explain the machine health in plain words,
flag anomalies, and suggest the next check. Do not invent values.

{facts}"""


def summarize(machine_id: str, last_n: int = 200) -> str:
    if not TELEMETRY_CSV.exists():
        return "No telemetry available (run `python -m app.gen_telemetry`)."
    with TELEMETRY_CSV.open() as f:
        rows = [r for r in csv.DictReader(f) if r["machine_id"] == machine_id][-last_n:]
    if not rows:
        return f"No telemetry for machine {machine_id}."

    lo, hi = TORQUE_RANGE_NM
    torque = [float(r["torque_nm"]) for r in rows]
    out_of_range = sum(not lo <= t <= hi for t in torque)
    alarms = Counter(r["alarm"] for r in rows if r["alarm"])
    return (
        f"machine {machine_id}, last {len(rows)} caps ({rows[0]['timestamp']} -> {rows[-1]['timestamp']})\n"
        f"torque Nm: mean {sum(torque) / len(torque):.2f}, min {min(torque):.2f}, max {max(torque):.2f}, "
        f"out of range [{lo}-{hi}]: {out_of_range}\n"
        f"speed caps/min (last): {rows[-1]['speed_cpm']}\n"
        f"alarms: {dict(alarms) or 'none'}"
    )


def run(state, llm) -> dict:
    facts = summarize(state["machine_id"])
    reply = llm.invoke([SystemMessage(PROMPT.format(facts=facts)), *state["messages"]])
    return {"messages": [reply]}
