"""Local BikeFlow prototype. Uses only public input feeds and stored summaries."""
import csv
import io
import json
import os
import re
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import datetime,timezone
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from time import time_ns
from urllib.parse import parse_qs,urlsplit
from urllib.request import Request,urlopen
from zoneinfo import ZoneInfo

from policy import access,condition,controls,evaluate,note_rules,remaining,risk_bucket,whole

ROOT=Path(__file__).parent
DUBLIN=ZoneInfo('Europe/Dublin')
FEED='https://data.smartdublin.ie/dublinbikes-api/bikes/dublin_bikes/current/stations.geojson'
SHEET='https://docs.google.com/spreadsheets/d/1zPFEAQdEJ2LEX3vcwJ9_5ew1iReKwnTR2I-jXhS7BWQ/edit'
SOURCES=json.loads((ROOT/'sheet-feeds.json').read_text(encoding='utf-8'))
TABS={
    'STATIONS':set('station_id station_name access_status loading_point approach evidence_url notes rehearsal_bikes rehearsal_move_limit eligibility'.split()),
    'CONTROLS':{'setting','value'},
    'ROUTES':set('pickup_id delivery_id travel_minutes verification_status evidence_url driving_metres pedestrian_metres route_basis'.split())
}
OBSERVATION_LOCK=Lock()
LATEST_REPORTS={}
REPORT_FIELDS=('num_bikes_available','num_docks_available','capacity',
               'is_installed','is_renting','is_returning')


def fetch(url):
    with urlopen(Request(url,headers={'Cache-Control':'no-cache'}),timeout=10) as response:
        body=response.read(2_000_001)
        if len(body)>2_000_000:
            raise ValueError('Public response exceeded the size limit')
        return body.decode('utf-8-sig')


def sheet_tab(name, *, fresh=False):
    url=SOURCES[name]
    if fresh:
        # A new URL avoids reusing an older edge response. Google still controls republication.
        url+=f"{'&' if '?' in url else '?'}bikeflow_read={time_ns()}"
    reader=csv.DictReader(io.StringIO(fetch(url),newline=''))
    if not TABS[name].issubset(reader.fieldnames or ()):
        raise ValueError('Published CSV headers are missing or invalid')
    return [{k:(v or '').strip() for k,v in row.items() if k is not None} for row in reader]


def keyed(rows,*keys):
    found={}
    for row in rows:
        key=tuple(str(row.get(k,'')).strip() for k in keys)
        if not any(key) and not any(row.values()):
            continue
        if not all(key) or key in found:
            raise ValueError('Missing or duplicate identifier')
        found[key]=row
    return found


def read_live():
    features=json.loads(fetch(FEED))['features']
    return {key[0]:row for key,row in keyed(
        (f['properties'] for f in features if f['properties'].get('system_id')=='dublin_bikes'),
        'station_id').items()}


def sources(rehearsal=False, snapshot=None):
    values,errors={},[]
    with ThreadPoolExecutor(max_workers=4) as pool:
        tasks={k:pool.submit(sheet_tab,k,fresh=rehearsal and k=='STATIONS') for k in TABS}
        if snapshot is None:
            tasks['Smart Dublin']=pool.submit(read_live)
        else:
            values['Smart Dublin']=snapshot['stations']
        for key,future in tasks.items():
            try:
                values[key]=future.result()
            except (OSError,ValueError,TypeError,KeyError) as error:
                if key=='Smart Dublin':
                    values[key]={}
                    values['live_issue']='Smart Dublin could not be refreshed. Any previously retrieved readings are checked against the freshness limit.'
                else:
                    errors.append(f'{key}: {error}')
    return values,errors


def read_csv(name):
    with (ROOT/name).open(encoding='utf-8-sig',newline='') as file:
        return list(csv.DictReader(file))


