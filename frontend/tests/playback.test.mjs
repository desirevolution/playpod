import test from 'node:test';
import assert from 'node:assert/strict';
import { MpdController } from '../src/playback.ts';
import { loadLibrary, PAGE_SIZE } from '../src/library.ts';

test('typed MPD commands preserve the v1 REST contract', async () => {
  const calls = [];
  const response = {state: 'play'};
  const mpd = new MpdController(async (...args) => { calls.push(args); return response; });
  const commands = [
    [{kind:'play',timer:'preserve'}, 'playback/play','POST',{timer:'preserve'}],
    [{kind:'toggle',timer:'preserve'}, 'playback/toggle','POST',{timer:'preserve'}],
    [{kind:'next',timer:'default'}, 'playback/next','POST',{timer:'default'}],
    ...['pause','sleep','normal','undo'].map(kind => [{kind},'playback/'+kind,'POST',undefined]),
    [{kind:'playEpisode',episodeId:7},'episodes/play','POST',{episode_id:7}],
    [{kind:'playEpisode',episodeId:7,fromStart:true},'episodes/play','POST',{episode_id:7,from_start:true}],
    [{kind:'random',enabled:true},'playback/random','PUT',{value:true}],
    [{kind:'seek',position:0},'seek','POST',{position_seconds:0}],
    [{kind:'seekBy',offset:-30},'seek','POST',{offset_seconds:-30}],
    [{kind:'volume',value:0},'volume','PUT',{value:0}],
    [{kind:'volumeBy',delta:5},'volume/adjust','POST',{delta:5}],
    [{kind:'timer',minutes:0},'timer','PUT',{minutes:0}],
    [{kind:'extend',minutes:5},'timer/extend','POST',{minutes:5}],
    [{kind:'favorites',enabled:false},'mode','PUT',{favorites_only:false}],
    [{kind:'toggleFavorites'},'mode/toggle','POST',undefined],
    [{kind:'reorder',ids:[2,1],revision:4},'queue/order','PUT',{ids:[2,1],revision:4}],
    [{kind:'clearQueue'},'queue','DELETE',undefined],
    [{kind:'remove',episodeId:7},'queue/7','DELETE',undefined],
    [{kind:'retry',episodeId:7},'queue/7/retry','POST',undefined],
  ];
  for (const [command,...request] of commands) {
    assert.equal(await mpd.execute(command),response);
    assert.deepEqual(calls.pop(),request);
  }
  await mpd.getState();
  assert.deepEqual(calls.pop(),['state']);
  await mpd.enqueue(7);
  assert.deepEqual(calls.pop(),['queue','POST',{episode_id:7}]);
});

test('library requests preserve search, feed, language and pagination parameters', async () => {
  const calls = [];
  const feeds = [{id:1}], items = [{id:5}];
  const result = await loadLibrary(async path => {
    calls.push(path);
    return path.startsWith('feeds?') ? feeds : {items,total:81};
  }, {query:'a & b',filter:'unheard',offset:50,feedId:1,language:'de'});
  assert.deepEqual(result,{feeds,items,total:81});
  const episodes = new URLSearchParams(calls[1].split('?')[1]);
  assert.deepEqual(Object.fromEntries(episodes),{q:'a & b',filter:'unheard',offset:'50',limit:String(PAGE_SIZE),language:'de',feed_id:'1'});
  assert.deepEqual(Object.fromEntries(new URLSearchParams(calls[0].split('?')[1])),{q:'a & b',language:'de'});
});
