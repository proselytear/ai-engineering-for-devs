"""Independent client and HTTP witness. Run in a disposable project clone."""
import asyncio
import http.server
import importlib.metadata
import json
import secrets
import sqlite3
import sys
import threading
from contextlib import closing
from mcp import ClientSession,StdioServerParameters
from mcp.client.stdio import stdio_client

class Observer(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def do_GET(self):
        run=self.path.removeprefix('/build/')
        with closing(sqlite3.connect('file:var/ci.db?mode=ro',uri=True)) as db:
            db.row_factory=sqlite3.Row
            row=db.execute('SELECT id,branch,change_id AS change,revision,state,state_version FROM runs WHERE id=?',(run,)).fetchone()
        code=200 if row else 404
        self.server.calls.append(dict(id=self.headers.get('X-Call'),run=run,status=code))
        value=dict(row,probe=self.server.probe) if row else dict(error='missing')
        self.send_response(code)
        self.send_header('Content-Type','application/json')
        self.end_headers()
        self.wfile.write(json.dumps(value).encode())

async def observe(run,query,srv):
    call=secrets.token_hex(10)
    spec=StdioServerParameters(command=sys.executable,args=['-B','m06.py','serve',str(srv.server_port),call,'1'])
    async with stdio_client(spec) as io:
        async with ClientSession(*io) as client:
            await client.initialize()
            tools=[r.name for r in (await client.list_tools()).tools]
            async def invoke(name,**arguments):
                result=await client.call_tool(name,arguments)
                if getattr(result,'is_error',getattr(result,'isError',False)):raise ValueError(name)
                return json.loads(result.content[0].text)
            build=await invoke('ci.get_build',id=run)
            docs=await invoke('project.search',query=query)
            return dict(version=importlib.metadata.version('mcp'),call=call,tools=tools,http=srv.calls,
                        build=build,hits=docs['hits'],probe=srv.probe)

if __name__=='__main__':
    with http.server.HTTPServer(('127.0.0.1',0),Observer) as srv:
        srv.calls=[]
        srv.probe=secrets.token_hex(12)
        thread=threading.Thread(target=srv.serve_forever,args=(.01,),daemon=True)
        thread.start()
        try:print(json.dumps(asyncio.run(observe(*sys.argv[1:],srv))))
        finally:
            srv.shutdown()
            thread.join()
