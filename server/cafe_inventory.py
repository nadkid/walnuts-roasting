"""Count-only access and closing counts for café bulk stock."""
import hashlib
import hmac
import json
import secrets

from .auth import token_hash
from .db import rows
from .domain import audit, begin_move, delta, now, weight

COOKIE_AGE = 90 * 24 * 60 * 60
ACTOR = 'Café closing count'

TRANSFER = {
    'en': 'This coffee needs to be transferred from the roastery to the café. Please contact your manager.',
    'ja': 'このコーヒーは焙煎所からカフェへの在庫移動が必要です。店長に連絡してください。',
}
ABOVE_STOCK = {
    'en': 'Your count is higher than the café’s recorded stock. Recheck the weight and contact your manager if it is correct.',
    'ja': '入力した重量がカフェの記録上の在庫を上回っています。もう一度量り、合っていれば店長に連絡してください。',
}
CHANGED = {
    'en': 'The café stock changed while this form was open. Refresh the stock and reweigh this coffee before submitting.',
    'ja': '入力中にカフェの在庫が更新されました。在庫を更新し、このコーヒーを量り直してから送信してください。',
}
RESERVED = {
    'en': 'This count is below the stock already reserved. Please ask your manager to review it.',
    'ja': '入力した重量が取り置き分を下回っています。店長に確認してください。',
}
INVALID_WEIGHT = {
    'en': 'Enter the weight in grams, including 0 for an empty container.',
    'ja': '重量をグラムで入力してください。在庫がなければ「0」と入力してください。',
}


def access(db):
    return db.execute('SELECT key_hash FROM cafe_inventory_access WHERE id=1').fetchone()


def rotate_key(db, actor):
    key = secrets.token_urlsafe(24)
    db.execute('INSERT INTO cafe_inventory_access VALUES (1,?,?) ON CONFLICT(id) DO UPDATE SET key_hash=excluded.key_hash,created_at=excluded.created_at',
               (token_hash(key), now(db)))
    audit(db, actor, 'cafe_inventory_key_rotated', {})
    return {'key': key}


def valid_key(db, key):
    row = access(db)
    return bool(row and isinstance(key, str) and key.isascii() and len(key) == 32
                and hmac.compare_digest(token_hash(key), row['key_hash']))


def csrf(key):
    return hmac.new(key.encode('ascii'), b'cafe-inventory-count', hashlib.sha256).hexdigest()


def cafe_stocks(db, coffee_id=None):
    return rows(db, """SELECT s.id,b.coffee_id,s.quantity_mg,s.version,
        COALESCE((SELECT SUM(r.quantity_mg) FROM reservations r WHERE r.stock_id=s.id),0) reserved_mg
        FROM stocks s JOIN batches b ON s.batch_id=b.id
        WHERE s.location_id='cafe' AND s.package_id='bulk' AND (? IS NULL OR b.coffee_id=?)
        ORDER BY b.roasted_at IS NULL,b.roasted_at,b.code,s.id""", (coffee_id, coffee_id))


def revision(stocks):
    return hashlib.sha256(json.dumps(stocks, sort_keys=True).encode()).hexdigest()


def inventory(db):
    cafes = {}
    for stock in cafe_stocks(db):
        cafes.setdefault(stock['coffee_id'], []).append(stock)
    coffees = rows(db, """SELECT c.id,c.name,c.profile FROM coffees c WHERE EXISTS (
        SELECT 1 FROM stocks s JOIN batches b ON b.id=s.batch_id WHERE b.coffee_id=c.id
        AND s.quantity_mg>0 AND (s.location_id='roastery' OR (s.location_id='cafe' AND s.package_id='bulk'))
    ) ORDER BY c.name COLLATE NOCASE,c.profile COLLATE NOCASE,c.id""")
    for coffee in coffees:
        stocks = cafes.get(coffee['id'], [])
        coffee['cafe_mg'] = sum(s['quantity_mg'] for s in stocks)
        coffee['revision'] = revision(stocks)
    return coffees


def confirm_count(db, data, request_id):
    counts = data.get('counts')
    if not isinstance(counts, list) or not 1 <= len(counts) <= 200:
        raise ValueError('Select at least one coffee to count.')
    ids = [item.get('coffee_id') if isinstance(item, dict) else None for item in counts]
    if any(not isinstance(id, str) for id in ids) or len(set(ids)) != len(ids):
        raise ValueError('Select each coffee only once.')
    # Check a replay before comparing stock versions changed by the first submission.
    move, repeat = begin_move(db, 'cafe_inventory', ACTOR, data, 'cafe-inventory:'+request_id if request_id else '')
    if repeat:
        return {'counted': len(counts), 'duplicate': True}
    errors, changes = {}, []
    eligible = {c['id'] for c in inventory(db)}
    for item in counts:
        coffee_id = item['coffee_id']
        stocks = cafe_stocks(db, coffee_id)
        total = sum(s['quantity_mg'] for s in stocks)
        try:
            measured = weight(item.get('grams'))
            if measured < 0:
                raise ValueError()
        except ValueError:
            errors[coffee_id] = INVALID_WEIGHT
            continue
        if item.get('revision') != revision(stocks):
            errors[coffee_id] = CHANGED
        elif coffee_id not in eligible or not stocks or (not total and measured):
            errors[coffee_id] = TRANSFER
        elif measured > total:
            errors[coffee_id] = ABOVE_STOCK
        elif measured < sum(s['reserved_mg'] for s in stocks):
            errors[coffee_id] = RESERVED
        else:
            changes.append((coffee_id, stocks, total, measured))
    if errors:
        # The HTTP transaction rolls back the movement as well as any entries.
        raise CountRejected(errors)
    for coffee_id, stocks, total, measured in changes:
        left = total - measured
        for s in stocks:
            take = min(left, s['quantity_mg']-s['reserved_mg'])
            if take:
                delta(db, move, s['id'], -take)
                left -= take
            if not left:
                break
    audit(db, ACTOR, 'cafe_inventory_counted', {'movement_id': move, 'counts': [
        {'coffee_id': coffee_id, 'before_mg': total, 'counted_mg': measured}
        for coffee_id, _, total, measured in changes]})
    return {'counted': len(changes)}


class CountRejected(ValueError):
    def __init__(self, errors):
        super().__init__('Review the coffees marked below. No counts were saved.')
        self.errors = errors
