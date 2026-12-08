"""
Automated test suite for bus_binding.py (Part A of the assignment).
Works with pytest (`pytest test_bus_binding.py`) and standard Python (`python test_bus_binding.py`).
"""

try:
    import pytest
except ImportError:
    import re

    class _MockPytest:
        class raises:
            def __init__(self, expected_exception, match=None):
                self.expected = expected_exception
                self.match = match

            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_val, exc_tb):
                if exc_type is None:
                    raise AssertionError(f"Expected {self.expected.__name__} but no exception was raised.")
                if not issubclass(exc_type, self.expected):
                    return False
                if self.match and not re.search(self.match, str(exc_val)):
                    raise AssertionError(f"Exception message '{exc_val}' did not match pattern '{self.match}'.")
                return True

    pytest = _MockPytest()
from bus_binding import bubble_sort, quick_sort, DISTANCE, DURATION, FREQUENCY

# Sample realistic bus data for testing
SAMPLE_BUSES = [
    ("68", 280, 24, 8),
    ("14", 180, 22, 10),
    ("9", 350, 18, 12),
    ("19", 120, 32, 6),
]


# ==============================================================================
# Standard Sort Functionality Tests
# ==============================================================================

def test_sort_by_distance():
    """Verify that buses are correctly sorted in ascending order of distance."""
    sorted_buses = quick_sort(SAMPLE_BUSES, DISTANCE)
    distances = [b[1] for b in sorted_buses]
    assert distances == [120, 180, 280, 350]
    assert sorted_buses[0][0] == "19"
    assert sorted_buses[-1][0] == "9"


def test_sort_by_duration():
    """Verify that buses are correctly sorted in ascending order of duration."""
    sorted_buses = quick_sort(SAMPLE_BUSES, DURATION)
    durations = [b[2] for b in sorted_buses]
    assert durations == [18, 22, 24, 32]
    assert sorted_buses[0][0] == "9"
    assert sorted_buses[-1][0] == "19"


def test_sort_by_frequency():
    """Verify that buses are correctly sorted in ascending order of frequency."""
    sorted_buses = quick_sort(SAMPLE_BUSES, FREQUENCY)
    frequencies = [b[3] for b in sorted_buses]
    assert frequencies == [6, 8, 10, 12]
    assert sorted_buses[0][0] == "19"
    assert sorted_buses[-1][0] == "9"


def test_data_preservation():
    """Verify that sorting preserves all elements and does not corrupt any tuple fields."""
    sorted_buses = quick_sort(SAMPLE_BUSES, DURATION)
    assert len(sorted_buses) == len(SAMPLE_BUSES)
    assert set(sorted_buses) == set(SAMPLE_BUSES)


# ==============================================================================
# Edge Cases: List Sizes & Structural Edge Cases
# ==============================================================================

def test_edge_case_empty_list():
    """Edge Case: An empty list should return an empty list without calling C or crashing."""
    assert quick_sort([], DISTANCE) == []
    assert quick_sort([], DURATION) == []
    assert quick_sort([], FREQUENCY) == []


def test_edge_case_single_element():
    """Edge Case: A single element list is already sorted; should return unchanged."""
    single = [("68", 120, 24, 8)]
    assert quick_sort(single, DURATION) == single


def test_edge_case_two_elements_reversed():
    """Edge Case: Exactly two elements in reversed order."""
    two_buses = [("b", 200, 30, 10), ("a", 100, 20, 5)]
    sorted_buses = quick_sort(two_buses, DISTANCE)
    assert sorted_buses == [("a", 100, 20, 5), ("b", 200, 30, 10)]


def test_edge_case_already_sorted():
    """Edge Case: Input list is already sorted. Quick sort should leave it unchanged."""
    already_sorted = [
        ("a", 10, 10, 5),
        ("b", 20, 15, 10),
        ("c", 30, 20, 15),
    ]
    assert quick_sort(already_sorted, DISTANCE) == already_sorted


