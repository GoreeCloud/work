// SPDX-License-Identifier: AGPL-3.0-only
const {occurrences} = require('./adapter');
const task={recurrence_type:'daily',recurrence_interval:1};
const date=new Date('2026-12-13T12:00:00Z');
test('bounded valid recurrence',()=>expect(occurrences(task,3,date,'UTC')).toHaveLength(3));
test('rejects oversized count',()=>expect(()=>occurrences(task,101,date,'UTC')).toThrow(RangeError));
test('rejects invalid zone',()=>expect(()=>occurrences(task,2,date,'Invalid/Zone')).toThrow(RangeError));
test('rejects zero interval',()=>expect(()=>occurrences({...task,recurrence_interval:0},2,date,'UTC')).toThrow(RangeError));
test('rejects invalid date',()=>expect(()=>occurrences(task,2,new Date('bad'),'UTC')).toThrow(TypeError));

// Additional validation and local-date contract tests.
test.each([
  {recurrence_type:'weekly',recurrence_weekdays:[7]},
  {recurrence_type:'weekly',recurrence_weekdays:[1,1]},
  {recurrence_type:'weekly',recurrence_weekdays:'[1]'},
  {recurrence_type:'weekly',recurrence_weekday:1,recurrence_weekdays:[2]},
  {recurrence_type:'monthly',recurrence_month_day:32},
  {recurrence_type:'monthly_weekday',recurrence_weekday:1},
  {recurrence_type:'monthly_weekday',recurrence_weekday:1,recurrence_week_of_month:0},
  {due_has_time:'false'},
  {due_date:'2026-02-30'},
  {recurrence_end_date:'2026-12-13T12:00:00'},
  {unexpected:'field'}
])('rejects invalid recurrence schema %o', patch=>expect(()=>occurrences({...task,...patch},2,date,'UTC')).toThrow());
test('date-only local dates across spring DST',()=>{
  const rows=occurrences(task,4,new Date('2026-03-07T05:30:00Z'),'America/New_York');
  expect(rows.map(x=>x.due_date)).toEqual(['2026-03-07','2026-03-08','2026-03-09','2026-03-10']);
});
test('date-only local dates across fall DST',()=>{
  const rows=occurrences(task,4,new Date('2026-10-31T04:30:00Z'),'America/New_York');
  expect(rows.map(x=>x.due_date)).toEqual(['2026-10-31','2026-11-01','2026-11-02','2026-11-03']);
});
test('local end date is inclusive',()=>{
  const rows=occurrences({...task,recurrence_end_date:'2026-12-14'},5,date,'America/Chicago');
  expect(rows.map(x=>x.due_date)).toEqual(['2026-12-13','2026-12-14']);
});
test('timed daily recurrence retains local wall clock through DST',()=>{
  const rows=occurrences({...task,due_has_time:true},3,new Date('2026-03-07T14:00:00Z'),'America/New_York');
  expect(rows.map(x=>x.due_date.toISOString())).toEqual(['2026-03-07T14:00:00.000Z','2026-03-08T13:00:00.000Z','2026-03-09T13:00:00.000Z']);
});
test('rejects inherited fields',()=>expect(()=>occurrences(Object.create(task),2,date,'UTC')).toThrow());
test('does not mutate input',()=>{
  const t=Object.freeze({...task,recurrence_type:'weekly',recurrence_weekdays:Object.freeze([1,3])});
  expect(occurrences(t,3,date,'UTC')).toHaveLength(3);
});
