"""Случаи для B1 и проверка продукта, без вызова модели."""
import json
from http.client import HTTPConnection
from urllib.parse import parse_qs, urlencode


def require(ok, message):
    if not ok:
        raise ValueError(message)


def groups(rows):
    """Проверить ручную разметку и разделение наборов до вызова помощника."""
    require(type(rows) is list and len(rows) == 4, "Нужны регрессия и три новые группы")
    result, all_notes, faults = [], [], set()
    for i, row in enumerate(rows):
        require(type(row) is dict and set(row) == {"q", "notes", "expected", "altered"},
                f"G{i}: нужны q, notes, expected, altered")
        q = row["q"]
        require(type(q) is str and (q == "" if not i else bool(q.strip())),
                f"G{i}: пустой q допустим только в G0")
        require(type(row["notes"]) is list and 1 <= len(row["notes"]) <= 8,
                f"G{i}: нужна группа из 1–8 заметок")
        notes = []
        for pair in row["notes"]:
            require(type(pair) is list and len(pair) == 2 and
                    all(type(x) is str and len(x) <= 64 for x in pair)
                    and pair[0] and pair[0].strip(" ") == pair[0],
                    f"G{i}: задайте пару строк title после A и body")
            note = dict(id=len(all_notes)+1, title=pair[0], body=pair[1])
            notes.append(note)
            all_notes.append(note)
        for key in ("expected", "altered"):
            status, ids = row[key]
            require(type(status) is int and type(ids) is list
                    and all(type(x) is int for x in ids) and sorted(set(ids)) == ids
                    and set(ids) <= {n["id"] for n in notes}, f"G{i}: проверьте статус, порядок и id")
        expected, bad = row["expected"], row["altered"]
        matches = [n["id"] for n in notes if q in n["title"]]
        if i == 0:
            require(expected == [400, []] and bad == [200, []], "G0: сохраните регрессию пустого q")
        else:
            require(matches and expected == [200, matches], f"G{i}: пересчитайте эталон по B1")
            diff = set(matches) ^ set(bad[1])
            require(bad[0] == 200 and len(diff) == 1, f"G{i}: исказите ровно один id")
            note = all_notes[diff.pop()-1]
            title = note["title"]
            if q in title[1:-1] and note["id"] in matches:
                faults.add("middle")
            elif q not in title and q in note["body"] and q.lower() not in title.lower():
                faults.add("body")
            elif q not in title and q.lower() in title.lower() and q not in note["body"]:
                faults.add("case")
            else:
                raise ValueError(f"G{i}: проверьте причину подмены")
        result.append(dict(q=q, notes=notes, expected=expected, altered=bad))
    require(len(faults) == 3, "Нужны три причины: body, регистр, пропуск подстроки в середине")
    require(len({g["q"] for g in result}) == 4, "Повтор q")
    for g in result[1:]:
        require(all(g["q"].lower() not in (n["title"] + "\n" + n["body"]).lower()
                    for n in all_notes if n not in g["notes"]), "Группы пересекаются по q")
    return result


def localhost(method, path, body=None, *, port=8080):
    client = HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        payload = json.dumps(body).encode() if body is not None else None
        client.request(method, path, payload, {"Content-Type": "application/json"})
        response = client.getresponse()
        # Не сохраняем содержимое чужой базы или текст ошибки приложения.
        return response.status, json.loads(response.read()) if response.status in (200, 201) else None
    finally:
        client.close()


def verify(cases, request, checks):
    """Только на отдельном пустом процессе. DELETE и очистки чужой базы нет."""
    def expect(method, suffix, status, expected=None, body=None):
        path = "/notes" + suffix
        code, result = request(method, path, body)
        ok = code == status and json.dumps(result, sort_keys=True) == json.dumps(expected, sort_keys=True)
        check = dict(method=method, path=path, expected=status, observed=code, ok=ok)
        if suffix.startswith("?") and status == 200:
            check["expected_ids"] = [n["id"] for n in expected]
            if type(result) is list and all(type(n) is dict and type(n.get("id")) is int for n in result):
                check["observed_ids"] = [n["id"] for n in result]
        checks.append(check)
        detail = (f"ожидали HTTP {status}, получили {code}" if code != status else
                  f"HTTP {code}, расходится содержимое ответа")
        require(ok, f"{method} {path}: {detail}. Проверьте пустой старт, id, порядок и поля.")

    expect("GET", "", 200, [])
    notes = [n for g in cases for n in g["notes"]]
    for n in notes:
        expect("POST", "", 201, n, dict(title="  " + n["title"] + " ", body=n["body"]))
    first = notes[0]
    expect("PUT", "/1", 200, dict(id=1, title="Two  words", body="  put "),
           dict(title=" Two  words ", body="  put "))
    expect("GET", "/1", 200, dict(id=1, title="Two  words", body="  put "))
    expect("PUT", "/1", 200, first, dict(title=first["title"], body=first["body"]))
    for method, suffix in (("PUT", "/1"), ("POST", "")):
        expect(method, suffix, 400, body=dict(title="  ", body="changed"))
        expect("GET", "", 200, notes)
    for g in cases:
        status, ids = g["expected"]
        expected = [n for n in notes if n["id"] in ids] if status == 200 else None
        expect("GET", "?" + urlencode({"q": g["q"]}), status, expected)
    # Непустой q без совпадений и строка из пробела отличаются от пустого параметра.
    absent = "NoMatch"
    while any(absent in n["title"] or absent in n["body"] for n in notes):
        absent += "X"
    expect("GET", "?" + urlencode({"q": absent}), 200, [])
    expect("GET", "?q=%20", 200, [n for n in notes if " " in n["title"]])
    expect("GET", "", 200, notes)


def example_api(fault=False):
    """Два учебных двойника. Второй ошибочно ищет в body."""
    state = []

    def request(method, path, body):
        if method == "GET":
            if path == "/notes/1":
                return 200, state[0]
            if path == "/notes":
                return 200, state
            q = parse_qs(path.split("?")[1], keep_blank_values=True)["q"][0]
            if not q:
                return 400, None
            return 200, [n for n in state if q in n["title"] or (fault and q in n["body"])]
        title = body["title"].strip(" ")
        if not title:
            return 400, None
        if method == "PUT":
            state[0] = dict(id=1, title=title, body=body["body"])
            return 200, state[0]
        state.append(dict(id=len(state)+1, title=title, body=body["body"]))
        return 201, state[-1]

    return request
