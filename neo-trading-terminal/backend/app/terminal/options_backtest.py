"""Deterministic offline event cursor, matched covered fills and physical ledger.

Pure functions permit restart from each published event. No broker calls, selection
strategy, annualization, synthetic prices, or authority to place an order.
"""
from copy import deepcopy
from datetime import datetime
from decimal import Decimal, localcontext
from math import lcm
from .options_history import stamp
from .options_history_contracts import BacktestRequest
from .options_strategy_contracts import calculation_context
from .options_strategies import _metrics
from .options_platform_risk import unitized_drawdown

ZERO=Decimal(0)
def num(value):return Decimal(str(value))
def text(value):
    s=format(value,'f');return s.rstrip('0').rstrip('.') if '.' in s else s
def when(value):return datetime.fromisoformat(value)
def _ids(e):return [e.stock_contract_id,e.call_contract_id]+([e.put_contract_id] if e.put_contract_id else [])

class HistoricalEngine:
    def __init__(self,dataset,request):
        self.dataset=dataset;self.request=BacktestRequest.model_validate(request);self.rows=dataset['rows']
        self.start=stamp(self.request.start);self.end=stamp(self.request.end)
        self.quotes={};self.contracts={};self.settlements={}
        for r in self.rows:
            target=self.contracts if r['row_type']=='contract' else self.quotes if r['row_type']=='quote' else self.settlements if r['row_type']=='settlement' else None
            if target is not None:target.setdefault(r['contract_id'],[]).append(r)
        self.plans=[];self.events=[];previous_end=None
        # Every initial holding contributes to account equity, so its source
        # coverage and corporate actions belong to the simulated universe too.
        relevant={holding.contract_id for holding in self.request.initial_inventory}
        for i,e in enumerate(self.request.entries):
            decision=stamp(e.decision_at);ids=_ids(e);relevant.update(ids)
            terms=[self.contract(id,decision) for id in ids]
            if any(t is None for t in terms):raise ValueError('decision_evidence_missing')
            stock,call=terms[:2];put=terms[2] if len(terms)==3 else None
            if stock['kind']!='equity' or call['kind']!='call' or (put and put['kind']!='put') or any(t['underlying_id']!=stock['contract_id'] for t in terms):raise ValueError('selection_identity_invalid')
            if put and (put['expiry']!=call['expiry'] or num(put['strike'])>num(call['strike'])):raise ValueError('selection_expiry_invalid')
            if call['expiry']<=e.decision_at.date().isoformat():raise ValueError('expiry_not_future')
            events=[]
            for t in terms[1:]:
                ss=[s for s in self.settlements.get(t['contract_id'],[]) if when(s['effective_at']).astimezone(e.decision_at.tzinfo).date().isoformat()==t['expiry'] and s['verified']=='true' and s['settlement_rule']==t['settlement_rule']]
                if len(ss)!=1:raise ValueError('settlement_missing_or_ambiguous')
                s=ss[0]
                if s['known_at']>s['timestamp'] or s['timestamp']!=s['effective_at'] or s['timestamp']>self.end:raise ValueError('settlement_unsupported_period')
                events.append(s)
            if len({(s['timestamp'],s['price']) for s in events})!=1:raise ValueError('settlement_conflict')
            expiry=events[0]['timestamp']
            if previous_end is not None and decision<=previous_end:raise ValueError('overlapping_positions')
            previous_end=expiry
            for id in ids:
                if self.quote(id,decision) is None:raise ValueError('decision_evidence_missing')
                # Every selected leg must have an explicit expected source window
                # that includes the decision. Missing periods are never invented.
                if not any(w['contract_id']==id and stamp(w['start'])<=decision<=stamp(w['end']) for w in dataset['declaration']['expected_intervals']):raise ValueError('unsupported_period_undeclared')
            timestamps=sorted({q['timestamp'] for q in self.quotes.get(ids[0],[]) if decision<q['timestamp']<expiry and q['timestamp']<=self.end})
            fills=None;fill_at=decision
            for t in timestamps:
                candidate=[next((q for q in self.quotes.get(id,[]) if q['timestamp']==t and q['known_at']<=t),None) for id in ids]
                if all(candidate):
                    if any(not any(w['contract_id']==id and stamp(w['start'])<=t<=stamp(w['end']) for w in dataset['declaration']['expected_intervals']) for id in ids):raise ValueError('unsupported_period_fill_undeclared')
                    if any(self.contract(id,t)!=term for id,term in zip(ids,terms)):raise ValueError('action_during_pending_entry')
                    fills=candidate;fill_at=t;break
            plan=dict(index=i,entry=e.model_dump(mode='json'),terms=terms,quotes=fills,fill_at=fill_at,expiry=expiry,settlements=events)
            self.plans.append(plan)
            self.events.append(dict(at=fill_at,order=1,kind='entry',index=i))
            self.events.append(dict(at=expiry,order=3,kind='expiry',index=i))
        if any(g['contract_id'] in relevant and self.start<=g['timestamp']<=self.end for g in dataset['coverage']['gaps']):raise ValueError('unsupported_period_quote_gap')
        for r in self.rows:
            if r['row_type']=='corporate_action' and self.start<=r['effective_at']<=self.end and r['contract_id'] in relevant:
                if r['known_at']>r['effective_at']:raise ValueError('corporate_action_late_metadata')
                for id in r['adjusted_contract_ids'].split('|'):
                    adjusted=self.contract(id,r['effective_at'])
                    if adjusted is None or adjusted['effective_at']!=r['effective_at'] or adjusted['adjustment_id']!=r['adjustment_id']:
                        raise ValueError('corporate_action_late_metadata')
                self.events.append(dict(at=r['effective_at'],order=0,kind='action',row=r))
        for t in sorted({self.start,self.end}|{stamp(t) for t in self.request.valuation_times}|{p['fill_at'] for p in self.plans}):
            self.events.append(dict(at=t,order=4,kind='valuation'))
        self.events.sort(key=lambda x:(x['at'],x['order'],x.get('index',0)))
        self.initial=self.initial_state()

    def contract(self,id,at):
        values=[r for r in self.contracts.get(id,[]) if r['effective_at']<=at and r['known_at']<=at]
        return max(values,key=lambda r:r['effective_at']) if values else None

    def quote(self,id,at):
        values=[q for q in self.quotes.get(id,[]) if q['timestamp']<=at and q['known_at']<=at]
        q=max(values,key=lambda q:q['timestamp']) if values else None
        if q is None or (when(at)-when(q['timestamp'])).total_seconds()>self.request.quote_max_age_seconds:return None
        return q

    def initial_state(self):
        inv={};basis={}
        for h in self.request.initial_inventory:
            c=self.contract(h.contract_id,self.start)
            if c is None or c['kind']!='equity':raise ValueError('initial_inventory_identity')
            inv[h.contract_id]=str(h.quantity);basis[h.contract_id]=text(h.acquisition_cost_per_unit)
        return dict(cursor=0,cash=text(self.request.initial_capital),inventory=inv,initial_basis=basis,positions={},trades=[],cash_ledger=[],equity_curve=[],attribution=[],total_fees='0',slippage_cost='0',max_exposure='0',performance_status='complete',initial_equity=None)

    def _cash(self,state,at,amount,kind,contract_id=None):
        state['cash']=text(num(state['cash'])+amount)
        state['cash_ledger'].append(dict(at=at,kind=kind,contract_id=contract_id,amount=text(amount),balance=state['cash']))

    def step(self,state):
        state=deepcopy(state)
        if state['cursor']>=len(self.events):return state
        event=self.events[state['cursor']]
        with localcontext(calculation_context()):
            if event['kind']=='entry':self._entry(state,self.plans[event['index']],event['at'])
            elif event['kind']=='expiry':self._expiry(state,self.plans[event['index']],event['at'])
            elif event['kind']=='action':self._action(state,event['row'])
            else:self._valuation(state,event['at'])
        state['cursor']+=1
        return state

    def _entry(self,s,p,at):
        e=p['entry'];ids=[t['contract_id'] for t in p['terms']];q=e['quantity'];quotes=p['quotes'];cost=self.request.costs
        lots=lcm(*(int(t['lot_size']) for t in p['terms']))
        if q%lots:raise ValueError('quantity_lot_mismatch')
        qty=q if quotes else 0
        if quotes:
            for i,quote in enumerate(quotes):
                if i==0 and self.request.mode=='owned':continue
                key='bid_quantity' if i==1 else 'ask_quantity'
                if key in quote:qty=min(qty,int(num(quote[key])))
                elif self.request.fill_policy=='depth_required':qty=0
            if self.request.mode=='owned':qty=min(qty,int(num(s['inventory'].get(ids[0],'0'))))
        qty=qty//lots*lots
        slip=cost.slippage_per_unit
        prices=[num(quote['bid' if i==1 else 'ask'])+(-slip if i==1 else slip) for i,quote in enumerate(quotes)] if quotes else []
        if any(price<0 for price in prices):qty=0
        hypothetical=self.request.mode=='hypothetical'
        held=num(s['inventory'].get(ids[0],'0'))
        def stock_buy(n):
            # Rolling covered call: shares already held are reused; only the shortfall is bought.
            if not hypothetical:return 0
            return max(0,n-int(held)) if self.request.stock_policy=='top_up' else n
        max_legs=len(ids)-(0 if hypothetical else 1)
        if qty:
            # Require cash to fund purchases before using premium proceeds.
            available=max(ZERO,num(s['cash'])-cost.opening_fee_inr*max_legs)
            def need(n):return stock_buy(n)*(prices[0] if hypothetical else ZERO)+(n*prices[2] if len(ids)==3 else ZERO)
            if need(qty)>available:
                per_lot=need(lots)
                qty=min(qty,int(available/per_lot)*lots) if per_lot>0 else qty
                while qty and need(qty)>available:qty-=lots
        trade=dict(index=p['index'],decision_at=e['decision_at'],filled_at=at,quantity=qty,requested_quantity=q,unfilled_quantity=q-qty,status='filled' if qty==q else 'partial' if qty else 'no_fill',legs=[])
        s['trades'].append(trade)
        if not qty:return
        bought=stock_buy(qty)
        traded=0
        for i,id in enumerate(ids):
            n=bought if i==0 else qty
            if not n:continue
            direction=-1 if i==1 else 1
            s['inventory'][id]=text(num(s['inventory'].get(id,'0'))+direction*n)
            amount=-direction*n*prices[i]
            self._cash(s,at,amount,'fill',id)
            trade['legs'].append(dict(contract_id=id,side='sell' if direction<0 else 'buy',quantity=n,price=text(prices[i])))
            traded+=1
        leg_count=traded
        fees=cost.opening_fee_inr*leg_count
        self._cash(s,at,-fees,'opening_fees');s['total_fees']=text(num(s['total_fees'])+fees)
        s['slippage_cost']=text(num(s['slippage_cost'])+slip*(bought+qty*(len(ids)-1)))
        basis=num(s['initial_basis'][ids[0]]) if self.request.mode=='owned' else prices[0]
        metrics=_metrics(Decimal(qty),basis,num(p['terms'][1]['strike']),prices[1],num(p['terms'][2]['strike']) if len(ids)==3 else None,prices[2] if len(ids)==3 else ZERO,fees+cost.expiry_fee_inr*(len(ids)-1),self.request.initial_capital,'historical fills')
        option_cash=Decimal(qty)*(prices[1]-(prices[2] if len(ids)==3 else ZERO))-fees
        s['positions'][str(p['index'])]=dict(quantity=qty,stock_id=ids[0],option_ids=ids[1:],metrics=metrics.model_dump(mode='json'),basis=text(basis),option_cash=text(option_cash),dividends='0',action_adjusted=False)

    def _expiry(self,s,p,at):
        position=s['positions'].get(str(p['index']))
        if not position:return
        qty=num(position['quantity']);stock=position['stock_id'];price=num(p['settlements'][0]['price']);delivered=ZERO;proceeds=ZERO;expiry_fees=ZERO
        for id in position['option_ids']:
            terms=self.contract(id,at)
            if terms is None or terms['settlement_rule']!='physical-european.1':raise ValueError('settlement_terms_unavailable')
            inventory=num(s['inventory'].get(id,'0'));strike=num(terms['strike'])
            itm=price>strike if terms['kind']=='call' else price<strike
            if itm:
                # Short call and long put both deliver owned stock for strike.
                delivery=abs(inventory)
                if num(s['inventory'].get(stock,'0'))<delivery:raise ValueError('uncovered_delivery')
                s['inventory'][stock]=text(num(s['inventory'].get(stock,'0'))-delivery)
                self._cash(s,at,delivery*strike,'physical_delivery',id)
                delivered+=delivery;proceeds+=delivery*strike
            s['inventory'][id]='0'
            fee=self.request.costs.expiry_fee_inr
            self._cash(s,at,-fee,'expiry_fees',id);s['total_fees']=text(num(s['total_fees'])+fee)
            expiry_fees+=fee
        from .options_strategy_contracts import PayoffMetrics
        expected=PayoffMetrics.model_validate(position['metrics']).profit_at(price)
        realised=num(position['option_cash'])+num(position['dividends'])+proceeds-delivered*num(position['basis'])-expiry_fees
        total=realised+(qty-delivered)*(price-num(position['basis']))
        s['attribution'].append(dict(index=p['index'],settlement_price=text(price),basis_label='acquisition_cost' if self.request.mode=='owned' else 'actual_fill_cost',realised_profit=text(realised),expiry_total_profit=text(total),expiry_difference=None if position['action_adjusted'] else text(total-expected),expiry_expected_profit=None if position['action_adjusted'] else text(expected),status='corporate_action_adjusted_ledger_only' if position['action_adjusted'] else 'task2_expiry_payoff',calculation_version='options-strategy.1'))
        del s['positions'][str(p['index'])]

    def _action(self,s,row):
        at=row['effective_at'];stock=row['contract_id'];held=num(s['inventory'].get(stock,'0'))
        if row['action']=='cash_dividend':self._cash(s,at,held*num(row['amount']),'cash_dividend',stock)
        else:
            ratio=num(row['ratio'])
            if held*ratio!=(held*ratio).to_integral_value():raise ValueError('fractional_split_unsupported')
            s['inventory'][stock]=text(held*ratio)
            if stock in s['initial_basis']:
                # This acquisition basis survives closed positions and cursor
                # restart; later owned entries must use current-share basis.
                s['initial_basis'][stock]=text(num(s['initial_basis'][stock])/ratio)
            for id in row['adjusted_contract_ids'].split('|'):
                if id==stock:continue
                current=num(s['inventory'].get(id,'0'))*ratio
                terms=self.contract(id,at)
                if current%int(terms['lot_size']):raise ValueError('adjusted_lot_mismatch')
                if id in s['inventory']:s['inventory'][id]=text(current)
        for p in s['positions'].values():
            if p['stock_id']==stock:
                p['action_adjusted']=True
                if row['action']=='cash_dividend':p['dividends']=text(num(p['dividends'])+num(p['quantity'])*num(row['amount']))
                else:p['quantity']=text(num(p['quantity'])*ratio);p['basis']=text(num(p['basis'])/ratio)

    def _valuation(self,s,at):
        equity=num(s['cash']);exposure=ZERO;missing=[]
        for id,quantity in s['inventory'].items():
            q=num(quantity)
            if not q:continue
            quote=self.quote(id,at)
            if quote is None:missing.append(id);continue
            value=q*num(quote['bid' if q>0 else 'ask']);equity+=value
            if self.contract(id,at)['kind']=='equity':exposure+=abs(value)
        s['max_exposure']=text(max(exposure,num(s['max_exposure'])))
        if missing:s['performance_status']='unavailable_segments'
        point=dict(at=at,cash=s['cash'],inventory=deepcopy(s['inventory']),equity=None if missing else text(equity),missing_contracts=missing,external_flow='0')
        s['equity_curve'].append(point)
        if at==self.start:s['initial_equity']=point['equity']

    def report(self,s):
        if s['cursor']!=len(self.events):raise ValueError('unfinished_cursor')
        curve=s['equity_curve'];last=curve[-1];dd=None
        if s['performance_status']=='complete' and all(num(p['equity'])>=0 for p in curve):
            dd=unitized_drawdown([dict(observed_at=p['at'],sequence=i,equity_inr=p['equity']) for i,p in enumerate(curve)])
        return dict(version='options-backtest.1',calculation_version='options-strategy.1',dataset_hash=self.dataset['content_hash'],schema_version=self.dataset['schema_version'],cost_assumptions=self.request.costs.model_dump(mode='json'),implementation_status='implemented',dataset_status=self.dataset['declaration']['dataset_status'],live_verification='unverified',confidence='low' if self.request.fill_policy=='assume_unlimited_depth' else 'offline',assumptions=['User supplied costs; no broker verification.','Physical European settlement is explicitly declared by the dataset, not independently exchange certified.']+(['Unlimited depth explicitly assumed; low confidence.'] if self.request.fill_policy=='assume_unlimited_depth' else []),cash=s['cash'],inventory=s['inventory'],trades=s['trades'],cash_ledger=s['cash_ledger'],equity_curve=curve,attribution=s['attribution'],total_fees=s['total_fees'],slippage_cost=s['slippage_cost'],max_exposure=s['max_exposure'],performance_status=s['performance_status'],max_drawdown=text(dd) if dd is not None else None,net_profit=text(num(last['equity'])-num(s['initial_equity'])) if last['equity'] is not None and s['initial_equity'] is not None and s['performance_status']=='complete' else None,realised_cash_change=text(num(s['cash'])-self.request.initial_capital),annualized_return=None)

