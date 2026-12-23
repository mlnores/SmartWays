import copy
import json
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from .models import Itinerary, ItineraryTranslation, Route, RouteStage


class ReplaceHemmaGeometryTests(TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.gpx = self.directory / "track.gpx"
        self.gpx.write_text('''<gpx xmlns="http://www.topografix.com/GPX/1/1">
<wpt lat="20" lon="30"><name>Not a track point</name></wpt>
<trk><trkseg><trkpt lat="47.1" lon="14.3"/><trkpt lat="47.0" lon="14.2"/>
<trkpt lat="46.9" lon="14.1"/></trkseg></trk></gpx>''', encoding="utf-8")
        self.original = {
            "points": [
                {"id": "start", "type": "waypoint", "label": "Start", "coordinates": {"lat": 1, "lng": 2}},
                {"id": "end", "type": "waypoint", "label": "End", "coordinates": {"lat": 3, "lng": 4}},
            ],
            "segments": [{"fromPoint": 1, "toPoint": 2, "bufferDistanceMeters": 1000,
                          "selectedWalkingRoute": {"distanceMeters": 1, "durationSecondsEstimated": 1}}],
            "source": {"kind": "original-import", "fingerprint": "old"},
            "customMetadata": {"keep": True},
        }
        self.itinerary = self.create_itinerary("Etappe 06 Hemma Pilgerweg Route Admont")
        self.other = self.create_itinerary("Etappe 07 Hemma Pilgerweg Route Admont")

    def create_itinerary(self, title):
        itinerary = Itinerary.objects.create(enabled=True, itinerary_json=copy.deepcopy(self.original))
        ItineraryTranslation.objects.create(itinerary=itinerary, language_code="de", title=title, is_reference=True)
        return itinerary

    def run_command(self, *args):
        output = StringIO()
        call_command("replace_hemma_geometry", "--gpx", str(self.gpx),
                     "--backup-dir", str(self.directory / "backups"), *args, stdout=output)
        return output.getvalue()

    def test_replaces_only_geometry_and_endpoints_and_backs_up_original(self):
        route = Route.objects.create(enabled=True)
        membership = RouteStage.objects.create(route=route, itinerary=self.itinerary, stage_number=6)
        # Multiple matching translations of the same itinerary must not be ambiguous.
        ItineraryTranslation.objects.create(itinerary=self.itinerary, language_code="en", title="Etappe 06 Hemma Pilgerweg")
        self.run_command()
        self.itinerary.refresh_from_db()
        self.other.refresh_from_db()
        data = self.itinerary.itinerary_json
        self.assertEqual(data["segments"][0]["selectedWalkingRoute"]["geometry"], {
            "type": "LineString", "coordinates": [[14.3, 47.1], [14.2, 47.0], [14.1, 46.9]],
        })
        self.assertGreater(data["segments"][0]["selectedWalkingRoute"]["distanceMeters"], 20000)
        self.assertNotIn("durationSecondsEstimated", data["segments"][0]["selectedWalkingRoute"])
        self.assertEqual(data["points"][0]["coordinates"], {"lat": 47.1, "lng": 14.3})
        self.assertEqual(data["points"][-1]["coordinates"], {"lat": 46.9, "lng": 14.1})
        self.assertEqual(data["points"][0]["id"], "start")
        self.assertEqual(data["segments"][0]["bufferDistanceMeters"], 1000)
        self.assertEqual(data["customMetadata"], self.original["customMetadata"])
        self.assertEqual(data["source"]["kind"], "original-import")
        self.assertNotEqual(data["source"]["fingerprint"], "old")
        self.assertTrue(self.itinerary.enabled)
        self.assertEqual(self.itinerary.translations.count(), 2)
        self.assertTrue(RouteStage.objects.filter(pk=membership.pk, itinerary=self.itinerary).exists())
        self.assertEqual(self.other.itinerary_json, self.original)
        backup, = (self.directory / "backups").glob("*.json")
        self.assertEqual(json.loads(backup.read_text())["itinerary_json"], self.original)

    def test_dry_run_changes_nothing(self):
        updated_at = self.itinerary.updated_at
        self.assertIn("Dry run complete", self.run_command("--dry-run"))
        self.itinerary.refresh_from_db()
        self.assertEqual(self.itinerary.itinerary_json, self.original)
        self.assertEqual(self.itinerary.updated_at, updated_at)
        self.assertFalse((self.directory / "backups").exists())

    def test_ambiguous_or_missing_title_is_rejected(self):
        for title in ("Hemma Pilgerweg", "Missing stage"):
            with self.subTest(title=title), self.assertRaises(CommandError):
                self.run_command("--title-contains", title)
        self.assertFalse((self.directory / "backups").exists())

    def test_existing_poi_stops_are_not_discarded(self):
        self.itinerary.itinerary_json["points"][0]["type"] = "poi"
        self.itinerary.save()
        with self.assertRaisesMessage(CommandError, "Refusing to discard"):
            self.run_command()
        self.assertFalse((self.directory / "backups").exists())

    def test_backup_failure_prevents_database_update(self):
        (self.directory / "backups").write_text("not a directory")
        with self.assertRaisesMessage(CommandError, "Could not save backup"):
            self.run_command()
        self.itinerary.refresh_from_db()
        self.assertEqual(self.itinerary.itinerary_json, self.original)

    def test_invalid_coordinates_and_disconnected_tracks_are_rejected(self):
        original_gpx = self.gpx.read_text()
        for content in (
            original_gpx.replace('lat="47.1"', 'lat="nan"'),
            original_gpx.replace('lat="47.1"', 'lat="91"'),
            original_gpx.replace('</trkseg>', '</trkseg><trkseg><trkpt lat="40" lon="10"/></trkseg>'),
        ):
            with self.subTest(content=content), self.assertRaises(CommandError):
                self.gpx.write_text(content)
                self.run_command()
        self.assertFalse((self.directory / "backups").exists())
