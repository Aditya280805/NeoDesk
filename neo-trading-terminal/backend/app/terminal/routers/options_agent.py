import asyncio
import json
from uuid import UUID
from app.terminal.agent_scope import PortfolioChatRequest, PortfolioSnapshotRequest

from fastapi import APIRouter, Request, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.terminal.answer_text import tidy_result

from app.terminal.options_agent import ChatRequest, OptionsContext
from app.terminal.unified_chat import UnifiedChatRequest, dispatch_unified
from app.terminal.analytics_contracts import AnalyticsSnapshotRequest
from app.terminal.fno_ranking_read import RankingQuestion

def get_user_id(request):
    user = getattr(request.state, 'user', None)
    if not user or not user.get('id'):
        raise HTTPException(401, 'Sign in to your individual account to use options monitoring.')
    return user['id']


options_agent_router = APIRouter(prefix='/api/options-agent')
from .analytics_imports import router as analytics_imports_router
from app.terminal.portfolio_whatif import WhatIfRequest
from app.terminal.holding_strategy_fit import FitRequest
options_agent_router.include_router(analytics_imports_router)


@options_agent_router.post('/covered-call-rankings/chat')
async def covered_call_rankings(request: Request, body: RankingQuestion):
    owner = get_user_id(request)
    if not getattr(request.app.state.config, 'fno_dashboard_enabled', True):
        raise HTTPException(404, 'Stored F&O dashboard is disabled.')
    return await request.app.state.options_agent.covered_call_rankings(owner, body)


def _finish(request, owner, body, result):
    """Clean the answer for reading, then file it in the user's saved chat."""
    result = tidy_result(result)
    if isinstance(result, dict):
        sessions = getattr(request.app.state, 'chat_sessions', None)
        if sessions is not None:
            context = body.context.model_dump(mode='json') if body.context.underlying else None
            session = sessions.record(owner, body.session_id, body.message, context, result)
            if session:
                result = {**result, 'session_id': session}
    return result


@options_agent_router.post('/unified-chat')
async def unified_chat(request: Request, body: UnifiedChatRequest):
    owner = get_user_id(request)
    return _finish(request, owner, body, await dispatch_unified(request.app.state.options_agent, owner, body))


@options_agent_router.post('/unified-chat/stream')
async def unified_chat_stream(request: Request, body: UnifiedChatRequest):
    owner = get_user_id(request)
    async def events():
        yield {'event': 'stage', 'data': {'stage': 'routing'}}
        task = asyncio.create_task(dispatch_unified(request.app.state.options_agent, owner, body))
        try:
            while not task.done():
                done, _ = await asyncio.wait({task}, timeout=5)
                if not done:
                    yield {'event': 'stage', 'data': {'stage': 'processing'}}
            yield {'event': 'completed', 'data': _finish(request, owner, body, task.result())}
        except HTTPException as error:
            yield {'event': 'error', 'data': {'status_code': error.status_code, 'detail': error.detail}}
        except Exception:
            yield {'event': 'error', 'data': {'status_code': 503, 'detail': 'Analysis failed. Please retry.'}}
        finally:
            if not task.done():
                task.cancel()
            await asyncio.gather(task, return_exceptions=True)
    return _sse_response(events())


class SessionRename(BaseModel):
    title: str = Field(min_length=1, max_length=200)


@options_agent_router.get('/chat-sessions')
def chat_sessions(request: Request):
    return {'sessions': request.app.state.chat_sessions.list(get_user_id(request))}


@options_agent_router.get('/chat-sessions/{session_id}')
def chat_session(request: Request, session_id: UUID):
    found = request.app.state.chat_sessions.get(get_user_id(request), session_id)
    if found is None:
        raise HTTPException(404, 'Chat not found.')
    return found


@options_agent_router.post('/chat-sessions/{session_id}/rename')
def rename_chat_session(request: Request, session_id: UUID, body: SessionRename):
    if not request.app.state.chat_sessions.rename(get_user_id(request), session_id, body.title):
        raise HTTPException(404, 'Chat not found.')
    return {'ok': True}


@options_agent_router.delete('/chat-sessions/{session_id}')
def delete_chat_session(request: Request, session_id: UUID):
    if not request.app.state.chat_sessions.delete(get_user_id(request), session_id):
        raise HTTPException(404, 'Chat not found.')
    return {'ok': True}


@options_agent_router.get('/status')
def status(request: Request):
    get_user_id(request)
    return request.app.state.options_agent.status()


@options_agent_router.get('/health')
async def health(request: Request):
    get_user_id(request)
    return await request.app.state.options_agent.check_llm_health()


