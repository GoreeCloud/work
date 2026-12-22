# SPDX-License-Identifier: AGPL-3.0-only
from django.db import migrations

# Clearing actor_id is the only permitted update, so an account can be forgotten without rewriting history.
# Deletion stays possible for retention.
FORWARD = """
CREATE FUNCTION work_event_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.actor_id IS NULL AND to_jsonb(NEW) - 'actor_id' = to_jsonb(OLD) - 'actor_id' THEN
        RETURN NEW;
    END IF;
    RAISE EXCEPTION 'work events are append-only' USING ERRCODE = 'check_violation';
END $$;
CREATE TRIGGER work_event_append_only BEFORE UPDATE ON work_ledger_workevent
    FOR EACH ROW EXECUTE FUNCTION work_event_append_only();
"""
REVERSE = """
DROP TRIGGER work_event_append_only ON work_ledger_workevent;
DROP FUNCTION work_event_append_only();
"""


class Migration(migrations.Migration):
    dependencies = [("work_ledger", "0002_events_and_outbox")]
    operations = [migrations.RunSQL(FORWARD, REVERSE)]
