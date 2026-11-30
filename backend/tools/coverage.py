"""Compare frozen and current identities and enumerate missing M15 checks."""
from collections import Counter


def compare_coverage(frozen, discovered, cases, reviewed_removals=()):
    frozen, discovered = set(frozen), set(discovered)
    scheduled = Counter(cases)
    removed = frozen - discovered
    added = discovered - frozen
    return {
        "added": sorted(added),
        "removed": sorted(removed),
        "unreviewed_removals": sorted(removed - set(reviewed_removals)),
        "missing_positive_counts": {
            identity: 3 - scheduled[identity]
            for identity in sorted(discovered) if scheduled[identity] < 3
        },
    }