def _sse_response(events):
    async def encode():
        async for item in events:
            yield f"event: {item['event']}\ndata: {json.dumps(item['data'], allow_nan=False)}\n\n"

    return StreamingResponse(
        encode(),
        media_type='text/event-stream',
        headers={'Cache-Control': 'no-cache', 'X-Accel-Buffering': 'no'},
    )


@options_agent_router.post('/snapshot')
async def snapshot(request: Request, body: OptionsContext):
    return await request.app.state.options_agent.snapshot(get_user_id(request), body)


@options_agent_router.post('/analytics/snapshot')
async def analytics_snapshot(request: Request, body: AnalyticsSnapshotRequest):
    return await request.app.state.options_agent.analytics_snapshot(get_user_id(request),body)


@options_agent_router.post('/chat')
async def chat(request: Request, body: ChatRequest):
    return await request.app.state.options_agent.chat(get_user_id(request), body)


@options_agent_router.post('/chat/stream')
async def chat_stream(request: Request, body: ChatRequest):
    events = await request.app.state.options_agent.prepare_stream_chat(get_user_id(request), body)
    return _sse_response(events)


@options_agent_router.get('/conversations/{conversation_id}')
def history(request: Request, conversation_id: UUID):
    return request.app.state.options_agent.history(get_user_id(request), conversation_id)


@options_agent_router.get('/runs/{run_id}')
def run_record(request: Request, run_id: UUID):
    return request.app.state.options_agent.run_record(get_user_id(request), run_id)


@options_agent_router.post('/portfolio/snapshot')
async def portfolio_snapshot(request: Request, body: PortfolioSnapshotRequest | None = None):
    return await request.app.state.options_agent.portfolio_snapshot(get_user_id(request))


@options_agent_router.post('/portfolio/chat')
async def portfolio_chat(request: Request, body: PortfolioChatRequest):
    return await request.app.state.options_agent.portfolio_chat(get_user_id(request), body)


@options_agent_router.post('/portfolio/chat/stream')
async def portfolio_chat_stream(request: Request, body: PortfolioChatRequest):
    events = await request.app.state.options_agent.prepare_stream_portfolio_chat(get_user_id(request), body)
    return _sse_response(events)


@options_agent_router.post('/portfolio/what-if-risk')
async def portfolio_whatif_risk(request: Request, body: WhatIfRequest):
    """Hypothetical: add proposed legs to a copy of the portfolio and compare risk checks. Places no orders."""
    return await request.app.state.options_agent.whatif_risk(get_user_id(request), body)


@options_agent_router.post('/portfolio/strategy-fit')
async def portfolio_strategy_fit(request: Request, body: FitRequest):
    """History of covered calls on the user's own holdings (NSE archive, low confidence). Places no orders."""
    return await request.app.state.options_agent.holding_strategy_fit(get_user_id(request), body)


@options_agent_router.post('/portfolio/risk/chat')
async def portfolio_risk_chat(request: Request, body: PortfolioChatRequest):
    return await request.app.state.options_agent.portfolio_risk_chat(get_user_id(request), body)


@options_agent_router.post('/portfolio/risk/chat/stream')
async def portfolio_risk_chat_stream(request: Request, body: PortfolioChatRequest):
    events = await request.app.state.options_agent.prepare_stream_portfolio_risk_chat(get_user_id(request), body)
    return _sse_response(events)


from app.terminal.portfolio_risk_contracts import RiskPolicyUpdate
from app.terminal.portfolio_risk_store import PolicyConflictError, RiskStoreBusyError


def _policy_response(policy):
    return {'policy': policy.model_dump(mode='json'), 'supported_inputs': {'margin': False, 'loss': False}}


@options_agent_router.get('/portfolio/risk-policy')
def risk_policy(request: Request):
    user_id = get_user_id(request)
    try:
        return _policy_response(request.app.state.portfolio_risk_store.get_policy(user_id))
    except RiskStoreBusyError:
        raise HTTPException(503, 'Risk storage is busy. Retry shortly.', headers={'Retry-After':'1'}) from None


@options_agent_router.put('/portfolio/risk-policy')
def update_risk_policy(request: Request, body: RiskPolicyUpdate):
    user_id = get_user_id(request)
    try:
        return _policy_response(request.app.state.portfolio_risk_store.update_policy(user_id, body))
    except PolicyConflictError:
        raise HTTPException(409, 'Risk policy changed. Reload before updating.') from None
    except RiskStoreBusyError:
        raise HTTPException(503, 'Risk storage is busy. Retry shortly.', headers={'Retry-After':'1'}) from None
