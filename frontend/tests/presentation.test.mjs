import test from 'node:test';
import assert from 'node:assert/strict';
import { playbackStatus, timerStatus, moveQueueItem, episodePrimaryAction } from '../src/presentation.ts';
import { libraryKey, loadLibraryPage, validPageOffset } from '../src/library.ts';

const state = (patch = {}) => ({ state:'pause', phase:'episode', current:{completed:0}, timer:{enabled:true,run_active:true,remaining:300,minutes:15}, ...patch });

test('playback status distinguishes unavailable, announcements, download wait and completion', () => {
  assert.equal(playbackStatus(null), 'connecting');
  assert.equal(playbackStatus(state({state:'error',waiting_download:true})), 'error');
  assert.equal(playbackStatus(state({waiting_download:true})), 'waiting');
  assert.equal(playbackStatus(state({phase:'announcement'})), 'announcementPaused');
  assert.equal(playbackStatus(state({phase:'announcement',state:'play'})), 'announcement');
  assert.equal(playbackStatus(state({state:'play',current:{completed:1}})), 'playing');
  assert.equal(playbackStatus(state({current:{completed:1}})), 'finished');
  assert.equal(playbackStatus(state()), 'paused');
  assert.equal(playbackStatus(state({state:'stop',current:null})), 'idle');
});
test('timer status reflects frozen time, expiry and a preset without changing player state', () => {
  assert.equal(timerStatus(null),'off');
  assert.equal(timerStatus(state()),'paused');
  assert.equal(timerStatus(state({state:'play'})),'running');
  assert.equal(timerStatus(state({waiting_download:true})),'waiting');
  assert.equal(timerStatus(state({state:'play',timer:{enabled:true,suspended:true}})),'suspended');
  assert.equal(timerStatus(state({state:'play',phase:'announcement',timer:{enabled:true,run_active:false}})),'afterAnnouncement');
  assert.equal(timerStatus(state({timer:{enabled:true,remaining:0,run_active:false}})),'expired');
  assert.equal(timerStatus(state({timer:{enabled:true,remaining:900,run_active:false}})),'ready');
  assert.equal(timerStatus(state({timer:{enabled:false}})),'off');
});
test('queue drag/drop moves toward the target in both directions and rejects stale IDs', () => {
  const ids = [1,2,3,4];
  assert.deepEqual(moveQueueItem(ids,1,2),[2,1,3,4]);
  assert.deepEqual(moveQueueItem(ids,1,4),[2,3,4,1]);
  assert.deepEqual(moveQueueItem(ids,4,2),[1,4,2,3]);
  assert.deepEqual(ids,[1,2,3,4]);
  for (const [from,to] of [[2,2],[5,1],[1,5]]) assert.equal(moveQueueItem(ids,from,to),null);
});
test('episode action offers download, avoids duplicate pending downloads and labels resume', () => {
  const episode = {source_type:'web',last_started:1,completed:0};
  assert.equal(episodePrimaryAction(episode),'download');
  for(const state of ['running','queued','cancel_requested']) assert.equal(episodePrimaryAction(episode,{state}),'pending');
  for(const state of ['missing','error','deleted','cancelled']) assert.equal(episodePrimaryAction(episode,{state}),'download');
  assert.equal(episodePrimaryAction(episode,{state:'ready'}),'resume');
  assert.equal(episodePrimaryAction({...episode,completed:1},{state:'ready'}),'play');
  assert.equal(episodePrimaryAction({...episode,source_type:'audio'}),'resume');
  assert.equal(episodePrimaryAction({...episode,source_type:'audio',last_started:null}),'play');
});
const query = {query:'',filter:'all',offset:100,feedId:null,language:'de'};
test('library result identity includes search, filter, page, collection and language', () => {
  assert.equal(libraryKey({...query}),libraryKey(query));
  for (const patch of [{query:'x'},{filter:'new'},{offset:50},{feedId:3},{language:'en'}])
    assert.notEqual(libraryKey({...query,...patch}),libraryKey(query));
});
test('last-page deletion returns to the last valid page without modifying requested filters', async () => {
  assert.deepEqual([0,1,50,51,100,101].map(total=>validPageOffset(100,total)),[0,0,0,50,50,100]);
  const offsets=[];
  const request = async path => {
    if(path.startsWith('feeds?')) return [];
    const offset=Number(new URLSearchParams(path.split('?')[1]).get('offset'));
    offsets.push(offset);
    return {items:offset===50?[{id:51}]:[],total:51};
  };
  const page=await loadLibraryPage(request,query,()=>true);
  assert.deepEqual(offsets,[100,50]);assert.equal(page.offset,50);
  assert.deepEqual(page.items,[{id:51}]);assert.equal(page.key,libraryKey({...query,offset:50}));
  assert.equal(query.offset,100);
});
test('obsolete page requests do not start a fallback fetch',async()=>{
  let count=0;
  const page=await loadLibraryPage(async path=>path.startsWith('feeds?')?[]:(count++,{items:[],total:1}),query,()=>false);
  assert.equal(count,1);assert.equal(page.offset,100);
});
