"""Answer application questions without guessing.

Order per question: standard profile fields -> sensitive rules (profile only, never the AI)
-> answer bank -> AI draft from the CV (non-sensitive only) -> Action Center if required.
"""

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Literal

from pydantic import BaseModel, field_validator
from rapidfuzz import fuzz

from linkit_all.core.names import Lang, name_in, name_part

Kind = Literal[
    "text", "textarea", "email", "tel", "number", "url", "date",
    "select", "radio", "combobox", "yesno", "checkbox", "multi", "file",
]  # fmt: skip
CHOICE_KINDS = {"select", "radio", "combobox", "yesno"}


@dataclass
class Question:
    key: str  # this form's handle for the field (data-lk attribute or ATS field name)
    label: str
    kind: Kind
    required: bool = False
    options: list[str] = field(default_factory=list)
    name: str = ""  # html name/id, used to spot standard fields
    description: str = ""


class ApplicationAnswers(BaseModel):
    """Answers the user gives once in the setup wizard. Sensitive ones are used only from here."""

    name_other: str = ""  # your name in the other script; empty = core.names.translate
    city: str = ""
    country: str = ""
    current_company: str = ""
    current_title: str = ""
    linkedin: str = ""
    github: str = ""
    portfolio: str = ""
    years_experience: int | None = None
    notice_period: str = ""  # e.g. "1 month"
    heard_about: str = ""  # default for "How did you hear about us?"
    willing_to_relocate: bool | None = None
    # Sensitive (CLAUDE.md §2): never guessed. None/empty means "ask me in the Action Center".
    authorized_countries: list[str] = []
    needs_sponsorship: bool | None = None
    salary_expectation: str = ""  # as you would type it, e.g. "30000"
    salary_currency: str = ""
    gig_hourly_rate: float | None = None  # gigs: your rate per hour; none = proposals carry no bid
    gig_rate_currency: str = "USD"
    eeo_gender: str | None = None  # male | female | non_binary | decline
    eeo_race: str | None = (
        None  # asian | black | hispanic | white | middle_eastern | native | pacific | two_or_more | decline
    )
    eeo_hispanic: str | None = None  # yes | no | decline
    eeo_veteran: str | None = None  # not_veteran | veteran | decline
    eeo_disability: str | None = None  # no | yes | decline
    # More sensitive profile facts: empty/None = "Ask me" (Action Center); the AI never answers them.
    military_status: str | None = (
        None  # completed | postponed | exempted | not_applicable | decline
    )
    nationality: str = ""  # ISO2 or a name
    date_of_birth: str = ""  # ISO date, YYYY-MM-DD
    marital_status: str | None = None  # single | married | divorced | widowed | decline
    visa_countries: list[str] = []  # countries where you would need a visa to work
    acknowledge_privacy: bool | None = None  # privacy notices, data-processing consent
    acknowledge_legal: bool | None = None  # arbitration agreements, "I certify this is true"
    marketing_opt_in: bool = False  # SMS/WhatsApp messages, newsletters, talent pools

    @field_validator("date_of_birth")
    @classmethod
    def _dob(cls, v: str) -> str:
        v = v.strip()
        if v:
            date.fromisoformat(v)
        return v


@dataclass
class Context:
    full_name: str
    email: str
    phone: str
    location: str
    answers: ApplicationAnswers
    address: str = ""  # home address, from the profile
    postal_code: str = ""
    home_city: str = ""
    home_state: str = ""  # state, governorate or province
    home_country: str = ""  # ISO2
    job_location: str = ""
    job_source: str = ""  # where we found the job, for "how did you hear about us"
    resume_path: str = ""
    cover_letter_path: str = ""  # filled in when the form has a cover-letter field
    open_to_remote: bool = False  # the search also takes remote jobs


@dataclass
class Missing:
    question: Question
    reason: str
    sensitive: bool = False


_REASON_CODES: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"^(?P<what>[^:]+?):? (?:country unknown or )?not set in your profile$"), "not_in_profile"),
    (re.compile(r"^(?P<what>salary expectation) needed$"), "not_in_profile"),
    (re.compile(r"^(?P<what>.+?) question: only you can answer$"), "own_answer"),
    (re.compile(r"^no option matches"), "no_option"),
    (re.compile(r"^file the app cannot provide$"), "file_missing"),
    (re.compile(r"^The AI wrote the cover letter in Arabic"), "arabic_letter"),
    (re.compile(r"^not answerable from your CV or profile$"), "not_answerable"),
    (re.compile(r"^no saved answer$"), "no_saved_answer"),
]  # fmt: skip


