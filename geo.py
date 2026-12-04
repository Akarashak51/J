"""
geo.py
Works out which country a job's location text belongs to ("Pune", "Seattle, WA", "US, CA, Santa Clara",
"Raanana, Israel", "Remote - India"), so every user can search the countries they chose.

  detect_countries("Bengaluru, Karnataka")   -> ["India"]
  location_check("Seattle, WA", ["India"])   -> ("no", "United States")
Statuses: yes (in a chosen country) | no (clearly elsewhere) | remote (remote, no country named) | unknown (cannot tell)

The dashboard only lists COUNTRIES (name, code, region). Cities below are used only to recognise a location text;
nobody has to pick them.
"""

import re
from functools import lru_cache

# (name, ISO code, region, [names and places that identify it, lower case])
_DATA: list[tuple[str, str, str, list[str]]] = [
    # ---- Asia ----
    ("India", "IN", "Asia", [
        "india", "bengaluru", "bangalore", "hyderabad", "pune", "mumbai", "navi mumbai", "thane", "new delhi", "delhi",
        "delhi ncr", "ncr", "gurgaon", "gurugram", "noida", "greater noida", "ghaziabad", "faridabad", "chennai",
        "kolkata", "ahmedabad", "gandhinagar", "kochi", "cochin", "thiruvananthapuram", "trivandrum", "coimbatore",
        "madurai", "jaipur", "indore", "bhopal", "bhubaneswar", "chandigarh", "mohali", "nagpur", "lucknow", "kanpur",
        "vadodara", "surat", "visakhapatnam", "vijayawada", "tirupati", "mysuru", "mysore", "mangaluru", "mangalore",
        "hubli", "belagavi", "patna", "ranchi", "guwahati", "dehradun", "panaji", "goa", "karnataka", "maharashtra",
        "telangana", "tamil nadu", "haryana", "uttar pradesh", "gujarat", "kerala", "andhra pradesh", "rajasthan",
        "odisha", "madhya pradesh", "west bengal", "uttarakhand", "jharkhand", "bihar", "assam"]),
    ("China", "CN", "Asia", ["china", "peoples republic of china", "prc", "beijing", "shanghai", "shenzhen", "hangzhou",
                             "guangzhou", "chengdu", "nanjing", "wuhan", "suzhou", "xian", "xi an", "tianjin",
                             "chongqing", "dalian", "qingdao", "xiamen", "zhuhai", "dongguan"]),
    ("Hong Kong", "HK", "Asia", ["hong kong"]),
    ("Taiwan", "TW", "Asia", ["taiwan", "taipei", "hsinchu", "taichung", "kaohsiung"]),
    ("Japan", "JP", "Asia", ["japan", "tokyo", "osaka", "yokohama", "nagoya", "fukuoka", "kyoto", "kobe", "sapporo"]),
    ("South Korea", "KR", "Asia", ["south korea", "republic of korea", "korea", "seoul", "busan", "pangyo",
                                   "incheon", "daejeon", "suwon"]),
    ("Singapore", "SG", "Asia", ["singapore"]),
    ("Malaysia", "MY", "Asia", ["malaysia", "kuala lumpur", "penang", "johor", "cyberjaya", "selangor"]),
    ("Thailand", "TH", "Asia", ["thailand", "bangkok", "chiang mai", "phuket"]),
    ("Vietnam", "VN", "Asia", ["vietnam", "viet nam", "hanoi", "ho chi minh", "saigon", "da nang"]),
    ("Indonesia", "ID", "Asia", ["indonesia", "jakarta", "bali", "surabaya", "bandung"]),
    ("Philippines", "PH", "Asia", ["philippines", "manila", "cebu", "makati", "taguig", "quezon city"]),
    ("Bangladesh", "BD", "Asia", ["bangladesh", "dhaka", "chittagong"]),
    ("Sri Lanka", "LK", "Asia", ["sri lanka", "colombo"]),
    ("Nepal", "NP", "Asia", ["nepal", "kathmandu"]),
    ("Kazakhstan", "KZ", "Asia", ["kazakhstan", "almaty", "astana", "nur sultan"]),
    ("Uzbekistan", "UZ", "Asia", ["uzbekistan", "tashkent"]),
    ("Kyrgyzstan", "KG", "Asia", ["kyrgyzstan", "bishkek"]),
    ("Georgia", "GE", "Asia", ["tbilisi", "batumi", "republic of georgia"]),
    ("Armenia", "AM", "Asia", ["armenia", "yerevan"]),
    # ---- Middle East ----
    ("United Arab Emirates", "AE", "Middle East", ["united arab emirates", "uae", "u.a.e.", "dubai", "abu dhabi",
                                                   "sharjah", "ajman"]),
    ("Saudi Arabia", "SA", "Middle East", ["saudi arabia", "ksa", "riyadh", "jeddah", "dhahran", "al khobar", "neom"]),
    ("Qatar", "QA", "Middle East", ["qatar", "doha"]),
    ("Kuwait", "KW", "Middle East", ["kuwait"]),
    ("Oman", "OM", "Middle East", ["oman", "muscat"]),
    ("Bahrain", "BH", "Middle East", ["bahrain", "manama"]),
    ("Israel", "IL", "Middle East", ["israel", "tel aviv", "raanana", "ra'anana", "haifa", "herzliya", "jerusalem",
                                     "yokneam", "netanya", "petah tikva", "rehovot", "beer sheva"]),
    ("Turkey", "TR", "Middle East", ["turkey", "turkiye", "türkiye", "istanbul", "ankara", "izmir"]),
    ("Jordan", "JO", "Middle East", ["jordan", "amman"]),
    # ---- Europe ----
    ("United Kingdom", "GB", "Europe", ["united kingdom", "uk", "u.k.", "great britain", "england", "scotland", "wales",
                                        "london", "manchester", "birmingham", "edinburgh", "glasgow", "bristol", "leeds",
                                        "belfast", "cardiff", "cambridge uk", "oxford", "reading uk", "sheffield"]),
    ("Ireland", "IE", "Europe", ["republic of ireland", "ireland", "dublin", "cork", "galway", "limerick"]),
    ("Germany", "DE", "Europe", ["germany", "deutschland", "berlin", "munich", "münchen", "hamburg", "frankfurt",
                                 "stuttgart", "cologne", "köln", "düsseldorf", "dusseldorf", "leipzig",
                                 "dresden", "nuremberg", "nürnberg", "karlsruhe", "bonn", "hannover"]),
    ("France", "FR", "Europe", ["france", "paris", "lyon", "toulouse", "sophia antipolis", "grenoble", "nice france",
                                "marseille", "nantes"]),
    ("Netherlands", "NL", "Europe", ["the netherlands", "netherlands", "holland", "amsterdam", "rotterdam", "eindhoven",
                                     "utrecht", "the hague", "delft"]),
    ("Belgium", "BE", "Europe", ["belgium", "brussels", "antwerp", "ghent", "leuven"]),
    ("Luxembourg", "LU", "Europe", ["luxembourg"]),
    ("Switzerland", "CH", "Europe", ["switzerland", "zurich", "zürich", "geneva", "basel", "lausanne", "zug",
                                     "bern"]),
    ("Austria", "AT", "Europe", ["austria", "vienna", "wien", "graz", "linz", "salzburg"]),
    ("Italy", "IT", "Europe", ["italy", "milan", "rome", "turin", "bologna", "naples"]),
    ("Spain", "ES", "Europe", ["spain", "madrid", "barcelona", "valencia", "seville", "malaga", "bilbao"]),
    ("Portugal", "PT", "Europe", ["portugal", "lisbon", "porto", "braga"]),
    ("Sweden", "SE", "Europe", ["sweden", "stockholm", "gothenburg", "malmö", "malmo", "lund"]),
    ("Norway", "NO", "Europe", ["norway", "oslo", "bergen", "trondheim"]),
    ("Denmark", "DK", "Europe", ["denmark", "copenhagen", "aarhus", "odense"]),
    ("Finland", "FI", "Europe", ["finland", "helsinki", "espoo", "tampere", "oulu"]),
    ("Iceland", "IS", "Europe", ["iceland", "reykjavik"]),
    ("Poland", "PL", "Europe", ["poland", "warsaw", "krakow", "kraków", "wroclaw", "wrocław", "gdansk",
                                "poznan", "lodz"]),
    ("Czech Republic", "CZ", "Europe", ["czech republic", "czechia", "prague", "brno", "ostrava"]),
    ("Slovakia", "SK", "Europe", ["slovakia", "bratislava", "kosice"]),
    ("Hungary", "HU", "Europe", ["hungary", "budapest", "debrecen"]),
    ("Romania", "RO", "Europe", ["romania", "bucharest", "cluj", "cluj-napoca", "iasi", "timisoara", "brasov"]),
    ("Bulgaria", "BG", "Europe", ["bulgaria", "sofia", "plovdiv", "varna"]),
    ("Greece", "GR", "Europe", ["greece", "athens", "thessaloniki"]),
    ("Croatia", "HR", "Europe", ["croatia", "zagreb", "split croatia"]),
    ("Slovenia", "SI", "Europe", ["slovenia", "ljubljana"]),
    ("Serbia", "RS", "Europe", ["serbia", "belgrade", "novi sad"]),
    ("Estonia", "EE", "Europe", ["estonia", "tallinn", "tartu"]),
    ("Latvia", "LV", "Europe", ["latvia", "riga"]),
    ("Lithuania", "LT", "Europe", ["lithuania", "vilnius", "kaunas"]),
    ("Ukraine", "UA", "Europe", ["ukraine", "kyiv", "kiev", "lviv", "kharkiv"]),
    ("Russia", "RU", "Europe", ["russia", "russian federation", "moscow", "saint petersburg", "st petersburg",
                                "st. petersburg", "novosibirsk", "kazan", "yekaterinburg", "nizhny novgorod"]),
    ("Belarus", "BY", "Europe", ["belarus", "minsk"]),
    ("Cyprus", "CY", "Europe", ["cyprus", "nicosia", "limassol"]),
    ("Malta", "MT", "Europe", ["malta", "valletta"]),
    # ---- Americas ----
    ("United States", "US", "Americas", [
        "united states of america", "united states", "usa", "u.s.a.", "u.s.", "us", "seattle", "san francisco",
        "san jose", "new york", "austin", "boston", "chicago", "los angeles", "san diego", "santa clara", "sunnyvale",
        "mountain view", "palo alto", "redmond", "bellevue", "atlanta", "dallas", "houston", "denver", "raleigh",
        "durham", "pittsburgh", "philadelphia", "washington dc", "washington d.c.", "portland", "phoenix",
        "minneapolis", "detroit", "salt lake city", "san mateo", "menlo park", "cupertino", "fremont", "irvine",
        "boulder", "nashville", "miami", "orlando", "charlotte", "indianapolis", "california", "texas", "new jersey",
        "massachusetts", "virginia", "florida", "illinois", "colorado", "oregon", "north carolina",
        "washington state", "arizona", "ohio", "michigan", "pennsylvania", "new york city", "nyc", "remote us"]),
    ("Canada", "CA", "Americas", ["canada", "toronto", "vancouver", "montreal", "ottawa", "calgary", "edmonton",
                                  "waterloo", "ontario", "british columbia", "quebec", "alberta", "mississauga",
                                  "kitchener", "halifax", "winnipeg"]),
    ("Mexico", "MX", "Americas", ["mexico", "guadalajara", "mexico city", "monterrey", "querétaro", "queretaro"]),
    ("Brazil", "BR", "Americas", ["brazil", "brasil", "são paulo", "sao paulo", "rio de janeiro", "curitiba",
                                  "belo horizonte", "florianópolis"]),
    ("Argentina", "AR", "Americas", ["argentina", "buenos aires", "córdoba argentina"]),
    ("Chile", "CL", "Americas", ["chile", "santiago chile", "santiago"]),
    ("Colombia", "CO", "Americas", ["colombia", "bogota", "bogotá", "medellín", "medellin"]),
    ("Peru", "PE", "Americas", ["peru", "lima peru"]),
    ("Costa Rica", "CR", "Americas", ["costa rica", "san josé costa rica", "heredia"]),
    ("Uruguay", "UY", "Americas", ["uruguay", "montevideo"]),
    # ---- Oceania ----
    ("Australia", "AU", "Oceania", ["australia", "sydney", "melbourne", "brisbane", "perth australia", "canberra",
                                    "adelaide"]),
    ("New Zealand", "NZ", "Oceania", ["new zealand", "auckland", "wellington", "christchurch"]),
    # ---- Africa ----
    ("South Africa", "ZA", "Africa", ["south africa", "johannesburg", "cape town", "pretoria", "durban"]),
    ("Egypt", "EG", "Africa", ["egypt", "cairo", "alexandria"]),
    ("Nigeria", "NG", "Africa", ["nigeria", "lagos", "abuja"]),
    ("Kenya", "KE", "Africa", ["kenya", "nairobi"]),
    ("Ghana", "GH", "Africa", ["ghana", "accra"]),
    ("Morocco", "MA", "Africa", ["morocco", "casablanca", "rabat"]),
    ("Rwanda", "RW", "Africa", ["rwanda", "kigali"]),
    ("Mauritius", "MU", "Africa", ["mauritius", "port louis"]),
]

