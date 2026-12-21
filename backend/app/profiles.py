"""Rules for user profiles: diets, allergens and cities.

Everything a user types (or a test sends) is normalised here, so the rest of the
code only ever sees the canonical values below.
"""

DIETS = ("veg", "jain", "eggetarian", "nonveg")

_DIET_ALIASES = {
    "vegetarian": "veg",
    "pure veg": "veg",
    "non-veg": "nonveg",
    "non veg": "nonveg",
    "non_veg": "nonveg",
    "nonvegetarian": "nonveg",
    "non-vegetarian": "nonveg",
    "eggitarian": "eggetarian",
    "egg": "eggetarian",
}

# The seven allergens that appear in dishes.json.
ALLERGENS = ("dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish")

# Synonyms map to one or more canonical allergens. When a word is ambiguous we
# pick the safer reading: "nuts" blocks both peanuts and tree nuts.
_ALLERGEN_ALIASES: dict[str, list[str]] = {
    "peanuts": ["peanut"],
    "groundnut": ["peanut"],
    "groundnuts": ["peanut"],
    "tree nut": ["tree_nut"],
    "tree nuts": ["tree_nut"],
    "tree_nuts": ["tree_nut"],
    "treenut": ["tree_nut"],
    "nut": ["peanut", "tree_nut"],
    "nuts": ["peanut", "tree_nut"],
    "milk": ["dairy"],
    "lactose": ["dairy"],
    "wheat": ["gluten"],
    "eggs": ["egg"],
    "soya": ["soy"],
    "shrimp": ["shellfish"],
    "prawn": ["shellfish"],
    "prawns": ["shellfish"],
    "crab": ["shellfish"],
    "seafood": ["shellfish"],
}

# City centres, used as the delivery point when a user gives a city but no coordinates.
CITY_CENTRES: dict[str, tuple[float, float]] = {
    "Bengaluru": (12.9716, 77.5946),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Hyderabad": (17.3850, 78.4867),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}

_CITY_ALIASES = {
    "bangalore": "Bengaluru",
    "bengaluru": "Bengaluru",
    "bombay": "Mumbai",
    "mumbai": "Mumbai",
    "delhi": "Delhi",
    "new delhi": "Delhi",
    "hyderabad": "Hyderabad",
    "secunderabad": "Hyderabad",
    "chennai": "Chennai",
    "madras": "Chennai",
    "pune": "Pune",
    "poona": "Pune",
}


def normalize_diet(value: str) -> str:
    key = value.strip().lower()
    key = _DIET_ALIASES.get(key, key)
    if key not in DIETS:
        raise ValueError(f"diet must be one of {', '.join(DIETS)}")
    return key


def normalize_allergens(values: list[str]) -> list[str]:
    """Return a sorted, de-duplicated list of canonical allergen names.

    Unknown words are kept (lower-cased, spaces as underscores) rather than
    rejected: dropping an allergen a user told us about would be the unsafe choice.
    """
    result: set[str] = set()
    for raw in values:
        key = raw.strip().lower()
        if not key:
            continue
        if key in _ALLERGEN_ALIASES:
            result.update(_ALLERGEN_ALIASES[key])
        else:
            result.add(key.replace(" ", "_").replace("-", "_"))
    return sorted(result)


def normalize_city(value: str) -> str:
    city = _CITY_ALIASES.get(value.strip().lower())
    if city is None:
        raise ValueError(f"city must be one of {', '.join(CITY_CENTRES)}")
    return city
