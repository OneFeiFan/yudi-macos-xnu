const assert = require('node:assert/strict');
const channel = require('../magisk/webroot/channel.js');
const rev = 'b'.repeat(40);
const release = (tag, prerelease = false, sha = rev) => ({
  tag_name:tag, prerelease, published_at:'2026-12-12T02:04:06Z',
  assets:['yudi-macos-magisk.zip','yudi-install-kit.zip','yudi-runtime-26B123-'+sha+'.json',
    ...['host','modules','guest','network','kernel','anland','components','installer'].map(k=>'yudi-'+k+'.zip')].map(name => ({name,size:420,state:'uploaded'}))
});
const stable = release('runtime-v1.2.3'), beta = release('runtime-v1.3.0-beta.1',true,'c'.repeat(40));
assert.equal(channel([],false).kind,'none');
assert.equal(channel([{tag_name:'v2026.12.9',assets:[]}],false).kind,'none');
assert.equal(channel([{...stable,draft:true}],false).kind,'none');
assert.equal(channel([beta],false).kind,'none');
assert.equal(channel([beta,stable],true,rev).kind,'new');
assert.equal(channel([beta,stable],false,rev).kind,'current');
assert.equal(channel([stable],false,'').kind,'compare');
assert.equal(channel([release('runtime-v1.2.3 && bogus')],false).kind,'none');
assert.equal(channel([{...stable,assets:stable.assets.slice(1)}],false).kind,'none');
assert.equal(channel([{...stable,assets:stable.assets.slice(0,-1)}],false).kind,'none');
assert.equal(channel([{...stable,published_at:'2026-12-12T23:55:00Z'},beta],true,rev).kind,'current');
console.log('WebUI release channel checks passed');