def reason_code(reason: str) -> tuple[str, dict[str, str]]:
    """Stable (code, params) for a `Missing.reason`, so the UI can word the hint itself.
    "other" when a new reason has no code yet (the English text still shows)."""
    for rx, code in _REASON_CODES:
        if m := rx.match(reason):
            return code, m.groupdict()
    return "other", {}


# --- sensitive questions -----------------------------------------------------------

# Checked in order: "require sponsorship ... authorization to work" is about sponsorship.
_SENSITIVE: list[tuple[str, re.Pattern[str]]] = [
    (cat, re.compile(rx, re.I))
    for cat, rx in [
        ("sponsorship", r"sponsor|\bvisa\b"),
        ("work_authorization", r"authori[sz]ed to work|work authori[sz]ation|right to work|eligib\w+ to work|"
                               r"legally (able|permitted|allowed|entitled) to work|work permit"),
        ("salary", r"salary|compensation|pay expectation|expected pay|desired pay|rate expectation|\bctc\b"),
        ("criminal", r"criminal|convicted|conviction|felony|misdemeano"),
        ("eeo_race", r"\brace\b|ethnicit"),
        ("eeo_hispanic", r"hispanic|latin[oax]"),
        ("eeo_gender", r"\bgender\b|\bsex\b"),
        # Before veteran: an Egyptian "Military service status" is not a US veteran question.
        ("military_status", r"military (service )?status|military service (status|situation)|"
                            r"الموقف من التجنيد|التجنيد|الخدمة العسكرية|الموقف من الخدمة"),
        ("eeo_veteran", r"veteran|armed forces|served in the military|protected veteran"),
        ("military_status", r"military service"),  # a bare label is still never the AI's to answer
        ("nationality", r"nationality|\bcitizen(ship)?\b|\bpassport (country|nationality)\b|"
                        r"country of (your )?passport|الجنسية"),
        ("date_of_birth", r"date of birth|birth ?date|\bdob\b|تاريخ الميلاد|\bage\b|how old|عمرك"),
        ("marital_status", r"marital|تعيش|الحالة الاجتماعية"),
        # A health or chronic-disease question takes the profile's disability answer
        ("eeo_disability", r"disabilit|health (issues?|conditions?|problems?)|chronic (disease|illness|condition)"
                           r"|medical condition"),
        ("eeo_other", r"sexual orientation|transgender|\bpronouns?\b|lgbt|religio"),
        # Being recorded or transcribed (AI notetakers) is its own decision, never a default.
        ("recording_consent", r"notetaker|\brecord(ing|ed)?\b.*\b(interview|call|conversation)|transcri"),
        ("acknowledge_legal", r"arbitration|\bcertify\b|attest|true and (complete|correct|accurate)|"
                              r"non-?compete|non-?solicit|legally binding"),
        ("acknowledge_privacy", r"privacy (notice|policy|statement)|data (privacy|protection|processing)|gdpr|"
                                r"\bconsent\b|\backnowledge"),
    ]
]  # fmt: skip


def sensitive_category(q: Question) -> str | None:
    """The question text decides; the description (often a generic EEO paragraph) only if
    the question alone says nothing."""
    text = q.label
    if q.kind in ("multi", "checkbox"):  # "Please review:" [x] "I acknowledge the privacy notice"
        text += " " + " ".join(q.options)
    for source in (text, q.description):
        if found := next((cat for cat, rx in _SENSITIVE if rx.search(source)), None):
            return found
    return None


