// SPDX-License-Identifier: AGPL-3.0-only
'use strict';
const recurrence = require('./backend/modules/tasks/recurringTaskService');
const habits = require('./backend/modules/habits/habitEngine');
const moment = require('moment-timezone');
// Pure, bounded adapter boundary; no database writes.
function occurrences(task, count, start, timezone) {
  if (!Number.isSafeInteger(count) || count < 1 || count > 100) throw new RangeError('count must be 1..100');
  if (!moment.tz.zone(timezone)) throw new RangeError('invalid timezone');
  if (!(start instanceof Date) || !Number.isFinite(start.getTime())) throw new TypeError('invalid start');
  if (!task || !['daily','weekly','monthly','monthly_weekday','monthly_last_day'].includes(task.recurrence_type)) throw new TypeError('invalid recurrence type');
  if (!Number.isSafeInteger(task.recurrence_interval) || task.recurrence_interval < 1 || task.recurrence_interval > 365) throw new RangeError('invalid recurrence interval');
  return recurrence.calculateVirtualOccurrences(task, count, start, timezone);
}
module.exports = { occurrences };
