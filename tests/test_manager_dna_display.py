"""
Guard the Manager DNA archetype display map against drift.

The dashboard DNA card renders icon/name/tagline from ARCHETYPE_DISPLAY keyed
by the archetype the service emits. A previous bug shipped a display map whose
keys matched only 1 of the 8 real archetypes, so 7 fell back to a generic
fingerprint label. These tests fail if the two dicts drift apart again.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from services.manager_dna import (
    ManagerDNAService,
    ARCHETYPE_DISPLAY,
    get_archetype_display,
)


def test_every_archetype_has_display_metadata():
    """Each archetype the classifier can emit must have a curated display entry."""
    missing = set(ManagerDNAService.ARCHETYPES) - set(ARCHETYPE_DISPLAY)
    assert not missing, f"Archetypes with no ARCHETYPE_DISPLAY entry: {missing}"


def test_display_entries_are_complete():
    """Every display entry exposes the fields the template consumes."""
    for key, meta in ARCHETYPE_DISPLAY.items():
        for field in ('icon', 'name', 'tagline', 'color'):
            assert meta.get(field) is not None, f"{key} missing '{field}'"


def test_known_archetype_resolves_to_curated_entry():
    display = get_archetype_display('contrarian')
    assert display['name'] == 'The Maverick'
    assert display['icon'] != 'fingerprint'


def test_unknown_archetype_falls_back_gracefully():
    display = get_archetype_display('some_new_archetype')
    assert display['icon'] == 'fingerprint'
    assert display['name'] == 'Some New Archetype'  # title-cased, underscores stripped
    assert display['tagline'] == ''
