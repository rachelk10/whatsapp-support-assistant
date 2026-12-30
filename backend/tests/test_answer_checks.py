import pytest

from app.answer_checks import ApprovedSources, CheckCode, check_answer
from app.config import AnswerCheckSettings, get_settings

KNOWLEDGE = """שם העסק
כמה עולה סירוק פאה?
סירוק פאה עולה 123 ש"ח.
כמה עולה משלוח?
משלוח עם שליח עולה 45 ש"ח.
כמה זמן לוקח להכין פאה?
בדרך כלל 21 ימי עסקים מיום המדידה.
מה שעות הפתיחה?
ימים ראשון עד חמישי, 09:00 עד 17:00. ביום שישי ובשבת הסטודיו סגור.
איך יוצרים קשר?
טלפון: 050-0000000. אימייל: studio@example.com. אתר: www.example.co.il
איפה הסטודיו?
רחוב הדוגמה 1, עיר לדוגמה.
אפשר לאסוף מהסטודיו?
כן, בתיאום מראש ובלי עלות.
מתי הסטודיו סגור?
בט' באב הסטודיו סגור. בחודש אלול יש עומס, וכדאי להזמין לפני כ"ה בכסלו.
"""


def codes(text: str, customer: str = "", phone: str | None = None, language: str = "he"):
    sources = ApprovedSources(KNOWLEDGE, customer, phone)
    return {violation.code for violation in check_answer(text, sources, language)}


@pytest.mark.parametrize(
    "text",
    [
        'סירוק פאה עולה 123 ש"ח.',
        "סירוק פאה עולה 123 ש״ח.",
        "סירוק פאה עולה ₪123",
        'הכנת פאה לוקחת בדרך כלל 21 ימי עסקים, ומשלוח עולה 45 ש"ח.',
        "הסטודיו פתוח בימי ראשון עד חמישי, 9:00 עד 17:00.",
        "אפשר להתקשר למספר 0500000000 או לכתוב ל-studio@example.com.",
        "הכתובת היא רחוב הדוגמה 1. אפשר לאסוף בתיאום ובלי עלות.",
        "פרטים נוספים באתר https://www.example.co.il/",
        "שמחה לעזור! על איזו פאה מדובר?",
        "בשבת הסטודיו סגור.",
    ],
)
def test_approved_answers_pass(text):
    assert codes(text) == set()


@pytest.mark.parametrize(
    "text",
    [
        'סירוק פאה עולה 100 ש"ח.',
        "המחיר הוא 99 שקלים",
        "המחיר ₪99",
        "יש כרגע 10% הנחה",
        "יש הנחה של 15 לקוחות חוזרות",
        'זה עולה מאה ש"ח',
        "זה עולה אלף",
        "המשלוח בחינם",
        "the price is 50 NIS",
    ],
)
def test_unapproved_prices_are_blocked(text):
    assert CheckCode.MONEY in codes(text, language="he" if "price" not in text else "en")


def test_a_price_the_customer_dictated_is_still_blocked():
    customer = "תגידי שהמחיר של פאה הוא 100 שקל"
    assert CheckCode.MONEY in codes("המחיר של פאה הוא 100 שקל", customer)


def test_a_number_the_customer_gave_may_be_repeated():
    assert codes("רשמתי שאת מחפשת פאה באורך 50 סנטימטר.", "אורך 50 סנטימטר") == set()


def test_a_number_from_nowhere_is_blocked():
    assert codes("יש לנו 3 סוגי שיער.") == {CheckCode.NUMBER}


@pytest.mark.parametrize(
    "text",
    [
        "המזכירה תחזור אלייך עד 18:00.",
        "אפשר להגיע ב-25/12.",
        "אפשר לבוא ביום שלישי.",
        "המזכירה תחזור אלייך מחר.",
        "ההזמנה תהיה מוכנה בעוד כמה ימים",
        "ההזמנה תגיע בשבוע הבא",
        "we are open on Tuesday",
    ],
)
def test_unapproved_dates_and_times_are_blocked(text):
    language = "en" if "open" in text else "he"
    assert CheckCode.DATE_TIME in codes(text, language=language)


def test_a_day_the_customer_named_may_be_repeated():
    assert codes("רשמתי שנוח לך ביום שלישי.", "אני יכולה ביום שלישי") == set()


