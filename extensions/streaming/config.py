"""
Streaming configuration.

Provides dataclass for streaming architecture configuration.
"""

from dataclasses import dataclass, field
from typing import Optional, List


@dataclass
class StreamingConfig:
    """
    Configuration for streaming metric processing.

    Attributes:
        enabled: Whether streaming is active
        window_type: Type of window ('tumbling', 'sliding', or 'session')
        window_size_secs: Size of the window in seconds
        slide_secs: For sliding windows, the slide interval in seconds
        gap_secs: For session windows, the inactivity gap in seconds
        aggregation: Primary aggregation function (e.g., 'mean', 'sum', 'min', 'max')
        operators: List of operator configurations to apply
    """

    enabled: bool = False
    window_type: str = "tumbling"
    window_size_secs: float = 60.0
    slide_secs: Optional[float] = None
    gap_secs: Optional[float] = None
    aggregation: str = "mean"
    operators: List[str] = field(default_factory=list)

    def validate(self) -> bool:
        """
        Validate streaming configuration.

        Returns:
            True if configuration is valid

        Raises:
            ValueError: If configuration is invalid
        """
        # Validate window type
        valid_window_types = {'tumbling', 'sliding', 'session'}
        if self.window_type not in valid_window_types:
            raise ValueError(
                f"window_type must be one of {valid_window_types}, "
                f"got '{self.window_type}'"
            )

        # Validate window size
        if self.window_size_secs <= 0:
            raise ValueError(f"window_size_secs must be positive, got {self.window_size_secs}")

        # Validate aggregation
        valid_aggs = {'sum', 'mean', 'min', 'max', 'count', 'median', 'stddev'}
        if self.aggregation not in valid_aggs:
            raise ValueError(
                f"aggregation must be one of {valid_aggs}, got '{self.aggregation}'"
            )

        # Validate sliding window config
        if self.window_type == 'sliding':
            if self.slide_secs is None or self.slide_secs <= 0:
                raise ValueError(
                    "sliding window requires slide_secs > 0, "
                    f"got {self.slide_secs}"
                )
            if self.slide_secs > self.window_size_secs:
                raise ValueError(
                    f"slide_secs ({self.slide_secs}) cannot exceed "
                    f"window_size_secs ({self.window_size_secs})"
                )

        # Validate session window config
        if self.window_type == 'session':
            if self.gap_secs is None or self.gap_secs <= 0:
                raise ValueError(
                    "session window requires gap_secs > 0, "
                    f"got {self.gap_secs}"
                )

        return True

    def to_dict(self) -> dict:
        """Convert configuration to dictionary."""
        return {
            'enabled': self.enabled,
            'window_type': self.window_type,
            'window_size_secs': self.window_size_secs,
            'slide_secs': self.slide_secs,
            'gap_secs': self.gap_secs,
            'aggregation': self.aggregation,
            'operators': self.operators,
        }

    @classmethod
    def from_dict(cls, data: dict) -> 'StreamingConfig':
        """Create configuration from dictionary."""
        return cls(
            enabled=data.get('enabled', False),
            window_type=data.get('window_type', 'tumbling'),
            window_size_secs=data.get('window_size_secs', 60.0),
            slide_secs=data.get('slide_secs'),
            gap_secs=data.get('gap_secs'),
            aggregation=data.get('aggregation', 'mean'),
            operators=data.get('operators', []),
        )
