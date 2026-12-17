"""The rules a new customer has to meet. The Python twin of CustomerValidator.java from day 9.

No Camunda types here, so the rules can be tested and reused on their own (day 18 will put them behind an API).

The answers are meant to be identical to the Java ones, message for message, so that either worker can serve the same
process. tests/java_validation_cases.json holds what the real Java class answered for a set of customers, and a test
compares these rules with it. Two places need care because Python's defaults differ from Java's:

* "blank": Python counts a few characters as white space that Java does not (no-break spaces and U+0085);
* the email pattern: Java's \\s is ASCII white space only, Python's is all Unicode white space unless told otherwise.

Error messages name the field and never repeat its value, so they can be stored and logged without copying personal
data around.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

# A deliberately loose shape check: something, one @, and a domain with at least one dot.
_EMAIL = re.compile(r"[^@\s]+@[^@\s.]+(\.[^@\s.]+)+", re.ASCII)

# White space for str.isspace() but not for Java's String.isBlank().
_NOT_BLANK_IN_JAVA = frozenset("\u0085   ")

# ISO 3166-1 alpha-2, as returned by Locale.getISOCountries() of the JDK (tools/java_validation_cases.py records it).
ISO_COUNTRIES = frozenset(
    """
    AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ BR BS BT BV BW BY BZ
    CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO
    FR GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE
    JM JO JP KE KG KH KI KM KN KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO
    MP MQ MR MS MT MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM PN PR PS PT PW
    PY QA RE RO RS RU RW SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV SX SY SZ TC TD TF TG TH TJ TK TL TM
    TN TO TR TT TV TW TZ UA UG UM US UY UZ VA VC VE VG VI VN VU WF WS YE YT ZA ZM ZW
    """.split()
)


def validate_customer(customer: Mapping[str, object]) -> list[str]:
    """Every rule the customer breaks, in a fixed order. An empty list means the customer passed."""
    errors: list[str] = []
    _text(customer, "customerId", errors)
    _text(customer, "name", errors)
    email = _text(customer, "email", errors)
    if email is not None and not _EMAIL.fullmatch(email):
        errors.append("email is not a valid address")
    country = _text(customer, "country", errors)
    if country is not None and country not in ISO_COUNTRIES:
        errors.append("country must be a two-letter ISO 3166 code in upper case")
    return errors


def _is_blank(text: str) -> bool:
    return all(char.isspace() and char not in _NOT_BLANK_IN_JAVA for char in text)


def _text(customer: Mapping[str, object], field: str, errors: list[str]) -> str | None:
    """The field as non-blank text, or None after recording why it is not."""
    value = customer.get(field)
    if value is not None and not isinstance(value, str):
        errors.append(f"{field} must be text")
        return None
    if value is None or _is_blank(value):
        errors.append(f"{field} is required")
        return None
    return value
