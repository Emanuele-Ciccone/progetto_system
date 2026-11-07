"""Business-Agent: orders, quotes, contracts from the corporate DB.

Placeholder until the existing DB is plugged in. Plan: fixed SQL tools
(get_orders, get_contract, get_quote_history) bound to the LLM, no free text-to-SQL.
"""
from langchain_core.messages import AIMessage


def run(state, llm) -> dict:
    return {"messages": [AIMessage(f"Business data for machine {state['machine_id']} is not connected yet.")]}
