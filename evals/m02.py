"""Проверки М02. Поддерживаем только правила, используемые response.schema.json."""

import json
import math
import re


DRAFT = "https://json-schema.org/draft/2020-12/schema"
LINE = r"^L[1-9][0-9]*$"


def _object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Повторяется ключ {key!r}")
        result[key] = value
    return result


def _invalid_constant(value):
    raise ValueError(f"Недопустимое число {value!r}")


def _number(text):
    number = float(text)
    if not math.isfinite(number):
        _invalid_constant(text)
    return number


def decode(raw):
    """Одинаково строго читаем карточку, входные данные, схему и ответ."""
    try:
        value = json.loads(raw.decode("utf-8"), object_pairs_hook=_object,
                           parse_constant=_invalid_constant, parse_float=_number)
        # В JSON возможна запись одиночного суррогата через \uXXXX.
        json.dumps(value, ensure_ascii=False).encode("utf-8")
        return value
    except json.JSONDecodeError as error:
        raise ValueError(f"Ошибка JSON, строка {error.lineno}, столбец {error.colno}") from error
    except (UnicodeError, RecursionError) as error:
        raise ValueError("Проверьте кодировку UTF-8 и вложенность JSON") from error


def _check(rule, path, allowed):
    if not isinstance(rule, dict):
        raise ValueError(f"{path} должен быть объектом схемы")
    extra = sorted(rule.keys() - allowed)
    if extra:
        raise ValueError(f"{path} содержит неподдерживаемое правило {extra[0]!r}")


def _names(values):
    return (isinstance(values, list) and all(isinstance(item, str) for item in values)
            and len(set(values)) == len(values))


def _string_rule(rule, path):
    _check(rule, path, {"type", "minLength", "pattern", "enum"})
    size = rule.get("minLength", 0)
    if rule.get("type") != "string" or type(size) is not int or size < 0:
        raise ValueError(f"{path} требует type string и целый неотрицательный minLength")
    if "pattern" in rule and rule["pattern"] not in (r"\S", LINE):
        raise ValueError(f"{path} содержит неподдерживаемый pattern")
    if "enum" in rule and (not rule["enum"] or not _names(rule["enum"])):
        raise ValueError(f"{path}.enum должен перечислять разные строки")


def validate_schema(schema):
    _check(schema, "$", {"$schema", "title", "type", "properties", "required", "additionalProperties"})
    if (schema.get("$schema") != DRAFT or schema.get("type") != "object"
            or not isinstance(schema.get("title", ""), str)):
        raise ValueError("Нужна схема объекта draft 2020-12")
    props, required = schema.get("properties"), schema.get("required")
    if (not isinstance(props, dict) or not _names(required) or set(required) - props.keys()
            or "evidenceIds" not in required or schema.get("additionalProperties") is not False):
        raise ValueError("Проверьте properties, required и additionalProperties в схеме М02")
    for name, rule in props.items():
        path = f"properties.{name}"
        if isinstance(rule, dict) and rule.get("type") == "array":
            _check(rule, path, {"type", "items", "minItems", "uniqueItems"})
            size = rule.get("minItems", 0)
            if type(size) is not int or size < 0 or type(rule.get("uniqueItems", False)) is not bool:
                raise ValueError(f"Проверьте minItems и uniqueItems для {name}")
            _string_rule(rule.get("items"), f"{path}.items")
        else:
            _string_rule(rule, path)
    if props["evidenceIds"]["type"] != "array":
        raise ValueError("evidenceIds должен описывать массив строк")


def index_evidence(rows):
    if not isinstance(rows, list) or not rows:
        raise ValueError("В evidence.json нужен непустой список источников")
    index = {}
    for i, row in enumerate(rows):
        if (not isinstance(row, dict) or set(row) != {"id", "source", "text"}
                or not all(isinstance(v, str) and v.strip() for v in row.values())
                or not re.fullmatch(LINE, row["id"]) or row["id"] in index):
            raise ValueError(f"Проверьте evidence.json, запись {i + 1}, ID строк должны быть уникальны")
        index[row["id"]] = row
    return index


def _string_errors(value, rule, path):
    if not isinstance(value, str):
        yield f"{path} должен быть строкой"
    elif len(value) < rule.get("minLength", 0):
        yield f"{path} короче minLength"
    elif rule.get("pattern") == LINE and not re.fullmatch(LINE, value):
        yield f"{path} должен содержать ID строки вида L1"
    elif rule.get("pattern") == r"\S" and not value.strip():
        yield f"{path} не содержит текста"
    elif "enum" in rule and value not in rule["enum"]:
        yield f"{path} должен принимать одно из значений {', '.join(rule['enum'])}"


def _errors(answer, schema):
    if not isinstance(answer, dict):
        yield "Ответ должен быть объектом JSON"
        return
    for name in schema["required"]:
        if name not in answer:
            yield f"Отсутствует обязательное поле {name}"
    for name in sorted(answer):
        rule = schema["properties"].get(name)
        value = answer[name]
        if rule is None:
            yield f"Лишнее поле {name!r}"
        elif rule["type"] == "string":
            yield from _string_errors(value, rule, name)
        elif not isinstance(value, list):
            yield f"{name} должен быть массивом"
        else:
            if len(value) < rule.get("minItems", 0):
                yield f"В {name} меньше элементов, чем требует minItems"
            seen = set()
            for i, item in enumerate(value):
                yield from _string_errors(item, rule["items"], f"{name}[{i}]")
                if rule.get("uniqueItems") and isinstance(item, str):
                    if item in seen:
                        yield f"{name}[{i}] повторяет значение {item!r}"
                    seen.add(item)


def classify(raw, schema, evidence):
    """evidence уже проиндексирован. Решение о смысле принимает читатель."""
    validate_schema(schema)
    try:
        answer = decode(raw)
    except ValueError as error:
        issues = [str(error)]
    else:
        issues = list(_errors(answer, schema))
    if issues:
        return {"status": "SCHEMA_ERROR", "schema": "FAIL", "references": "SKIPPED", "issues": issues}

    sources = []
    for line in answer["evidenceIds"]:
        if line in evidence:
            sources.append(evidence[line])
        else:
            issues.append(f"В evidence.json нет строки {line}")
    return {
        "status": "REFERENCE_ERROR" if issues else "REVIEW",
        "schema": "PASS", "references": "FAIL" if issues else "PASS", "issues": issues,
        "answer": answer, "sources": sources,
    }
