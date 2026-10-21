"""Import the AEVF SmartWays workbook without relying on Excel row numbers."""

import hashlib
import math
from collections import Counter
from pathlib import Path
from zipfile import BadZipFile

from django.conf import settings
from django.contrib.gis.geos import Point
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.core.validators import URLValidator, validate_email
from django.db import connection, transaction
from django.utils.text import slugify

from pois.management.commands.import_rurallure_dump import (
    CountryBoundaryLookup,
    normalized_category_key,
)
from pois.models import Category, CategoryTranslation, CountryBoundary, POI, POITranslation, language_code_validator


HEADERS = (
    "Latitude*", "Longitude*", "Language*", "Category*", "Title* (50-65)",
    "Description (max 1000)*", "Phone", "Fax", "Email", "Website",
)


def text_value(value):
    return "" if value is None else str(value).strip()


def contact_value(value):
    value = text_value(value)
    return "" if value in {"*", "-", "N/A", "n/a"} else value


def coordinate(value, limit):
    number = float(text_value(value).replace(",", "."))
    if not math.isfinite(number) or not -limit <= number <= limit:
        raise ValueError(f"coordinate must be between {-limit} and {limit}")
    return number


def language_code(value):
    parts = value.split("-", 1)
    normalized = parts[0].lower()
    if len(parts) == 2:
        normalized += "-" + parts[1].upper()
    language_code_validator(normalized)
    return normalized


def source_key(latitude, longitude):
    # The workbook has no source ID. Exact coordinates identify its POIs across
    # row reordering, title corrections, and additional translation rows.
    coordinates = f"{latitude or 0.0!r},{longitude or 0.0!r}"
    return "aevf-" + hashlib.sha256(coordinates.encode()).hexdigest()[:24]


def read_pois(path):
    try:
        from openpyxl import load_workbook
    except ImportError as exc:
        raise CommandError("Install the project requirements (openpyxl is required).") from exc

    records = {}
    errors = []
    warnings = []
    try:
        workbook = load_workbook(path, read_only=True, data_only=True)
    except (OSError, ValueError, BadZipFile) as exc:
        raise CommandError(f"Cannot open workbook {path}: {exc}") from exc

    try:
        if "POIs" not in workbook.sheetnames:
            raise CommandError("Workbook is missing the POIs sheet.")
        rows = workbook["POIs"].iter_rows(values_only=True)
        header_found = False
        for row_number, row in enumerate(rows, 1):
            if not header_found:
                if tuple(text_value(v) for v in row[:10]) == HEADERS:
                    header_found = True
                continue
            cells = [text_value(v) for v in row[:10]]
            if not any(cells):
                continue
            cells += [""] * (10 - len(cells))
            lat, lon, language, categories, title, description, phone, fax, email, website = cells
            try:
                latitude = coordinate(lat, 90)
                longitude = coordinate(lon, 180)
                language = language_code(language)
                if not language:
                    raise ValueError("invalid language code")
                if not title or title == "..." or len(title) > 255:
                    raise ValueError("title must contain 1–255 characters and cannot be '...'")
                if not description:
                    raise ValueError("description is required")
                names = [name.strip() for name in categories.split(",") if name.strip()]
                if not names or any(len(name) > 255 or not slugify(name) for name in names):
                    raise ValueError("at least one valid category is required")
                phone, email, website = map(contact_value, (phone, email, website))
                if len(phone) > 50 or len(email) > 254 or len(website) > 200:
                    raise ValueError("phone, email, or website exceeds its database field length")
                if email:
                    validate_email(email)
                if website:
                    URLValidator(schemes=["http", "https"])(website)
                key = source_key(latitude, longitude)
                record = records.setdefault(key, {
                    "location": Point(longitude, latitude, srid=4326),
                    "translations": {}, "categories": {}, "phone": "", "email": "", "website": "",
                })
                translation = {"title": title, "description": description}
                previous = record["translations"].get(language)
                if previous is not None and previous != translation:
                    raise ValueError(f"conflicting {language} rows at the same coordinates")
                record["translations"][language] = translation
                for name in names:
                    record["categories"].setdefault(normalized_category_key(name), name)
                for field, value in (("phone", phone), ("email", email), ("website", website)):
                    if value and record[field] and value != record[field]:
                        raise ValueError(f"conflicting {field} values at the same coordinates")
                    if value:
                        record[field] = value
                if contact_value(fax):
                    warnings.append(f"POIs row {row_number}: fax ignored (no destination field).")
            except (ValueError, TypeError, ValidationError) as exc:
                errors.append(f"POIs row {row_number}: {exc}")
        if not header_found:
            raise CommandError("POIs sheet does not contain the expected AEVF column headers.")
        # This command imports POI data only. Never silently discard image data
        # if a later version of the workbook supplies it.
        if "Images" in workbook.sheetnames:
            for row in workbook["Images"].iter_rows(min_row=4, max_col=4, values_only=True):
                if any(text_value(value) for value in row):
                    warnings.append("Images sheet contains data; image import is not supported by this command.")
                    break
    finally:
        workbook.close()
    if errors:
        raise CommandError("Workbook validation failed; nothing imported:\n" + "\n".join(errors))
    if not records:
        raise CommandError("POIs sheet contains no POIs.")
    return records, warnings


