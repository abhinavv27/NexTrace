"""Base class for all detectors."""
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Dict, List, Optional


class BaseDetector(ABC):
    """Abstract base for all detection modules."""

    @property
    @abstractmethod
    def version(self) -> str:
        """Return detector version string."""

    @abstractmethod
    def analyze(self, account_id: str, transactions: List[Dict], db_session=None) -> Optional[Dict]:
        """
        Analyze an account and return detection results.
        Returns dict with: score (0-1), reason_codes (list), source_transaction_ids (list)
        """

    @staticmethod
    def _utcnow() -> datetime:
        """Current UTC time as a timezone-aware datetime."""
        return datetime.now(timezone.utc)

    @staticmethod
    def _parse_ts(ts_str: str) -> Optional[datetime]:
        """Parse a transaction timestamp into a timezone-aware datetime.

        Naive timestamps (no timezone marker) are interpreted as UTC so all
        detectors compare against a single consistent clock.
        """
        if not ts_str:
            return None
        try:
            ts = datetime.fromisoformat(str(ts_str).replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            try:
                ts = datetime.strptime(str(ts_str), "%Y-%m-%d %H:%M:%S")
            except (ValueError, TypeError):
                return None
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        return ts
