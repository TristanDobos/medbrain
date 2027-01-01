"""Views that give the current state of each order and administration."""

from sqlalchemy import Engine, text

VIEWS = {
    "current_medication_orders": """
        SELECT DISTINCT ON (order_id) *
        FROM medication_orders
        ORDER BY order_id, version DESC, last_exported_at DESC, fingerprint
    """,
    # FHIR is ordered by version. HL7 is ordered by lifecycle (add, update, delete)
    # first, so that a repeated local hour cannot reorder a correction.
    # `voided` rows must not be counted as given doses.
    "current_medication_administrations": """
        SELECT DISTINCT ON (a.source_system, a.administration_id)
            a.*,
            COALESCE(a.action = 'D', false) OR a.status = 'entered-in-error' AS voided
        FROM medication_administrations a
        JOIN source_messages s ON s.id = a.source_message_id
        ORDER BY a.source_system, a.administration_id,
            a.source_version DESC NULLS LAST,
            CASE a.action WHEN 'D' THEN 2 WHEN 'U' THEN 1 ELSE 0 END DESC,
            a.source_updated_at DESC NULLS LAST,
            s.received_at DESC,
            a.fingerprint
    """,
}


def create_views(engine: Engine) -> None:
    with engine.begin() as connection:
        for name, query in VIEWS.items():
            connection.execute(text(f"CREATE OR REPLACE VIEW {name} AS {query}"))


def drop_views(engine: Engine) -> None:
    with engine.begin() as connection:
        for name in VIEWS:
            connection.execute(text(f"DROP VIEW IF EXISTS {name}"))