class Command(BaseCommand):
    help = "Import POIs, translations, and used categories from AEVF_SmartWays_POIs.xlsx."

    def add_arguments(self, parser):
        parser.add_argument(
            "workbook_path", nargs="?",
            default=str(settings.BASE_DIR.parent / "POI_data" / "AEVF_SmartWays_POIs.xlsx"),
        )
        parser.add_argument("--dry-run", action="store_true", help="Validate and preview without database writes.")
        parser.add_argument("--draft", action="store_true", help="Create new POIs as drafts rather than public.")
        countries = parser.add_mutually_exclusive_group()
        countries.add_argument("--country-boundaries", help="Use this ADM0 GeoJSON instead of database boundaries.")
        countries.add_argument("--skip-country-annotation", action="store_true")

    def handle(self, *args, **options):
        path = Path(options["workbook_path"]).expanduser().resolve()
        records, warnings = read_pois(path)
        for warning in warnings:
            self.stderr.write(self.style.WARNING(warning))

        lookup = None
        use_database_boundaries = False
        if options["country_boundaries"]:
            boundaries = Path(options["country_boundaries"]).expanduser().resolve()
            try:
                lookup = CountryBoundaryLookup.from_geojson(boundaries, {})
            except (OSError, ValueError) as exc:
                raise CommandError(f"Cannot read country boundaries: {exc}") from exc
        elif not options["skip_country_annotation"]:
            boundary_table_exists = CountryBoundary._meta.db_table in connection.introspection.table_names()
            if not boundary_table_exists:
                self.stderr.write(self.style.WARNING(
                    "Country boundary table is missing. Run 'python manage.py migrate' to apply "
                    "pois.0015_countryboundary. Continuing without country annotation; "
                    "new country codes will remain blank."
                ))
            else:
                use_database_boundaries = CountryBoundary.objects.exists()
            if boundary_table_exists and not use_database_boundaries:
                self.stderr.write(self.style.WARNING(
                    "No database country boundaries found; country codes will remain blank for new POIs. "
                    "Use import_country_boundaries or --country-boundaries to annotate countries."
                ))

        counts = Counter()
        # Planning is read-only, including for dry runs. All writes below use
        # one transaction, so any unexpected error rolls the whole import back.
        with transaction.atomic():
            source_translations = POITranslation.objects.filter(slug__in=records).select_related("poi")
            existing = {}
            for translation in source_translations:
                key = translation.slug
                if key in existing and existing[key].pk != translation.poi_id:
                    raise CommandError(f"Source key {key} belongs to multiple POIs; resolve before importing.")
                existing[key] = translation.poi

            categories_by_name = {}
            categories_by_slug = {category.slug: category for category in Category.objects.all()}
            for category in categories_by_slug.values():
                categories_by_name.setdefault(normalized_category_key(category.slug), {})[category.pk] = category
            for translation in CategoryTranslation.objects.select_related("category"):
                categories_by_name.setdefault(normalized_category_key(translation.name), {})[
                    translation.category_id
                ] = translation.category

            category_plan = {}
            planned_slugs = set(categories_by_slug)
            for record in records.values():
                for name_key, name in record["categories"].items():
                    if name_key in category_plan:
                        continue
                    matches = categories_by_name.get(name_key, {})
                    if len(matches) > 1:
                        raise CommandError(f"Category {name!r} matches multiple existing categories.")
                    category = next(iter(matches.values()), None)
                    slug = slugify(name)[:120].rstrip("-")
                    if category is None and slug in planned_slugs:
                        raise CommandError(f"Category slug collision for {name!r}: {slug}")
                    category_plan[name_key] = [category, slug, name]
                    planned_slugs.add(slug)
                    counts["categories_reused" if category else "categories_created"] += 1

            for key, record in records.items():
                counts["pois_updated" if key in existing else "pois_created"] += 1
                counts["translations"] += len(record["translations"])
                if lookup:
                    record["country_code"] = lookup.country_code_for_point(record["location"])
                elif use_database_boundaries:
                    record["country_code"] = CountryBoundary.objects.filter(
                        geometry__covers=record["location"],
                    ).values_list("country_code", flat=True).first() or ""
                else:
                    record["country_code"] = ""
                if not record["country_code"]:
                    counts["pois_without_country"] += 1

            if not options["dry_run"]:
                for plan in category_plan.values():
                    category, slug, name = plan
                    if category is None:
                        category = Category.objects.create(slug=slug)
                        CategoryTranslation.objects.create(category=category, language_code="en", name=name)
                        plan[0] = category
                for key, record in records.items():
                    poi = existing.get(key)
                    if poi is None:
                        poi = POI(enabled=not options["draft"])
                    poi.location = record["location"]
                    if record["country_code"]:
                        poi.country_code = record["country_code"]
                    for field in ("phone", "email", "website"):
                        setattr(poi, field, record[field])
                    poi.save()
                    # Preserve categories and languages added manually since a
                    # previous import. Workbook translations replace their text.
                    poi.categories.add(*(category_plan[name][0] for name in record["categories"]))
                    reference = "en" if "en" in record["translations"] else next(iter(record["translations"]))
                    poi.translations.filter(is_reference=True).update(is_reference=False)
                    for language, translation in record["translations"].items():
                        POITranslation.objects.update_or_create(
                            poi=poi, language_code=language,
                            defaults={**translation, "slug": key, "is_reference": language == reference},
                        )

        self.stdout.write(f"Workbook: {path}")
        self.stdout.write(f"POIs: {len(records)}; translations: {counts['translations']}")
        self.stdout.write(f"POIs to create: {counts['pois_created']}; POIs to update: {counts['pois_updated']}")
        self.stdout.write(
            f"Categories to create: {counts['categories_created']}; categories reused: {counts['categories_reused']}"
        )
        self.stdout.write(f"POIs without a derived country code: {counts['pois_without_country']}")
        self.stdout.write(self.style.SUCCESS(
            "Dry run complete. No database changes made." if options["dry_run"] else "AEVF POI import complete."
        ))
