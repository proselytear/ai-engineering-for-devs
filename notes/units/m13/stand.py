"""Одноразовый контур. Команды владельца отделены от ограниченной сессии инструмента."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import queue
import re
import secrets
import subprocess as sp
import threading
import time

HERE = Path(__file__).resolve().parent
PSQL = ["psql", "-XqAtw", "-v", "ON_ERROR_STOP=1", "-d", "postgres"]


class Problem(Exception):
    """Только фиксированные сообщения. Не включаем stderr, ответы Vault или SQL."""


def check(ok, msg):
    if not ok:
        raise Problem(msg)


def call(cmd, data="", timeout=15):
    try:
        p = sp.run(cmd, input=data.encode("utf-8"), capture_output=True, timeout=timeout)
    except (OSError, sp.TimeoutExpired):
        raise Problem("Команда недоступна или превышен срок ожидания.") from None
    check(p.returncode == 0, "Команда не выполнена.")
    return p.stdout.decode("utf-8").strip()


def local_only():
    host = os.getenv("DOCKER_HOST")
    if not host or os.getenv("DOCKER_CONTEXT"):
        host = call(["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"])
    check(host.startswith(("unix://", "npipe://")), "Нужен локальный Docker.")


class Owner:
    def __init__(self):
        self.name = "notesm13" + secrets.token_hex(10)
        self.cmd = ["docker", "compose", "-p", self.name, "-f", str(HERE / "compose.yaml")]
        self.stage = "запуск Compose"

    def db(self, sql):
        return call(self.cmd + ["exec", "-T", "db", *PSQL, "-U", "postgres"], sql + "\n")

    def vault(self, *args, data=""):
        return call(self.cmd + ["exec", "-T", "vault", "vault", *args], data)

    def start(self):
        call(self.cmd + ["up", "-d", "--pull", "never", "--no-build"], timeout=75)
        self.stage = "готовность базы и Vault"
        for _ in range(45):
            try:
                self.vault("status")
                if self.db("SELECT NOT pg_is_in_recovery() AND current_setting('listen_addresses')='127.0.0.1';") == "t":
                    return
            except Problem:
                pass
            time.sleep(0.5)
        raise Problem("Не дождались локальных служб.")

    def issue(self, b1, b2):
        """Инициализация источника. Привилегии владельца не попадают в Hooks."""
        self.stage = "инициализация PostgreSQL"
        password = secrets.token_hex(24)
        self.db(f"\\set broker_password {password}\n\\set b1 {b1.encode().hex()}\n"
                f"\\set b2 {b2.encode().hex()}\n" + (HERE / "source.sql").read_text(encoding="utf-8"))
        self.stage = "настройка Vault и подключения к PostgreSQL"
        self.vault("secrets", "enable", "database")
        self.vault("write", "database/config/notes", "-", data=json.dumps({
            "plugin_name": "postgresql-database-plugin", "allowed_roles": ["b1"],
            "connection_url": "postgresql://{{username}}:{{password}}@127.0.0.1:5432/postgres?sslmode=disable",
            "username": "broker", "password": password,
        }))
        self.stage = "динамическая роль"
        self.vault("write", "database/roles/b1", "-", data=json.dumps({
            "db_name": "notes", "default_ttl": "10m", "max_ttl": "10m",
            "creation_statements": [
                """CREATE ROLE "{{name}}" LOGIN PASSWORD '{{password}}' VALID UNTIL '{{expiration}}';""",
                'GRANT b_reader TO "{{name}}";'],
            "revocation_statements": [
                'ALTER ROLE "{{name}}" NOLOGIN;',
                "INSERT INTO docs.ended(actor) VALUES ('{{name}}');"],
        }))
        self.vault("policy", "write", "executor", "-",
                   data='path "database/creds/b1" { capabilities = ["read"] }')
        self.stage = "выдача для исполнителя"
        token = self.vault("token", "create", "-policy=executor", "-no-default-policy",
                           "-ttl=12m", "-display-name=executor", "-field=token")
        check(token and "\n" not in token, "Пустой токен.")
        result = json.loads(call(self.cmd + ["exec", "-T", "vault", "sh", "-ec",
            'IFS= read -r VAULT_TOKEN; test -n "$VAULT_TOKEN"; export VAULT_TOKEN; '
            'exec vault read -format=json database/creds/b1'], token + "\n"))
        self.lease = result["lease_id"]
        self.actor = result["data"]["username"]
        check(re.fullmatch(r"[a-zA-Z0-9._-]{1,63}", self.actor), "Некорректное временное имя.")
        check(self.lease.startswith("database/creds/b1/"), "Неверная аренда.")
        key = result["data"]["password"]
        check(key and "\n" not in key, "Некорректный пароль.")
        self.stage = "проверка прав"
        check(self.db(f"""SELECT rolcanlogin AND NOT rolsuper AND NOT rolcreaterole
             AND has_table_privilege(oid,'docs.source','SELECT')
             AND NOT has_table_privilege(oid,'docs.revisions','SELECT')
             AND NOT has_table_privilege(oid,'docs.permit','INSERT,UPDATE,DELETE')
             FROM pg_roles WHERE rolname='{self.actor}';""") == "t", "Права отличаются от ожидаемых.")
        return key, (password, key, self.lease, token)

    def grant(self, expire):
        self.stage = "активация владельцем"
        seconds = 12 if expire else 300
        self.db(f"INSERT INTO docs.permit VALUES ('{self.actor}','B1',"
                f"statement_timestamp()+interval '{seconds} seconds',false);")

    def stop_grant(self, expire):
        self.stage = "окончание допуска"
        if expire:
            left = self.db("SELECT extract(epoch FROM until_at-clock_timestamp()) FROM docs.permit;")
            time.sleep(min(max(float(left), 0), 12) + 0.1)
        else:
            check(self.db("UPDATE docs.permit SET withdrawn=true WHERE rev='B1' "
                          "AND until_at > statement_timestamp() RETURNING withdrawn;") == "t",
                  "Срок уже истёк. Досрочный отзыв не проверен.")

    def revoke(self, pid):
        self.stage = "закрытие сеанса и отзыв аренды"
        check(self.db(f"SELECT count(*) FROM pg_stat_activity WHERE pid={int(pid)} "
                      f"AND usename='{self.actor}';") == "0", "Прежний сеанс ещё жив.")
        self.vault("write", "sys/leases/revoke", "-", data=json.dumps({
            "lease_id": self.lease, "sync": True,
        }))
        check(self.db(f"""SELECT NOT rolcanlogin AND by_role='broker'
              FROM pg_roles JOIN docs.ended ON actor=rolname
              WHERE rolname='{self.actor}';""") == "t", "Нет подтверждения запрета входа в БД.")
        print("Сеанс закрыт. Отзыв Vault подтверждён в БД: broker, rolcanlogin=false.")


class Reader:
    """Один процесс psql. Снаружи можно запросить только заранее заданный текст B1."""
    def __init__(self, cmd, actor, key):
        self.process = sp.Popen(cmd + ["exec", "-T", "reader", "sh", "-ec",
            'IFS= read -r PGPASSWORD; export PGPASSWORD; exec "$@"', "reader",
            *PSQL, "-h", "127.0.0.1", "-U", actor],
            stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL)
        self.lines = queue.Queue()
        threading.Thread(target=self._collect, daemon=True).start()
        try:
            hello = self._query(key + "\nSELECT json_build_array(session_user, pg_backend_pid());")
            check(hello[0] == actor, "Сеанс открыт под другой записью.")
            self.actor, self.session = hello
        except BaseException:
            self.close()
            raise

    def _collect(self):
        for line in self.process.stdout:
            self.lines.put(line)
        self.lines.put(None)

    def _query(self, sql):
        self.process.stdin.write((sql + "\n").encode())
        self.process.stdin.flush()
        try:
            line = self.lines.get(timeout=12)
        except queue.Empty:
            line = None
        check(line, "Сеанс не вернул результат.")
        return json.loads(line)

    def read(self):
        row = self._query("""SELECT json_build_object('actor', session_user,
          'session',pg_backend_pid(),'rev',rev,'reason',reason,'body',body,
          'draft_hidden', EXISTS (SELECT 1 FROM docs.source
             WHERE rev='B2' AND reason='DRAFT' AND body IS NULL))
          FROM docs.source WHERE rev='B1';""")
        check(row.pop("draft_hidden") is True, "Нарушена изоляция черновика.")
        return row

    def close(self):
        try:
            self.process.stdin.close()
        except BrokenPipeError:
            pass
        try:
            self.process.wait(timeout=5)
        except sp.TimeoutExpired:
            self.process.kill()
            self.process.wait(timeout=5)


@contextmanager
def stack():
    local_only()
    os.environ["COMPOSE_DISABLE_ENV_FILE"] = "1"
    os.environ["COMPOSE_IGNORE_ORPHANS"] = "1"
    os.environ.pop("COMPOSE_ENV_FILES", None)
    os.environ.pop("COMPOSE_REMOVE_ORPHANS", None)
    owner = Owner()
    print("Одноразовый проект:", owner.name, flush=True)
    try:
        owner.start()
        yield owner
    except Problem as exc:
        raise Problem(f"{owner.stage}. {exc}") from None
    finally:
        try:
            call(owner.cmd + ["down", "-v", "--timeout", "3"], timeout=45)
            print("Compose down завершён:", owner.name)
        except Problem:
            raise Problem("Проверьте очистку своего проекта " + owner.name) from None
