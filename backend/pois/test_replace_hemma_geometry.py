import copy
import json
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase

from .management.gpx_route_import import line_distance_meters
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

    def use_web_edited_itinerary(self):
        # Two stops inside the same GPX edge exercise fractional splitting, not
        # just snapping to existing vertices. Match the production JSON shape.
        self.itinerary.itinerary_json = {
            "savedAt": "2026-11-05T12:00:00Z",
            "points": [
                {"type": "waypoint", "label": "Start", "coordinates": {"lat": 1, "lng": 2}},
                {"type": "poi", "id": 738, "label": "Berghütte Hochhalt", "enabled": True,
                 "coordinates": {"lat": 47.075, "lng": 14.275}},
                {"type": "poi", "id": 740, "label": "Brauchtumsmuseum Metnitz", "enabled": True,
                 "coordinates": {"lat": 47.025, "lng": 14.225}},
                {"type": "waypoint", "label": "End", "coordinates": {"lat": 3, "lng": 4}},
            ],
            "segments": [
                {"fromPoint": index, "toPoint": index + 1, "bufferMeters": index * 100,
                 "selectedWalkingRoute": {"distanceMeters": 1, "durationSecondsEstimated": 1}}
                for index in range(1, 4)
            ],
        }
        self.itinerary.save()
        return copy.deepcopy(self.itinerary.itinerary_json)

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

    def test_preserves_web_poi_stops_and_splits_the_full_gpx_into_three_connected_segments(self):
        original = self.use_web_edited_itinerary()
        output = self.run_command("--itinerary-id", str(self.itinerary.pk))
        self.itinerary.refresh_from_db()
        data = self.itinerary.itinerary_json
        self.assertEqual(data["points"][1:-1], original["points"][1:-1])
        self.assertEqual(len(data["segments"]), 3)
        self.assertEqual([s["bufferMeters"] for s in data["segments"]], [100, 200, 300])
        self.assertEqual([(s["fromPoint"], s["toPoint"]) for s in data["segments"]], [(1, 2), (2, 3), (3, 4)])
        geometries = [s["selectedWalkingRoute"]["geometry"]["coordinates"] for s in data["segments"]]
        self.assertEqual(geometries[0][-1], geometries[1][0])
        self.assertEqual(geometries[1][-1], geometries[2][0])
        # All original GPX vertices survive, in order, and the total length is
        # conserved: no dropped edge, duplicate section, or added POI detour.
        joined = geometries[0] + geometries[1][1:] + geometries[2][1:]
        self.assertEqual([p for p in joined if p in [[14.3, 47.1], [14.2, 47.0], [14.1, 46.9]]],
                         [[14.3, 47.1], [14.2, 47.0], [14.1, 46.9]])
        self.assertAlmostEqual(line_distance_meters(joined),
                               line_distance_meters([[14.3, 47.1], [14.2, 47.0], [14.1, 46.9]]), delta=0.1)
        self.assertNotEqual(data["savedAt"], original["savedAt"])
        self.assertEqual(len(data["source"]["geometryReplacement"]["stopProjections"]), 2)
        self.assertIn("POI 738 Berghütte Hochhalt", output)
        self.assertIn("POI 740 Brauchtumsmuseum Metnitz", output)
        self.assertIn("Segment 3: 3->4", output)
        backup, = (self.directory / "backups").glob("*.json")
        self.assertEqual(json.loads(backup.read_text())["itinerary_json"], original)

    def test_web_dry_run_does_not_change_saved_json_or_create_backup(self):
        original = self.use_web_edited_itinerary()
        self.assertIn("Segment 3: 3->4", self.run_command("--dry-run"))
        self.itinerary.refresh_from_db()
        self.assertEqual(self.itinerary.itinerary_json, original)
        self.assertFalse((self.directory / "backups").exists())

    def test_offset_stop_is_preserved_and_track_is_split_at_its_projection(self):
        self.use_web_edited_itinerary()
        point = self.itinerary.itinerary_json["points"][1]
        point["coordinates"]["lng"] += 0.0001
        original_point = copy.deepcopy(point)
        self.itinerary.save()
        self.run_command()
        self.itinerary.refresh_from_db()
        data = self.itinerary.itinerary_json
        self.assertEqual(data["points"][1], original_point)
        projection = data["source"]["geometryReplacement"]["stopProjections"][0]
        self.assertGreater(projection["distanceMeters"], 0)
        geometry = data["segments"][0]["selectedWalkingRoute"]["geometry"]["coordinates"]
        self.assertEqual(geometry[-1], projection["trackCoordinate"])
        self.assertNotEqual(geometry[-1], [point["coordinates"]["lng"], point["coordinates"]["lat"]])

    def test_far_stop_is_rejected_unless_distance_limit_is_explicitly_increased(self):
        original = self.use_web_edited_itinerary()
        self.itinerary.itinerary_json["points"][1]["coordinates"]["lng"] += 0.01
        self.itinerary.save()
        with self.assertRaisesMessage(CommandError, "limit 100 m"):
            self.run_command()
        self.assertFalse((self.directory / "backups").exists())
        self.itinerary.refresh_from_db()
        self.assertEqual(self.itinerary.itinerary_json["savedAt"], original["savedAt"])
        self.run_command("--max-stop-distance-meters", "1000", "--dry-run")

    def test_reversed_stop_order_is_rejected_without_writing(self):
        self.use_web_edited_itinerary()
        points = self.itinerary.itinerary_json["points"]
        points[1], points[2] = points[2], points[1]
        self.itinerary.save()
        with self.assertRaisesMessage(CommandError, "Refusing to reorder stops"):
            self.run_command()
        self.assertFalse((self.directory / "backups").exists())

    def test_stop_at_endpoint_is_rejected_without_writing(self):
        self.use_web_edited_itinerary()
        self.itinerary.itinerary_json["points"][2]["coordinates"] = {"lat": 46.9, "lng": 14.1}
        self.itinerary.save()
        with self.assertRaisesMessage(CommandError, "zero-length segment"):
            self.run_command()
        self.assertFalse((self.directory / "backups").exists())

    def test_exact_gpx_vertex_stop_preserves_both_adjoining_track_sections(self):
        self.use_web_edited_itinerary()
        self.itinerary.itinerary_json["points"][2]["coordinates"] = {"lat": 47.0, "lng": 14.2}
        self.itinerary.save()
        self.run_command()
        self.itinerary.refresh_from_db()
        segments = self.itinerary.itinerary_json["segments"]
        self.assertEqual(segments[1]["selectedWalkingRoute"]["geometry"]["coordinates"][-1], [14.2, 47.0])
        self.assertEqual(segments[2]["selectedWalkingRoute"]["geometry"]["coordinates"], [[14.2, 47.0], [14.1, 46.9]])

    def test_inconsistent_segment_links_missing_stop_coordinates_and_wrong_id_are_rejected(self):
        self.use_web_edited_itinerary()
        original = copy.deepcopy(self.itinerary.itinerary_json)
        self.itinerary.itinerary_json["segments"][1]["fromPoint"] = 1
        self.itinerary.save()
        with self.assertRaisesMessage(CommandError, "does not connect consecutive points"):
            self.run_command()
        self.itinerary.itinerary_json = copy.deepcopy(original)
        del self.itinerary.itinerary_json["points"][1]["coordinates"]
        self.itinerary.save()
        with self.assertRaisesMessage(CommandError, "no valid saved coordinates"):
            self.run_command()
        with self.assertRaisesMessage(CommandError, "found 0"):
            self.run_command("--itinerary-id", str(self.other.pk))
        self.assertFalse((self.directory / "backups").exists())