def saved():
    risk_rows=read_csv('risk.csv')
    profiles={(r['station_id'],int(r['side']),r['day_type'],int(r['band']),int(r['bucket'])):
              (float(r['probability']) if r['probability'] else None,int(r['n']),int(r['dates']))
              for r in risk_rows}
    return profiles,{r['station_id'] for r in risk_rows}


def persistence(records,defaults,rehearsal,now):
    path=Path(os.environ.get('BIKEFLOW_STATE_DB',ROOT/'local-state.sqlite3'))
    with closing(sqlite3.connect(path,timeout=10)) as db, db:
        db.execute('CREATE TABLE IF NOT EXISTS samples (dock TEXT, stamp INTEGER, bikes INTEGER, docks INTEGER, eligible INTEGER, PRIMARY KEY (dock,stamp))')
        db.execute('DELETE FROM samples WHERE stamp < ?', (int(now.timestamp())-7200,))
        for sid,s in records.items():
            stamp=s['stamp']
            if stamp is None:
                continue
            db.execute('INSERT INTO samples VALUES (?,?,?,?,?) ON CONFLICT(dock,stamp) DO UPDATE SET eligible=CASE '
                       'WHEN samples.eligible=1 AND excluded.eligible=1 AND samples.bikes=excluded.bikes '
                       'AND samples.docks=excluded.docks THEN 1 ELSE 0 END',
                       (sid,stamp,*s['observed'],int(s['sample_valid'])))
            if not s['sample_valid'] or rehearsal and s['counts']!=s['observed']:
                continue
            past=list(db.execute('SELECT stamp,bikes,docks,eligible FROM samples WHERE dock=? AND stamp<=? ORDER BY stamp DESC',
                                 (sid,stamp)))
            if not past or not past[0][3]:
                s['ready']=s['customer_ready']=False
                s['sample_valid']=False
                s['warnings'].append('Conflicting or ineligible observation at the same report timestamp')
                continue
            age=[]
            for side,n in enumerate(s['counts']):
                previous=stamp
                for t,b,d,valid in past[1:]:
                    if not valid or previous-t>300 or condition((b,d)[side],defaults)!=condition(n,defaults):
                        break
                    previous=t
                age.append((stamp-previous)/60 if previous<stamp else None)
            s['ages']=tuple(age)


def record(row,live,c,known,now,rehearsal):
    flags=[]
    sid=row['station_id']
    count=(None,None)
    stamp=age=None
    live_ok=False
    if live:
        try:
            stamp=whole(live.get('last_reported'),'report timestamp',1,4_000_000_000)
            age=(now.timestamp()-stamp)/60
            if live.get('conflicting_report'):
                raise ValueError('Conflicting or invalid evidence for the latest station report')
            count=tuple(whole(live.get(k),k) for k in ('num_bikes_available','num_docks_available'))
            cap=whole(live.get('capacity'),'capacity',1)
            if any(live.get(k) is False for k in ('is_installed','is_renting','is_returning')):
                raise ValueError('Latest station report indicates a closure or service restriction')
            if not 0<=age<=c['freshness_minutes']:
                raise ValueError('Station report is stale or future-dated')
            if sum(count)>cap or not all(live.get(k) is True for k in ('is_installed','is_renting','is_returning')):
                raise ValueError('Station inventory or operating status is ineligible')
            live_ok=True
        except ValueError as error:
            flags.append(str(error))
    else:
        flags.append('Station missing from live feed')
    rules=note_rules(row['notes'])
    if 'block' in rules:
        flags.append('Restriction or ambiguous note requires review')
    if row['eligibility']!='eligible':
        flags.append('Station is not eligible in the Sheet')
    legal=access(row,c)
    if not legal:
        flags.append('Loading access lacks operational confirmation')
    effective=count
    limit=c['vehicle_capacity']
    scenario=None
    if rehearsal:
        scenario={'bikes_override':None,'move_limit_override':None}
        try:
            if row['rehearsal_bikes']:
                if not live_ok:
                    raise ValueError('Bike override requires valid usable capacity')
                b=whole(row['rehearsal_bikes'],'rehearsal_bikes',0,sum(count))
                effective=(b,sum(count)-b)
                scenario['bikes_override']=b
            if row['rehearsal_move_limit']:
                limit=whole(row['rehearsal_move_limit'],'rehearsal_move_limit',0,limit)
                scenario['move_limit_override']=limit
        except ValueError as error:
            flags.append(str(error))
    return dict(observed=count,counts=effective,stamp=stamp,report_age=age,limit=limit,scenario=scenario,
                sample_valid=live_ok,ready=not flags,customer_ready=live_ok,
                pickup='no_pickup' not in rules,delivery='no_delivery' not in rules,
                ages=(None,None),warnings=flags+(['No matching historical summary for this station']
                                                if sid not in known else []),name=row['station_name'],note=row['notes'],
                access_status=row['access_status'])


