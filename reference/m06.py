from pathlib import Path
import http.server, threading, asyncio, http.client, json, os, sys, re, secrets, subprocess
from m03 import rows
from m05 import lookup

def direct(port,token,run,read):
    h=http.client.HTTPConnection('127.0.0.1',port,timeout=4)
    try:
        h.request('GET','/build/'+run,headers={'X-Call':token,'X-Role':'observer' if read else 'none'})
        return json.load(h.getresponse())
    except OSError:return dict(error='unavailable')
    finally:h.close()
class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def do_GET(self):
        id=self.path.split('/')[-1]
        data=next((x for x in rows() if x['id']==id),None) if self.headers.get('X-Role')=='observer' else None
        if self.headers.get('X-Role')!='observer':code,data=403,dict(error='forbidden')
        elif not data:code,data=404,dict(error='missing')
        else:code=200
        self.server.calls.append(dict(id=self.headers.get('X-Call'),status=code))
        self.send_response(code);self.send_header('Content-Type','application/json');self.end_headers()
        self.wfile.write(json.dumps(data).encode())
def server(port,token,read):
    from mcp.server.mcpserver import MCPServer
    srv=MCPServer("local-ci")
    @srv.tool(name="ci.get_build")
    def get_build(id:str)->str:
        if not re.fullmatch(r'[A-Za-z0-9._-]{1,60}',id):return json.dumps(dict(error='bad_id'))
        return json.dumps(direct(port,token,id,read))
    @srv.tool(name="project.search")
    def search(query:str)->str:
        return json.dumps(lookup(dict(query=query)))
    srv.run(transport='stdio')
async def ask(q,port,token):
    from mcp import ClientSession,StdioServerParameters
    from mcp.client.stdio import stdio_client
    options=StdioServerParameters(command=sys.executable,args=['-B','m06.py','serve',str(port),token,str(int(q.get('read',True)))])
    if q.get("offline_mcp"):
        options=StdioServerParameters(command=sys.executable,args=["-B","-c","pass"])
    async with stdio_client(options) as io:
        async with ClientSession(*io) as session:
            await session.initialize()
            tools=[t.name for t in (await session.list_tools()).tools]
            if q['tool'] not in tools:return dict(error='unknown_tool',tools=tools)
            r=await session.call_tool(q['tool'],q['args'])
            if getattr(r,'is_error',getattr(r,'isError',False)):return dict(error='bad_args',tools=tools)
            try:return dict(json.loads(r.content[0].text),tools=tools)
            except Exception:return dict(error='bad_args',tools=tools)
def invoke(q):
    token=secrets.token_hex(8)
    with http.server.HTTPServer(('127.0.0.1',0),Handler) as h:
        h.calls=[];port=h.server_port
        if not q.get('offline_ci'):
            t=threading.Thread(target=h.serve_forever,args=(.01,),daemon=True);t.start()
        else:h.server_close()
        try:
            if q.get('direct'):
                res=direct(port,token,q['args']['id'],q.get('read',True))
            else:
                try:res=asyncio.run(ask(q,port,token))
                except (ExceptionGroup,EOFError,BrokenPipeError):
                    if not q.get('offline_mcp'):raise
                    res=dict(error='mcp_unavailable')
            return dict(res,call=token,http=h.calls)
        finally:
            if not q.get('offline_ci'):h.shutdown();t.join()

if __name__=="__main__":
    if len(sys.argv)>1:server(int(sys.argv[2]),sys.argv[3],bool(int(sys.argv[4])))
    elif os.getenv('CI_MCP_PYTHON') and not os.getenv('CI_MCP_REEXEC'):
        os.environ['CI_MCP_REEXEC']='1'
        py=os.environ['CI_MCP_PYTHON']
        os.execv(py,[py,'-B',__file__])
    else:print(json.dumps(invoke(json.load(sys.stdin))))

def agent(q):
    from m03 import local
    from m04 import with_context
    def tool(name,**args):
        spec=dict(tool=name,args=args,offline_ci=q.get('offline_ci',False),offline_mcp=q.get('offline_mcp',False))
        return json.loads(subprocess.check_output([sys.executable,'-B','m06.py'],input=json.dumps(spec),text=True,timeout=40))
    def execute(action,argument):
        if action=='list':return local(action,argument)
        return tool('ci.get_build',id=argument)
    found=tool('project.search',query=q['query'])
    if not found.get('hits'):return dict(stop=found.get('error','no_source'),calls=0,trace=[])
    return dict(with_context(q,found['hits'][:1],execute),search_call=found['call'])
