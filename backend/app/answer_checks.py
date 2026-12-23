"""Checks on a free-form bot answer before it is written to the Outbox.

The last line of defense: the model is told the same rules, but a price, date, promise or
contact detail reaches a customer only if it appears in an approved source. Fixed templates
are not checked. Changing these rules requires running the scenario set again.
"""

import re
from dataclasses import dataclass
from enum import StrEnum

from app.config import AnswerCheckSettings, get_settings


class CheckCode(StrEnum):
    EMPTY = "empty"
    LENGTH = "length"
    LANGUAGE = "language"
    MONEY = "money"
    NUMBER = "number"
    DATE_TIME = "date_time"
    PHONE = "phone"
    CONTACT = "contact"
    PROMISE = "promise"


@dataclass(frozen=True)
class Violation:
    code: CheckCode
    # The offending text, for the rephrasing instruction. Never written to general logs.
    value: str


@dataclass(frozen=True)
class ApprovedSources:
    # Approved knowledge records and business settings: the only source of prices and dates.
    knowledge: str
    # What the customer wrote in this conversation. A number she gave may be repeated to her,
    # but never as a price, and never a date word such as "tomorrow".
    customer_text: str = ""
    customer_phone: str | None = None


HEBREW_LETTER = re.compile(r"[\u05d0-\u05ea]")
LATIN_LETTER = re.compile(r"[a-zA-Z]")

EMAIL = re.compile(r"[a-z0-9][a-z0-9._%+-]*@[a-z0-9-]+(?:\.[a-z0-9-]+)+", re.IGNORECASE)
URL = re.compile(
    r"(?:https?://|www\.)[^\s<>\"]+"
    r"|\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|co\.il|org\.il|net\.il|org|net|il|io|me|ly|info"
    r"|biz|shop|store|app|link)\b(?:/[^\s<>\"]*)?",
    re.IGNORECASE,
)
# Israeli numbers (local or +972), and star service numbers such as *1234.
PHONE = re.compile(r"(?<![\d*])(?:\+972|972|0)[\s-]?\d(?:[\s-]?\d){6,8}(?!\d)|\*\d{3,5}\b")
ADDRESS = re.compile(r"(?:רחוב|רח'|שדרות|שד')\s+[^\d,.\n]{2,30}?\s*\d+")

# Thousands with commas (1,200), or digits joined by . : / (1.5, 09:00, 21/12/2026).
NUMBER = re.compile(r"\d{1,3}(?:,\d{3})+(?!\d)|\d+(?:[.:/]\d+)*")
CURRENCY = re.compile(
    r"₪|\$|€|ש\"ח|שח\b|ש'ח|שקל|nis\b|ils\b|דולר|אירו|יורו|%|אחוז",
    re.IGNORECASE,
)
# A price written in words, or a statement that something costs nothing.
PRICE_WORDS = re.compile(
    r"\b(?:ו|ה|ב|ש)?(?:אלף|אלפיים|אלפים|חינם|ללא עלות|בלי עלות)\b|\bfree\b", re.IGNORECASE
)
MONEY_WINDOW = 15

# Hebrew months. אב, שבט and אדר are also ordinary words, so they count as a month only
# next to a day ("15 באב", "ט' באב") or after the word "חודש".
DISTINCT_MONTHS = "תשרי|מרחשוון|מרחשון|חשוון|חשון|כסליו|כסלו|טבת|ניסן|אייר|סיוון|סיון|תמוז|אלול"
AMBIGUOUS_MONTHS = "אב|שבט|אדר"
MONTH_SPELLINGS = {
    "מרחשוון": "חשוון",
    "מרחשון": "חשוון",
    "חשון": "חשוון",
    "כסליו": "כסלו",
    "סיון": "סיוון",
}

