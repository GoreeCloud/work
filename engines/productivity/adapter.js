// SPDX-License-Identifier: AGPL-3.0-only
'use strict';
const recurrence = require('./backend/modules/tasks/recurringTaskService');
const moment = require('moment-timezone');

const types = new Set(['daily','weekly','monthly','monthly_weekday','monthly_last_day']);
const keys = new Set(['recurrence_type','recurrence_interval','recurrence_weekday','recurrence_weekdays','recurrence_month_day','recurrence_week_of_month','recurrence_end_date','due_date','due_has_time']);
function integer(value, min, max, name) {
  if (!Number.isSafeInteger(value) || value < min || value > max) throw new RangeError('invalid '+name);
  return value;
}
function dateValue(value, zone, name, end=false) {
  if (typeof value !== 'string' || value.length > 40) throw new TypeError('invalid '+name);
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) {
    const parsed=moment.tz(value,'YYYY-MM-DD',true,zone);
    if (!parsed.isValid() || parsed.format('YYYY-MM-DD') !== value) throw new TypeError('invalid '+name);
    return (end ? parsed.endOf('day') : parsed.startOf('day')).toISOString();
  }
  if (!/(Z|[+-]\d{2}:\d{2})$/.test(value)) throw new TypeError('timezone offset required for '+name);
  const parsed=moment.parseZone(value,moment.ISO_8601,true);
  if (!parsed.isValid()) throw new TypeError('invalid '+name);
  return parsed.toISOString();
}
function occurrences(task, count, start, timezone) {
  integer(count,1,100,'count');
  if (typeof timezone !== 'string' || timezone.length > 100 || !moment.tz.zone(timezone)) throw new RangeError('invalid timezone');
  if (!(start instanceof Date) || !Number.isFinite(start.getTime())) throw new TypeError('invalid start');
  if (!task || ![Object.prototype,null].includes(Object.getPrototypeOf(task))) throw new TypeError('invalid task');
  for (const name of Object.keys(task)) {
    if (!keys.has(name) || !Object.hasOwn(Object.getOwnPropertyDescriptor(task,name),'value')) throw new TypeError('invalid field '+name);
  }
  const input=Object.assign(Object.create(null),task);
  if (!types.has(input.recurrence_type)) throw new TypeError('invalid recurrence type');
  integer(input.recurrence_interval,1,365,'recurrence interval');
  const has=k=>input[k]!==undefined && input[k]!==null;
  if (has('due_has_time') && typeof input.due_has_time !== 'boolean') throw new TypeError('invalid due_has_time');
  if (has('recurrence_weekday')) integer(input.recurrence_weekday,0,6,'weekday');
  if (has('recurrence_weekdays')) {
    const days=input.recurrence_weekdays;
    if (!Array.isArray(days) || days.length<1 || days.length>7) throw new TypeError('invalid weekdays');
    for (const day of days) integer(day,0,6,'weekday');
    if (new Set(days).size!==days.length || has('recurrence_weekday')) throw new TypeError('ambiguous weekdays');
    input.recurrence_weekdays=[...days];
  }
  if (has('recurrence_month_day')) integer(input.recurrence_month_day,1,31,'month day');
  if (has('recurrence_week_of_month')) integer(input.recurrence_week_of_month,1,5,'week of month');
  const type=input.recurrence_type;
  if (type==='monthly_weekday' && (!has('recurrence_weekday') || !has('recurrence_week_of_month'))) throw new TypeError('monthly weekday requires weekday and ordinal');
  if (type!=='weekly' && has('recurrence_weekdays')) throw new TypeError('weekdays require weekly recurrence');
  if (!['weekly','monthly_weekday'].includes(type) && has('recurrence_weekday')) throw new TypeError('weekday incompatible with recurrence type');
  if (type!=='monthly' && has('recurrence_month_day')) throw new TypeError('month day incompatible with recurrence type');
  if (type!=='monthly_weekday' && has('recurrence_week_of_month')) throw new TypeError('week ordinal incompatible with recurrence type');
  if (has('due_date')) input.due_date=dateValue(input.due_date,timezone,'due date');
  if (has('recurrence_end_date')) input.recurrence_end_date=dateValue(input.recurrence_end_date,timezone,'end date',true);
  // Date-only computations use a stable local noon anchor, avoiding UTC-midnight
  // crossings during ordinary DST transitions. Timed occurrences retain wall time.
  const anchor=input.due_has_time ? new Date(start) : moment(start).tz(timezone).startOf('day').hour(12).toDate();
  const results=recurrence.calculateVirtualOccurrences(input,count,anchor,timezone);
  let previous=-Infinity;
  for (const item of results) {
    const value=item.due_date instanceof Date ? item.due_date.getTime() : moment.tz(item.due_date,'YYYY-MM-DD',true,timezone).valueOf();
    if (!Number.isFinite(value) || value<=previous) throw new RangeError('invalid occurrence sequence');
    previous=value;
  }
  return results;
}
module.exports = { occurrences };
