// Для сборки запустите node scripts/offline.mjs из корня проекта с пакетом marked.
import { createRequire } from 'node:module';
import { execFileSync } from 'node:child_process';
import { readFileSync, mkdirSync, writeFileSync } from 'node:fs';
import { posix as path } from 'node:path';

const { marked } = createRequire(import.meta.url)('marked');
const read = file => readFileSync(file, 'utf8');
const json = file => JSON.parse(read(file));
const escape = text => text.replaceAll('&', '&amp;').replaceAll('<', '&lt;')
  .replaceAll('>', '&gt;').replaceAll('"', '&quot;');
const moduleId = process.argv[2] ?? 'm01';
if (!['m01','m02'].includes(moduleId)) throw Error('Нет сборки ' + moduleId);
const moduleLabel = 'М' + moduleId.slice(1);
const dest = moduleId === 'm01' ? 'dist' : 'dist/' + moduleId;
const base = 'modules/' + moduleId + '/';
const lectures = ['l01', 'l02', 'l03', 'l04', 'l05'];
const sections = [...lectures, 'lab', 'check', 'review'];
const pages = new Map(sections.map(id => [
  base + (lectures.includes(id) ? 'lectures/' : '') + id + '.md', id
]));
const resources = new Map();
const questions = json('course/questions.json').filter(q => q.lesson === moduleId + '-check');
const answers = json('course/answers.json');
if (questions.length !== 2) throw Error('В ' + moduleLabel + ' ожидаются два вопроса');

function render(text, source) {
  const renderer = new marked.Renderer();
  renderer.link = function ({href, tokens}) {
    const title = this.parser.parseInline(tokens);
    if (/^https:\/\//.test(href)) {
      return '<a href="' + escape(href) + '" target="_blank" rel="noopener noreferrer">' +
        title + '<small> ↗</small></a>';
    }
    const file = path.normalize(path.join(path.dirname(source), href.split('#')[0]));
    if (pages.has(file)) return '<a href="#' + pages.get(file) + '">' + title + '</a>';
    if (/^modules\/m01\/data\/(lost-response|two-purchases)\/?$/.test(file)) {
      return '<a href="#lab">' + title + '</a>';
    }
    if (file.startsWith('../') || file.startsWith('/')) throw Error('Недопустимый путь ' + file);
    if (!resources.has(file)) resources.set(file, read(file));
    return '<a href="' + escape(file) + '" data-file>' + title + '</a>';
  };
  return marked.parse(text, { renderer, async: false })
    .replaceAll('<table>', '<div class="table" tabindex="0"><table>')
    .replaceAll('</table>', '</table></div>')
    .replace(/<li><input [^>]*type="checkbox"[^>]*>(.*?)<\/li>/gs,
      '<li class="todo"><label><input type="checkbox">$1</label></li>');
}