def latest_report(sid, incoming, now):
    """Keep the freshest evidence, including reports that invalidate an earlier count."""
    with OBSERVATION_LOCK:
        stamp, prior = LATEST_REPORTS.get(sid, (0, None))
        if incoming is None:
            return prior, 'previously_retrieved' if prior else 'unavailable'
        try:
            reported=whole(incoming.get('last_reported'),'report timestamp',1,4_000_000_000)
            if reported>now.timestamp():
                raise ValueError('Future-dated report')
        except ValueError:
            # Keep the last known timestamp as a watermark. An older or equal
            # report cannot clear the restriction from this invalid response.
            if not stamp:
                return incoming,'current_feed'
            prior={'last_reported':stamp,'conflicting_report':True}
            LATEST_REPORTS[sid]=(stamp,prior)
            return prior,'current_feed'
        if reported<stamp:
            return prior,'previously_retrieved'
        if reported==stamp and prior:
            if prior.get('conflicting_report') or any(
                    (type(prior.get(k)),prior.get(k))!=(type(incoming.get(k)),incoming.get(k))
                    for k in REPORT_FIELDS):
                prior={'last_reported':stamp,'conflicting_report':True}
                LATEST_REPORTS[sid]=(stamp,prior)
            return prior,'seen_again'
        LATEST_REPORTS[sid]=(reported,incoming)
        return incoming,'new_report'


