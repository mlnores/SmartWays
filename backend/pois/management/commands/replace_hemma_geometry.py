"""Replace the Etappe 06 Hemma Pilgerweg track without reimporting the itinerary."""

import copy
import json
import math
import os
from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from pois.management.gpx_route_import import (
    line_distance_meters,
    parse_gpx_stage,
    stage_fingerprint,
)
from pois.management.commands.rurallure_import_romea_strata_official_with_pois import (
    closest_track_projection,
)
from pois.models import Itinerary, ItineraryTranslation


GPX_FILENAME = "Etappe 06 Hemma Pilgerweg St. Lambrecht-Metnitz (RSAT23).gpx"


def point_coordinates(point, index):
    coordinates = point.get("coordinates")
    if not isinstance(coordinates, dict):
        coordinates = {"lat": point.get("lat"), "lng": point.get("lng")}
    try:
        lon, lat = float(coordinates["lng"]), float(coordinates["lat"])
    except (KeyError, TypeError, ValueError) as exc:
        raise CommandError(f"Point {index} has no valid saved coordinates.") from exc
    if not (math.isfinite(lon) and math.isfinite(lat) and -180 <= lon <= 180 and -90 <= lat <= 90):
        raise CommandError(f"Point {index} has invalid longitude/latitude coordinates.")
    return [lon, lat]


def track_slice(coordinates, start, end):
    """Split on the GPX itself, without adding straight detours to nearby POIs."""
    start_position = start["segment_index"] + start["fraction"]
    end_position = end["segment_index"] + end["fraction"]
    return [start["track_coordinate"], *coordinates[
        math.floor(start_position) + 1:math.ceil(end_position)
    ], end["track_coordinate"]]


def replacement_json(original, stage, replaced_at, max_stop_distance_meters):
    """Keep stops in their existing order and split the new track around them."""
    if not isinstance(original, dict):
        raise CommandError("The itinerary JSON must be an object.")
    data = copy.deepcopy(original)
    points = data.get("points")
    segments = data.get("segments")
    if (
        not isinstance(points, list)
        or len(points) < 2
        or any(not isinstance(p, dict) or p.get("type") not in {"waypoint", "poi"} for p in points)
        or points[0].get("type") != "waypoint"
        or points[-1].get("type") != "waypoint"
        or not isinstance(segments, list)
        or len(segments) != len(points) - 1
        or any(not isinstance(s, dict) for s in segments)
    ):
        raise CommandError(
            "Expected endpoint waypoints, optional intermediate stops, and one segment per point pair. "
            "Refusing to discard or reinterpret existing stops or POI references."
        )
    for index, segment in enumerate(segments, start=1):
        if segment.get("fromPoint") != index or segment.get("toPoint") != index + 1:
            raise CommandError(f"Segment {index} does not connect consecutive points {index} and {index + 1}.")

    total_distance = line_distance_meters(stage.coordinates)
    if total_distance <= 0:
        raise CommandError("The GPX track has no positive length.")
    boundaries = [{"segment_index": 0, "fraction": 0.0, "along_meters": 0.0,
                   "track_coordinate": stage.coordinates[0]}]
    stop_report = []
    for index, point in enumerate(points[1:-1], start=2):
        if point["type"] == "poi" and not point.get("id"):
            raise CommandError(f"POI stop at point {index} has no saved POI ID.")
        projection = closest_track_projection(point_coordinates(point, index), stage.coordinates)
        label = point.get("label") or point.get("name") or f"Point {index}"
        identifier = f"POI {point['id']} " if point["type"] == "poi" else ""
        if projection["distance_meters"] > max_stop_distance_meters:
            raise CommandError(
                f"Point {index}: {identifier}{label} is {projection['distance_meters']:.1f} m from the GPX "
                f"(limit {max_stop_distance_meters:g} m). Review the track and stop coordinates; "
                "use --max-stop-distance-meters to explicitly change this limit."
            )
        if not boundaries[-1]["along_meters"] < projection["along_meters"] < total_distance:
            raise CommandError(
                f"Point {index}: {identifier}{label} projects to {projection['along_meters']:.1f} m along the GPX, "
                "outside the existing stop order or at a track endpoint. "
                "Refusing to reorder stops or create a zero-length segment."
            )
        boundaries.append(projection)
        stop_report.append({
            "pointIndex": index,
            "type": point["type"],
            "id": point.get("id"),
            "label": label,
            "distanceMeters": projection["distance_meters"],
            "alongMeters": projection["along_meters"],
            "trackCoordinate": projection["track_coordinate"],
        })
    boundaries.append({"segment_index": len(stage.coordinates) - 2, "fraction": 1.0,
                       "along_meters": total_distance, "track_coordinate": stage.coordinates[-1]})

    for point, (lon, lat) in zip((points[0], points[-1]), (stage.coordinates[0], stage.coordinates[-1])):
        point.update(lat=lat, lng=lon, coordinates={"lat": lat, "lng": lon})

    for segment, start, end in zip(segments, boundaries, boundaries[1:]):
        coordinates = track_slice(stage.coordinates, start, end)
        # Preserve segment settings, including bufferMeters or bufferDistanceMeters.
        # Replace the route object so stale duration/alternative-route data is removed.
        segment["selectedWalkingRoute"] = {
            "source": "hemma_replacement_gpx",
            "geometry": {"type": "LineString", "coordinates": coordinates},
            "distanceMeters": round(line_distance_meters(coordinates), 3),
        }
    source = data.setdefault("source", {})
    if not isinstance(source, dict):
        raise CommandError("Expected source metadata to be an object.")
    source["fingerprint"] = stage_fingerprint(stage)
    source["geometryReplacement"] = {
        "path": str(stage.path),
        "replacedAt": replaced_at.isoformat(),
        "trackPointCount": len(stage.coordinates),
        "stopProjections": stop_report,
    }
    if "savedAt" in data:
        data["savedAt"] = replaced_at.isoformat()
    return data, stop_report


