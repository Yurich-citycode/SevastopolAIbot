import tempfile
import unittest
from pathlib import Path

from openpyxl import Workbook, load_workbook

from tools.prepare_routes20_workbook import ROUTE_EXTRA, ROUTE_HEADERS, SHEETS, prepare


class WorkbookMigrationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.source = self.root / "source.xlsx"
        wb = Workbook()
        ws = wb.active
        ws.title = "Маршруты"
        ws.append(ROUTE_HEADERS + ["Route_ID", "Статус"])
        ws.append(["пешие", "Озеро", "5 км", "лёгкий", "Описание", "", "", "", ""])
        ws.append(["пешие", "Водопад", "", "", "", "", "", "R_FIXED", "draft"])
        wb.save(self.source)

    def tearDown(self):
        self.tmp.cleanup()

    def test_prepares_copy_preserving_source_and_existing_ids(self):
        output = self.root / "prepared.xlsx"
        prepare(self.source, output)
        source_wb = load_workbook(self.source, read_only=True)
        source_ws = source_wb["Маршруты"]
        self.assertEqual([source_ws.cell(1, i).value for i in range(1, 8)], ROUTE_HEADERS)
        self.assertEqual(source_ws.cell(3, 8).value, "R_FIXED")
        self.assertNotIn("RoutePoints", source_wb.sheetnames)

        wb = load_workbook(output, read_only=True)
        ws = wb["Маршруты"]
        headers = [ws.cell(1, i).value for i in range(1, ws.max_column + 1)]
        self.assertEqual(headers[:7], ROUTE_HEADERS)
        self.assertEqual(headers[7:7 + len(ROUTE_EXTRA)], ROUTE_EXTRA)
        index = {name: headers.index(name) + 1 for name in headers}
        self.assertTrue(ws.cell(2, index["Route_ID"]).value.startswith("R"))
        self.assertEqual(ws.cell(2, index["Статус"]).value, "published")
        self.assertEqual(ws.cell(3, index["Route_ID"]).value, "R_FIXED")
        self.assertEqual(ws.cell(3, index["Статус"]).value, "draft")
        for name, columns in SHEETS.items():
            self.assertEqual([wb[name].cell(1, i).value for i in range(1, len(columns) + 1)], columns)

    def test_generated_id_is_stable_across_runs(self):
        out1, out2 = self.root / "one.xlsx", self.root / "two.xlsx"
        prepare(self.source, out1)
        prepare(self.source, out2)
        def route_id(path):
            ws = load_workbook(path, read_only=True)["Маршруты"]
            return ws.cell(2, 8).value
        self.assertEqual(route_id(out1), route_id(out2))

    def test_refuses_to_overwrite_source(self):
        with self.assertRaises(ValueError):
            prepare(self.source, self.source, force=True)


if __name__ == "__main__":
    unittest.main()