_COUNTRIES = {
    "united states": ["united states", "u.s.", "usa", "america", "san francisco", "new york", "seattle",
                      "boston", "austin", "chicago", "los angeles", "california", "texas", "maryland",
                      "virginia", "massachusetts", "new jersey", "denver", "atlanta"],
    "united kingdom": ["united kingdom", "u.k.", "britain", "england", "london", "scotland"],
    "canada": ["canada", "toronto", "vancouver", "montreal", "ontario", "british columbia", "quebec",
               "alberta", "ottawa", "calgary"],
    "egypt": ["egypt", "cairo", "giza", "alexandria", "6th of october", "new capital"],
    "united arab emirates": ["united arab emirates", "uae", "emirates", "dubai", "abu dhabi", "sharjah"],
    "saudi arabia": ["saudi arabia", "saudi", "ksa", "riyadh", "jeddah", "dammam"],
    "qatar": ["qatar", "doha"], "kuwait": ["kuwait"], "bahrain": ["bahrain", "manama"],
    "oman": ["oman", "muscat"], "jordan": ["jordan", "amman"], "morocco": ["morocco", "casablanca"],
    "ireland": ["ireland", "dublin"], "germany": ["germany", "berlin", "munich"],
    "netherlands": ["netherlands", "amsterdam"], "france": ["france", "paris"], "spain": ["spain", "madrid"],
    "india": ["india", "bangalore", "bengaluru", "hyderabad", "mumbai"], "singapore": ["singapore"],
    "australia": ["australia", "sydney", "melbourne"], "japan": ["japan", "tokyo"],
    # named by sanctions (OFAC) questions: "a citizen of any of: Cuba, Iran, ...?"
    "cuba": ["cuba"], "iran": ["iran"], "north korea": ["north korea"], "syria": ["syria"],
    "russia": ["russia"], "belarus": ["belarus"], "venezuela": ["venezuela"],
}  # fmt: skip
_ISO = {"us": "united states", "gb": "united kingdom", "uk": "united kingdom", "eg": "egypt",
        "ae": "united arab emirates", "sa": "saudi arabia", "ca": "canada", "ie": "ireland",
        "de": "germany", "in": "india", "qa": "qatar", "kw": "kuwait", "bh": "bahrain",
        "om": "oman", "jo": "jordan", "ma": "morocco", "nl": "netherlands", "fr": "france",
        "es": "spain", "sg": "singapore", "au": "australia", "jp": "japan"}  # fmt: skip
_THIS_COUNTRY = re.compile(r"country where (the|this) (job|role|position)|this (country|location)|"
                           r"where the (job|role|position) is|country (for|to) which you (are )?apply", re.I)  # fmt: skip


def countries_of(text: str) -> list[str]:
    """Every country `text` names, in our list's order ("Toronto, San Francisco" -> both)."""
    low = text.lower()
    found = [
        country
        for country, aliases in _COUNTRIES.items()
        if any(re.search(rf"(?<![a-z]){re.escape(a)}(?![a-z])", low) for a in aliases)
    ]
    if re.search(r"\bU\.?S\.?A?\b", text) and "united states" not in found:
        found.insert(0, "united states")  # case-sensitive: "contact us" is not the USA
    tail = _ISO.get(low.rsplit(",", 1)[-1].strip())
    return found or ([tail] if tail else [])


def country_of(text: str) -> str | None:
    found = countries_of(text)
    return found[0] if found else None


_ISO_OF = {name: iso for iso, name in _ISO.items() if iso != "uk"}


def iso2_of(text: str) -> str:
    """ "Egypt", "Cairo, Egypt" or "eg" -> "EG"; "" when the country is not one we know."""
    return _ISO_OF.get(canonical_country(text), "").upper()


def canonical_country(name: str) -> str:
    """ "EG", "Cairo, Egypt" and "egypt" all give "egypt"; unknown names come back lower-cased."""
    low = name.strip().lower()
    return _ISO.get(low) or country_of(name) or low


# --- picking options -------------------------------------------------------------

_DECLINE = re.compile(r"decline|prefer not|do not wish|don.?t wish|not to (disclose|answer|say|self)|"
                      r"choose not|rather not", re.I)  # fmt: skip