class SpreadEngine(HistoricalEngine):
    """Bull call spread: buy the lower-strike call, sell the higher-strike call, settle the spread at expiry.

    Holds no stock. Both legs share one expiry and one settlement price; the spread's value at expiry,
    max(S-K_long,0)-max(S-K_short,0), is credited in cash (physical delivery of both legs nets to this).
    """
    KIND='bull_call_spread'

    def _leg_ids(self,e):return [e.long_call_contract_id,e.call_contract_id]

    def _check_terms(self,terms,e):
        long,short=terms
        if any(t['kind']!='call' or t['underlying_id']!=e.stock_contract_id for t in terms):raise ValueError('selection_identity_invalid')
        if long['expiry']!=short['expiry'] or num(long['strike'])>=num(short['strike']):raise ValueError('selection_expiry_invalid')
    def __init__(self,dataset,request):
        self.dataset=dataset;self.request=BacktestRequest.model_validate(request);self.rows=dataset['rows']
        if self.request.kind!=self.KIND:raise ValueError('spread_engine_kind')
        self.start=stamp(self.request.start);self.end=stamp(self.request.end)
        self.quotes={};self.contracts={};self.settlements={}
        for r in self.rows:
            target=self.contracts if r['row_type']=='contract' else self.quotes if r['row_type']=='quote' else self.settlements if r['row_type']=='settlement' else None
            if target is not None:target.setdefault(r['contract_id'],[]).append(r)
        declared=dataset['declaration']['expected_intervals']
        def covered(id,t):return any(w['contract_id']==id and stamp(w['start'])<=t<=stamp(w['end']) for w in declared)
        self.plans=[];self.events=[];previous_end=None;relevant=set()
        for i,e in enumerate(self.request.entries):
            decision=stamp(e.decision_at);ids=self._leg_ids(e);relevant.update(ids)
            terms=[self.contract(id,decision) for id in ids]
            if any(t is None for t in terms):raise ValueError('decision_evidence_missing')
            self._check_terms(terms,e)
            if terms[-1]['expiry']<=e.decision_at.date().isoformat():raise ValueError('expiry_not_future')
            events=[]
            for t in terms:
                ss=[x for x in self.settlements.get(t['contract_id'],[]) if when(x['effective_at']).astimezone(e.decision_at.tzinfo).date().isoformat()==t['expiry'] and x['verified']=='true' and x['settlement_rule']==t['settlement_rule']]
                if len(ss)!=1:raise ValueError('settlement_missing_or_ambiguous')
                if ss[0]['known_at']>ss[0]['timestamp'] or ss[0]['timestamp']!=ss[0]['effective_at'] or ss[0]['timestamp']>self.end:raise ValueError('settlement_unsupported_period')
                events.append(ss[0])
            if len({(x['timestamp'],x['price']) for x in events})!=1:raise ValueError('settlement_conflict')
            expiry=events[0]['timestamp']
            if previous_end is not None and decision<=previous_end:raise ValueError('overlapping_positions')
            previous_end=expiry
            for id in ids:
                if self.quote(id,decision) is None:raise ValueError('decision_evidence_missing')
                if not covered(id,decision):raise ValueError('unsupported_period_undeclared')
            fills=None;fill_at=decision
            for t in sorted({q['timestamp'] for q in self.quotes.get(ids[0],[]) if decision<q['timestamp']<expiry and q['timestamp']<=self.end}):
                candidate=[next((q for q in self.quotes.get(id,[]) if q['timestamp']==t and q['known_at']<=t),None) for id in ids]
                if all(candidate):
                    if not all(covered(id,t) for id in ids):raise ValueError('unsupported_period_fill_undeclared')
                    fills=candidate;fill_at=t;break
            self.plans.append(dict(index=i,entry=e.model_dump(mode='json'),terms=terms,quotes=fills,fill_at=fill_at,expiry=expiry,settlements=events))
            self.events.append(dict(at=fill_at,order=1,kind='entry',index=i))
            self.events.append(dict(at=expiry,order=3,kind='expiry',index=i))
        if any(g['contract_id'] in relevant and self.start<=g['timestamp']<=self.end for g in dataset['coverage']['gaps']):raise ValueError('unsupported_period_quote_gap')
        if any(r['row_type']=='corporate_action' and self.start<=r['effective_at']<=self.end and (relevant & set(r['adjusted_contract_ids'].split('|'))) for r in self.rows):
            raise ValueError('corporate_action_unsupported')
        for t in sorted({self.start,self.end}|{stamp(t) for t in self.request.valuation_times}|{p['fill_at'] for p in self.plans}):
            self.events.append(dict(at=t,order=4,kind='valuation'))
        self.events.sort(key=lambda x:(x['at'],x['order'],x.get('index',0)))
        self.initial=self.initial_state()

    def _entry(self,s,p,at):
        e=p['entry'];ids=[t['contract_id'] for t in p['terms']];q=e['quantity'];quotes=p['quotes'];cost=self.request.costs
        lots=lcm(*(int(t['lot_size']) for t in p['terms']))
        if q%lots:raise ValueError('quantity_lot_mismatch')
        qty=q if quotes else 0
        if quotes:
            for quote,key in zip(quotes,('ask_quantity','bid_quantity')):
                if key in quote:qty=min(qty,int(num(quote[key])))
                elif self.request.fill_policy=='depth_required':qty=0
        qty=qty//lots*lots
        slip=cost.slippage_per_unit
        long_price=num(quotes[0]['ask'])+slip if quotes else ZERO
        short_price=num(quotes[1]['bid'])-slip if quotes else ZERO
        if short_price<0:qty=0
        debit=long_price-short_price
        fees=cost.opening_fee_inr*2
        available=num(s['cash'])-fees
        if qty and debit>0:qty=min(qty,max(0,int(available/(debit*lots)))*lots)
        if available<0:qty=0
        trade=dict(index=p['index'],decision_at=e['decision_at'],filled_at=at,quantity=qty,requested_quantity=q,unfilled_quantity=q-qty,status='filled' if qty==q else 'partial' if qty else 'no_fill',legs=[])
        s['trades'].append(trade)
        if not qty:return
        for id,price,direction in ((ids[0],long_price,1),(ids[1],short_price,-1)):
            s['inventory'][id]=text(num(s['inventory'].get(id,'0'))+direction*qty)
            self._cash(s,at,-direction*qty*price,'fill',id)
            trade['legs'].append(dict(contract_id=id,side='buy' if direction>0 else 'sell',quantity=qty,price=text(price)))
        self._cash(s,at,-fees,'opening_fees');s['total_fees']=text(num(s['total_fees'])+fees)
        s['slippage_cost']=text(num(s['slippage_cost'])+slip*qty*2)
        s['positions'][str(p['index'])]=dict(quantity=qty,option_ids=ids,long_strike=p['terms'][0]['strike'],short_strike=p['terms'][1]['strike'],debit=text(debit),opening_fees=text(fees))

    def _expiry(self,s,p,at):
        position=s['positions'].get(str(p['index']))
        if not position:return
        qty=num(position['quantity']);price=num(p['settlements'][0]['price'])
        value=max(price-num(position['long_strike']),ZERO)-max(price-num(position['short_strike']),ZERO)
        if value:self._cash(s,at,qty*value,'spread_settlement',position['option_ids'][0])
        fees=ZERO
        for id in position['option_ids']:
            s['inventory'][id]='0'
            fee=self.request.costs.expiry_fee_inr
            self._cash(s,at,-fee,'expiry_fees',id);fees+=fee
        s['total_fees']=text(num(s['total_fees'])+fees)
        total=qty*(value-num(position['debit']))-num(position['opening_fees'])-fees
        s['attribution'].append(dict(index=p['index'],settlement_price=text(price),basis_label='spread_debit',spread_value=text(value),debit=position['debit'],
            realised_profit=text(total),expiry_total_profit=text(total),expiry_difference=None,expiry_expected_profit=None,status='spread_settled',calculation_version='options-strategy.1'))
        del s['positions'][str(p['index'])]


