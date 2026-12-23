"""Журнал проекта. Учебный Hindsight доступен только через docker exec."""
from contextlib import contextmanager, closing
from datetime import datetime, timezone
from pathlib import Path
import json
import os
import re
import sqlite3
import subprocess
import time
IMAGE='ghcr.io/vectorize-io/hindsight@sha256:b664c5365079f9c782f89d1bbe765709534c973bf02bd60c8f1fdcca9625aba3'
def encoded(d):return json.dumps(d,sort_keys=True,ensure_ascii=False)
REMOTE="""
import sys,json,http.client
a,b=json.loads(sys.stdin.read())
conn=http.client.HTTPConnection('127.0.0.1',8888,timeout=90)
conn.request('GET' if b is None else 'POST',a,None if b is None else json.dumps(b),{'Content-Type':'application/json'})
r=conn.getresponse()
if r.status!=200:raise RuntimeError('Hindsight status '+str(r.status))
print(r.read().decode())
"""

def digest(v):
    import hashlib
    return hashlib.sha256(encoded(v).encode()).hexdigest()

def config():
    head=subprocess.check_output(['git','rev-list','--max-parents=0','HEAD'],text=True).splitlines()
    if len(head)!=1: raise ValueError('Ожидалась единая история проекта')
    import hashlib
    token=hashlib.sha256(head[0].encode()).hexdigest()[:20]
    bank=Path('var/instance')
    if bank.exists():
        suffix=bank.read_text().strip()
        if not re.fullmatch('[a-f0-9]{12}',suffix):raise ValueError('Нужен корректный идентификатор копии')
        token+='-'+suffix
    return Path('var/memory.db'),'ci-v15-'+token

def owned():
    _, name = config()
    p = subprocess.run(["docker","inspect","--type","container", name], capture_output=True,
                       text=True, timeout=15)
    if p.returncode:
        if "No such" in p.stderr:
            return None
        raise RuntimeError("Docker недоступен. Проверьте docker info.")
    meta = json.loads(p.stdout)[0]
    if (meta["Config"]["Image"] != IMAGE or meta["Config"]["Labels"].get("route.bank") != name
            or meta["HostConfig"]["NetworkMode"] != "none"
            or not any(m.get("Name")==name+"-data" and m.get("Destination")=="/home/hindsight/.pg0"
                       for m in meta["Mounts"])):
        raise ValueError("Это не учебный Hindsight нашего проекта. Действие отменено.")
    return meta


def stop():
    meta = owned()
    if meta and meta["State"]["Running"]:
        subprocess.run(["docker","stop","-t","20",meta["Id"]], timeout=55, check=True,
                       stdout=subprocess.DEVNULL)


def request(path, body=None):
    _, name = config()
    p = subprocess.run(["docker","exec","-i",name,"python3","-I","-c",REMOTE],
                       input=encoded([path, body]), capture_output=True, timeout=115, text=True)
    if p.returncode:
        raise RuntimeError("Hindsight не ответил на " + path)
    return json.loads(p.stdout)


def start(restart=False):
    _, name = config()
    meta = owned()
    if meta is None:
        opts = dict(HINDSIGHT_API_LLM_PROVIDER="none",HINDSIGHT_API_RETAIN_EXTRACTION_MODE="chunks",
                    HINDSIGHT_API_STORE_DOCUMENT_TEXT="true",HF_HUB_OFFLINE="1",
                    TRANSFORMERS_OFFLINE="1",HF_HUB_DISABLE_TELEMETRY="1",NEXT_TELEMETRY_DISABLED="1",
                    OMP_NUM_THREADS="2",OPENBLAS_NUM_THREADS="1")
        args = ["docker","run","-d","--name",name,"--network","none","--pull=never",
                "--shm-size=1g","--memory=6g","--cpus=3","--label","route.bank="+name,
                "--mount","type=volume,source="+name+"-data,destination=/home/hindsight/.pg0"]
        for k,v in opts.items():
            args.extend(["-e",k+"="+v])
        subprocess.run([*args,IMAGE], check=True, stdout=subprocess.DEVNULL, timeout=70)
    elif restart or not meta["State"]["Running"]:
        cmd = ["restart","-t","20"] if restart else ["start"]
        subprocess.run(["docker",*cmd,meta["Id"]], check=True, stdout=subprocess.DEVNULL, timeout=65)
    for i in range(75):
        try:
            if request("/health").get("database")=="connected":
                return "/v1/default/banks/"+name+"/"
        except RuntimeError:
            pass
        time.sleep(2)
    raise RuntimeError("Банк не запустился. Сверьте образ и память Docker.")


def send(prefix, batch):
    items = [dict(document_id=k+"-"+digest(v)[:20], content=encoded(v),
                  tags=["student",k,digest(v)[:20]]) for k,v in batch.items()]
    if not request(prefix+"memories",{"async":False,"items":items}).get("success"):
        raise RuntimeError("Нет подтверждения записи")


def remote_read(prefix,key,expected):
    token = digest(expected)[:20]
    doc = request(prefix+"documents/"+key+"-"+token)
    query = str(expected.get("run", expected.get("source",key)))
    result = request(prefix+"memories/recall",dict(query=query, tags=["student",key,token],
                     tags_match="all_strict",max_tokens=1800))
    texts = [x.get("text","") for x in result["results"]]
    if (doc["bank_id"]!=config()[1] or json.loads(doc["original_text"])!=expected or
        not any(encoded(expected) in x for x in texts) or any("run-control" in x for x in texts)):
        raise ValueError("Не получена запись нужной версии "+key)
    return json.loads(doc["original_text"])
