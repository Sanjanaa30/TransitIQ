"""Run one Athena query and wait for its final status."""

import time


def run_query(client, sql: str, result_location: str) -> dict:
    started = client.start_query_execution(
        QueryString=sql, WorkGroup="primary",
        ResultConfiguration={"OutputLocation": result_location},
    )
    query_id = started["QueryExecutionId"]
    for _ in range(60):
        execution = client.get_query_execution(QueryExecutionId=query_id)["QueryExecution"]
        state = execution["Status"]["State"]
        if state == "SUCCEEDED":
            return execution
        if state in {"FAILED", "CANCELLED"}:
            reason = execution["Status"].get("StateChangeReason", "No reason supplied")
            raise RuntimeError(f"Athena {state}: {reason}; query ID {query_id}")
        time.sleep(1)
    raise TimeoutError(f"Athena query is still running; inspect query ID {query_id}")
