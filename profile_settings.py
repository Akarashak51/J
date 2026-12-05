"""
profile_settings.py
What each person can choose on the dashboard (roles, experience, countries, companies ...) and the checks that
every saved profile goes through. Used by the server, so a hand-made request cannot store anything odd.
"""

import geo

MAX_ROLES = 15
MAX_ROLE_LENGTH = 60
MAX_EXPERIENCE_YEARS = 10
MAX_DAYS = 5                # jobs older than about 5 days have usually collected too many applicants
MIN_GRAD_YEAR = 2024
MAX_GRAD_YEAR = 2032
MAX_COMPANIES = 3000
MAX_NAME_LENGTH = 80

# Roles offered as one-click choices on the page, in groups. Anything else can be typed in.
ROLE_GROUPS = [
    {"group": "Software", "roles": [
        "Software Engineer", "Software Developer", "Associate Software Engineer", "Software Development Engineer",
        "Full Stack Developer", "Backend Developer", "Frontend Developer", "Web Developer", "Mobile Developer",
        "Java Developer", "Python Developer", "Application Developer", "DevOps Engineer", "Cloud Engineer",
        "Site Reliability Engineer", "Platform Engineer", "QA Engineer", "Test Engineer", "Security Engineer",
        "Data Engineer", "Data Analyst", "Data Scientist", "Machine Learning Engineer", "AI Engineer",
        "Business Analyst"]},
    {"group": "ECE / hardware", "roles": [
        "Embedded Engineer", "Firmware Engineer", "IoT Engineer", "Hardware Engineer", "Electronics Engineer",
        "VLSI Engineer", "RTL Design Engineer", "Design Verification Engineer", "Physical Design Engineer",
        "Analog Design Engineer", "FPGA Engineer", "PCB Design Engineer", "Validation Engineer",
        "Power Electronics Engineer", "RF Engineer", "Wireless Engineer", "Network Engineer", "Telecom Engineer",
        "Signal Processing Engineer", "Robotics Engineer"]},
    {"group": "General (any branch)", "roles": [
        "Intern", "Graduate Engineer Trainee", "Graduate Trainee", "Management Trainee", "Trainee Engineer",
        "Associate Engineer", "Analyst", "Project Engineer", "Product Engineer", "Technical Support Engineer"]},
]
ROLE_PRESETS = [role for group in ROLE_GROUPS for role in group["roles"]]

DEFAULT_PROFILE = {
    "roles": ["Software Engineer"], "max_exp": 0, "days": 3, "include_internships": True, "grad_year": 2027,
    "include_unspecified_batch": True, "countries": ["India"], "include_remote": False,
    "include_unknown_location": False, "companies": [],   # companies: empty = never chosen yet (treated as all)
}


def _whole_number(value: object, label: str, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise ValueError(f"{label} must be a whole number")
    try:
        number = int(str(value).strip())
    except ValueError:
        raise ValueError(f"{label} must be a whole number") from None
    if not low <= number <= high:
        raise ValueError(f"{label} must be between {low} and {high}")
    return number


def _flag(raw: dict, key: str, current: dict, label: str) -> bool:
    value = raw.get(key, current.get(key, DEFAULT_PROFILE[key]))
    if not isinstance(value, bool):
        raise ValueError(f"{label} must be on or off")
    return value


def normalize_name(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("the name must be text")
    name = " ".join(value.split())
    if not name:
        raise ValueError("enter your name")
    if len(name) > MAX_NAME_LENGTH:
        raise ValueError(f"the name is too long (maximum {MAX_NAME_LENGTH} characters)")
    return name


def normalize_settings(raw: object, current: dict, known_companies: list[str] | None = None) -> dict:
    """Check what the page sent and return the profile to save. Raises ValueError with a message for the user.
    `known_companies`: when given, chosen companies must be in this list (unknown names are dropped)."""
    if not isinstance(raw, dict):
        raise ValueError("the settings are missing")
    roles_in = raw.get("roles")
    if not isinstance(roles_in, list):
        raise ValueError("choose at least one role")
    roles: list[str] = []
    for item in roles_in:
        if not isinstance(item, str):
            raise ValueError("each role must be text")
        role = " ".join(item.split())
        if not role:
            continue
        if len(role) > MAX_ROLE_LENGTH:
            raise ValueError(f"a role name is too long (maximum {MAX_ROLE_LENGTH} characters)")
        if role.lower() not in [r.lower() for r in roles]:
            roles.append(role)
    if not roles:
        raise ValueError("choose at least one role")
    if len(roles) > MAX_ROLES:
        raise ValueError(f"choose at most {MAX_ROLES} roles")
    max_exp = _whole_number(raw.get("max_exp"), "experience", 0, MAX_EXPERIENCE_YEARS)
    days = _whole_number(raw.get("days"), "days", 1, MAX_DAYS)
    include = raw.get("include_internships")
    if not isinstance(include, bool):
        raise ValueError("internships must be on or off")
    grad_year: int | None = None                            # None = do not filter by graduation year
    year_in = raw.get("grad_year", current.get("grad_year"))
    if year_in not in (None, "", "any"):
        grad_year = _whole_number(year_in, "graduation year", MIN_GRAD_YEAR, MAX_GRAD_YEAR)

    countries_in = raw.get("countries", current.get("countries", DEFAULT_PROFILE["countries"]))
    if not isinstance(countries_in, list):
        raise ValueError("countries must be a list")
    countries: list[str] = []
    for item in countries_in:
        name = geo.normalize_country(item)
        if name is None:
            raise ValueError(f"unknown country: {str(item)[:40]}")
        if name not in countries:
            countries.append(name)

    companies_in = raw.get("companies", current.get("companies", []))
    if not isinstance(companies_in, list) or not all(isinstance(c, str) for c in companies_in):
        raise ValueError("companies must be a list of names")
    if "companies" in raw and not [c for c in companies_in if c.strip()]:
        raise ValueError("choose at least one company")
    allowed = set(known_companies) if known_companies is not None else None
    companies = []
    for name in companies_in:
        name = " ".join(name.split())
        if name and name not in companies and (allowed is None or name in allowed):
            companies.append(name)
    if len(companies) > MAX_COMPANIES:
        raise ValueError(f"choose at most {MAX_COMPANIES} companies")

    return {**current, "roles": roles, "max_exp": max_exp, "days": days, "include_internships": include,
            "grad_year": grad_year, "countries": countries, "companies": companies,
            "include_unspecified_batch": _flag(raw, "include_unspecified_batch", current,
                                               "showing jobs that do not mention a batch"),
            # strict countries: when countries are chosen, only jobs located in them are kept (no "remote" or
            # "unclear location" extras)
            "include_remote": False, "include_unknown_location": False}
