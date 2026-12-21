"""Distance and delivery-time maths.

Delivery ETA = prep time + travel time (the contest's definition).
Travel time comes from the straight-line (haversine) distance at an average
city riding speed, plus a fixed allowance for pickup and parking.
"""

import math

AVG_SPEED_KMPH = 20.0  # typical two-wheeler speed in Indian city traffic
PICKUP_DROP_MINUTES = 5  # walking to the counter, finding the building, etc.
EARTH_RADIUS_KM = 6371.0


def haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    """Great-circle distance between two points, in kilometres."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def travel_minutes(distance_km: float) -> int:
    return math.ceil(distance_km / AVG_SPEED_KMPH * 60) + PICKUP_DROP_MINUTES


def eta_minutes(prep_minutes: int, distance_km: float) -> int:
    return prep_minutes + travel_minutes(distance_km)
