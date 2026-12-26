"""Fixed value sets found in myScheme data (checked across all 5,264 schemes, Dec 2026).

Each enum's value is the exact label myScheme uses, so the same value works for our own
filters and for myScheme's search filters (SearchFilter(identifier, value)).

A value we have never seen is NOT an error and is never dropped: parse() returns it as an
`Other` (a plain string that remembers which enum it should have been) and records it in
NEW_VALUES. Stored JSON is the same either way (just the label). The clean step writes the
new values to _new_values.json so someone can review them and, if they are real, add them
here as members. (Python can't safely add members to an Enum at runtime; for values an admin
creates in the app, a database lookup table is the right home. See docs/ARCHITECTURE.md.)

Not enums, on purpose: sub-categories (133), ministries (54), departments (390) and tags
(5,694) are too many and change too often; they stay plain strings.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from enum import StrEnum

# enum name -> new value -> how many times it was seen (this run)
NEW_VALUES: dict[str, Counter] = defaultdict(Counter)


class Other(str):
    """A value not (yet) in its enum. Behaves as the plain label string; `.enum` names the enum."""

    enum: str

    def __new__(cls, value: str, enum: str) -> Other:
        obj = super().__new__(cls, value)
        obj.enum = enum
        return obj

    def __repr__(self) -> str:
        return f"Other({self.enum}, {str(self)!r})"

    def __reduce__(self):  # so copy/deepcopy/pickle (and dataclasses.asdict) keep the enum name
        return (Other, (str(self), self.enum))

    @property
    def is_known(self) -> bool:
        return False


class _Enum(StrEnum):
    @property
    def is_known(self) -> bool:
        return True

    @classmethod
    def parse(cls, value: str | None, aliases: dict[str, str] | None = None):
        """Label -> member. None/""/"#N/A" -> None. Unknown label -> Other(label), recorded in NEW_VALUES."""
        if value is None or not str(value).strip() or str(value).strip() == "#N/A":
            return None
        v = str(value).strip()
        v = (aliases or {}).get(v, v)
        for m in cls:
            if v == m.value or v.lower() == m.value.lower():
                return m
        NEW_VALUES[cls.__name__][v] += 1
        return Other(v, cls.__name__)

    @classmethod
    def parse_list(cls, values) -> list:
        return [m for m in (cls.parse(v) for v in values or []) if m is not None]


# --- found in the scheme files -------------------------------------------------------
class Level(_Enum):
    CENTRAL = "central"
    STATE = "state"  # myScheme labels these "State" or "State/ UT"


class SchemeType(_Enum):  # central schemes only
    CENTRAL_SECTOR = "Central Sector Scheme"
    CENTRALLY_SPONSORED = "Centrally Sponsored Scheme"


class SchemeFor(_Enum):
    INDIVIDUAL = "Individual"
    FAMILY = "Family"
    INFRA = "Infra"


class BenefitType(_Enum):
    CASH = "Cash"
    IN_KIND = "In Kind"
    COMPOSITE = "Composite"


class ApplicationMode(_Enum):
    ONLINE = "Online"
    OFFLINE = "Offline"
    ONLINE_VIA_CSC = "Online - via CSC"  # through a Common Service Centre


class Category(_Enum):
    SOCIAL_WELFARE = "Social welfare & Empowerment"
    EDUCATION = "Education & Learning"
    AGRICULTURE = "Agriculture,Rural & Environment"
    BUSINESS = "Business & Entrepreneurship"
    WOMEN_CHILD = "Women and Child"
    SKILLS_EMPLOYMENT = "Skills & Employment"
    BANKING_FINANCE = "Banking,Financial Services and Insurance"
    SPORTS_CULTURE = "Sports & Culture"
    HEALTH = "Health & Wellness"
    SCIENCE_IT = "Science, IT & Communications"
    HOUSING = "Housing & Shelter"
    TRANSPORT = "Transport & Infrastructure"
    TRAVEL_TOURISM = "Travel & Tourism"
    UTILITY_SANITATION = "Utility & Sanitation"
    PUBLIC_SAFETY = "Public Safety,Law & Justice"


class TargetBeneficiary(_Enum):
    INDIVIDUAL = "Individual"
    BUSINESS_ENTITY = "Business Entity"
    FAMILY = "Family"
    INDUSTRIES = "Industries"
    REGISTERED_SOCIETIES = "Registered Societies"
    SHG = "Self Help Groups (SHGS)"
    GOVERNMENT_ORGANISATION = "Government Organisation"
    UNIVERSITY_INSTITUTION = "University / Institution"
    NGO = "NGO"
    ARTISTS = "Artists"
    JLG = "Joint Liability Groups (JLGS)"
    TRUST = "Trust"
    INSTITUTION = "Institution"
    ALL = "All"
    STATE_GOVERNMENT = "State Government"
    VILLAGE = "Village"
    SPORTSPERSON = "Sportsperson"
    JOURNALIST = "Journalist"
    SAFAI_KARAMCHARI = "Safai Karamchari"
    VISITOR = "Visitor"


class State(_Enum):
    ANDAMAN_NICOBAR = "Andaman and Nicobar Islands"
    ANDHRA_PRADESH = "Andhra Pradesh"
    ARUNACHAL_PRADESH = "Arunachal Pradesh"
    ASSAM = "Assam"
    BIHAR = "Bihar"
    CHANDIGARH = "Chandigarh"
    CHHATTISGARH = "Chhattisgarh"
    DNH_DD = "Dadra & Nagar Haveli and Daman & Diu"
    DELHI = "Delhi"
    GOA = "Goa"
    GUJARAT = "Gujarat"
    HARYANA = "Haryana"
    HIMACHAL_PRADESH = "Himachal Pradesh"
    JAMMU_KASHMIR = "Jammu and Kashmir"
    JHARKHAND = "Jharkhand"
    KARNATAKA = "Karnataka"
    KERALA = "Kerala"
    LADAKH = "Ladakh"
    LAKSHADWEEP = "Lakshadweep"
    MADHYA_PRADESH = "Madhya Pradesh"
    MAHARASHTRA = "Maharashtra"
    MANIPUR = "Manipur"
    MEGHALAYA = "Meghalaya"
    MIZORAM = "Mizoram"
    NAGALAND = "Nagaland"
    ODISHA = "Odisha"
    PUDUCHERRY = "Puducherry"
    PUNJAB = "Punjab"
    RAJASTHAN = "Rajasthan"
    SIKKIM = "Sikkim"
    TAMIL_NADU = "Tamil Nadu"
    TELANGANA = "Telangana"
    TRIPURA = "Tripura"
    UTTAR_PRADESH = "Uttar Pradesh"
    UTTARAKHAND = "Uttarakhand"
    WEST_BENGAL = "West Bengal"


# --- eligibility filters: only in myScheme's search index, not in the scheme files ----
# Values from the search page's facets. A scheme's values are not filled yet (see
# docs/ARCHITECTURE.md, "Eligibility tags"); the user profile uses these same enums.
class Gender(_Enum):
    ALL = "All"
    FEMALE = "Female"
    MALE = "Male"
    TRANSGENDER = "Transgender"


class Caste(_Enum):
    ALL = "All"
    GENERAL = "General"
    OBC = "Other Backward Class (OBC)"
    SC = "Scheduled Caste (SC)"
    ST = "Scheduled Tribe (ST)"
    PVTG = "Particularly Vulnerable Tribal Group (PVTG)"
    DNT = "De-Notified, Nomadic, and Semi-Nomadic (DNT) communities"


class Residence(_Enum):
    BOTH = "Both"
    RURAL = "Rural"
    URBAN = "Urban"


class MaritalStatus(_Enum):
    ALL = "All"
    NEVER_MARRIED = "Never Married"
    MARRIED = "Married"
    WIDOWED = "Widowed"
    DIVORCED = "Divorced"
    SEPARATED = "Separated"


class EmploymentStatus(_Enum):
    ALL = "All"
    EMPLOYED = "Employed"
    SELF_EMPLOYED = "Self-Employed/ Entrepreneur"
    UNEMPLOYED = "Unemployed"


class Occupation(_Enum):
    ALL = "All"
    FARMER = "Farmer"
    CONSTRUCTION_WORKER = "Construction Worker"
    JOURNALIST = "Journalist"
    SPORTSPERSON = "Sportsperson"
    UNORGANIZED_WORKER = "Unorganized Worker"
    ARTISANS_WEAVERS = "Artisans, Spinners & Weavers"
    EX_SERVICEMEN = "Ex Servicemen"
    SAFAI_KARAMCHARI = "Safai Karamchari"
    STUDENT = "Student"
    TEACHER = "Teacher / Faculty"
    FISHERMEN = "Fishermen"
    ARTISTS = "Artists"
    ORGANIZED_WORKER = "Organized Worker"
    DAIRY_FARMER = "Dairy Farmer"
    COIR_WORKER = "Coir Worker"
    STREET_VENDOR = "Street Vendor"
    HEALTH_WORKER = "Health Worker"
    KHADI_ARTISAN = "Khadi Artisan"
    LAWYER = "Lawyer / Law Graduate / Advocate"
