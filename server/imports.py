"""Source records never rewrite posted inventory. Imports run inside transactions."""
import json, csv, io
from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from .db import uid, one, rows, settings
from .order_rules import order_lines
from . import blends
from .domain import JST, stamp, now, dt, weight, positive, create_batch, issue, audit, stock, delta, begin_move, eligibility

def roast_import(db,r,actor='Roast.World'):
    external=str(r.get('uid','')).strip()
    if not external: raise ValueError('External roast ID is required.')
    existing=db.execute('SELECT * FROM batches WHERE external_id=?',(external,)).fetchone()
    start=settings(db).get('roastworld_start_at')
    if start and not existing:
        try:source_time=datetime.fromtimestamp(int(r['dateTime'])/1000,timezone.utc)
        except (ValueError,KeyError,TypeError,OverflowError,OSError):source_time=None
        if source_time is not None and source_time<dt(start):
            db.execute("UPDATE issues SET resolved=1 WHERE source='roastworld' AND external_id=? AND kind='import_review'",(external,))
            return {'skipped':True,'reason':'before_import_start'}
    db.execute('INSERT INTO imports VALUES (?,?,?,?) ON CONFLICT(source,external_id) DO UPDATE SET payload=excluded.payload,updated_at=excluded.updated_at',('roastworld',external,json.dumps(r),now(db)))
    if existing:
        old=json.loads(existing['source_json'] or '{}')
        changed=any(old.get(k)!=r.get(k) for k in ('weightGreen','weightRoasted','dateTime','beanId','blendId','roastName','tags'))
        if changed: issue(db,'roastworld',external,'source_edit','Source weights, date or coffee changed. Review the source snapshot; posted inventory and batch policy were preserved.')
        db.execute('UPDATE batches SET source_json=?,source_updated=? WHERE id=?',(json.dumps(r),str(r.get('updatedAt','')),existing['id']))
        return {'batch_id':existing['id'],'duplicate':True}
    coffee_id,routing_error=blends.route(db,r)
    mapping={'coffee_id':coffee_id} if coffee_id else None
    errors=[]
    if not mapping: errors.append(routing_error or 'Bean mapping missing')
    try:
        roasted=stamp(datetime.fromtimestamp(int(r['dateTime'])/1000,timezone.utc));g=positive(r['weightGreen']);o=positive(r['weightRoasted'])
        if o>=g or dt(roasted)>dt(now(db)): raise ValueError()
    except (ValueError,KeyError,TypeError,OverflowError): errors.append('Confirm credible measured input/output and past roast timestamp')
    if not errors and blends.profile(db,coffee_id):
        try:blends.charge(db,coffee_id,roasted,g,check_stock=bool(settings(db)['cutover_at'] and dt(roasted)>=dt(settings(db)['cutover_at'])))
        except ValueError as e:errors.append(str(e))
    if errors:
        issue(db,'roastworld',external,'import_review','; '.join(errors));return {'pending':True}
    cutover=settings(db)['cutover_at'];history=not cutover or dt(roasted)<dt(cutover)
    result=create_batch(db,{'coffee_id':mapping['coffee_id'],'green_g':str(g/1000),'output_g':str(o/1000),'roasted_at':roasted},actor,'roastworld:'+external,external,history)
    db.execute('UPDATE batches SET source_json=?,source_updated=? WHERE id=?',(json.dumps(r),str(r.get('updatedAt','')),result['batch_id']))
    # Create zero stock scope so historical opening counts can be entered explicitly.
    from .domain import stock_id
    stock_id(db,result['batch_id'],'roastery')
    db.execute("UPDATE issues SET resolved=1 WHERE source='roastworld' AND external_id=? AND kind='import_review'",(external,))
    return {**result,'history_only':history}

