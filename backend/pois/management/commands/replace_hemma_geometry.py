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
from pois.models import Itinerary, ItineraryTranslation


GPX_FILENAME = "Etappe 06 Hemma Pilgerweg St. Lambrecht-Metnitz (RSAT23).gpx"


def replacement_json(original, stage, replaced_at):
    """Keep the existing endpoint identities and metadata; replace the track."""
    if not isinstance(original, dict):
        raise CommandError("The itinerary JSON must be an object.")
    data = copy.deepcopy(original)
    points = data.get("points")
    segments = data.get("segments")
    if (
        not isinstance(points, list)
        or len(points) != 2
        or any(not isinstance(p, dict) or p.get("type") != "waypoint" for p in points)
        or not isinstance(segments, list)
        or len(segments) != 1
        or not isinstance(segments[0], dict)
    ):
        raise CommandError(
            "Expected two endpoint waypoints and one segment. "
            "Refusing to discard existing stops or POI references."
        )
    for point, (lon, lat) in zip(points, (stage.coordinates[0], stage.coordinates[-1])):
        point.update(lat=lat, lng=lon, coordinates={"lat": lat, "lng": lon})

    segment = segments[0]
    segment.update(fromPoint=1, toPoint=2)
    # Replace the route object so stale duration/alternative-route data is removed.
    segment["selectedWalkingRoute"] = {
        "source": "hemma_replacement_gpx",
        "geometry": {"type": "LineString", "coordinates": stage.coordinates},
        "distanceMeters": round(line_distance_meters(stage.coordinates)),
    }
    source = data.setdefault("source", {})
    if not isinstance(source, dict):
        raise CommandError("Expected source metadata to be an object.")
    source["fingerprint"] = stage_fingerprint(stage)
    source["geometryReplacement"] = {
        "path": str(stage.path),
        "replacedAt": replaced_at.isoformat(),
        "trackPointCount": len(stage.coordinates),
    }
    return data


class Command(BaseCommand):
    help = "Replace Etappe 06 Hemma Pilgerweg geometry from GPX, backing up its existing JSON first."

    def add_arguments(self, parser):
        parser.add_argument(
            "--gpx", type=Path,
            default=settings.BASE_DIR.parent / "POI_data" / GPX_FILENAME,
        )
        parser.add_argument("--title-contains", default="Etappe 06 Hemma Pilgerweg")
        parser.add_argument(
            "--backup-dir", type=Path,
            default=settings.BASE_DIR.parent / "docker-data" / "geometry-backups",
        )
        parser.add_argument("--dry-run", action="store_true", help="Preview without writing a backup or database rows.")

    def handle(self, *args, **options):
        title = options["title_contains"].strip()
        if not title:
            raise CommandError("The title filter must not be empty.")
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
            matches = list(Itinerary.objects.select_for_update().filter(
                pk__in=ItineraryTranslation.objects.filter(title__icontains=title).values("itinerary_id")
            ))
            if len(matches) != 1:
                descriptions = "; ".join(f"{item.pk}: {item}" for item in matches) or "none"
                raise CommandError(f"Expected exactly one matching itinerary; found {len(matches)}: {descriptions}")
            itinerary = matches[0]
            now = timezone.now()
            updated_json = replacement_json(itinerary.itinerary_json, stage, now)
            distance = updated_json["segments"][0]["selectedWalkingRoute"]["distanceMeters"]
            self.stdout.write(f"Itinerary {itinerary.pk}: {itinerary}")
            self.stdout.write(f"GPX: {path}\nTrack points: {len(stage.coordinates)}; distance: {distance / 1000:.2f} km")
            self.stdout.write(f"Publication state: {'public' if itinerary.enabled else 'draft'} (preserved)")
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
