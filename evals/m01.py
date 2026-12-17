"""Независимая сверка события с контрактом учебного магазина."""

import json


def differences(scenario, facts):
    lost = scenario == "lost-response"
    if not lost and scenario != "two-purchases":
        raise ValueError("Неизвестный сценарий")
    expected = {"before": [], "client": [], "server": [], "orders": []}
    for index, instant in enumerate(["10:00:01", "10:00:08"], 1):
        key = {"time": instant, "requestId": f"r{index}"}
        order = 40 + index
        delivered = {"result": 201, "orderId": order}
        if index == 1 and lost:
            delivered = {"result": "timeout"}
        expected["client"].append({**key, **delivered})
        expected["server"].append({
            **key, "orderId": order, "status": 201, "sku": "BOOK", "quantity": 2
        })
        expected["orders"].append({
            "id": order, "status": "NEW", "sku": "BOOK", "quantity": 2, "totalMinor": 2 * 1250
        })

    for source, rows in expected.items():
        name = source + (".jsonl" if source in ("client", "server") else ".json")
        actual = facts[source]
        if not isinstance(actual, list):
            raise ValueError(f"{name} должен содержать список записей")
        if len(rows) != len(actual):
            yield {"source": name, "field": "число записей",
                   "expected": len(rows), "actual": len(actual)}
        for number, (want, got) in enumerate(zip(rows, actual), 1):
            if not isinstance(got, dict):
                raise ValueError(f"{name}, запись {number} должна быть объектом")
            for key in sorted(want.keys() | got.keys()):
                if key not in want or key not in got or json.dumps(want[key]) != json.dumps(got[key]):
                    yield {"source": f"{name}, запись {number}", "field": key,
                           "expected": want.get(key, "поле отсутствует"),
                           "actual": got.get(key, "поле отсутствует")}
