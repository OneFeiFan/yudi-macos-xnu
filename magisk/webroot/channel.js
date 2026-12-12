'use strict';
function runtimeChannel(rows, preview, installed) {
  if (!Array.isArray(rows)) throw Error('format');
  const visible = rows.filter(r => r && !r.draft && (preview || !r.prerelease)
    && typeof r.tag_name === 'string' && Array.isArray(r.assets));
  const valid = [];
  for (const r of visible) {
    if (!/^runtime-v[0-9]+\.[0-9]+\.[0-9]+(?:-[a-z0-9.]+)?$/.test(r.tag_name)) continue;
    const assets = r.assets.filter(a => a && a.state === 'uploaded' && a.size > 0);
    const meta = assets.filter(a => /^yudi-runtime-26B123-[0-9a-f]{40}\.json$/.test(a.name));
    const kit = assets.find(a => a.name === 'yudi-install-kit.zip');
    const parts = ['macos-magisk','host','modules','guest','network','kernel','anland','components','installer'];
    if (meta.length !== 1 || !kit || !parts.every(p => assets.some(a => a.name === 'yudi-'+p+'.zip'))) continue;
    valid.push({tag:r.tag_name, sha:meta[0].name.slice(-45,-5), bytes:kit.size, preview:r.prerelease,
      date:(r.published_at||'').slice(0,10), stamp:r.published_at||'', body:String(r.body||'').slice(0,800)});
  }
  valid.sort((a,b) => b.stamp.localeCompare(a.stamp) || b.tag.localeCompare(a.tag,'en',{numeric:true}));
  const entry = valid[0];
  if (!entry) return {kind:'none', recent:visible[0]?.tag_name};
  return {kind:entry.sha === installed ? 'current' : installed && valid.some(x => x.sha === installed) ? 'new' : 'compare', entry};
}
if (typeof module !== 'undefined') module.exports = runtimeChannel;
