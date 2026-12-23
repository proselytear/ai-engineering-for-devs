"""Учебный клиент без доступа к SQL и управлению версиями."""


class LegacyClient:
    def __init__(self, service, *, user='engineer', project='demo', caller='client'):
        self.service = service
        self.identity = dict(user=user, project=project, caller=caller)

    def read(self, run):
        reply = self.service.read(run, **self.identity)
        if reply['status'] != 200:
            return reply
        return {key: reply[key] for key in ('status', 'project', 'run', 'state')}


class Client(LegacyClient):
    def read(self, run):
        return self.service.read(run, **self.identity)

    def cancel(self, run, key):
        return self.service.cancel(run, key, **self.identity)
