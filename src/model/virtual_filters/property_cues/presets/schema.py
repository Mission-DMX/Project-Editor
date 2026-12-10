"""Hand-written validator for the effect preset JSON format."""

from __future__ import annotations

from model.filter_data.transfer_function import TransferFunction

_ALLOWED_HINT_TYPES = {"float", "int", "color", "time"}
_ALLOWED_TRANSITIONS = set(TransferFunction.values())


def validate(blob: dict) -> list[str]:
    """Validate a preset JSON blob.

    Returns a list of human-readable error messages; empty if the blob is valid.
    The required shape is: top-level ``name``, ``applies_for`` and
    ``kf_requests`` (array of ``{duration, channels}`` objects); optional
    ``description`` and ``hints``. Hint ``type`` must be ``"float"``,
    ``"int"``, ``"color"`` or ``"time"``.
    """
    errors: list[str] = []
    if not isinstance(blob, dict):
        return ["Preset must be a JSON object at the top level."]
    errors.extend(
        f"Missing required field '{key}'."
        for key in ("name", "applies_for", "kf_requests")
        if key not in blob
    )
    if "name" in blob and not isinstance(blob["name"], str):
        errors.append("Field 'name' must be a string.")
    if "description" in blob and not isinstance(blob["description"], str):
        errors.append("Field 'description' must be a string.")
    if "applies_for" in blob and not isinstance(blob["applies_for"], str):
        errors.append("Field 'applies_for' must be a string.")
    hints = blob.get("hints")
    if hints is not None:
        if not isinstance(hints, list):
            errors.append("Field 'hints' must be an array.")
        else:
            for index, hint in enumerate(hints):
                errors.extend(_validate_hint(hint, index))
    if "kf_requests" in blob:
        kf_requests = blob["kf_requests"]
        if not isinstance(kf_requests, list):
            errors.append("Field 'kf_requests' must be an array.")
        else:
            for index, entry in enumerate(kf_requests):
                errors.extend(_validate_kf_entry(entry, index))
    warnings = blob.get("warnings")
    if warnings is not None:
        if not isinstance(warnings, list):
            errors.append("Field 'warnings' must be an array.")
        else:
            for index, entry in enumerate(warnings):
                errors.extend(_validate_warning(entry, index))
    return errors


def _validate_hint(hint: object, index: int) -> list[str]:
    prefix = f"hints[{index}]"
    if not isinstance(hint, dict):
        return [f"{prefix} must be an object."]
    errors: list[str] = [
        f"{prefix} missing required field '{key}'."
        for key in ("id", "type", "default")
        if key not in hint
    ]
    if "id" in hint and not isinstance(hint["id"], str):
        errors.append(f"{prefix}.id must be a string.")
    if "type" in hint and hint["type"] not in _ALLOWED_HINT_TYPES:
        errors.append(f"{prefix}.type must be one of {sorted(_ALLOWED_HINT_TYPES)}.")
    errors.extend(
        f"{prefix}.{bound} must be a number."
        for bound in ("min", "max")
        if bound in hint and not isinstance(hint[bound], (int, float))
    )
    return errors


def _validate_warning(entry: object, index: int) -> list[str]:
    prefix = f"warnings[{index}]"
    if not isinstance(entry, dict):
        return [f"{prefix} must be an object."]
    errors: list[str] = [
        f"{prefix} missing required field '{key}'."
        for key in ("when", "message")
        if key not in entry
    ]
    if "when" in entry and not isinstance(entry["when"], str):
        errors.append(f"{prefix}.when must be a string expression.")
    if "message" in entry and not isinstance(entry["message"], str):
        errors.append(f"{prefix}.message must be a string template.")
    return errors


def _validate_kf_entry(entry: object, index: int) -> list[str]:
    prefix = f"kf_requests[{index}]"
    if not isinstance(entry, dict):
        return [f"{prefix} must be an object."]
    errors: list[str] = [
        f"{prefix} missing required field '{key}'."
        for key in ("duration", "channels")
        if key not in entry
    ]
    if "duration" in entry and not isinstance(entry["duration"], str):
        errors.append(f"{prefix}.duration must be a string expression.")
    if "channels" in entry:
        channels = entry["channels"]
        if not isinstance(channels, dict):
            errors.append(f"{prefix}.channels must be an object.")
        else:
            for channel_name, expr in channels.items():
                if not isinstance(channel_name, str):
                    errors.append(f"{prefix}.channels keys must be strings.")
                if not isinstance(expr, str):
                    errors.append(f"{prefix}.channels.{channel_name} must be a string expression.")
    if "channel_transitions" in entry:
        transitions = entry["channel_transitions"]
        if not isinstance(transitions, dict):
            errors.append(f"{prefix}.channel_transitions must be an object.")
        else:
            for channel_name, code in transitions.items():
                if not isinstance(channel_name, str):
                    errors.append(f"{prefix}.channel_transitions keys must be strings.")
                if not isinstance(code, str) or code not in _ALLOWED_TRANSITIONS:
                    errors.append(
                        f"{prefix}.channel_transitions.{channel_name} must be one of"
                        f" {sorted(_ALLOWED_TRANSITIONS)}.",
                    )
    return errors
