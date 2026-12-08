"""Small deterministic safeguards. Proposals are not geological validation."""
import re
from .workflow import check_plan

# Display preference is separate from execution and scientific qualification.
# No automatic provider selection, cloud fallback, or claim of a live benchmark.
PROVIDER_PRESENTATION = (
    ("ChatGPT", "Preferred account connection • verification pending"),
    ("Mistral API", "Cloud API • user credentials"),
    ("OpenAI API", "Cloud API • user credentials"),
    ("Gemini API", "Cloud API • user credentials"),
    ("xAI Grok API", "Cloud API • user credentials"),
    ("Ollama", "Local AI • offline after setup"),
    ("llama.cpp", "Local AI • existing server"),
    ("Manual", "Without AI • standard scientific tools"),
)

READ_ONLY = frozenset(("inspect_project", "inspect_layers"))


def inspection_steps(text):
    """Recognise narrow explicit English inspection-only requests; no broad intent inference."""
    q = " ".join(text.casefold().split())
    if not re.match(r"^(?:please )?(?:inspect|list|show|review|inventory)\b", q):
        return None
    if not re.search(r"\bonly\b|\bread[- ]only\b|\bdo not (?:download|modify|acquire|open)\b|\bwithout (?:downloading|modifying|acquiring|opening)\b", q):
        return None
    steps = []
    if re.search(r"\bproject\b", q):
        steps.append("inspect_project")
    if re.search(r"\blayers?\b", q):
        steps.append("inspect_layers")
    return steps or None


def enforce_inspection(text, steps):
    steps = check_plan(dict(version="1.0", steps=steps))
    if inspection_steps(text) and any(s not in READ_ONLY for s in steps):
        raise ValueError("Inspection-only request: acquisition, modification and handoff are not allowed.")
    return steps


def evidence_requirement(terms):
    q = terms.casefold()
    if re.search(r"litholog|borehole (?:logs|intervals)|profil(?:e|y) litolog|schichtenverzeichnis", q):
        return "intervals"
    if re.search(r"groundwater|water table|wód podziemnych|grundwasser", q) and re.search(r"measur|observ|monitor|dated|pomiar|mess", q):
        return "groundwater"
    return None


def field_hints(fields, requirement):
    """Conservative schema hints only, never proof of observations or measured values."""
    f = {re.sub(r"[\s-]+", "_", s.casefold()) for s in fields if isinstance(s, str)}
    if requirement == "intervals":
        return bool(f & {"from", "from_m", "depth_from", "top_depth", "van", "top", "interval_top"}
                    and f & {"to", "to_m", "depth_to", "base_depth", "tot", "base", "interval_base"}
                    and f & {"lithology", "logged_lithology", "description", "beschrijving", "litologia", "warstwa"})
    if requirement == "groundwater":
        return bool(f & {"measurement_date", "date", "datetime", "timestamp", "sample_date", "observed_at"}
                    and f & {"water_level", "water_level_m", "water_depth", "groundwater_level", "water_depth_m"})
    return True


def eligible_samples(rows, terms):
    """Filter only an explicit observation request, not generic maps or evidence discovery."""
    requirement = evidence_requirement(terms)
    if requirement is None:
        return list(rows)
    return [r for r in rows if r.get("sample") and
            r["sample"].get("kind") in ("features", "vector") and
            field_hints(r["sample"].get("fields", []), requirement)]
