"""Preview a single stock pick list spanning one or more order lines."""
from .db import one, rows, uid
from .domain import at_roastery, audit, begin_move, dt, eligibility, order_dispatch_at, order_eligible, positive, stock
from .order_rules import order_line


def allocation_line(db, line_id):
    line = order_line(db, line_id)
    order = one(db, 'SELECT closed_at FROM orders WHERE id=?', (line['order_id'],))
    if line['kind'] != 'coffee' or not line['required_mg'] or order['closed_at'] or not order_eligible(db, line['order_id']):
        raise ValueError('Choose an open order line with an eligible coffee mapping.')
    if not line['due_at']:
        raise ValueError('Set the order deadline before allocating stock.')
    reservations = rows(db, '''SELECT reservations.quantity_mg,stocks.location_id FROM reservations
        JOIN stocks ON stocks.id=reservations.stock_id WHERE line_id=?''', (line_id,))
    if any(not at_roastery(r) for r in reservations):
        raise ValueError('Review allocations outside the roastery first.')
    return {**line, 'missing_mg': line['required_mg'] - sum(r['quantity_mg'] for r in reservations)}


def preview(db, data):
    targets = data['targets']
    if not isinstance(targets, list) or not 1 <= len(targets) <= 200:
        raise ValueError('Select between 1 and 200 order lines.')
    if len({t['line_id'] for t in targets}) != len(targets):
        raise ValueError('Select each order line only once.')
    selected = []
    for target in targets:
        line = allocation_line(db, target['line_id'])
        amount = positive(target['grams']) if 'grams' in target else line['missing_mg']
        if amount < 0 or amount > line['missing_mg'] or amount % line['weight_mg']:
            raise ValueError('Use the unallocated weight or a smaller whole number of bags.')
        chosen = target.get('stock_ids')
        if chosen is not None and (not isinstance(chosen, list) or any(not isinstance(id, str) for id in chosen)):
            raise ValueError('Choose the roast batches to allocate.')
        selected.append((line, amount, None if chosen is None else set(chosen)))
    if len({line['order_id'] for line, _, _ in selected}) > 1 and any(line['source'] != 'cafe' for line, _, _ in selected):
        raise ValueError('Choose café requests to allocate across several orders.')

    stocks = [stock(db, row['id']) for row in rows(db, "SELECT id FROM stocks WHERE location_id='roastery' AND quantity_mg>0")]
    stocks.sort(key=lambda s: (s['package_id'] == 'bulk', s['roasted_at'] or '9999', s['code'], s['id']))
    free = {s['id']: s['quantity_mg'] - s['reserved_mg'] for s in stocks}
    picks, lines = [], []
    for line, amount, chosen in sorted(selected, key=lambda item: (dt(item[0]['due_at']), item[0]['number'], item[0]['id'])):
        left = amount
        at = order_dispatch_at(db, line['due_at'])
        for s in stocks:
            if not left:
                break
            if chosen is not None and s['id'] not in chosen:
                continue
            if s['coffee_id'] != line['coffee_id'] or s['package_id'] not in ('bulk', line['package_id']):
                continue
            if not eligibility(s, line['use'], at)[0]:
                continue
            take = min(left, free[s['id']])
            take -= take % line['weight_mg']
            if take:
                left -= take
                free[s['id']] -= take
                picks.append({'line_id': line['id'], 'stock_id': s['id'], 'code': s['code'],
                              'quantity_mg': take, 'remaining_mg': free[s['id']]})
        lines.append({'id': line['id'], 'number': line['number'], 'title': line['title'],
                      'requested_mg': amount, 'short_mg': left})
    return {'picks': picks, 'lines': lines}


def confirm(db, data, actor, request_id):
    move, repeat = begin_move(db, 'reserve', actor, data, request_id)
    if repeat:
        return {'movement_id': move, 'duplicate': True}
    plan = preview(db, data)
    if plan != data['expected']:
        raise ValueError('Stock or order quantities changed. Refresh the preview to review the new picks.')
    if not plan['picks']:
        raise ValueError('No eligible stock is available for these requests.')
    at = one(db, 'SELECT at FROM movements WHERE id=?', (move,))['at']
    lines = {line['id']: order_line(db, line['id']) for line in plan['lines']}
    for pick in plan['picks']:
        line = lines[pick['line_id']]
        db.execute('INSERT INTO reservations VALUES (?,?,?,?,?,?,?,?)',
                   (uid(), pick['stock_id'], line['id'], None, pick['quantity_mg'], line['use'], line['due_at'], at))
    audit(db, actor, 'reserve', {'movement_id': move, 'picks': plan['picks']})
    return {'movement_id': move}