# Countries shown first on the dashboard (the usual destinations for an Indian engineering graduate).
POPULAR = ["India", "United States", "United Kingdom", "Canada", "Germany", "Singapore", "United Arab Emirates",
           "Australia", "Netherlands", "Ireland"]
REGION_ORDER = ["Asia", "Middle East", "Europe", "Americas", "Oceania", "Africa"]

COUNTRIES: dict[str, list[str]] = {name: words for name, _code, _region, words in _DATA}
COUNTRY_NAMES = list(COUNTRIES)
COUNTRY_CODES = {name: code for name, code, _r, _w in _DATA}
COUNTRY_REGIONS = {name: region for name, _c, region, _w in _DATA}
_CANONICAL = {name.lower(): name for name in COUNTRIES}
_CANONICAL.update({code.lower(): name for name, code in COUNTRY_CODES.items()})

# Texts that would otherwise be misread (a US state is not the country of the same name).
_REWRITES = (("northern ireland", "uk"), ("new mexico", "usa"), ("west virginia", "usa"))


def catalogue() -> list[dict]:
    """What the dashboard lists: country, code and region only (no cities), popular ones flagged."""
    return [{"name": n, "code": c, "region": r, "popular": n in POPULAR} for n, c, r, _w in _DATA]


def normalize_country(value: object) -> str | None:
    """'india', 'IN' or 'India' -> 'India'. None if it is not a known country."""
    if not isinstance(value, str):
        return None
    return _CANONICAL.get(" ".join(value.split()).lower())


