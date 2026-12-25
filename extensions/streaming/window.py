"""
Windowing strategies for stream processing.

Provides reusable windowing abstractions:
- TumblingWindow: Fixed-size non-overlapping windows
- SlidingWindow: Overlapping windows with configurable slide
- SessionWindow: Event-driven windows that close on gaps
"""

import time
from abc import ABC, abstractmethod
from typing import List, Optional
from collections import deque


class Window(ABC):
    """
    Protocol for streaming windows.

    Implementations must support adding timestamped values and
    checking window completion state.
    """

    @abstractmethod
    def add(self, timestamp: float, value: float) -> None:
        """Add a timestamped value to the window."""
        pass

    @abstractmethod
    def get_values(self) -> List[float]:
        """Get all values currently in the window."""
        pass

    @abstractmethod
    def is_complete(self) -> bool:
        """Check if window is complete and ready for processing."""
        pass

    @abstractmethod
    def get_window_id(self) -> str:
        """Get a unique identifier for this window."""
        pass

    @abstractmethod
    def reset(self) -> None:
        """Forget all values and start over with the next one."""
        pass


class TumblingWindow(Window):
    """
    Fixed-size, non-overlapping windows.

    When one window closes, the next immediately begins.
    Example: 60-second windows [0-60, 60-120, 120-180, ...]

    Args:
        size_secs: Size of each window in seconds
    """

    def __init__(self, size_secs: float):
        """
        Initialize a tumbling window.

        Args:
            size_secs: Size of the window in seconds
        """
        if size_secs <= 0:
            raise ValueError("Window size must be positive")

        self.size_secs = size_secs
        self.values: List[float] = []
        self.timestamps: List[float] = []
        self.window_start: Optional[float] = None
        self.window_end: Optional[float] = None
        self._closed = False

    def _initialize_window(self, timestamp: float) -> None:
        """Initialize window boundaries based on first timestamp."""
        if self.window_start is None:
            self.window_start = (timestamp // self.size_secs) * self.size_secs
            self.window_end = self.window_start + self.size_secs

    def add(self, timestamp: float, value: float) -> None:
        """
        Add a value to the window.

        If the timestamp falls outside the current window, the window
        auto-advances to the appropriate boundary.

        Args:
            timestamp: Timestamp of the value (seconds)
            value: Numeric value to add
        """
        if self._closed:
            raise RuntimeError("Cannot add to a closed window")

        # Initialize window on first add
        if self.window_start is None:
            self._initialize_window(timestamp)

        # Check if we've moved past the current window
        if timestamp >= self.window_end:
            # Auto-advance to the new window
            self.window_start = (timestamp // self.size_secs) * self.size_secs
            self.window_end = self.window_start + self.size_secs
            self.values.clear()
            self.timestamps.clear()

        self.values.append(value)
        self.timestamps.append(timestamp)

    def get_values(self) -> List[float]:
        """Return a copy of all values in the window."""
        return self.values.copy()

    def is_complete(self) -> bool:
        """
        Check if window is complete.

        A tumbling window is complete when at least one value has been
        added and the current time has passed the window boundary.
        """
        if not self.values or self.window_end is None:
            return False

        current_time = time.time()
        return current_time >= self.window_end

    def get_window_id(self) -> str:
        """Return unique identifier for this window."""
        if self.window_start is None:
            return "tumbling_uninitialized"
        return f"tumbling_{int(self.window_start)}_{int(self.window_end)}"

    def reset(self) -> None:
        """Forget all values and start over with the next one."""
        self.values.clear()
        self.timestamps.clear()
        self.window_start = self.window_end = None

    def close(self) -> None:
        """Mark this window as closed (for clean shutdown)."""
        self._closed = True


class SlidingWindow(Window):
    """
    Overlapping time windows that slide at a fixed interval.

    The window of size W slides forward by interval S.
    Example: 60-second window, 30-second slide: [0-60, 30-90, 60-120, ...]

    Args:
        window_secs: Total size of the window in seconds
        slide_secs: How much to slide the window forward each step
    """

    def __init__(self, window_secs: float, slide_secs: float):
        """
        Initialize a sliding window.

        Args:
            window_secs: Total window size in seconds
            slide_secs: Slide interval in seconds

        Raises:
            ValueError: If window_secs or slide_secs are non-positive
        """
        if window_secs <= 0 or slide_secs <= 0:
            raise ValueError("Window and slide sizes must be positive")
        if slide_secs > window_secs:
            raise ValueError("Slide size cannot exceed window size")

        self.window_secs = window_secs
        self.slide_secs = slide_secs

        # Store values with their timestamps for overlapping window logic
        self.values: deque = deque()  # (timestamp, value) tuples
        self.window_start: Optional[float] = None
        self._first_ts: Optional[float] = None
        self.current_index: int = 0
        self._closed = False

    def _initialize_window(self, timestamp: float) -> None:
        """Initialize window boundaries."""
        if self.window_start is None:
            self.window_start = (timestamp // self.slide_secs) * self.slide_secs

    def add(self, timestamp: float, value: float) -> None:
        """
        Add a timestamped value.

        Values are retained based on the window size, keeping entries
        that fall within the sliding window boundaries.

        Args:
            timestamp: Timestamp of the value (seconds)
            value: Numeric value to add
        """
        if self._closed:
            raise RuntimeError("Cannot add to a closed window")

        if self.window_start is None:
            self._initialize_window(timestamp)
            self._first_ts = timestamp

        # Add the value
        self.values.append((timestamp, value))

        # Remove old values outside the window
        window_cutoff = timestamp - self.window_secs
        while self.values and self.values[0][0] < window_cutoff:
            self.values.popleft()

    def get_values(self) -> List[float]:
        """Return values currently in the sliding window."""
        return [v for _, v in self.values]

    def is_complete(self) -> bool:
        """
        Check if we have a complete window of data.

        A sliding window is complete when at least one value is present
        and enough time has passed for a full window.
        """
        if not self.values:
            return False

        # Measured from the first value ever seen, not the oldest retained
        # one: eviction keeps the retained span below window_secs.
        return (time.time() - self._first_ts) >= self.window_secs

    def get_window_id(self) -> str:
        """Return unique identifier for current window."""
        if self.window_start is None:
            return "sliding_uninitialized"

        # Include current slide position in ID
        current_slide = int(
            (time.time() // self.slide_secs) * self.slide_secs
        )
        return f"sliding_{int(self.window_start)}_{self.window_secs}_{current_slide}"

    def reset(self) -> None:
        """Forget all values and start over with the next one."""
        self.values.clear()
        self.window_start = self._first_ts = None

    def close(self) -> None:
        """Mark this window as closed."""
        self._closed = True


class SessionWindow(Window):
    """
    Event-driven windows that close when no data arrives within a gap.

    Useful for grouping bursts of activity. If no value arrives for
    gap_secs, the current session closes.

    Args:
        gap_secs: Inactivity timeout in seconds
    """

    def __init__(self, gap_secs: float):
        """
        Initialize a session window.

        Args:
            gap_secs: Timeout in seconds to close the session

        Raises:
            ValueError: If gap_secs is non-positive
        """
        if gap_secs <= 0:
            raise ValueError("Gap size must be positive")

        self.gap_secs = gap_secs
        self.values: List[float] = []
        self.timestamps: List[float] = []
        self.last_activity: Optional[float] = None
        self.session_start: Optional[float] = None
        self._closed = False

    def add(self, timestamp: float, value: float) -> None:
        """
        Add a value to the session.

        If the gap since last activity exceeds gap_secs, a new session
        is implicitly started.

        Args:
            timestamp: Timestamp of the value (seconds)
            value: Numeric value to add
        """
        if self._closed:
            raise RuntimeError("Cannot add to a closed session")

        # Check if we need to start a new session
        if self.last_activity is not None:
            gap = timestamp - self.last_activity
            if gap > self.gap_secs:
                # Gap exceeded: start new session
                self.values.clear()
                self.timestamps.clear()
                self.session_start = timestamp

        # Initialize session on first value
        if self.session_start is None:
            self.session_start = timestamp

        self.values.append(value)
        self.timestamps.append(timestamp)
        self.last_activity = timestamp

    def get_values(self) -> List[float]:
        """Return all values in the current session."""
        return self.values.copy()

    def is_complete(self) -> bool:
        """
        Check if session is complete (closed by inactivity).

        A session is complete when no data has arrived for gap_secs.
        """
        if self.last_activity is None:
            return False

        current_time = time.time()
        return (current_time - self.last_activity) >= self.gap_secs

    def get_window_id(self) -> str:
        """Return unique identifier for this session."""
        if self.session_start is None:
            return "session_uninitialized"

        last_ts = int(self.last_activity) if self.last_activity else 0
        return f"session_{int(self.session_start)}_{last_ts}"

    def reset(self) -> None:
        """Forget all values and start over with the next one."""
        self.values.clear()
        self.timestamps.clear()
        self.last_activity = self.session_start = None

    def close(self) -> None:
        """Mark this session as closed."""
        self._closed = True