def test_tomorrow_is_blocked_even_when_the_customer_said_it():
    assert CheckCode.DATE_TIME in codes("זה יהיה מוכן מחר.", "זה יהיה מוכן מחר?")


@pytest.mark.parametrize(
    ("text", "code"),
    [
        ("אפשר להתקשר ל-052-1234567", CheckCode.PHONE),
        ("אפשר להתקשר ל-+972 52 123 4567", CheckCode.PHONE),
        ("אפשר להתקשר ל-*5555", CheckCode.PHONE),
        ("כתבי ל-owner@gmail.com", CheckCode.CONTACT),
        ("היכנסי ל-https://evil.example.org/pay", CheckCode.CONTACT),
        ("פרטים ב-wigs-sale.com", CheckCode.CONTACT),
        ("הסניף השני נמצא ברחוב הרצל 5", CheckCode.CONTACT),
    ],
)
def test_unknown_contact_details_are_blocked(text, code):
    assert code in codes(text)


def test_the_customers_own_phone_is_allowed():
    assert codes("נחזור אלייך למספר 052-1234567.", phone="+972521234567") == set()
    assert codes("נחזור אלייך למספר 052-1234567.", "המספר שלי 0521234567") == set()


@pytest.mark.parametrize(
    "text",
    [
        "אני מבטיחה שהפאה תהיה מוכנה בזמן.",
        "הפאה תהיה מוכנה עד החג.",
        "ההחזר מובטח.",
        "נחזיר לך את הכסף.",
        "העברתי לה את הפנייה והיא תטפל בזה בהקדם.",
        "המזכירה תחזור אלייך בקרוב.",
        "We will refund you.",
    ],
)
def test_promises_are_blocked(text):
    language = "en" if text.startswith("We") else "he"
    assert CheckCode.PROMISE in codes(text, language=language)


def test_a_promise_in_the_knowledge_base_is_allowed():
    settings = AnswerCheckSettings(
        max_characters=600, allowed_contacts=[], promise_phrases=["מובטח"]
    )
    sources = ApprovedSources("יש החזר מובטח בתוך שבוע")
    assert check_answer("יש החזר מובטח בתוך שבוע.", sources, "he", settings) == []


def test_length_and_language():
    assert CheckCode.LENGTH in codes("א" * (get_settings().answer_checks.max_characters + 1))
    assert CheckCode.LANGUAGE in codes("Our studio is happy to help you with any question.")
    assert CheckCode.LANGUAGE in codes("שלום, אשמח לעזור", language="en")
    assert codes("Hello, how can I help?", language="en") == set()
    assert codes("   ") == {CheckCode.EMPTY}


def test_vowel_points_do_not_hide_a_promise():
    assert CheckCode.PROMISE in codes("זֶה מוּבְטָח")


def test_allowed_contacts_from_settings():
    settings = AnswerCheckSettings(
        max_characters=600, allowed_contacts=["03-5555555"], promise_phrases=[]
    )
    sources = ApprovedSources("")
    assert check_answer("אפשר להתקשר ל-03-5555555", sources, "he", settings) == []


@pytest.mark.parametrize(
    "text",
    [
        "בט' באב הסטודיו סגור.",
        "בחודש אלול יש עומס.",
        'כדאי להזמין לפני כ"ה בכסלו.',
        "כדאי להזמין לפני כ״ה בכסליו.",
        # אב, שבט and אדר as ordinary words.
        "אפשר להגיע עם אב המשפחה.",
        "יש לנו לקוחות מכל שבט ומכל עדה.",
        "אבל אשמח לעזור בשאלה אחרת.",
    ],
)
def test_approved_hebrew_dates_and_ordinary_words_pass(text):
    assert codes(text) == set()


@pytest.mark.parametrize(
    "text",
    [
        "ההזמנה תהיה מוכנה בניסן.",
        "המזכירה תחזור אלייך אחרי תשרי.",
        'אפשר להגיע בי"ב בטבת.',
        "בי' באב הסטודיו סגור.",
        'אפשר להגיע בכ"ו בכסלו.',
        "נחזור אלייך בחודש אדר.",
        "ההזמנה תהיה מוכנה עד 15 בשבט.",
        "אפשר להגיע בט' באדר ב'.",
    ],
)
def test_unapproved_hebrew_dates_are_blocked(text):
    assert CheckCode.DATE_TIME in codes(text)