def test_edge_case_reverse_sorted():
    """Edge Case: Input list is strictly descending. Worst-case scenario for naive quick sort."""
    reverse_sorted = [
        ("c", 300, 30, 15),
        ("b", 200, 20, 10),
        ("a", 100, 10, 5),
    ]
    expected = [
        ("a", 100, 10, 5),
        ("b", 200, 20, 10),
        ("c", 300, 30, 15),
    ]
    assert quick_sort(reverse_sorted, DISTANCE) == expected


def test_edge_case_identical_values_ties():
    """Edge Case: Multiple buses have identical sort keys (e.g. identical duration)."""
    ties = [
        ("line1", 200, 25, 10),
        ("line2", 100, 25, 15),
        ("line3", 300, 25, 5),
    ]
    sorted_buses = quick_sort(ties, DURATION)
    assert len(sorted_buses) == 3
    assert all(b[2] == 25 for b in sorted_buses)
    assert set(b[0] for b in sorted_buses) == {"line1", "line2", "line3"}


# ==============================================================================
# Edge Cases: Type Safety, Boundaries & Invalid Inputs
# ==============================================================================

def test_edge_case_invalid_sort_type():
    """Edge Case: Invalid sort_type (not 0, 1, or 2) must raise ValueError."""
    with pytest.raises(ValueError, match="sort_type must be DISTANCE, DURATION, or FREQUENCY"):
        quick_sort(SAMPLE_BUSES, 99)

    with pytest.raises(ValueError, match="sort_type must be DISTANCE, DURATION, or FREQUENCY"):
        quick_sort(SAMPLE_BUSES, -1)


def test_edge_case_invalid_bus_name_type():
    """Edge Case: Bus name is not a string (e.g., an int) must raise TypeError."""
    invalid_data = [(68, 120, 24, 8)]
    with pytest.raises(TypeError, match="bus name must be a str"):
        quick_sort(invalid_data, DURATION)


def test_edge_case_bus_name_too_long():
    """Edge Case: Bus name >= 21 characters exceeds C struct buffer size, must raise ValueError."""
    name_21_chars = "a" * 21
    with pytest.raises(ValueError, match="must be shorter than 21 bytes"):
        quick_sort([(name_21_chars, 100, 20, 10)], DURATION)


def test_edge_case_float_rejected():
    """Edge Case: Passing a float instead of C int must raise TypeError."""
    with pytest.raises(TypeError, match="distance must be an int"):
        quick_sort([("68", 120.5, 24, 8)], DISTANCE)


def test_edge_case_boolean_rejected():
    """Edge Case: Passing a boolean (bool is a subclass of int in Python) must raise TypeError."""
    with pytest.raises(TypeError, match="duration must be an int"):
        quick_sort([("68", 120, True, 8)], DURATION)


def test_edge_case_integer_overflow():
    """Edge Case: Integers exceeding 32-bit signed C range must raise OverflowError."""
    overflow_val = 2147483648  # 2^31
    with pytest.raises(OverflowError, match="does not fit in a C int"):
        quick_sort([("68", overflow_val, 24, 8)], DISTANCE)


# ==============================================================================
# Bubble Sort by Name Functionality & Edge Cases
# ==============================================================================

def test_bubble_sort_by_name():
    """Verify that bus_bubble_sort orders buses lexicographically by name (strcmp)."""
    unsorted = [
        ("9a", 300, 18, 12),
        ("68", 280, 24, 8),
        ("14a", 180, 22, 10),
        ("7", 150, 26, 10),
        ("14", 200, 20, 10),
    ]
    sorted_buses = bubble_sort(unsorted)
    names = [b[0] for b in sorted_buses]
    assert names == ["14", "14a", "68", "7", "9a"]
    assert set(sorted_buses) == set(unsorted)


