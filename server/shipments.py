"""Shopify fulfillment status and audited corrections."""
import hashlib,json
from collections import Counter
from .db import uid,one,rows
from .domain import now,dt,audit,issue,stamp


def active(db):
    return rows(db,"""SELECT r.*,f.order_id,f.at shipment_at,f.payload
        FROM fulfillment_reconciliations r JOIN active_fulfillment_events f ON f.id=r.fulfillment_id
        WHERE r.action='pre_dashboard' AND f.recorded=1
        AND r.rowid=(SELECT MAX(last.rowid) FROM fulfillment_reconciliations last WHERE last.fulfillment_id=r.fulfillment_id)
        ORDER BY r.at,r.rowid""")


def reconcile(db,d,actor,request_id):
    if not request_id or len(request_id)>200:raise ValueError('A request identifier is required.')
    action=d.get('action','pre_dashboard');reason=str(d.get('reason') or '').strip()
    if action not in ('pre_dashboard','reopen'):raise ValueError('Choose a valid shipment reconciliation action.')
    if not reason or len(reason)>2000:raise ValueError('Add a reconciliation note of 1–2,000 characters.')
    data={'fulfillment_id':d['fulfillment_id'],'action':action,'reason':reason}
    digest=hashlib.sha256(json.dumps(data,sort_keys=True).encode()).hexdigest()
    old=db.execute('SELECT * FROM fulfillment_reconciliations WHERE request_id=?',(request_id,)).fetchone()
    if old:
        if old['payload_hash']!=digest:raise ValueError('Request identifier was reused with different data.')
        return {'reconciliation_id':old['id'],'duplicate':True}
    f=one(db,'SELECT f.*,o.source FROM active_fulfillment_events f JOIN orders o ON o.id=f.order_id WHERE f.id=?',(data['fulfillment_id'],))
    if f['source']!='shopify':raise ValueError('Only imported Shopify shipments can use this reconciliation.')
    if dt(f['at'])>dt(now(db)):raise ValueError('A future shipment cannot be reconciled as historical stock.')
    if db.execute('SELECT 1 FROM fulfillment_picks WHERE fulfillment_id=?',(f['id'],)).fetchone():raise ValueError('This shipment already has a physical stock pick.')
    last=db.execute('SELECT * FROM fulfillment_reconciliations WHERE fulfillment_id=? ORDER BY rowid DESC LIMIT 1',(f['id'],)).fetchone()
    if action=='pre_dashboard':
        if f['recorded']:raise ValueError('This shipment has already been reconciled.')
    elif not f['recorded'] or not last or last['action']!='pre_dashboard':
        raise ValueError('Only a shipment marked as pre-dashboard stock can be reopened.')
    id=uid();at=now(db)
    db.execute('INSERT INTO fulfillment_reconciliations VALUES (?,?,?,?,?,?,?,?)',(id,f['id'],action,at,actor,reason,request_id,digest))
    db.execute('UPDATE fulfillment_events SET recorded=? WHERE id=?',(int(action=='pre_dashboard'),f['id']))
    if action=='pre_dashboard':
        db.execute("UPDATE issues SET resolved=1 WHERE source='shopify' AND external_id=? AND kind='external_fulfillment'",(f['id'],))
    else:
        issue(db,'shopify',f['id'],'external_fulfillment','Historical reconciliation reopened. Record the actual stock pick or review the shipment.')
    audit(db,actor,'fulfillment_'+action,{'reconciliation_id':id,'order_id':f['order_id'],**data})
    return {'reconciliation_id':id}


def import_events(db, order, actor):
    for event in order.get('fulfillments', []):
        source_status = str(event.get('status', '')).upper()
        event_id = event['id']
        if source_status == 'CANCELLED':
            db.execute('INSERT OR IGNORE INTO fulfillment_events VALUES (?,?,?,?,0)',
                       (event_id, order['id'], stamp(event['createdAt']), json.dumps(event)))
            changed = db.execute("""UPDATE fulfillment_events SET payload=json_set(payload,'$.status',?)
                WHERE id=? AND order_id=? AND UPPER(COALESCE(json_extract(payload,'$.status'),'SUCCESS'))='SUCCESS'""",
                (source_status, event_id, order['id'])).rowcount
            if changed:
                db.execute("""UPDATE issues SET resolved=1
                    WHERE source='shopify' AND external_id=? AND kind='external_fulfillment'""", (event_id,))
                audit(db, actor, 'fulfillment_source_inactive', {'fulfillment_id': event_id, 'status': source_status})
            continue
        if source_status != 'SUCCESS':
            continue
        db.execute('INSERT OR IGNORE INTO fulfillment_events VALUES (?,?,?,?,0)',
                   (event_id, order['id'], stamp(event['createdAt']), json.dumps(event)))
        # An old success snapshot must not revive a cancelled or replaced task.
        if db.execute('SELECT 1 FROM active_fulfillment_events WHERE id=? AND order_id=? AND recorded=0',
                      (event_id, order['id'])).fetchone():
            issue(db, 'shopify', event_id, 'external_fulfillment',
                  'Shopify confirms fulfillment. Record the actual batch pick; inventory has not been guessed or deducted.')


