"""One parser per source format: (payload, received_at, key) -> ParsedMessage."""

from app.adapters import dasta, fhir, hl7

ADAPTERS = {"dasta": dasta.parse, "hl7": hl7.parse, "fhir": fhir.parse}
