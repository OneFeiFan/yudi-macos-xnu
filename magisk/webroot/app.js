'use strict';
const $ = id => document.getElementById(id);
const repo = 'OneFeiFan/yudi-macos-xnu';
let local = '', list;
function localVersion() {
  const fallback = () => { $('local').textContent = '当前版本未识别'; };
  if (!window.ksu || typeof window.ksu.exec !== 'function') return fallback();
  const timer = setTimeout(fallback, 3500);
  window.yudiLocal = (code, out) => {
    clearTimeout(timer);
    if (Number(code) !== 0) return fallback();
    const [version, status, rev] = String(out).trim().split('\n');
    if (/^[a-z0-9.-]{1,32}$/.test(version)) $('module').textContent = '模块 ' + version;
    local = /^[0-9a-f]{40}$/.test(rev) ? rev : '';
    const label = {live:'内核已加载', selected:'已选版本', pending:'升级待确认', none:'未选择版本'}[status];
    $('local').textContent = (label || '版本未知') + (local ? ' · ' + local.slice(0,8) : '');
    if (list) render();
  };
  try { window.ksu.exec('sh /data/adb/modules/yudi.macos.launcher/version.sh', '{}', 'yudiLocal'); }
  catch { clearTimeout(timer); fallback(); }
}
function render() {
  const {kind, entry, recent} = runtimeChannel(list, $('preview').checked, local);
  $('available').hidden = !entry;
  $('copy').textContent = '复制命令';
  $('instructions').hidden = kind === 'current';
  $('state').textContent = {none:'暂无适配的运行包',current:'已是此渠道最新版本',new:'有新版本',compare:'发现可用运行包'}[kind];
  if (!entry) {
    $('desc').textContent = recent ? '最新发布 ' + recent.slice(0,64) + ' 缺少完整运行包，单独的图形组件不能用于整套升级。' : '该渠道暂无发布，可选择包含预发布版。';
    return;
  }
  $('desc').textContent = kind === 'compare' ? '当前版本不在发布记录中，请核对提交号后选择。' : '保留原工作盘，更新项目组件。';
  $('tag').textContent = entry.tag + (entry.preview ? ' · 预发布' : '');
  $('detail').textContent = [entry.date,entry.sha.slice(0,8),'整包 '+(entry.bytes/1048576).toFixed(1)+' MiB'].join(' · ');
  $('notes').textContent = entry.body;
  $('command').textContent = 'python3 -B updates.py fetch --tag ' + entry.tag + ' --output ../' + entry.tag;
}
$('refresh').onclick = async () => {
  $('refresh').disabled = true;
  $('preview').disabled = true;
  list = null;
  $('available').hidden = true;
  $('state').textContent = '正在检查…';
  $('desc').textContent = '获取公开发布记录';
  const controller = new AbortController();
  const timeout = setTimeout(() => controller.abort(), 15000);
  try {
    const response = await fetch('https://api.github.com/repos/'+repo+'/releases?per_page=50',
      {credentials:'omit',redirect:'error',cache:'no-store',signal:controller.signal});
    if (!response.ok) throw Error(String(response.status));
    list = await response.json();
    render();
  } catch (e) {
    list = null;
    $('state').textContent = '暂时无法检查';
    $('desc').textContent = ['403','429'].includes(e.message) ? 'GitHub 请求受限，请稍后再试。' : '请检查网络连接及管理器的联网权限。';
  } finally {
    clearTimeout(timeout);
    $('refresh').disabled = $('preview').disabled = false;
  }
};
$('preview').onchange = () => { if (list) render(); };
$('copy').onclick = async () => {
  try { await navigator.clipboard.writeText($('command').textContent); $('copy').textContent='已复制'; }
  catch { $('copy').textContent = '请长按上方命令复制'; }
};
function showDevice(text) {
  const data = Object.create(null);
  for (const line of String(text).split(/\r?\n/)) {
    const field = /^([a-z_]+)=([a-z]+|[0-9]{1,15})$/.exec(line);
    if (field) data[field[1]] = field[2];
  }
  const number = key => Number(data[key]);
  const active = ['waiting','loaded','single','unknown'].includes(data.display);
  const single = data.display === 'single' && number('serial') > 0;
  $('display').textContent = single ? '共享单拷贝 · 帧 ' + data.serial :
    ({waiting:'等待首帧',loaded:'内核已加载，未确认首帧',off:'未启动'}[data.display] || '未确认');
  const total = number('rx') + number('tx');
  $('traffic').textContent = !active ? '—' : data.net === 'up'
    ? '已启用' + (Number.isFinite(total) ? ' · 收发 ' + (total/1048576).toFixed(1) + ' MiB' : '')
    : data.net === 'down' ? '未启用' : '未知';
  const power = {charging:'充电中',full:'已充满',idle:'未充电',discharging:'放电中'}[data.battery];
  const charge = number('charge');
  $('charge').textContent = [charge <= 100 ? charge + '%' : '',power].filter(Boolean).join(' · ') || '—';
  $('ram').textContent = Number.isFinite(number('free_kib')) ? (number('free_kib')/1048576).toFixed(2) + ' GiB' : '—';
  $('sample').textContent = text ? new Date().toLocaleTimeString() +
    (active ? ' · 显示取最近记录的帧，网卡启用仅表示链路已打开。' : ' · 仅在打开页面或手动刷新时读取。')
    : '状态暂时不可用，请稍后刷新。';
}
let sampleId = 0;
function inspectDevice() {
  if (!window.ksu || typeof window.ksu.exec !== 'function' || $('inspect').disabled) return;
  $('device').hidden = false;
  $('inspect').disabled = true;
  const callback = 'yudiStatus' + (++sampleId);
  const finish = text => {
    clearTimeout(timer);
    delete window[callback];
    $('inspect').disabled = false;
    showDevice(text);
  };
  const timer = setTimeout(() => finish(''), 5000);
  window[callback] = (code, out) => finish(Number(code) === 0 ? out : '');
  try { window.ksu.exec('sh /data/adb/modules/yudi.macos.launcher/version.sh --status', '{}', callback); }
  catch { finish(''); }
}
$('inspect').onclick = inspectDevice;
localVersion();
inspectDevice();
