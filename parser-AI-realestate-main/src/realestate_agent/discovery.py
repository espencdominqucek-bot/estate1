from .models import GroupCandidate


def rank_candidates(candidates: list[GroupCandidate], country: str, keywords: list[str]) -> list[tuple[int, GroupCandidate]]:
    """Rank eligible candidates from an authorized data source; this does not crawl platforms."""
    country_code = country.strip().casefold()
    terms = [term.casefold() for term in keywords if term.strip()]
    ranked = []
    for candidate in candidates:
        if candidate.country.strip().casefold() != country_code:
            continue
        if candidate.allows_ads is not True or not candidate.rules_checked:
            continue
        searchable = f"{candidate.title} {candidate.description}".casefold()
        score = sum(1 for term in terms if term in searchable)
        ranked.append((score, candidate))
    return sorted(ranked, key=lambda item: (-item[0], item[1].title.casefold()))
