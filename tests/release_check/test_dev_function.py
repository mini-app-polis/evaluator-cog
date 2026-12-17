"""The release check: the development function evaluates one repository.

Run by the pipeline's release-check stage on a push to dev, after verify has
shown development runs this build (mini-app-polis/.github README,
"Release-check stage"), as the development deploy role:

    uv run pytest tests/release_check

It sends the development function one deterministic evaluation, shaped as
the SQS record the queue would deliver, and asks it to run now. That is the
check's one real run: it reads the repository from GitHub and posts its
result to the development API. It is never an LLM evaluation, and the
development function has no Anthropic key, so no paid call is made. Failure
paths stay in the mocked tests under tests/unit and tests/integration.

Outside the release check (no RELEASE_CHECK_FUNCTION_NAME) it skips, and
pyproject's testpaths leave it out of `uv run pytest`.
"""

from __future__ import annotations

import json
import os
import uuid

import pytest
from mini_app_polis.api.contract import EvaluationRepositoryMessage
from mini_app_polis.api.contract.queue import QUEUE_MESSAGE_VERSION

FUNCTION = os.environ.get("RELEASE_CHECK_FUNCTION_NAME", "")

#: A small repository the evaluator reads cleanly, on its dev branch.
REPOSITORY = "identity"

pytestmark = pytest.mark.skipif(
    not FUNCTION,
    reason="Not in a release check: RELEASE_CHECK_FUNCTION_NAME is not set.",
)


def _event(run_id: str) -> dict:
    body = {
        "type": EvaluationRepositoryMessage.message_type(),
        "version": QUEUE_MESSAGE_VERSION,
        "payload": {
            "repo": REPOSITORY,
            "ref": "dev",
            "org": "mini-app-polis",
            "mode": "deterministic",
            "run_id": run_id,
        },
    }
    return {
        "Records": [
            {
                "messageId": run_id,
                "body": json.dumps(body),
                "attributes": {"ApproximateReceiveCount": "1"},
                "eventSource": "aws:sqs",
            }
        ]
    }


def test_the_development_function_evaluates_a_repository() -> None:
    import boto3

    run_id = f"release-check-{uuid.uuid4()}"
    client = boto3.client("lambda", region_name=os.environ.get("AWS_REGION"))
    response = client.invoke(
        FunctionName=FUNCTION,
        InvocationType="RequestResponse",
        Payload=json.dumps(_event(run_id)).encode(),
    )

    assert response["StatusCode"] == 200
    payload = json.loads(response["Payload"].read() or b"{}")
    assert "FunctionError" not in response, payload
    # An empty list is the handler saying the job finished: nothing to
    # redeliver, findings posted.
    assert payload == {"batchItemFailures": []}, payload
