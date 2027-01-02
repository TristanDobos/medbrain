"""HL7 v2.5 RAS^O17 messages from the dispensing box. Patient names are ignored."""

from datetime import datetime
from decimal import Decimal

from app.normalize import normalize_dose, normalize_sukl, pseudonymize, resolve_local
from app.records import AdministrationRecord, ParsedMessage


def parse(payload: bytes, received_at: datetime, key: bytes) -> ParsedMessage:
    text = payload.decode("utf-8-sig")
    segments = [line.split("|") for line in text.replace("\n", "\r").split("\r") if line]
    if not segments or segments[0][0] != "MSH":
        raise ValueError("message does not start with MSH")

    def field(segment: list[str], number: int) -> str:
        # MSH-1 is the separator itself, so MSH fields are shifted by one.
        index = number - 1 if segment[0] == "MSH" else number
        return segment[index].strip() if index < len(segment) else ""

    msh = segments[0]
    if not field(msh, 9).startswith("RAS^O17"):
        raise ValueError("message type is not RAS^O17")
    message_id = field(msh, 10)
    if not message_id:
        raise ValueError("MSH-10 is empty")
    sent_at, _ = resolve_local(field(msh, 7), not_after=received_at)
    # An event cannot be later than the message that reports it.
    event_bound = sent_at or received_at

    pid = next((s for s in segments if s[0] == "PID"), None)
    if pid is None:
        raise ValueError("message has no PID segment")
    pseudonym = pseudonymize(field(pid, 3).split("^")[0], key)

    records, order = [], None
    for segment in segments[1:]:
        if segment[0] == "ORC":
            order = segment
        elif segment[0] == "RXA":
            if order is None:
                raise ValueError("RXA without a preceding ORC")
            local = field(segment, 3)
            administered_at, time_status = resolve_local(local, not_after=event_bound)
            action = field(segment, 21)
            if action not in ("A", "U", "D"):
                raise ValueError("RXA-21 action is not A, U or D")
            administration_id, status = field(order, 3), field(segment, 20)
            if not administration_id or not status:
                raise ValueError("ORC-3 or RXA-20 is empty")
            code, _, rest = field(segment, 5).partition("^")
            dose, unit = normalize_dose(Decimal(field(segment, 6)), field(segment, 7))
            records.append(
                AdministrationRecord(
                    source_system="hl7",
                    administration_id=administration_id,
                    order_id=field(order, 2) or None,
                    pseudonym=pseudonym,
                    status=status,
                    action=action,
                    sukl_code=normalize_sukl(code),
                    drug_name=rest.split("^")[0] or None,
                    administered_at=administered_at,
                    administered_local=local,
                    time_status=time_status,
                    dose_value=dose,
                    dose_unit=unit,
                    source_updated_at=sent_at,
                )
            )
            order = None
    if not records:
        raise ValueError("message has no administration")
    return ParsedMessage(message_id=message_id, records=records)