def event_quantities(event):
    quantities = Counter()
    for item in json.loads(event['payload'])['lines']:
        quantity = int(item['quantity'])
        if quantity < 0:
            raise ValueError('Invalid shipment quantity.')
        if quantity:
            quantities[item['line_id']] += quantity
    return quantities


def conflicting_events(db, order_id):
    """Detect overlap in excess of the original ordered units, including posted picks."""
    events = rows(db, 'SELECT * FROM active_fulfillment_events WHERE order_id=? ORDER BY at,id', (order_id,))
    if len(events) < 2:
        return {}
    quantities = {event['id']: event_quantities(event) for event in events}
    total = sum(quantities.values(), Counter())
    shared = Counter(line_id for counts in quantities.values() for line_id in counts)
    limits = {r['id']: r['quantity'] for r in rows(db, 'SELECT id,quantity FROM lines WHERE order_id=?', (order_id,))}
    # Use original quantities when available so subsequent refunds don't create false overlaps.
    financial = db.execute('SELECT payload FROM order_financials WHERE order_id=?', (order_id,)).fetchone()
    if financial:
        limits.update({line['id']: line['original_units'] for line in json.loads(financial['payload'])['lines']})
    excess = {line_id for line_id, units in total.items() if shared[line_id] > 1 and units > limits.get(line_id, 0)}
    return {event['id']: [
        {key: other[key] for key in ('id', 'at', 'recorded')}
        for other in events if other['id'] != event['id'] and quantities[other['id']] == quantities[event['id']]
    ] for event in events if excess.intersection(quantities[event['id']])}


def pending(db):
    events = rows(db, 'SELECT * FROM active_fulfillment_events WHERE recorded=0')
    conflicts = {order_id: conflicting_events(db, order_id) for order_id in {event['order_id'] for event in events}}
    for event in events:
        candidates = conflicts[event['order_id']].get(event['id'])
        if candidates is not None:
            event['replacement_options'] = candidates
    return events


def replace_duplicate(db, data, actor, request_id):
    if not request_id or len(request_id) > 200:
        raise ValueError('A request identifier is required.')
    duplicate_id = data['fulfillment_id']
    kept_id = data['kept_id']
    old = db.execute('SELECT * FROM fulfillment_replacements WHERE request_id=?', (request_id,)).fetchone()
    if old:
        if (old['fulfillment_id'], old['kept_id']) != (duplicate_id, kept_id):
            raise ValueError('Request identifier was reused with different data.')
        return {'duplicate': True}
    event = one(db, 'SELECT * FROM active_fulfillment_events WHERE id=?', (duplicate_id,))
    order = one(db, 'SELECT source FROM orders WHERE id=?', (event['order_id'],))
    if order['source'] != 'shopify' or event['recorded']:
        raise ValueError('Keep any fulfillment with a posted stock pick. Only a pending Shopify fulfillment can be marked duplicate.')
    if kept_id not in {r['id'] for r in conflicting_events(db, event['order_id']).get(duplicate_id, [])}:
        raise ValueError('Select a matching fulfillment from this order.')
    if db.execute('SELECT 1 FROM fulfillment_replacements WHERE kept_id=?', (duplicate_id,)).fetchone():
        raise ValueError('This fulfillment is already the kept record for a duplicate.')
    db.execute('INSERT INTO fulfillment_replacements VALUES (?,?,?)', (duplicate_id, kept_id, request_id))
    db.execute("""UPDATE issues SET resolved=1
        WHERE source='shopify' AND external_id=? AND kind='external_fulfillment'""", (duplicate_id,))
    audit(db, actor, 'fulfillment_duplicate', {'order_id': event['order_id'], 'fulfillment_id': duplicate_id, 'kept_id': kept_id})
    return {'kept_id': kept_id}



def mismapped_picks(db):
    return rows(db, """SELECT DISTINCT f.order_id,f.id fulfillment_id,f.at,l.id line_id,l.title
        FROM current_fulfillment_picks p JOIN active_fulfillment_events f ON f.id=p.fulfillment_id
        JOIN orders o ON o.id=f.order_id JOIN lines l ON l.id=p.line_id
        JOIN variants v ON v.id=l.variant_id JOIN stocks s ON s.id=p.stock_id
        JOIN batches b ON b.id=s.batch_id
        WHERE o.source='shopify' AND f.recorded=1 AND v.kind='coffee'
        AND (b.coffee_id IS NOT v.coffee_id
          OR (s.package_id!='bulk' AND s.package_id IS NOT v.package_id)
          OR (s.package_id='bulk' AND s.location_id NOT IN ('roastery','packing')))
        ORDER BY f.at,l.title,l.id""")