def release_excess(db,line_id,limit,actor):
    rs=rows(db,'SELECT * FROM reservations WHERE line_id=? ORDER BY created_at,rowid',(line_id,));left=limit
    for r in rs:
        keep=min(r['quantity_mg'],max(0,left))
        current=stock(db,r['stock_id']);mapping=one(db,'SELECT v.* FROM variants v JOIN lines l ON l.variant_id=v.id WHERE l.id=?',(line_id,))
        if mapping['kind']!='coffee' or current['coffee_id']!=mapping['coffee_id'] or current['package_id'] not in ('bulk',mapping['package_id']):keep=0
        if current['package_mg']:keep=(keep//current['package_mg'])*current['package_mg']
        left-=keep
        if keep<r['quantity_mg']:
            audit(db,actor,'order_allocation_released',{'reservation':r,'retained_mg':keep})
            if keep: db.execute('UPDATE reservations SET quantity_mg=? WHERE id=?',(keep,r['id']))
            else: db.execute('DELETE FROM reservations WHERE id=?',(r['id'],))

def shopify_deadline(created_at):
    day=dt(created_at).astimezone(JST).date()
    weekday=day.weekday()
    days_until_dispatch=3-weekday if weekday<3 else 7-weekday
    return stamp(datetime.combine(day+timedelta(days=days_until_dispatch),time(23,59),JST))

def order_import(db,o,actor='Shopify'):
    id=o['id']; updated=stamp(o['updatedAt'])
    existing=db.execute('SELECT * FROM orders WHERE id=?',(id,)).fetchone()
    if existing and dt(existing['updated_at'])>dt(updated): return {'stale':True}
    cancelled=bool(o.get('cancelledAt'));payment=o.get('displayFinancialStatus','UNKNOWN')
    created=stamp(o['createdAt']) if o.get('createdAt') else existing['created_at'] if existing else None
    closed=stamp(o['closedAt']) if o.get('closedAt') else None
    due=shopify_deadline(created) if created and not (existing and existing['due_at']) else None
    db.execute('''INSERT INTO orders(id,number,payment,cancelled,fulfillment,updated_at,source,delivery,created_at,closed_at,due_at)
        VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
        number=excluded.number,payment=excluded.payment,cancelled=excluded.cancelled,fulfillment=excluded.fulfillment,
        updated_at=excluded.updated_at,delivery=excluded.delivery,created_at=excluded.created_at,closed_at=excluded.closed_at,
        due_at=COALESCE(orders.due_at,excluded.due_at)''',
        (id,o['name'],payment,int(cancelled),o.get('displayFulfillmentStatus',''),updated,'shopify',
         o.get('deliveryMethod','Not supplied — confirm dispatch / pickup'),created,closed,due))
    seen=[]
    for l in o['lines']:
        lid=l['id'];seen.append(lid);variant=l.get('variant',{});vid=variant.get('id') if variant else None;vid=vid or 'unmapped:'+lid
        db.execute("INSERT OR IGNORE INTO variants(id,sku,kind) VALUES (?,?,'unresolved')",(vid,l.get('sku') or ''))
        remaining=int(l['unfulfilledQuantity']);quantity=int(l.get('currentQuantity',l['quantity']))
        if remaining<0 or quantity<0 or remaining>quantity: raise ValueError('Invalid imported line quantities; review source order.')
        db.execute('INSERT INTO lines VALUES (?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET variant_id=excluded.variant_id,title=excluded.title,quantity=excluded.quantity,unfulfilled=excluded.unfulfilled',(lid,id,vid,l['title'],quantity,remaining))
        v=one(db,'SELECT * FROM variants WHERE id=?',(vid,))
        if v['kind']=='unresolved': issue(db,'shopify',vid,'variant_mapping','Map this stable variant ID to coffee and net package size, exclude merchandise, or leave bundles unresolved.')
        size=one(db,'SELECT weight_mg FROM packages WHERE id=?',(v['package_id'],))['weight_mg'] if v['kind']=='coffee' and v['package_id'] else 0
        eligible=not cancelled and payment in settings(db)['eligible_payments']
        release_excess(db,lid,remaining*size if eligible else 0,actor)
    for l in rows(db,'SELECT id FROM lines WHERE order_id=?',(id,)):
        if l['id'] not in seen:
            db.execute('UPDATE lines SET unfulfilled=0 WHERE id=?',(l['id'],));release_excess(db,l['id'],0,actor)
    for f in o.get('fulfillments',[]):
        if f.get('status') not in ('SUCCESS','success'): continue
        db.execute('INSERT OR IGNORE INTO fulfillment_events VALUES (?,?,?,?,0)',(f['id'],id,stamp(f['createdAt']),json.dumps(f)))
        event=one(db,'SELECT * FROM fulfillment_events WHERE id=?',(f['id'],))
        if not event['recorded']: issue(db,'shopify',f['id'],'external_fulfillment','Shopify confirms fulfillment. Record the actual batch pick; inventory has not been guessed or deducted.')
    from .profit import import_shopify
    import_shopify(db,o)
    return {'order_id':id}

def shipment_requirements(db, fulfillment_id):
    event = one(db, 'SELECT * FROM fulfillment_events WHERE id=?', (fulfillment_id,))
    if event['recorded']:
        raise ValueError('Fulfillment already reconciled.')
    lines = {line['id']: line for line in order_lines(db, event['order_id'])}
    required = {}
    for item in json.loads(event['payload'])['lines']:
        line = lines.get(item['line_id'])
        if line and line['kind'] == 'noncoffee':
            continue
        if not line or line['kind'] != 'coffee' or not line['weight_mg']:
            raise ValueError('Map every coffee variant before confirming the pick.')
        quantity = int(item['quantity'])
        if quantity < 0:
            raise ValueError('Invalid shipment quantity.')
        if quantity:
            entry = required.setdefault(line['id'], {**line, 'target_mg': 0})
            entry['target_mg'] += quantity * line['weight_mg']
    return event, required


def shipment_source_matches(line, source):
    if source['coffee_id'] != line['coffee_id']:
        return False
    if source['package_id'] == 'bulk':
        return source['location_id'] in ('roastery', 'packing')
    return source['package_id'] == line['package_id']


def shipment_readiness(source, shipped_at):
    if source['roasted_at'] and dt(source['roasted_at']) > dt(shipped_at):
        return False, None, 'Roasted after shipment'
    return eligibility(source, 'dispatch', shipped_at)


def suggest_shipment_picks(groups):
    """Prefill by roast date from one coffee's shared stock.

    Matching bags serve one size only. Protect bulk needed by other sizes so
    an older bulk batch doesn't prevent those lines from being filled.
    """
    available = {}
    bulk_needed = []
    for items in groups:
        packed = 0
        for row in items[0]['stocks']:
            source = row['stock']
            if source['readiness']['dispatch']['eligible']:
                available[source['id']] = row['available']
                if row['bags']:
                    packed += row['available']
        bulk_needed.append(max(0, sum(item['target_mg'] for item in items) - packed))

    bulk_left = sum(available.get(row['stock']['id'], 0)
                    for row in groups[0][0]['stocks'] if not row['bags'])
    bulk_needed_later = sum(bulk_needed)
    for items, required_bulk in zip(groups, bulk_needed):
        bulk_needed_later -= required_bulk
        bulk_budget = min(bulk_left, max(required_bulk, bulk_left - bulk_needed_later))
        for item in items:
            left = item['target_mg']
            unit = item['unit_mg']
            # A line can combine bulk from several batches with whole packed bags.
            # Budget bulk in whole-bag weights so those two sources fit together.
            line_bulk = bulk_budget // unit * unit
            for row in item['stocks']:
                stock_id = row['stock']['id']
                amount = min(left, available.get(stock_id, 0))
                if row['bags']:
                    amount = amount // unit * unit
                    row['initial'] = amount // unit
                else:
                    amount = min(amount, line_bulk)
                    row['initial'] = amount / 1000
                    line_bulk -= amount
                    bulk_budget -= amount
                    bulk_left -= amount
                if amount:
                    available[stock_id] -= amount
                    left -= amount


def shipment_pick_options(db, fulfillment_id):
    event, required = shipment_requirements(db, fulfillment_id)
    items = []
    groups = defaultdict(lambda: defaultdict(list))
    for line in required.values():
        candidates = rows(db, """SELECT s.id FROM stocks s JOIN batches b ON b.id=s.batch_id
            WHERE b.coffee_id=? AND s.quantity_mg>0
            ORDER BY b.roasted_at,b.code,s.package_id='bulk',s.location_id,s.id""", (line['coffee_id'],))
        sources = []
        for candidate in candidates:
            source = stock(db, candidate['id'])
            if not shipment_source_matches(line, source):
                continue
            eligible, ready_at, label = shipment_readiness(source, event['at'])
            source['readiness'] = {'dispatch': {'eligible': eligible, 'ready_at': ready_at, 'label': label}}
            sources.append({'stock': source, 'available': source['quantity_mg'] - source['reserved_mg'],
                            'bags': source['package_id'] != 'bulk'})
        item = {'index': len(items), 'line_id': line['id'], 'title': line['title'], 'use': 'dispatch',
                'unit_mg': line['weight_mg'], 'target_mg': line['target_mg'], 'stocks': sources}
        items.append(item)
        groups[line['coffee_id']][line['package_id']].append(item)

    for coffee_groups in groups.values():
        suggest_shipment_picks(list(coffee_groups.values()))
    return {'items': items}


def fulfillment_pick(db,d,actor,request_id):
    m,repeat=begin_move(db,'shipment',actor,d,request_id)
    if repeat:return {'duplicate':True,'movement_id':m}
    f,required=shipment_requirements(db,d['fulfillment_id'])
    allocated={}
    for pick in d['picks']:
        line=pick['line_id'];q=positive(pick['grams']);s=stock(db,pick['stock_id']);req=required.get(line)
        if not req or not shipment_source_matches(req,s):
            raise ValueError('Choose the matching bag size or bulk of this coffee at the roastery or packing area.')
        eligible,_,why=shipment_readiness(s,f['at'])
        if not eligible: raise ValueError('Cannot use this batch for this shipment: '+why+'.')
        # Remaining-order reservations cannot be consumed for an already fulfilled quantity.
        extra=-delta(db,m,s['id'],-q)
        db.execute('INSERT INTO fulfillment_picks(fulfillment_id,line_id,stock_id,movement_id,quantity_mg,overfill_mg) VALUES (?,?,?,?,?,?)',(f['id'],line,s['id'],m,q,extra))
        allocated[line]=allocated.get(line,0)+q
    if {k:v['target_mg'] for k,v in required.items()}!=allocated: raise ValueError('Picks must exactly cover all coffee quantities in this fulfillment.')
    db.execute('UPDATE fulfillment_events SET recorded=1 WHERE id=?',(f['id'],));db.execute("UPDATE issues SET resolved=1 WHERE source='shopify' AND external_id=? AND kind='external_fulfillment'",(f['id'],));audit(db,actor,'fulfillment_pick',d)
    return {'movement_id':m}

def csv_preview(db,text):
    records=[];seen=set()
    for n,r in enumerate(csv.DictReader(io.StringIO(text)),2):
        errors=[]
        if not {'external_id','bean_id','roasted_at','green_g','output_g'}<=r.keys(): raise ValueError('Use the supplied CSV template; this is not an asserted RoasTime export format.')
        id=r['external_id'].strip()
        duplicate=id in seen or bool(db.execute('SELECT 1 FROM imports WHERE source=? AND external_id=?',('roastworld',id)).fetchone());seen.add(id)
        try:
            if not id: raise ValueError('External ID is required')
            time=dt(r['roasted_at']);g=positive(r['green_g']);o=positive(r['output_g'])
            if o>=g or time>dt(now(db)): raise ValueError('Check actual weights and roast date')
        except (ValueError,KeyError) as e: errors.append(str(e))
        if not db.execute('SELECT 1 FROM bean_mappings WHERE external_id=?',(r['bean_id'],)).fetchone(): errors.append('Bean mapping required')
        records.append({'row':n,'external_id':id,'duplicate':duplicate,'errors':errors,'source':{'uid':id,'beanId':r['bean_id'],'dateTime':int(time.timestamp()*1000) if not errors else None,'weightGreen':r['green_g'],'weightRoasted':r['output_g']}})
    if not records: raise ValueError('No CSV records found.')
    return records