US_STATE_CODES = ("AL|AK|AZ|AR|CO|CT|FL|GA|HI|IA|IL|KS|KY|LA|MD|ME|MI|MN|MO|MS|MT|NC|ND|NE|NH|NJ|NM|NV|NY|OH|OK|OR|PA|RI|SC|SD|"
                  "TN|TX|UT|VA|VT|WA|WI|WV|WY|DC|MA")           # IN, ID, DE and CA are ambiguous and handled separately
US_CODE_RE = re.compile(rf"(?:,|\bUS\b|\bUSA\b)\s*(?:{US_STATE_CODES})\b")
CA_CODE_RE = re.compile(r"(?:,|\bUS\b|\bUSA\b)\s*CA\b")        # ", CA" is California unless Canada is named
CANADA_CODE_RE = re.compile(r",\s*(?:ON|BC|QC|AB|MB|SK|NS|NB)\b")
REMOTE_RE = re.compile(r"\bremote\b|work from home|\banywhere\b|\bwfh\b")

# One regex for every place name: a single pass over the text instead of one search per country.
_WORD_TO_COUNTRY: dict[str, str] = {}
for _name, _words in COUNTRIES.items():
    for _w in _words:
        _WORD_TO_COUNTRY.setdefault(_w, _name)
_ALL_WORDS_RE = re.compile(
    r"(?<![a-zÀ-ɏ])(?:" + "|".join(re.escape(w) for w in sorted(_WORD_TO_COUNTRY, key=len, reverse=True))
    + r")(?![a-zÀ-ɏ])")
