"""
geo.py
Works out which country a job's location text belongs to ("Pune", "Seattle, WA", "US, CA, Santa Clara",
"Raanana, Israel", "Remote - India"), so the dashboard can search one country at a time.

  detect_countries("Bengaluru, Karnataka")   -> ["India"]
  location_check("Seattle, WA", ["India"])   -> ("no", "United States")
Statuses: yes (in a chosen country) | no (clearly elsewhere) | remote (remote, no country named) | unknown (cannot tell)
"""

import re

# country -> names and places that identify it (lower case)
COUNTRIES: dict[str, list[str]] = {
    "India": ["india", "bengaluru", "bangalore", "hyderabad", "pune", "mumbai", "navi mumbai", "new delhi", "delhi", "gurgaon",
              "gurugram", "noida", "greater noida", "chennai", "kolkata", "ahmedabad", "kochi", "cochin", "thiruvananthapuram",
              "trivandrum", "coimbatore", "jaipur", "indore", "bhubaneswar", "chandigarh", "mohali", "nagpur", "lucknow",
              "vadodara", "surat", "visakhapatnam", "mysuru", "mysore", "karnataka", "maharashtra", "telangana", "tamil nadu",
              "haryana", "uttar pradesh", "gujarat", "kerala", "andhra pradesh", "rajasthan", "odisha"],
    "United States": ["united states of america", "united states", "usa", "u.s.a.", "u.s.", "us", "seattle", "san francisco",
                      "san jose", "new york", "austin", "boston", "chicago", "los angeles", "san diego", "santa clara", "sunnyvale",
                      "mountain view", "palo alto", "redmond", "bellevue", "atlanta", "dallas", "houston", "denver", "raleigh",
                      "durham", "pittsburgh", "philadelphia", "washington dc", "washington d.c.", "portland", "phoenix",
                      "minneapolis", "detroit", "salt lake city", "san mateo", "menlo park", "cupertino", "fremont", "irvine",
                      "boulder", "nashville", "miami", "orlando", "charlotte", "indianapolis", "california", "texas", "new jersey",
                      "massachusetts", "virginia", "florida", "georgia", "illinois", "colorado", "oregon", "north carolina"],
    "United Kingdom": ["united kingdom", "uk", "u.k.", "great britain", "england", "scotland", "wales", "london", "manchester",
                       "birmingham", "edinburgh", "glasgow", "bristol", "leeds", "belfast", "cardiff"],
    "Canada": ["canada", "toronto", "vancouver", "montreal", "ottawa", "calgary", "edmonton", "waterloo", "ontario",
               "british columbia", "quebec", "alberta"],
    "Germany": ["germany", "deutschland", "berlin", "munich", "m\u00fcnchen", "hamburg", "frankfurt", "stuttgart", "cologne",
                "k\u00f6ln", "d\u00fcsseldorf", "dusseldorf", "leipzig", "dresden"],
    "Singapore": ["singapore"],
    "United Arab Emirates": ["united arab emirates", "uae", "u.a.e.", "dubai", "abu dhabi", "sharjah"],
    "Australia": ["australia", "sydney", "melbourne", "brisbane", "perth", "canberra", "adelaide"],
    "Netherlands": ["the netherlands", "netherlands", "holland", "amsterdam", "rotterdam", "eindhoven", "utrecht", "the hague"],
    "Ireland": ["republic of ireland", "ireland", "dublin", "cork", "galway", "limerick"],
    "France": ["france", "paris", "lyon", "toulouse", "sophia antipolis"],
    "Spain": ["spain", "madrid", "barcelona"],
    "Poland": ["poland", "warsaw", "krakow", "krak\u00f3w", "wroclaw", "wroc\u0142aw", "gdansk"],
    "Romania": ["romania", "bucharest", "cluj", "cluj-napoca", "iasi", "timisoara"],
    "Israel": ["israel", "tel aviv", "raanana", "ra'anana", "haifa", "herzliya", "jerusalem", "yokneam", "netanya"],
    "Japan": ["japan", "tokyo", "osaka"],
    "China": ["china", "beijing", "shanghai", "shenzhen", "hangzhou"],
    "Switzerland": ["switzerland", "zurich", "z\u00fcrich", "geneva", "basel"],
    "Sweden": ["sweden", "stockholm", "gothenburg"],
    "Philippines": ["philippines", "manila", "cebu"],
    "Malaysia": ["malaysia", "kuala lumpur", "penang"],
    "Saudi Arabia": ["saudi arabia", "riyadh", "jeddah"],
    "Brazil": ["brazil", "s\u00e3o paulo", "sao paulo"],
    "Mexico": ["mexico", "guadalajara", "mexico city"],
    "Italy": ["italy", "milan", "rome", "turin"],
}
COUNTRY_NAMES = list(COUNTRIES)

US_STATE_CODES = ("AL|AK|AZ|AR|CO|CT|FL|GA|HI|IA|IL|KS|KY|LA|MD|ME|MI|MN|MO|MS|MT|NC|ND|NE|NH|NJ|NM|NV|NY|OH|OK|OR|PA|RI|SC|SD|"
                  "TN|TX|UT|VA|VT|WA|WI|WV|WY|DC|MA")           # IN, ID, DE and CA are ambiguous and handled separately
US_CODE_RE = re.compile(rf"(?:,|\bUS\b|\bUSA\b)\s*(?:{US_STATE_CODES})\b")
CA_CODE_RE = re.compile(r"(?:,|\bUS\b|\bUSA\b)\s*CA\b")        # ", CA" is California unless Canada is named
CANADA_CODE_RE = re.compile(r",\s*(?:ON|BC|QC|AB|MB|SK|NS|NB)\b")

_PATTERNS = {name: re.compile(r"(?<![a-z\u00c0-\u024f])(?:" + "|".join(re.escape(w) for w in sorted(words, key=len, reverse=True)) + r")(?![a-z\u00c0-\u024f])")
             for name, words in COUNTRIES.items()}


def detect_countries(location: str) -> list[str]:
    """Countries named or implied by a location text, in the order of COUNTRY_NAMES. Empty = cannot tell."""
    if not location or not location.strip():
        return []
    raw = location
    lowered = raw.lower().replace("northern ireland", "uk")
    found = [name for name, pattern in _PATTERNS.items() if pattern.search(lowered)]
    if "United States" not in found and (US_CODE_RE.search(raw) or (CA_CODE_RE.search(raw) and "Canada" not in found
                                                                      and not CANADA_CODE_RE.search(raw))):
        found.append("United States")
    if "Canada" not in found and CANADA_CODE_RE.search(raw):
        found.append("Canada")
    return [name for name in COUNTRY_NAMES if name in found]


def location_check(location: str, chosen: list[str]) -> tuple[str, str]:
    """(status, label) for a job location against the countries the user chose."""
    found = detect_countries(location)
    if found:
        return ("yes" if set(found) & set(chosen) else "no", ", ".join(found))
    if re.search(r"\bremote\b|work from home|\banywhere\b", (location or "").lower()):
        return "remote", "Remote"
    return "unknown", ""
