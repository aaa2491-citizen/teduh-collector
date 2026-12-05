import unittest
from teduh_postgres_sync import FIELDS, KEY, schema_sql, merge_sql, batches

class TestSQLContract(unittest.TestCase):
    def test_keys_exist(self):
        self.assertTrue(all(k in FIELDS for k in KEY))
        self.assertIn('PRIMARY KEY (adm4, analysis_date_utc, valid_at_utc)', schema_sql())
    def test_upsert_and_staging(self):
        sql = merge_sql()
        self.assertIn('ON CONFLICT (adm4, analysis_date_utc, valid_at_utc)', sql)
        self.assertIn('DISTINCT ON', sql)
        self.assertIn('pg_temp.bmkg_stage', sql)
    def test_batches(self):
        self.assertEqual([len(x) for x in batches(range(9), 4)], [4, 4, 1])

if __name__ == '__main__':
    unittest.main()
