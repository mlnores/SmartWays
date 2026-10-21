# SmartWays: Level 1 readiness assessment

Assessed 21 October 2026 from local source code and the ECHOES provider requirements handbook. Status: preparation only; Level 1 has not been validated or assigned.

Source: https://echoes-eccch-technical.github.io/internal-documentation/engineering-handbook/Interoperability-requirements/provider-requirements/#level-1

The handbook is implementation guidance supporting D6.2. Confirm the final resource-specific applicability and evidence with the ECHOES integration contacts. Requirements apply to the resource being onboarded; this assessment does not certify the complete application or infrastructure.

## Proposed first resource

The public SmartWays routes, itineraries and POIs dataset, with its existing read-only distribution endpoints. The editorial application is a separate resource with its own assessment. Its management interfaces still need appropriate access controls if reachable from the same deployment.

Start with the public subset for which reuse rights can be established. Exclude drafts and assets with unconfirmed reuse permission. Excluding a file from a ZIP does not establish permission to redistribute its metadata or publish a media link: review the selected fields and distributions as well.

## Evidence and current gaps

| Requirement | Local evidence | Outstanding work / acceptance evidence |
|---|---|---|
| REQ-META-001: discovery metadata | `backend/eccch_export/services/jsonld.py` provides `dataset_jsonld()` and `/api/eccch/dataset.jsonld` | Complete the agreed discovery profile; confirm discovery/catalogue registration or acceptance with ECHOES. Archive the actual delivered metadata. |
| REQ-META-002: required fields, licence and reuse statement | Current dataset metadata has title, description, distribution links and counts; no dataset licence or reuse statement | Establish publisher, selected content, rights and reuse terms. Do not apply a blanket licence to mixed-source media. Check all fields against the agreed profile. |
| REQ-META-003: globally unique stable identifier | `services/identifiers.py` supports `SMARTWAYS_PUBLIC_BASE_URL`; otherwise it derives a request URL or localhost URL | Assign an enduring production identifier on a controlled domain or agreed PID service, document responsibility for persistence, and demonstrate stable use. Docker Compose currently does not pass `SMARTWAYS_PUBLIC_BASE_URL` to the backend. |
| SEC-01: HTTPS for externally reachable endpoints | Bundled Nginx listens on HTTP; Compose exposes frontend, backend and storage ports | Inspect the intended production boundary. Supply valid TLS and HTTP redirect/reject evidence; prevent access around that boundary. Local development configuration is not proof of production failure or success. |
| SEC-03: endpoint inventory and classification | URL definitions are available in `backend/config/urls.py`, `backend/pois/urls.py`, and `backend/eccch_export/urls.py` | Record actual deployed paths and classify public/restricted/internal. Check the implemented access policy, including alternate aliases and media URLs. |
| REQ-MON-001: responsible party and incident contact for a runtime service | No incident contact is declared by current dataset metadata | Provide the accountable organisation and a monitored support/incident channel; document operational ownership. |
| API baseline: service identification, media types, UTF-8 (REQ-API-001, 005, 006, where applicable) | Root endpoint identifies the backend; JSON-LD responses explicitly declare their media type and UTF-8 | Record service identity and test representative JSON-LD, GeoJSON and ZIP responses, including multilingual text, on the deployed service. |

## Concrete access issue to resolve

`backend/eccch_export/views.py` accepts `?include_drafts=true` on export views without checking authentication or permission there. No global login-required middleware is configured in the inspected Django settings. An external proxy could impose additional restrictions, but that has not been verified.

For the proposed public dataset resource, public access must remain restricted to public content even when query parameters are changed. If internal draft exports remain available over HTTP, protect them with an explicit permission check and test denial for unauthorised clients. Include linked route/itinerary metadata, translations, memberships and media in the review; filtering top-level records alone is insufficient evidence.

## Proposed endpoint classification to verify

| Surface | Intended classification |
|---|---|
| Dataset metadata and authorised public-content distributions | Public |
| Draft-inclusive exports | Restricted; never enabled just by a query flag |
| Editorial APIs, account operations and admin | Restricted; distinguish public login/CSRF entry points from authenticated operations |
| Database, backend bypass listeners, storage administration | Internal unless an explicitly justified access design says otherwise |
| Public media delivery | Public only for the selected assets and rights; verify actual storage policies |

These are target classifications, not assertions about the current deployed configuration.

## Completion criteria

1. Agree the resource scope and applicable requirements with ECHOES.
2. Supply the public identifier/base URL, publisher, rights and reuse statement, and responsible/support contact.
3. Complete metadata and endpoint inventory; verify public and restricted content boundaries locally.
4. Deploy through the agreed HTTPS boundary and verify all externally reachable paths.
5. Assemble dated metadata, identifier policy, access-test results, TLS evidence and contact information; retain the tested release identity for reproducibility.
6. Submit the evidence for the onboarding/validation process. Report Level 1 only once the applicable checks and validation are complete.

HDTO specialisation, KBMS publication, SHACL-based semantic conformance and automated cross-platform workflows remain later milestones. Restricted interfaces must still meet the applicable access-control requirements; a Level 1 target does not exempt them.

## Inputs still needed

- Production HTTPS URL and who will maintain its identifier/domain.
- Accountable publisher/organisation and monitored incident/support contact.
- Approved scope and reuse terms for route data, POI metadata, translations and media.
- Production hosting/proxy/network arrangement, including externally exposed ports.

No production endpoint was probed, and no application code, database content, licences, network settings or access policies were changed for this assessment.