class Command(BaseCommand):
    help = "Replace Etappe 06 Hemma Pilgerweg geometry from GPX, backing up its existing JSON first."

    def add_arguments(self, parser):
        parser.add_argument(
            "--gpx", type=Path,
            default=settings.BASE_DIR.parent / "POI_data" / GPX_FILENAME,
        )
        parser.add_argument("--title-contains", default="Etappe 06 Hemma Pilgerweg")
        parser.add_argument("--itinerary-id", type=int, help="Restrict the matching title to this database ID.")
        parser.add_argument(
            "--max-stop-distance-meters", type=float, default=100.0,
            help="Maximum permitted distance between a saved stop and the GPX (default: 100 m).",
        )
        parser.add_argument(
            "--backup-dir", type=Path,
            default=settings.BASE_DIR.parent / "docker-data" / "geometry-backups",
        )
        parser.add_argument("--dry-run", action="store_true", help="Preview without writing a backup or database rows.")

    def handle(self, *args, **options):
        title = options["title_contains"].strip()
        if not title:
            raise CommandError("The title filter must not be empty.")
        max_stop_distance = options["max_stop_distance_meters"]
        if not math.isfinite(max_stop_distance) or max_stop_distance < 0:
            raise CommandError("--max-stop-distance-meters must be finite and non-negative.")
        path = options["gpx"].expanduser().resolve()
        try:
            stage = parse_gpx_stage(path)
        except (OSError, ValueError, KeyError) as exc:
            raise CommandError(f"Could not read GPX track: {exc}") from exc
        if stage.track_count != 1 or stage.track_segment_count != 1:
            raise CommandError("Expected one continuous GPX track; refusing to join separate tracks or segments.")
        if any(
            not (math.isfinite(lon) and math.isfinite(lat) and -180 <= lon <= 180 and -90 <= lat <= 90)
            for lon, lat in stage.coordinates
        ):
            raise CommandError("GPX contains invalid longitude/latitude coordinates.")

        with transaction.atomic():
            candidates = Itinerary.objects.select_for_update().filter(
                pk__in=ItineraryTranslation.objects.filter(title__icontains=title).values("itinerary_id")
            )
            if options["itinerary_id"] is not None:
                candidates = candidates.filter(pk=options["itinerary_id"])
            matches = list(candidates)
            if len(matches) != 1:
                descriptions = "; ".join(f"{item.pk}: {item}" for item in matches) or "none"
                raise CommandError(f"Expected exactly one matching itinerary; found {len(matches)}: {descriptions}")
            itinerary = matches[0]
            now = timezone.now()
            updated_json, stop_report = replacement_json(itinerary.itinerary_json, stage, now, max_stop_distance)
            distance = sum(segment["selectedWalkingRoute"]["distanceMeters"] for segment in updated_json["segments"])
            self.stdout.write(f"Itinerary {itinerary.pk}: {itinerary}")
            self.stdout.write(f"GPX: {path}\nTrack points: {len(stage.coordinates)}; distance: {distance / 1000:.2f} km")
            self.stdout.write(f"Publication state: {'public' if itinerary.enabled else 'draft'} (preserved)")
            for stop in stop_report:
                identifier = f"POI {stop['id']} " if stop["type"] == "poi" else ""
                self.stdout.write(
                    f"Stop {stop['pointIndex']}: {identifier}{stop['label']}; "
                    f"{stop['distanceMeters']:.1f} m from GPX; {stop['alongMeters'] / 1000:.3f} km along track "
                    "(stop coordinates preserved)"
                )
            for index, segment in enumerate(updated_json["segments"], start=1):
                route = segment["selectedWalkingRoute"]
                buffers = {key: segment[key] for key in ("bufferMeters", "bufferDistanceMeters") if key in segment}
                self.stdout.write(
                    f"Segment {index}: {segment['fromPoint']}->{segment['toPoint']}; "
                    f"{len(route['geometry']['coordinates'])} coords; {route['distanceMeters']:.3f} m; "
                    f"buffers preserved: {json.dumps(buffers)}"
                )
            if options["dry_run"]:
                self.stdout.write("Dry run complete. No database changes or backup files written.")
                return

            backup = options["backup_dir"].expanduser().resolve() / (
                f"itinerary-{itinerary.pk}-{now.strftime('%Y%m%dT%H%M%S%fZ')}.json"
            )
            try:
                backup.parent.mkdir(parents=True, exist_ok=True)
                with backup.open("x", encoding="utf-8") as stream:
                    json.dump({
                        "itinerary_id": itinerary.pk,
                        "title": str(itinerary),
                        "enabled": itinerary.enabled,
                        "updated_at": itinerary.updated_at.isoformat(),
                        "itinerary_json": itinerary.itinerary_json,
                    }, stream, ensure_ascii=False, indent=2, allow_nan=False)
                    stream.write("\n")
                    stream.flush()
                    os.fsync(stream.fileno())
            except (OSError, ValueError, TypeError) as exc:
                raise CommandError(f"Could not save backup; itinerary has not been changed: {exc}") from exc
            itinerary.itinerary_json = updated_json
            itinerary.save(update_fields=["itinerary_json", "updated_at"])

        self.stdout.write(self.style.SUCCESS(f"Geometry replaced. Original JSON backed up to {backup}"))