class ShortPutEngine(SpreadEngine):
    """Cash-secured short put: sell one put, keep the premium, settle max(K-S,0) at expiry.

    Cash equal to strike x quantity is set aside for each position, so quantity is capped by cash.
    Assignment is treated as buying at the strike and selling at the expiry close (the shortfall is paid in cash).
    """
    KIND='short_put'

    def _leg_ids(self,e):return [e.put_contract_id]

    def _check_terms(self,terms,e):
        if terms[0]['kind']!='put' or terms[0]['underlying_id']!=e.stock_contract_id:raise ValueError('selection_identity_invalid')

    def _entry(self,s,p,at):
        e=p['entry'];term=p['terms'][0];id=term['contract_id'];q=e['quantity'];quotes=p['quotes'];cost=self.request.costs
        lot=int(term['lot_size'])
        if q%lot:raise ValueError('quantity_lot_mismatch')
        qty=q if quotes else 0
        if quotes:
            if 'bid_quantity' in quotes[0]:qty=min(qty,int(num(quotes[0]['bid_quantity'])))
            elif self.request.fill_policy=='depth_required':qty=0
        qty=qty//lot*lot
        slip=cost.slippage_per_unit
        price=num(quotes[0]['bid'])-slip if quotes else ZERO
        if price<=0:qty=0
        fees=cost.opening_fee_inr
        reserved=sum(num(x['collateral']) for x in s['positions'].values())
        available=num(s['cash'])-reserved-fees
        strike=num(term['strike'])
        if qty:qty=min(qty,max(0,int(available/(strike*lot)))*lot)
        trade=dict(index=p['index'],decision_at=e['decision_at'],filled_at=at,quantity=qty,requested_quantity=q,unfilled_quantity=q-qty,status='filled' if qty==q else 'partial' if qty else 'no_fill',legs=[])
        s['trades'].append(trade)
        if not qty:return
        s['inventory'][id]=text(num(s['inventory'].get(id,'0'))-qty)
        self._cash(s,at,qty*price,'fill',id)
        trade['legs'].append(dict(contract_id=id,side='sell',quantity=qty,price=text(price)))
        self._cash(s,at,-fees,'opening_fees');s['total_fees']=text(num(s['total_fees'])+fees)
        s['slippage_cost']=text(num(s['slippage_cost'])+slip*qty)
        s['positions'][str(p['index'])]=dict(quantity=qty,option_ids=[id],strike=term['strike'],premium=text(price),opening_fees=text(fees),collateral=text(strike*qty))

    def _expiry(self,s,p,at):
        position=s['positions'].get(str(p['index']))
        if not position:return
        qty=num(position['quantity']);price=num(p['settlements'][0]['price'])
        loss=max(num(position['strike'])-price,ZERO)
        if loss:self._cash(s,at,-qty*loss,'put_assignment',position['option_ids'][0])
        id=position['option_ids'][0];s['inventory'][id]='0'
        fee=self.request.costs.expiry_fee_inr
        self._cash(s,at,-fee,'expiry_fees',id);s['total_fees']=text(num(s['total_fees'])+fee)
        total=qty*(num(position['premium'])-loss)-num(position['opening_fees'])-fee
        s['attribution'].append(dict(index=p['index'],settlement_price=text(price),basis_label='put_premium',premium=position['premium'],assignment_loss=text(loss),
            realised_profit=text(total),expiry_total_profit=text(total),expiry_difference=None,expiry_expected_profit=None,
            status='assigned' if loss else 'expired_worthless',calculation_version='options-strategy.1'))
        del s['positions'][str(p['index'])]


def make_engine(dataset,request):
    """The engine for a request's strategy kind."""
    kind=request.kind if isinstance(request,BacktestRequest) else request.get('kind')
    return {'bull_call_spread':SpreadEngine,'short_put':ShortPutEngine}.get(kind,HistoricalEngine)(dataset,request)


def run_backtest(dataset,request):
    engine=make_engine(dataset,request);state=engine.initial
    while state['cursor']<len(engine.events):state=engine.step(state)
    return engine.report(state)
