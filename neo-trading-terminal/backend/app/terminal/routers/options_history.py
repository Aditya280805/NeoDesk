"""Authenticated bounded raw import payloads with sanitized validation errors."""
import base64
import json
from uuid import UUID
from fastapi import APIRouter,Request,HTTPException,Query
from pydantic import BaseModel,ConfigDict,Field
from starlette.concurrency import run_in_threadpool
from .options_agent import get_user_id
from ..options_history import parse_history, HistoryValidationError
from ..options_history_contracts import HistoricalImportBody, ImportDeclaration, BacktestRequest, MAX_BYTES
from ..options_platform_store import PlatformStoreBusyError,PlatformConflictError

history_router=APIRouter()

async def bounded_json(request,model,limit):
    chunks=[];length=0
    async for chunk in request.stream():
        length+=len(chunk)
        if length>limit:raise HTTPException(413,'Historical payload exceeds size limit.')
        chunks.append(chunk)
    try:return model.model_validate(json.loads(b''.join(chunks)))
    except Exception:raise HTTPException(422,'Historical request schema is invalid.') from None

def execute(function,*args,**kwargs):
    try:return function(*args,**kwargs)
    except HistoryValidationError as exc:raise HTTPException(422,dict(row=exc.row,code=exc.code,message=exc.message)) from None
    except KeyError:raise HTTPException(404,'Artifact not found.') from None
    except PlatformConflictError:raise HTTPException(409,'Heavy queue is full.') from None
    except PlatformStoreBusyError:raise HTTPException(503,'Options storage is busy.',headers={'Retry-After':'1'}) from None
    except ValueError:raise HTTPException(422,'Historical period or evidence is unsupported.') from None

def found(value):
    if value is None:raise HTTPException(404,'Artifact not found.')
    return value

@history_router.post('/historical-imports')
async def import_history(request:Request):
    owner=get_user_id(request)
    body=await bounded_json(request,HistoricalImportBody,MAX_BYTES*6+8192)
    try:payload=body.csv_text.encode('utf-8') if body.format=='csv' else base64.b64decode(body.parquet_base64,validate=True)
    except Exception:raise HTTPException(422,'Invalid historical payload encoding.') from None
    declaration=ImportDeclaration.model_validate(body.model_dump(exclude={'format','csv_text','parquet_base64'}))
    def save():
        parsed=parse_history(payload,body.format,declaration)
        return request.app.state.options_backtest_service.history.save(owner,parsed)
    return await run_in_threadpool(execute,save)

@history_router.get('/historical-imports')
def list_history(request:Request,limit:int=Query(50,ge=1,le=100),offset:int=Query(0,ge=0,le=1000000)):
    return execute(request.app.state.options_backtest_service.history.list,get_user_id(request),limit=limit,offset=offset)

@history_router.get('/historical-imports/{dataset_id}')
def get_history(request:Request,dataset_id:UUID):
    return found(execute(request.app.state.options_backtest_service.history.get,get_user_id(request),dataset_id))

@history_router.post('/backtests')
async def create_backtest(request:Request):
    owner=get_user_id(request);body=await bounded_json(request,BacktestRequest,2*1024*1024)
    return await run_in_threadpool(execute,request.app.state.options_backtest_service.create,owner,body)

@history_router.get('/backtests')
def list_backtests(request:Request,limit:int=Query(50,ge=1,le=100),offset:int=Query(0,ge=0,le=1000000)):
    return execute(request.app.state.options_backtest_service.list,get_user_id(request),limit=limit,offset=offset)

@history_router.get('/backtests/compare')
def compare_backtests(request:Request,a:UUID,b:UUID):
    """Side-by-side figures for two of the user's finished backtests. Read-only; picks no winner."""
    from ..backtest_compare import compare_backtests as compare
    if a==b:raise HTTPException(422,'Choose two different backtests.')
    service=request.app.state.options_backtest_service;owner=get_user_id(request)
    first=found(execute(service.get,owner,a));second=found(execute(service.get,owner,b))
    try:return compare(first,second)
    except ValueError:raise HTTPException(409,'Both backtests must have finished.') from None

@history_router.get('/backtests/{backtest_id}')
def get_backtest(request:Request,backtest_id:UUID):
    return found(execute(request.app.state.options_backtest_service.get,get_user_id(request),backtest_id))

@history_router.post('/backtests/{backtest_id}/cancel')
def cancel_backtest(request:Request,backtest_id:UUID):
    return found(execute(request.app.state.options_backtest_service.cancel,get_user_id(request),backtest_id))

def _draft_sources(request,draft):
    archive=getattr(request.app.state,'nse_archive',None)
    if draft.source=='nse_archive' and archive is None:raise HTTPException(503,'The NSE archive is not configured on this server.')
    if draft.source=='import' and draft.dataset_id is None:raise HTTPException(422,'Choose a dataset for this draft.')
    return request.app.state.options_backtest_service,archive

