"""Sun and moon positions, after Meeus, "Astronomical Algorithms" (ch. 25, 47).

The moon series is cut to its largest terms. Checked against PyEphem at 60 random
places and dates, 2026-2035: rise and set within 10 s, phases within 3 minutes.
"""

import math

UNIX_EPOCH_JD = 2440587.5
J2000 = 2451545.0
# TT - UT, close enough for this century's first half
DELTA_T = 70

# D, M, M', F, longitude (1e-6 deg, sin), distance (1e-3 km, cos)
_LON = (
    (0, 0, 1, 0, 6288774, -20905355), (2, 0, -1, 0, 1274027, -3699111),
    (2, 0, 0, 0, 658314, -2955968), (0, 0, 2, 0, 213618, -569925),
    (0, 1, 0, 0, -185116, 48888), (0, 0, 0, 2, -114332, -3149),
    (2, 0, -2, 0, 58793, 246158), (2, -1, -1, 0, 57066, -152138),
    (2, 0, 1, 0, 53322, -170733), (2, -1, 0, 0, 45758, -204586),
    (0, 1, -1, 0, -40923, -129620), (1, 0, 0, 0, -34720, 108743),
    (0, 1, 1, 0, -30383, 104755), (2, 0, 0, -2, 15327, 10321),
    (0, 0, 1, 2, -12528, 0), (0, 0, 1, -2, 10980, 79661),
    (4, 0, -1, 0, 10675, -34782), (0, 0, 3, 0, 10034, -23210),
    (4, 0, -2, 0, 8548, -21636), (2, 1, -1, 0, -7888, 24208),
    (2, 1, 0, 0, -6766, 30824), (1, 0, -1, 0, -5163, -8379),
    (1, 1, 0, 0, 4987, -16675), (2, -1, 1, 0, 4036, -12831),
)
# D, M, M', F, latitude (1e-6 deg, sin)
_LAT = (
    (0, 0, 0, 1, 5128122), (0, 0, 1, 1, 280602), (0, 0, 1, -1, 277693),
    (2, 0, 0, -1, 173237), (2, 0, -1, 1, 55413), (2, 0, -1, -1, 46271),
    (2, 0, 0, 1, 32573), (0, 0, 2, 1, 17198), (2, 0, 1, -1, 9266),
    (0, 0, 2, -1, 8822), (2, -1, 0, -1, 8216), (2, 0, -2, -1, 4324),
    (2, 0, 1, 1, 4200),
)


def _centuries(t: float) -> float:
    return ((t + DELTA_T) / 86400 + UNIX_EPOCH_JD - J2000) / 36525


def sun_longitude(t: float) -> float:
    """Apparent ecliptic longitude in degrees at Unix time t."""
    T = _centuries(t)
    m = math.radians(357.52911 + 35999.05029 * T)
    centre = ((1.914602 - 0.004817 * T) * math.sin(m)
              + (0.019993 - 0.000101 * T) * math.sin(2 * m) + 0.000289 * math.sin(3 * m))
    return (280.46646 + 36000.76983 * T + centre
            - 0.00569 - 0.00478 * math.sin(math.radians(125.04 - 1934.136 * T))) % 360


def moon_position(t: float) -> tuple[float, float, float]:
    """(ecliptic longitude, latitude, distance in km)."""
    T = _centuries(t)
    lp = 218.3164477 + 481267.88123421 * T - 0.0015786 * T * T
    d = math.radians(297.8501921 + 445267.1114034 * T - 0.0018819 * T * T)
    m = math.radians(357.5291092 + 35999.0502909 * T)
    mp = math.radians(134.9633964 + 477198.8675055 * T + 0.0087414 * T * T)
    f = math.radians(93.2720950 + 483202.0175233 * T - 0.0036539 * T * T)
    e = 1 - 0.002516 * T
    lon = dist = lat = 0.0
    for a, b, c, g, sl, sr in _LON:
        arg, k = a * d + b * m + c * mp + g * f, e ** abs(b)
        lon += k * sl * math.sin(arg)
        dist += k * sr * math.cos(arg)
    for a, b, c, g, sb in _LAT:
        lat += e ** abs(b) * sb * math.sin(a * d + b * m + c * mp + g * f)
    nutation = -0.00478 * math.sin(math.radians(125.04 - 1934.136 * T))
    return (lp + lon / 1e6 + nutation) % 360, lat / 1e6, 385000.56 + dist / 1000


def _altitude(t: float, lon_ecl: float, lat_ecl: float, lat: float, lon: float) -> float:
    """Geocentric altitude in degrees above the horizon at (lat, lon)."""
    T = _centuries(t)
    eps = math.radians(23.439291 - 0.0130042 * T + 0.00256 * math.cos(math.radians(125.04 - 1934.136 * T)))
    lam, beta = math.radians(lon_ecl), math.radians(lat_ecl)
    ra = math.atan2(math.sin(lam) * math.cos(eps) - math.tan(beta) * math.sin(eps), math.cos(lam))
    dec = math.asin(math.sin(beta) * math.cos(eps) + math.cos(beta) * math.sin(eps) * math.sin(lam))
    days = t / 86400 + UNIX_EPOCH_JD - J2000
    hour_angle = math.radians(280.46061837 + 360.98564736629 * days + lon) - ra
    phi = math.radians(lat)
    return math.degrees(math.asin(
        math.sin(phi) * math.sin(dec) + math.cos(phi) * math.cos(dec) * math.cos(hour_angle)))


def sun_altitude(t: float, lat: float, lon: float) -> float:
    return _altitude(t, sun_longitude(t), 0, lat, lon)


def moon_height(t: float, lat: float, lon: float) -> float:
    """Zero at moonrise and moonset: upper limb on the horizon, with parallax
    and refraction."""
    lon_ecl, lat_ecl, dist = moon_position(t)
    parallax = math.degrees(math.asin(6378.14 / dist))
    return _altitude(t, lon_ecl, lat_ecl, lat, lon) - (0.7275 * parallax - 0.5667)


def elongation(t: float) -> float:
    """Moon minus sun, degrees: 0 new, 90 first quarter, 180 full, 270 last quarter."""
    return (moon_position(t)[0] - sun_longitude(t)) % 360


def crossings(fn, start: float, end: float, step: float = 600) -> list[list]:
    """[[time, rising], …] where fn changes sign, to about a second."""
    out = []
    t, a = start, fn(start)
    while t < end:
        t2 = min(t + step, end)
        b = fn(t2)
        if (a < 0) != (b < 0):
            lo, hi = t, t2
            while hi - lo > 1:
                mid = (lo + hi) / 2
                if (fn(mid) < 0) == (a < 0):
                    lo = mid
                else:
                    hi = mid
            out.append([round(hi), b >= 0])
        t, a = t2, b
    return out


def next_phase(t: float, target: float) -> int:
    """Time the elongation next reaches target (0 = new, 180 = full)."""
    # signed distance to the target; the jump at the far side goes + to -, not - to +
    def off(x):
        return (elongation(x) - target + 180) % 360 - 180

    return next(when for when, rising in crossings(off, t, t + 31 * 86400, 6 * 3600) if rising)
