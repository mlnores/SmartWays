# SmartWays → HDTO: sample for review

Prepared 15 October 2026. This is a proposed mapping, not published data or an application change.

The sample uses the local HDTO v1.1 RDF specification at `HDTO-Heritage-Digital-Twin-Ontology-main/rdfs/HDT_v1.1.rdf`. JSON-LD is in [sample.jsonld](sample.jsonld). All `example.org` identifiers are placeholders. The `sw:` vocabulary contains proposed application terms, not HDTO terms.

## What is real and what is illustrative

POI titles, record IDs, route title, itinerary titles and stage memberships come from a read-only inspection of `backend/db.sqlite3`. This local database may differ from the running deployment. HDTO classifications, new identities and digital-twin relationships are proposals requiring review. The festival, its dates and the publication revision are fictional. No existing festival records were found locally.

The sample deliberately omits descriptions, coordinates, media and rights assertions to focus review on identity and relationships. These must be included and checked in the production profile. No heritage declaration, external identity match, responsible authority or media licence is inferred.

## 1. Heritage POI: Cathedral Basilica of St. George the Martyr

Source: POI **174553**, with Italian title **Basilica Cattedrale di S. Giorgio Martire**.

Proposed distinct identities:

| Resource | Proposed meaning | Type |
|---|---|---|
| `heritage/174553` | The physical cathedral building | `HC3 Tangible Heritage Entity` |
| `place/174553` | Its spatial location | `crm:E53 Place` |
| `record/poi/174553` | The SmartWays descriptive record | `crm:E31 Document` |
| `twin/174553` | The evolving SmartWays knowledge aggregation about the building | `HC2 Heritage Digital Twin` |
| `graph/174553/v1`, `v2` | Fixed versions of a set of assertions | `HC16 Heritage Proposition Set` |

The building has a location through `crm:P53_has_former_or_current_location`; the record documents the building through `crm:P70_documents`. The building has a twin through `HP1_has_digital_twin`. The current proposition set is linked from the twin through `HP33_contains`.

**Review:** Does this POI identify the building, the cathedral institution, a visitor destination, or several of these? The sample assumes the building. Confirm its heritage classification and the evidence for it; its title alone is not sufficient evidence. Separate institution/visitor-service resources can be added if the record covers them.

**Review:** Should SmartWays maintain its own twin, or contribute its proposition sets to a twin managed by another authority? This sample shows the first option. It does not imply that a second twin must be created when a suitable existing one is available.

## 2. Service POI: Hotel Orologio

Source: POI **174513**. The local Italian title is **Orologio**; the English title is **Watch**, while the descriptions identify Hotel Orologio. Titles are preserved as stored in the JSON-LD sample; the English translation needs editorial review.

Proposed representation: `service/174513`, typed `schema:Hotel`. No heritage classification or HDTO twin is proposed based solely on providing accommodation. A hotel could also occupy a heritage building, but that would require additional evidence and a separate decision.

**Review:** Is this distinction between heritage content and supporting visitor services appropriate? Should the English title be corrected in the operational application?

## 3. Route: Romea Strata Official

Source: route **157**. The sample includes its first two real memberships:

| Membership | Stage number | Itinerary | Stored title |
|---|---:|---|---|
| `stage/4515` | 1 | 2599 | RSEE01 - Tallinn > Saku |
| `stage/4516` | 2 | 2600 | RSEE02 - Saku > Hageri |

The route and itineraries are curated information objects (`crm:E73_Information_Object`), also typed with Schema.org trip terms. Each route-stage membership is a separate resource, holding its route, itinerary and stage number. The itinerary identity can therefore be reused in another route without inheriting the wrong stage number. JSON array order is not used to encode sequence; explicit stage numbers carry that meaning.

This route has more stages; the sample is a partial extract. Stored language tags are preserved, including `it` on the route and itinerary titles.

No assertion is made that the cathedral or hotel above belongs to this route. No historic heritage entity or twin is created automatically for the route. If the route represents a recognised cultural asset, introduce a separate heritage identity and link the curated route description to it after reviewing what that asset comprises.

**Review:** Is the distinction between the curated travel route and the historical cultural route appropriate? Are explicit, reusable stage memberships the intended publication model?

## 4. Festival and editions — entirely fictional

There are no festivals in the inspected local database. “Illustrative harvest celebration” demonstrates how the existing festival models could map.

| Application concept | Proposed representation |
|---|---|
| `Fest` describing a cultural tradition | `HC4 Intangible Heritage Entity`, subject to heritage review |
| 2025 edition that occurred | `crm:E5 Event`, linked from the tradition through `HP6_has_manifestation_event` |
| Occurrence dates | `crm:E52 Time-Span` linked with `crm:P4_has_time-span` |
| Cancelled 2026 edition | An information record with cancellation status; no occurred manifestation asserted |

The illustrative 2025 occurrence spans 20–21 September, expressed with an upper boundary at the start of 22 September UTC. These dates are fabricated. Production conversion must handle local time, incomplete dates and non-contiguous `FestDate` values rather than treating every date list as continuous activity.

**Review:** Do your festival records describe traditions or brands/series? Are editions explicitly confirmed as having occurred? A past date and `is_cancelled=False` alone do not prove occurrence. Planned editions need a planning representation until occurrence is confirmed.

## 5. What a publication revision would mean

The fictional revision demonstrates this pattern:

1. The twin previously contained `graph/174553/v1`.
2. A maintenance activity adds `graph/174553/v2` and removes v1 from the current aggregation.
3. The twin `HP33_contains` v2 and `HP34_contained` v1.
4. v2 `HP32_replaced` v1. Both versions remain retrievable.

The named graphs in `sample.jsonld` contain only small illustrative statements, not complete POI exports. The sample's review notes do not imply a real review has taken place. Proposed metadata is shown in the default graph; only the two version examples have named graph contents.

Production publication requires immutable stored versions, responsible authority, purpose, validity period, source references and publication provenance. `updated_at` alone is insufficient. The existing mutable database record is an input reference, not a substitute for an archived source snapshot. We must not invent historical editors, timestamps or scholarly studies from current records.

**Review:** Is a version created on each explicit publication the right granularity? Should a twin belong to each heritage entity, with route records linking to the entities they include?

## Decisions requested

Please mark each **agree / change / unsure**, with any correction:

1. Cathedral: separate building, location, descriptive record and twin; classify the building as tangible heritage after reviewing evidence.
2. Service POIs: retain hotels and similar amenities without automatically assigning heritage status.
3. Routes: publish reusable ordered memberships; distinguish a curated route description from any historical heritage entity it describes.
4. Festivals: distinguish tradition, occurred edition and cancelled/planned edition.
5. Publication: preserve immutable proposition sets and record which versions are current or superseded.
6. Ownership: SmartWays maintains its own scoped twins, or contributes graphs to externally managed twins — choose the preferred starting model.

After this review, implement the agreed subset as an HDTO export profile in `eccch_export`, with publication storage and profile validation. No application models or content have been changed for this review.

## Verification status

Verified source record IDs and the two route memberships against the local database; checked JSON syntax, local example references and all HDTO class/property names against the local v1.1 RDF file. This is not a SHACL-validated export or a claim of ECHOES ingestion compatibility. Those checks belong to the implementation step.
