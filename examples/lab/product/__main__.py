"""Локальная консоль. Одна команда использует одно учебное хранилище."""
import argparse
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .client import Client, LegacyClient
from .lab import Lab, Gate


def demo(lab, case, run, instance):
    initial = lab.snapshot(run)
    if initial['api'] != 2 or not initial['queued']:
        raise ValueError('Для опыта нужен ожидающий запуск и API v2. Укажите новую базу.')
    key = 'cancel-7' if run == 'run-42' else 'cancel-7-' + run
    if case == 'C3':
        try:
            lab.cancel(run, key, lose_reply=True)
        except ConnectionError:
            saved = lab.snapshot(run)['confirmations']
        else:
            raise RuntimeError('Ответ не потерян')
        if not saved:
            raise RuntimeError('Первая отмена не зафиксирована')
        return dict(first=saved[0]['confirmation_id'], retry=lab.client.cancel(run, key),
                    snapshot=lab.snapshot(run))

    gate = Gate()
    with ThreadPoolExecutor(max_workers=1) as pool:
        if case == 'C1':
            paused = pool.submit(lab.start, run, instance=instance, gate=gate)
        else:
            paused = pool.submit(lab.cancel, run, key, gate=gate)
        try:
            if not gate.wait():
                raise TimeoutError('Точка синхронизации не достигнута')
            if case == 'C1':
                cancel = lab.client.cancel(run, key)
            else:
                start = lab.start(run, instance=instance)
        finally:
            gate.release()
        if case == 'C1':
            start = paused.result()
        else:
            cancel = paused.result()
    return dict(start=start, cancel=cancel, snapshot=lab.snapshot(run))


def arguments():
    parser = argparse.ArgumentParser(description='Учебная очередь CI')
    parser.add_argument('--db', type=Path, required=True, help='Файл SQLite')
    parser.add_argument('--variant', choices=('good', 'duplicate'), default='good')
    parser.add_argument('--run', default='run-42')
    parser.add_argument('--instance', default='worker-1')
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('snapshot', 'start', 'inventory', 'legacy-init', 'migrate', 'rollback',
                 'candidates'):
        commands.add_parser(name)
    for name in ('read', 'legacy-read', 'cancel'):
        request = commands.add_parser(name)
        request.add_argument('--user', default='engineer')
        request.add_argument('--caller', default='client')
        request.add_argument('--project', default='demo')
        if name == 'cancel':
            request.add_argument('--key', required=True)
            request.add_argument('--lose-reply', action='store_true')
    commands.add_parser('deliver').add_argument('--lose-ack', action='store_true')
    commands.add_parser('deploy').add_argument('version', choices=('old', 'good'))
    commands.add_parser('demo').add_argument('case', choices=('C1', 'C2', 'C3'))
    add = commands.add_parser('enqueue')
    add.add_argument('--project', default='demo')
    add.add_argument('--branch', default='main')
    add.add_argument('--change-id', default='change-1')
    add.add_argument('--update-no', type=int, required=True)
    add.add_argument('--revision', required=True)
    return parser.parse_args()


def execute(args):
    command, run = args.command, args.run
    if command == 'legacy-init' and args.db.exists():
        raise ValueError('Для legacy-init укажите новое имя файла')
    lab = Lab(args.db, variant=args.variant, legacy=command == 'legacy-init')
    if command == 'demo':
        return demo(lab, args.case, run, args.instance)
    if command in ('read', 'legacy-read', 'cancel'):
        identity = dict(user=args.user, project=args.project, caller=args.caller)
        if command == 'legacy-read':
            return LegacyClient(lab.service, **identity).read(run)
        client = Client(lab.service, **identity)
        if command == 'read':
            return client.read(run)
        if args.lose_reply:
            return lab.cancel(run, args.key, lose_reply=True, **identity)
        return client.cancel(run, args.key)
    if command == 'start':
        return lab.start(run, instance=args.instance)
    if command == 'deliver':
        return lab.deliver(lose_ack=args.lose_ack)
    if command == 'deploy':
        lab.deploy(args.instance, args.version)
    if command in ('deploy', 'inventory'):
        return dict(workers=lab.inventory(), history=lab.deployments())
    if command == 'candidates':
        return lab.candidates()
    if command == 'enqueue':
        lab.enqueue(run, project=args.project, branch=args.branch, change_id=args.change_id,
                    update_no=args.update_no, revision=args.revision)
        return lab.snapshot(run, project=args.project)
    if command == 'migrate':
        lab.migrate()
    if command == 'rollback':
        lab.rollback()
    return lab.snapshot(run)


def main():
    args = arguments()
    try:
        result = execute(args)
    except ConnectionError as error:
        print(json.dumps(dict(error=str(error)), ensure_ascii=False))
        return 2
    except (ValueError, KeyError) as error:
        print(json.dumps(dict(error=str(error)), ensure_ascii=False))
        return 1
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
