"""GUI adapter re-exporting the core machine-profile resolution."""

from tools.cnc_sender.profiles import (
    MachineProfile,
    ProfileError,
    active_machine,
    active_profile_hashes,
    bound_profile,
    locate,
    profile_event_payload,
)

__all__ = [
    "MachineProfile",
    "ProfileError",
    "active_machine",
    "active_profile_hashes",
    "bound_profile",
    "locate",
    "profile_event_payload",
]