def test_bubble_sort_already_sorted():
    """Edge Case: Already sorted list by name should remain unchanged."""
    already_sorted = [
        ("alice", 100, 15, 10),
        ("charlie", 200, 20, 12),
        ("dan", 300, 25, 15),
    ]
    assert bubble_sort(already_sorted) == already_sorted


def test_bubble_sort_reverse_sorted():
    """Edge Case: Reverse-sorted list by name sorts into ascending ASCII order."""
    reverse_sorted = [
        ("dan", 300, 25, 15),
        ("charlie", 200, 20, 12),
        ("alice", 100, 15, 10),
    ]
    expected = [
        ("alice", 100, 15, 10),
        ("charlie", 200, 20, 12),
        ("dan", 300, 25, 15),
    ]
    assert bubble_sort(reverse_sorted) == expected


def test_bubble_sort_identical_names_ties():
    """Edge Case: Duplicate bus names preserve all tuples and associated metrics."""
    ties = [
        ("68", 280, 24, 8),
        ("14", 180, 22, 10),
        ("68", 120, 20, 6),
    ]
    sorted_buses = bubble_sort(ties)
    assert [b[0] for b in sorted_buses] == ["14", "68", "68"]
    assert set(sorted_buses) == set(ties)


def test_bubble_sort_empty_list():
    """Edge Case: Empty list returns empty list safely without calling C."""
    assert bubble_sort([]) == []


def test_bubble_sort_single_element():
    """Edge Case: Single-element list returns unchanged."""
    single = [("68", 120, 24, 8)]
    assert bubble_sort(single) == single


def test_bubble_sort_two_elements_reversed():
    """Edge Case: Minimal two-element swap by name."""
    two_buses = [("z9", 200, 30, 10), ("a1", 100, 20, 5)]
    assert bubble_sort(two_buses) == [("a1", 100, 20, 5), ("z9", 200, 30, 10)]


def test_edge_case_empty_bus_name():
    """Edge Case: Empty string bus name must raise ValueError in both sorts."""
    with pytest.raises(ValueError, match="non-empty"):
        bubble_sort([("", 100, 20, 10)])
    with pytest.raises(ValueError, match="non-empty"):
        quick_sort([("", 100, 20, 10)], DURATION)


def test_edge_case_invalid_bus_name_chars():
    """Edge Case: Uppercase, spaces, symbols, and non-ASCII chars must raise ValueError."""
    for bad_name in ("Bus68", "14 a", "14-a", "68!", "קו7"):
        with pytest.raises(ValueError, match="ASCII lowercase letters and digits"):
            bubble_sort([(bad_name, 100, 20, 10)])
        with pytest.raises(ValueError, match="ASCII lowercase letters and digits"):
            quick_sort([(bad_name, 100, 20, 10)], DISTANCE)


def test_bubble_sort_invalid_name_type_and_length():
    """Edge Case: Non-string or >= 21 byte name rejected in bubble_sort."""
    with pytest.raises(TypeError, match="bus name must be a str"):
        bubble_sort([(68, 120, 24, 8)])
    with pytest.raises(ValueError, match="must be shorter than 21 bytes"):
        bubble_sort([("a" * 21, 100, 20, 10)])


# ==============================================================================
# Standalone Runner (Allows running without pytest installed: `python test_bus_binding.py`)
# ==============================================================================

if __name__ == "__main__":
    import inspect

    test_functions = [
        obj for name, obj in list(globals().items())
        if name.startswith("test_") and inspect.isfunction(obj)
    ]

    print(f"Running {len(test_functions)} automated tests for bus_binding.py...")
    passed = 0
    failed = 0

    for test_fn in test_functions:
        try:
            test_fn()
            print(f"  [PASS] {test_fn.__name__}")
            passed += 1
        except Exception as e:
            print(f"  [FAIL] {test_fn.__name__}: {e}")
            failed += 1

    print("\n" + "=" * 50)
    print(f"Results: {passed} passed, {failed} failed.")
    print("=" * 50)
    if failed > 0:
        exit(1)
