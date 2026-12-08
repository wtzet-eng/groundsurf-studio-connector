# GroundSurf Studio Connector 0.9.13 — Guided Scientific Intelligence

**Experimental QGIS plugin preview — 8 December 2026**

GroundSurf Connector connects geological and geographical evidence, scientific
interpretation, modelling and companion applications. It remains free and
open source under GPL-3.0-or-later; original licence notices are included.

## Install

Download the plugin ZIP attached to release v0.9.13. In QGIS 3.34 or later
within the 3.x series, open Plugins > Manage and Install Plugins > Install
from ZIP. Keep a backup of your QGIS project and investigation files.
The preview uses the existing groundsurf_geothermal plugin identifier.
Disable a separately installed older GroundSurf Connect plugin to avoid
a Processing provider collision. To roll back, reinstall your previous ZIP.

## Changes

- Provider selection is visible in AI settings. ChatGPT appears first as
  a preferred future account connection, not a scientifically ranked or
  working subscription sign-in. Account sign-in is disabled in this build.
- Existing OpenAI, Mistral, Gemini and xAI API routes accept user-supplied
  session credentials; local Ollama and llama.cpp and manual operation
  remain available. No provider is selected automatically on opening settings.
- Explicit English inspection-only requests for project/layers bypass AI
  and unnecessary acquisition. Approval remains required for reviewed workflows.
- Candidate schema screening for explicit lithological-log or dated
  groundwater observation requests reduces unsuitable AI recommendations.
  Field names alone do not verify measurements, completeness or provenance.
- Existing evidence, investigation and companion exchange workflows retained.

## Verification and limitations

296 regression test executions and four actual QGIS interface checks passed
on Ubuntu/QGIS 3.34, after correcting test setup. Bandit and detect-secrets
reported zero findings in the packaged source. No live cloud account or API
qualification and no Qt6 runtime certification. The experimental release
does not establish general multilingual intent understanding, unrestricted
automation or geological validity. Cloud calls require explicit consent;
API usage is subject to provider terms and may incur costs.

The source snapshot matches the tested ZIP byte for byte for every plugin
member. Rebuild with Python 3: python3 tools/build_zip.py.
ZIP metadata can vary on rebuild; the published ZIP checksum identifies the
actual verified artifact. The release snapshot does not contain the private
development history, local machine files, credentials, or test data.
