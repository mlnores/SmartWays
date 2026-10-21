"""AEVF import regression tests, using small temporary XLSX fixtures."""

from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from xml.etree.ElementTree import Element, SubElement, tostring
from zipfile import ZipFile

from django.contrib.gis.geos import Point, Polygon
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import connection
from django.test import TestCase

from .management.commands.import_aevf_pois import HEADERS, read_pois
from .models import Category, CategoryTranslation, CountryBoundary, POI, POITranslation


class AEVFImportTests(TestCase):
    def setUp(self):
        self.directory = TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "pois.xlsx"

    def write_workbook(self, rows, images=(), headers=HEADERS):
        # Minimal XLSX fixture: exercise the real reader, without a second
        # spreadsheet authoring dependency in the test suite.
        namespace = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"

        def sheet_xml(sheet_rows):
            sheet = Element("worksheet", xmlns=namespace)
            data = SubElement(sheet, "sheetData")
            for index, values in enumerate(sheet_rows, 1):
                row = SubElement(data, "row", r=str(index))
                for column, value in enumerate(values):
                    if value is None:
                        continue
                    cell = SubElement(row, "c", r=f"{chr(65 + column)}{index}", t="inlineStr")
                    SubElement(SubElement(cell, "is"), "t").text = str(value)
            return tostring(sheet)

        with ZipFile(self.path, "w") as archive:
            archive.writestr("[Content_Types].xml", '''<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
<Default Extension="xml" ContentType="application/xml"/>
<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>
</Types>''')
            archive.writestr("xl/workbook.xml", f'''<workbook xmlns="{namespace}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
<sheets><sheet name="POIs" sheetId="1" r:id="rId1"/><sheet name="Images" sheetId="2" r:id="rId2"/></sheets></workbook>''')
            archive.writestr("xl/_rels/workbook.xml.rels", '''<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>
</Relationships>''')
            archive.writestr("xl/worksheets/sheet1.xml", sheet_xml([["POIs template"], [], headers, *rows]))
            archive.writestr("xl/worksheets/sheet2.xml", sheet_xml([[], [], [], *images]))

    def row(self, **changes):
        row = dict(zip(HEADERS, [50.95, 1.85, "EN", "Church, Historical site", "A church", "Description", "*", "", "", ""]))
        row.update(changes)
        return list(row.values())

    def run_import(self, *args):
        output = StringIO()
        call_command("import_aevf_pois", str(self.path), *args, stdout=output, stderr=StringIO())
        return output.getvalue()

    def test_import_reuses_translated_category_and_sets_country(self):
        category = Category.objects.create(slug="eglise")
        CategoryTranslation.objects.create(category=category, language_code="en", name="Church")
        CountryBoundary.objects.create(country_code="FR", geometry=Polygon.from_bbox((1, 50, 2, 51)))
        self.write_workbook([self.row(), [], []])

        self.run_import()

        poi = POI.objects.get()
        self.assertEqual(poi.location, Point(1.85, 50.95, srid=4326))
        self.assertEqual(poi.country_code, "FR")
        self.assertEqual(poi.phone, "")
        self.assertTrue(poi.enabled)
        self.assertEqual(poi.categories.count(), 2)
        self.assertIn(category, poi.categories.all())
        self.assertEqual(poi.translations.get().title, "A church")
        self.assertTrue(poi.translations.get().is_reference)

    def test_dry_run_performs_no_inserts_or_updates(self):
        self.write_workbook([self.row()])
        with self.assertNumQueries(0):
            read_pois(self.path)
        # A rollback alone is insufficient: assert that a preview issues no writes.
        queries = []

        def capture(execute, sql, params, many, context):
            queries.append(sql)
            return execute(sql, params, many, context)

        with connection.execute_wrapper(capture):
            output = self.run_import("--dry-run", "--skip-country-annotation")
        self.assertIn("POIs to create: 1", output)
        self.assertFalse(any(sql.lstrip().split()[0].upper() in {"INSERT", "UPDATE", "DELETE"} for sql in queries))
        self.assertFalse(POI.objects.exists())
        self.assertFalse(Category.objects.exists())

    def test_missing_country_boundary_table_warns_and_dry_run_succeeds(self):
        self.write_workbook([self.row()])
        tables = [name for name in connection.introspection.table_names() if name != CountryBoundary._meta.db_table]
        output, warnings = StringIO(), StringIO()
        with patch.object(connection.introspection, "table_names", return_value=tables):
            with patch.object(CountryBoundary.objects, "exists", side_effect=AssertionError("missing table queried")):
                call_command(
                    "import_aevf_pois", str(self.path), "--dry-run", stdout=output, stderr=warnings,
                )
        self.assertIn("pois.0015_countryboundary", warnings.getvalue())
        self.assertIn("python manage.py migrate", warnings.getvalue())
        self.assertIn("Dry run complete. No database changes made.", output.getvalue())
        self.assertFalse(POI.objects.exists())
        self.assertFalse(Category.objects.exists())

    def test_reimport_updates_title_groups_languages_and_preserves_manual_data(self):
        self.write_workbook([self.row()])
        self.run_import("--draft", "--skip-country-annotation")
        poi = POI.objects.get()
        manual = Category.objects.create(slug="manual")
        poi.categories.add(manual)
        poi.country_code = "FR"
        poi.save()
        POITranslation.objects.create(poi=poi, language_code="es", title="Iglesia", slug="iglesia")
        self.write_workbook([
            self.row(**{"Language*": "FR", "Title* (50-65)": "Une église"}),
            self.row(**{"Title* (50-65)": "Corrected title"}),
        ])

        output = self.run_import("--skip-country-annotation")

        self.assertIn("POIs to create: 0; POIs to update: 1", output)
        self.assertEqual(POI.objects.count(), 1)
        poi.refresh_from_db()
        self.assertFalse(poi.enabled)
        self.assertEqual(poi.country_code, "FR")
        self.assertIn(manual, poi.categories.all())
        self.assertEqual(poi.translations.count(), 3)
        self.assertEqual(poi.translations.get(is_reference=True).title, "Corrected title")

    def test_invalid_rows_fail_before_any_write(self):
        for invalid in (
            {"Latitude*": "nan"}, {"Latitude*": 91}, {"Longitude*": -181},
            {"Language*": "English"}, {"Language*": "e1"}, {"Title* (50-65)": ""},
            {"Email": "bad"}, {"Website": "javascript:alert(1)"}, {"Category*": ""},
        ):
            with self.subTest(invalid=invalid):
                self.write_workbook([self.row(), self.row(**invalid)])
                with self.assertRaisesMessage(CommandError, "POIs row 5"):
                    self.run_import()
                self.assertFalse(POI.objects.exists())
                self.assertFalse(Category.objects.exists())

    def test_duplicate_language_conflict_is_not_silently_overwritten(self):
        self.write_workbook([self.row(), self.row(**{"Title* (50-65)": "Another POI"})])
        with self.assertRaisesMessage(CommandError, "conflicting en rows"):
            self.run_import()

    def test_unrelated_poi_is_not_changed_and_duplicate_titles_are_allowed(self):
        unrelated = POI.objects.create(location=Point(1.85, 50.95, srid=4326))
        POITranslation.objects.create(poi=unrelated, language_code="en", title="A church", slug="a-church")
        self.write_workbook([self.row(), self.row(**{"Latitude*": 50.96})])
        self.run_import("--skip-country-annotation")
        self.run_import("--skip-country-annotation")
        self.assertEqual(POI.objects.count(), 3)
        self.assertEqual(POITranslation.objects.get(poi=unrelated).slug, "a-church")

    def test_ambiguous_category_aborts_import(self):
        for slug in ("church-1", "church-2"):
            category = Category.objects.create(slug=slug)
            CategoryTranslation.objects.create(category=category, language_code="en", name="Church")
        self.write_workbook([self.row()])
        with self.assertRaisesMessage(CommandError, "matches multiple existing categories"):
            self.run_import("--skip-country-annotation")
        self.assertFalse(POI.objects.exists())

    def test_unexpected_write_failure_rolls_back_whole_import(self):
        self.write_workbook([self.row()])
        with patch.object(POITranslation.objects, "update_or_create", side_effect=RuntimeError("failure")):
            with self.assertRaises(RuntimeError):
                self.run_import("--skip-country-annotation")
        self.assertFalse(POI.objects.exists())
        self.assertFalse(Category.objects.exists())

    def test_populated_images_sheet_is_reported(self):
        self.write_workbook([self.row()], images=[["A church", "https://example.org/image.jpg"]])
        _, warnings = read_pois(self.path)
        self.assertTrue(any("image import is not supported" in warning for warning in warnings))

    def test_empty_or_wrong_template_is_rejected(self):
        self.write_workbook([])
        with self.assertRaisesMessage(CommandError, "contains no POIs"):
            self.run_import()
        self.write_workbook([self.row()], headers=["Wrong headers"])
        with self.assertRaisesMessage(CommandError, "expected AEVF column headers"):
            self.run_import()

    def test_geojson_country_annotation(self):
        self.write_workbook([self.row()])
        path = self.path.with_suffix(".geojson")
        path.write_text('{"type":"Feature","properties":{"ISO_A2":"FR"},"geometry":{"type":"Polygon","coordinates":[[[1,50],[2,50],[2,51],[1,51],[1,50]]]}}')
        self.run_import("--country-boundaries", str(path))
        self.assertEqual(POI.objects.get().country_code, "FR")
