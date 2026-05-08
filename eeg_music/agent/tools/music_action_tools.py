"""
Music action tools for EEG music agent.
"""

from typing import TYPE_CHECKING, Any, Dict, Optional

from langchain_core.tools import tool

if TYPE_CHECKING:
    from eeg_music.agent.MusicActionAgent import MusicActionAgent


ALLOWED_MOODS = {
    "calm",
    "happy",
    "sad",
    "energetic",
    "tense",
    "dreamy",
}

ALLOWED_INSTRUMENTS = {
    "piano",
    "violin",
    "trumpet",
    "guzheng",
    "guitar",
}


def _safe_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _clamp(value: Any, min_value: float, max_value: float, default: float) -> float:
    num = _safe_float(value, default)
    return min(max(num, min_value), max_value)


def _normalize_mood(value: Optional[str]) -> str:
    if not value:
        return "calm"
    mood = str(value).strip().lower()
    if mood in ALLOWED_MOODS:
        return mood
    return "calm"


def _normalize_instrument(value: Optional[str]) -> str:
    if not value:
        return "piano"
    instrument = str(value).strip().lower()
    if instrument in ALLOWED_INSTRUMENTS:
        return instrument
    return "piano"


def create_music_action_tools(agent_instance: "MusicActionAgent"):
    """Create tools for mood extraction and action generation."""

    @tool
    def extract_mood(mood: str, reason: str = "") -> Dict[str, Any]:
        """Store the inferred mood label.

        Args:
            mood: One of [calm, happy, sad, energetic, tense, dreamy]
            reason: Short reason for the mood choice

        Returns:
            {
              "status": "completed",
              "mood": "calm",
              "reason": "..."
            }
        """
        normalized = _normalize_mood(mood)
        agent_instance.latest_mood = normalized
        agent_instance.latest_mood_reason = (reason or "").strip()
        return {
            "status": "completed",
            "mood": normalized,
            "reason": agent_instance.latest_mood_reason,
        }

    @tool
    def generate_music_action(
        rate: float,
        duration: float,
        intensity: float,
        cutoff: float,
        reverb: float,
        instrument: str,
        mood: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Generate and store a single action parameter set.

        Args:
            rate: 0.25-4.0
            duration: 0.1-3.0
            intensity: 0.0-1.0
            cutoff: 0.0-1.0
            reverb: 0.0-1.0
            instrument: allowed instrument label
            mood: optional mood override

        Returns:
            {
              "status": "completed",
              "action": {
                "rate": 1.0,
                "duration": 0.8,
                "intensity": 0.7,
                "cutoff": 0.4,
                "reverb": 0.2,
                "instrument": "piano"
              }
            }
        """
        resolved_mood = _normalize_mood(mood or agent_instance.latest_mood)
        action = {
            "rate": _clamp(rate, 0.25, 4.0, 1.0),
            "duration": _clamp(duration, 0.1, 3.0, 0.8),
            "intensity": _clamp(intensity, 0.0, 1.0, 0.7),
            "cutoff": _clamp(cutoff, 0.0, 1.0, 0.4),
            "reverb": _clamp(reverb, 0.0, 1.0, 0.2),
            "instrument": _normalize_instrument(instrument),
        }

        agent_instance.latest_mood = resolved_mood
        agent_instance.latest_action = action

        return {"status": "completed", "action": action}

    return [extract_mood, generate_music_action]