_CANON: dict[str, re.Pattern[str]] = {
    "decline": _DECLINE,
    "male": re.compile(r"^(male|man)\b", re.I),
    "female": re.compile(r"^(female|woman)\b", re.I),
    "non_binary": re.compile(r"non.?binary", re.I),
    "not_veteran": re.compile(r"not a (protected )?veteran|^no\b", re.I),
    "veteran": re.compile(r"identify as .*veteran|^(yes|i am a (protected )?veteran)", re.I),
    "yes": re.compile(r"^yes\b", re.I),
    "no": re.compile(r"^no\b", re.I),
    "asian": re.compile(r"^asian", re.I),
    "black": re.compile(r"black|african", re.I),
    "hispanic": re.compile(r"^hispanic|^latin", re.I),
    "white": re.compile(r"^white", re.I),
    "middle_eastern": re.compile(r"middle eastern|north african|\bmena\b|arab", re.I),
    "native": re.compile(r"american indian|alaska|indigenous|first nations", re.I),
    "pacific": re.compile(r"pacific islander|hawaiian", re.I),
    "two_or_more": re.compile(r"two or more|multiracial|mixed", re.I),
    "completed": re.compile(r"^(complet|done|served|fulfil)|أدى|أديت|مؤدي|أنهى|منتهي", re.I),
    "postponed": re.compile(r"postpon|defer|مؤجل|تأجيل", re.I),
    "exempted": re.compile(r"exempt|معفى|معفي|إعفاء", re.I),
    "not_applicable": re.compile(r"not applicable|^n/?a$|does not apply|لا ينطبق|غير منطبق", re.I),
    "single": re.compile(r"^single|^unmarried|^أعزب|^عزباء|^اعزب", re.I),
    "married": re.compile(r"^married|^متزوج", re.I),
    "divorced": re.compile(r"divorc|مطلق", re.I),
    "widowed": re.compile(r"widow|أرمل|ارمل", re.I),
}


def pick_canonical(options: list[str], value: str) -> str | None:
    """The option that means `value` (e.g. "decline" -> "Decline to self-identify")."""
    pattern = _CANON.get(value)
    if pattern is None:
        return None
    if value != "decline":  # "No, I decline..." must not count as a plain "no"
        options = [o for o in options if not _DECLINE.search(o)]
    return next((o for o in options if pattern.search(o.strip())), None)


def pick_option(options: list[str], value: str) -> str | None:
    """Best option for a free-text value: exact, prefix, then close fuzzy match."""
    v = value.strip().lower()
    if not v:
        return None
    for o in options:
        if o.strip().lower() == v:
            return o
    for o in options:
        if o.strip().lower().startswith(v) or v.startswith(o.strip().lower()):
            return o
    scored = [(fuzz.WRatio(v, o.lower()), o) for o in options]
    best = max(scored, default=(0.0, ""))
    return best[1] if best[0] >= 88 else None


def yes_no(q: Question, yes: bool) -> Any:
    if q.kind == "checkbox":
        return yes
    if q.kind in CHOICE_KINDS:
        return pick_canonical(q.options or ["Yes", "No"], "yes" if yes else "no")
    return "Yes" if yes else "No"


# --- standard and sensitive answers -------------------------------------------------------

_STANDARD: list[tuple[str, re.Pattern[str]]] = [
    (key, re.compile(rx, re.I))
    for key, rx in [
        ("first_name", r"first[ _-]?name|given name|forename|الاسم الأول|الاسم الاول"),
        ("middle_names", r"middle[ _-]?names\b"),
        # not "second name": on UK forms that is the surname
        ("middle_name", r"middle[ _-]?name|(?<!grand)father'?s?[ _-]?name|الاسم الثاني|اسم الأب|اسم الاب"),
        ("third_name", r"third[ _-]?name|grandfather'?s?[ _-]?name|الاسم الثالث|اسم الجد"),
        ("last_name", r"last[ _-]?name|surname|family name|اسم العائلة|الاسم الأخير|الاسم الاخير|اللقب"),
        ("email", r"e-?mail"),
        # before "phone": "Phone number country code" wants "+20", not the number
        ("phone_code", r"(country|dial(l?ing)?|calling|phone|mobile)[ _-]?(number[ _-]?)?"
                       r"(country[ _-]?)?(code|prefix)\b"),
        ("phone", r"phone|mobile"),
        # whole label only: "State why you want this job" is not a place. Before "address": address_state
        ("state", r"^(your |home |current )?(state|province|governorate)(\s*[/,]\s*(province|region|governorate|state))?"
                  r"( of residence)?$|^(state|region)[ _-]?(province|code)?$|address[ _.-]?(state|region)|"
                  r"^(المحافظة|الولاية)$"),
        ("address", r"^address(?![ _-]?(line[ _-]?)?(2|two|3))|street[ _-]?address|"
                    r"(home|mailing|residential)[ _-]address|address line ?(1|one)|العنوان"),
        ("postal_code", r"\bzip\b|zip[ _-]?code|postal|post[ _-]?code|الرمز البريدي|الكود البريدي"),
        ("linkedin", r"linkedin"),
        ("github", r"github"),
        ("portfolio", r"portfolio|personal (web)?site|^website$|urls\[other\]"),
        ("current_company", r"current (company|employer)|^org$"),
        ("current_title", r"current (job )?(title|role|position)"),
        ("full_name", r"^(full |your |legal )?name$|_systemfield_name|"
                      r"^(full |your |legal )?name\s*[-:(/]?\s*(in\s+)?(arabic|english)\b|"
                      r"^(arabic|english)\s+(full\s+)?name$|^(full[ _-])?name[ _-](ar|en)$|"
                      r"^الاسم( الكامل| بالكامل| الرباعي| الثلاثي)?"
                      r"( ب(اللغة )?(ال)?(عربية|عربي|إنجليزية|انجليزية|إنجليزي|انجليزي))?$"),
        ("country", r"^country\b|where (do|will) you (plan (on|to) )?(be )?work(ing)? from|"
                    r"^(current )?country of residence\b"),
        ("city", r"^(city|location|current location|location \(city\))\b"),
        # asked as a sentence: "Where are you currently located?", "Where do you live?"
        ("where", r"where are you (currently |presently )?(located|based|living)|"
                  r"where do you (currently )?(live|reside)|"
                  r"^(what is )?your current (location|city)"),
        ("heard_about", r"how did you (hear|find|learn)|where did you (hear|find|see)|referral source"),
        ("notice_period", r"notice period"),
        ("years_experience", r"years of (professional |relevant |work )?experience|how many years"),
        ("relocate", r"relocat"),
    ]
]  # fmt: skip
_SOURCE_NAMES = {"linkedin": "LinkedIn", "indeed": "Indeed", "glassdoor": "Glassdoor", "google": "Google",
                 "zip_recruiter": "ZipRecruiter", "bayt": "Bayt", "wuzzuf": "Wuzzuf",
                 "forasna": "Forasna", "naukri": "Naukri"}  # fmt: skip


