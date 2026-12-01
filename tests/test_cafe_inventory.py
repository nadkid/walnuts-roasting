import unittest

import test_core
from server import cafe_inventory
from server.db import rows
from server.domain import stock, stock_id


class CafeInventory(unittest.TestCase):
    def setUp(self):
        self.core = test_core.Core()
        self.core.setUp()
        self.db = self.core.db

    def tearDown(self):
        self.core.tearDown()

    def payload(self, grams):
        return {'counts': [{'coffee_id': coffee['id'], 'grams': grams[id], 'revision': coffee['revision']}
                           for id in grams for coffee in cafe_inventory.inventory(self.db) if coffee['id'] == id]}

    def test_count_reduces_only_cafe_bulk_oldest_first_and_can_be_replayed(self):
        older = self.core.batch(roasted='2026-11-05T03:00:00Z')
        newer = self.core.batch(roasted='2026-11-08T03:00:00Z')
        for batch, amount in ((older, 200), (newer, 300)):
            self.core.move(stock_id(self.db, batch, 'roastery'), 'transfer', grams=amount, location_id='cafe')
        self.core.move(stock_id(self.db, older, 'roastery'), 'pack', package_id='p', units='2', location_id='wall')
        # Packaged stock is excluded even when physically located at the café.
        self.core.move(stock_id(self.db, newer, 'roastery'), 'pack', package_id='p', units='1', location_id='cafe')
        data = self.payload({'c': '225.125'})
        result = self.core.runop(cafe_inventory.confirm_count, data, 'sunday-1')
        self.assertEqual(result, {'counted': 1})
        self.assertTrue(self.core.runop(cafe_inventory.confirm_count, data, 'sunday-1')['duplicate'])
        self.assertEqual(stock(self.db, stock_id(self.db, older, 'cafe'))['quantity_mg'], 0)
        self.assertEqual(stock(self.db, stock_id(self.db, newer, 'cafe'))['quantity_mg'], 225125)
        self.assertEqual(stock(self.db, stock_id(self.db, newer, 'cafe', 'p'))['quantity_mg'], 100000)
        self.assertEqual(stock(self.db, stock_id(self.db, older, 'wall', 'p'))['quantity_mg'], 200000)
        self.assertEqual(stock(self.db, stock_id(self.db, older, 'roastery'))['quantity_mg'], 450000)
        self.assertEqual(self.core.total(), 1425125)
        self.core.runop(cafe_inventory.confirm_count, self.payload({'c': '0'}), 'zero')
        self.assertEqual(cafe_inventory.inventory(self.db)[0]['cafe_mg'], 0)

    def test_untransferred_coffee_is_bilingual_and_rejects_entire_count(self):
        batch = self.core.batch()
        self.core.move(stock_id(self.db, batch, 'roastery'), 'transfer', grams=100, location_id='cafe')
        self.db.execute("INSERT INTO coffees SELECT 'other','Other coffee',profile,brew_days,dispatch_days,retail_days,fresh_days,yield_bp,policy_version FROM coffees WHERE id='c'")
        another = self.core.batch(coffee_id='other')
        data = self.payload({'c': 50, 'other': 30})
        with self.assertRaises(cafe_inventory.CountRejected) as exc:
            self.core.runop(cafe_inventory.confirm_count, data, 'untransferred')
        self.assertIn('contact your manager', exc.exception.errors['other']['en'])
        self.assertIn('店長に連絡', exc.exception.errors['other']['ja'])
        self.assertEqual(stock(self.db, stock_id(self.db, batch, 'cafe'))['quantity_mg'], 100000)
        self.assertFalse(rows(self.db, "SELECT * FROM stocks WHERE location_id='cafe' AND batch_id=?", (another,)))
        self.assertFalse(rows(self.db, "SELECT * FROM movements WHERE kind='cafe_inventory'"))

    def test_stale_counts_and_increases_are_rejected(self):
        batch = self.core.batch()
        scope = stock_id(self.db, batch, 'roastery')
        self.core.move(scope, 'transfer', grams=100, location_id='cafe')
        loaded = self.payload({'c': 50})
        self.core.move(scope, 'transfer', grams=200, location_id='cafe')
        for data, message in ((loaded, cafe_inventory.CHANGED), (self.payload({'c': 301}), cafe_inventory.ABOVE_STOCK)):
            with self.assertRaises(cafe_inventory.CountRejected) as exc:
                self.core.runop(cafe_inventory.confirm_count, data, 'rejected')
            self.assertEqual(exc.exception.errors['c'], message)
        self.assertEqual(stock(self.db, stock_id(self.db, batch, 'cafe'))['quantity_mg'], 300000)
