import ctypes
from pathlib import Path

NAME_LEN = 21

DISTANCE = 0
DURATION = 1
FREQUENCY = 2

_SORT_TYPES = (DISTANCE, DURATION, FREQUENCY)
_C_INT_MIN = -2147483648
_C_INT_MAX = 2147483647


class BusLine(ctypes.Structure):
    _fields_ = [
        ("name", ctypes.c_char * NAME_LEN),
        ("distance", ctypes.c_int),
        ("duration", ctypes.c_int),
        ("frequency", ctypes.c_int),
    ]


_BusLinePointer = ctypes.POINTER(BusLine)

_lib = ctypes.CDLL(str(Path(__file__).resolve().parent / "libbus.so"))

_lib.bus_quick_sort.argtypes = [_BusLinePointer, _BusLinePointer, ctypes.c_int]
_lib.bus_quick_sort.restype = None

_lib.bus_bubble_sort.argtypes = [_BusLinePointer, _BusLinePointer]
_lib.bus_bubble_sort.restype = None


def _require_c_int(value, field_name):
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{field_name} must be an int")
    if value < _C_INT_MIN or value > _C_INT_MAX:
        raise OverflowError(f"{field_name} does not fit in a C int")
    return value


def _require_bus_name(name):
    if not isinstance(name, str):
        raise TypeError("bus name must be a str")
    if not name:
        raise ValueError("bus name must be non-empty")
    if not all(("a" <= ch <= "z") or ("0" <= ch <= "9") for ch in name):
        raise ValueError("bus name must contain only ASCII lowercase letters and digits")
    encoded = name.encode("ascii")
    if len(encoded) >= NAME_LEN:
        raise ValueError(f"bus name must be shorter than {NAME_LEN} bytes")
    return encoded


def _as_array(buses_list):
    array = (BusLine * len(buses_list))()
    for index, bus in enumerate(buses_list):
        name, distance, duration, frequency = bus
        array[index].name = _require_bus_name(name)
        array[index].distance = _require_c_int(distance, "distance")
        array[index].duration = _require_c_int(duration, "duration")
        array[index].frequency = _require_c_int(frequency, "frequency")
    return array


def _bounds(array):
    start = ctypes.cast(array, _BusLinePointer)
    end_address = ctypes.addressof(array) + (len(array) - 1) * ctypes.sizeof(BusLine)
    end = ctypes.cast(end_address, _BusLinePointer)
    return start, end


def _to_buses(array):
    buses = []
    for item in array:
        name = item.name.split(b"\0", 1)[0].decode("ascii")
        buses.append((name, item.distance, item.duration, item.frequency))
    return buses


def bubble_sort(buses_list):
    array = _as_array(buses_list)
    if len(array) < 2:
        return _to_buses(array)
    start, end = _bounds(array)
    _lib.bus_bubble_sort(start, end)
    return _to_buses(array)


def quick_sort(buses_list, sort_type):
    if sort_type not in _SORT_TYPES:
        raise ValueError("sort_type must be DISTANCE, DURATION, or FREQUENCY")
    array = _as_array(buses_list)
    if len(array) < 2:
        return _to_buses(array)
    start, end = _bounds(array)
    _lib.bus_quick_sort(start, end, sort_type)
    return _to_buses(array)