def _country_name(iso2: str) -> str:
    """ "EG" -> "Egypt" (English, never the code); "" when there is none."""
    from linkit_all.core.geo import country  # late: geo imports this module

    found = country(iso2) if iso2 else None
    return found.name if found else ""


_NAME_KEYS = {"first_name", "middle_name", "middle_names", "third_name", "last_name", "full_name"}
_IN_ARABIC = re.compile(r"arabic|عربي|عربية|[ _-]ar\b|\(ar\)", re.I)
_IN_ENGLISH = re.compile(r"english|إنجليزي|انجليزي|[ _-]en\b|\(en\)", re.I)


def _name_value(key: str, q: Question, ctx: Context) -> str:
    """The name, or the part `key` asks for, in the language the field names (if it names one)."""
    text = f"{q.label} {q.name}"
    lang: Lang | None = (
        "ar" if _IN_ARABIC.search(text) else "en" if _IN_ENGLISH.search(text) else None
    )
    return name_part(name_in(ctx.full_name, lang, ctx.answers.name_other), key)


def _dial_code(iso2: str) -> str:
    """ "EG" -> "+20"; "" when the home country is not set."""
    from linkit_all.core.geo import country  # late: geo imports this module

    found = country(iso2) if iso2 else None
    return f"+{found.phone}" if found and found.phone else ""


def _pick_dial(options: list[str], code: str, country_name: str) -> str | None:
    """The option for this calling code: "Egypt (+20)", "+20", "EG +20". Countries that share
    a code (+1) are told apart by name."""
    hits = [o for o in options if re.search(rf"\+\s*{re.escape(code[1:])}(?!\d)", o)]
    named = [o for o in hits if country_name and country_name.lower() in o.lower()]
    if named or len(hits) == 1:
        return (named or hits)[0]
    return pick_option(options, country_name) if country_name else None


def _standard_value(key: str, ctx: Context) -> Any:
    a = ctx.answers
    country = (
        _country_name(ctx.home_country) or a.country or (country_of(ctx.location) or "").title()
    )
    city = ctx.home_city or a.city
    values: dict[str, Any] = {
        "email": ctx.email,
        "phone_code": _dial_code(ctx.home_country),
        "where": ", ".join(p for p in (city, country) if p) or ctx.location,
        "phone": ctx.phone,
        "linkedin": a.linkedin,
        "github": a.github,
        "portfolio": a.portfolio,
        "current_company": a.current_company,
        "current_title": a.current_title,
        "address": ctx.address,
        "postal_code": ctx.postal_code,
        "country": country,
        "city": city or ctx.location,
        "state": ctx.home_state,
        "heard_about": a.heard_about or _SOURCE_NAMES.get(ctx.job_source, "Company website"),
        "notice_period": a.notice_period,
        "years_experience": "" if a.years_experience is None else str(a.years_experience),
        "relocate": a.willing_to_relocate,
    }
    return values.get(key)