function quiz(source) {
  const parts = source.split(/^## Вопрос \d+\s*$/m);
  if (parts.length !== questions.length + 1) throw Error('Проверьте заголовки вопросов в check.md');
  const blocks = questions.map((q, i) => {
    const key = answers.find(a => a.id === q.id);
    const correct = q.options.indexOf(key?.answer);
    if (correct < 0 || !key.why || ![q.question, ...q.options].every(s => parts[i+1].includes(s))) {
      throw Error('Расхождение в вопросе ' + q.id);
    }
    const choices = q.options.map((option, j) =>
      '<label class="choice"><input required type="radio" name="' + q.id + '" value="' + j +
      '"><span>' + 'АБВГД'[j] + '. ' + escape(option) + '</span></label>').join('');
    return '<fieldset data-key="' + correct + '"><legend>Вопрос ' + (i+1) + '</legend>' +
      '<p><strong>' + escape(q.question) + '</strong></p>' + choices +
      '<div class="feedback" hidden><strong></strong><p>' + escape(key.why) + '</p></div></fieldset>';
  });
  const extra = source.match(/^## Дополнительно[\s\S]*?(?=^\[Сверить решение)/m)?.[0];
  return render(parts[0], base + 'check.md') + '<form id="quiz">' + blocks.join('') +
    '<p role="status" id="score"></p><div class="actions"><button type="submit">Проверить ответы</button>' +
    '<button type="reset" class="outline">Пройти ещё раз</button></div></form>' +
    (extra ? render(extra, base + 'check.md') : '') +
    '<p><a href="#review">Сверить решение и ответы с разбором</a></p>' +
    '<p><a href="#lab">Вернуться к практикуму</a></p>';
}

// Для каждого примера берём результат того же проверяющего кода, что и у CLI.
function evidenceExercise() {
  const cases = JSON.parse(execFileSync(process.env.PYTHON || 'python3',
    ['scripts/m02_cases.py'], {encoding:'utf8'}));
  const options = cases.map((row,i) => '<option value="' + i + '">' + escape(row.name) + '</option>').join('');
  const views = cases.map((row,i) => {
    const result = row.result;
    const lines = (result.sources ?? []).map(line =>
      '<li><code>' + escape(line.id) + '</code> ' + escape(line.text) + '</li>').join('');
    return '<div class="case" ' + (i ? 'hidden' : '') + '><pre>' +
      escape(JSON.stringify(row.answer,null,2)) + '</pre><details><summary>Сверить с проверкой Harness</summary>' +
      '<p><b>' + escape(result.status) + '</b> · Схема ' + result.schema + ' · Ссылки ' +
      result.references + '</p><p>' + escape(result.issues.join(' ')) + '</p>' +
      (lines ? '<ul>' + lines + '</ul><p>Найдите в каждой строке номер заказа и действие. ' +
        'Какое слово в claim вы можете подтвердить?</p>' : '') + '</details>' +
      '<label>Ваш вывод и основание<textarea rows="3" aria-label="Ваш вывод. ' + escape(row.name) + '"></textarea></label></div>';
  }).join('');
  return '<section id="evidence"><h2>Проверка по журналу</h2>' +
    '<p>Выберите ответ. Сначала предскажите результат. Затем откройте отчёт для этой версии. ' +
    'Для двух последних вариантов изменено только поле evidenceIds.</p>' +
    '<label>Вариант <select id="sample">' + options + '</select></label>' + views +
    '<p>Заметки хранятся до закрытия страницы. Сохраните их для М03.</p>' +
    '<button type="button" id="notes">Скачать заметки</button></section>';
}

function video(id) {
  const media = base + 'media/' + id;
  const transcript = read(media + '.md').split(/^## /m).slice(1).map(s => '## ' + s).join('');
  const vtt = read(media + '.vtt');
  const end = [...vtt.matchAll(/--> 00:(\d+):(\d+)\.(\d+)/g)].at(-1);
  const seconds = Number(end[1])*60 + Number(end[2]) + Math.round(Number('0.' + end[3]));
  const duration = Math.floor(seconds/60) + ':' + String(seconds % 60).padStart(2, '0');
  return '<figure><video controls playsinline preload="metadata" src="media/' + id +
    '.mp4" aria-label="Демонстрация с пояснениями"><track kind="captions" srclang="ru" label="Русский" ' +
    'src="data:text/vtt;charset=utf-8,' + encodeURIComponent(vtt) + '"></video>' +
    '<figcaption>Без звука · ' + duration + ' · Пояснения в кадре</figcaption></figure>' +
    '<details><summary>Прочитать демонстрацию по шагам</summary>' + render(transcript, media + '.md') +
    '<p><a download href="media/' + id + '.vtt">Скачать субтитры VTT</a></p></details>';
}

const nav = [];
const articles = [];
for (const [file, id] of pages) {
  const source = read(file);
  const [, title, body] = source.match(/^# ([^\n]+)\n([\s\S]*)$/);
  const number = sections.indexOf(id) + 1;
  const name = ({lab: 'Практикум', check: 'Самопроверка', review: 'Разбор'})[id] || title;
  const label = lectures.includes(id) ? 'Лекция ' + number + ' из 5' : name;
  nav.push('<a href="#' + id + '"><span>0' + number + '</span>' + escape(name) + '</a>');
  let main = id === 'check' ? quiz(body) : render(body, file);
  if (moduleId === 'm02' && id === 'lab') {
    const marker = main.indexOf('<h2>4.');
    if (marker === -1) throw Error('В практикуме не найден четвёртый шаг');
    main = main.slice(0,marker) + evidenceExercise() + main.slice(marker);
  }
  const intro = id === 'lab' ? '<aside>В архиве можно пройти практикум по готовым журналам. ' +
    'Нажимайте на имена файлов, чтобы читать их здесь. Команды выполняйте из папки с файлом course.py.</aside>' : '';
  articles.push('<article hidden id="' + id + '"><div class="eyebrow">' + label + '</div>' +
    '<h1 tabindex="-1">' + escape(title) + '</h1>' + intro +
    (lectures.includes(id) ? video(id) : '') + main + '</article>');
}

// Схема из README доступна и без загрузки Mermaid.
function asTimeline(diagram) {
  const names = new Map();
  const lines = [];
  for (const raw of diagram.split('\n')) {
    const name = raw.trim().match(/^participant (\w+) as (.*)$/);
    if (name) names.set(name[1], name[2]);
    const step = raw.trim().match(/^(\w+)(->>|-->>|--x)(\w+):\s*(.*)$/);
    if (step) {
      const [, from, arrow, to, event] = step;
      lines.push('| ' + names.get(from) + ' | ' + (arrow === '--x' ? 'Не доставлено' : names.get(to)) +
        ' | ' + event + ' |');
    }
    const note = raw.trim().match(/^Note over (\w+):\s*(.*)$/);
    if (note) lines.push('| ' + names.get(note[1]) + ' | | ' + note[2] + ' |');
  }
  return lines.length ? '| Источник | Получатель | Событие |\n| --- | --- | --- |\n' + lines.join('\n') : diagram;
}
// Внутренние ссылки справки могут добавить в коллекцию открываемые файлы кода.
const templates = [];
for (const [file, text] of resources) {
  let html = '<template data-path="' + escape(file) + '">' + escape(text) + '</template>';
  if (file.endsWith('.md')) {
    const doc = text.replace(/```mermaid[\s\S]*?```/g, asTimeline);
    html += '<template data-reference="' + escape(file) + '">' + render(doc, file) + '</template>';
  }
  templates.push(html);
}
const files = templates.join('\n');

const css = `
:root { color-scheme:light; --ink:#112b39; --sea:#006654; --line:#d5e0dc; --bg:#f8f8f4; }
* { box-sizing:border-box }
body { margin:0; color:var(--ink); background:var(--bg); font:18px/1.65 system-ui,-apple-system,sans-serif }
a { color:var(--sea); text-decoration-thickness:1px; text-underline-offset:3px }
a:hover { text-decoration-thickness:2px }
:focus-visible { outline:3px solid #e78a38; outline-offset:3px }
.layout { display:grid; grid-template-columns:310px minmax(0,1fr); max-width:1420px; margin:auto }
header { position:sticky; top:0; background:#102938; height:100vh; padding:38px 21px; overflow:auto; color:white }
.brand { display:block; font-size:23px; line-height:1.28; font-weight:690; letter-spacing:-.5px; padding:0 12px; color:white; text-decoration:none }
header p,.eyebrow { font-size:13px; font-weight:700; letter-spacing:.09em; text-transform:uppercase; color:var(--sea) }
header p { color:#80e7ca; margin:34px 12px 14px }
nav a { display:flex; gap:13px; padding:11px 12px; margin:3px 0; font-size:15px; line-height:1.45; color:#e4efef; text-decoration:none; border-radius:6px }
nav a:nth-child(6) { margin-top:23px }
nav a:hover { background:#234055 }
nav a[aria-current] { color:white; background:#145749; box-shadow:inset 3px 0 #61e7c2 }
nav span { color:#8cdcc7; font:14px/1.6 ui-monospace,Menlo,monospace }
header small { display:block; margin:32px 12px; color:#bdd1d5; font-size:13px }
#menu { display:none }
main { width:100%; max-width:960px; margin:auto; margin-top:0; padding:48px clamp(22px,6vw,78px) 100px; overflow-wrap:anywhere }
h1,h2,h3 { line-height:1.22; text-wrap:balance }
h1 { margin:.28em 0 .7em; font-size:clamp(34px,4vw,47px); letter-spacing:-.04em }
h1:focus { outline:none }
h2 { font-size:1.52em; letter-spacing:-.02em; margin:1.65em 0 .8em }
li { margin:.42em 0 }
ul,ol { padding-left:1.5em }
pre,code { font: .9em/1.65 ui-monospace,Menlo,Consolas,monospace }
code { padding:.1em .2em; border-radius:4px; background:#e3ede8 }
pre { margin:1.2em 0; padding:18px 22px; background:#102938; border-radius:7px; color:#e7f2ef; overflow:auto }
pre code { color:inherit; background:none; padding:0; font-size:1em }
.table { overflow:auto; margin:24px 0 }
table { width:100%; border-collapse:collapse; text-align:left; font-size:.91em; overflow-wrap:normal }
th,td { padding:11px; vertical-align:top; border:1px solid var(--line); min-width:105px }
th { background:#e5efeb }
figure { margin:16px 0 0 }
video { display:block; width:100%; aspect-ratio:16/9; border-radius:7px; background:#102938 }
figcaption { font-size:14px; color:#486267; margin:9px 0 }
aside,details { background:#ebf1ed; border-left:3px solid var(--sea); padding:14px 20px; margin-bottom:30px }
summary { color:var(--sea); font-weight:640; cursor:pointer }
#evidence { padding:0 20px 20px; margin:24px 0; border:1px solid var(--sea); border-radius:9px }
#evidence pre { white-space:pre-wrap; overflow-wrap:anywhere }
#evidence textarea,#sample { font:inherit; border:1px solid #6b8179; background:#fff; border-radius:5px; padding:7px; max-width:100% }
#evidence textarea { display:block; width:100%; resize:vertical }
button { border:1px solid var(--sea); border-radius:6px; background:var(--sea); padding:11px 18px; color:white; font:600 16px system-ui; cursor:pointer }
button:hover { filter:brightness(.93) }
button.outline { background:var(--bg); color:var(--sea) }
button:disabled { opacity:.56; cursor:default }
.actions { display:flex; flex-wrap:wrap; gap:14px; align-items:center }
fieldset { margin:32px 0; padding:0 22px 22px; border:1px solid #b5cfc6; border-radius:9px; min-width:0 }
legend { padding:0 9px; font-weight:700; color:var(--sea) }
.choice { display:flex; padding:12px; gap:10px; align-items:baseline; margin:6px 0; border:1px solid var(--line); border-radius:6px; cursor:pointer }
.choice:has(input:checked) { background:#e2eee8; border-color:var(--sea) }
input { accent-color:var(--sea); transform:scale(1.3); flex:none }
.choice.good,.feedback { background:#ddf0e2; color:#10472f }
.choice.bad,.bad .feedback { background:#f9e8d8; color:#773410 }
.feedback { padding:14px; margin-top:18px; border-radius:6px }
.feedback p { margin:5px 0 }
.todo { list-style:none; margin-left:-1.3em }
.todo input { margin-right:12px }
.todo label { cursor:pointer }
dialog { width:min(900px,96vw); background:var(--bg); color:var(--ink); border:none; border-radius:10px; padding:24px; overflow-wrap:anywhere }
dialog::backdrop { background:#0b2338aa }
dialog pre { white-space:pre-wrap }
#content { max-height:65vh; overflow:auto; margin:15px 0 }
#content h1 { font-size:1.55em }
.choice:has(input:checked).bad { background:#f9e8d8; border-color:#a44c14 }
.choice:has(input:checked).good { background:#ddf0e2 }
@media(max-width:850px) {
  .layout { display:block }
  header { height:auto; position:static; padding:19px 16px }
  .brand { display:inline-block; max-width:65%; font-size:18px; padding:0 }
  #menu { display:block; float:right; padding:9px; font-size:14px }
  nav,header p,header small { display:none }
  header.open nav { display:block; margin-top:16px }
  main { padding:27px 18px 70px }
  body { font-size:17px }
  fieldset { padding:0 12px 14px }
}
@media print {
  header,video,figcaption,button { display:none }
  .layout { display:block }
  main { padding:0 }
  pre { white-space:pre-wrap; color:black; background:white }
}
`;

// Этот код попадёт в index.html. Все страницы и журналы уже находятся в документе.
function init() {
  const one = selector => document.querySelector(selector);
  const all = selector => [...document.querySelectorAll(selector)];
  const articles = all('main article');
  const header = one('header');
  const menu = one('#menu');
  const form = one('#quiz');
  const score = one('#score');
  const dialog = one('dialog');
  const references = new Map(all('template[data-reference]').map(t => [t.dataset.reference, t.content]));
  const sources = new Map(all('template[data-path]').map(t => [t.dataset.path, t.content.textContent]));

  function openMenu(open) {
    header.classList.toggle('open', open);
    menu.setAttribute('aria-expanded', String(open));
  }
  menu.addEventListener('click', () => openMenu(!header.classList.contains('open')));

  function route() {
    const page = articles.find(a => a.id === location.hash.slice(1)) || articles[0];
    for (const article of articles) {
      article.hidden = article !== page;
      if (article.hidden) article.querySelector('video')?.pause();
    }
    for (const link of all('nav a')) {
      if (link.hash === '#' + page.id) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    }
    if (dialog.open) dialog.close();
    openMenu(false);
    const title = page.querySelector('h1');
    document.title = title.textContent + ' · ' + document.body.dataset.module;
    title.focus({preventScroll:true});
    window.scrollTo(0,0);
  }
  window.addEventListener('hashchange', route);
  header.addEventListener('click', event => {
    const link = event.target.closest('a');
    if (link && link.hash === location.hash) {
      event.preventDefault();
      route();
    }
  });

  // Браузеры обрабатывают .jsonl по-разному. Содержимое можно прочитать прямо в окне.
  document.addEventListener('click', event => {
    if (dialog.open && event.target.closest('a[href^="#"]')) dialog.close();
    if (event.target.closest('#review a[href="#check"]')) form.reset();
    const link = event.target.closest('a[data-file]');
    if (!link || event.metaKey || event.ctrlKey) return;
    event.preventDefault();
    const file = link.getAttribute('href');
    one('#filename').textContent = file;
    const content = one('#content');
    if (references.has(file)) content.replaceChildren(references.get(file).cloneNode(true));
    else {
      const pre = document.createElement('pre');
      pre.textContent = sources.get(file);
      content.replaceChildren(pre);
    }
    const download = one('#download');
    download.href = 'data:text/plain;charset=utf-8,' + encodeURIComponent(sources.get(file));
    download.download = file.split('/').pop();
    if (!dialog.open) dialog.showModal();
    one('#content').scrollTop = 0;
  });
  const groups = [...form.querySelectorAll('fieldset')];
  const submit = form.querySelector('button[type=submit]');
  form.addEventListener('submit', event => {
    event.preventDefault();
    let hits = 0;
    for (const group of groups) {
      const current = group.querySelector('input:checked');
      const labels = group.querySelectorAll('label');
      const correct = labels[Number(group.dataset.key)];
      const passed = current.value === group.dataset.key;
      if (passed) hits++;
      else current.closest('label').classList.add('bad');
      correct.classList.add('good');
      group.classList.toggle('bad', !passed);
      const feedback = group.querySelector('.feedback');
      feedback.hidden = false;
      feedback.querySelector('strong').textContent = passed
        ? 'Верно. ' + correct.textContent
        : 'Вы выбрали «' + current.closest('label').textContent + '». Верный ответ «' + correct.textContent + '». ';
      group.disabled = true;
    }
    score.textContent = 'Правильных ответов ' + hits + ' из ' + groups.length + '.';
    submit.disabled = true;
    groups[0].scrollIntoView({block:'start'});
  });
  form.addEventListener('reset', () => {
    for (const group of groups) {
      group.disabled = false;
      group.classList.remove('bad');
      group.querySelector('.feedback').hidden = true;
      for (const label of group.querySelectorAll('label')) label.classList.remove('bad','good');
    }
    score.textContent = '';
    submit.disabled = false;
    if (location.hash === '#check') {
      groups[0].querySelector('input').focus({preventScroll:true});
      groups[0].scrollIntoView({block:'start'});
    }
  });
  const select = one('#sample');
  if (select) {
    const variants = all('.case');
    select.addEventListener('change', () => {
      variants.forEach((v,i) => { v.hidden = i !== select.selectedIndex; });
    });
    one('#notes').addEventListener('click', () => {
      const notes = variants.map((v,i) => ({
        variant: select.options[i].text, answer: JSON.parse(v.querySelector('pre').textContent),
        note: v.querySelector('textarea').value
      }));
      const file = new Blob([JSON.stringify(notes,null,2)], {type:'application/json'});
      const download = document.createElement('a');
      download.href = URL.createObjectURL(file);
      download.download = 'm02-notes.json';
      download.click();
      setTimeout(() => URL.revokeObjectURL(download.href), 2000);
    });
  }
  route();
}

const html = `<!doctype html>
<html lang="ru">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; media-src 'self' file: data:; img-src data:; base-uri 'none'">
<title>${moduleLabel} · ИИ в разработке глазами инженера</title>
<style>${css}</style>
</head>
<body data-module="${moduleLabel}">
<div class="layout">
<header>
<button id="menu" aria-expanded="false" aria-controls="pages">Разделы</button>
<a class="brand" href="#l01">ИИ в разработке глазами инженера</a>
<p>Модуль ${moduleId.slice(1)} · Orders</p>
<nav id="pages" aria-label="Содержание модуля">${nav.join('\n')}</nav>
<small>Офлайн-версия<br>Для ссылок со знаком ↗ нужен интернет.</small>
</header>
<main>
<noscript>Включите JavaScript для перехода между лекциями и самопроверки. Для чтения без JavaScript откройте файлы в ${base}.</noscript>
${articles.join('\n')}
</main>
</div>
<dialog aria-labelledby="filename">
<form method="dialog" class="actions">
<button type="submit" class="outline" autofocus>Закрыть</button>
<strong id="filename"></strong>
</form>
<div id="content" tabindex="0"></div>
<a id="download" download>Сохранить файл</a>
</dialog>
${files}
<script>(${init.toString()})();</script>
</body>
</html>
`;
mkdirSync(dest, { recursive: true });
writeFileSync(dest + '/index.html', html);
console.log(dest + '/index.html · Разделов ' + articles.length + ' · Встроенных файлов ' + resources.size);
