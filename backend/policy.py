"""Deterministic BikeFlow decision policy, common to application and replay."""
from itertools import permutations
from math import isfinite
import re

LIMITS = {
    'freshness_minutes': (1,60), 'vehicle_capacity': (1,100), 'crew_size': (2,2),
    'min_transfer': (2,100), 'exceptional_min_transfer': (1,1), 'max_stops': (1,2),
    'alternative_distance_m': (1,1000), 'protected_availability': (3,100),
    'preferred_availability': (3,100), 'decision_horizon_min': (1,60),
    'critical_threshold': (0,0), 'high_risk_threshold': (1,99), 'observe_threshold': (2,99),
    **{f'{k}_min': (0,60) for k in ('critical_persistence','critical_with_alternative',
                                    'high_risk_persistence','observe_persistence',
                                    'dispatch_preparation','parking_preparation','final_checks','contingency')},
    'loading_min_per_bike': (1,60), 'unloading_min_per_bike': (1,60)
}
BASE_NOTE = 'Review required: no verified loading point.'


def whole(value, name, lo=0, hi=10000):
    if not re.fullmatch(r'[0-9]+', str(value)) or not lo <= int(value) <= hi:
        raise ValueError(f'{name} must be a whole number from {lo} to {hi}')
    return int(value)


def minutes(value, name):
    match = re.fullmatch(r'([0-9]{2}):([0-9]{2})', value)
    if not match:
        raise ValueError(f'{name}: expected HH:MM')
    h, m = map(int,match.groups())
    if m>=60 or h>24 or h==24 and m:
        raise ValueError(f'{name}: time outside calendar day')
    return 60*h+m


def controls(values, station_ids):
    c = {k:whole(values.get(k,''),k,*bounds) for k,bounds in LIMITS.items()}
    for k in ('crew_status','crew_start_station_id','evaluation_mode'):
        c[k] = values.get(k,'')
    if c['crew_status'] not in ('available','on_deployment','on_break','off_duty'):
        raise ValueError('Invalid crew status')
    if c['crew_start_station_id'] not in station_ids:
        raise ValueError('Current crew dock is missing or unknown')
    if c['evaluation_mode'] not in ('hypothetical','operational'):
        raise ValueError('Invalid evaluation mode')
    if not 0<c['high_risk_threshold']<c['observe_threshold']<c['preferred_availability']:
        raise ValueError('Service thresholds are out of order')
    if not c['high_risk_threshold']<c['protected_availability']<=c['preferred_availability'] or c['min_transfer']>c['vehicle_capacity']:
        raise ValueError('Protection, preference or transfer capacity is contradictory')
    delay=[c[f'{k}_min'] for k in ('critical_persistence','critical_with_alternative',
                                    'high_risk_persistence','observe_persistence')]
    if delay!=sorted(delay) or delay[-1]>c['decision_horizon_min']:
        raise ValueError('Persistence thresholds are contradictory')
    for day in ('weekday','weekend'):
        windows=[]
        for i in (1,2):
            name=f'{day}_window_{i}'
            raw=re.split(r'[–-]',values.get(name,''))
            if len(raw)!=2:
                raise ValueError(f'{name} must specify two times')
            start,end=(minutes(x.strip(),name) for x in raw)
            if end-start!=240:
                raise ValueError(f'{name} must be exactly four hours')
            windows.append((start,end))
        windows.sort()
        if windows[0][1]>windows[1][0]:
            raise ValueError(f'{day} windows overlap')
        c[day]=windows
    return c


def condition(n,c):
    if n==0:
        return 'critical'
    if n<=c['high_risk_threshold']:
        return 'high_risk'
    return 'observe' if n<=c['observe_threshold'] else 'stable'


def risk_bucket(n):
    return 0 if n==0 else 1 if n<=2 else 2 if n<=5 else 3


def remaining(local,c, *, cap_to_horizon=True):
    windows=c['weekend' if local.weekday()>=5 else 'weekday']
    at=local.hour*60+local.minute+local.second/60+local.microsecond/60_000_000
    for i,(start,end) in enumerate(windows):
        if start<=at<end:
            if i==0 and end==windows[1][0]:
                end=windows[1][1]
            return min(c['decision_horizon_min'],end-at) if cap_to_horizon else end-at
    return 0


def access(row,c):
    if c['evaluation_mode']=='hypothetical':
        return True
    return row.get('access_status')=='verified' and all(
        row.get(k,'').strip() for k in ('loading_point','approach','evidence_url'))


def note_rules(note):
    """Unstructured notes fail closed. Explicit information never overrides a block."""
    if not note.strip() or note.strip()==BASE_NOTE:
        return set()
    rules=set()
    for item in note.split('|'):
        item=item.strip()
        if item.startswith('info:'):
            continue
        token,sep,detail=item.partition(':')
        if token in ('block','no_pickup','no_delivery') and sep and detail.strip():
            rules.add(token)
        else:
            rules.add('block')
    return rules