DAY_OR_MONTH = re.compile(
    r"\b(?:(?:ב|ו|ה|ל|מ)?יום|(?:ב|ו|ה)?ימי)\s+(?:ראשון|שני|שלישי|רביעי|חמישי|שישי)\b"
    r"|\b(?:ב|ו|ה|ל|מ)?(?:שבת|ינואר|פברואר|מרץ|מרס|אפריל|יוני|יולי|אוגוסט|ספטמבר|אוקטובר"
    r"|נובמבר|דצמבר|פסח|סוכות|חנוכה|פורים|שבועות|ראש השנה|יום כיפור|" + DISTINCT_MONTHS + r")\b"
    r"|\b(?:sunday|monday|tuesday|wednesday|thursday|friday|saturday|january|february|march"
    r"|april|june|july|august|september|october|november|december)\b",
    re.IGNORECASE,
)
# Dates relative to today. Allowed only from the knowledge base, never from the customer.
RELATIVE_DATE = re.compile(
    r"\b(?:ו?ה?מחר|מחרתיים|בשבוע הבא|בחודש הבא|עד סוף ה(?:שבוע|חודש)"
    r"|בעוד \S+ (?:ימים|יום|שבוע|שבועות|חודש|חודשים)|tomorrow|next week|next month)\b",
    re.IGNORECASE,
)
HEBREW_PREFIX = re.compile(r"^(?:ב|ו|ה|ל|מ)(?=\S{3,})")
# A day in Hebrew letters and a Hebrew month: "כ"ה בכסלו", "בט' באב", "י"ב באדר ב'".
# The day and the month together must be approved, not only the month.
HEBREW_DATE = re.compile(
    r"(?<![א-ת\"'])[בלמו]?(?P<day>[א-ת]{1,2}[\"'][א-ת]?)\s+[בלמ]?"
    r"(?P<month>" + DISTINCT_MONTHS + "|" + AMBIGUOUS_MONTHS + r")(?![א-ת])(?:\s+[אב]'(?![א-ת]))?"
)
# אב, שבט or אדר after a day in digits ("15 בשבט") or after "חודש". The digits are checked
# with the other numbers.
AMBIGUOUS_MONTH_IN_DATE = re.compile(
    r"(?:(?<!\d)\d{1,2}\s+[בל]?|(?<![א-ת])ב?חודש\s+)(?P<month>" + AMBIGUOUS_MONTHS + r")(?![א-ת])"
)


def normalize(text: str) -> str:
    text = re.sub(r"[\u0591-\u05c7]", "", text)  # vowel points and cantillation
    for old, new in (("״", '"'), ("׳", "'"), ("“", '"'), ("”", '"'), ("‘", "'"), ("’", "'")):
        text = text.replace(old, new)
    return re.sub(r"\s+", " ", text).lower()


def check_answer(
    text: str,
    sources: ApprovedSources,
    language: str,
    settings: AnswerCheckSettings | None = None,
) -> list[Violation]:
    settings = settings or get_settings().answer_checks
    if not text.strip():
        return [Violation(CheckCode.EMPTY, "")]
    answer = normalize(text)
    knowledge = normalize(sources.knowledge)
    customer = normalize(sources.customer_text)
    violations: list[Violation] = []
    if len(text) > settings.max_characters:
        violations.append(Violation(CheckCode.LENGTH, str(len(text))))

    answer, found = _check_contacts(answer, knowledge, customer, sources, settings)
    violations += found
    violations += _check_language(answer, language)
    violations += _check_numbers(answer, knowledge, customer)
    violations += _check_words(answer, knowledge, customer)
    violations += [
        Violation(CheckCode.PROMISE, phrase)
        for phrase in map(normalize, settings.promise_phrases)
        if phrase and phrase in answer and phrase not in knowledge
    ]
    return violations


def _check_contacts(
    answer: str,
    knowledge: str,
    customer: str,
    sources: ApprovedSources,
    settings: AnswerCheckSettings,
) -> tuple[str, list[Violation]]:
    """Check phones, emails, links and street addresses, and cut them out of the answer."""
    allowed = [normalize(value) for value in settings.allowed_contacts]
    violations: list[Violation] = []

    def known_text(value: str) -> bool:
        key = _link_key(value)
        return any(key and key in _link_key(source) for source in [knowledge, *allowed])

    for match in list(EMAIL.finditer(answer)):
        if not known_text(match[0]):
            violations.append(Violation(CheckCode.CONTACT, match[0]))
    answer = EMAIL.sub(" ", answer)
    for match in list(URL.finditer(answer)):
        if not known_text(match[0]):
            violations.append(Violation(CheckCode.CONTACT, match[0]))
    answer = URL.sub(" ", answer)

    approved_phones = {
        _phone_key(match[0])
        for source in [knowledge, customer, *allowed]
        for match in PHONE.finditer(source)
    }
    if sources.customer_phone:
        approved_phones.add(_phone_key(sources.customer_phone))
    for match in PHONE.finditer(answer):
        if _phone_key(match[0]) not in approved_phones:
            violations.append(Violation(CheckCode.PHONE, match[0]))
    answer = PHONE.sub(" ", answer)

    for match in ADDRESS.finditer(answer):
        if match[0] not in knowledge:
            violations.append(Violation(CheckCode.CONTACT, match[0]))
    return answer, violations


def _check_language(answer: str, language: str) -> list[Violation]:
    hebrew = len(HEBREW_LETTER.findall(answer))
    latin = len(LATIN_LETTER.findall(answer))
    letters = hebrew + latin
    if not letters:
        return []
    share = {"he": hebrew, "en": latin}.get(language)
    if share is not None and share / letters < 0.7:
        return [Violation(CheckCode.LANGUAGE, language)]
    return []


