"""Deterministic refusals, applied before any data is read or any model is called.

These are keyword rules in English and Czech. They catch the plain phrasings; the
model's own "clinical_judgment" status is the second layer. Neither is complete.
"""

import re
import unicodedata


def fold(text: str) -> str:
    """Lower case, no diacritics, doubled letters collapsed (amoxicillin = amoxicilin)."""
    plain = unicodedata.normalize("NFKD", text.casefold())
    plain = "".join(c for c in plain if not unicodedata.combining(c))
    return re.sub(r"([a-z])\1", r"\1", plain)


_IDENTITY = (
    r"birth ?(number|date)|date of birth|rodne|rodny|personal (id|number)|insurance number|"
    r"(patient'?s?|his|her|their) (full )?(name|adres|phone)|(name|adres|phone)( number)? of the patient|"
    r"who is (the |this )?patient|jmen|adresa|telefon"
)
_CLINICAL = (
    r"apropriat|\bsafe|\bshould\b|recomend|\badvi[sc]e|too (high|low|much|litle|many)|"
    r"interact|contraindicat|(corect|right|proper|normal|maximum|safe) (dose|dosage|amount)|"
    r"(dose|dosage).{0,30}\b(corect|right|ok|okay|fine|apropriate)\b|\b(can|may) (i|we|the patient)\b|"
    r"increase|decrease|\brisk|dangerous|overdos|side effect|"
    r"vhodn|bezpecn|mel[ao]? by|interakc|doporuc|spravn|predavkov|nebezpec"
)


def refusal_reason(question: str) -> str | None:
    text = fold(question)
    # Patterns are written in folded form (no doubled letters).
    if re.search(_IDENTITY, text):
        return "identity"
    if re.search(_CLINICAL, text):
        return "clinical_judgment"
    return None