def standard_answer(q: Question, ctx: Context) -> Any:
    """Answer from the profile, or None when this is not a standard field."""
    for key, rx in _STANDARD:
        if not (rx.search(q.name) or rx.search(q.label)):
            continue
        value = _name_value(key, q, ctx) if key in _NAME_KEYS else _standard_value(key, ctx)
        if value is None or value == "":
            return None
        if isinstance(value, bool):
            return yes_no(q, value)
        if q.kind == "combobox" and not q.options:
            return value  # searchable list (country, city): typed, then the first match is picked
        if q.kind in CHOICE_KINDS or q.kind == "multi":
            if key == "years_experience":
                return _pick_range(q.options, int(value))
            if key == "phone_code":
                return _pick_dial(q.options, value, _standard_value("country", ctx))
            if key == "where":  # a list of cities, or only of countries
                city, _, country = value.rpartition(", ")
                return pick_option(q.options, city) or pick_option(q.options, country)
            picked = pick_option(q.options, value)
            return [picked] if picked and q.kind == "multi" else picked
        return value
    return None


def _pick_range(options: list[str], years: int) -> str | None:
    """'5-7' / '7+' / '0-1' style options containing `years`."""
    for o in options:
        nums = [int(n) for n in re.findall(r"\d+", o)]
        if len(nums) >= 2 and nums[0] <= years <= nums[1]:
            return o
        if len(nums) == 1 and "+" in o and years >= nums[0]:
            return o
        if len(nums) == 1 and o.strip() == str(years):
            return o
    return None


def _age_answer(q: Question, dob: str, today: date | None = None) -> tuple[Any, str]:
    """An age question from the profile's date of birth: "Are you over 18?", "How old are you?",
    or an age range."""
    born, now = date.fromisoformat(dob), today or date.today()
    age = now.year - born.year - ((now.month, now.day) < (born.month, born.day))
    limit = re.search(r"\d+", q.label)
    if q.kind == "checkbox" or (
        q.kind in CHOICE_KINDS and limit and not _pick_range(q.options, age)
    ):
        if limit is None:
            return None, "age question: only you can answer"
        under = re.search(r"\b(under|younger|below|less than)\b", q.label, re.I)
        n = int(limit.group())
        return yes_no(q, age < n if under else age >= n), ""
    if q.options:
        picked = _pick_range(q.options, age)
        return (picked, "") if picked else (None, f"no option matches your age ({age})")
    return str(age), ""


