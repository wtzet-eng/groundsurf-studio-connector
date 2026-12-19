# GroundSurf Studio Connector 0.10.1 for QGIS

Start with a place in QGIS. Ask a question, review the available evidence and carry one investigation into Studio or Thermal. Connector also supports local wells, geological contacts, preliminary modelling and visualisation.

**Experimental release for QGIS 3.34–3.x.** The QGIS plugin is self-contained. You can use manual discovery without the standalone GroundSurf Connector application, a model download, an AI account or an API key.

## Install or upgrade

1. Back up your QGIS project, GeoPackages and investigations. In QGIS, use **Settings → User Profiles → New Profile** to try the plugin separately. If the older separate GroundSurf Connect plugin is installed, disable it first. Both use the same Processing identifier.
2. Get the plugin asset **GroundSurf-Studio-Connector-0.10.1.zip** from the [release page](https://github.com/wtzet-eng/groundsurf-studio-connector/releases/tag/v0.10.1). Leave it zipped. The source archives on GitHub are for developers.
3. Check its SHA-256 against the release checksum. On Windows PowerShell use `Get-FileHash .\\GroundSurf-Studio-Connector-0.10.1.zip -Algorithm SHA256`. On Linux use `sha256sum GroundSurf-Studio-Connector-0.10.1.zip`.
4. In QGIS choose **Plugins → Manage and Install Plugins → Install from ZIP**. Choose the file and review the prompt. Enable **GroundSurf Studio Connector** under **Installed**.
5. **Restart QGIS after upgrading.** On QGIS 3.34.4 an already active 0.10.0 installation can be replaced successfully and stay inactive until QGIS restarts. Confirm 0.10.1 under **Installed** and open the dock. The plugin identifier remains `groundsurf_geothermal`. The QGIS catalogue may display the historical title GroundSurf Geothermal.

To remove the plugin, save your work, untick it under **Installed**, then choose **Uninstall Plugin** and restart QGIS. In a Windows-build test under Wine, QGIS removed all plugin files but reported a folder cleanup error. Unticking it first prevents a residual enable flag. Avoid deleting your profile or projects. To return to an earlier preview, reinstall its original ZIP and restart QGIS. Work on copies of earlier projects. Keep any referenced files alongside the investigation.

## Start with a question

Choose **Basic review**. For example, try “How could groundwater affect a steep slope near Bonn?” The review shows the evidence inventory, a location to confirm, what needs checking and an appropriate application. It runs locally. No files are acquired, no calculations are run and the study area stays unchanged. Confirm the location and review dates, measurements, units and limitations yourself. **Continue** opens the established QGIS workflow.

**Local AI** and **Cloud AI** are optional. After a Basic review of a mixed or unclear question, choose **Ask AI** for a second opinion. Review the model, destination and question before agreeing. Only the question goes to this topic classifier. Its reply can suggest topics but cannot execute anything. For a known single topic the plugin stays with the offline review. Other optional AI features have separate sharing prompts. Qwen3 4B remains the recommended local model. Larger models were slower and gave no consistent advantage in a small development benchmark.

## Try a local investigation

Choose an area on the map. Ask to inspect the available layers or choose the data yourself. Review sources, licences, spatial coverage, coordinate systems, dates and units. Import your own well logs and contacts for modelling. A borehole location alone supplies no stratigraphy. Save the investigation before closing the project. Reopen it to review source identities and dependencies. Recheck results marked missing or outdated.

### Review a ground-source heat pump question

Enter “I would like to explore whether this site is suitable for a ground-source heat pump.” Select the exact site. The guided pilot accepts a reviewed German map point or a supported Site Intelligence evidence manifest (1.2.0) with a German point. The point must agree with the saved investigation area. For other regions, use the manual tools.

The pilot displays what is known, what remains uncertain and the next available actions. In Brandenburg you can separately approve a bounded query to the official groundwater protection service. Check the returned point and evidence before accepting. Keep the saved investigation and export the location file. In Thermal use **Closed-loop → Open site or reviewed evidence** and review the file. A previously retained, current location can be exported again without a new query. Studio can read supported investigation files for geological work.

A point intersection describes the returned map evidence only. A missing polygon leaves coverage uncertain. The workflow gives no drilling permission, regulatory determination, engineering design or geothermal suitability decision. Validate the original data and check current restrictions with the responsible authority. The navigation catalogue does not start a simulation.

## Optional services and privacy

- The guided heat-pump review runs locally. Online evidence requests can send a selected point or area to data providers. Review destinations before sharing. A selected file may include coordinates, original records and identifying details.
- Manual operation remains available. Optional local AI uses a separately configured Ollama or llama.cpp service. Optional OpenAI, Mistral, Gemini and xAI requests require your own credentials and may cost money. A ChatGPT subscription does not enable API access through this plugin. Account sign-in is disabled in this build.
- The plugin runs inside QGIS and uses its Python, GDAL and coordinate transformation libraries. Companion applications, optional calculation engines, local models and external visualisation tools are separate. Do not follow instructions embedded in imported material. Check every suggested action.
- Keep original scientific files and interpretation notes. Matching checksums do not certify scientific validity. Share only information you have permission to disclose.

## Source and feedback

The plugin source is in `groundsurf_geothermal`. The release builder is `tools/build_zip.py`. Use a clean checkout and Python 3.12. To report a reproducible issue, include the plugin version, QGIS version, operating system and a synthetic example in the [issue tracker](https://github.com/wtzet-eng/groundsurf-studio-connector/issues). Remove private evidence, credentials and local paths.

Distributed under GPL-3.0-or-later with the original licence notices retained.

## Verification on 19 December 2026

The extracted release ZIP passed 313 regression executions and nine interface checks in QGIS 3.34.4 on Ubuntu. Bandit reported no findings. Six detect-secrets matches were verified source identifiers and checksums from the shared Basic AI data. There were no unresolved alerts. The bundled capability registry and scientific knowledge use the same static resources as GroundSurf Basic AI. Registry guidance does not establish that a specialist application is installed.

The Windows QGIS 3.44.17 binaries were exercised locally under Wine 11 on Ubuntu, including install, upgrade, restart, disable-first removal, 17 targeted tests and nine interface checks. Native Windows 10 and 11, QGIS 4, every intermediate QGIS 3.x build, live cloud providers and the legal status of any site have not been qualified.
