"""Historical shipments clear reminders without inventing or deducting stock."""
import json,sqlite3,unittest
from types import SimpleNamespace
import test_core
from server import profit, shipments
from server.app import state
from server.db import one,rows
from server.domain import stock_id
from server.imports import (correct_fulfillment_pick, fulfillment_pick, order_import,
                            shipment_correction_options, shipment_pick_options)


class HistoricalShipments(unittest.TestCase):
    def setUp(self):
        self.c=test_core.Core();self.c.setUp();self.db=self.c.db
        self.fulfillment={'id':'old-shipment','createdAt':'2026-11-03T03:00:00Z','status':'SUCCESS','lines':[{'line_id':'l','quantity':2}]}
        self.c.order(0,2,fulfillments=[self.fulfillment])
    def tearDown(self):self.c.tearDown()
    def op(self,action='pre_dashboard',id='old-shipment',key=None,reason='Shipped using untracked stock before launch'):
        return self.c.runop(shipments.reconcile,{'fulfillment_id':id,'action':action,'reason':reason},'Tester',key or action+id)
    def snapshot(self):return state(self.db,{'id':'test','name':'Test','role':'admin'},SimpleNamespace(configured=lambda:{}))
    def inventory(self):
        return {t:rows(self.db,'SELECT * FROM '+t) for t in ('stocks','batches','entries','movements','reservations','green_events','fulfillment_picks')}
    def test_acknowledgement_with_no_batches_clears_only_its_reminder_and_survives_sync(self):
        self.assertEqual(len(self.snapshot()['fulfillments']),1);before=self.inventory()
        result=self.op();self.assertEqual(self.inventory(),before)
        s=self.snapshot();self.assertEqual(s['fulfillments'],[])
        self.assertEqual(rows(self.db,"SELECT * FROM issues WHERE source='shopify' AND kind='external_fulfillment' AND resolved=0"),[])
        record=s['orders'][0]['shipment_reconciliations'][0]
        self.assertEqual(record['fulfillment_id'],'old-shipment');self.assertEqual(record['actor'],'Tester')
        self.assertNotIn('payload_hash',record);self.assertNotIn('request_id',record)
        self.assertEqual(one(self.db,"SELECT * FROM audit WHERE action='fulfillment_pre_dashboard'")['actor'],'Tester')
        self.c.order(0,2,fulfillments=[self.fulfillment])
        self.assertEqual(self.snapshot()['fulfillments'],[]);self.assertEqual(self.inventory(),before)
        self.assertEqual(shipments.active(self.db)[0]['id'],result['reconciliation_id'])
    def test_partial_order_reservations_and_other_shipments_are_untouched(self):
        self.fulfillment['lines'][0]['quantity']=1
        self.c.order(1,2,fulfillments=[self.fulfillment])
        b=self.c.batch();s=stock_id(self.db,b,'roastery');self.c.reserve(s,100)
        self.db.execute('INSERT INTO fulfillment_events VALUES (?,?,?,?,0)',('second-shipment','o','2026-11-10T03:00:00Z',json.dumps({'lines':[{'line_id':'l','quantity':1}]})))
        before=self.inventory();line=one(self.db,'SELECT * FROM lines');self.op()
        self.assertEqual(self.inventory(),before);self.assertEqual(one(self.db,'SELECT * FROM lines'),line)
        self.assertEqual([f['id'] for f in self.snapshot()['fulfillments']],['second-shipment'])
    def test_request_replay_is_idempotent_and_request_reuse_is_rejected(self):
        first=self.op();audit=len(rows(self.db,'SELECT * FROM audit'))
        repeat=self.op();self.assertTrue(repeat['duplicate']);self.assertEqual(repeat['reconciliation_id'],first['reconciliation_id'])
        self.assertEqual(len(rows(self.db,'SELECT * FROM audit')),audit)
        with self.assertRaisesRegex(ValueError,'different data'):self.op(reason='Different reason')
        with self.assertRaisesRegex(ValueError,'already been reconciled'):self.op(key='second-request')
    def test_real_picks_cannot_be_reclassified_or_reopened(self):
        batch=self.c.batch(roasted='2026-10-31T03:00:00Z');bulk=stock_id(self.db,batch,'roastery');self.c.move(bulk,'pack',package_id='p',units='2')
        self.c.runop(fulfillment_pick,{'fulfillment_id':'old-shipment','picks':[{'line_id':'l','stock_id':stock_id(self.db,batch,'roastery','p'),'grams':200}]},'Tester','real-pick')
        before=self.inventory()
        for action in ('pre_dashboard','reopen'):
            with self.assertRaisesRegex(ValueError,'physical stock pick'):self.op(action=action)
        self.assertEqual(self.inventory(),before);self.assertEqual(rows(self.db,'SELECT * FROM fulfillment_reconciliations'),[])
    def pick(self, amounts, key='actual'):
        return self.c.runop(fulfillment_pick, {'fulfillment_id': self.fulfillment['id'], 'picks': [
            {'line_id': 'l', 'stock_id': scope, 'grams': grams} for scope, grams in amounts
        ]}, 'Roaster', key)

    def test_shipped_without_allocations_combines_bags_and_two_bulk_batches_once(self):
        self.db.execute('UPDATE coffees SET fresh_days=8')
        batch = self.c.batch(roasted='2026-10-31T03:00:00Z')
        other = self.c.batch(roasted='2026-10-30T03:00:00Z', location_id='packing')
        bulk = stock_id(self.db, batch, 'roastery')
        packing = stock_id(self.db, other, 'packing')
        self.c.move(bulk, 'pack', package_id='p', units=1)
        packed = stock_id(self.db, batch, 'roastery', 'p')
        self.db.execute('UPDATE fulfillment_events SET payload=?', (json.dumps({'lines': [
            {'line_id': 'l', 'quantity': 1}, {'line_id': 'l', 'quantity': 1}]}),))
        item, = shipment_pick_options(self.db, 'old-shipment')['items']
        self.assertEqual(item['target_mg'], 200000)
        self.assertEqual({r['stock']['id']: r['bags'] for r in item['stocks']}, {bulk: False, packing: False, packed: True})
        self.assertTrue(all(r['stock']['readiness']['dispatch']['eligible'] for r in item['stocks']))
        amounts = [(packed, 100), (bulk, 38.125), (packing, 61.875)]
        before = self.c.total()
        self.pick(amounts)
        self.assertTrue(self.pick(amounts)['duplicate'])
        self.assertEqual(self.c.total(), before - 200000)
        self.assertEqual({r['stock_id']: r['quantity_mg'] for r in rows(self.db, 'SELECT * FROM fulfillment_picks')},
                         {packed: 100000, bulk: 38125, packing: 61875})
        self.assertEqual(self.snapshot()['fulfillments'], [])

    def test_shipment_picker_blocks_incompatible_sources_and_rolls_back(self):
        bulk = stock_id(self.db, self.c.batch(roasted='2026-10-31T03:00:00Z'), 'roastery')
        after = stock_id(self.db, self.c.batch(), 'roastery')
        self.c.move(bulk, 'transfer', grams=120, location_id='cafe')
        batch = one(self.db, 'SELECT batch_id FROM stocks WHERE id=?', (bulk,))['batch_id']
        cafe = stock_id(self.db, batch, 'cafe')
        self.db.execute("INSERT INTO packages VALUES ('other','150 g',150000)")
        self.c.move(bulk, 'pack', package_id='other', units=1)
        wrong_bag = stock_id(self.db, batch, 'roastery', 'other')
        self.db.execute("INSERT INTO coffees VALUES ('other','Other coffee','Filter',0,0,0,90,8500,1)")
        wrong_bean = stock_id(self.db, self.c.batch(coffee_id='other', roasted='2026-10-30T03:00:00Z'), 'roastery')
        item, = shipment_pick_options(self.db, 'old-shipment')['items']
        options = {r['stock']['id']: r['stock']['readiness']['dispatch'] for r in item['stocks']}
        self.assertEqual(set(options), {bulk, after})
        self.assertEqual(options[after]['label'], 'Roasted after shipment')
        for invalid in (after, cafe, wrong_bag, wrong_bean):
            with self.subTest(scope=invalid):
                before = self.inventory()
                with self.assertRaises(ValueError):
                    self.pick([(bulk, 100), (invalid, 100)])
                self.assertEqual(self.inventory(), before)
        with self.assertRaisesRegex(ValueError, 'exactly cover'):
            self.pick([(bulk, 150)])

    def test_partial_shipment_preserves_reservations_and_rechecks_current_balance(self):
        self.c.order(1, 3, fulfillments=[self.fulfillment])
        batch = self.c.batch(output=240, roasted='2026-10-31T03:00:00Z')
        bulk = stock_id(self.db, batch, 'roastery')
        self.assertEqual(shipment_pick_options(self.db, 'old-shipment')['items'][0]['stocks'][0]['available'], 240000)
        self.c.reserve(bulk, 100)
        suggestion = shipment_pick_options(self.db, 'old-shipment')['items'][0]['stocks'][0]
        self.assertEqual(suggestion['available'], 140000)
        self.assertEqual(suggestion['initial'], 100)
        before = self.inventory()
        with self.assertRaisesRegex(ValueError, 'Insufficient free stock'):
            self.pick([(bulk, 200)])
        self.assertEqual(self.inventory(), before)
        self.db.execute("UPDATE batches SET held=1 WHERE id=?", (batch,))
        with self.assertRaisesRegex(ValueError, 'Quality hold'):
            self.pick([(bulk, 200)])

    def test_suggestions_take_oldest_eligible_stock_and_split_across_batches(self):
        held = self.c.batch(roasted='2026-10-28T03:00:00Z')
        self.db.execute('UPDATE batches SET held=1 WHERE id=?', (held,))
        old = self.c.batch(output=65.125, roasted='2026-10-29T03:00:00Z')
        second = self.c.batch(roasted='2026-10-30T03:00:00Z')
        second_bulk = stock_id(self.db, second, 'roastery')
        self.c.move(second_bulk, 'pack', package_id='p', units=1)
        later = self.c.batch(roasted='2026-11-02T03:00:00Z')
        before = self.inventory()

        item, = shipment_pick_options(self.db, 'old-shipment')['items']
        suggestions = {row['stock']['id']: row['initial'] for row in item['stocks']}
        self.assertEqual(suggestions, {
            stock_id(self.db, held, 'roastery'): 0,
            stock_id(self.db, old, 'roastery'): 65.125,
            stock_id(self.db, second, 'roastery', 'p'): 1,
            second_bulk: 34.875,
            stock_id(self.db, later, 'roastery'): 0,
        })
        self.assertEqual(self.inventory(), before)
        self.pick([(scope, count * 100 if scope == stock_id(self.db, second, 'roastery', 'p') else count)
                   for scope, count in suggestions.items() if count])
        self.assertEqual(len(rows(self.db, 'SELECT * FROM fulfillment_picks')), 3)

    def test_suggestions_share_stock_across_lines_without_starving_another_bag_size(self):
        order = self.c.order(0, 1)
        self.db.execute("INSERT INTO packages VALUES ('large','150 g',150000)")
        self.db.execute("INSERT INTO variants VALUES ('v2','sku2','c','large','coffee','Whole bean')")
        order['lines'].extend([
            {'id': 'same-size', 'variant': {'id': 'v'}, 'title': '100 g variant', 'quantity': 1, 'unfulfilledQuantity': 0},
            {'id': 'larger', 'variant': {'id': 'v2'}, 'title': '150 g variant', 'quantity': 1, 'unfulfilledQuantity': 0},
        ])
        self.fulfillment['lines'] = [{'line_id': line['id'], 'quantity': 1} for line in order['lines']]
        order['fulfillments'] = [
            {**self.fulfillment, 'id': 'mixed-sizes'},
            {'id': 'old-shipment', 'createdAt': self.fulfillment['createdAt'], 'status': 'CANCELLED', 'lines': []},
        ]
        self.c.runop(order_import, order)
        bulk = stock_id(self.db, self.c.batch(output=250, roasted='2026-10-29T03:00:00Z'), 'roastery')
        batch = self.c.batch(output=100, roasted='2026-10-30T03:00:00Z')
        self.c.move(stock_id(self.db, batch, 'roastery'), 'pack', package_id='p', units=1)
        packed = stock_id(self.db, batch, 'roastery', 'p')

        items = shipment_pick_options(self.db, 'mixed-sizes')['items']
        picks = [(item['line_id'], row['stock']['id'], row['initial'] * item['unit_mg'] // 1000
                  if row['bags'] else row['initial'])
                 for item in items for row in item['stocks'] if row['initial']]
        self.assertEqual(picks, [('l', bulk, 100), ('same-size', packed, 100), ('larger', bulk, 150)])
        self.c.runop(fulfillment_pick, {'fulfillment_id': 'mixed-sizes', 'picks': [
            {'line_id': line, 'stock_id': scope, 'grams': grams} for line, scope, grams in picks
        ]}, 'Roaster', 'mixed-pick')
        self.assertEqual(self.c.total(), 0)

    def test_posted_pick_correction_changes_one_line_and_preserves_audit(self):
        self.db.execute("INSERT INTO variants VALUES ('kept','kept','c','p','coffee','Whole bean')")
        self.db.execute("INSERT INTO coffees VALUES ('actual','Correct coffee','Filter',5,0,2,90,8500,1)")
        order = self.c.order(0, 2)
        second_line = {'id': 'unchanged', 'variant': {'id': 'kept'}, 'title': 'Other coffee',
                       'quantity': 1, 'unfulfilledQuantity': 0}
        event = {**self.fulfillment, 'id': 'shipment-to-correct',
                 'lines': [*self.fulfillment['lines'], {'line_id': 'unchanged', 'quantity': 1}]}
        order.update(displayFulfillmentStatus='FULFILLED', lines=[*order['lines'], second_line],
                     fulfillments=[{**self.fulfillment, 'status': 'CANCELLED'}, event])
        self.c.runop(order_import, order)

        original_batch = self.c.batch(roasted='2026-10-30T03:00:00Z')
        wrong_bulk = stock_id(self.db, original_batch, 'roastery')
        self.c.move(wrong_bulk, 'pack', package_id='p', units=1, overfill_g=2, reason='Measured overfill')
        wrong_bag = stock_id(self.db, original_batch, 'roastery', 'p')
        self.c.runop(fulfillment_pick, {'fulfillment_id': event['id'], 'picks': [
            {'line_id': 'l', 'stock_id': wrong_bag, 'grams': 100},
            {'line_id': 'l', 'stock_id': wrong_bulk, 'grams': 100},
            {'line_id': 'unchanged', 'stock_id': wrong_bulk, 'grams': 100},
        ]}, 'Roaster', 'original-pick')
        before_remap = rows(self.db, 'SELECT * FROM fulfillment_picks ORDER BY id')
        self.db.execute("UPDATE variants SET coffee_id='actual' WHERE id='v'")
        self.assertEqual([p['line_id'] for p in self.snapshot()['orders'][0]['shipment_pick_corrections']], ['l'])

        actual_batch = self.c.batch(coffee_id='actual', roasted='2026-11-02T03:00:00Z')
        actual_stock = stock_id(self.db, actual_batch, 'roastery')
        options = shipment_correction_options(self.db, {'fulfillment_id': event['id'], 'line_id': 'l'})
        self.assertNotIn('initial', options['items'][0]['stocks'][0])
        data = {'fulfillment_id': event['id'], 'line_id': 'l', 'reason': 'Correct coffee mapping',
                'previous_pick_ids': [p['id'] for p in options['previous']],
                'picks': [{'line_id': 'l', 'stock_id': actual_stock, 'grams': 200}]}
        before = self.inventory()
        bad = {**data, 'picks': [{**data['picks'][0], 'grams': 150}]}
        with self.assertRaisesRegex(ValueError, 'exactly cover'):
            self.c.runop(correct_fulfillment_pick, bad, 'Manager', 'bad-correction')
        self.assertEqual(self.inventory(), before)
        self.assertEqual(rows(self.db, 'SELECT * FROM fulfillment_pick_corrections'), [])

        result = self.c.runop(correct_fulfillment_pick, data, 'Manager', 'corrected-pick')
        repeated = self.c.runop(correct_fulfillment_pick, data, 'Manager', 'corrected-pick')
        self.assertEqual(repeated, {**result, 'duplicate': True})
        self.assertEqual(rows(self.db, 'SELECT * FROM fulfillment_picks ORDER BY id')[:3], before_remap)
        self.assertEqual(rows(self.db, "SELECT id FROM current_fulfillment_picks WHERE line_id='unchanged'"),
                         [{'id': before_remap[-1]['id']}])
        self.assertEqual({r['id']: (r['quantity_mg'], r['overfill_mg']) for r in rows(self.db, 'SELECT * FROM stocks')},
                         {wrong_bag: (100000, 2000), wrong_bulk: (648000, 0), actual_stock: (650000, 0)})
        report = {r['id']: r['batches'] for r in profit.snapshot(self.db)['rows']}
        self.assertEqual(report['shopify:l'], [one(self.db, 'SELECT code FROM batches WHERE id=?', (actual_batch,))['code']])
        after = self.snapshot()
        self.assertEqual(after['orders'][0]['shipment_pick_corrections'], [])
        self.assertEqual(after['fulfillments'], [])

    def test_cancelled_pickup_disappears_and_cannot_be_picked(self):
        shipping = {**self.fulfillment, 'id': 'shipping', 'createdAt': '2026-11-04T03:00:00Z'}
        pickup = {**self.fulfillment, 'status': 'CANCELLED'}
        before = self.inventory()
        self.c.order(0, 2, fulfillments=[pickup, shipping])
        self.assertEqual([f['id'] for f in self.snapshot()['fulfillments']], ['shipping'])
        self.assertEqual(one(self.db, "SELECT resolved FROM issues WHERE external_id='old-shipment'")['resolved'], 1)
        with self.assertRaisesRegex(ValueError, 'cancelled or marked duplicate'):
            self.pick([])
        # A repeated success snapshot cannot revive the canceled fulfillment.
        self.c.order(0, 2, fulfillments=[self.fulfillment, shipping])
        self.assertEqual([f['id'] for f in self.snapshot()['fulfillments']], ['shipping'])
        self.assertEqual(self.inventory(), before)
        self.assertEqual(len(rows(self.db, 'SELECT * FROM orders')), 1)

    def test_matching_success_records_require_a_choice_and_deduct_once(self):
        shipping = {**self.fulfillment, 'id': 'shipping', 'createdAt': '2026-11-04T03:00:00Z'}
        self.c.order(0, 2, fulfillments=[self.fulfillment, shipping])
        before = self.inventory()
        pending = self.snapshot()['fulfillments']
        self.assertEqual({f['id']: [r['id'] for r in f['replacement_options']] for f in pending},
                         {'old-shipment': ['shipping'], 'shipping': ['old-shipment']})
        with self.assertRaisesRegex(ValueError, 'overlap'):
            shipment_pick_options(self.db, 'old-shipment')
        with self.assertRaisesRegex(ValueError, 'overlap'):
            self.pick([])
        correction = {'fulfillment_id': 'old-shipment', 'kept_id': 'shipping'}
        self.c.runop(shipments.replace_duplicate, correction, 'Manager', 'duplicate')
        self.assertTrue(self.c.runop(shipments.replace_duplicate, correction, 'Manager', 'duplicate')['duplicate'])
        self.c.order(0, 2, fulfillments=[self.fulfillment, shipping])
        self.assertEqual(self.inventory(), before)
        self.assertEqual([f['id'] for f in self.snapshot()['fulfillments']], ['shipping'])
        with self.assertRaisesRegex(ValueError, 'marked duplicate'):
            self.pick([])
        bulk = stock_id(self.db, self.c.batch(roasted='2026-10-30T03:00:00Z'), 'roastery')
        self.c.runop(fulfillment_pick, {'fulfillment_id': 'shipping', 'picks': [
            {'line_id': 'l', 'stock_id': bulk, 'grams': 200}
        ]}, 'Roaster', 'shipping-pick')
        self.assertEqual(self.c.total(), 650000)
        self.assertEqual(self.snapshot()['fulfillments'], [])
        self.assertEqual(len(rows(self.db, 'SELECT * FROM active_fulfillment_events')), 1)

    def test_genuine_split_remains_pickable_even_when_each_parcel_has_the_same_contents(self):
        partial = {**self.fulfillment, 'id': 'first-parcel', 'lines': [{'line_id': 'l', 'quantity': 1}]}
        self.c.order(0, 2, fulfillments=[{**self.fulfillment, 'status': 'CANCELLED'}, partial, {**partial, 'id': 'shipping'}])
        self.assertTrue(all('replacement_options' not in f for f in self.snapshot()['fulfillments']))
        for event in ('first-parcel', 'shipping'):
            self.assertEqual(shipment_pick_options(self.db, event)['items'][0]['target_mg'], 100000)
        with self.assertRaisesRegex(ValueError, 'matching'):
            self.c.runop(shipments.replace_duplicate, {'fulfillment_id': 'first-parcel', 'kept_id': 'shipping'},
                         'Manager', 'bad-duplicate')

    def test_cancelled_shipment_with_posted_pick_still_blocks_second_deduction(self):
        bulk = stock_id(self.db, self.c.batch(roasted='2026-10-30T03:00:00Z'), 'roastery')
        self.pick([(bulk, 200)])
        shipping = {**self.fulfillment, 'id': 'shipping'}
        self.c.order(0, 2, fulfillments=[{**self.fulfillment, 'status': 'CANCELLED'}, shipping])
        pending, = self.snapshot()['fulfillments']
        self.assertEqual(pending['replacement_options'][0]['recorded'], 1)
        with self.assertRaisesRegex(ValueError, 'overlap'):
            shipment_pick_options(self.db, 'shipping')
        self.c.runop(shipments.replace_duplicate, {'fulfillment_id': 'shipping', 'kept_id': 'old-shipment'},
                     'Manager', 'preserve-pick')
        self.assertEqual(self.c.total(), 650000)
        self.assertEqual(self.snapshot()['fulfillments'], [])
        self.assertEqual(len(rows(self.db, 'SELECT * FROM fulfillment_picks')), 1)

    def test_reopen_restores_reminder_with_history_and_can_be_acknowledged_again(self):
        before=self.inventory();self.op();self.op('reopen',reason='Marked the wrong shipment')
        self.assertEqual(self.inventory(),before);self.assertEqual(shipments.active(self.db),[])
        self.assertEqual(len(self.snapshot()['fulfillments']),1)
        self.assertEqual(one(self.db,"SELECT resolved FROM issues WHERE kind='external_fulfillment'")['resolved'],0)
        self.assertEqual(len(rows(self.db,'SELECT * FROM fulfillment_reconciliations')),2)
        # Replaying the old confirmation cannot hide the reopened reminder.
        self.assertTrue(self.op()['duplicate']);self.assertEqual(len(self.snapshot()['fulfillments']),1)
        self.op(key='reviewed-again');self.assertEqual(len(shipments.active(self.db)),1)
        self.assertEqual(len(rows(self.db,'SELECT * FROM fulfillment_reconciliations')),3)
    def test_invalid_notes_actions_requests_sources_and_dates_are_atomic(self):
        for changes in ({'reason':''},{'reason':'   '},{'reason':'x'*2001},{'key':''},{'action':'other'},{'action':'reopen'},{'id':'not-a-shipment'}):
            with self.subTest(changes=changes):
                data={'fulfillment_id':changes.get('id','old-shipment'),'action':changes.get('action','pre_dashboard'),'reason':changes.get('reason','Reviewed')}
                with self.assertRaises(ValueError):self.c.runop(shipments.reconcile,data,'Tester',changes.get('key','test-request'))
                self.assertEqual(rows(self.db,'SELECT * FROM fulfillment_reconciliations'),[])
                self.assertEqual(one(self.db,'SELECT recorded FROM fulfillment_events')['recorded'],0)
        self.db.execute("UPDATE fulfillment_events SET at='2026-12-01T03:00:00Z'")
        with self.assertRaisesRegex(ValueError,'future'):self.op()
        self.db.execute("UPDATE fulfillment_events SET at='2026-11-03T03:00:00Z'")
        self.db.execute("UPDATE orders SET source='wholesale'")
        with self.assertRaisesRegex(ValueError,'Shopify'):self.op()
    def test_reconciliation_history_cannot_be_changed_or_deleted(self):
        self.op()
        with self.assertRaises(sqlite3.IntegrityError):self.db.execute("UPDATE fulfillment_reconciliations SET reason='replacement'")
        with self.assertRaises(sqlite3.IntegrityError):self.db.execute('DELETE FROM fulfillment_reconciliations')
