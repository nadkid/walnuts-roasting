import unittest
from decimal import Decimal
from types import SimpleNamespace

import test_core
from server import allocations, cafe, packing, profit
from server.app import state
from server.db import one, rows
from server.domain import eligibility, stock, stock_id
from server.order_rules import order_lines


class Picking(unittest.TestCase):
    def setUp(self):
        self.c = test_core.Core()
        self.c.setUp()
        self.db = self.c.db
        self.db.execute("INSERT INTO packages VALUES ('p150','150 g',150000)")

    def tearDown(self):
        self.c.tearDown()

    def test_manual_allocation_uses_only_the_checked_batch(self):
        _, first = self.roast(700, 5)
        _, second = self.roast(700, 6)
        _, line = self.request('0.7','2026-11-21T03:00:00Z')
        data = {'targets': [{'line_id': line, 'stock_ids': [second]}]}
        plan = allocations.preview(self.db, data)
        self.assertEqual([p['stock_id'] for p in plan['picks']], [second])
        self.c.runop(allocations.confirm, {**data,'expected':plan},'Staff','checked-only')
        self.assertEqual(stock(self.db,first)['reserved_mg'],0)
        self.assertEqual(stock(self.db,second)['reserved_mg'],700000)

    def roast(self, grams, day):
        batch = self.c.batch(output=grams, roasted=f'2026-11-{day:02d}T03:00:00Z')
        return batch, stock_id(self.db, batch, 'roastery')

    def request(self, kg, due):
        order = self.c.runop(cafe.save_order, {
            'due_at': due,
            'lines': [{'coffee_id': 'c', 'form': 'bulk', 'kg': kg}],
        }, 'Staff', due)['order_id']
        return order, order_lines(self.db, order)[0]['id']

    def test_two_kilo_pick_keeps_roasts_separate_at_the_cafe(self):
        roasts = [self.roast(700, day) for day in (5, 6, 7)]
        order, line = self.request('2', '2026-11-21T03:00:00Z')
        data = {'targets': [{'line_id': line}]}
        plan = allocations.preview(self.db, data)
        self.assertEqual([p['quantity_mg'] for p in plan['picks']], [700000, 700000, 600000])
        self.assertEqual(plan['picks'][-1]['remaining_mg'], 100000)
        self.assertFalse(rows(self.db, 'SELECT * FROM reservations'))
        self.c.runop(allocations.confirm, {**data, 'expected': plan}, 'Staff', 'allocate')
        self.assertTrue(self.c.runop(allocations.confirm, {**data, 'expected': plan}, 'Staff', 'allocate')['duplicate'])
        self.c.runop(cafe.deliver, {'order_id': order, 'version': 1, 'picks': [
            {'stock_id': p['stock_id'], 'line_id': line, 'grams': p['quantity_mg']/1000} for p in plan['picks']
        ]}, 'Staff', 'deliver')
        self.assertEqual([stock(self.db, stock_id(self.db, batch, 'cafe'))['quantity_mg'] for batch, _ in roasts],
                         [700000, 700000, 600000])
        self.assertEqual(self.c.total(), 2100000)
        self.assertFalse(rows(self.db, 'SELECT * FROM packed_lot_sources'))

    def test_multi_request_oldest_deadline_first_and_stale_confirmation(self):
        _, source = self.roast(700, 5)
        _, late = self.request('0.7', '2026-11-22T03:00:00Z')
        _, early = self.request('0.6', '2026-11-21T03:00:00Z')
        data = {'targets': [{'line_id': late}, {'line_id': early}]}
        plan = allocations.preview(self.db, data)
        self.assertEqual([(p['line_id'], p['quantity_mg']) for p in plan['picks']], [(early, 600000), (late, 100000)])
        self.assertEqual(plan['lines'][1]['short_mg'], 600000)
        self.c.move(source, 'waste', grams=10)
        with self.assertRaisesRegex(ValueError, 'Stock or order'):
            self.c.runop(allocations.confirm, {**data, 'expected': plan}, 'Staff', 'stale')
        self.assertFalse(rows(self.db, 'SELECT * FROM reservations'))

    def test_five_bags_keeps_four_original_and_creates_one_traceable_mixed_bag(self):
        a, first = self.roast(738, 5)
        b, second = self.roast(700, 6)
        self.db.execute("UPDATE batches SET policy=json_set(policy,'$.brew_days',20) WHERE id=?", (b,))
        data = {'stock_id': first, 'package_id': 'p150', 'units': '5', 'location_id': 'roastery', 'combine': True}
        plan = packing.preview(self.db, data)
        self.assertEqual([g['units'] for g in plan['groups']], [4, 1])
        self.assertEqual([p['quantity_mg'] for p in plan['groups'][1]['parts']], [138000, 12000])
        result = self.c.runop(packing.confirm, {**data, 'expected': plan}, 'Staff', 'pack')
        self.assertEqual(self.c.runop(packing.confirm, {**data, 'expected': plan}, 'Staff', 'pack')['mixed_lots'], result['mixed_lots'])
        mixed = one(self.db, "SELECT * FROM batches WHERE code LIKE 'PACK-%'")
        mixed_stock = stock_id(self.db, mixed['id'], 'roastery', 'p150')
        self.assertEqual(stock(self.db, mixed_stock)['quantity_mg'], 150000)
        self.assertEqual(stock(self.db, stock_id(self.db, a, 'roastery', 'p150'))['quantity_mg'], 600000)
        self.assertEqual(stock(self.db, second)['quantity_mg'], 688000)
        self.assertEqual(self.c.total(), 1438000)
        self.assertEqual(dict(self.db.execute('SELECT source_batch_id,quantity_mg FROM packed_lot_sources')), {a: 138000, b: 12000})
        self.assertEqual(eligibility(stock(self.db, mixed_stock),'brew','2026-11-20T03:00:00Z'),
                         (False,'2026-11-26T03:00:00+00:00','Resting'))
        self.assertEqual(eligibility(stock(self.db, mixed_stock),'retail','2027-02-03T03:00:01Z')[2], 'Outside freshness policy')
        self.db.execute('UPDATE batches SET held=1 WHERE id=?',(b,))
        self.assertEqual(eligibility(stock(self.db, mixed_stock),'dispatch','2026-11-20T03:00:00Z')[2], 'Source batch on hold or archived')
        snapshot = state(self.db, {'id':'staff','name':'Staff','role':'staff'}, SimpleNamespace(configured=lambda:{}))
        self.assertTrue(next(b for b in snapshot['batches'] if b['id']==mixed['id'])['source_on_hold'])
        context = profit.estimate_context(self.db)
        picks = [{'batch_id': mixed['id'], 'quantity_mg':150000, 'overfill_mg':0}]
        costs = {a:{'currency':'JPY','rate':Decimal('0.001')},b:{'currency':'JPY','rate':Decimal('0.002')}}
        self.assertEqual(profit.sale_cost(picks,costs,'JPY',150000,'c',None,context)[:3],(162,None,'recorded'))

    def test_reserved_fragments_pack_without_using_other_orders_stock(self):
        _, a = self.roast(138, 5)
        _, b = self.roast(100, 6)
        order = self.c.runop(cafe.save_order, {'due_at':'2026-11-22T03:00:00Z',
            'lines':[{'coffee_id':'c','form':'bags','package_id':'p150','quantity':'1'}]}, 'Staff', 'bags')['order_id']
        line = order_lines(self.db, order)[0]['id']
        for s, grams in ((a,138),(b,12)):
            self.c.move(s,'reserve',grams=grams,line_id=line,use='retail',due_at='2026-11-22T03:00:00Z')
        data = {'line_id':line,'units':'1'}
        plan = packing.preview(self.db,data)
        self.c.runop(packing.confirm,{**data,'expected':plan},'Staff','pack-reserved')
        reservation = one(self.db,'SELECT * FROM reservations')
        self.assertEqual(reservation['line_id'],line)
        self.assertEqual(reservation['quantity_mg'],150000)
        self.assertEqual(stock(self.db,b)['quantity_mg'],88000)
        self.assertEqual(stock(self.db,reservation['stock_id'])['package_id'],'p150')
        self.assertEqual(self.c.total(),238000)

    def test_reserved_stock_is_unavailable_to_general_packing(self):
        _, first = self.roast(138, 5)
        _, second = self.roast(700, 6)
        _, line = self.request('0.7','2026-11-21T03:00:00Z')
        self.c.move(second,'reserve',grams=700,line_id=line,use='brew',due_at='2026-11-21T03:00:00Z')
        data = {'stock_id':first,'package_id':'p150','units':'1','combine':True}
        plan = packing.preview(self.db,data)
        self.assertEqual(plan['short_units'],1)
        with self.assertRaisesRegex(ValueError,'Reduce the number'):
            self.c.runop(packing.confirm,{**data,'expected':plan},'Staff','no-steal')
        self.assertEqual(self.c.total(),838000)

    def test_manual_pack_selection_can_exclude_the_starting_and_other_batches(self):
        _, starting = self.roast(138, 5)
        _, second = self.roast(700, 6)
        _, third = self.roast(700, 7)
        data = {'stock_id':starting,'package_id':'p150','units':'1','stock_ids':[third]}
        plan = packing.preview(self.db,data)
        self.assertEqual([p['stock_id'] for g in plan['groups'] for p in g['parts']], [third])
        self.c.runop(packing.confirm,{**data,'expected':plan},'Staff','manual-pack')
        self.assertEqual(stock(self.db,starting)['quantity_mg'],138000)
        self.assertEqual(stock(self.db,second)['quantity_mg'],700000)
        self.assertEqual(stock(self.db,third)['quantity_mg'],550000)
        self.assertEqual(packing.preview(self.db,{**data,'stock_ids':[]})['short_units'],1)
        first_only=packing.preview(self.db,{**data,'stock_ids':[starting]})
        self.assertEqual(first_only['selected_mg'],138000)
        self.assertEqual(first_only['short_units'],1)

    def test_manual_pack_selection_only_uses_stock_at_the_packing_source_location(self):
        _, starting = self.roast(138, 5)
        batch, other = self.roast(700, 6)
        self.c.move(other,'transfer',grams=700,location_id='cafe')
        data = {'stock_id':starting,'package_id':'p150','units':'1','stock_ids':[stock_id(self.db,batch,'cafe')]}
        with self.assertRaisesRegex(ValueError,'no longer available here'):
            packing.preview(self.db,data)

    def test_mixed_bags_require_the_same_espresso_recipe_and_selected_batches(self):
        first_batch, first = self.roast(138, 5)
        other_recipe, second = self.roast(130, 6)
        same_recipe, third = self.roast(130, 7)
        self.db.execute("INSERT INTO blend_profiles(coffee_id,source_tag) VALUES ('c','Espresso')")
        self.db.executemany("INSERT INTO blend_recipes VALUES (?,'c',?,'2026-11-01T03:00:00Z','[]','Test','2026-11-01T03:00:00Z','Staff')",
                            [('same',1),('other',2)])
        self.db.executemany("INSERT INTO batch_blends VALUES (?,?,'[]')",
                            [(first_batch,'same'),(other_recipe,'other'),(same_recipe,'same')])
        data = {'stock_id':first,'package_id':'p150','units':'1','combine':True}
        self.assertEqual(packing.preview(self.db,{**data, 'include_stock_ids':[second]})['short_units'],1)
        plan = packing.preview(self.db,data)
        self.assertEqual([p['stock_id'] for p in plan['groups'][0]['parts']], [first,third])
