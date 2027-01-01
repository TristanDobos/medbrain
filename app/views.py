"""Which state of each order and administration applies, according to source rules.

The same SQL serves the "current" views and the queries about past knowledge.
"""

from sqlalchemy import Engine, text


def latest_orders(condition: str = "true") -> str:
    """Highest version wins; within a version, the latest export."""
    return f"""
        SELECT DISTINCT ON (o.order_id) o.*
        FROM medication_orders o
        JOIN source_messages s ON s.id = o.source_message_id
        WHERE {condition}
        ORDER BY o.order_id, o.version DESC, o.exported_at DESC, s.received_at DESC, s.source_ref
    """


def latest_administrations(condition: str = "true") -> str:
    """FHIR is ordered by version. HL7 is ordered by lifecycle (add, update, delete)
    first, so that a repeated local hour cannot reorder a correction.
    `voided` rows must not be counted as given doses.
    """
    return f"""
        SELECT DISTINCT ON (a.source_system, a.administration_id)
            a.*,
            COALESCE(a.action = 'D', false) OR a.status = 'entered-in-error' AS voided
        FROM medication_administrations a
        JOIN source_messages s ON s.id = a.source_message_id
        WHERE {condition}
        ORDER BY a.source_system, a.administration_id,
            a.source_version DESC NULLS LAST,
            CASE a.action WHEN 'D' THEN 2 WHEN 'U' THEN 1 ELSE 0 END DESC,
            a.source_updated_at DESC NULLS LAST,
            s.received_at DESC,
            a.fingerprint
    """


VIEWS = {
    "current_medication_orders": latest_orders(),
    "current_medication_administrations": latest_administrations(),
}


def create_views(engine: Engine) -> None:
    with engine.begin() as connection:
        for name, query in VIEWS.items():
            connection.execute(text(f"CREATE OR REPLACE VIEW {name} AS {query}"))


def drop_views(engine: Engine) -> None:
    with engine.begin() as connection:
        for name in VIEWS:
            connection.execute(text(f"DROP VIEW IF EXISTS {name}"))
