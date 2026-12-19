"""Small deterministic entry router. A route is a proposal, never permission."""
import re
from .evidence_discovery import classify
from ..core.registry import propose
from ..core.contracts import CAPABILITY
from ..core.seasonal import CAPABILITY as SEASONAL


def route(text):
    text = text.strip()
    if not text:
        return "choose-data", set()
    if len(text) > 4000:
        return "clarify", set()
    q = text.casefold()
    if re.search(r"\b(?:don't|do not|never|cancel|without|exclude|not)\b", q):
        return "clarify", set()
    if re.search(r"\b(?:then|after that|followed by)\b", q):
        first = re.split(r"\b(?:then|after that|followed by)\b", q, maxsplit=1)[0].strip(" ,;")
        return route(first) if first else ("clarify", set())
    from ..core.orchestration import goal, GOAL
    if goal(text) == GOAL:
        return "geothermal-investigation", set()
    if re.search(r"\b(?:find|search|scan|inspect|explore|look for)\b", q) and re.search(
            r"\b(?:my|project|local|selected|this|a) (?:folder|directory)\b", q):
        return "folder", set()
    if re.search(r"\b(gpr|radargram|rd3)\b",q):
        return "radar", set()
    if "seismic" in q and re.search(r"\b(process|condition|filter)\b",q):
        return "seismic-processing", set()
    if "geophysical" in q and "process" in q:
        return "geophysical-method", set()
    if "paraview" in q and re.search(r"\b(?:export|open|prepare)\b", q):
        return "paraview", set()
    if "geopackage" in q and "export" in q and "interval" in q:
        return "interval-export", set()
    if re.search(r"\b(?:review|map|validate|understand|import)\b", q) and re.search(
            r"\b(?:interval table|local table|intervals table|intervals csv)\b", q):
        return "table", set()
    if propose(text)["capability"] in (CAPABILITY, SEASONAL):
        return "science", set()
    if re.search(r"\b(?:configure|set up|setup|change|connect)\b.*\b(?:ai|provider|model server|ollama|llama\.cpp)\b", q):
        return "settings", set()
    if re.search(r"\b(?:open|review|inspect|show|use|build|create|make|model)\b", q) and re.search(
            r"\b(?:studio|investigation|geological model|subsurface model|cross[- ]sections?|3d models?|existing evidence|saved evidence)\b", q):
        return "review", set()
    roles = classify(q)
    if roles and (re.search(r"\b(?:find|download|acquire|search|collect|retrieve|get|locate|import|show)\b", q)
                  or len(q.split()) <= 3):
        return "acquire", roles
    return "clarify", set()