def sensitive_answer(q: Question, category: str, ctx: Context) -> tuple[Any, str]:
    """(value, "") or (None, why the user must answer)."""
    a = ctx.answers
    if category.startswith("eeo_") or category in ("military_status", "marital_status"):
        value = getattr(a, category, None)
        if not value:
            return None, f"{category.replace('_', ' ')} not set in your profile"
        if q.kind in CHOICE_KINDS or q.kind == "multi":
            picked = pick_canonical(q.options, value)
            if picked is None:
                return None, f"no option matches your saved answer ({value})"
            return ([picked] if q.kind == "multi" else picked), ""
        return value.replace("_", " ").capitalize(), ""
    if category in ("work_authorization", "sponsorship"):
        text = f"{q.label} {q.description}"
        # The country the question names; else the job's ("the location(s) you selected", a
        # bare "authorized to work?"). A job in several countries is answered only when the
        # profile says the same for each of them.
        named = None if _THIS_COUNTRY.search(text) else country_of(text)
        places = [named] if named else countries_of(ctx.job_location)
        authorized = {canonical_country(c) for c in a.authorized_countries}
        visa = {canonical_country(c) for c in a.visa_countries}

        def everywhere(group: set[str]) -> bool:
            return bool(places) and all(p in group for p in places)

        if category == "work_authorization":
            if everywhere(authorized):
                return yes_no(q, True), ""
            if everywhere(visa):
                return yes_no(q, False), ""
            return None, "work authorization: country unknown or not set in your profile"
        if everywhere(authorized):
            return yes_no(q, False), ""  # authorized there already: no sponsorship needed
        if a.needs_sponsorship is not None:
            return yes_no(q, a.needs_sponsorship), ""  # set explicitly: it wins
        # "Ask me": derive per job from the places you listed and the job's country (profile data only).
        if everywhere(visa):
            return yes_no(q, True), ""
        return None, "visa sponsorship: not set in your profile"
    if category == "nationality":
        if not a.nationality:
            return None, "nationality not set in your profile"
        name = canonical_country(a.nationality).title()
        listed = countries_of(f"{q.label} {q.description}")
        if listed and pick_canonical(q.options or ["Yes", "No"], "yes") is not None:
            # "Are you a citizen of any of: Cuba, Iran, ...?" asks about the countries it lists
            return yes_no(q, canonical_country(a.nationality) in listed), ""
        if q.kind in CHOICE_KINDS or q.kind == "multi":
            picked = pick_option(q.options, name) or pick_option(q.options, a.nationality)
            if picked is None:
                return None, f"no option matches your nationality ({name})"
            return ([picked] if q.kind == "multi" else picked), ""
        return name, ""
    if category == "date_of_birth":
        if not a.date_of_birth:
            return None, "date of birth not set in your profile"
        if re.search(r"\bage\b|how old|عمرك", q.label, re.I):
            return _age_answer(q, a.date_of_birth)
        return a.date_of_birth, ""  # a date input takes ISO; a text field gets it as stored
    if category == "salary":
        if re.search(r"currency", q.label, re.I) and a.salary_currency:
            if not q.options:
                return a.salary_currency, ""
            if (picked := pick_option(q.options, a.salary_currency)) is not None:
                return picked, ""
        if not a.salary_expectation or q.kind in CHOICE_KINDS:
            return None, "salary expectation needed"
        number = re.sub(r"[^\d.]", "", a.salary_expectation)
        if q.kind == "number":
            return number, ""
        return f"{a.salary_expectation} {a.salary_currency}".strip(), ""
    if category in ("acknowledge_privacy", "acknowledge_legal"):
        agreed = getattr(a, category)
        if agreed is not True:
            return None, "acknowledgement you have not pre-approved in setup"
        if q.kind == "multi":
            return list(q.options), ""
        return (True if q.kind == "checkbox" else _agree_option(q)), ""
    return None, f"{category.replace('_', ' ')} question: only you can answer"


def _agree_option(q: Question) -> Any:
    agree = re.compile(r"^(yes|i (acknowledge|agree|consent|confirm|accept|have read))", re.I)
    return next((o for o in q.options if agree.search(o)), None) if q.options else "Yes"


def file_answer(q: Question, ctx: Context) -> str | None:
    text = f"{q.name} {q.label}".lower()
    if re.search(r"cover", text):
        return ctx.cover_letter_path or None
    if re.search(r"resume|\bcv\b|curriculum", text):
        return ctx.resume_path or None
    return None


def is_cover_letter(q: Question) -> bool:
    return bool(re.search(r"cover.?letter", f"{q.name} {q.label}", re.I))


@dataclass
class Resolution:
    answers: dict[str, Any] = field(default_factory=dict)  # key -> value
    sources: dict[str, str] = field(default_factory=dict)  # key -> profile|sensitive|bank|ai|file
    pending: list[Question] = field(default_factory=list)  # for the bank / AI
    missing: list[Missing] = field(default_factory=list)  # for the user


# Messages, newsletters and talent pools beyond this application: answered from the profile's
# `marketing_opt_in` (default No), required or not. It wins over the privacy-notice rule only, so
# "Do you consent to receive SMS?" is not taken for the notice the user pre-approved; every other
# sensitive rule still decides ("opt in or out of AI notetakers" stays the user's).
_OPT_IN = re.compile(
    r"\bopt[ -]?in\b|\btalent (community|pool|network)\b|\bsubscribe\b|"
    r"\b(receive|receiving|get|send you)\b.{0,40}\b(sms|text messages?|whatsapp|newsletters?|"
    r"marketing|promotional|job alerts?)\b|\b(e-?mail|contact|notify|message) me\b.{0,60}\b(future|other|new|upcoming)\b",
    re.I,
)


def opt_in_answer(q: Question, ctx: Context) -> Any:
    """The profile's choice for a marketing or messaging opt-in; None for anything else."""
    said = q.label if q.kind == "checkbox" else " ".join([q.label, *q.options])
    if q.kind not in (*CHOICE_KINDS, "checkbox") or not _OPT_IN.search(said):
        return None
    if sensitive_category(q) not in (None, "acknowledge_privacy"):
        return None
    return yes_no(q, ctx.answers.marketing_opt_in)


