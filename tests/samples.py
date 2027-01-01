"""Small made-up source files for the tests."""

import json

KEY = b"test-key-test-key-test-key-test-key"


def hl7(message_id="M1", sent="20261024081200", at="20261024080500", action="A",
        box="BOX-1", birth_number="000101/0009", code="94114", dose="5") -> bytes:
    return "\r".join([
        f"MSH|^~\\&|BOX|A|MEDBRAIN|FN|{sent}||RAS^O17^RAS_O17|{message_id}|P|2.5",
        f"PID|||{birth_number}^^^RC||TEST^PERSON",
        f"ORC|RE|ORD-1|{box}",
        f"RXA|0|1|{at}|{at}|{code}^DRUG^SUKL|{dose}|mg|||||||||||||CP|{action}",
    ]).encode()


def fhir(version="1", status="completed", birth_number="000101 / 0009", note=None,
         dose="0.005", at="2026-10-24T06:07:00Z") -> bytes:
    resource = {
        "resourceType": "MedicationAdministration",
        "id": "ma-1",
        "meta": {"versionId": version, "lastUpdated": f"2026-10-24T09:4{version}:00+02:00"},
        "status": status,
        "medicationCodeableConcept": {
            "coding": [{"system": "https://example.cz/kod-sukl", "code": "94114"}]
        },
        "subject": {
            "identifier": {"system": "https://example.cz/rodne-cislo", "value": birth_number}
        },
        "effectiveDateTime": at,
        "dosage": {"dose": {"value": float(dose), "unit": "g", "code": "g"}},
    }
    if note:
        resource["note"] = [{"text": note}]
    return json.dumps(resource).encode()


def dasta(exported="2026-10-24T23:00:00+02:00", status="platna", version="1") -> bytes:
    return f"""<dasta xmlns="urn:cz-mzcr:ns:dasta:ds4:ds_dasta" id_soubor="X" dat_vb="{exported}">
      <is icz="1"><ip id_pac="P" rodcis="0001010009"><jmeno>Test</jmeno><prijmeni>Person</prijmeni>
        <ordinace id="ORD-1" verze="{version}" stav="{status}">
          <kod_sukl>0094114</kod_sukl><nazev>DRUG</nazev><davkovani>1-0-0-0</davkovani>
          <cesta>p.o.</cesta><platnost_od>2026-10-20T08:00:00+02:00</platnost_od><platnost_do/>
          <zapsano>2026-10-20T03:00:00+02:00</zapsano>
        </ordinace></ip></is></dasta>""".encode()
