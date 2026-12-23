"""Дополнительный опыт М12. Нужен Docker Desktop с доступом к локальной Ollama."""
import argparse,json,re,subprocess,time
from pathlib import Path
from hindsight_io import IMAGE, REMOTE, encoded
def run(out):
    out.mkdir(parents=True,exist_ok=False)
    model="qwen2.5-coder:7b"
    cfg=dict(HINDSIGHT_API_LLM_PROVIDER="openai", HINDSIGHT_API_LLM_MODEL=model,
             HINDSIGHT_API_LLM_BASE_URL="http://host.docker.internal:11434/v1",
             HINDSIGHT_API_LLM_API_KEY="local-only",HINDSIGHT_API_RETAIN_EXTRACTION_MODE="chunks",
             HINDSIGHT_API_STORE_DOCUMENT_TEXT="true",HF_HUB_OFFLINE="1",TRANSFORMERS_OFFLINE="1",
             NEXT_TELEMETRY_DISABLED="1",HF_HUB_DISABLE_TELEMETRY="1",OMP_NUM_THREADS="2",OPENBLAS_NUM_THREADS="1")
    args=["docker","run","-d","--pull=never","--shm-size=1g","--memory=6g","--cpus=3"]
    for k,v in cfg.items():args.extend(["-e",k+"="+v])
    cid=subprocess.check_output([*args,IMAGE],text=True,timeout=60).strip()
    if not re.fullmatch("[0-9a-f]{64}",cid):raise ValueError("Нет идентификатора Docker")
    def request(path,p=None):
        proc=subprocess.run(["docker","exec","-i",cid,"python3","-I","-c",REMOTE.replace('timeout=90','timeout=220')],
            text=True,capture_output=True,input=encoded([path,p]),timeout=240)
        if proc.returncode:raise RuntimeError("Hindsight "+path+" "+proc.stderr[-80:])
        return json.loads(proc.stdout)
    try:
        for i in range(70):
            try:
                if request("/health").get("database")=="connected":break
            except RuntimeError:pass
            time.sleep(2)
        else:raise RuntimeError("Нет ответа Hindsight")
        base="/v1/default/banks/student-ci/"
        fact="At 09:00 the observed CI state for build B561 was queued. At 09:03 it was cancelled by the engineer."
        assert request(base+"memories",dict(items=[dict(document_id="ci-evidence",content=fact)],**{"async":False}))["success"]
        recalled=request(base+"memories/recall",dict(query="B561",max_tokens=512))
        if not any(fact in row["text"] for row in recalled["results"]):raise RuntimeError("Исходной записи нет в выдаче.")
        print("Запись найдена. Запрос Reflect.")
        q="What happened to build B561 between 09:00 and 09:03? Include the build ID and both states. Answer in English."
        res=request(base+"reflect",dict(query=q,budget="low",max_tokens=400))
        text=res.get("text","")
        match=all(term in text.lower() for term in ("b561","queue","cancel"))
        result=dict(image=IMAGE,model=model,source=fact,query=q,answer=text,lexical_check=match)
        (out/"reflect.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf-8")
        print(text[:900])
        if not match:raise RuntimeError("Не все слова найдены. Проверьте ответ по записи вручную.")
        print("Ключевые слова совпали. Сверьте время и инициатора с полем source.")
    finally:
        subprocess.run(["docker","rm","--force","--volumes",cid],check=True,stdout=subprocess.DEVNULL,timeout=60)
if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("out",type=Path);run(p.parse_args().out)
