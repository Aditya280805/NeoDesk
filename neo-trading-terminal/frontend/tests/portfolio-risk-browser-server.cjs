const http = require('node:http'), fs = require('node:fs'), path = require('node:path')
const root = path.resolve(__dirname, '../out')
const { randomUUID } = require('node:crypto')
const sessions = new Map()
async function bodyOf(request) {
 let body = ''
 for await (const part of request) body += part
 return JSON.parse(body || '{}')
}
const initial = {schema_version:'portfolio-risk-policy.v1', revision:1, concentration_enabled:true, expiry_enabled:true, margin_enabled:true, loss_enabled:true, concentration_max_percent:'50',expiry_window_days:3,margin_max_percent:null,loss_max_amount:null,loss_basis:null,loss_period:null,max_observation_age_seconds:300}
let policy={...initial}, fail=false, conflict=false, delay=false, pending=[], sequence=0, snapshotRequests=0
const capability=()=>({policy,supported_inputs:{margin:false,loss:false}})
function evidence(revision) {
 const now=new Date().toISOString(), id=`risk-fixture-${++sequence}`
 const section={state:'available',rows:[],values:{},provenance:{},issues:[],retrieval_started_at:now,retrieval_finished_at:now,provider_timestamp:null,source_count:0}
 const finding=(code,limit,reason)=>({code,enabled:true,outcome:'cannot_assess',measured:null,limit,unit:code==='expiry'?'calendar_days':'percent',numerator:null,denominator:null,affected_row_ids:[],reason_codes:[reason]})
 return {schema_version:'portfolio.v1',evidence_id:id,source:'synthetic fixture',retrieval_started_at:now,retrieval_finished_at:now,source_observed_at:now,cache_age_seconds:'0',atomic:false,exchange_freshness:'unknown',exchange_timestamp:null,completeness:'complete',summary:{},sections:{holdings:section,positions:section,orders:section,funds:section},limitations:['Synthetic browser fixture. No broker or model calls.'],risk_report:{schema_version:'portfolio-risk.v1',report_id:`report-${id}`,evidence_id:id,policy_revision:revision,calculation_version:'portfolio-risk.1',evaluated_at:now,summary:'cannot_assess',coverage:{passed:1,breached:0,cannot_assess:3,disabled:0},findings:[finding('concentration',policy.concentration_max_percent,'empty_holdings'),{...finding('expiry',String(policy.expiry_window_days),'complete_empty_positions'),outcome:'pass',measured:'0'},finding('margin',policy.margin_max_percent,'unsupported_basis'),finding('loss',policy.loss_max_amount,'unsupported_basis')],observation_times:{holdings:{retrieval_started_at:now,retrieval_finished_at:now,source_timestamp:null}},limitations:['Margin and account P&L semantics are unavailable.']}}
}
const server=http.createServer(async(req,res)=>{
 const url=new URL(req.url,'http://127.0.0.1'), p=url.pathname
 const json=(data,status=200)=>{res.writeHead(status,{'Content-Type':'application/json'});res.end(JSON.stringify(data))}
 if(p==='/fixture/state')return json({snapshotRequests})
 if(p==='/fixture/control') {const action=url.searchParams.get('action'); if(action==='fail')fail=!fail;if(action==='conflict')conflict=true;if(action==='delay')delay=!delay;if(action==='release'){delay=false;for(const send of pending.splice(0))send()}if(action==='reset'){policy={...initial};fail=false;conflict=false;delay=false}res.writeHead(303,{Location:'/fixture/'});return res.end()}
 if(p==='/fixture/') {res.setHeader('Content-Type','text/html');return res.end(`<h1>Phase 2 synthetic risk controls</h1><p>No broker/model calls. Current revision ${policy.revision}; fail ${fail}; conflict armed ${conflict}; delayed ${delay}; pending ${pending.length}</p>${['fail','conflict','delay','release','reset'].map(a=>`<form action="/fixture/control"><button name="action" value="${a}">${a}</button></form>`).join('')}<a href="/options-chat/">Open options chat</a>`)}
 if(p==='/api/session')return json({authenticated:true,user:{id:999,email:'fixture@example.invalid',display_name:'Synthetic fixture'}})
 if(p==='/api/status')return json({market_data_source:'fixture',broker_authenticated:false,live_trading_enabled:false,catalogue:{total:0,counts:[]}})
 if(p==='/api/options-agent/status')return json({configured:true,model_configured:true,mcp_ready:true,read_only:true})
 if(p==='/api/options-agent/chat-sessions'){
  const query=(url.searchParams.get('q') || '').toLowerCase()
  return json(Array.from(sessions.values())
   .filter(session=>session.title.toLowerCase().includes(query))
   .map(({ id, title, updated_at })=>({ id, title, updated_at, scopes:'clarify' })))
 }
 if(p.startsWith('/api/options-agent/chat-sessions/')){
  const id=p.split('/').at(-1), session=sessions.get(id)
  if(!session)return json({detail:'Chat session not found.'},404)
  if(req.method==='PATCH'){ session.title=(await bodyOf(req)).title; return json({id,title:session.title}) }
  if(req.method==='DELETE'){ sessions.delete(id); res.writeHead(204); return res.end() }
  return json(session)
 }
 if(p==='/api/options-agent/unified-chat/stream'){
  const {message,session_id}=await bodyOf(req), id=session_id || randomUUID()
  const stamp=new Date().toISOString()
  const session=sessions.get(id) || { id, title:message, specialist_threads:{}, turns:[] }
  const answer='Here are the simulated values.\n\n| Position | P&L (₹) |\n| --- | ---: |\n| Covered call | +₹125 |\n| Put | −₹80 |'
  const reply={scope:'clarify',agent_id:'master_router',read_only:true,conversation_id:null,created_at:stamp,answer,session_id:id}
  session.turns.push({ id:session.turns.length+1, question:message, scope:reply.scope, agent_id:reply.agent_id, answer, citations:{} })
  session.updated_at=stamp
  sessions.set(id,session)
  res.writeHead(200,{'Content-Type':'text/event-stream'})
  return res.end('event: stage\ndata: {"stage":"routing"}\n\nevent: completed\ndata: '+JSON.stringify(reply)+'\n\n')
 }
 if(p.endsWith('/risk-policy')){if(req.method==='PUT'){let body='';for await(const part of req)body+=part;const update=JSON.parse(body);if(conflict){conflict=false;policy={...policy,revision:policy.revision+1};return json({detail:'Synthetic policy conflict'},409)}if(update.expected_revision!==policy.revision)return json({detail:'Synthetic policy conflict'},409);policy={...update.policy,revision:policy.revision+1}}return json(capability())}
 if(p.endsWith('/portfolio/snapshot')){snapshotRequests++;const captured=evidence(policy.revision);const send=()=>fail?json({detail:'Controlled refresh failure'},503):json(captured);if(delay)pending.push(send);else send();return}
 if(p.endsWith('/portfolio/chat')){const snapshot=evidence(policy.revision);return json({conversation_id:'fixture-chat',answer:'Synthetic risk evidence answer',portfolio_snapshot:snapshot,evidence_ids:[snapshot.evidence_id],risk_report_ids:[snapshot.risk_report.report_id],created_at:new Date().toISOString()})}
 if(p.startsWith('/api/'))return json({})
 let file=path.resolve(root,'.'+decodeURIComponent(p));if(!file.startsWith(root+path.sep))return json({},404);if(!path.extname(file))file=path.join(file,'index.html');try{res.setHeader('Content-Type',file.endsWith('.js')?'application/javascript':file.endsWith('.css')?'text/css':file.endsWith('.html')?'text/html':'application/octet-stream');let content=fs.readFileSync(file);if(file.endsWith('.html'))content=content.toString().replace('</body>',`<div style="position:fixed;bottom:0;left:0;z-index:9999;background:#fff;color:#000;padding:8px;border:2px solid orange"><b>Synthetic visibility fixture</b> <button id="fixture-hidden">Simulate hidden page</button> <button id="fixture-visible">Simulate visible page</button> <span id="fixture-count"></span></div><script>for(const state of ['hidden','visible'])document.getElementById('fixture-'+state).onclick=()=>{Object.defineProperty(document,'visibilityState',{configurable:true,get:()=>state});document.dispatchEvent(new Event('visibilitychange'))};async function fixtureCount(){const data=await(await fetch('/fixture/state')).json();document.getElementById('fixture-count').textContent='Snapshot requests: '+data.snapshotRequests}fixtureCount();setInterval(fixtureCount,2000)</script></body>`);res.end(content)}catch{res.writeHead(404);res.end('missing')}
})
server.listen(4318,'127.0.0.1',()=>console.log('Synthetic risk fixture: http://127.0.0.1:4318/options-chat/ ; controls http://127.0.0.1:4318/fixture/'))
