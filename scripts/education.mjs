// Рендерит семь занятий. Публикация выполняется в редакторе школы.
import { createRequire } from "node:module";
import { readFileSync, writeFileSync, mkdirSync, existsSync } from "node:fs";
import { createHash } from "node:crypto";
import { posix } from "node:path";

const { marked } = createRequire(import.meta.url)("marked");
const read = file => readFileSync(file, "utf8");
const out = "dist/education";
const base = "https://github.com/proselytear/ai-engineering-for-devs";
const mod = JSON.parse(read("course/catalog.yml")).modules[0];
const files = base + "/releases/download/" + mod.version + "/";
const index = [];
mkdirSync(out, {recursive:true});

for (const lesson of mod.lessons) {
  const name = lesson.id + ".html";
  const directory = posix.dirname(lesson.source);
  const lecture = lesson.id.match(/-(l\d\d)$/)?.[1];
  const intro = [];
  if (lesson.position === 1) {
    intro.push("В этом модуле пять лекций, практикум и самопроверка. Можно пройти всё в браузере. Для опыта с работающим сервисом понадобятся Python 3.11+ и JDK 21.");
    intro.push("[Программа курса](" + base + "/blob/main/course.md) · [Модуль целиком для работы без сети](" + files + "m01-offline.zip)");
  }
  if (lecture) {
    intro.push("[Видео без звука, MP4](" + files + lecture + ".mp4) · [Текст с таймкодами](../media/" + lecture + ".md)");
  } else if (lesson.id === "m01-lab") {
    intro.push("[Скачать стартовый комплект](" + files + "m01-start.zip) · [Как запустить стенд](../../start.md)");
  }
  let md = read(lesson.source).replace(/^# .+\n+/, "");
  if (lesson.id === "m01-check") {
    md = md.split("## Вопрос 1")[0].replaceAll("- [ ] ", "- ");
    md += "Оба ответа можно проверить повторно, без ограничения числа попыток. Для отметки о полном прохождении нужны два верных ответа. [Откройте разбор после попытки](review.md).\n";
    md += "\n[Пройти тест с повтором в автономной версии](" + files + "m01-offline.zip). После распаковки откройте index.html и выберите самопроверку.\n";
  }
  const html = marked.parse([...intro,md].join("\n\n")).replace(/href="([^"]+)"/g, (all, link) => {
    if (link.startsWith("https://")) return all;
    const dest = posix.join(directory, link);
    if (!existsSync(dest) || dest.startsWith("../")) throw Error(link);
    return 'href="' + base + '/blob/main/' + dest + '"';
  });
  const sha256 = createHash("sha256").update(html).digest("hex");
  const path = out + "/" + name;
  if (!existsSync(path) || read(path) !== html) {
    writeFileSync(path, html);
    console.log("Обновлено",name);
  }
  index.push({id:lesson.id, title:lesson.title, file:name, sha256});
}
writeFileSync(out + "/lessons.json",JSON.stringify(index,null,2) + "\n");
const bank = JSON.parse(read("course/questions.json"));
const answers = JSON.parse(read("course/answers.json"));
const test = bank.filter(q => q.lesson === "m01-check").map(q => ({
  ...q, ...answers.find(key => key.id === q.id)
}));
writeFileSync(out + "/test.json",JSON.stringify(test,null,2) + "\n");
