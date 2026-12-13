// SPDX-License-Identifier: AGPL-3.0-only
const {occurrences} = require('./adapter');
const task={recurrence_type:'daily',recurrence_interval:1};
const date=new Date('2026-12-13T12:00:00Z');
test('bounded valid recurrence',()=>expect(occurrences(task,3,date,'UTC')).toHaveLength(3));
test('rejects oversized count',()=>expect(()=>occurrences(task,101,date,'UTC')).toThrow(RangeError));
test('rejects invalid zone',()=>expect(()=>occurrences(task,2,date,'Invalid/Zone')).toThrow(RangeError));
test('rejects zero interval',()=>expect(()=>occurrences({...task,recurrence_interval:0},2,date,'UTC')).toThrow(RangeError));
test('rejects invalid date',()=>expect(()=>occurrences(task,2,new Date('bad'),'UTC')).toThrow(TypeError));