def answer(kind='dispatch',rehearsal=False,station='',now=None, *, demonstration=False):
    snapshot=json.loads((ROOT/'demo-snapshot.json').read_text(encoding='utf-8-sig')) if demonstration else None
    values,errors=sources(rehearsal,snapshot) if demonstration else sources(rehearsal)
    now=datetime.fromisoformat(snapshot['captured_at']) if demonstration else now or datetime.now(timezone.utc)
    local=now.astimezone(DUBLIN)
    payload={'outcome':'Review required','time':local.isoformat(),'source':FEED,
             'sheet':SHEET,'issues':errors,'rehearsal':rehearsal,'question':kind,
             'human_approval_required':True}
    if demonstration:
        payload.update(demonstration=True,snapshot_at=local.isoformat(),
                       snapshot_provenance=snapshot['provenance'],source=snapshot['provenance'])
    if errors:
        payload['next_action']='Check the listed data sources, then ask BikeFlow again.'
        return payload
    try:
        stations={key[0]:r for key,r in keyed(values['STATIONS'],'station_id').items()}
        if not stations or any(not re.fullmatch(r'[0-9]+',s) or not r['station_name'] for s,r in stations.items()):
            raise ValueError('Invalid pilot station ID or name')
        conf=controls({key[0]:r['value'] for key,r in keyed(values['CONTROLS'],'setting').items()},stations)
        routes=keyed(values['ROUTES'],'pickup_id','delivery_id')
        if any(a==b or a not in stations or b not in stations for a,b in routes):
            raise ValueError('Route has an invalid or unknown station ID')
        profile,known=saved()
    except (OSError,ValueError,KeyError,TypeError) as error:
        errors.append(str(error))
        payload['next_action']='Correct the listed configuration or saved data issue, then try again.'
        return payload
    if values.get('live_issue'):
        payload['live_issue']=values['live_issue']
    rows={}
    for sid,settings in stations.items():
        incoming=values['Smart Dublin'].get(sid)
        report,provenance=(incoming,'demonstration_snapshot') if demonstration else latest_report(sid,incoming,now)
        rows[sid]=record(settings,report,conf,known,now,rehearsal)
        rows[sid]['report_source']=provenance
    if not demonstration:
        try:
            persistence(rows,conf,rehearsal,now)
        except sqlite3.Error:
            errors.append('Persistence store unavailable. No persistence has been inferred.')
        if not payload.get('live_issue') and not any(row['sample_valid'] for row in rows.values()):
            payload['live_issue']='Smart Dublin supplied no usable current reports for the six pilot stations.'
    day='weekend' if local.weekday()>=5 else 'weekday'
    def risk(sid,side,n):
        return profile.get((sid,side,day,local.hour//3,risk_bucket(n)),(None,0,0))
    scheduled_minutes=remaining(local,conf,cap_to_horizon=False)
    budget=conf['decision_horizon_min']
    crew_available=conf['crew_status']=='available'
    planning=not scheduled_minutes or not crew_available
    constraints={}
    focus=station if kind=='station' and station in rows else ''
    move,details,blocked=evaluate(conf,rows,routes,risk,budget,constraints,planning=planning,focus=focus)
    considered={focus:rows[focus]} if focus else rows
    any_ready=any(r['ready'] for r in considered.values())
    any_action=any(any(x.get('tier') is not None for x in details[sid]) for sid in considered)
    operational_review=conf['evaluation_mode']=='operational' and any(
        r['access_status']!='verified' for r in considered.values())
    overrun=max(0,move['minutes']-scheduled_minutes) if move and scheduled_minutes else 0
    safety_review=blocked or not any_ready or operational_review or constraints.get('donor_protection') or any(
        not row['ready'] for row in considered.values())
    outcome=('Planning recommendation' if move and planning else
             'Overrun approval required' if move and overrun else
             'Deployment recommended' if move else 'Review required' if safety_review else 'Hold')
    payload.update(outcome=outcome,mode=conf['evaluation_mode'],crew_status=conf['crew_status'],
                   remaining_minutes=round(scheduled_minutes,1),within_schedule=bool(scheduled_minutes),
                   decision_horizon_minutes=budget,planning_only=planning,
                   execution_status=('restricted' if move and planning else
                                     'approval_required' if move else 'no_feasible_recommendation'),
                   intervention_justified=any_action,stations=rows,details=details,move=move)
    attention=[]
    for sid,row in considered.items():
        concerns=[]
        for side,unit in enumerate(('bikes','free docks')):
            evidence=details[sid][side]
            state=evidence['condition']
            if state in ('critical','high_risk') or (state=='observe' and (evidence['risk'] or 0)>=.5):
                qty=row['counts'][side]
                concerns.append(f'no {unit}' if qty==0 else f'only {qty} {unit[:-1] if qty==1 else unit}')
        if not row['ready']:
            concerns.extend(row['warnings'])
        if concerns:
            attention.append(f"{row['name']} ({'; '.join(concerns)})")
    payload['attention']=attention
    if not move and not any_action:
        payload['hold_evidence']=list(dict.fromkeys(
            side['reason'] for sid in considered for side in details[sid]
            if side['reason'].startswith(('Nearby availability','Check again once','A nearby station'))
        ))
    payload['ai_controls']={k:conf[k] for k in ('vehicle_capacity','crew_size','crew_status',
        'min_transfer','max_stops','decision_horizon_min','freshness_minutes','protected_availability','evaluation_mode')}
    if move:
        move['selection_reason']=constraints['selection_reason']
        move['restored_services']=constraints['restored_services']
        move['overrun_minutes']=round(overrun,2) if scheduled_minutes else None
        if planning:
            reasons=[]
            if not scheduled_minutes:
                reasons.append('The crew is not scheduled now.')
            if not crew_available:
                status=conf['crew_status'].replace('_',' ')
                reasons.append(f'The crew is {status}.')
            payload['next_action']=' '.join(reasons+[
                'Planning only. When the crew is next available within operating hours, refresh both counts and confirm loading access at both stops before seeking approval from the Head of Operations.'])
        elif overrun:
            payload['next_action']=('Refresh bike and dock counts at both stops, confirm loading access for the extended period, '
                                    'and obtain explicit approval from the Head of Operations for the overrun before dispatch.')
        else:
            payload['next_action']='The Head of Operations may approve, modify or reject this proposal after checking fresh bike and dock counts, loading access and crew availability.'
        move['access_evidence']=[
            dict(station=rows[sid]['name'],status=rows[sid]['access_status'],
                 loading_point=stations[sid]['loading_point'])
            for sid in (move['pickup'],move['delivery'])]
        move['route_basis']=[
            routes.get(tuple(leg),{}).get('route_basis','same starting station')
            for leg in move['route_legs']]
        a,b,n=move['pickup'],move['delivery'],move['bikes']
        move['after']={a:(rows[a]['counts'][0]-n,rows[a]['counts'][1]+n),
                       b:(rows[b]['counts'][0]+n,rows[b]['counts'][1]-n)}
    elif focus and not rows[focus]['ready']:
        payload['next_action']=f"Review the station evidence for {rows[focus]['name']} and refresh before considering a transfer."
    elif conf['max_stops']<2:
        payload['next_action']='A transfer needs two stops. Confirm the stop limit in Pilot controls.'
    elif 'minimum_minutes' in constraints:
        qty=constraints['minimum_bikes']
        needed=constraints['minimum_minutes']
        unit='bike' if qty==1 else 'bikes'
        payload['next_action']=(f'The decision horizon is {budget} minutes. The quickest eligible move '
                                f'({qty} {unit}) needs {needed:.1f} minutes. '
                                'Reassess when station conditions change.')
    elif constraints.get('route'):
        payload['next_action']='Route or loading evidence is missing for a candidate move. Review the route in Pilot controls and try again.'
    elif constraints.get('donor_protection'):
        payload['next_action']='A transfer could leave a station short. Check again after fresh station reports arrive.'
    elif constraints.get('stock_or_capacity'):
        payload['next_action']='No eligible pair can move enough bikes within the stock, dock and vehicle limits. Check again after counts change.'
    elif outcome=='Review required' or constraints.get('station_restriction'):
        payload['next_action']=('Wait for a fresh station report before considering a transfer. Historical comparisons are still available.'
                                if payload.get('live_issue') and not any(row['sample_valid'] for row in rows.values())
                                else 'Check the station cards for missing reports or restrictions, then refresh before deciding.')
    elif any_action:
        payload['next_action']='The available transfers did not meet the service improvement checks. Monitor the affected stations and refresh when counts change.'
    elif attention:
        payload['next_action']='Monitor these stations and refresh when their availability changes.'

    else:
        payload['next_action']=(
            'Monitor station availability and reassess when the crew is next available within pilot hours.'
            if planning else 'Keep the crew available and check again when station availability drops.')
    if not move and not crew_available:
        status=conf['crew_status'].replace('_',' ')
        payload['next_action']+=f' The crew is {status}.'
    if not move and not scheduled_minutes:
        payload['next_action']+=' The crew is outside pilot hours.'
    if kind=='station':
        payload['selected_station']=station if station in stations else ''
        if station not in stations:
            payload['explanation']='Select a station in the current Sheet.'
    elif kind in ('history','history_times','history_compare'):
        scope='common_june_1_16' if kind=='history_compare' else 'available_june'
        history=[r for r in read_csv('history.csv') if r['scope']==scope
                 and (r['time_band']=='all')==(kind!='history_times')
                 and (not station or r['station_id']==station)]
        payload['historical_reference']=history
        payload['explanation']='June 2024–2026. Compare rates and valid hours for each station and day type.'
    elif kind=='strategy':
        payload['strategy_evidence']=read_csv('final-comparison.csv')
        payload['explanation']='Observed availability includes existing operator activity. Other rows are projections.'
    elif kind=='ranking':
        totals={}
        for r in read_csv('history.csv'):
            if r['scope']!='available_june' or r['time_band']!='all':
                continue
            bucket=totals.setdefault(r['station_id'],[0,0,0])
            for i,k in enumerate(('zero_bike_hours','zero_dock_hours','valid_hours')):
                bucket[i]+=int(r[k])
        payload['shortage_ranking']=[
            dict(station=sid,bikes=b,docks=d,samples=n,
                 combined_rate=round((b+d)/n*100,2)) for sid,(b,d,n) in totals.items() if n]
        payload['shortage_ranking'].sort(key=lambda row:(-row['combined_rate'],row['station']))
        payload['explanation']='Ranks sampled June 2024–2026 shortage counts per 100 valid hours. Coverage varies by station.'
    elif kind=='coverage':
        payload['strategy_evidence']=[r for r in read_csv('final-comparison.csv')
                                      if r['strategy']=='observed_reference']
        payload['explanation']='Current pilot schedule selected by management (Dublin local time). '
        for group in ('weekday','weekend'):
            display=', '.join(f'{a//60:02d}:{a%60:02d}–{b//60:02d}:{b%60:02d}' for a,b in conf[group])
            payload['explanation']+=f'{group.title()}: {display}. '
        payload['explanation']+='The archived replay used its original coverage windows; these figures were not recalculated for the new schedule.'
    elif kind=='risk':
        payload['risk_scope']=dict(day=day,start=local.hour//3*3)
        payload['risk_evidence']=[]
        for sid,row in rows.items():
            if station and sid!=station:
                continue
            for side in (0,1):
                n=row['counts'][side] if row['sample_valid'] and row['customer_ready'] else None
                probability,samples,dates=risk(sid,side,n) if n is not None else (None,0,0)
                payload['risk_evidence'].append(dict(station=sid,side=side,start_count=n,
                                                     probability=probability,samples=samples,dates=dates))
    elif kind!='dispatch':
        payload.update(outcome='Out of scope',move=None,
                       next_action='Choose a station, deployment, or historical question in the menu.',
                       explanation='This prototype answers station availability, deployment and stored historical questions. '
                                   'It cannot tell who rented a bike, why an outage occurred, or perform a transfer.')
    return payload


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        request=urlsplit(self.path)
        if request.path in ('/','/index.html'):
            data=(ROOT/'index.html').read_bytes()
            mime='text/html'
        elif request.path=='/api/question':
            params=parse_qs(request.query)
            get=lambda name,default='':params.get(name,[default])[0]
            try:
                data=json.dumps(answer(get('kind','dispatch'),get('rehearsal')=='1',get('station'))).encode()
            except (OSError,ValueError,KeyError,TypeError) as error:
                data=json.dumps({'outcome':'Review required','issues':[str(error)],
                                 'human_approval_required':True,
                                 'next_action':'Check the listed issue and try again.'}).encode()
            mime='application/json'
        else:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header('Content-Type',mime+'; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('Content-Length',str(len(data)))
        self.end_headers()
        self.wfile.write(data)


if __name__=='__main__':
    print('BikeFlow Dublin: http://127.0.0.1:8765')
    ThreadingHTTPServer(('127.0.0.1',8765),Handler).serve_forever()
