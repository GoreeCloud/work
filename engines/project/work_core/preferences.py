# SPDX-License-Identifier: AGPL-3.0-only
"""The setup guide, the tips, a person's own choices, and problem reports. Nothing here changes anyone's access."""
from uuid import UUID, uuid5
from zoneinfo import available_timezones

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .service import _person

GUIDE_STEPS = 4
TIPS = 3
VERSION = "0.1.0"
DETAILS = {"version": 20, "browser": 300, "screen": 20}


@transaction.atomic
def preference(actor):
    from work_ledger.models import Preference
    _person(actor)
    return Preference.objects.get_or_create(user_id=actor.pk)[0]


@transaction.atomic
def change(actor, **values):
    """Save these choices and nothing else."""
    from work_ledger.models import Preference
    found = preference(actor)
    if "time_zone" in values and values["time_zone"] and values["time_zone"] not in available_timezones():
        raise ValidationError("Unknown timezone")
    if "screenshots" in values and values["screenshots"] not in Preference.Screenshots.values:
        raise ValidationError("Unknown choice")
    for name, value in values.items():
        if name not in ("time_zone", "screenshots", "tips_on", "next_tip"):
            raise ValidationError("Unknown choice")
        setattr(found, name, value)
    found.save(update_fields=list(values))
    return found


# The guide

@transaction.atomic
def guide_to(actor, step, project_id=None):
    """Remember the step to go on with. Passing the last one ends the guide."""
    found = preference(actor)
    if type(step) is not int or not 1 <= step <= GUIDE_STEPS + 1:
        raise ValidationError("Unknown step")
    found.guide_step = min(step, GUIDE_STEPS)
    found.guide_project_id = project_id or found.guide_project_id
    if step > GUIDE_STEPS:
        found.guide_step, found.guide_ended_at, found.guide_project_id = 1, found.guide_ended_at or timezone.now(), None
    found.save(update_fields=["guide_step", "guide_ended_at", "guide_project_id"])


# Tips

@transaction.atomic
def tip_seen(actor, number):
    """Go on after this tip. An older page cannot bring a tip back."""
    found = preference(actor)
    if type(number) is not int or not 1 <= number <= TIPS:
        raise ValidationError("Unknown tip")
    if number >= found.next_tip:
        found.next_tip = number + 1
        found.save(update_fields=["next_tip"])


# Problem reports

def checked_report(wrong, before, details):
    """The report exactly as it would be saved, so that the person can look it over first."""
    wrong, before = wrong.strip(), before.strip()
    if not wrong or len(wrong) > 200 or len(before) > 4000 or "\0" in wrong + before:
        raise ValidationError("Invalid report")
    if set(details) - set(DETAILS):
        raise ValidationError("Unknown detail")
    clean = {name: "".join(ch for ch in str(value) if ch.isprintable())[:DETAILS[name]] for name, value in details.items()}
    return {"wrong": wrong, "before": before, "details": {name: value for name, value in clean.items() if value}}


@transaction.atomic
def report(actor, token, wrong, before, details):
    """Keep a report for the person who runs this server. The same page sent twice stays one report."""
    from work_ledger.models import ProblemReport
    _person(actor)
    if not isinstance(token, UUID):
        raise ValidationError("Expected a UUID")
    key = uuid5(token, str(actor.pk))
    return ProblemReport.objects.get_or_create(pk=key, defaults={"user_id": actor.pk, **checked_report(wrong, before, details)})[0]
