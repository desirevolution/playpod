import test from 'node:test';
import assert from 'node:assert/strict';
import { Polling } from '../src/polling.ts';

test('polling slots operate independently and do not duplicate requests', async () => {
  let now=0, release, players=0, downloads=0;
  const polling=new Polling(()=>now);
  const slow=polling.run('downloads',30000,0,async()=>{downloads++;await new Promise(r=>release=r)});
  await polling.run('player',2000,0,async()=>{players++});
  now=2000;
  await polling.run('downloads',30000,0,async()=>{downloads++});
  await polling.run('player',2000,0,async()=>{players++});
  assert.equal(players,2);
  assert.equal(downloads,1);
  release(); await slow;
  now=30000;
  await polling.run('downloads',30000,0,async()=>{downloads++});
  assert.equal(downloads,2);
});
test('failed slots release their lock, force and new command epochs refresh immediately',async()=>{
  let now=0, calls=0;
  const polling=new Polling(()=>now);
  await assert.rejects(polling.run('jobs',30000,0,async()=>{throw new Error('offline')}));
  await polling.run('jobs',30000,0,async()=>{calls++},true);
  await polling.run('jobs',30000,1,async()=>{calls++});
  now=2000;
  await polling.run('jobs',2000,1,async()=>{calls++});
  assert.equal(calls,3);
});
