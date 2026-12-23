import argparse
import json
from pathlib import Path
import sqlite3

from . import build, check


def main():
    parser = argparse.ArgumentParser(description="Собрать учебное рабочее место из локального запуска")
    parser.add_argument("directory", type=Path)
    parser.add_argument("--check", action="store_true", help="Сверить уже собранную страницу")
    options = parser.parse_args()
    try:
        result = (check if options.check else build)(options.directory)
    except FileExistsError:
        parser.error("Нужен новый каталог. Для сверки существующей страницы укажите --check")
    except (RuntimeError, ValueError, OSError, sqlite3.Error, KeyError, TypeError, IndexError) as error:
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
