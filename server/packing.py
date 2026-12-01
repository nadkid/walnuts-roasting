"""Pack batches into whole bags and record the sources of any mixed bag."""
from collections import defaultdict
import json

from .allocations import allocation_line
from .db import one, rows, uid
from .domain import JST, audit, begin_move, delta, dt, eligibility, now, order_dispatch_at, rest_window, stamp, stock, stock_id, weight

USES = ('brew', 'dispatch', 'retail')


def mixed_policy(sources, at):
    ready = {}
    freshness = []
    for use in USES:
        windows = [rest_window(s, use) for s in sources]
        if all(start for start, _ in windows):
            ready[use] = max(start for start, _ in windows)
            freshness.extend(end for _, end in windows)
    if not freshness:
        return None
    fresh = min(freshness)
    if not any(max(start, at) <= fresh for start in ready.values()):
        return None
    return {'ready_at': ready, 'fresh_at': fresh}


def reservations_for_packing(db, line_id):
    return rows(db, """SELECT r.* FROM reservations r JOIN stocks s ON s.id=r.stock_id
        WHERE r.line_id=? AND s.package_id='bulk' AND s.location_id='roastery'
        ORDER BY r.created_at,r.rowid""", (line_id,))


def preview(db, data):
    units = int(data['units'])
    if units <= 0 or str(units) != str(data['units']):
        raise ValueError('Enter a whole number of bags.')
    clock = stamp(now(db))
    line = allocation_line(db, data['line_id']) if data.get('line_id') else None
    picked_ids = data.get('stock_ids')
    if picked_ids is not None and (not isinstance(picked_ids, list) or any(not isinstance(id, str) for id in picked_ids)):
        raise ValueError('Choose the batches you want to pack.')
    if line:
        package = one(db, 'SELECT * FROM packages WHERE id=?', (line['package_id'],))
        coffee_id = line['coffee_id']
        destination = 'roastery'
        at = order_dispatch_at(db, line['due_at'])
        reserved = defaultdict(int)
        for r in reservations_for_packing(db, line['id']):
            reserved[r['stock_id']] += r['quantity_mg']
        candidates = [stock(db, id) for id in reserved]
        available = {s['id']: reserved[s['id']] if eligibility(s, line['use'], at)[0] else 0 for s in candidates}
    else:
        selected = stock(db, data['stock_id'])
        if selected['package_id'] != 'bulk':
            raise ValueError('Choose a bulk batch to pack.')
        coffee_id = selected['coffee_id']
        destination = data.get('location_id') or selected['location_id']
        one(db, 'SELECT id FROM locations WHERE id=?', (destination,))
        package = one(db, 'SELECT * FROM packages WHERE id=?', (data['package_id'],))
        candidates = [selected]
        if picked_ids is not None or data.get('combine'):
            allowed = picked_ids if picked_ids is not None else data.get('include_stock_ids')
            if allowed is not None and not isinstance(allowed, list):
                raise ValueError('Choose which additional batches to use.')
            candidates += [stock(db, r['id']) for r in rows(db, """SELECT s.id FROM stocks s JOIN batches b ON b.id=s.batch_id
                WHERE b.coffee_id=? AND s.location_id=? AND s.package_id='bulk' AND s.quantity_mg>0 AND s.id<>?""",
                (coffee_id, selected['location_id'], selected['id'])) if allowed is None or r['id'] in allowed]
        available = {s['id']: s['quantity_mg'] - s['reserved_mg'] for s in candidates}
    if picked_ids is not None:
        requested = set(picked_ids)
        candidates = [s for s in candidates if s['id'] in requested]
        if len(candidates) != len(requested):
            raise ValueError('A selected batch is no longer available here. Reopen the packing window.')
    candidates.sort(key=lambda s: (not line and s['id'] != selected['id'], s['roasted_at'] or '9999', s['code'], s['id']))
    size = package['weight_mg']
    loss = weight(data.get('loss_g') or 0)
    overfill = weight(data.get('overfill_g') or 0)
    if min(loss, overfill) < 0:
        raise ValueError('Packing loss and overfill cannot be negative.')
    combine = (len(candidates) > 1 if picked_ids is not None else bool(data.get('combine'))) or bool(line)
    if (loss or overfill) and (combine or len(candidates) != 1):
        raise ValueError('Record packing loss and overfill with single-batch packing.')
    if (loss or overfill) and not str(data.get('reason') or '').strip():
        raise ValueError('Add a note for packing loss or overfill.')
    if loss or overfill:
        source_id = candidates[0]['id']
        available[source_id] = max(0, available[source_id] - loss - overfill)

    blend = db.execute('SELECT 1 FROM blend_profiles WHERE coffee_id=?', (coffee_id,)).fetchone()
    recipe_ids = {r['batch_id']: r['recipe_id'] for r in rows(db, """SELECT bb.batch_id,bb.recipe_id
        FROM batch_blends bb JOIN batches b ON b.id=bb.batch_id WHERE b.coffee_id=?""", (coffee_id,))} if blend else {}
    mixed_ids = {r['lot_id'] for r in rows(db, 'SELECT DISTINCT lot_id FROM packed_lot_sources')}
    if not line and (combine or picked_ids is not None):
        # A held or expired batch stays available through the legacy single-batch
        # stock action, but is never suggested in a multi-batch run.
        for s in candidates:
            if not any(eligibility(s, use, clock)[2] in ('Ready', 'Resting') for use in USES):
                available[s['id']] = 0
    selected_mg = sum(available[s['id']] for s in candidates)
    groups = []
    left = units

    def take(parts, count, policy=None):
        nonlocal left
        left -= count
        for source, quantity in parts:
            available[source['id']] -= quantity
        groups.append({'units': count, 'policy': policy, 'parts': [
            {'stock_id': source['id'], 'code': source['code'], 'quantity_mg': quantity}
            for source, quantity in parts]})

    for i, first in enumerate(candidates):
        if not left:
            break
        first_id = first['id']
        count = min(left, available[first_id] // size)
        if count:
            take([(first, count * size)], count)
        remainder = available[first_id]
        if not left or not remainder or not combine or first['batch_id'] in mixed_ids:
            continue
        recipe = recipe_ids.get(first['batch_id'])
        if blend and not recipe:
            continue
        parts = [(first, remainder)]
        needed = size - remainder
        for other in candidates[i+1:]:
            amount = min(needed, available[other['id']])
            if not amount or other['batch_id'] in mixed_ids or (blend and recipe_ids.get(other['batch_id']) != recipe):
                continue
            policy = mixed_policy([s for s, _ in parts] + [other], clock)
            if not policy:
                continue
            parts.append((other, amount))
            needed -= amount
            if not needed:
                take(parts, 1, policy)
                break
    return {'groups': groups, 'short_units': left, 'selected_mg': selected_mg, 'package_id': package['id'],
            'location_id': destination, 'loss_mg': loss, 'overfill_mg': overfill}


def confirm(db, data, actor, request_id):
    line_id = data.get('line_id')
    move, repeat = begin_move(db, 'pack_allocations' if line_id else 'pack', actor, data, request_id)
    if repeat:
        lots = rows(db, """SELECT DISTINCT b.code FROM entries e JOIN stocks s ON s.id=e.stock_id
            JOIN batches b ON b.id=s.batch_id WHERE e.movement_id=? AND e.delta_mg>0
            AND EXISTS(SELECT 1 FROM packed_lot_sources m WHERE m.lot_id=b.id) ORDER BY b.code""", (move,))
        return {'movement_id': move, 'duplicate': True, 'mixed_lots': [lot['code'] for lot in lots]}
    plan = preview(db, data)
    if plan != data['expected']:
        raise ValueError('Stock or rest policies changed. Refresh the preview to review the new picks.')
    if plan['short_units']:
        raise ValueError('Reduce the number of bags to fit the available coffee.')
    reserved = defaultdict(list)
    if line_id:
        line = allocation_line(db, line_id)
        for r in reservations_for_packing(db, line_id):
            reserved[r['stock_id']].append(r)
    lot_codes = []
    for group in plan['groups']:
        sources = [(stock(db, p['stock_id']), p['quantity_mg']) for p in group['parts']]
        batch = sources[0][0]['batch_id']
        for s, quantity in sources:
            if line_id:
                remaining = quantity
                for r in reserved[s['id']]:
                    take = min(remaining, r['quantity_mg'])
                    if not take:
                        continue
                    remaining -= take
                    r['quantity_mg'] -= take
                    if r['quantity_mg']:
                        db.execute('UPDATE reservations SET quantity_mg=? WHERE id=?', (r['quantity_mg'], r['id']))
                    else:
                        db.execute('DELETE FROM reservations WHERE id=?', (r['id'],))
                if remaining:
                    raise ValueError('The allocation changed. Refresh the packing preview.')
            delta(db, move, s['id'], -(quantity + plan['loss_mg'] + plan['overfill_mg']))
        if group['policy']:
            batch = uid()
            code = 'PACK-' + dt(now(db)).astimezone(JST).strftime('%y%m%d') + '-' + batch[:8].upper()
            db.execute('INSERT INTO batches(id,code,coffee_id,roasted_at,policy,history_only) VALUES (?,?,?,?,?,1)',
                       (batch, code, sources[0][0]['coffee_id'], min(s['roasted_at'] for s, _ in sources),
                        json.dumps(group['policy'])))
            for s, quantity in sources:
                db.execute('INSERT INTO packed_lot_sources VALUES (?,?,?)', (batch, s['batch_id'], quantity))
        if group['policy'] or db.execute('SELECT 1 FROM packed_lot_sources WHERE lot_id=?',(batch,)).fetchone():
            lot_codes.append(one(db,'SELECT code FROM batches WHERE id=?',(batch,))['code'])
        dest = stock_id(db, batch, plan['location_id'], plan['package_id'])
        quantity = sum(q for _, q in sources)
        delta(db, move, dest, quantity, plan['overfill_mg'])
        if line_id:
            db.execute('INSERT INTO reservations VALUES (?,?,?,?,?,?,?,?)',
                       (uid(), dest, line_id, None, quantity, line['use'], line['due_at'], now(db)))
    audit(db, actor, 'pack_allocations' if line_id else 'pack', {'movement_id': move, 'line_id': line_id, 'plan': plan, 'mixed_lots': lot_codes})
    return {'movement_id': move, 'mixed_lots': sorted(set(lot_codes))}
