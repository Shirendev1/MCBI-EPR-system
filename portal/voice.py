"""Voice control for the MCBI EPR portal (Mongolian and English).

The microphone is off until the visitor turns it on. The browser itself turns
speech into text (in Chrome this is done by Google's speech service); the
portal receives no audio and stores no audio or transcript. Everything below
runs in the visitor's browser and only presses the same buttons and fills the
same fields a person would, so every server-side check still applies.

Rules that must stay true:
  * Anything that saves or erases data shows a card first and happens only
    after "confirm" / "батал" or a click.
  * Voice never touches passwords, the admin tab or the signup form.

app.py marks the controls used here with elem_id="mv-...".
"""

import json


def voice_head(tab_labels):
    """HTML for <head>. tab_labels: {lang: {tab id: label shown on the tab}}"""
    labels = json.dumps(tab_labels, ensure_ascii=False).replace("<", "\\u003c")
    return "<script>" + VOICE_JS.replace("__TAB_LABELS__", labels) + "</script>"


VOICE_JS = r"""
(function () {
'use strict';
if (window.mcbiVoice) return;

var TAB_LABELS = __TAB_LABELS__;
var QUIET_MS = 120000;   // turn off after two minutes of quiet

// ---------- Texts ----------
var UI = {
  en: {
    open: 'Voice', title: 'Voice control', start: 'Turn on microphone',
    stop: 'Turn off', listening: 'Listening… just talk', off: 'Microphone is off',
    close: 'Close', heard: 'Heard', confirm: 'Confirm', cancel: 'Cancel',
    sayConfirm: 'Say “confirm” or “cancel”, or click.',
    privacy: 'Your browser turns speech into text (in Chrome, Google’s speech service does it). This portal does not record or store your voice.',
    unsupported: 'This browser has no speech recognition. Try Chrome, Edge or Safari.',
    denied: 'The microphone is blocked. Allow it in the browser’s site settings.',
    noLang: 'This browser cannot recognise English speech.',
    network: 'The browser’s speech service cannot be reached. Try again or use another browser.',
    noMic: 'No microphone was found.', quiet: 'Turned off after two minutes of quiet.',
    unknown: 'I did not understand that. Say “help” for examples.',
    opened: 'Opened', done: 'Done', set: 'Filled in', badValue: 'I did not understand the value for',
    needRegister: 'First say “open register”.', signIn: 'Please sign in first. Type your password; voice does not enter passwords.',
    typeId: 'Type or scan the battery ID. Long IDs are easy to mishear.', searching: 'Searching for',
    cancelled: 'Cancelled. Nothing was saved.', notNow: 'That is not available right now.',
    cReg: 'Register this battery?', cClear: 'Clear the whole form?', cRep: 'Save this EPR report?',
    empty: 'The form is empty.', sent: 'Sent. Check the result on the page.',
    examples: ['Open register', 'Category electric vehicle', 'Weight 14, voltage 12',
      'Capacity 60 amp hours', 'Chemistry lead acid', 'Status waste',
      'Register battery', 'Open dashboard', 'Scroll down', 'Go back', 'Switch to Mongolian', 'Stop listening']
  },
  mn: {
    open: 'Дуугаар', title: 'Дуугаар удирдах', start: 'Микрофон асаах',
    stop: 'Унтраах', listening: 'Сонсож байна… ярина уу', off: 'Микрофон унтраалттай',
    close: 'Хаах', heard: 'Сонссон', confirm: 'Батлах', cancel: 'Болих',
    sayConfirm: '“Батал” эсвэл “болих” гэж хэлэх юм уу товч дарна уу.',
    privacy: 'Таны яриаг хөтөч тань текст болгодог (Chrome дээр Google-ийн яриа таних үйлчилгээ). Энэ портал таны дууг бичиж авдаггүй, хадгалдаггүй.',
    unsupported: 'Энэ хөтөч яриа таньдаггүй. Chrome, Edge эсвэл Safari ашиглана уу.',
    denied: 'Микрофон хаалттай байна. Хөтчийн тохиргооноос зөвшөөрнө үү.',
    noLang: 'Энэ хөтөч монгол яриа таньдаггүй байна. Chrome ашиглах эсвэл порталыг English болгоод англиар хэлнэ үү.',
    network: 'Хөтчийн яриа таних үйлчилгээнд холбогдож чадсангүй. Дахин оролдох эсвэл өөр хөтөч ашиглана уу.',
    noMic: 'Микрофон олдсонгүй.', quiet: 'Хоёр минут чимээгүй байсан тул унтарлаа.',
    unknown: 'Ойлгосонгүй. “Тусламж” гэж хэлээд жишээг харна уу.',
    opened: 'Нээлээ', done: 'Боллоо', set: 'Бөглөлөө', badValue: 'Утгыг нь ойлгосонгүй:',
    needRegister: 'Эхлээд “Бүртгэл нээ” гэж хэлнэ үү.', signIn: 'Эхлээд нэвтэрнэ үү. Нууц үгээ гараар бичнэ, дуугаар оруулахгүй.',
    typeId: 'Батарейн ID-г бичих эсвэл QR уншуулна уу. Урт ID-г буруу сонсох нь амархан.', searching: 'Хайж байна:',
    cancelled: 'Болилоо. Юу ч хадгалаагүй.', notNow: 'Энэ үйлдэл одоо боломжгүй байна.',
    cReg: 'Энэ батарейг бүртгэх үү?', cClear: 'Маягтыг бүхэлд нь цэвэрлэх үү?', cRep: 'Энэ EPR тайланг хадгалах уу?',
    empty: 'Маягт хоосон байна.', sent: 'Илгээлээ. Үр дүнг хуудсан дээрээс харна уу.',
    examples: ['Бүртгэл нээ', 'Ангилал цахилгаан тээвэр', 'Жин 14, хүчдэл 12',
      'Багтаамж 60 ампер цаг', 'Хими хар тугалга', 'Төлөв хаягдал',
      'Батарей бүртгэх', 'Самбар нээ', 'Доош гүйлгэ', 'Буцах', 'Англи хэл рүү шилж', 'Микрофон унтраа']
  }
};

// ---------- Vocabulary. A word matches when it STARTS with the entry. ----------
// Order matters: the first match wins. Indexes follow the order in app.py.
var CHOICES = {
  category: [
    [0, ['асаагуур', 'sli', 'starting', 'starter', 'ignition']],
    [2, ['хөнгөн', 'lmt', 'light', 'scooter', 'bike', 'ebike', 'скүүтер', 'дугуй']],
    [1, ['цахилгаан', 'ev', 'e v', 'electric', 'и ви']],
    [3, ['суурин', 'stationary', 'stationery', 'storage']],
    [4, ['үйлдвэр', 'industrial']],
    [5, ['зөөвөр', 'зөөвр', 'өргөн', 'portable', 'consumer']]],
  chemistry: [
    [0, ['lfp', 'l f p', 'iron phosphate', 'lithium iron', 'эл эф пи']],
    [1, ['nmc', 'n m c', 'эн эм си']], [2, ['nca', 'n c a', 'эн си эй']],
    [3, ['lco', 'l c o', 'эл си о']], [4, ['lmo', 'l m o', 'эл эм о']],
    [5, ['хар тугалга', 'тугалга', 'lead', 'led acid']], [6, ['бусад', 'other']]],
  status: [
    [2, ['өөр зориул', 'repurpos']], [4, ['дахин үйлдвэрл', 'remanufactur', 're manufactur']],
    [3, ['дахин ашигл', 'reuse', 're use']], [5, ['хаягдал', 'хог', 'waste']],
    [1, ['ашиглалтад', 'ашиглаж', 'хэрэглэж', 'in use']],
    [0, ['шинэ', 'анхны', 'original', 'new']]],
  granularity: [
    [0, ['загвар', 'model', 'sku']], [1, ['багц', 'batch']],
    [2, ['ширхэг', 'нэгж', 'unit', 'individual', 'single']]]
};
CHOICES['epr-category'] = CHOICES.category;

// [control, type, words that announce it]
var REGISTER_FIELDS = [
  ['category', 'drop', ['ангилал', 'category']],
  ['chemistry', 'drop', ['хими', 'chemistry']],
  ['weight', 'kg', ['жин', 'weight', 'weighs']],
  ['capacity', 'cap', ['багтаамж', 'capacity']],
  ['voltage', 'num', ['хүчдэл', 'voltage']],
  ['granularity', 'radio', ['түвшин', 'level', 'registration level']],
  ['model-id', 'text', ['загвар', 'model']],
  ['batch-number', 'code', ['багцын дугаар', 'багц', 'batch']],
  ['serial-number', 'code', ['сериал', 'цуврал', 'serial']],
  ['country', 'country', ['үйлдвэрлэсэн улс', 'улс', 'country']],
  ['manufacture-date', 'month', ['үйлдвэрлэсэн сар', 'огноо', 'manufacturing month', 'manufacturing date', 'manufacture date', 'date']],
  ['status', 'drop', ['төлөв', 'мөчлөг', 'status']]
];
var EPR_FIELDS = [
  ['epr-year', 'int', ['он', 'year']],
  ['epr-category', 'drop', ['ангилал', 'category']],
  ['epr-units', 'int', ['ширхэг', 'тоо', 'units', 'unit', 'quantity']],
  ['epr-weight', 'kg', ['нийт жин', 'жин', 'total weight', 'weight']]
];
var TABS = [
  ['mine', ['миний батарей', 'манай батарей', 'my batteries', 'my battery']],
  ['second-life', ['хоёр дахь', 'хоёрдахь', 'second life', 'marketplace']],
  ['organization', ['байгууллага', 'organization', 'organisation', 'signup', 'sign up']],
  ['epr', ['тайлан', 'epr', 'e p r', 'report']],
  ['dashboard', ['самбар', 'хяналт', 'dashboard']],
  ['register', ['бүртг', 'register', 'registration']],
  ['find', ['хайх', 'хайлт', 'хай', 'find', 'search', 'lookup', 'look up']]
];

// ---------- Text helpers ----------
function norm(s) {
  return s.toLowerCase().replace(/(\d)[.,](?=\d)/g, function (m, d) { return d + m[1]; })
    .replace(/[.,](?!\d)/g, ' ').replace(/(^|[^\d])[.,]/g, '$1 ')
    .replace(/[-–—_/]/g, ' ').replace(/[^\p{L}\p{N}., ]/gu, ' ')
    .replace(/(\d)(?=\p{L})/gu, '$1 ').replace(/\s+/g, ' ').trim();
}
function has(text, words) {   // does any word (or phrase) start at a word border?
  return words.some(function (w) { return (' ' + text).indexOf(' ' + w) >= 0; });
}
function only(text, words) {  // is the whole utterance made of these words?
  return !!text && text.split(' ').every(function (w) { return words.indexOf(w) >= 0; });
}

var SMALL = {}, MONTHS = {};
(function () {
  function put(list, values) {
    list.split('|').forEach(function (group, i) {
      group.split(' ').forEach(function (w) { SMALL[w] = values(i); });
    });
  }
  put('тэг zero|нэг нэгэн one|хоёр two|гурав гурван three|дөрөв дөрвөн four|тав таван five|зургаа зургаан six|долоо долоон seven|найм найман eight|ес есөн nine', function (i) { return i; });
  put('ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen', function (i) { return 10 + i; });
  put('арав арван|хорь хорин twenty|гуч гучин thirty|дөч дөчин forty|тавь тавин fifty|жар жаран sixty|дал далан seventy|ная наян eighty|ер ерэн ninety', function (i) { return 10 * (i + 1); });
  'january|february|march|april|may|june|july|august|september|october|november|december'
    .split('|').forEach(function (m, i) { MONTHS[m] = i + 1; });
})();

function toNumber(w) {
  if (/^\d{1,3}(,\d{3})+(\.\d+)?$/.test(w)) return parseFloat(w.replace(/,/g, ''));
  return /^\d+([.,]\d+)?$/.test(w) ? parseFloat(w.replace(',', '.')) : null;
}
// First number in a phrase: digits ("14.5", "1 200") or words ("арван дөрөв").
function readNumber(text) {
  var total = 0, part = 0, seen = false, frac = null, digits = false;
  var words = text.split(' ');
  for (var i = 0; i < words.length; i++) {
    var w = words[i], n = toNumber(w);
    if (frac !== null) {
      if (n === null && w in SMALL) n = SMALL[w];
      if (n === null || n % 1) break;
      frac += String(n); continue;
    }
    if (n !== null) {
      if (digits && /^\d{3}$/.test(w) && part % 1 === 0) { part = part * 1000 + n; continue; }
      if (seen) break;
      part = n; seen = digits = true;
    } else if (w in SMALL) {
      if (digits) break;
      part += SMALL[w]; seen = true;
    } else if (/^(зуу|зуун|hundred)$/.test(w)) {
      part = (part || 1) * 100; seen = true;
    } else if (/^(мянга|мянган|thousand)$/.test(w)) {
      total += (part || 1) * 1000; part = 0; seen = true;
    } else if (seen && /^(point|цэг|аравны|бүхэл)$/.test(w)) {
      frac = '';
    } else if (seen && w !== 'and') break;
  }
  if (!seen) return null;
  return frac ? parseFloat((total + part) + '.' + frac) : total + part;
}
function readMonth(text) {
  var m = text.match(/\b(20\d\d|19\d\d)\b/);
  if (!m) return null;
  var rest = text.replace(m[0], ' '), month = null;
  rest.split(' ').forEach(function (w) { if (MONTHS[w]) month = MONTHS[w]; });
  if (!month) month = readNumber(rest.trim());
  return month >= 1 && month <= 12 && month % 1 === 0
    ? m[0] + '-' + ('0' + month).slice(-2) : null;
}
function choose(field, text) {
  var found = CHOICES[field].filter(function (c) { return has(text, c[1]); })[0];
  return found ? found[0] : null;
}
function value(type, field, text) {
  var n;
  switch (type) {
    case 'drop': case 'radio': return choose(field, text);
    case 'num': return readNumber(text);
    case 'int': n = readNumber(text); return n !== null && n % 1 === 0 ? n : null;
    case 'kg':
      n = readNumber(text);
      if (n === null) return null;
      if (has(text, ['тонн', 'tonne', 'ton'])) n *= 1000;
      else if (has(text, ['грамм', 'gram'])) n /= 1000;
      return +n.toFixed(6);
    case 'month': return readMonth(text);
    case 'code': return text.replace(/^(дугаар|number)\s*/, '').replace(/ /g, '').toUpperCase() || null;
    case 'country': return text.replace(/(^|\s)\S/g, function (c) { return c.toUpperCase(); }) || null;
    default: return text.replace(/^(дугаар|number|id)\s*/, '').toUpperCase() || null;
  }
}
// "weight 14 voltage 12" -> [{field:'weight',...}, {field:'voltage',...}]
function parseFields(text, fields) {
  var words = text.split(' '), marks = [];
  for (var i = 0; i < words.length; i++) {
    var rest = words.slice(i).join(' '), best = null;
    fields.forEach(function (f) {
      f[2].forEach(function (w) {
        // Short words must match whole ("он" must not match "онцгой").
        var hit = w.length < 4 ? (rest + ' ').indexOf(w + ' ') === 0 : rest.indexOf(w) === 0;
        if (hit && (!best || w.length > best.word.length)) best = {f: f, word: w};
      });
    });
    if (!best) continue;
    var last = marks[marks.length - 1];
    // "level batch": here "batch" is the answer, not a new field.
    if (last && last.f[0] === 'granularity' && last.end === i &&
        choose('granularity', words[i]) !== null) continue;
    var n = best.word.split(' ').length;
    marks.push({f: best.f, start: i, end: i + n});
    i += n - 1;
  }
  if (!marks.length || marks[0].start > 2) return null;
  return marks.map(function (m, k) {
    var raw = words.slice(m.end, k + 1 < marks.length ? marks[k + 1].start : words.length).join(' ');
    var out = {id: m.f[0], type: m.f[1], value: raw ? value(m.f[1], m.f[0], raw) : null};
    if (m.f[1] === 'cap' && raw) {
      out.value = readNumber(raw);
      if (has(raw, ['kwh', 'kw', 'киловат', 'kilowatt'])) { out.unit = 'Wh'; if (out.value !== null) out.value *= 1000; }
      else if (has(raw, ['wh', 'ват', 'watt'])) out.unit = 'Wh';
      else if (has(raw, ['ah', 'a h', 'ампер', 'amp'])) out.unit = 'Ah';
    }
    return out;
  });
}

// Turns what was heard into one command, or null. No side effects.
function parse(raw, where) {
  var s = norm(raw), count = s.split(' ').length;
  if (!s) return null;
  if (has(s, ['stop listening', 'turn off', 'microphone off']) || s === 'stop' ||
      has(s, ['микрофон унтраа', 'микрофоноо унтраа']) || s === 'зогс' || s === 'унтраа') return {do: 'stop'};
  if (has(s, ['switch to mongolian', 'in mongolian', 'монголоор', 'монгол хэл'])) return {do: 'lang', to: 'mn'};
  if (has(s, ['switch to english', 'in english', 'англиар', 'англи хэл'])) return {do: 'lang', to: 'en'};

  var id = s.replace(/^.*?mcbi/, 'mcbi').replace(/ /g, '');
  id = id.match(/^(?:mcbi|find|search|battery|for|хайх|хай|батарей)*([0-9a-f]{16})$/);
  if (id) return {do: 'find', id: 'MCBI-' + id[1].toUpperCase()};

  if (where === 'register' || where === 'epr') {
    // "register battery" / "save report" come before field names.
    if (where === 'register') {
      if (has(s, ['register another', 'another battery', 'next battery', 'дараагийн батарей'])) return {do: 'another'};
      if (count <= 4 && !has(s, ['open', 'go to', 'нээ', 'рүү', 'level', 'түвшин', 'registration']) &&
          has(s, ['register', 'submit', 'бүртгэх', 'бүртгэ', 'бүртгээ', 'илгээ'])) return {do: 'register'};
      if (count <= 3 && has(s, ['clear', 'цэвэрлэ'])) return {do: 'clear'};
    } else if (has(s, ['save', 'хадгал'])) return {do: 'report'};
    else if (has(s, ['my report', 'show report', 'show my report', 'миний тайлан'])) return {do: 'reports'};
    var fields = parseFields(s, where === 'register' ? REGISTER_FIELDS : EPR_FIELDS);
    if (fields) return {do: 'fill', fields: fields};
  }
  if (count > 7) return null;   // ordinary talk, not a command
  if (s === 'help' || has(s, ['тусламж', 'what can i say'])) return {do: 'help'};
  if (has(s, ['sign out', 'log out', 'logout', 'системээс гар']) || s === 'гарах') return {do: 'signout'};
  if (has(s, ['sign in', 'log in', 'login', 'нэвтр'])) return {do: 'signin'};
  if (has(s, ['scroll up', 'дээш'])) return {do: 'scroll', by: -1};
  if (has(s, ['scroll down', 'доош'])) return {do: 'scroll', by: 1};
  if (has(s, ['go back', 'буц']) || s === 'back') return {do: 'back'};
  if (has(s, ['refresh', 'шинэчл'])) return {do: 'refresh'};
  for (var i = 0; i < TABS.length; i++)
    if (has(s, TABS[i][1])) return {do: 'tab', to: TABS[i][0]};
  if (parseFields(s, REGISTER_FIELDS)) return {do: 'needRegister'};
  return null;
}

// ---------- Reading and using the page ----------
function $(id) { return document.getElementById('mv-' + id); }
function visible(el) { return !!el && el.getClientRects().length > 0; }
function lang() {
  var r = document.querySelector('#mcbi-lang input:checked');
  return r && r.value === 'mn' ? 'mn' : 'en';
}
function tx(key) { return UI[lang()][key]; }
function wait(ms) { return new Promise(function (ok) { setTimeout(ok, ms); }); }
async function until(test, ms) {
  for (var end = Date.now() + ms; Date.now() < end; await wait(50)) {
    var r = test(); if (r) return r;
  }
  return null;
}
function where() {
  return visible($('register-button')) ? 'register'
    : visible($('save-report-button')) ? 'epr'
    : visible($('lookup-id')) ? 'find'
    : visible($('dash-button')) ? 'dashboard' : 'other';
}
function press(id) {
  var el = $(id);
  if (!visible(el)) return false;
  (el.matches('button') ? el : el.querySelector('button')).click();
  return true;
}
function currentTab() {
  var t = document.querySelector('[data-tab-id][aria-selected="true"]');
  return t ? t.dataset.tabId : (where() === 'other' ? lastTab : where());
}
var lastTab = 'dashboard', history_ = [];
async function openTab(id, isBack) {
  var from = currentTab(), tab = null;
  document.querySelectorAll('[role="tab"][data-tab-id="' + id + '"]').forEach(function (e) {
    if (visible(e) && getComputedStyle(e).visibility !== 'hidden') tab = e;
  });
  if (!tab) {   // narrow screens keep the other tabs behind a "…" menu
    var more = document.querySelector('.overflow-menu > button');
    if (!visible(more)) return false;
    more.click();
    tab = await until(function () {
      return Array.prototype.filter.call(document.querySelectorAll('.overflow-dropdown button'), function (e) {
        return e.textContent.trim() === TAB_LABELS[lang()][id];
      })[0];
    }, 1000);
    if (!tab) return false;
  }
  tab.click();
  if (!isBack && from !== id) history_.push(from);
  lastTab = id;
  return true;
}
function type(el, text) {
  var input = el.querySelector('textarea, input');
  var proto = input.tagName === 'TEXTAREA' ? HTMLTextAreaElement : HTMLInputElement;
  Object.getOwnPropertyDescriptor(proto.prototype, 'value').set.call(input, String(text));
  input.dispatchEvent(new Event('input', {bubbles: true}));
  input.dispatchEvent(new Event('change', {bubbles: true}));
  input.dispatchEvent(new Event('blur', {bubbles: true}));
}
async function fillOne(f) {
  var el = await until(function () { return visible($(f.id)) && $(f.id); }, 2500);
  if (!el) return false;
  if (f.type === 'radio') { el.querySelectorAll('input[type=radio]')[f.value].click(); return true; }
  if (f.type !== 'drop') {
    type(el, f.value);
    if (f.unit) {
      var r = $('capacity-unit').querySelector('input[value="' + f.unit + '"]');
      if (r && !r.checked) r.click();
    }
    return true;
  }
  var input = el.querySelector('input');
  input.focus(); input.dispatchEvent(new MouseEvent('click', {bubbles: true}));
  var list = input.getAttribute('aria-controls');
  var option = await until(function () {
    var l = document.getElementById(list);
    return l && l.querySelector('[data-index="' + f.value + '"]');
  }, 1500);
  if (!option) return false;
  option.dispatchEvent(new MouseEvent('mousedown', {bubbles: true, cancelable: true}));
  option.dispatchEvent(new MouseEvent('click', {bubbles: true}));
  input.blur();
  return true;
}
function shown(id) {   // what a control shows now, as [label, text]
  var el = $(id);
  if (!visible(el)) return null;
  var label = (el.querySelector('[data-testid="block-info"]') || {textContent: ''}).textContent.trim();
  var radio = el.querySelector('input[type=radio]:checked');
  var box = el.querySelector('textarea, input:not([type=radio])');
  var text = radio ? radio.parentElement.textContent.trim() : box ? box.value.trim() : '';
  return text ? [label, text] : null;
}

// ---------- Doing a command ----------
async function run(c) {
  var ids;
  if (c.do !== 'help') showHelp(false);   // keep the panel small, so the form stays visible
  switch (c.do) {
    case 'stop': return stop('off');
    case 'help': showHelp(true); return say('');
    case 'lang':
      var r = document.querySelector('#mcbi-lang input[value="' + c.to + '"]');
      if (r && !r.checked) { r.click(); await wait(300); refreshTexts(); restart(); }
      return say(tx('done'));
    case 'tab':
      if (!await openTab(c.to)) return say(tx('notNow'), true);
      if (c.to === 'find') { focusLookup(); return say(tx('typeId')); }
      return say(tx('opened') + ': ' + TAB_LABELS[lang()][c.to]);
    case 'back':
      if (!history_.length) return say(tx('notNow'), true);
      var to = history_.pop(); await openTab(to, true);
      return say(tx('opened') + ': ' + (TAB_LABELS[lang()][to] || ''));
    case 'scroll':
      window.scrollBy({top: c.by * window.innerHeight * 0.75, behavior: 'smooth'}); return say(tx('done'));
    case 'refresh': return press('dash-button') ? say(tx('done')) : say(tx('notNow'), true);
    case 'find':
      await openTab('find');
      var box = await until(function () { return visible($('lookup-id')) && $('lookup-id'); }, 1500);
      if (!box) return say(tx('notNow'), true);
      type(box, c.id); await wait(150); press('lookup-button');
      return say(tx('searching') + ' ' + c.id);
    case 'signin':
      if (!visible($('signin-button')) ) document.getElementById('mcbi-open-signin').click();
      return say(tx('signIn'));
    case 'signout': return press('signout-button') ? say(tx('done')) : say(tx('notNow'), true);
    case 'needRegister': return say(tx('needRegister'), true);
    case 'another': return press('register-another') ? say(tx('done')) : say(tx('notNow'), true);
    case 'reports': return press('show-reports-button') ? say(tx('done')) : say(tx('notNow'), true);
    case 'fill':
      var good = [], bad = [];
      for (var i = 0; i < c.fields.length; i++) {
        var f = c.fields[i], ok = f.value !== null && await fillOne(f);
        await wait(60);
        var now = shown(f.id);
        if (ok && now) good.push(now.join(': ')); else bad.push(now ? now[0] : f.id);
      }
      return say([good.length ? tx('set') + ': ' + good.join('; ') : '',
        bad.length ? tx('badValue') + ' ' + bad.join(', ') : ''].filter(Boolean).join('. '), !!bad.length);
    case 'register': case 'report': case 'clear':
      if (c.do !== 'clear' && !visible($('signout-button'))) return say(tx('signIn'), true);
      ids = (c.do === 'report' ? EPR_FIELDS : REGISTER_FIELDS).map(function (f) { return f[0]; });
      if (c.do !== 'report') ids.splice(4, 0, 'capacity-unit');
      var rows = ids.map(shown).filter(Boolean);
      return ask({register: 'cReg', report: 'cRep', clear: 'cClear'}[c.do], rows, function () {
        var ok = press({register: 'register-button', report: 'save-report-button', clear: 'clear-button'}[c.do]);
        say(ok ? tx(c.do === 'clear' ? 'done' : 'sent') : tx('notNow'), !ok);
      });
  }
}
function focusLookup() {
  setTimeout(function () { var b = $('lookup-id'); if (visible(b)) b.querySelector('input, textarea').focus(); }, 300);
}

// ---------- Panel and confirmation card ----------
var root, btn, panel, els = {}, pending = null;
function node(tag, cls, parent) {
  var e = document.createElement(tag); if (cls) e.className = cls;
  if (tag === 'button') e.type = 'button';
  if (parent) parent.appendChild(e); return e;
}
var CSS = '#mcbi-voice,#mcbi-voice *{box-sizing:border-box;font-family:inherit}' +
'#mcbi-voice{position:relative;z-index:1000;font-family:system-ui,sans-serif;color:#101828;font-size:14px;line-height:1.45}' +
'#mcbi-voice button{cursor:pointer;border-radius:10px;border:1px solid #D0D5DD;background:#fff;color:#101828;font-size:14px;font-weight:600;padding:9px 14px;min-height:40px}' +
'#mcbi-voice button:focus-visible{outline:3px solid #F5D08A;outline-offset:2px}' +
'#mcbi-voice button.mv-main{background:#24783A;border-color:#24783A;color:#fff}' +
'#mcbi-voice .mv-fab{display:flex;gap:8px;align-items:center;border-radius:999px;padding:0 14px;color:#24783A}' +
'#mcbi-topbar>#mcbi-voice{flex:0 0 auto;min-width:0!important;align-self:center}' +
'@media(max-width:640px){#mcbi-voice .mv-fab{width:40px;padding:0;justify-content:center}#mcbi-voice .mv-fab span{position:absolute;width:1px;height:1px;overflow:hidden;clip-path:inset(50%)}}' +
'#mcbi-voice .mv-fab svg{width:20px;height:20px}' +
'#mcbi-voice.mv-on .mv-fab{background:#0A2613;border-color:#0A2613;color:#fff}' +
'#mcbi-voice .mv-panel{position:fixed;right:16px;bottom:16px;width:min(340px,calc(100vw - 32px));max-height:calc(100vh - 32px);overflow:auto;background:#fff;border:1px solid #E4E7EC;border-radius:14px;padding:16px;box-shadow:0 8px 28px rgba(16,64,32,.2)}' +
'#mcbi-voice [hidden]{display:none!important}' +
'#mcbi-voice .mv-top{display:flex;justify-content:space-between;align-items:center;font-size:16px;font-weight:700;color:#24783A}' +
'#mcbi-voice .mv-state{margin:4px 0 8px;color:#526070}' +
'#mcbi-voice.mv-on .mv-state{color:#17713F;font-weight:600}' +
'#mcbi-voice .mv-heard{color:#526070;overflow-wrap:anywhere}' +
'#mcbi-voice .mv-msg{font-weight:600;margin:4px 0 10px;overflow-wrap:anywhere}' +
'#mcbi-voice .mv-msg.mv-bad{color:#A3261B}' +
'#mcbi-voice .mv-ex{margin:10px 0 0;padding:0;list-style:none;display:flex;flex-wrap:wrap;gap:6px}' +
'#mcbi-voice .mv-ex li{background:#E8F5EB;color:#24783A;border-radius:999px;padding:4px 10px;font-size:13px}' +
'#mcbi-voice .mv-priv{font-size:12px;color:#526070;margin:12px 0 0}' +
'#mcbi-voice .mv-back{position:fixed;inset:0;background:rgba(16,64,32,.45);display:flex;align-items:center;justify-content:center;padding:16px}' +
'#mcbi-voice .mv-card{background:#fff;border-radius:14px;padding:22px;width:min(440px,100%);max-height:calc(100vh - 32px);overflow:auto}' +
'#mcbi-voice .mv-card h3{margin:0 0 12px;font-size:19px;color:#24783A}' +
'#mcbi-voice .mv-card dl{margin:0 0 14px;display:grid;grid-template-columns:auto 1fr;gap:6px 14px}' +
'#mcbi-voice .mv-card dt{color:#526070}#mcbi-voice .mv-card dd{margin:0;font-weight:600;overflow-wrap:anywhere}' +
'#mcbi-voice .mv-acts{display:flex;gap:10px;margin-top:14px}#mcbi-voice .mv-acts button{flex:1}';

function build() {
  if (root) return;
  node('style', '', document.head).textContent = CSS;
  root = node('div', '', document.body); root.id = 'mcbi-voice';
  btn = node('button', 'mv-fab', root);
  btn.innerHTML = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" aria-hidden="true"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/></svg><span></span>';
  btn.setAttribute('aria-expanded', 'false');
  panel = node('section', 'mv-panel', root); panel.hidden = true;
  var top = node('div', 'mv-top', panel); els.title = node('span', '', top); els.close = node('button', '', top);
  els.state = node('p', 'mv-state', panel);
  els.heard = node('p', 'mv-heard', panel); els.heard.style.margin = '0';
  els.msg = node('p', 'mv-msg', panel); els.msg.setAttribute('aria-live', 'polite');
  els.toggle = node('button', 'mv-main', panel);
  els.ex = node('ul', 'mv-ex', panel);
  els.priv = node('p', 'mv-priv', panel);
  btn.onclick = function () { open(panel.hidden); };
  els.close.onclick = function () { stop('off'); open(false); btn.focus(); };
  els.toggle.onclick = function () { on ? stop('off') : start(); };
  document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && pending) answer(false); });
  // Never keep listening on a page nobody is looking at.
  document.addEventListener('visibilitychange', function () { if (document.hidden && on) stop('off'); });
  refreshTexts(); setInterval(refreshTexts, 1000);
  until(function () { dock(); return !root.hidden; }, 15000);
}
function open(yes) { panel.hidden = !yes; btn.setAttribute('aria-expanded', String(yes)); }
var drawn = '';
// The button sits in the top bar, so it never covers a form or the footer.
function dock() {
  var bar = document.getElementById('mcbi-topbar');
  if (bar && root.parentNode !== bar) bar.appendChild(root);
  root.hidden = !bar;
}
function refreshTexts() {
  dock();
  var key = lang() + on;
  if (key === drawn) return;
  var changed = drawn && drawn.slice(0, 2) !== lang();
  drawn = key;
  root.lang = lang();
  btn.lastChild.textContent = tx('open');
  els.title.textContent = tx('title'); panel.setAttribute('aria-label', tx('title'));
  els.close.textContent = tx('close');
  els.state.textContent = on ? tx('listening') : tx('off');
  els.toggle.textContent = on ? tx('stop') : tx('start');
  els.priv.textContent = tx('privacy');
  els.ex.textContent = '';
  tx('examples').forEach(function (x) { node('li', '', els.ex).textContent = x; });
  root.classList.toggle('mv-on', on);
  if (changed) { say(''); if (on) restart(); }
}
function showHelp(yes) { els.ex.hidden = els.priv.hidden = !yes; }
function say(text, bad) { els.msg.textContent = text; els.msg.classList.toggle('mv-bad', !!bad); }
function ask(titleKey, rows, yes) {
  var back = node('div', 'mv-back', root), card = node('div', 'mv-card', back);
  card.setAttribute('role', 'alertdialog'); card.setAttribute('aria-modal', 'true');
  card.setAttribute('aria-label', tx(titleKey));
  node('h3', '', card).textContent = tx(titleKey);
  var dl = node('dl', '', card);
  rows.forEach(function (r) { node('dt', '', dl).textContent = r[0]; node('dd', '', dl).textContent = r[1]; });
  if (!rows.length) node('p', '', card).textContent = tx('empty');
  node('div', '', card).textContent = tx('sayConfirm');
  var acts = node('div', 'mv-acts', card);
  var no = node('button', '', acts), ok = node('button', 'mv-main', acts);
  no.textContent = tx('cancel'); ok.textContent = tx('confirm');
  no.onclick = function () { answer(false); }; ok.onclick = function () { answer(true); };
  // Keep keyboard focus inside the card.
  back.addEventListener('keydown', function (e) {
    if (e.key === 'Tab') { e.preventDefault(); (document.activeElement === no ? ok : no).focus(); }
  });
  pending = {back: back, yes: yes}; say(tx('sayConfirm')); no.focus();
}
function answer(yes) {
  var p = pending; if (!p) return;
  pending = null; p.back.remove();
  if (yes) p.yes(); else say(tx('cancelled'));
}

// ---------- Listening ----------
var Rec = window.SpeechRecognition || window.webkitSpeechRecognition;
var rec = null, on = false, quiet = null, fails = 0, queue = Promise.resolve();
var ANDROID = /Android/i.test(navigator.userAgent);  // repeats results in continuous mode

function touch() {
  clearTimeout(quiet);
  quiet = setTimeout(function () { stop('quiet'); }, QUIET_MS);
}
function start() {
  if (!Rec) return say(tx('unsupported'), true);
  on = true; fails = 0; say(''); els.heard.textContent = ''; touch(); refreshTexts(); listen();
}
function stop(reason) {
  on = false; clearTimeout(quiet);
  var r = rec; rec = null;
  if (r) { r.onend = r.onresult = r.onerror = null; try { r.abort(); } catch (e) {} }
  refreshTexts(); showHelp(true);
  if (reason === 'off') say(''); else say(tx(reason), reason !== 'quiet');
}
function restart() {
  if (!on) return;
  var r = rec; rec = null;
  if (r) { r.onend = r.onresult = r.onerror = null; try { r.abort(); } catch (e) {} }
  setTimeout(function () { if (on && !rec) listen(); }, 300);
}
function listen() {
  var r = rec = new Rec(), began = Date.now();
  r.lang = lang() === 'mn' ? 'mn-MN' : 'en-US';
  r.continuous = !ANDROID; r.interimResults = true; r.maxAlternatives = 3;
  r.onresult = function (e) {
    fails = 0; touch();
    for (var i = e.resultIndex; i < e.results.length; i++) {
      var res = e.results[i], alts = [];
      for (var k = 0; k < res.length; k++) alts.push(res[k].transcript);
      if (alts[0].trim()) els.heard.textContent = tx('heard') + ': “' + alts[0].trim() + '”';
      if (res.isFinal) handle(alts);
    }
  };
  r.onerror = function (e) {
    if (e.error === 'not-allowed' || e.error === 'service-not-allowed') stop('denied');
    else if (e.error === 'language-not-supported') stop('noLang');
    else if (e.error === 'audio-capture') stop('noMic');
    else if (e.error === 'network') stop('network');
  };
  r.onend = function () {   // browsers end a session by themselves; carry on
    if (!on || rec !== r) return;
    rec = null;
    fails = Date.now() - began < 1000 ? fails + 1 : 0;
    if (fails > 4) return stop('network');
    setTimeout(function () { if (on && !rec) listen(); }, 250);
  };
  try { r.start(); } catch (err) { stop('network'); }
}
// Commands run one after another, so "confirm" cannot overtake its card.
function handle(alts) {
  queue = queue.then(function () { return obey(alts); })
    .catch(function (e) { console.error('voice', e); say(tx('notNow'), true); });
  return queue;
}
async function obey(alts) {
  alts = alts.filter(function (a) { return norm(a); });
  if (!alts.length) return;
  if (pending) {   // only a clear, complete "confirm" counts
    var s = norm(alts[0]);
    if (only(s, ['confirm', 'confirmed', 'батал', 'баталъя', 'баталлаа', 'батлах', 'батлая'])) return answer(true);
    if (has(s, ['cancel', 'no', 'stop', 'don t', 'боли', 'үгүй', 'цуцал', 'битгий'])) return answer(false);
    return say(tx('sayConfirm'));
  }
  for (var i = 0; i < alts.length; i++) {
    var c = parse(alts[i], where());
    if (c) return run(c);
  }
  say(tx('unknown'), true);
}

window.mcbiVoice = {parse: parse, norm: norm, number: readNumber};
if (document.body) build(); else document.addEventListener('DOMContentLoaded', build);
})();
"""