def numeric(value):
    try:
        result=float(value)
        return result if isfinite(result) and result>=0 else None
    except (TypeError,ValueError):
        return None


def driving(routes,src,dst,c):
    if src==dst:
        return (0.,0.)
    r=routes.get((src,dst),{})
    if not r.get('evidence_url') or not ((r.get('verification_status')=='verified'
        and r.get('route_basis')=='verified_all_window_hours') or (
        c['evaluation_mode']=='hypothetical' and r.get('route_basis')=='modelled'
    )):
        return None
    t,d=(numeric(r.get(k)) for k in ('travel_minutes','driving_metres'))
    return (t,d) if t is not None and d is not None and t>0 and d>0 else None


def evaluate(c,stations,routes,risk,budget,diagnostics=None, *, planning=False, focus=''):
    """Stations carry effective inventory, observation ages, notes and eligibility."""
    details={}
    constraints=diagnostics if diagnostics is not None else {}
    for sid,s in stations.items():
        sides=[]
        for side in (0,1):
            if not s['ready']:
                sides.append({'condition':None,'reason':'Station evidence requires review'})
                continue
            n=s['counts'][side]
            state=condition(n,c)
            probability,n_obs,n_dates=risk(sid,side,n)
            healthy=[]
            uncertain=[]
            unknown=False
            for other,x in stations.items():
                if sid==other:
                    continue
                distance=numeric(routes.get((sid,other),{}).get('pedestrian_metres'))
                if distance is None:
                    unknown=True
                    continue
                if distance>c['alternative_distance_m']:
                    continue
                if not x['customer_ready']:
                    unknown=True
                elif x['counts'][side]>=6:
                    op,_,_=risk(other,side,x['counts'][side])
                    if op is None:
                        unknown=True
                        uncertain.append(dict(station_id=other,metres=distance,available=x['counts'][side]))
                    elif op<.5:
                        healthy.append({'station_id':other,'metres':distance,'available':x['counts'][side]})
            alternative='healthy' if healthy else 'unknown' if unknown else 'none'
            tier={'critical':1 if alternative=='none' else 2,
                  'high_risk':3 if alternative=='none' else 4 if probability is not None and probability>=.5 else None,
                  'observe':5 if alternative=='none' and probability is not None and probability>=.5 else None,
                  'stable':None}[state]
            if state=='high_risk' and alternative=='unknown':
                tier=None
            delay={'critical':c['critical_with_alternative_min'] if alternative=='healthy' else
                               c['critical_persistence_min'] if alternative=='none' else 0,
                   'high_risk':c['high_risk_persistence_min'],'observe':c['observe_persistence_min'],'stable':0}[state]
            persistence=s['ages'][side]
            reason='Eligible for comparison' if tier is not None else 'Monitor'
            if state=='high_risk' and alternative=='unknown':
                reason='Nearby availability or shortage risk is not sufficiently established for an early move.'
            elif state=='high_risk' and alternative=='healthy' and tier is None:
                reason='A nearby station can cover the shortage and the historical evidence does not justify an early move.'
            if tier is not None and delay and (persistence is None or persistence<delay):
                if state=='critical':
                    tier=2
                    reason='Confirmed shortage. Consider immediately at lower priority.'
                else:
                    tier=None
                    reason=f'Check again once this condition has been observed for {delay} minutes.'
            sides.append(dict(condition=state,risk=probability,risk_samples=n_obs,risk_dates=n_dates,
                              persistence_min=persistence,exception_allowed=state=='critical' and alternative=='none',
                              nearby=healthy,uncertain_nearby=uncertain,alternative=alternative,
                              tier=tier,delay_met=not delay or (persistence is not None and persistence>=delay),
                              reason=reason))
        details[sid]=sides
    if (c['crew_status']!='available' and not planning) or budget<=0 or c['max_stops']<2:
        return None,details,False
    candidates=[]
    larger_safe_services=set()
    blocked=False
    floor=c['protected_availability']
    ceiling=c['preferred_availability']
    for a,b in permutations(stations,2):
        src,dst=stations[a],stations[b]
        demand=[(a,1),(b,0)]
        active=[(details[sid][side]['tier'],sid,side) for sid,side in demand
                if details[sid][side].get('tier') is not None]
        if not active:
            continue
        relevant=not focus or any(sid==focus for _,sid,_ in active)
        pair_constraints=constraints if relevant else {}
        if not (src['ready'] and dst['ready'] and src['pickup'] and dst['delivery']):
            pair_constraints['station_restriction']=True
            continue
        available=min(c['vehicle_capacity'],src['counts'][0]-floor,dst['counts'][1]-floor,
                      *(x['limit'] for x in (src,dst)))
        # Add bikes only while a qualifying service side can benefit.
        useful=max(ceiling-stations[sid]['counts'][side] for _,sid,side in active)
        upper=min(available,useful)
        if upper<c['min_transfer']:
            pair_constraints['stock_or_capacity']=True
        if upper<1:
            continue
        first=driving(routes,c['crew_start_station_id'],a,c)
        second=driving(routes,a,b,c)
        if first is None or second is None:
            blocked=blocked or relevant
            pair_constraints['route']=True
            continue
        travel=first[0]+second[0]
        fixed=c['dispatch_preparation_min']+2*(c['parking_preparation_min']+c['final_checks_min'])+c['contingency_min']
        for qty in range(1,upper+1):
            duration=fixed+travel+qty*(c['loading_min_per_bike']+c['unloading_min_per_bike'])
            supported=[]
            for tier,sid,side in active:
                before=stations[sid]['counts'][side]
                restored=(before+qty>=c['high_risk_threshold']+1 if tier<5
                          else before+qty>=ceiling)
                if restored or before==0:
                    supported.append((tier,sid,side))
            if not supported:
                continue
            tier=min(item[0] for item in supported)
            exceptional=qty<c['min_transfer']
            can_except=any(details[sid][side]['exception_allowed'] for _,sid,side in supported)
            if qty==1 and (qty!=c['exceptional_min_transfer'] or not can_except):
                continue
            # Reject a move that would put a protected service side into supported high risk.
            pairs=[(a,0,-qty),(a,1,qty),(b,0,qty),(b,1,-qty)]
            decrease=0.
            unsafe=False
            for sid,side,delta in pairs:
                n=stations[sid]['counts'][side]
                r0,_,_=risk(sid,side,n)
                r1,_,_=risk(sid,side,n+delta)
                if delta<0 and r1 is not None and r1>=.5 and (r0 is None or r0<.5):
                    unsafe=True
                if r0 is not None and r1 is not None:
                    decrease+=r0-r1
            if unsafe:
                pair_constraints['donor_protection']=True
                continue
            if duration>budget:
                if not exceptional or qty==1:
                    if duration<pair_constraints.get('minimum_minutes',float('inf')):
                        pair_constraints.update(minimum_minutes=duration, minimum_bikes=qty)
                continue
            exception_services={(sid,side) for _,sid,side in supported
                                if details[sid][side]['exception_allowed']}
            if qty>1:
                larger_safe_services.update(exception_services)
            if exceptional and qty>1:
                continue
            restored=sum(stations[sid]['counts'][side]+qty>=(
                ceiling if rank==5 else c['high_risk_threshold']+1) for rank,sid,side in supported)
            # Prefer resolving more problems, then evidenced risk reduction and lower effort.
            confirmed=sum(details[sid][side]['delay_met'] for _,sid,side in supported)
            score=(tier,exceptional,-restored,-confirmed,-round(decrease,8),duration,qty,a,b)
            candidates.append((score,dict(pickup=a,delivery=b,bikes=qty,minutes=duration,
                                          metres=first[1]+second[1],travel_minutes=travel,
                                          preparation_handling_contingency_minutes=duration-travel,
                                          problems_addressed=len(supported),exception=exceptional,
                                          route_legs=[(c['crew_start_station_id'],a),(a,b)],
                                          primary_tier=tier),exception_services,
                               {sid for _,sid,_ in supported}))
    options=[item for item in candidates if not item[1]['exception'] or item[2]-larger_safe_services]
    if focus:
        options=[item for item in options if focus in item[3]]
    if not options:
        return None,details,blocked
    selected=min(options,key=lambda item:item[0])
    if diagnostics is not None:
        diagnostics['restored_services']=-selected[0][2]
        runner_up=min((item for item in options if item is not selected),
                      key=lambda item:item[0],default=None)
        if runner_up is None:
            diagnostics['selection_reason']='This was the only transfer that met all the checks.'
        else:
            reasons=(
                'It addresses a higher-priority shortage than the next-best option.',
                'It meets the routine transfer minimum, avoiding a one-bike exception.',
                'It restores more bike or dock availability thresholds than the next-best option.',
                'It addresses more shortages backed by the required observations.',
                'It has a greater estimated reduction in shortage risk using available history.',
                'It takes less time than the next-best qualifying option.',
                'It achieves the same ranked benefit with fewer bikes.',
                'The leading options tied on service and effort. Station ID broke the tie.',
            )
            for index,(chosen,other) in enumerate(zip(selected[0],runner_up[0])):
                if chosen!=other:
                    diagnostics['selection_reason']=reasons[min(index,len(reasons)-1)]
                    break
    return selected[1],details,blocked
