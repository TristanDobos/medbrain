"""Daily DASTA 4 exports of medication orders. Names and NIS patient IDs are ignored."""

import xml.etree.ElementTree as ET
from datetime import datetime

from app.normalize import normalize_sukl, parse_iso_utc, pseudonymize, redact
from app.records import OrderRecord, ParsedMessage

NS = {"d": "urn:cz-mzcr:ns:dasta:ds4:ds_dasta"}


def parse(payload: bytes, received_at: datetime, key: bytes) -> ParsedMessage:
    root = ET.fromstring(payload)
    records = []
    for patient in root.iterfind("d:is/d:ip", NS):
        pseudonym = pseudonymize(patient.get("rodcis"), key)
        for order in patient.iterfind("d:ordinace", NS):
            records.append(_order(order, pseudonym))
    return ParsedMessage(
        message_id=root.get("id_soubor"),
        records=records,
        exported_at=parse_iso_utc(root.get("dat_vb")),
    )


def _order(order: ET.Element, pseudonym: str) -> OrderRecord:
    def text(tag: str, required: bool = True) -> str:
        value = (order.findtext(f"d:{tag}", "", NS) or "").strip()
        if required and not value:
            raise ValueError(f"order is missing {tag}")
        return value

    order_id, status = order.get("id"), order.get("stav")
    if not order_id or status not in ("platna", "ukoncena"):
        raise ValueError("order has no id or an unknown status")
    valid_to = text("platnost_do", required=False)
    return OrderRecord(
        order_id=order_id,
        version=int(order.get("verze")),
        pseudonym=pseudonym,
        status=status,
        sukl_code=normalize_sukl(text("kod_sukl")),
        drug_name=text("nazev"),
        # Free text, so it can hold identifiers.
        dosage=redact(text("davkovani")),
        route=text("cesta"),
        valid_from=parse_iso_utc(text("platnost_od")),
        valid_to=parse_iso_utc(valid_to) if valid_to else None,
        recorded_at=parse_iso_utc(text("zapsano")),
    )