_ORDER = {name: i for i, name in enumerate(COUNTRY_NAMES)}


@lru_cache(maxsize=20000)
def _detect(location: str) -> tuple[str, ...]:
    raw = location
    lowered = raw.lower()
    for old, new in _REWRITES:
        if old in lowered and old != new:
            lowered = lowered.replace(old, new)
    found = {_WORD_TO_COUNTRY[m.group(0)] for m in _ALL_WORDS_RE.finditer(lowered)}
    if "United States" not in found and (US_CODE_RE.search(raw) or (
            CA_CODE_RE.search(raw) and "Canada" not in found and not CANADA_CODE_RE.search(raw))):
        found.add("United States")
    if "Canada" not in found and CANADA_CODE_RE.search(raw):
        found.add("Canada")
    return tuple(sorted(found, key=_ORDER.__getitem__))


def detect_countries(location: str) -> list[str]:
    """Countries named or implied by a location text, in catalogue order. Empty = cannot tell."""
    if not location or not location.strip():
        return []
    return list(_detect(location))


def location_check(location: str, chosen: list[str] | None) -> tuple[str, str]:
    """(status, label) for a job location against the countries the user chose.
    No chosen countries means 'any country': everything is 'yes'."""
    found = detect_countries(location)
    if not chosen:
        return ("yes", ", ".join(found))
    if found:
        return ("yes" if set(found) & set(chosen) else "no", ", ".join(found))
    if REMOTE_RE.search((location or "").lower()):
        return "remote", "Remote"
    return "unknown", ""


def location_allowed(location: str, chosen: list[str] | None, include_remote: bool = True,
                     include_unknown: bool = True) -> bool:
    """Should a job at this location be kept for a user who chose these countries?"""
    status, _ = location_check(location, chosen)
    return {"yes": True, "no": False, "remote": include_remote, "unknown": include_unknown}[status]
