"""Transaction locations for the map.

IMPORTANT: the Kaggle dataset has no real geography. Every location this module produces for a demonstration
transaction is SIMULATED: it is a city picked at random from a fixed list, tagged location_source='demo' and is_demo=true.
A simulated location must never be shown as the location of a real cardholder.

When a genuine authorised location feed exists, its rows carry location_source='authorized' and are shown separately.
"""
import hashlib
from dataclasses import dataclass

LOCATION_DEMO = "demo"
LOCATION_AUTHORIZED = "authorized"

# Real city-centre coordinates (used only as the centre of a simulated location, never as a cardholder location).
CITIES = [
    ("Mumbai", "Maharashtra", 19.0760, 72.8777),
    ("Delhi", "Delhi", 28.7041, 77.1025),
    ("Bengaluru", "Karnataka", 12.9716, 77.5946),
    ("Chennai", "Tamil Nadu", 13.0827, 80.2707),
    ("Kolkata", "West Bengal", 22.5726, 88.3639),
    ("Hyderabad", "Telangana", 17.3850, 78.4867),
    ("Pune", "Maharashtra", 18.5204, 73.8567),
    ("Ahmedabad", "Gujarat", 23.0225, 72.5714),
    ("Jaipur", "Rajasthan", 26.9124, 75.7873),
    ("Lucknow", "Uttar Pradesh", 26.8467, 80.9462),
    ("Kochi", "Kerala", 9.9312, 76.2673),
    ("Guwahati", "Assam", 26.1445, 91.7362),
    ("Bhubaneswar", "Odisha", 20.2961, 85.8245),
    ("Chandigarh", "Chandigarh", 30.7333, 76.7794),
    ("Indore", "Madhya Pradesh", 22.7196, 75.8577),
    ("Visakhapatnam", "Andhra Pradesh", 17.6868, 83.2185),
]
# A small spread around the city centre so markers in one city do not overlap exactly.
JITTER_DEGREES = 0.05


@dataclass(frozen=True)
class Location:
    city: str
    state: str
    latitude: float
    longitude: float
    source: str

    @property
    def is_demo(self) -> bool:
        return self.source == LOCATION_DEMO


def _unit(seed_text: str) -> float:
    """Deterministic value in [0, 1) from text. The same transaction always gets the same demo city."""
    return int(hashlib.sha256(seed_text.encode("utf-8")).hexdigest()[:12], 16) / float(16 ** 12)


def demo_location(transaction_key: str) -> Location:
    """A simulated location for a demonstration transaction. Deterministic for a given key."""
    city, state, lat, lon = CITIES[int(_unit(transaction_key + "|city") * len(CITIES)) % len(CITIES)]
    dlat = (_unit(transaction_key + "|lat") - 0.5) * 2 * JITTER_DEGREES
    dlon = (_unit(transaction_key + "|lon") - 0.5) * 2 * JITTER_DEGREES
    return Location(city=city, state=state, latitude=round(lat + dlat, 5), longitude=round(lon + dlon, 5),
                    source=LOCATION_DEMO)


def authorized_location(city: str, state: str, latitude: float, longitude: float) -> Location:
    """A location supplied by an authorised provider. Validated, then labelled as authorised."""
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180):
        raise ValueError("coordinates out of range")
    if not city or len(city) > 120:
        raise ValueError("city is required and must be at most 120 characters")
    return Location(city=city.strip(), state=(state or "").strip()[:120], latitude=float(latitude),
                    longitude=float(longitude), source=LOCATION_AUTHORIZED)


def is_within_india(latitude: float, longitude: float) -> bool:
    """Rough bounding box of India (mainland plus the island territories)."""
    return 6.0 <= latitude <= 37.5 and 68.0 <= longitude <= 98.0