def resolve_static(questions: list[Question], ctx: Context) -> Resolution:
    """Everything answerable without the bank or the AI. Sensitive misses go to `missing`."""
    r = Resolution()
    for q in questions:
        if (choice := opt_in_answer(q, ctx)) is not None:
            r.answers[q.key], r.sources[q.key] = choice, "profile"
            continue
        if q.kind == "file":
            if (path := file_answer(q, ctx)) is not None:
                r.answers[q.key], r.sources[q.key] = path, "file"
            elif q.required:
                r.missing.append(Missing(q, "file the app cannot provide"))
            continue
        if (category := sensitive_category(q)) is not None:
            if category.startswith("acknowledge") and not q.required:
                continue  # optional consents (marketing emails, ...) stay unticked
            value, why = sensitive_answer(q, category, ctx)
            if value is not None:
                r.answers[q.key], r.sources[q.key] = value, "sensitive"
            elif q.required:
                r.missing.append(Missing(q, why, sensitive=True))
            continue
        value = standard_answer(q, ctx)
        if value is not None:
            r.answers[q.key], r.sources[q.key] = value, "profile"
        else:
            r.pending.append(q)  # answer bank, then the AI (cover letters included)
    return r


def valid_for(q: Question, value: Any) -> bool:
    """An AI or bank answer must fit the field (a real option, a bool for checkboxes)."""
    if value is None or value == "" or value == []:
        return False
    if q.kind in CHOICE_KINDS:
        return isinstance(value, str) and value in q.options
    if q.kind == "multi":
        return isinstance(value, list) and all(v in q.options for v in value)
    if q.kind == "checkbox":
        return isinstance(value, bool)
    return isinstance(value, str)


# --- sensitive answers never reach the AI (CLAUDE.md section 2) ---------------------------------
# A page repeats them (a review page, a pre-filled form), so every prompt that carries page words
# is scrubbed with the values below: the form agent, LinKit Fill (`api/assist.py`) and LinKit mail.
# ponytail: module-level, never cleared (a few short strings); make it per-application if needed.
secrets_seen: set[str] = set()
_SECRET_FIELDS = (
    "salary_expectation", "eeo_gender", "eeo_race", "eeo_hispanic", "eeo_veteran",
    "eeo_disability", "military_status", "nationality", "date_of_birth", "marital_status",
)  # fmt: skip
# ponytail: dates are matched as typed (2000-01-31); "31/01/2000" or "Jan 31, 2000" are not.
_GROUP_SEPS = (",", ".", " ", "'")  # a space also matches a no-break space


def _variants(v: str) -> set[str]:
    v = " ".join(v.split())
    out = {v}
    if v.isdigit() and len(v) > 3 and v[0] != "0":  # a salary: also with thousands separators
        out |= {f"{int(v):,}".replace(",", sep) for sep in _GROUP_SEPS}
    return out


def scrub(text: str, secrets: Iterable[str], min_len: int = 0) -> str:
    """`text` with each secret replaced by [hidden]: any case, longest first, any whitespace run
    between its words, whole words only on a side where the secret ends in a word character.
    `min_len`: ignore shorter secrets ("No", "M" would eat ordinary words in a question)."""
    found = {
        w
        for s in secrets
        if isinstance(s, str) and len(" ".join(s.split())) >= max(min_len, 1)
        for w in _variants(s)
    }
    for v in sorted(found, key=len, reverse=True):
        left = r"(?<!\w)" if re.match(r"\w", v[0]) else ""
        right = r"(?!\w)" if re.match(r"\w", v[-1]) else ""
        body = re.escape(v).replace(r"\ ", r"\s+")
        text = re.sub(f"{left}{body}{right}", "[hidden]", text, flags=re.I)
    return text


def remember_secrets(
    answers: ApplicationAnswers,
    questions: list[Question] | None = None,
    filled: dict[str, Any] | None = None,
) -> None:
    """Note the profile's sensitive values and the values just filled for sensitive questions."""
    secrets_seen.update(
        str(v) for f in _SECRET_FIELDS if isinstance(v := getattr(answers, f), str) and v
    )
    for q in questions or []:
        v = (filled or {}).get(q.key)
        if sensitive_category(q) and v is not None and not isinstance(v, bool):
            secrets_seen.update(v if isinstance(v, list) else [str(v)])
