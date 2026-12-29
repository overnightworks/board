"""The read of the steps that wait on the signed-in person: the current steps of the reports whose listeners name her,
and what those reports say about how much of her steps that is. A person reads a step only through the listeners a
report names, never through the concerned or the asking account, and the answer tells no account and no set of
people."""

import json
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, FastAPI
from pydantic import BaseModel
from webauth.dependencies import current_user
from webauth.ports import AuthenticatedUser

from board.tool_contract import WaitingStep
from board.web.api_prefix import API_PREFIX
from board.web.decisions import CardReaders, LastReport, card_readers, summed

STEPS_PATH = f"{API_PREFIX}steps"


class StepsAnswer(BaseModel):
    """The steps that wait on the person, the longest waiting first, and what her reports say of them, or `never`
    without one that speaks of steps."""

    steps: list[WaitingStep]
    report: LastReport | Literal["never"]


router = APIRouter()


@router.get(STEPS_PATH)
def steps(
    user: Annotated[AuthenticatedUser, Depends(current_user)], readers: Annotated[CardReaders, Depends(card_readers)]
) -> StepsAnswer:
    """The current steps of the reports whose kept listeners name the signed-in person, equal ones once, by the day they
    began to wait and then by repository and item, and what those reports say."""
    reports = readers.reports_listed_to(user.id)
    listed = dict.fromkeys(
        WaitingStep.model_validate_json(json.dumps(step)) for report in reports for step in report.steps or ()
    )
    speaking = [report for report in reports if report.steps is not None]
    return StepsAnswer(
        steps=sorted(listed, key=lambda step: (step.since, step.repository, step.item)),
        report=summed(reports, speaking, readers.now()),
    )


def serve_steps(app: FastAPI) -> None:
    """Adds the steps address. The session gate answers 401 to a call without a session before it runs."""
    app.include_router(router)