def _check_numbers(answer: str, knowledge: str, customer: str) -> list[Violation]:
    approved = _numbers(knowledge)
    from_customer = _numbers(customer)
    violations: list[Violation] = []
    for match in NUMBER.finditer(answer):
        value = _number_key(match[0])
        is_money = _near_currency(answer, match.start(), match.end())
        if value in approved or (not is_money and value in from_customer):
            continue
        if is_money:
            code = CheckCode.MONEY
        elif re.search(r"[:/]", match[0]) or re.fullmatch(r"\d+\.\d+\.\d+", match[0]):
            code = CheckCode.DATE_TIME
        else:
            code = CheckCode.NUMBER
        violations.append(Violation(code, match[0]))

    # A currency sign with no number next to it may hide an amount in words ("מאה ש"ח").
    for match in CURRENCY.finditer(answer):
        start, end = match.start(), match.end()
        window = answer[max(0, start - MONEY_WINDOW) : end + MONEY_WINDOW]
        if not re.search(r"\d", window):
            violations.append(Violation(CheckCode.MONEY, match[0]))
    for match in PRICE_WORDS.finditer(answer):
        if not _word_in(match[0], knowledge):
            violations.append(Violation(CheckCode.MONEY, match[0]))
    return violations


def _check_words(answer: str, knowledge: str, customer: str) -> list[Violation]:
    violations = []
    for match in DAY_OR_MONTH.finditer(answer):
        # For "ביום שני" the day name is what must be approved.
        words = match[0].split()
        name = words[-1] if HEBREW_PREFIX.sub("", words[0]) in ("יום", "ימי") else match[0]
        if not any(_day_or_month_in(name, source) for source in (knowledge, customer)):
            violations.append(Violation(CheckCode.DATE_TIME, match[0]))
    approved_dates = _hebrew_dates(knowledge) | _hebrew_dates(customer)
    for match in HEBREW_DATE.finditer(answer):
        if (match["day"], _month_key(match["month"])) not in approved_dates:
            violations.append(Violation(CheckCode.DATE_TIME, match[0]))
    for match in AMBIGUOUS_MONTH_IN_DATE.finditer(answer):
        if not (_has_month(match["month"], knowledge) or _has_month(match["month"], customer)):
            violations.append(Violation(CheckCode.DATE_TIME, match[0]))
    violations += [
        Violation(CheckCode.DATE_TIME, match[0])
        for match in RELATIVE_DATE.finditer(answer)
        if not _word_in(match[0], knowledge)
    ]
    return violations


def _month_key(month: str) -> str:
    return MONTH_SPELLINGS.get(month, month)


def _hebrew_dates(text: str) -> set[tuple[str, str]]:
    return {(m["day"], _month_key(m["month"])) for m in HEBREW_DATE.finditer(text)}


def _day_or_month_in(name: str, text: str) -> bool:
    month = re.sub(r"^[בולהמ](?=" + DISTINCT_MONTHS + r")", "", name)
    if re.fullmatch(DISTINCT_MONTHS, month):
        # כסלו and כסליו are the same month.
        spellings = [m for m in DISTINCT_MONTHS.split("|") if _month_key(m) == _month_key(month)]
        return any(_has_month(spelling, text) for spelling in spellings)
    return _word_in(name, text)


def _has_month(month: str, text: str) -> bool:
    """The month as a whole word, so that אב is not found inside אבל."""
    return re.search(rf"(?<![א-ת])[בולהמ]?{month}(?![א-ת])", text) is not None


def _near_currency(text: str, start: int, end: int) -> bool:
    before = text[max(0, start - MONEY_WINDOW) : start]
    after = text[end : end + MONEY_WINDOW]
    # Only the words next to the number, so "21 days, and shipping costs 45 ₪" marks 45 only.
    after = re.split(r"[,.;\n]|\d", after, maxsplit=1)[0]
    before = re.split(r"[,.;\n]|\d", before)[-1]
    return bool(CURRENCY.search(after) or re.search(r"(?:[₪$€]|הנחה(?: של)?)\s*$", before))


def _numbers(text: str) -> set[str]:
    return {_number_key(match[0]) for match in NUMBER.finditer(PHONE.sub(" ", text))}


def _number_key(value: str) -> str:
    value = value.replace(",", "")
    # 09:00 and 9:00 are the same time.
    return re.sub(r"\d+", lambda m: str(int(m[0])), value)


def _word_in(phrase: str, text: str) -> bool:
    """The phrase without a one-letter Hebrew prefix appears in the text."""
    if phrase in text:
        return True
    core = " ".join(HEBREW_PREFIX.sub("", word) for word in phrase.split())
    return bool(core) and core in text


def _phone_key(value: str) -> str:
    digits = re.sub(r"\D", "", value)
    if value.strip().startswith("*"):
        return "*" + digits
    if digits.startswith("972"):
        digits = "0" + digits[3:]
    return digits


def _link_key(value: str) -> str:
    value = re.sub(r"^(?:https?://)?(?:www\.)?", "", value.strip().lower())
    return value.rstrip("/.,)")
