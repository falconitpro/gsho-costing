"""Use only blind extraction directory. Requires Perplexity model SDK and model_batch."""
import asyncio
import json
import sys
from pathlib import Path
from model_batch import run_batch
from pplx.python.sdks.llm_api import Client, Conversation, FinishReason, Identity, LLMAPIClient, SamplingParams, RoundRobinRetryPolicy

root=Path(sys.argv[1]); dest=root/"predictions";dest.mkdir(exist_ok=True)
model="gpt_5_4_mini"
client=None

async def ask(key,step,msg):
    convo=Conversation();convo.add_user(msg)
    with (dest/"attempts.jsonl").open("a") as f:f.write(json.dumps([key,step,model])+"\n")
    r=await client.messages.create(model=model,identity=Identity(client=Client.ASI,use_case="pplx_sdk"),convo=convo,sampling_params=SamplingParams(max_tokens=1800),retry_policy=RoundRobinRetryPolicy(rounds=1))
    if r.finish_reason!=FinishReason.END_TURN:raise ValueError(str(r.finish_reason))
    raw=r.text.strip().removeprefix("```json").removesuffix("```").strip()
    obj=json.loads(raw)
    if not isinstance(obj,list):raise ValueError("not a list")
    return obj

async def run(path):
    it=json.loads(path.read_text());key=it["id"];out={"model":model}
    try:
        rows=await ask(key,"questionnaire","По тексту ТЗ подготовь машиночитаемый опросник. Только JSON массив. Каждая позиция: id как в тексте L1 и т.д., qty (количество), hours (горизонт сервиса м·ч, 0 если не требуется; неизвестно null), requirement (только техническое требование ДОСЛОВНО без завершающей точки). Не включай коммерческие условия. Нет строк: []. ТЗ:\n"+it["request"])
        out["questionnaire"]=rows
        out["review"]=await ask(key,"factory","Сопоставь только позиции опросника и ответ изготовителя. Верни только JSON массив {id,disposition,quote}, где quote дословно из ответа; disposition: ok (соответствует), deviation (не соответствует), local (требуется установка в РФ), conflict (источники завода противоречат друг другу), unknown (не подтверждено). Условия измерения должны совпадать. Не добавляй строки, отсутствующие в опроснике. Опросник:\n"+json.dumps(rows,ensure_ascii=False)+"\nОтвет завода:\n"+it["factory"])
    except Exception as e:out["error"]=type(e).__name__+": "+str(e)[:250]
    (dest/(key+".json")).write_text(json.dumps(out,ensure_ascii=False,indent=2))

async def main():
    global client
    client=LLMAPIClient(grpc_max_retries=0)
    await run_batch(sorted((root/"extracted").glob("*.json")),run,concurrency=5)

asyncio.run(main())