@history_router.post('/strategy-drafts/resolve')
async def resolve_strategy_draft(request:Request):
    """Re-resolve edited draft rules into a dry-run schedule. Read-only; never starts a job."""
    from ..strategy_drafts import StrategyDraft, draft_summary, resolve_any
    owner=get_user_id(request);draft=await bounded_json(request,StrategyDraft,16384)
    service,archive=_draft_sources(request,draft)
    def resolve():
        resolution,_=resolve_any(draft,owner=owner,history=service.history,archive=archive)
        effective=resolution.pop('effective_draft',None) or draft.model_dump(mode='json')
        return dict(read_only=True,draft=effective,resolution=resolution,answer=draft_summary(draft,resolution))
    return await run_in_threadpool(execute,resolve)

class DraftRunBody(BaseModel):
    model_config=ConfigDict(extra='forbid')
    draft:dict
    schedule_hash:str=Field(min_length=64,max_length=64)

@history_router.post('/strategy-drafts/run')
async def run_strategy_draft(request:Request):
    """Start the reviewed schedule. The server re-resolves it and refuses if it no longer matches."""
    from ..strategy_drafts import StrategyDraft, run_draft
    owner=get_user_id(request);body=await bounded_json(request,DraftRunBody,32768)
    try:draft=StrategyDraft.model_validate(body.draft)
    except Exception:raise HTTPException(422,'Strategy draft is invalid.') from None
    service,archive=_draft_sources(request,draft)
    def start():
        try:return run_draft(draft,body.schedule_hash,owner=owner,history=service.history,archive=archive,backtests=service)
        except RuntimeError:raise HTTPException(409,'The data behind this draft changed. Update the preview and review it again.') from None
    return await run_in_threadpool(execute,start)


def _watches(request):
    service=getattr(request.app.state,'strategy_watches',None)
    if service is None or service.archive is None:raise HTTPException(503,'The NSE archive is not configured on this server.')
    return service

@history_router.get('/strategy-watches')
def list_watches(request:Request):
    owner=get_user_id(request);service=_watches(request)
    return dict(watches=service.list(owner),alerts=service.alerts(owner),archive=service.archive.summary())

@history_router.post('/strategy-watches')
async def create_watch(request:Request):
    """Watch a covered-call setup on the daily archive. Read-only; an alert never places an order."""
    from ..strategy_watch import WatchBody
    owner=get_user_id(request);body=await bounded_json(request,WatchBody,4096);service=_watches(request)
    def create():
        try:return service.create(owner,body)
        except ValueError:raise HTTPException(422,f'{body.underlying_id} is not in the NSE archive.') from None
        except OverflowError:raise HTTPException(409,'You can keep up to 25 watches.') from None
    return await run_in_threadpool(create)

@history_router.delete('/strategy-watches/{watch_id}')
def delete_watch(request:Request,watch_id:UUID):
    owner=get_user_id(request)
    try:_watches(request).delete(owner,watch_id)
    except KeyError:raise HTTPException(404,'Watch not found.') from None
    return dict(deleted=str(watch_id))

@history_router.post('/strategy-watches/check')
async def check_watches(request:Request):
    owner=get_user_id(request);service=_watches(request)
    new=await run_in_threadpool(service.check,owner=owner,force=True)
    return dict(new_alerts=new,watches=service.list(owner),alerts=service.alerts(owner))

@history_router.post('/strategy-watches/alerts/read')
def read_alerts(request:Request):
    owner=get_user_id(request);_watches(request).mark_read(owner)
    return dict(ok=True)


# Payoff engine: pure calculation on the legs the user supplies or a chain snapshot they loaded. Nothing is ordered.
async def _payoff_body(request,model):
    get_user_id(request)
    raw=await request.body()
    if len(raw)>512*1024:raise HTTPException(413,'Payoff request is too large.')
    from pydantic import ValidationError
    try:return model.model_validate(json.loads(raw or b'{}'))
    except (ValueError,ValidationError) as exc:
        errors=getattr(exc,'errors',None)
        detail='; '.join(f"{'.'.join(str(x) for x in e.get('loc',()))}: {e.get('msg')}" for e in errors()[:4]) if errors else str(exc)
        raise HTTPException(422,detail[:400]) from None

@history_router.get('/payoff/templates')
def payoff_templates(request:Request):
    get_user_id(request)
    from ..payoff_engine import template_catalogue
    return dict(templates=template_catalogue())

@history_router.post('/payoff/template')
async def payoff_template(request:Request):
    from ..payoff_engine import TemplatePayoffRequest, analyze, build_template
    body=await _payoff_body(request,TemplatePayoffRequest)
    try:
        built=build_template(body.model_dump(exclude={'iv_percent','days_to_expiry','fees_inr'}))
        analysis=analyze({'legs':built['legs'],'spot':body.spot or built['reference_price'],'iv_percent':body.iv_percent,'days_to_expiry':body.days_to_expiry,'fees_inr':body.fees_inr})
    except ValueError as exc:
        raise HTTPException(422,str(exc)[:400]) from None
    return {**built,'analysis':analysis}

@history_router.post('/payoff')
async def payoff(request:Request):
    from ..payoff_engine import PayoffRequest, analyze
    body=await _payoff_body(request,PayoffRequest)
    try:return analyze(body)
    except ValueError as exc:raise HTTPException(422,str(exc)[:400]) from None
