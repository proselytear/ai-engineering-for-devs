"""Дочерний процесс проверок. В sys.path добавляется только выбранный комплект и проверяющий."""
import json
from pathlib import Path
import sys


def dispatch(work, action, args):
    from product_checks import RUN, counts, new_lab, scenario, suite
    if action == "suite":
        return suite(work, args["variant"])
    if action == "harness":
        from harness_checks import harness
        return harness(work)

    if action == "init":
        from product import Lab
        if work.exists():
            raise FileExistsError(work)
        lab = Lab(work, legacy=True)
        lab.migrate()
        return {"inventory": lab.inventory(), "state": lab.snapshot(RUN)["state"]}

    if not work.is_file():
        raise FileNotFoundError(work)
    lab = new_lab(work)
    if action == "deploy":
        before = lab.inventory()
        lab.deploy(args["instance"], args["version"])
        return {"before": before, "after": lab.inventory()}
    if action == "sample":
        observed = scenario(lab, "C1", args["instance"])
        return {"inventory": lab.inventory(), "sample": observed}
    if action == "rollback":
        before = lab.snapshot(RUN)
        for instance in lab.inventory():
            lab.deploy(instance, "good")
        lab.rollback()
        reopened = new_lab(work)
        check = reopened.cancel("run-43", "rollback-check")
        after = reopened.snapshot(RUN)
        return {"inventory": reopened.inventory(), "probe": check["status"],
                "unchanged": before["api"] == 2 and after == {**before, "api": 1},
                "state": after["state"], "counts": counts(after),
                "neighbour": reopened.snapshot("run-43")["state"]}
    raise ValueError(f"Неизвестная проверка {action}")


if __name__ == "__main__":
    bundle, work, action, raw = sys.argv[1:]
    sys.path[0:0] = [str(Path(__file__).resolve().parent), bundle]
    print(json.dumps(dispatch(Path(work), action, json.loads(raw))))
