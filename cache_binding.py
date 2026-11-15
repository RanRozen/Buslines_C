import ctypes
from pathlib import Path

BUS_NAME_LEN = 21
BUS_CACHE_CAPACITY = 64
_C_INT_MIN = -2147483648
_C_INT_MAX = 2147483647


class CacheUpdateError(Exception):
    pass


class BusCacheEntry(ctypes.Structure):
    _fields_ = [
        ("name", ctypes.c_char * BUS_NAME_LEN),
        ("distance", ctypes.c_int),
        ("duration", ctypes.c_int),
        ("frequency", ctypes.c_int),
    ]


_EntryPointer = ctypes.POINTER(BusCacheEntry)

_lib = ctypes.CDLL(str(Path(__file__).resolve().parent / "libbuscache.so"))

_lib.init_cache.argtypes = []
_lib.init_cache.restype = None

_lib.update_cache_from_network.argtypes = [_EntryPointer, ctypes.c_int]
_lib.update_cache_from_network.restype = ctypes.c_int

_lib.get_cached_buses.argtypes = [ctypes.POINTER(ctypes.c_int)]
_lib.get_cached_buses.restype = _EntryPointer


def _require_c_int(value, field_name):
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field_name} must be an int")
    if value < _C_INT_MIN or value > _C_INT_MAX:
        raise OverflowError(f"{field_name} does not fit in a C int")
    return value


def _as_array(buses):
    count = len(buses)
    if count > BUS_CACHE_CAPACITY:
        raise CacheUpdateError("snapshot rejected; cached buses were kept")
    array = (BusCacheEntry * count)()
    for index, bus in enumerate(buses):
        name, distance, duration, frequency = bus
        if not isinstance(name, str):
            raise TypeError("bus name must be a str")
        encoded = name.encode("ascii")
        if len(encoded) >= BUS_NAME_LEN:
            raise CacheUpdateError("snapshot rejected; cached buses were kept")
        array[index].name = encoded
        array[index].distance = _require_c_int(distance, "distance")
        array[index].duration = _require_c_int(duration, "duration")
        array[index].frequency = _require_c_int(frequency, "frequency")
    return array


def init_cache():
    _lib.init_cache()


def update_cache_from_network(buses):
    if buses is None:
        status = _lib.update_cache_from_network(None, 1)
    else:
        array = _as_array(buses)
        status = _lib.update_cache_from_network(array, len(array))
    if status != 0:
        raise CacheUpdateError("snapshot rejected; cached buses were kept")


def get_cached_buses():
    count = ctypes.c_int()
    pointer = _lib.get_cached_buses(ctypes.byref(count))
    if not pointer:
        return []
    buses = []
    for index in range(count.value):
        entry = pointer[index]
        name = entry.name.split(b"\0", 1)[0].decode("ascii")
        buses.append((name, entry.distance, entry.duration, entry.frequency))
    return buses
